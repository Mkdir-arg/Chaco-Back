"""Formulario «Crear edificio» en «Vincular edificio» y en la ficha del edificio (Cambio 625, PR 3).

El modal pide al servidor la sección del tipo al elegir el edificio (mismo alcance que vincular); la vista de
vincular pasa el formulario al servicio y devuelve sus errores en su campo; y la ficha del edificio lee lo que
respondió cada institución **que quien mira alcanza**, con un costo fijo de consultas.
"""

import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import tag
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from programas.models import (
    AdjuntoRespuestaAltaEdificio,
    DisenoFormulario,
    Dispositivo,
    Edificio,
    InspeccionEdificio,
    MiembroEquipoDispositivo,
    RespuestasAltaEdificio,
    Sector,
)
from programas.services.inspecciones import crear_inspeccion, registrar_resultado
from programas.tests.test_dispositivos_formulario_alta import _presupuesto
from programas.tests.test_dispositivos_formulario_edificio import PDF, _BaseEdificio, _pdfs_en_media
from programas.tests.test_dispositivos_inspecciones import TODAS_DE_DISPOSITIVOS, _foto

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
MENSAJE_CAMBIO = "El formulario del edificio cambió mientras estaba abierto: recargá la página y completalo."


class _BaseVincular(_BaseEdificio):
    """El parador (``self.a``) quiere sumarse a un edificio que ya ocupa el CIS."""

    def setUp(self):
        super().setUp()
        self.ajeno = Edificio.objects.create(codigo="ED-EXTERNO", nombre="Edificio del CIS")
        self.ajeno.dispositivos.add(self.cis)

    def _contrato(self):
        if not self.diseno_ed.pk:
            return {}
        version = DisenoFormulario.objects.get(pk=self.diseno_ed.pk).version
        return {"formulario_tipo_diseno": str(self.diseno_ed.pk), "formulario_tipo_version": str(version)}

    def _url_vincular(self, dispositivo=None):
        return reverse("dispositivos:edificio_vincular", args=[(dispositivo or self.a).pk])

    def _url_formulario(self, dispositivo=None):
        return reverse("dispositivos:edificio_formulario", args=[(dispositivo or self.a).pk])

    def _seccion(self, edificio, dispositivo=None, cliente=None, **extra):
        parametros = {"edificio": edificio.pk if hasattr(edificio, "pk") else edificio}
        return (cliente or self.client).get(self._url_formulario(dispositivo), parametros, **AJAX, **extra)

    def _datos(self, edificio, respuestas=None, archivos=None, contrato=True):
        datos = {"edificio": edificio.pk, **(self._contrato() if contrato else {})}
        for item, valor in {**(respuestas or {}), **(archivos or {})}.items():
            datos[f"formulario-{item.clave}"] = valor
        return datos

    def _post(self, datos, dispositivo=None):
        return self.client.post(self._url_vincular(dispositivo), datos, **AJAX)

    def _errores(self, respuesta):
        return json.loads(respuesta.content)["errors"]

    def _editor_del_geriatrico(self, *tambien):
        editor = self._usuario(
            "editor_geriatrico", ("dispositivo.editar", "dispositivo.ver"), [self.geriatrico, *tambien]
        )
        cliente = self.client_class()
        cliente.force_login(editor)
        return cliente


