"""Grupo repetible en la lectura (#1497, épica #1491, análisis #1492).

La revisión del caso de Becas, las fichas de Dispositivos y el informe del relevamiento muestran un loop
como una tabla —una fila por fila, una columna por pregunta—, con lo oculto en esa fila vacío y el archivo
de cada celda por ``(clave, fila)``. Y «Ya cargado» de una celda abre su archivo.
"""

from types import SimpleNamespace

from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse

from programas.forms_dinamicos import RespuestasDisenoForm
from programas.services.respuestas import id_de_fila, respuestas_legibles
from programas.services.respuestas_dispositivo import _secciones
from programas.tests.test_grupo_repetible import FILA_A, FILA_B
from programas.tests.test_grupo_repetible_api import _ConLoop
from programas.tests.test_grupo_repetible_carga_web import foto_hogar


def _adjunto(nombre):
    return SimpleNamespace(archivo=SimpleNamespace(name=nombre, url=f"/media/{nombre}"))


RESPUESTAS = {
    "g-hogar": [
        {"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": 40},
        {"_fila": FILA_B, "cp-nombre": "Luis", "cp-edad": 9, "cp-escuela": "N° 12"},
    ]
}


class SeccionesDeDispositivosTests(SimpleTestCase):
    def test_el_loop_sale_como_tabla_con_lo_oculto_por_fila_y_el_archivo_de_cada_celda(self):
        dni_b = _adjunto("dni-luis.pdf")
        [seccion] = _secciones(foto_hogar(archivo=True), RESPUESTAS, {}, None, {("cp-dni", FILA_B): dni_b})
        loop = seccion["loop"]
        self.assertEqual(loop["etiqueta"], "Integrante")
        self.assertEqual(loop["columnas"], ["Nombre", "Edad", "Escuela", "Foto del DNI"])
        ana, luis = loop["filas"]
        self.assertEqual((ana["etiqueta"], luis["etiqueta"]), ("Integrante 1", "Integrante 2"))
        self.assertEqual([c["valor"] for c in luis["celdas"][:3]], ["Luis", "9", "N° 12"])
        self.assertTrue(ana["celdas"][2]["oculto"], "a los 40 no se pedía la escuela")
        self.assertFalse(luis["celdas"][2]["oculto"])
        self.assertIsNone(ana["celdas"][3]["adjunto"])
        self.assertIs(luis["celdas"][3]["adjunto"], dni_b)

    def test_un_loop_sin_filas_y_un_grupo_comun_no_cambian(self):
        foto = foto_hogar()
        foto["items"].append(
            {
                "tipo_item": "grupo",
                "clave": "g-datos",
                "titulo": "Datos",
                "items": [{"tipo_item": "campo", "clave": "cp-x", "texto": "X", "tipo": "STRING"}],
            }
        )
        loop, comun = _secciones(foto, {"cp-x": "uno"}, {}, None)
        self.assertEqual(loop["loop"]["filas"], [])
        self.assertNotIn("loop", comun)
        self.assertEqual(comun["campos"][0]["valor"], "uno")


class TablaDeFilasTests(SimpleTestCase):
    def test_el_componente_dibuja_la_tabla_canonica(self):
        [seccion] = _secciones(foto_hogar(), RESPUESTAS, {}, None)
        html = render_to_string(
            "components/_tabla_filas_respondidas.html",
            {"repetible": seccion["loop"], "valor_template": "programas/dispositivos/_valor_respondido.html"},
        )
        self.assertIn('<tr class="nodo-thead-row">', html)
        self.assertIn(">Integrante</th>", html)
        self.assertIn(">Integrante 2</td>", html)
        self.assertIn("N° 12", html)
        self.assertIn("no se pidió", html)

    def test_sin_filas_lo_dice(self):
        html = render_to_string(
            "components/_tabla_filas_respondidas.html",
            {"repetible": {"etiqueta": "Integrante", "columnas": ["Nombre"], "filas": []}, "valor_template": ""},
        )
        self.assertIn("Sin filas cargadas.", html)
        self.assertNotIn("<table", html)


class YaCargadoDeUnaCeldaTests(SimpleTestCase):
    def test_la_celda_abre_el_archivo_de_su_fila(self):
        guardadas = {"g-hogar": [{"_fila": FILA_A, "cp-nombre": "Ana", "cp-dni": {"nombre": "dni.pdf"}}]}
        # La URL llega con el ``_fila`` canónico aunque la fila guardada lo tenga sin guiones.
        guardadas["g-hogar"][0]["_fila"] = FILA_A.replace("-", "")
        form = RespuestasDisenoForm(
            foto=foto_hogar(archivo=True),
            guardadas=guardadas,
            urls_archivos={f"cp-dni__{id_de_fila(FILA_A)}": "/media/dni.pdf"},
            prefix="formulario",
        )
        [loop] = form.grupos()
        [fila] = loop["filas"]
        celda = next(item for item in fila["items"] if item.get("clave") == "cp-dni")
        self.assertEqual(celda["archivo_guardado_url"], "/media/dni.pdf")


class RevisionDeBecasTests(_ConLoop):
    def test_respuestas_legibles_trae_el_loop_con_el_archivo_de_cada_fila(self):
        formulario = self._alta([{"_fila": FILA_A, "cp-nombre": "Ana"}, {"_fila": FILA_B, "cp-nombre": "Luis"}])
        url = reverse("becas_api:formulario-adjuntos", args=[formulario.pk])
        self.client.post(
            url,
            {"archivo": SimpleUploadedFile("dni.jpg", b"x"), "clave": f"pg-{self.dni.pk}", "fila": FILA_B},
            format="multipart",
        )
        bloque = next(b for b in respuestas_legibles(formulario) if b["grupo"]["clave"] == "g-integrantes")
        loop = bloque["loop"]
        self.assertEqual(loop["etiqueta"], "Integrante")
        ana, luis = loop["filas"]
        celdas_ana = {c["clave"]: c for c in ana["celdas"]}
        celdas_luis = {c["clave"]: c for c in luis["celdas"]}
        self.assertEqual(celdas_luis["cp-nombre"]["valor"], "Luis")
        self.assertIsNone(celdas_ana[f"pg-{self.dni.pk}"]["adjunto"])
        self.assertTrue(celdas_luis[f"pg-{self.dni.pk}"]["adjunto"])
        self.assertTrue(celdas_luis[f"pg-{self.dni.pk}"]["es_imagen"])

        html = render_to_string(
            "programas/becas/revision/_detalle/_respuestas.html",
            {"bloques": [bloque], "formulario": formulario},
        )
        self.assertIn(">Integrante 2</td>", html)
        self.assertIn("Ampliar imagen", html)
