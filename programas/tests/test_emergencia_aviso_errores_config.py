"""#1259 (parte E7): el aviso flotante con la lista de errores en la configuración de Emergencia.

La pantalla única de E7 se partió en «Plazos de atención» y «Insumos» (Cambio 578): ya no hay formset, cada
guardado es un formulario. El aviso (pieza del Cambio 587) suma, sin reemplazar, el error bajo cada campo:
en Insumos nombra el insumo («Agua 6 l · Cada (días): …») y lleva a ese campo; un guardado correcto no lo trae.
"""

import json
import re

from django.urls import reverse

from programas.tests.test_emergencia_base import BaseE7
from programas.tests.test_emergencia_insumos import BaseInsumos

AVISO = re.compile(r'<script id="aviso-errores" type="application/json">(.*?)</script>', re.S)


def _aviso(respuesta):
    hallado = AVISO.search(respuesta.content.decode())
    return json.loads(hallado.group(1)) if hallado else None


class AvisoEnInsumosTests(BaseInsumos):
    def _reposicion_sin_dias(self):
        return self._form_de(self.agua, regla_modo="REPOSICION", regla_cantidad="1", regla_por="FAMILIA")

    def test_el_error_de_la_regla_se_nombra_con_el_insumo_y_lleva_a_su_campo(self):
        respuesta = self.client.post(self.url, self._reposicion_sin_dias())

        self.assertEqual(respuesta.status_code, 400)
        aviso = _aviso(respuesta)
        self.assertEqual(aviso["titulo"], "No se guardó: hay 1 cosa para corregir")
        (item,) = aviso["items"]
        self.assertTrue(item["texto"].startswith("Agua 6 l · "), item)
        self.assertIn("Cada (días)", item["texto"])
        self.assertIn("En reposición hay que decir cada cuántos días.", item["texto"])
        self.assertEqual(item["href"], "#id_regla_cada_dias")
        self.assertContains(respuesta, 'id="id_regla_cada_dias"', status_code=400)

    def test_el_error_sigue_bajo_su_campo(self):
        respuesta = self.client.post(self.url, self._reposicion_sin_dias())

        self.assertContains(respuesta, "En reposición hay que decir cada cuántos días.", status_code=400)
        self.assertTrue(respuesta.context["form"].errors["regla_cada_dias"])

    def test_el_alta_con_error_no_antepone_nombre(self):
        respuesta = self.client.post(self.url, {"nombre": "", "unidad": "u", "regla_modo": ""})

        (item,) = _aviso(respuesta)["items"]
        self.assertTrue(item["texto"].startswith("Nombre: "), item)

    def test_un_guardado_correcto_no_muestra_el_aviso(self):
        respuesta = self.client.post(self.url, self._form_de(self.agua, unidad="pack"), follow=True)

        self.assertEqual(respuesta.status_code, 200)
        self.assertIsNone(_aviso(respuesta))

    def test_la_lista_sin_errores_no_dibuja_el_aviso(self):
        self.assertIsNone(_aviso(self.client.get(self.url, {"editar": self.agua.pk})))


class AvisoEnPlazosTests(BaseE7):
    def test_un_plazo_invalido_vuelve_con_el_aviso_que_nombra_el_campo(self):
        self.client.force_login(self.supervisor)

        respuesta = self.client.post(self.url, self._datos(objetivo_tomar_min="0"))

        self.assertEqual(respuesta.status_code, 400)
        aviso = _aviso(respuesta)
        self.assertEqual(aviso["titulo"], "No se guardó: hay 1 cosa para corregir")
        self.assertEqual(aviso["items"][0]["href"], "#id_objetivo_tomar_min")
        self.assertContains(respuesta, 'id="id_objetivo_tomar_min"', status_code=400)
        self.assertTrue(respuesta.context["form"].errors["objetivo_tomar_min"])

    def test_un_guardado_correcto_no_trae_el_aviso(self):
        self.client.force_login(self.supervisor)

        respuesta = self.client.post(self.url, self._datos(objetivo_tomar_min="20"), follow=True)

        self.assertEqual(respuesta.status_code, 200)
        self.assertIsNone(_aviso(respuesta))
        self.assertEqual(reverse("emergencia:plazos"), respuesta.request["PATH_INFO"])
