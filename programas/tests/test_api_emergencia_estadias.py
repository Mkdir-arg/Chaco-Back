"""Cambio 597: egreso por persona y cambio de plaza de una estadía, desde la app.

La guardia opera con las mismas reglas que la web (``estadias.egresar_persona`` y ``cambiar_plaza``) y el mismo
alcance: estadía ajena o inexistente = 404; ver sin la capacidad de la acción = 403.
"""

import os
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.utils import timezone

from legajos.models import Ciudadano
from programas.models import (
    DisenoFormulario,
    Edificio,
    Estadia,
    ItemDiseno,
    MomentoFormulario,
    MotivoEgreso,
    Plaza,
    RespuestasEgresoEstadia,
)
from programas.services import constructor
from programas.services.formularios_tipo import crear_formulario
from programas.services.respuestas_dispositivo import guardar_respuestas_egreso
from programas.tests.base_emergencia_api import BaseApiEmergencia, _url
from programas.tests.test_campo_firma import trazo
from programas.tests.test_emergencia_alojar_base import GUARDIA

PLAZAS_PARA_CAMBIO = "estadia-plazas-para-cambio"
User = get_user_model()


class BaseEstadias(BaseApiEmergencia):
    def setUp(self):
        super().setUp()
        edificio = Edificio.objects.create(codigo="EDI-C", nombre="Edificio del club")
        edificio.dispositivos.add(self.club)
        self.club.sectores.update(edificio=edificio)
        self.operador_sala = self._guardia("operador_sala", list(GUARDIA), [self.club])
        self.solo_admite = self._guardia("solo_admite", ["dispositivo.ver", "dispositivo.admitir"], [self.club])
        self.motivo = MotivoEgreso.objects.create(codigo="alta-e", nombre="Alta voluntaria")
        self.motivo_baja = MotivoEgreso.objects.create(codigo="viejo-e", nombre="Viejo", activo=False)

    def _alojar(self, dispositivo=None, codigo="C001"):
        dispositivo = dispositivo or self.club
        persona = Ciudadano.objects.create(dni=str(next(self._dnis)), nombre="Ana", apellido="Gómez")
        plaza = Plaza.objects.get(sector__dispositivo=dispositivo, codigo=codigo)
        return Estadia.objects.create(
            ciudadano=persona,
            dispositivo=dispositivo,
            plaza=plaza,
            fecha_ingreso=timezone.now() - timedelta(days=1),
            clave_alojamiento=Estadia.clave_para(persona),
        )

    @staticmethod
    def _plazas_del_mapa(mapa):
        assert mapa is not None and mapa["sectores"], mapa
        return {plaza["codigo"]: plaza for sector in mapa["sectores"] for plaza in sector["plazas"]}

    def _cuerpo_egreso(self, **cambios):
        cuerpo = {"motivo_egreso_id": self.motivo.pk, "destino": "Domicilio de un familiar"}
        cuerpo.update(cambios)
        return cuerpo

    def _egresar(self, estadia, usuario=None, **cambios):
        return self._como(usuario or self.operador_sala).post(
            _url("estadia-egresar", estadia.pk), self._cuerpo_egreso(**cambios), format="json"
        )


