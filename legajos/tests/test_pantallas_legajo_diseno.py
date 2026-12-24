"""Pantallas viejas de Ciudadanos, Contactos y Programas en el sistema de diseño (Cambio 679)."""

from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from legajos.models import Ciudadano
from legajos.services.ml_predictor import RiskPredictor


class PantallasConEncabezadoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("admin-679", password="x")
        cls.ciudadano = Ciudadano.objects.create(
            dni="27555999", nombre="Ana", apellido="Paz", fecha_nacimiento=date(1990, 1, 1), genero="F"
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def _html(self, nombre, *args):
        respuesta = self.client.get(reverse(nombre, args=args))
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()

    def test_un_solo_titulo_y_un_volver(self):
        pantallas = [
            ("legajos:ciudadano_nuevo",),
            ("legajos:ciudadano_manual",),
            ("legajos:ciudadano_detalle", self.ciudadano.pk),
            ("legajos:ciudadano_editar", self.ciudadano.pk),
            ("legajos:dashboard_contactos",),
            ("legajos:programas",),
            ("legajos:alertas_dashboard",),
            ("users:rol_crear",),
        ]
        for pantalla in pantallas:
            with self.subTest(pantalla=pantalla[0]):
                html = self._html(*pantalla)
                self.assertEqual(html.count("<h1"), 1)
                self.assertEqual(html.count("btn-back-circle"), 1)

    def test_editar_no_se_ofrece_sin_la_capacidad(self):
        """El botón llevaba a un 302 a quien solo puede ver."""
        destino = reverse("legajos:ciudadano_editar", args=[self.ciudadano.pk])
        self.assertIn(f'href="{destino}"', self._html("legajos:ciudadano_detalle", self.ciudadano.pk))

        with mock.patch(
            "core.templatetags.rbac.rbac.puede", side_effect=lambda user, codigo, *a, **k: codigo != "ciudadano.editar"
        ):
            html = self._html("legajos:ciudadano_detalle", self.ciudadano.pk)
        self.assertNotIn(f'href="{destino}"', html)

    def test_quien_configura_puede_corregir_el_dni(self):
        """El widget quedaba `readonly` aunque el campo estuviera habilitado."""
        html = self._html("legajos:ciudadano_editar", self.ciudadano.pk)
        campo = html.split('name="dni"')[1].split(">")[0]
        self.assertNotIn("readonly", campo)


class RecomendacionSinLegajoTests(TestCase):
    def test_tiene_las_claves_que_lee_la_pantalla(self):
        """Era un texto suelto: la ficha dibujaba una caja vacía."""
        ciudadano = Ciudadano.objects.create(dni="27555998", nombre="Eva", apellido="Sol")

        for recomendacion in RiskPredictor.generar_recomendaciones(ciudadano):
            self.assertLessEqual({"prioridad", "icono", "texto"}, set(recomendacion))
            self.assertTrue(recomendacion["texto"])