class SeccionDelModalTests(_BaseVincular):
    def test_devuelve_la_seccion_del_tipo_con_sus_ocultos(self):
        respuesta = self._seccion(self.ajeno)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Superficie cubierta")
        self.assertContains(respuesta, f'name="formulario_tipo_diseno" value="{self.diseno_ed.pk}"')

    def test_sin_formulario_en_el_tipo_la_seccion_viene_vacia(self):
        self.diseno_ed.delete()
        respuesta = self._seccion(self.ajeno)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.content.decode().strip(), "")

    def test_el_modal_trae_el_contenedor_y_el_multipart(self):
        url = reverse("dispositivos:detalle", args=[self.a.pk])
        html = self.client.get(f"{url}?tab=infraestructura&edificio=vincular").content.decode()
        self.assertIn("data-formulario-tipo-vincular", html)
        self.assertIn(self._url_formulario(), html)
        self.assertIn('enctype="multipart/form-data"', html)

    def test_si_la_institucion_ya_respondio_sobre_ese_edificio_lo_precarga(self):
        """Mutación: si la vista pidiera el formulario sin el edificio, no precarga el 777."""
        RespuestasAltaEdificio.objects.create(
            edificio=self.ajeno,
            dispositivo=self.a,
            diseno=self.diseno_ed,
            respuestas={self.superficie.clave: 777},
            definicion={},
        )
        self.assertIn('value="777"', self._seccion(self.ajeno).content.decode())

    def test_no_precarga_lo_que_respondio_otra_institucion(self):
        RespuestasAltaEdificio.objects.create(
            edificio=self.ajeno,
            dispositivo=self.cis,
            diseno=self.diseno_ed,
            respuestas={self.superficie.clave: 555},
            definicion={},
        )
        self.assertNotIn('value="555"', self._seccion(self.ajeno).content.decode())

    def test_institucion_ajena_da_404(self):
        """Mutación: con `get_object_or_404(Dispositivo, pk=pk)` (sin el alcance) devuelve 200."""
        # El edificio del CIS está en su alcance; la institución (el parador) no.
        cliente = self._editor_del_geriatrico(self.cis)
        self.assertEqual(self._seccion(self.ajeno, self.a, cliente).status_code, 404)

    def test_edificio_fuera_de_alcance_da_404(self):
        """Mutación: con `get_object_or_404(Edificio, pk=…)` (sin `edificios_vinculables`) devuelve 200."""
        cliente = self._editor_del_geriatrico()
        # El editor alcanza el predio compartido con el parador, no el del CIS.
        self.assertEqual(self._seccion(self.ajeno, self.geriatrico, cliente).status_code, 404)
        self.assertEqual(self._seccion(self.predio, self.geriatrico, cliente).status_code, 404)  # ya lo ocupa

    def test_edificio_ya_ocupado_inexistente_o_mal_formado_da_404(self):
        self.assertEqual(self._seccion(self.predio).status_code, 404)  # el parador ya lo ocupa
        self.assertEqual(self._seccion(999999).status_code, 404)
        self.assertEqual(self._seccion("abc").status_code, 404)

    def test_edificio_inactivo_da_404(self):
        Edificio.objects.filter(pk=self.ajeno.pk).update(activo=False)
        self.assertEqual(self._seccion(self.ajeno).status_code, 404)

    def test_institucion_cerrada_da_404(self):
        Dispositivo.objects.filter(pk=self.a.pk).update(estado=Dispositivo.Estado.CERRADO)
        self.assertEqual(self._seccion(self.ajeno).status_code, 404)

    def test_quien_solo_tiene_alcance_de_edificios_no_la_recibe(self):
        """Mutación: sin `puede_editar_legajo` en la vista, el miembro con alcance «Edificios» recibe la sección
        (RN5: sumar un edificio a la institución es del legajo)."""
        # Con alcance pleno en el CIS ve el edificio del CIS; en el parador solo el suyo (alcance «Edificios»).
        miembro = self._usuario("miembro_edificios", ("dispositivo.editar", "dispositivo.ver"), [self.a, self.cis])
        fila = MiembroEquipoDispositivo.objects.get(usuario=miembro, dispositivo=self.a)
        fila.alcance = MiembroEquipoDispositivo.Alcance.EDIFICIOS
        fila.save(update_fields=["alcance"])
        fila.edificios.set([self.predio])
        cliente = self.client_class()
        cliente.force_login(miembro)
        self.assertEqual(self._seccion(self.ajeno, cliente=cliente).status_code, 404)

    def test_quien_no_puede_editar_en_el_programa_no_la_recibe(self):
        mira = self._usuario("mira_parador", ("dispositivo.ver",), [self.a])
        cliente = self.client_class()
        cliente.force_login(mira)
        self.assertEqual(self._seccion(self.ajeno, cliente=cliente).status_code, 403)

    def test_solo_get(self):
        respuesta = self.client.post(self._url_formulario(), {"edificio": self.ajeno.pk})
        self.assertEqual(respuesta.status_code, 405)