class BaseEgresoConFormulario(BaseEstadias):
    """El tipo del club con un formulario de EGRESO: pertenencias (número, obligatorio) y observaciones (texto)."""

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("admin_egreso_api", password="x")

    def _mutar(self, diseno, operacion):
        constructor.mutar(diseno, self.admin, operacion)
        diseno.refresh_from_db()

    def _con_formulario(self, *, constancia=None, firma=None):
        """Pertenencias (obligatorio), observaciones; ``constancia`` y ``firma`` (``True`` obligatoria, ``False``
        opcional) suman un ARCHIVO y una FIRMA."""
        diseno = crear_formulario(self.club.tipo, MomentoFormulario.EGRESO, self.admin)
        self._mutar(
            diseno,
            lambda: constructor.crear_grupo(
                diseno, {"etiqueta": "Datos del egreso", "subtitulo": "", "canal": "ambos"}
            ),
        )
        grupo = diseno.items.get(tipo=ItemDiseno.Tipo.GRUPO)
        campos = [("Cantidad de pertenencias", "INT", True), ("Observaciones", "STRING", False)]
        if constancia is not None:
            campos.append(("Constancia", "ARCHIVO", constancia))
        if firma is not None:
            campos.append(("Firma de conformidad", "FIRMA", firma))
        for texto, tipo, obligatorio in campos:
            propio = {"texto": texto, "tipo": tipo, "opciones": [], "presentacion": "LISTA", "obligatorio": obligatorio}
            self._mutar(diseno, lambda: constructor.crear_propio(diseno, grupo, {"propio": propio, "canal": "ambos"}))
        self.diseno = diseno
        return diseno

    def _clave(self, texto):
        return self.diseno.items.get(tipo=ItemDiseno.Tipo.CAMPO, propio__texto=texto).clave

    def _formulario_get(self, estadia, usuario=None):
        return self._como(usuario or self.operador_sala).get(_url("estadia-egreso-formulario", estadia.pk))

    def _respuestas_ok(self, **extra):
        return {self._clave("Cantidad de pertenencias"): 3, **extra}


class EgresoFormularioTests(BaseEgresoConFormulario):
    """C1: ``GET estadias/{id}/egreso/formulario/``."""

    def test_sin_formulario_en_el_tipo_es_null(self):
        respuesta = self._formulario_get(self._alojar())
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json(), {"formulario": None})

    def test_devuelve_la_definicion_y_la_version_vigentes(self):
        diseno = self._con_formulario()
        respuesta = self._formulario_get(self._alojar())
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        formulario = respuesta.json()["formulario"]
        self.assertEqual(sorted(formulario), ["definicion", "requiere_archivo", "version"])
        self.assertEqual(formulario["version"], diseno.version)
        self.assertFalse(formulario["requiere_archivo"])
        textos = [c["texto"] for g in formulario["definicion"]["items"] for c in g.get("items", [])]
        self.assertIn("Cantidad de pertenencias", textos)

    def test_un_archivo_obligatorio_marca_requiere_archivo(self):
        self._con_formulario(constancia=True)
        self.assertTrue(self._formulario_get(self._alojar()).json()["formulario"]["requiere_archivo"])

    def test_una_firma_obligatoria_no_marca_requiere_archivo(self):
        self._con_formulario(firma=True)
        self.assertFalse(self._formulario_get(self._alojar()).json()["formulario"]["requiere_archivo"])

    def test_un_archivo_opcional_no_marca_requiere_archivo(self):
        self._con_formulario(constancia=False)
        self.assertFalse(self._formulario_get(self._alojar()).json()["formulario"]["requiere_archivo"])

    def test_estadia_ajena_o_inexistente_es_404(self):
        ajeno = self._dispositivo("Escuela 99", camas=2)
        respuesta = self._formulario_get(self._alojar(ajeno))
        self.assertEqual(respuesta.status_code, 404)
        inexistente = self._como(self.operador_sala).get(_url("estadia-egreso-formulario", 999999))
        self.assertEqual(inexistente.status_code, 404)
        self.assertEqual(respuesta.json(), inexistente.json())

    def test_sin_capacidad_de_egresar_es_403(self):
        respuesta = self._formulario_get(self._alojar(), usuario=self.solo_admite)
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(
            respuesta.json(),
            {"detail": "No tenés permiso para registrar egresos en este dispositivo.", "code": "SIN_PERMISO"},
        )


