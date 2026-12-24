"""«Volver» regresa a la pantalla que el usuario tenía antes (Cambio 678).

1. En el navegador: ``nodo-volver.js`` recorrido por un harness de Node (``js/nodo_volver.cjs``).
2. En el servidor: las pantallas de la institución que se abren desde la página de un edificio (``?edificio=``)
   vuelven a esa página, y un ``?edificio=`` que no vale no abre nada ni viaja por el asistente.
"""

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse

from programas.models import Edificio, Estadia, Sector
from programas.services.edificio_operativo import pantalla_de_origen
from programas.tests.js_harness import correr_harness_js, requiere_node
from programas.tests.test_dispositivos_ingreso import BaseIngreso


class VolverEnElNavegadorTests(SimpleTestCase):
    @requiere_node
    def test_recorrido(self):
        script = (settings.BASE_DIR / "static/custom/js/nodo-volver.js").read_text(encoding="utf-8")
        resultado = correr_harness_js("nodo_volver.cjs", script)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_las_pantallas_de_error_no_se_registran(self):
        for nombre in ("403", "404", "500"):
            with self.subTest(plantilla=nombre):
                texto = (settings.BASE_DIR / f"templates/{nombre}.html").read_text(encoding="utf-8")
                self.assertIn("data-sin-registro", texto)


class VolverAlEdificioTests(BaseIngreso):
    def setUp(self):
        super().setUp()
        self.edificio = Edificio.objects.create(codigo="ED-ORIGEN", nombre="Pabellón Origen")
        self.edificio.dispositivos.add(self.cis)
        Sector.objects.filter(pk=self.plaza.sector_id).update(edificio=self.edificio)
        self.url_edificio = reverse("dispositivos:edificio_operativo", args=[self.cis.pk, self.edificio.pk])
        self.url_institucion = reverse("dispositivos:detalle", args=[self.cis.pk])
        self.desde = f"?edificio={self.edificio.pk}"

    def _volver(self, url):
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_bitacora_llegadas_e_ingreso_vuelven_al_edificio(self):
        rutas = ("dispositivos:bitacora", "dispositivos:emergencia_llegadas", "dispositivos:ingreso_persona")
        for ruta in rutas:
            url = reverse(ruta, args=[self.cis.pk])
            with self.subTest(ruta=ruta):
                self.assertContains(self._volver(url + self.desde), f'<a href="{self.url_edificio}" data-volver')
                self.assertContains(self._volver(url), f'<a href="{self.url_institucion}" data-volver')

    def test_buscar_en_llegadas_no_pierde_el_edificio(self):
        url = reverse("dispositivos:emergencia_llegadas", args=[self.cis.pk])
        campo = f'<input type="hidden" name="edificio" value="{self.edificio.pk}">'
        self.assertContains(self._volver(url + self.desde), campo, html=True)
        self.assertNotContains(self._volver(url), 'name="edificio"')

    def test_un_edificio_que_no_es_de_la_institucion_vuelve_a_la_institucion(self):
        ajeno = Edificio.objects.create(codigo="ED-AJENO", nombre="Ajeno")
        for pedido in (str(ajeno.pk), "999999", "x", "²", "", "9" * 40):
            with self.subTest(pedido=pedido):
                self.assertEqual(
                    pantalla_de_origen(self.operador_cis, self.cis, pedido),
                    (self.url_institucion, self.cis.nombre, None),
                )
        self.assertNotContains(self._volver(f"{self.url_persona}?edificio={ajeno.pk}"), "Ajeno")

    def test_el_ingreso_completo_termina_en_el_edificio(self):
        respuesta = self.client.post(self.url_persona + self.desde, {"dni": self.persona.dni})
        self.assertRedirects(respuesta, self.url_plaza + self.desde)
        pagina = self.client.get(f"{self.url_plaza}{self.desde}&elegir={self.plaza.pk}")
        respuesta = self.client.post(self.url_plaza + self.desde, self._campos_ocultos(pagina))
        self.assertRedirects(respuesta, self.url_confirmar + self.desde)
        mostrado = self._campos_ocultos(self.client.get(self.url_confirmar + self.desde))
        respuesta = self.client.post(self.url_confirmar + self.desde, mostrado)
        self.assertRedirects(respuesta, self.url_edificio, fetch_redirect_response=False)
        self.assertTrue(Estadia.objects.filter(ciudadano=self.persona).exists())

    def test_el_mapa_del_edificio_lleva_el_origen_y_el_de_la_institucion_no(self):
        ingreso = f"{self.url_persona}?plaza={self.plaza.pk}"
        en_edificio = self.client.get(self.url_edificio, {"tab": "sectores"}).context["plazas_modal"]
        en_institucion = self.client.get(reverse("dispositivos:sectores", args=[self.cis.pk])).context["plazas_modal"]
        self.assertIn(f"{ingreso}&edificio={self.edificio.pk}", str(en_edificio))
        self.assertIn(ingreso, str(en_institucion))
        self.assertNotIn("&edificio=", str(en_institucion))
