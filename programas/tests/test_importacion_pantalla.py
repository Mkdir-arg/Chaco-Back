"""Importación de personas por Excel, 5/7 (#1475): el modal y la sección del detalle del relevamiento."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from core.rbac import codename_de
from programas.models import Formulario, ImportacionRelevamiento, Relevamiento, TipoCampo
from programas.services.validacion_importacion import SIN_SENAL
from programas.tests.test_importacion_alta import BaseAlta
from programas.tests.test_importacion_plantilla import ROL_ADMIN

Estado = ImportacionRelevamiento.Estado
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class PantallaTests(BaseAlta):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("admin-importa", password="x")
        self.client.force_login(self.admin)

    def _url(self, nombre, *args):
        return reverse(f"becas:{nombre}", args=[self.publico.pk, *args])

    def _detalle(self):
        return self.client.get(self._url("relevamiento_detalle"))

    def _paso(self):
        return self.client.get(self._url("relevamiento_importacion_estado"), **AJAX).json()

    def test_el_boton_depende_del_estado_del_relevamiento(self):
        """CA-1."""
        self.assertContains(self._detalle(), "Importar personas")
        for estado in ("FINALIZADO", "EN_REVISION", "TERMINADO"):
            Relevamiento.objects.filter(pk=self.publico.pk).update(estado=estado)
            self.assertNotContains(self._detalle(), "modalImportar=true")

    def test_sin_la_capacidad_no_hay_boton_y_las_urls_dan_403(self):
        """CA-2. El administrador de Becas, con todo lo demás del relevamiento."""
        importacion = self._validar(self._personas(1))
        rol = Group.objects.get(name=ROL_ADMIN)
        rol.permissions.remove(Permission.objects.get(codename=codename_de("becas.relevamiento.importar")))
        usuario = User.objects.create_user("sin-importar")
        usuario.groups.add(rol)
        self.client.force_login(usuario)

        respuesta = self._detalle()
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "Importar personas")
        self.assertContains(respuesta, "importaciones-titulo")
        self.assertEqual(self._paso()["paso"], "")
        for url in (
            self._url("relevamiento_importar"),
            self._url("relevamiento_importacion_confirmar", importacion.pk),
            self._url("relevamiento_importacion_reanudar", importacion.pk),
        ):
            self.assertEqual(self.client.post(url, **AJAX).status_code, 403, url)

    def test_subir_un_archivo_que_no_es_excel(self):
        for archivo in (None, SimpleUploadedFile("personas.csv", b"dni")):
            respuesta = self.client.post(
                self._url("relevamiento_importar"), {"archivo": archivo} if archivo else {}, **AJAX
            )
            self.assertEqual(respuesta.status_code, 400)
            self.assertIn("archivo", respuesta.json()["errors"])

    def test_subir_arranca_la_revision(self):
        with patch("programas.services.validacion_importacion.en_un_hilo"), self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(
                self._url("relevamiento_importar"), {"archivo": self._excel(self._personas(2))}, **AJAX
            )
        datos = respuesta.json()
        self.assertEqual((datos["estado"], datos["corriendo"]), (Estado.VALIDANDO, True))
        self.assertIn("Estamos revisando el archivo", datos["paso"])
        self.assertNotIn("form-importacion", datos["paso"])

    def test_con_errores_no_se_puede_confirmar(self):
        personas = self._personas(3)
        personas[1]["dni"] = "12"
        importacion = self._validar(personas)

        paso = self._paso()["paso"]
        self.assertIn('<strong class="text-heading">Fila 4</strong> · DNI', paso)
        self.assertIn(importacion.archivo.url, paso)
        self.assertNotIn("Confirmar importación", paso)
        respuesta = self.client.post(self._url("relevamiento_importacion_confirmar", importacion.pk), **AJAX)
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Formulario.objects.filter(relevamiento=self.publico).exists())

    def test_resumen_antes_de_confirmar(self):
        """RF-5."""
        Relevamiento.objects.filter(pk=self.publico.pk).update(cupo_maximo=2)
        self._validar(self._personas(5))

        paso = self._paso()["paso"]
        self.assertIn("Suma 3 lugares", paso)
        self.assertIn("Lugares libres del segmento", paso)
        self.assertIn("ya no se va a poder eliminar", paso)
        self.assertIn("Confirmar importación", paso)

    def test_lo_que_les_falta_a_muchos_se_dice_una_vez(self):
        self._pregunta("Barrio", obligatorio=True)
        self._validar(self._personas(4))

        paso = self._paso()["paso"]

        self.assertEqual(paso.count("Falta la respuesta obligatoria «Barrio»"), 1)
        self.assertIn("(4 filas)", paso)

    def test_un_descarte_repetido_dice_de_que_columna_es(self):
        columnas = [self._pregunta("Alta médica", TipoCampo.DATE), self._pregunta("Ingreso", TipoCampo.DATE)]
        self._validar(self._personas(2, **dict.fromkeys(columnas, "-")))

        paso = self._paso()["paso"]

        self.assertIn('<strong class="text-heading">Alta médica</strong>: ', paso)
        self.assertIn('<strong class="text-heading">Ingreso</strong>: ', paso)

    def test_confirmar_muestra_el_avance_y_el_final(self):
        importacion = self._validar(self._personas(12))
        with patch("programas.services.alta_importacion.en_un_hilo") as hilo:
            with self.captureOnCommitCallbacks(execute=True):
                datos = self.client.post(self._url("relevamiento_importacion_confirmar", importacion.pk), **AJAX).json()
        self.assertEqual((datos["estado"], datos["corriendo"]), (Estado.EN_CURSO, True))
        self.assertIn("0 de 12 importadas", datos["seccion"])

        hilo.call_args.args[0]()

        final = self._paso()
        self.assertEqual((final["estado"], final["corriendo"]), (Estado.TERMINADA, False))
        self.assertNotEqual(final["version"], datos["version"])
        self.assertIn("Personas importadas: 12", final["paso"])

    def test_si_algo_cambio_avisa_que_no_se_importo(self):
        importacion = self._validar(self._personas(2))
        Formulario.objects.create(relevamiento=self.territorial, datos_identificacion={"dni": "30000002"})

        datos = self.client.post(self._url("relevamiento_importacion_confirmar", importacion.pk), **AJAX).json()

        self.assertEqual((datos["estado"], datos["nivel"]), (Estado.CON_ERRORES, "warning"))

    def test_una_interrumpida_se_puede_retomar_aunque_el_periodo_haya_terminado(self):
        importacion = self._confirmar(self._validar(self._personas(2)), ejecutor=lambda trabajo: None)
        ImportacionRelevamiento.objects.filter(pk=importacion.pk).update(latido=timezone.now() - SIN_SENAL)
        Relevamiento.objects.filter(pk=self.publico.pk).update(fecha_hasta=timezone.now() - timedelta(hours=1))
        self.assertContains(self._detalle(), "Retomar importación")

        with patch("programas.services.alta_importacion.en_un_hilo") as hilo:
            datos = self.client.post(self._url("relevamiento_importacion_reanudar", importacion.pk), **AJAX).json()
        self.assertTrue(datos["corriendo"])
        hilo.call_args.args[0]()

        self.assertEqual(self._paso()["estado"], Estado.TERMINADA)

    def test_una_importacion_de_otro_relevamiento_no_se_confirma_desde_este(self):
        importacion = self._validar(self._personas(1))
        url = reverse("becas:relevamiento_importacion_confirmar", args=[self.territorial.pk, importacion.pk])
        self.assertEqual(self.client.post(url, **AJAX).status_code, 404)

    def test_sin_javascript_vuelve_al_detalle(self):
        respuesta = self.client.post(self._url("relevamiento_importar"), {})
        self.assertRedirects(respuesta, self._url("relevamiento_detalle"))
