"""Importación de personas por Excel, 4/7 (#1474): el alta de los casos."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.db import OperationalError, connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from legajos.models import Ciudadano
from programas.models import (
    FilaImportacion,
    Formulario,
    ImportacionRelevamiento,
    PreguntaGlobal,
    Relevamiento,
    TipoCampo,
)
from programas.services import alta_importacion, marca_importacion
from programas.services.alta_importacion import confirmar, correr, reanudar
from programas.services.becas import registrar_traza
from programas.services.eliminacion import EliminacionBloqueada, eliminar, mensaje_bloqueo
from programas.services.marca_de_caso import TRAZAS_EN_PANTALLA
from programas.services.padron import cargar_padron
from programas.services.validacion_importacion import SIN_SENAL
from programas.tests.test_importacion_validacion import BaseValidacion

Estado = ImportacionRelevamiento.Estado


class BaseAlta(BaseValidacion):
    def setUp(self):
        Relevamiento.objects.filter(pk=self.publico.pk).update(cupo_maximo=100)
        self.publico.refresh_from_db()
        self.quien_confirma = User.objects.create_user("confirma")

    def _confirmar(self, importacion, ejecutor=lambda trabajo: trabajo()):
        with self.captureOnCommitCallbacks(execute=True):
            resultado = confirmar(importacion, self.quien_confirma, ejecutor=ejecutor)
        resultado.refresh_from_db()
        return resultado

    def _importar(self, personas):
        importacion = self._confirmar(self._validar(personas))
        self.assertEqual(importacion.estado, Estado.TERMINADA, importacion.errores)
        return importacion

    def _casos(self):
        return Formulario.objects.filter(relevamiento=self.publico).order_by("numero")


class AltaTests(BaseAlta):
    def test_crea_un_caso_enviado_por_fila_y_no_deja_datos_leidos(self):
        importacion = self._importar(self._personas(23, celular="3624111111"))

        casos = list(self._casos())
        self.assertEqual(len(casos), 23)
        self.assertEqual({caso.estado for caso in casos}, {Formulario.Estado.ENVIADO})
        self.assertEqual({caso.created_by for caso in casos}, {self.quien_confirma})
        self.assertEqual({caso.celular for caso in casos}, {"3624111111"})
        self.assertFalse(any(caso.conflicto_duplicado or caso.validado_renaper for caso in casos))
        self.assertTrue(all(marca_importacion.es_importado(caso.pk) for caso in casos))
        self.assertTrue(all(caso.definicion["items"] and caso.capturado_en for caso in casos))
        self.assertEqual((importacion.procesadas, importacion.cupo_ampliado), (23, 0))
        self.assertIsNotNone(importacion.terminada_en)
        self.assertIsNone(importacion.clave_en_curso)
        self.assertFalse(FilaImportacion.objects.exists())
        self.publico.refresh_from_db()
        self.assertEqual(self.publico.estado, Relevamiento.Estado.EN_CURSO)

    def test_el_legajo_se_vincula_o_se_crea_aunque_el_relevamiento_sea_publico(self):
        """RN-11: la regla del link público (Cambio 665) es para lo que se carga sin sesión."""
        existente = Ciudadano.objects.create(dni="30000001", nombre="Ana", apellido="Pérez")

        self._importar(self._personas(2, celular="3624111111"))

        self.assertEqual([caso.ciudadano.dni for caso in self._casos()], ["30000001", "30000002"])
        existente.refresh_from_db()
        self.assertEqual((existente.apellido, existente.telefono), ("Pérez", "3624111111"))
        self.assertEqual(Ciudadano.objects.get(dni="30000002").apellido, "Paz")
        primero = self._casos().first()
        self.assertIn(
            "Del Excel importado: El apellido del Excel es «Paz» y en el legajo figura «Pérez».",
            primero.observaciones_carga,
        )

    def test_la_identidad_del_padron_manda_sobre_el_excel(self):
        cargar_padron(
            self.convocatoria, None, [{"dni": "30000001", "sexo": "F", "nombre": "Anabel", "apellido": "Paz"}]
        )

        self._importar(self._personas(1))

        caso = self._casos().get()
        self.assertEqual((caso.validado_renaper, caso.origen_validacion), (True, "padron"))
        self.assertEqual(caso.ciudadano.nombre, "Anabel")
        self.assertEqual(str(caso.ciudadano.fecha_nacimiento), "1991-03-14")
        nombre = PreguntaGlobal.objects.get(origen="legajo", vinculo="nombre")
        self.assertEqual(caso.respuestas[f"pg-{nombre.pk}"], "Anabel")

    def test_respuestas_y_observaciones(self):
        """CA-9."""
        numero = self._pregunta("Hijos", TipoCampo.INT)
        fecha = self._pregunta("Turno", TipoCampo.DATE)

        self._importar(self._personas(1, **{numero: "abc", fecha: "mañana"}))

        caso = self._casos().get()
        self.assertEqual(caso.respuestas[numero], "abc")
        self.assertEqual(caso.data["globales"][numero.removeprefix("pg-")], "abc")
        self.assertIn("«Hijos» esperaba un número", caso.observaciones_carga)
        self.assertIn("Del Excel importado: «Turno»: Se descartó «mañana».", caso.observaciones_carga)

    def test_el_contacto_se_guarda_aunque_el_formulario_no_lo_pregunte(self):
        PreguntaGlobal.objects.filter(origen="legajo", vinculo__in=["telefono", "email"]).update(activo=False)

        self._importar(self._personas(1, celular="3624111111", email_contacto="ana@example.com"))

        caso = self._casos().get()
        self.assertEqual((caso.celular, caso.email_contacto), ("3624111111", "ana@example.com"))
        self.assertEqual(caso.ciudadano.telefono, "3624111111")

    def test_apoderado(self):
        self._importar(
            self._personas(
                1,
                fecha_nacimiento="14/03/2015",
                apoderado_dni="20.111.222",
                apoderado_nombre="Eva",
                apoderado_apellido="Paz",
                apoderado_genero="F",
                apoderado_fecha_nacimiento="01/01/1970",
            )
        )

        caso = self._casos().get()
        self.assertEqual(caso.apoderado_ciudadano.dni, "20111222")
        self.assertEqual(str(caso.apoderado_fecha_nacimiento), "1970-01-01")

    def test_el_detalle_dice_quien_lo_importo_y_cuando(self):
        importacion = self._importar(self._personas(1))
        (caso,) = self._casos()
        admin = User.objects.create_superuser("admin-leyenda", password="x")
        self.client.force_login(admin)
        url = reverse("becas:formulario_detalle", args=[caso.pk])
        leyenda = f"Importado por {importacion.usuario.username} el {timezone.localdate():%d/%m/%Y}"

        self.assertContains(self.client.get(url), leyenda)
        # La marca es la traza más vieja: con muchas ediciones encima no se pierde.
        registrar_traza(caso, admin, [("Celular", str(n), str(n + 1)) for n in range(TRAZAS_EN_PANTALLA)])
        self.assertContains(self.client.get(url), leyenda)
        self.quien_confirma.delete()
        self.assertContains(self.client.get(url), "Importado por un usuario eliminado el")

    def test_amplia_el_cupo_solo_en_lo_que_falta(self):
        """CA-7."""
        Relevamiento.objects.filter(pk=self.publico.pk).update(cupo_maximo=20)

        importacion = self._importar(self._personas(25))

        self.publico.refresh_from_db()
        self.assertEqual((self.publico.cupo_maximo, importacion.cupo_ampliado), (25, 5))

    def test_un_lote_no_crece_en_consultas_con_el_archivo(self):
        medidas = []
        for cantidad, desde in ((10, 0), (30, 100)):
            personas = [{**p, "dni": str(int(p["dni"]) + desde)} for p in self._personas(cantidad)]
            importacion = self._confirmar(self._validar(personas), ejecutor=lambda trabajo: None)
            foto = alta_importacion.foto_definicion(self.publico)
            with CaptureQueriesContext(connection) as consultas:
                alta_importacion._crear_lote(importacion.pk, foto)
            medidas.append(len(consultas))
            correr(importacion.pk)
        self.assertEqual(medidas[0], medidas[1])


class CorteTests(BaseAlta):
    def _cortada(self, cantidad=25):
        """Una importación que se cayó después del primer lote."""
        importacion = self._confirmar(self._validar(self._personas(cantidad)), ejecutor=lambda trabajo: None)
        original = alta_importacion._crear_lote
        llamadas = []

        def se_cae(*args):
            llamadas.append(1)
            if len(llamadas) == 2:
                raise RuntimeError("pod reciclado")
            return original(*args)

        with (
            patch.object(alta_importacion, "_crear_lote", side_effect=se_cae),
            self.assertLogs(alta_importacion.logger, "ERROR"),
        ):
            correr(importacion.pk)
        importacion.refresh_from_db()
        return importacion

    def test_se_reanuda_sin_duplicar(self):
        """RF-9."""
        importacion = self._cortada()
        self.assertEqual((importacion.estado, importacion.procesadas), (Estado.EN_CURSO, 10))
        self.assertEqual(self._casos().count(), 10)

        self.assertFalse(reanudar(importacion), "todavía da señales")
        ImportacionRelevamiento.objects.filter(pk=importacion.pk).update(latido=timezone.now() - SIN_SENAL)
        self.assertTrue(reanudar(importacion, ejecutor=lambda trabajo: trabajo()))

        importacion.refresh_from_db()
        self.assertEqual((importacion.estado, importacion.procesadas), (Estado.TERMINADA, 25))
        self.assertEqual(self._casos().count(), 25)
        self.assertEqual(self._casos().values("ciudadano").distinct().count(), 25)
        self.assertFalse(reanudar(importacion))

    def test_un_lote_a_medias_no_deja_nada(self):
        importacion = self._confirmar(self._validar(self._personas(5)), ejecutor=lambda trabajo: None)
        with (
            patch.object(alta_importacion, "resolver_ciudadano_offline", side_effect=[None, RuntimeError("x")]),
            self.assertLogs(alta_importacion.logger, "ERROR"),
        ):
            correr(importacion.pk)

        self.assertEqual(self._casos().count(), 0)
        importacion.refresh_from_db()
        self.assertEqual((importacion.estado, importacion.procesadas), (Estado.EN_CURSO, 0))

    def test_un_error_de_la_base_se_reintenta(self):
        importacion = self._confirmar(self._validar(self._personas(5)), ejecutor=lambda trabajo: None)
        original = alta_importacion._crear_lote
        with (
            patch.object(alta_importacion, "ESPERA_ENTRE_INTENTOS", 0),
            patch.object(alta_importacion, "close_old_connections"),
            patch.object(alta_importacion, "_crear_lote", side_effect=self._primero_falla(original)),
            self.assertLogs(alta_importacion.logger, "WARNING"),
        ):
            correr(importacion.pk)

        self.assertEqual(self._casos().count(), 5)

    @staticmethod
    def _primero_falla(original):
        fallas = [OperationalError("lock")]

        def lote(*args):
            if fallas:
                raise fallas.pop()
            return original(*args)

        return lote

    def test_un_dni_que_entro_por_otro_canal_queda_como_conflicto(self):
        """CA-12b."""
        importacion = self._confirmar(self._validar(self._personas(3)), ejecutor=lambda trabajo: None)
        Formulario.objects.create(relevamiento=self.territorial, datos_identificacion={"dni": "30000002"})

        correr(importacion.pk)

        previo = Formulario.objects.get(relevamiento=self.territorial)
        self.assertEqual([caso.conflicto_duplicado for caso in self._casos()], [False, True, False])
        self.assertEqual([caso.duplicado_de for caso in self._casos()], [None, previo, None])

        # El revisor lo tiene que poder abrir y resolver: sin el caso previo quedaba trabado.
        self.client.force_login(User.objects.create_superuser("revisa"))
        caso = self._casos()[1]
        self.assertEqual(self.client.get(reverse("becas:formulario_detalle", args=[caso.pk])).status_code, 200)
        self.client.post(
            reverse("becas:formulario_resolver_duplicado", args=[caso.pk]), {"decision": "conservar_previo"}
        )
        caso.refresh_from_db()
        self.assertEqual(caso.estado, Formulario.Estado.RECHAZADO)

    def test_mientras_corre_no_se_puede_eliminar_el_relevamiento(self):
        Relevamiento.objects.filter(pk=self.publico.pk).update(estado=Relevamiento.Estado.ASIGNADO)
        self._confirmar(self._validar(self._personas(1)), ejecutor=lambda trabajo: None)

        with self.assertRaises(EliminacionBloqueada) as ctx:
            eliminar(self.publico, self.usuario)

        self.assertIn("importación de personas en curso", mensaje_bloqueo(ctx.exception, "el relevamiento"))


class ConfirmarTests(BaseAlta):
    def test_si_algo_cambio_se_cancela_entera(self):
        """CA-10."""
        importacion = self._validar(self._personas(3))
        archivo = importacion.archivo.name
        Formulario.objects.create(relevamiento=self.territorial, datos_identificacion={"dni": "30000002"})

        importacion = self._confirmar(importacion)

        self.assertEqual(importacion.estado, Estado.CON_ERRORES)
        self.assertEqual([error["fila"] for error in importacion.errores], [4])
        self.assertFalse(self._casos().exists() or FilaImportacion.objects.exists())
        self.assertFalse(importacion._meta.get_field("archivo").storage.exists(archivo))

    def test_no_se_confirma_dos_veces_ni_fuera_de_periodo(self):
        importacion = self._validar(self._personas(1))
        Relevamiento.objects.filter(pk=self.publico.pk).update(fecha_hasta=timezone.now() - timedelta(hours=1))
        with self.assertRaisesMessage(ValidationError, "fuera de su período"):
            confirmar(importacion, self.usuario)
        importacion.refresh_from_db()
        self.assertEqual(importacion.estado, Estado.LISTA)

        Relevamiento.objects.filter(pk=self.publico.pk).update(fecha_hasta=timezone.now() + timedelta(days=1))
        self._confirmar(importacion)
        with self.assertRaisesMessage(ValidationError, "no está lista"):
            confirmar(importacion, self.usuario)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class CorreoTests(BaseAlta):
    def _personas_con_un_correo(self):
        personas = self._personas(3)
        personas[0]["email_contacto"] = "ana@example.com"
        return personas

    def test_comprobante_solo_a_quien_tiene_correo_y_si_el_relevamiento_avisa(self):
        """RN-12."""
        Relevamiento.objects.filter(pk=self.publico.pk).update(confirmar_por_email=True)

        self._importar(self._personas_con_un_correo())

        self.assertEqual([m.to for m in mail.outbox], [["ana@example.com"]])

    def test_sin_el_aviso_activado_no_sale_ninguno(self):
        Relevamiento.objects.filter(pk=self.publico.pk).update(confirmar_por_email=False)

        self._importar(self._personas_con_un_correo())

        self.assertEqual(mail.outbox, [])