class EgresarConFormularioTests(BaseEgresoConFormulario):
    """C2: ``POST estadias/{id}/egresar/`` con ``formulario``."""

    def _con_envio(self, estadia, diseno, respuestas, **cambios):
        return self._egresar(estadia, formulario={"version": diseno.version, "respuestas": respuestas}, **cambios)

    def test_ok_egresa_y_guarda_las_respuestas(self):
        diseno = self._con_formulario()
        estadia = self._alojar()
        respuesta = self._con_envio(
            estadia, diseno, self._respuestas_ok(**{self._clave("Observaciones"): "Se llevó todo"})
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(respuesta.json()["ok"])
        estadia.refresh_from_db()
        self.assertEqual(estadia.estado, Estadia.Estado.EGRESADA)
        guardadas = RespuestasEgresoEstadia.objects.get(estadia=estadia)
        self.assertEqual(guardadas.diseno, diseno)
        self.assertEqual(guardadas.version, diseno.version)
        self.assertEqual(str(guardadas.respuestas[self._clave("Cantidad de pertenencias")]), "3")
        self.assertEqual(guardadas.respuestas[self._clave("Observaciones")], "Se llevó todo")

    def test_sin_el_bloque_formulario_sigue_siendo_409_egreso_con_formulario(self):
        self._con_formulario()
        estadia = self._alojar()
        respuesta = self._egresar(estadia)
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(
            respuesta.json(),
            {"detail": "Este egreso se registra desde el backoffice.", "code": "EGRESO_CON_FORMULARIO"},
        )
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_el_cuerpo_invalido_es_400_antes_que_el_formulario(self):
        diseno = self._con_formulario()
        estadia = self._alojar()
        respuesta = self._con_envio(estadia, diseno, self._respuestas_ok(), destino="  ")
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("destino", respuesta.json())
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_la_version_vieja_es_409_formulario_cambio_y_no_egresa(self):
        diseno = self._con_formulario()
        estadia = self._alojar()
        respuesta = self._egresar(
            estadia, formulario={"version": diseno.version - 1, "respuestas": self._respuestas_ok()}
        )
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(
            respuesta.json(),
            {"detail": "El formulario de egreso cambió. Volvé a cargarlo.", "code": "FORMULARIO_CAMBIO"},
        )
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_mandar_un_formulario_que_el_tipo_ya_no_tiene_es_409_formulario_cambio(self):
        estadia = self._alojar()
        respuesta = self._egresar(estadia, formulario={"version": 1, "respuestas": {}})
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(respuesta.json()["code"], "FORMULARIO_CAMBIO")
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_un_archivo_obligatorio_es_409_egreso_con_formulario(self):
        diseno = self._con_formulario(constancia=True)
        estadia = self._alojar()
        respuesta = self._con_envio(estadia, diseno, self._respuestas_ok())
        self.assertEqual(respuesta.status_code, 409, respuesta.content)
        self.assertEqual(
            respuesta.json(),
            {"detail": "Este egreso se registra desde el backoffice.", "code": "EGRESO_CON_FORMULARIO"},
        )
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_un_archivo_opcional_se_descarta(self):
        diseno = self._con_formulario(constancia=False)
        estadia = self._alojar()
        respuesta = self._con_envio(
            estadia, diseno, self._respuestas_ok(**{self._clave("Constancia"): {"archivo_adjunto": True}})
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        guardadas = RespuestasEgresoEstadia.objects.get(estadia=estadia)
        self.assertNotIn(self._clave("Constancia"), guardadas.respuestas)

    def test_un_obligatorio_vacio_es_400_con_claves_y_no_egresa(self):
        diseno = self._con_formulario()
        estadia = self._alojar()
        respuesta = self._con_envio(estadia, diseno, {self._clave("Observaciones"): "x"})
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        cuerpo = respuesta.json()
        self.assertEqual(cuerpo["code"], "VALIDACION")
        self.assertIn(self._clave("Cantidad de pertenencias"), cuerpo["claves"])
        self.assertIn("respuestas", cuerpo)
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)
        self.assertFalse(RespuestasEgresoEstadia.objects.exists())

    def _firma(self, contenido=None, **firmante):
        return {"firma": trazo(contenido), "firmante": {"nombre": "Ana Gómez", "dni": "30.111.222", **firmante}}

    def _archivos_en_disco(self):
        return [f for _raiz, _dirs, archivos in os.walk(self.media) for f in archivos]

    def test_egreso_con_firma_valida_guarda_el_firmante_y_el_archivo(self):
        diseno = self._con_formulario(firma=True)
        estadia = self._alojar()
        clave = self._clave("Firma de conformidad")
        respuesta = self._con_envio(estadia, diseno, self._respuestas_ok(**{clave: self._firma()}))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        estadia.refresh_from_db()
        self.assertEqual(estadia.estado, Estadia.Estado.EGRESADA)
        guardadas = RespuestasEgresoEstadia.objects.get(estadia=estadia)
        valor = guardadas.respuestas[clave]
        self.assertEqual(
            (valor["nombre"], valor["dni"], valor["archivo"]), ("Ana Gómez", "30111222", f"firma-{clave}.png")
        )
        self.assertTrue(valor["firmado"])
        adjunto = guardadas.adjuntos.get()
        self.assertEqual(adjunto.clave, clave)
        self.assertTrue(adjunto.archivo.name.endswith(".png"))
        self.assertEqual(len(self._archivos_en_disco()), 1)

    def test_firma_con_formato_invalido_es_400_con_claves_y_no_egresa(self):
        diseno = self._con_formulario(firma=True)
        estadia = self._alojar()
        clave = self._clave("Firma de conformidad")
        for malo in ("data:image/jpeg;base64,AAAA", "data:image/png;base64,@@@", trazo(b"<html>no soy png</html>")):
            with self.subTest(malo=malo[:40]):
                respuesta = self._con_envio(
                    estadia,
                    diseno,
                    self._respuestas_ok(**{clave: {"firma": malo, "firmante": self._firma()["firmante"]}}),
                )
                self.assertEqual(respuesta.status_code, 400, respuesta.content)
                self.assertEqual(respuesta.json()["code"], "VALIDACION")
                self.assertIn(clave, respuesta.json()["claves"])
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)
        self.assertEqual(self._archivos_en_disco(), [])

    def test_firma_demasiado_grande_es_400(self):
        diseno = self._con_formulario(firma=True)
        clave = self._clave("Firma de conformidad")
        grande = {"firma": "data:image/png;base64," + "A" * (2 * 1024 * 1024), "firmante": self._firma()["firmante"]}
        respuesta = self._con_envio(self._alojar(), diseno, self._respuestas_ok(**{clave: grande}))
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn("1 MB", respuesta.json()["claves"][clave])

    def test_firmante_sin_dni_es_400(self):
        diseno = self._con_formulario(firma=True)
        estadia = self._alojar()
        clave = self._clave("Firma de conformidad")
        respuesta = self._con_envio(estadia, diseno, self._respuestas_ok(**{clave: self._firma(dni="")}))
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn("DNI", respuesta.json()["claves"][clave])
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_firma_obligatoria_faltante_es_400_no_409(self):
        diseno = self._con_formulario(firma=True)
        estadia = self._alojar()
        respuesta = self._con_envio(estadia, diseno, self._respuestas_ok())
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertEqual(respuesta.json()["code"], "VALIDACION")
        self.assertIn(self._clave("Firma de conformidad"), respuesta.json()["claves"])
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_firma_opcional_sin_firmar_egresa(self):
        diseno = self._con_formulario(firma=False)
        respuesta = self._con_envio(self._alojar(), diseno, self._respuestas_ok())
        self.assertEqual(respuesta.status_code, 200, respuesta.content)

    def test_una_firma_en_un_campo_que_no_es_firma_no_escribe_archivos(self):
        diseno = self._con_formulario()
        clave = self._clave("Observaciones")
        respuesta = self._con_envio(self._alojar(), diseno, self._respuestas_ok(**{clave: self._firma()}))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(self._archivos_en_disco(), [])

    def test_si_falla_despues_de_guardar_la_firma_no_quedan_ni_estadia_ni_archivo(self):
        """Mutación: sin ``archivos_atomicos`` en la vista este test deja el PNG en el disco."""
        diseno = self._con_formulario(firma=True)
        estadia = self._alojar()
        clave = self._clave("Firma de conformidad")
        real = guardar_respuestas_egreso

        def guardar_y_caer(*args, **kwargs):
            real(*args, **kwargs)
            raise RuntimeError("se cayó")

        with mock.patch("programas.services.estadias.guardar_respuestas_egreso", side_effect=guardar_y_caer):
            with self.assertRaises(RuntimeError):
                self._con_envio(estadia, diseno, self._respuestas_ok(**{clave: self._firma()}))
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)
        self.assertFalse(RespuestasEgresoEstadia.objects.exists())
        self.assertEqual(self._archivos_en_disco(), [])

    def test_un_valor_invalido_es_400(self):
        diseno = self._con_formulario()
        estadia = self._alojar()
        respuesta = self._con_envio(estadia, diseno, {self._clave("Cantidad de pertenencias"): "muchas"})
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn(self._clave("Cantidad de pertenencias"), respuesta.json()["claves"])

    def test_si_falla_guardar_las_respuestas_la_estadia_sigue_activa(self):
        """Mutación: sin ``transaction.atomic()`` en ``egresar_con_formulario`` este test da EGRESADA."""
        diseno = self._con_formulario()
        estadia = self._alojar()
        with mock.patch("programas.services.estadias.guardar_respuestas_egreso", side_effect=RuntimeError("se cayó")):
            with self.assertRaises(RuntimeError):
                self._con_envio(estadia, diseno, self._respuestas_ok())
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)
        self.assertFalse(RespuestasEgresoEstadia.objects.exists())

    def test_sin_capacidad_el_403_va_antes_que_todo(self):
        diseno = self._con_formulario()
        respuesta = self._con_envio(self._alojar(), diseno, self._respuestas_ok(), usuario=self.solo_admite)
        self.assertEqual(respuesta.status_code, 403)

    def test_un_tipo_sin_formulario_egresa_como_siempre(self):
        estadia = self._alojar()
        respuesta = self._egresar(estadia)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertFalse(RespuestasEgresoEstadia.objects.exists())


