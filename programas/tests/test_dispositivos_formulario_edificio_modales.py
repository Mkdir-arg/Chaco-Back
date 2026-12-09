"""Formulario «Crear edificio» en los modales «Nuevo edificio» y «Editar edificio» (Cambio 625, PR 2).

Las vistas arman el formulario del tipo de la institución, lo pasan al servicio y devuelven sus errores en
su campo; el enlace «Ya cargado» abre el archivo; y `/media/` acota el archivo por el edificio.
"""

import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.views.media import _archivo_de_formulario_dispositivo
from programas.models import (
    AdjuntoRespuestaAltaEdificio,
    DisenoFormulario,
    Edificio,
    MiembroEquipoDispositivo,
    RespuestasAltaEdificio,
)
from programas.tests.test_dispositivos_formulario_edificio import PDF, _BaseEdificio, _pdfs_en_media

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class _BaseModales(_BaseEdificio):
    def _contrato(self):
        """Los dos ocultos que el modal manda con el formulario del tipo (`_formulario_tipo_contrato.html`)."""
        if not self.diseno_ed.pk:  # el formulario se dio de baja: el modal no los dibuja
            return {}
        version = DisenoFormulario.objects.get(pk=self.diseno_ed.pk).version
        return {"formulario_tipo_diseno": str(self.diseno_ed.pk), "formulario_tipo_version": str(version)}

    def _datos(self, codigo="ED-M1", respuestas=None, archivos=None):
        datos = {
            "codigo": codigo,
            "nombre": f"Edificio {codigo}",
            "calle": "Calle",
            "numero": "1",
            "localidad": "Resistencia",
            **self._contrato(),
        }
        for item, valor in (respuestas or {}).items():
            datos[f"formulario-{item.clave}"] = valor
        for item, archivo in (archivos or {}).items():
            datos[f"formulario-{item.clave}"] = archivo
        return datos

    def _url_crear(self, dispositivo=None):
        return reverse("dispositivos:edificio_crear", args=[(dispositivo or self.a).pk])

    def _url_editar(self, edificio, dispositivo=None):
        return reverse("dispositivos:edificio_editar", args=[(dispositivo or self.a).pk, edificio.pk])

    def _post(self, url, datos):
        return self.client.post(url, datos, **AJAX)

    def _errores(self, respuesta):
        return json.loads(respuesta.content)["errors"]

    def _detalle(self, parametro, dispositivo=None):
        url = reverse("dispositivos:detalle", args=[(dispositivo or self.a).pk])
        return self.client.get(f"{url}?tab=infraestructura&edificio={parametro}")

    def _edificio_con_plano(self):
        pdf = SimpleUploadedFile("plano.pdf", PDF, content_type="application/pdf")
        respuesta = self._post(
            self._url_crear(),
            self._datos("ED-PLANO", {self.superficie: "90", self.rampa: "Sí"}, {self.plano: pdf}),
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        edificio = Edificio.objects.get(codigo="ED-PLANO")
        return edificio, AdjuntoRespuestaAltaEdificio.objects.get(respuestas__edificio=edificio)


class NuevoEdificioTests(_BaseModales):
    def test_el_modal_muestra_el_formulario_del_tipo(self):
        respuesta = self._detalle("nuevo")
        self.assertContains(respuesta, "data-formulario-tipo-edificio")
        self.assertContains(respuesta, "Superficie cubierta")
        self.assertContains(respuesta, 'enctype="multipart/form-data"')

    def test_sin_formulario_en_el_tipo_el_modal_queda_como_hoy(self):
        self.diseno_ed.delete()
        respuesta = self._detalle("nuevo")
        self.assertNotContains(respuesta, "data-formulario-tipo-edificio")
        self.assertNotContains(respuesta, "multipart/form-data")

    def test_obligatorio_vacio_no_crea_edificio_ni_archivo_y_el_modal_recibe_el_error(self):
        """Mutación: sin `errores_adicionales` (o sin `formulario=` al servicio) el alta pasa o el error no es del campo."""
        antes = _pdfs_en_media()
        pdf = SimpleUploadedFile("plano.pdf", PDF, content_type="application/pdf")
        respuesta = self._post(
            self._url_crear(),
            self._datos("ED-M1", {self.rampa: "Sí"}, {self.plano: pdf}),  # falta superficie
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn(self.superficie.clave, self._errores(respuesta))
        self.assertFalse(Edificio.objects.filter(codigo="ED-M1").exists())
        self.assertFalse(AdjuntoRespuestaAltaEdificio.objects.exists())
        self.assertEqual(_pdfs_en_media(), antes)

    def test_los_errores_del_edificio_y_del_formulario_salen_juntos(self):
        datos = self._datos("ED-M1", {self.rampa: "No"})
        datos["nombre"] = ""
        errores = self._errores(self._post(self._url_crear(), datos))
        self.assertIn("nombre", errores)
        self.assertIn(self.superficie.clave, errores)

    def test_completo_crea_el_edificio_y_las_respuestas_de_esa_institucion(self):
        """Mutación: sin pasar `formulario=` en `EdificioCrearView.ejecutar`, el servicio responde «falta»."""
        respuesta = self._post(self._url_crear(), self._datos("ED-M1", {self.superficie: "120", self.rampa: "No"}))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        edificio = Edificio.objects.get(codigo="ED-M1")
        fila = RespuestasAltaEdificio.objects.get(edificio=edificio, dispositivo=self.a)
        self.assertEqual(fila.respuestas[self.superficie.clave], 120)

    def test_tipo_sin_formulario_el_alta_es_la_de_siempre(self):
        self.diseno_ed.delete()
        respuesta = self._post(self._url_crear(), self._datos("ED-M1"))
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(Edificio.objects.filter(codigo="ED-M1", dispositivos=self.a).exists())
        self.assertFalse(RespuestasAltaEdificio.objects.exists())


class EditarEdificioTests(_BaseModales):
    def setUp(self):
        super().setUp()
        self.viejo = Edificio.objects.create(codigo="ED-VIEJO", nombre="Viejo")
        self.viejo.dispositivos.add(self.a)

    def _datos_viejo(self, **extra):
        return {"codigo": "ED-VIEJO", "nombre": "Viejo 2", **self._contrato(), **extra}

    def test_editar_un_edificio_viejo_con_obligatorio_vacio_frena(self):
        """Mutación: sin `formulario=` en `EdificioEditarView.ejecutar`, el servicio responde «falta» (también frena)
        pero sin el error en el campo; sin `errores_adicionales`, no sale en el campo."""
        respuesta = self._post(
            self._url_editar(self.viejo), self._datos_viejo(**{f"formulario-{self.rampa.clave}": "No"})
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn(self.superficie.clave, self._errores(respuesta))
        self.viejo.refresh_from_db()
        self.assertEqual(self.viejo.nombre, "Viejo")

    def test_editar_completo_guarda(self):
        datos = self._datos_viejo(
            **{f"formulario-{self.superficie.clave}": "50", f"formulario-{self.rampa.clave}": "No"}
        )
        respuesta = self._post(self._url_editar(self.viejo), datos)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.viejo.refresh_from_db()
        self.assertEqual(self.viejo.nombre, "Viejo 2")
        self.assertTrue(RespuestasAltaEdificio.objects.filter(edificio=self.viejo, dispositivo=self.a).exists())

    def test_el_modal_precarga_lo_de_esta_institucion_y_no_lo_de_otra_del_predio(self):
        """Mutación: si `respuestas_edificio_guardadas` no filtrara por institución, B vería el 100 de A."""
        predio = Edificio.objects.create(codigo="ED-COMPARTIDO", nombre="Compartido")
        predio.dispositivos.add(self.a, self.geriatrico)  # mismo tipo: mismo formulario
        RespuestasAltaEdificio.objects.create(
            edificio=predio,
            dispositivo=self.a,
            diseno=self.diseno_ed,
            respuestas={self.superficie.clave: 100},
            definicion={},
        )
        html_a = self._detalle(predio.pk, self.a).content.decode()
        self.assertIn('value="100"', html_a)
        html_b = self._detalle(predio.pk, self.geriatrico).content.decode()
        self.assertIn(f"formulario-{self.superficie.clave}", html_b)
        self.assertNotIn('value="100"', html_b)

    def test_tipo_sin_formulario_la_edicion_es_la_de_siempre(self):
        self.diseno_ed.delete()
        respuesta = self._post(self._url_editar(self.viejo), self._datos_viejo())
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.viejo.refresh_from_db()
        self.assertEqual(self.viejo.nombre, "Viejo 2")


class FormularioCambiadoTests(_BaseModales):
    """Cambio 625 (PR 3): si el formulario vigente no es el que el modal dibujó, 400 con el pedido de recargar."""

    MENSAJE = "El formulario del edificio cambió mientras estaba abierto: recargá la página y completalo."

    def _cambiado(self, datos):
        datos["formulario_tipo_version"] = "999"
        return datos

    def test_nuevo_edificio_con_el_formulario_cambiado_no_crea_y_pide_recargar(self):
        """Mutación: sin `formulario_del_tipo_cambio` en `errores_adicionales`, el alta pasa o el error no pide recargar."""
        datos = self._cambiado(self._datos("ED-M1", {self.superficie: "120", self.rampa: "No"}))
        respuesta = self._post(self._url_crear(), datos)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(self._errores(respuesta)["__all__"], [self.MENSAJE])
        self.assertFalse(Edificio.objects.filter(codigo="ED-M1").exists())

    def test_editar_edificio_con_el_formulario_cambiado_no_guarda_y_pide_recargar(self):
        viejo = Edificio.objects.create(codigo="ED-VIEJO", nombre="Viejo")
        viejo.dispositivos.add(self.a)
        datos = self._cambiado(
            {
                "codigo": "ED-VIEJO",
                "nombre": "Viejo 2",
                **self._contrato(),
                f"formulario-{self.superficie.clave}": "50",
                f"formulario-{self.rampa.clave}": "No",
            }
        )
        respuesta = self._post(self._url_editar(viejo), datos)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(self._errores(respuesta)["__all__"], [self.MENSAJE])
        viejo.refresh_from_db()
        self.assertEqual(viejo.nombre, "Viejo")

    def test_el_formulario_dado_de_baja_con_el_modal_abierto_tambien_pide_recargar(self):
        datos = self._datos("ED-M1", {self.superficie: "120", self.rampa: "No"})
        self.diseno_ed.delete()
        respuesta = self._post(self._url_crear(), datos)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(self._errores(respuesta)["__all__"], [self.MENSAJE])
        self.assertFalse(Edificio.objects.filter(codigo="ED-M1").exists())

    def test_el_modal_pone_el_aviso_del_inmueble_antes_del_formulario_del_tipo(self):
        html = self._detalle("nuevo").content.decode()
        self.assertLess(html.index("Los datos son del inmueble"), html.index("data-formulario-tipo-edificio"))


class YaCargadoTests(_BaseModales):
    def test_el_modal_de_editar_edificio_enlaza_el_archivo_cargado(self):
        """Mutación: sin `urls_archivos` en el formulario, «Ya cargado» sale como texto sin enlace."""
        edificio, adjunto = self._edificio_con_plano()
        html = self._detalle(edificio.pk).content.decode()
        self.assertIn(f'<a href="{adjunto.archivo.url}" target="_blank"', html)
        self.assertIn("Ya cargado:", html)

    def test_editar_la_institucion_enlaza_el_archivo_de_crear_dispositivo(self):
        from programas.models import AdjuntoRespuestaAlta, RespuestasAltaDispositivo

        respuestas = RespuestasAltaDispositivo.objects.create(
            dispositivo=self.a, diseno=self.diseno, respuestas={self.habilitacion.clave: "hab.pdf"}, definicion={}
        )
        adjunto = AdjuntoRespuestaAlta(
            respuestas=respuestas,
            clave=self.habilitacion.clave,
            archivo=SimpleUploadedFile("hab.pdf", PDF, content_type="application/pdf"),
        )
        adjunto.save()
        html = self.client.get(reverse("dispositivos:editar", args=[self.a.pk])).content.decode()
        self.assertIn(f'<a href="{adjunto.archivo.url}" target="_blank"', html)


class MediaPorEdificioTests(_BaseModales):
    def test_el_miembro_con_alcance_de_otro_edificio_recibe_404(self):
        """Mutación: con `puede_operar_dispositivo` en vez de `puede_operar_edificio`, este usuario lo abre."""
        edificio, adjunto = self._edificio_con_plano()
        otro = Edificio.objects.create(codigo="ED-OTRO", nombre="Otro")
        otro.dispositivos.add(self.a)
        ajeno = self._usuario("ajeno_edificios", ("dispositivo.ver",), [self.a])
        fila = MiembroEquipoDispositivo.objects.get(usuario=ajeno)
        fila.alcance = MiembroEquipoDispositivo.Alcance.EDIFICIOS
        fila.save(update_fields=["alcance"])
        fila.edificios.set([otro])
        self.assertIsNone(_archivo_de_formulario_dispositivo(self._fresco(ajeno), adjunto.archivo.name))
        fila.edificios.set([edificio])
        self.assertTrue(_archivo_de_formulario_dispositivo(self._fresco(ajeno), adjunto.archivo.name))

    def test_quien_solo_edita_con_alcance_de_otro_edificio_recibe_404(self):
        """Mutación: con `puede_operar_dispositivo` en la llamada de `dispositivo.editar`, este usuario lo abre."""
        edificio, adjunto = self._edificio_con_plano()
        otro = Edificio.objects.create(codigo="ED-OTRO", nombre="Otro")
        otro.dispositivos.add(self.a)
        editor = self._usuario("editor_edificios", ("dispositivo.editar",), [self.a])
        fila = MiembroEquipoDispositivo.objects.get(usuario=editor)
        fila.alcance = MiembroEquipoDispositivo.Alcance.EDIFICIOS
        fila.save(update_fields=["alcance"])
        fila.edificios.set([otro])
        self.assertIsNone(_archivo_de_formulario_dispositivo(self._fresco(editor), adjunto.archivo.name))
        fila.edificios.set([edificio])
        self.assertTrue(_archivo_de_formulario_dispositivo(self._fresco(editor), adjunto.archivo.name))