class VincularConFormularioTests(_BaseVincular):
    def test_obligatorio_vacio_no_vincula_ni_deja_archivo(self):
        """Mutación: sin `errores_completos` (o sin `formulario=`) el vínculo pasa o el error no sale en el campo."""
        antes = _pdfs_en_media()
        pdf = SimpleUploadedFile("plano.pdf", PDF, content_type="application/pdf")
        respuesta = self._post(self._datos(self.ajeno, {self.rampa: "Sí"}, {self.plano: pdf}))  # falta superficie
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn(self.superficie.clave, self._errores(respuesta))
        self.assertFalse(self.ajeno.dispositivos.filter(pk=self.a.pk).exists())
        self.assertFalse(AdjuntoRespuestaAltaEdificio.objects.exists())
        self.assertEqual(_pdfs_en_media(), antes)

    def test_completo_vincula_y_guarda_las_respuestas_de_esa_institucion(self):
        """Mutación: sin `formulario=` en `EdificioVincularView.ejecutar`, el servicio responde «falta» y no vincula."""
        pdf = SimpleUploadedFile("plano.pdf", PDF, content_type="application/pdf")
        respuesta = self._post(self._datos(self.ajeno, {self.superficie: "90", self.rampa: "Sí"}, {self.plano: pdf}))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(self.ajeno.dispositivos.filter(pk=self.a.pk).exists())
        fila = RespuestasAltaEdificio.objects.get(edificio=self.ajeno, dispositivo=self.a)
        self.assertEqual(fila.respuestas[self.superficie.clave], 90)
        self.assertTrue(AdjuntoRespuestaAltaEdificio.objects.filter(respuestas=fila).exists())
        self.assertFalse(RespuestasAltaEdificio.objects.filter(dispositivo=self.cis).exists())

    def test_sin_formulario_en_el_tipo_vincula_como_siempre(self):
        self.diseno_ed.delete()
        respuesta = self._post(self._datos(self.ajeno))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(self.ajeno.dispositivos.filter(pk=self.a.pk).exists())
        self.assertFalse(RespuestasAltaEdificio.objects.exists())

    def test_sin_edificio_elegido_el_error_es_el_del_campo(self):
        respuesta = self._post({})
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(list(self._errores(respuesta)), ["edificio"])

    def test_con_el_formulario_cambiado_no_vincula_y_pide_recargar(self):
        """Mutación: sin `formulario_del_tipo_cambio` en `errores_adicionales`, vincula o no pide recargar."""
        datos = self._datos(self.ajeno, {self.superficie: "90", self.rampa: "No"})
        datos["formulario_tipo_version"] = "999"
        respuesta = self._post(datos)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(self._errores(respuesta)["__all__"], [MENSAJE_CAMBIO])
        self.assertFalse(self.ajeno.dispositivos.filter(pk=self.a.pk).exists())

    def test_un_formulario_nuevo_con_el_modal_abierto_sin_seccion_pide_recargar(self):
        datos = self._datos(self.ajeno, contrato=False)  # el modal se abrió cuando el tipo no tenía formulario
        respuesta = self._post(datos)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(self._errores(respuesta)["__all__"], [MENSAJE_CAMBIO])

    def test_el_edificio_ajeno_al_alcance_da_404(self):
        cliente = self._editor_del_geriatrico()
        respuesta = cliente.post(self._url_vincular(self.geriatrico), self._datos(self.ajeno), **AJAX)
        self.assertEqual(respuesta.status_code, 404)

    def test_desvincular_y_volver_a_vincular_precarga_y_actualiza(self):
        self._post(self._datos(self.ajeno, {self.superficie: "90", self.rampa: "No"}))
        self.client.post(reverse("dispositivos:edificio_desvincular", args=[self.a.pk, self.ajeno.pk]), {}, **AJAX)
        self.assertTrue(RespuestasAltaEdificio.objects.filter(edificio=self.ajeno, dispositivo=self.a).exists())
        self.assertIn('value="90"', self._seccion(self.ajeno).content.decode())
        respuesta = self._post(self._datos(self.ajeno, {self.superficie: "95", self.rampa: "No"}))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        fila = RespuestasAltaEdificio.objects.get(edificio=self.ajeno, dispositivo=self.a)
        self.assertEqual(fila.respuestas[self.superficie.clave], 95)