class MotivosEgresoTests(BaseEstadias):
    def test_lista_solo_los_activos(self):
        respuesta = self._como(self.operador_sala).get(_url("motivos-egreso"))
        self.assertEqual(respuesta.status_code, 200)
        ids = [m["id"] for m in respuesta.json()]
        self.assertIn(self.motivo.pk, ids)
        self.assertNotIn(self.motivo_baja.pk, ids)
        self.assertEqual(sorted(respuesta.json()[0]), ["id", "nombre"])


class EgresarTests(BaseEstadias):
    def test_egreso_feliz(self):
        estadia = self._alojar()
        respuesta = self._egresar(estadia, pertenencias_devueltas=True, observaciones="Sin novedades")
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cuerpo = respuesta.json()
        self.assertTrue(cuerpo["ok"])
        self.assertEqual(self._plazas_del_mapa(cuerpo["mapa"])["C001"]["estado"], "disponible")
        estadia.refresh_from_db()
        self.assertEqual(estadia.estado, Estadia.Estado.EGRESADA)
        self.assertEqual(estadia.motivo, self.motivo)
        self.assertEqual(estadia.destino_egreso, "Domicilio de un familiar")
        self.assertTrue(estadia.pertenencias_devueltas)
        self.assertEqual(estadia.egresada_por, self.operador_sala)

    def test_el_motivo_es_obligatorio(self):
        estadia = self._alojar()
        respuesta = self._egresar(estadia, motivo_egreso_id=None)
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("motivo", respuesta.json())
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_un_motivo_dado_de_baja_se_rechaza(self):
        estadia = self._alojar()
        respuesta = self._egresar(estadia, motivo_egreso_id=self.motivo_baja.pk)
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("motivo", respuesta.json())

    def test_el_destino_es_obligatorio(self):
        estadia = self._alojar()
        respuesta = self._egresar(estadia, destino="  ")
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("destino", respuesta.json())
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_doble_egreso_es_400(self):
        estadia = self._alojar()
        self.assertEqual(self._egresar(estadia).status_code, 200)
        respuesta = self._egresar(estadia)
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("estado", respuesta.json())

    def test_estadia_de_otro_dispositivo_o_inexistente_es_404(self):
        """Mutación: sin el filtro de alcance de ``_estadia`` este test da 200 y el egreso se escribe."""
        ajeno = self._dispositivo("Escuela 99", camas=2)
        estadia = self._alojar(ajeno)
        respuesta = self._egresar(estadia)
        self.assertEqual(respuesta.status_code, 404)
        inexistente = self._como(self.operador_sala).post(
            _url("estadia-egresar", 999999), self._cuerpo_egreso(), format="json"
        )
        self.assertEqual(inexistente.status_code, 404)
        self.assertEqual(respuesta.json(), inexistente.json())
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_sin_dispositivo_egresar_es_403(self):
        estadia = self._alojar()
        respuesta = self._egresar(estadia, usuario=self.solo_admite)
        self.assertEqual(respuesta.status_code, 403)
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def _con_formulario_de_egreso(self):
        DisenoFormulario.objects.create(tipo_dispositivo=self.club.tipo, momento=MomentoFormulario.EGRESO)

    def test_un_tipo_con_formulario_de_egreso_es_409(self):
        estadia = self._alojar()
        self._con_formulario_de_egreso()
        respuesta = self._egresar(estadia)
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(
            respuesta.json(),
            {"detail": "Este egreso se registra desde el backoffice.", "code": "EGRESO_CON_FORMULARIO"},
        )
        estadia.refresh_from_db()
        self.assertTrue(estadia.activa)

    def test_sin_capacidad_de_egresar_el_403_va_antes_que_el_409(self):
        """Mutación: con el 409 antes del chequeo de capacidad, este test da 409."""
        estadia = self._alojar()
        self._con_formulario_de_egreso()
        respuesta = self._egresar(estadia, usuario=self.solo_admite)
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()["code"], "SIN_PERMISO")

    def test_egreso_de_una_estadia_sin_plaza_devuelve_mapa_nulo(self):
        estadia = self._alojar()
        Estadia.objects.filter(pk=estadia.pk).update(plaza=None)
        respuesta = self._egresar(estadia)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json(), {"ok": True, "mapa": None})


class CambiarPlazaTests(BaseEstadias):
    def _cambiar(self, estadia, plaza, usuario=None, **cambios):
        cuerpo = {"plaza_id": plaza.pk, "motivo": "Convivencia"}
        cuerpo.update(cambios)
        return self._como(usuario or self.operador_sala).post(
            _url("estadia-cambiar-plaza", estadia.pk), cuerpo, format="json"
        )

    def test_las_plazas_para_cambio_son_las_libres(self):
        estadia = self._alojar(codigo="C001")
        self._alojar(codigo="C002")
        respuesta = self._como(self.operador_sala).get(_url(PLAZAS_PARA_CAMBIO, estadia.pk))
        self.assertEqual(respuesta.status_code, 200)
        sectores = respuesta.json()["sectores"]
        self.assertEqual(sorted(sectores[0]), ["id", "nombre", "plazas"])
        self.assertEqual([p["codigo"] for p in sectores[0]["plazas"]], ["C003", "C004"])
        self.assertEqual(sorted(sectores[0]["plazas"][0]), ["codigo", "id", "tipo"])

    def test_cambio_feliz(self):
        estadia = self._alojar(codigo="C001")
        destino = Plaza.objects.get(sector__dispositivo=self.club, codigo="C003")
        respuesta = self._cambiar(estadia, destino)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cuerpo = respuesta.json()
        self.assertTrue(cuerpo["ok"])
        plazas = self._plazas_del_mapa(cuerpo["mapa"])
        self.assertEqual(plazas["C001"]["estado"], "disponible")
        self.assertEqual(plazas["C003"]["estado"], "ocupada")
        estadia.refresh_from_db()
        self.assertEqual(estadia.plaza_id, destino.pk)

    def test_plaza_ocupada_es_400(self):
        estadia = self._alojar(codigo="C001")
        self._alojar(codigo="C002")
        ocupada = Plaza.objects.get(sector__dispositivo=self.club, codigo="C002")
        respuesta = self._cambiar(estadia, ocupada)
        self.assertEqual(respuesta.status_code, 400)
        estadia.refresh_from_db()
        self.assertNotEqual(estadia.plaza_id, ocupada.pk)

    def test_el_motivo_es_obligatorio(self):
        estadia = self._alojar()
        libre = Plaza.objects.get(sector__dispositivo=self.club, codigo="C003")
        respuesta = self._cambiar(estadia, libre, motivo="")
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("motivo", respuesta.json())

    def test_una_plaza_de_otro_dispositivo_es_400(self):
        estadia = self._alojar()
        ajena = Plaza.objects.get(sector__dispositivo=self._dispositivo("Escuela 7", camas=1))
        respuesta = self._cambiar(estadia, ajena)
        self.assertEqual(respuesta.status_code, 400)

    def test_estadia_ajena_es_404_y_sin_admitir_es_403(self):
        ajeno = self._dispositivo("Escuela 88", camas=2)
        en_ajeno = self._alojar(ajeno)
        libre = Plaza.objects.filter(sector__dispositivo=ajeno).exclude(pk=en_ajeno.plaza_id).get()
        self.assertEqual(self._cambiar(en_ajeno, libre).status_code, 404)
        self.assertEqual(self._como(self.operador_sala).get(_url(PLAZAS_PARA_CAMBIO, en_ajeno.pk)).status_code, 404)

        propia = self._alojar()
        # Abre el módulo (admite en otro dispositivo) pero en el del test solo ve y egresa: SIN_PERMISO, no SIN_MODULO.
        sin_admitir = self._guardia("sin_admitir", ["dispositivo.ver", "dispositivo.admitir"], [ajeno])
        sin_admitir = self._sumar_rol(
            sin_admitir, ["dispositivo.ver", "dispositivo.egresar"], self.dispositivos, [self.club]
        )
        destino = Plaza.objects.get(sector__dispositivo=self.club, codigo="C004")
        respuesta = self._cambiar(propia, destino, usuario=sin_admitir)
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()["code"], "SIN_PERMISO")
        respuesta = self._como(sin_admitir).get(_url(PLAZAS_PARA_CAMBIO, propia.pk))
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()["code"], "SIN_PERMISO")

    def test_un_destino_de_un_tipo_que_el_dispositivo_ya_no_admite_es_400(self):
        """Mutación: sin validar contra ``plazas_para_ingresar`` el cambio entra (200)."""
        estadia = self._alojar(codigo="C001")
        destino = Plaza.objects.get(sector__dispositivo=self.club, codigo="C003")
        tipo = self.club.tipo
        tipo.tipos_plaza_admitidos = [Plaza.Tipo.CUPO]
        tipo.save()
        respuesta = self._cambiar(estadia, destino)
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("plaza_id", respuesta.json())
        estadia.refresh_from_db()
        self.assertNotEqual(estadia.plaza_id, destino.pk)

    def test_una_estadia_sin_plaza_se_asigna_sin_motivo_y_devuelve_el_mapa(self):
        estadia = self._alojar(codigo="C001")
        Estadia.objects.filter(pk=estadia.pk).update(plaza=None)
        estadia.refresh_from_db()
        destino = Plaza.objects.get(sector__dispositivo=self.club, codigo="C003")
        respuesta = self._como(self.operador_sala).post(
            _url("estadia-cambiar-plaza", estadia.pk), {"plaza_id": destino.pk}, format="json"
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(self._plazas_del_mapa(respuesta.json()["mapa"])["C003"]["estado"], "ocupada")
        estadia.refresh_from_db()
        self.assertEqual(estadia.plaza_id, destino.pk)