class FichaDelEdificioTests(_BaseEdificio):
    """La sección «Formularios del edificio» de la ficha: un bloque por institución, solo las del alcance."""

    def setUp(self):
        super().setUp()
        self.b = self.geriatrico
        # `self.predio` lo comparten el parador y el geriátrico (mismo tipo, mismo formulario).
        self.edificio = self.predio
        self._responder(self.a, 4321)
        self._responder(self.b, 8765)
        self.url = reverse("dispositivos:edificio_detalle", args=[self.edificio.pk])
        # Ve el edificio y la institución del geriátrico, no la del parador, aunque compartan el predio.
        self.admin_ficha = self._usuario("admin_ficha", (*TODAS_DE_DISPOSITIVOS, "edificio.ver"))
        self.cliente_admin = self._cliente(self.admin_ficha)
        self.del_geriatrico = self._usuario("ve_geriatrico", ("edificio.ver", "dispositivo.ver"), [self.geriatrico])

    def _responder(self, dispositivo, superficie, con_archivo=False):
        fila = RespuestasAltaEdificio.objects.create(
            edificio=self.edificio,
            dispositivo=dispositivo,
            diseno=self.diseno_ed,
            respuestas={self.superficie.clave: superficie, self.rampa.clave: "Sí" if con_archivo else "No"},
            definicion=self._foto(),
            version=self.diseno_ed.version,
        )
        if con_archivo:
            adjunto = AdjuntoRespuestaAltaEdificio(
                respuestas=fila,
                clave=self.plano.clave,
                archivo=SimpleUploadedFile(f"plano-{dispositivo.pk}.pdf", PDF, content_type="application/pdf"),
            )
            adjunto.save()
            fila.respuestas[self.plano.clave] = adjunto.archivo.name
            fila.save(update_fields=["respuestas"])
            return fila, adjunto
        return fila, None

    def _foto(self):
        from programas.services.respuestas_dispositivo import foto_vigente

        return foto_vigente(self.diseno_ed)

    def _cliente(self, usuario):
        cliente = self.client_class()
        cliente.force_login(usuario)
        return cliente

    def test_el_administrador_ve_el_bloque_de_cada_institucion(self):
        html = self.cliente_admin.get(self.url).content.decode()
        self.assertIn("Formularios del edificio", html)
        self.assertIn("4321", html)
        self.assertIn("8765", html)
        self.assertIn(self.a.nombre, html)
        self.assertIn(self.b.nombre, html)

    def test_cada_uno_ve_solo_lo_de_las_instituciones_a_su_alcance(self):
        """Mutación: si el lector no se acotara a `instituciones`, quien solo ve el geriátrico vería el 4321 del parador."""
        respuesta = self._cliente(self.del_geriatrico).get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        self.assertIn("8765", html)
        self.assertNotIn("4321", html)
        ficha = respuesta.context["ficha"]
        self.assertEqual([g["institucion"]["pk"] for g in ficha["formularios"]], [self.b.pk])

    def test_el_miembro_con_alcance_de_otro_edificio_no_ve_el_bloque_de_su_institucion(self):
        """Mutación: sin el filtro por edificio de `formularios_de_edificio`, este miembro ve el 4321 de su institución
        (la misma regla que `/media/`: llega a la ficha por el geriátrico, pero su alcance en el parador es otro edificio)."""
        otro = Edificio.objects.create(codigo="ED-OTRO", nombre="Otro")
        otro.dispositivos.add(self.a)
        miembro = self._usuario("miembro_otro_edificio", ("edificio.ver", "dispositivo.ver"), [self.a, self.b])
        fila = MiembroEquipoDispositivo.objects.get(usuario=miembro, dispositivo=self.a)
        fila.alcance = MiembroEquipoDispositivo.Alcance.EDIFICIOS
        fila.save(update_fields=["alcance"])
        fila.edificios.set([otro])
        cliente = self._cliente(miembro)
        respuesta = cliente.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        self.assertIn("8765", html)
        self.assertNotIn("4321", html)
        # Control positivo: con el edificio en su alcance, ve el bloque.
        fila.edificios.set([self.edificio])
        respuesta = cliente.get(self.url)
        self.assertEqual(respuesta.status_code, 200, respuesta.status_code)
        self.assertIn("4321", respuesta.content.decode())

    def test_sin_respuestas_a_su_alcance_la_seccion_no_aparece(self):
        RespuestasAltaEdificio.objects.filter(dispositivo=self.b).delete()
        html = self._cliente(self.del_geriatrico).get(self.url).content.decode()
        self.assertNotIn("Formularios del edificio", html)

    def test_sin_ninguna_respuesta_la_seccion_no_aparece(self):
        RespuestasAltaEdificio.objects.all().delete()
        self.assertNotIn("Formularios del edificio", self.cliente_admin.get(self.url).content.decode())

    def test_los_archivos_salen_enlazados(self):
        RespuestasAltaEdificio.objects.all().delete()
        _fila, adjunto = self._responder(self.a, 4321, con_archivo=True)
        html = self.cliente_admin.get(self.url).content.decode()
        self.assertIn(f'href="{adjunto.archivo.url}"', html)

    def test_los_ids_de_los_bloques_no_se_repiten(self):
        html = self.cliente_admin.get(self.url).content.decode()
        ids = [parte.split('"')[0] for parte in html.split(' id="')[1:]]
        self.assertEqual(len(ids), len(set(ids)))

    def _consultas(self):
        self.cliente_admin.get(self.url)  # cache del programa caliente
        with CaptureQueriesContext(connection) as consultas:
            respuesta = self.cliente_admin.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        return len(consultas), len(respuesta.context["ficha"]["formularios"])

    @tag("performance")
    def test_el_costo_no_crece_con_las_instituciones_con_respuestas(self):
        """Mutación: con una consulta de respuestas (o de adjuntos) por institución, `antes != despues`."""
        RespuestasAltaEdificio.objects.all().delete()
        self._responder(self.a, 4321, con_archivo=True)
        antes, grupos_antes = self._consultas()
        self._responder(self.b, 8765, con_archivo=True)
        for numero in range(4):
            extra = self._dispositivo(f"EXT-{numero}", f"Extra {numero}")
            self.edificio.dispositivos.add(extra)
            self._responder(extra, 100 + numero, con_archivo=True)
        despues, grupos_despues = self._consultas()
        self.assertEqual((grupos_antes, grupos_despues), (1, 6))
        self.assertEqual(antes, despues)
        self.assertLessEqual(despues, _presupuesto("dispositivos_edificio_ficha"))

    @tag("performance")
    def test_el_peor_caso_con_un_relevamiento_en_curso_y_respuestas_entra_en_el_techo(self):
        """El techo de `dispositivos_edificio_ficha` incluye las dos consultas de «Crear edificio»: con respuestas,
        un relevamiento en curso y el botón «Editar edificio» es el peor caso, y es el techo."""
        Sector.objects.create(dispositivo=self.a, edificio=self.edificio, nombre="Norte")
        realizada = crear_inspeccion(
            self._fresco(self.admin_ficha),
            edificio=self.edificio,
            asignado_a=self._fresco(self.agente),
            fecha_vencimiento=self.vence,
        )
        fotos = [(_foto("fachada.jpg"), "fachada")]
        registrar_resultado(
            self._fresco(self.agente), realizada, criticidad=InspeccionEdificio.Criticidad.MEDIA, fotos=fotos
        )
        crear_inspeccion(
            self._fresco(self.admin_ficha),
            edificio=self.edificio,
            asignado_a=self._fresco(self.agente),
            fecha_vencimiento=self.vence,
        )
        consultas, grupos = self._consultas()
        self.assertEqual(grupos, 2)
        self.assertEqual(consultas, _presupuesto("dispositivos_edificio_ficha"))
