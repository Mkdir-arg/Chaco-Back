"""Grupo repetible en la carga web (#1495, épica #1491, análisis #1492).

El formulario de un tipo de dispositivo (backoffice) y el paso 2 del link público: una celda por fila y
campo, filas que dice el oculto ``…__filas``, condiciones fila por fila, archivo por fila, el tope y la
forma de las filas, y el componente canónico que las dibuja.
"""

import time
import uuid

from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings

from portal.forms.inscripcion import InscripcionPaso2Form
from programas.forms_dinamicos import (
    MARCA_FILA_NUEVA,
    MAXIMO_COLUMNAS_TABLA,
    RespuestasDisenoForm,
    entra_en_tabla,
    sin_archivos,
)
from programas.models import AdjuntoRespuestaAlta, Dispositivo
from programas.services import constructor
from programas.services.foto_campos import MAXIMO_FILAS
from programas.tests.test_dispositivos_formulario_alta import _Base, _pdf
from programas.tests.test_grupo_repetible import FILA_A, FILA_B, _campo


def foto_hogar(archivo=False):
    """Un loop «Integrantes» (nombre obligatorio, edad, escuela si es menor y, si se pide, un archivo)."""
    hijos = [
        _campo("cp-nombre", "Nombre", obligatorio=True),
        _campo("cp-edad", "Edad", tipo="INT"),
        _campo(
            "cp-escuela",
            "Escuela",
            obligatorio=True,
            condicion={"modo": "todas", "reglas": [{"fuente": "cp-edad", "op": "lt", "valor": 18}]},
        ),
    ]
    if archivo:
        hijos.append(_campo("cp-dni", "Foto del DNI", tipo="ARCHIVO"))
    return {
        "version": 1,
        "items": [
            {
                "tipo_item": "grupo",
                "clave": "g-hogar",
                "titulo": "Integrantes",
                "repetible": {"etiqueta_fila": "Integrante", "texto_boton": "Agregar integrante", "maximo": 50},
                "items": hijos,
            }
        ],
    }


def _post(*filas, prefijo="formulario-"):
    """``filas``: dicts ``{_fila, <clave>: valor}`` → el POST del formulario."""
    datos = {f"{prefijo}g-hogar__filas": ",".join(f["_fila"] for f in filas)}
    for fila in filas:
        for clave, valor in fila.items():
            if clave != "_fila":
                datos[f"{prefijo}{clave}__{fila['_fila']}"] = valor
    return datos


class FormularioDelTipoTests(SimpleTestCase):
    def _form(self, data=None, files=None, guardadas=None, archivo=False):
        return RespuestasDisenoForm(data, files, foto=foto_hogar(archivo), guardadas=guardadas, prefix="formulario")

    def test_sin_post_sale_una_fila_nueva_y_el_prototipo(self):
        form = self._form()
        [loop] = form.grupos()
        self.assertEqual(loop["tipo"], "loop")
        [fila] = loop["filas"]
        uuid.UUID(fila["id"])
        self.assertEqual(fila["etiqueta"], "Integrante 1")
        self.assertIn(f"cp-nombre__{fila['id']}", form.fields)
        self.assertEqual(loop["prototipo"][0]["bound"].html_name, f"formulario-cp-nombre__{MARCA_FILA_NUEVA}")
        self.assertNotIn(f"cp-nombre__{MARCA_FILA_NUEVA}", form.fields, "el prototipo no se valida")

    def test_las_guardadas_vuelven_con_su_id_y_sus_valores(self):
        form = self._form(guardadas={"g-hogar": [{"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": "40"}]})
        [loop] = form.grupos()
        self.assertEqual([f["id"] for f in loop["filas"]], [FILA_A])
        self.assertEqual(form.initial[f"cp-nombre__{FILA_A}"], "Ana")

    def test_cada_fila_decide_sola_y_la_fila_vacia_no_se_guarda(self):
        vacia = str(uuid.uuid4())
        form = self._form(
            _post(
                {"_fila": FILA_A, "cp-nombre": "Juan", "cp-edad": "9", "cp-escuela": "N° 5"},
                {"_fila": FILA_B, "cp-nombre": "Ana", "cp-edad": "40", "cp-escuela": "no va"},
                {"_fila": vacia},
            )
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.respuestas()["g-hogar"],
            [
                {"_fila": FILA_A, "cp-nombre": "Juan", "cp-edad": 9, "cp-escuela": "N° 5"},
                {"_fila": FILA_B, "cp-nombre": "Ana", "cp-edad": 40},
            ],
        )

    def test_los_obligatorios_de_cada_fila_los_marca_enviar_a_validacion(self):
        form = self._form(_post({"_fila": FILA_A, "cp-edad": "9"}))
        self.assertTrue(form.is_valid(), "el borrador se guarda incompleto")
        form.marcar_faltantes()
        self.assertIn(f"cp-nombre__{FILA_A}", form.errors)
        self.assertIn(f"cp-escuela__{FILA_A}", form.errors)

    def test_filas_mal_armadas_o_de_mas_no_pasan(self):
        mal = self._form({"formulario-g-hogar__filas": "no-es-un-uuid"})
        self.assertFalse(mal.is_valid())
        self.assertIn("mal armada", " ".join(mal.non_field_errors()))
        muchas = self._form(_post(*({"_fila": str(uuid.uuid4()), "cp-nombre": "X"} for _ in range(MAXIMO_FILAS + 1))))
        self.assertFalse(muchas.is_valid())
        self.assertIn("hasta 50 filas", " ".join(muchas.non_field_errors()))

    def test_un_post_con_miles_de_ids_se_corta_en_el_tope_y_es_rapido(self):
        ids = ",".join(str(uuid.uuid4()) for _ in range(10000))
        inicio = time.perf_counter()
        form = self._form({"formulario-g-hogar__filas": ids})
        duracion = time.perf_counter() - inicio
        self.assertLess(duracion, 1.0)
        self.assertFalse(form.is_valid())
        self.assertIn("hasta 50 filas", " ".join(form.non_field_errors()))
        [loop] = form.grupos()
        self.assertEqual(len(loop["filas"]), MAXIMO_FILAS)

    def test_un_id_de_fila_no_canonico_no_pasa(self):
        form = self._form({"formulario-g-hogar__filas": f"urn:uuid:{uuid.uuid4()}"})
        self.assertFalse(form.is_valid())
        self.assertIn("mal armada", " ".join(form.non_field_errors()))

    def test_el_archivo_de_una_fila_lleva_su_fila(self):
        datos = _post({"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": "40"})
        form = self._form(datos, {f"formulario-cp-dni__{FILA_A}": _pdf("dni.pdf")}, archivo=True)
        self.assertTrue(form.is_valid(), form.errors)
        [(clave, archivo, fila)] = form.archivos()
        self.assertEqual((clave, fila), ("cp-dni", FILA_A))
        self.assertEqual(form.respuestas()["g-hogar"][0]["cp-dni"], "dni.pdf")
        self.assertEqual(sin_archivos(foto_hogar(True), form.respuestas())["g-hogar"][0].get("cp-dni"), None)

    def test_el_componente_dibuja_filas_prototipo_y_oculto(self):
        form = self._form(guardadas={"g-hogar": [{"_fila": FILA_A, "cp-nombre": "Ana"}]})
        [loop] = form.grupos()
        html = render_to_string("programas/dispositivos/legajo/_formulario_tipo_filas.html", {"grupo": loop})
        self.assertIn('data-loop="g-hogar"', html)
        self.assertIn(f'name="formulario-g-hogar__filas" value="{FILA_A}"', html)
        self.assertIn(f'data-loop-fila="{FILA_A}"', html)
        self.assertIn("Integrante 1", html)
        self.assertIn("<template data-loop-prototipo>", html)
        self.assertIn(f'name="formulario-cp-nombre__{MARCA_FILA_NUEVA}"', html)
        self.assertIn("Agregar integrante", html)

    def test_pocas_preguntas_de_un_renglon_van_en_tabla(self):
        [loop] = self._form().grupos()
        html = render_to_string("programas/dispositivos/legajo/_formulario_tipo_filas.html", {"grupo": loop})
        self.assertIn("nodo-filas-repetibles--tabla", html)
        self.assertIn('data-loop-columnas="3"', html)
        self.assertIn("nodo-filas-repetibles__encabezado", html)

    def test_lo_que_no_entra_en_un_renglon_queda_en_tarjetas(self):
        [loop] = self._form(archivo=True).grupos()
        html = render_to_string("programas/dispositivos/legajo/_formulario_tipo_filas.html", {"grupo": loop})
        self.assertNotIn("nodo-filas-repetibles--tabla", html)
        self.assertNotIn("nodo-filas-repetibles__encabezado", html)

        texto = {"tipo_item": "texto", "clave": "t-1", "texto": "Aclaración"}
        campos = [_campo(f"cp-{n}", f"Campo {n}") for n in range(MAXIMO_COLUMNAS_TABLA + 1)]
        self.assertTrue(entra_en_tabla(campos[:-1]))
        self.assertFalse(entra_en_tabla(campos), "una columna de más")
        self.assertFalse(entra_en_tabla([campos[0], texto]))
        self.assertFalse(entra_en_tabla([_campo("cp-m", "Varias", tipo="SELECTOR_MULTIPLE")]))
        self.assertFalse(entra_en_tabla([_campo("cp-f", "Firma", tipo="FIRMA")]))
        self.assertFalse(entra_en_tabla([]))


class PasoDosDelLinkTests(SimpleTestCase):
    IDENTIFICACION = {"dni": "30111222", "sexo": "F", "origen": "manual", "datos": {}}

    def _form(self, data=None, files=None, archivo=False):
        definicion = {"version": 1, "canal": "link", "items": foto_hogar(archivo)["items"]}
        return InscripcionPaso2Form(data, files, definicion=definicion, identificacion=self.IDENTIFICACION)

    def test_exige_los_obligatorios_visibles_de_cada_fila(self):
        form = self._form(
            _post(
                {"_fila": FILA_A, "cp-edad": "40"}, {"_fila": FILA_B, "cp-nombre": "Juan", "cp-edad": "9"}, prefijo=""
            )
        )
        self.assertFalse(form.is_valid())
        self.assertIn(f"cp-nombre__{FILA_A}", form.errors)
        self.assertNotIn(f"cp-escuela__{FILA_A}", form.errors, "a los 40 no se pide escuela")
        self.assertIn(f"cp-escuela__{FILA_B}", form.errors)

    def test_la_fila_vacia_por_defecto_no_exige_nada_y_no_se_guarda(self):
        form = self._form(_post({"_fila": FILA_A}, prefijo=""))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.respuestas()["g-hogar"], [])

    def test_guarda_las_filas_y_el_archivo_con_su_fila(self):
        form = self._form(
            _post({"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": "40", "cp-escuela": "no va"}, prefijo=""),
            {f"cp-dni__{FILA_A}": _pdf("dni.pdf")},
            archivo=True,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.respuestas()["g-hogar"], [{"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": 40, "cp-dni": "dni.pdf"}]
        )
        [(clave, _item, _archivo, fila)] = form.archivos()
        self.assertEqual((clave, fila), ("cp-dni", FILA_A))

    def test_el_paso_2_dibuja_el_componente(self):
        form = self._form()
        [loop] = form.grupos()
        html = render_to_string(
            "components/_filas_repetibles.html",
            {"loop": loop, "campo_template": "portal/inscripcion/_campo_fila.html"},
        )
        self.assertIn('name="g-hogar__filas"', html)
        self.assertIn("Agregar integrante", html)


@override_settings(CONSTRUCTOR_GRUPOS_REPETIBLES=True)
class AltaDelDispositivoConLoopTests(_Base):
    """De punta a punta en P3: el loop del formulario del tipo se guarda con sus filas y el archivo de cada
    fila queda atado a ella."""

    def setUp(self):
        super().setUp()
        self._mutar(
            self.diseno,
            lambda: constructor.crear_grupo(
                self.diseno,
                {"etiqueta": "Personal", "subtitulo": "", "canal": "ambos",
                 "repeticion": {"etiqueta_fila": "Persona", "texto_boton": ""}},
            ),
        )  # fmt: skip
        self.loop = self.diseno.items.get(etiqueta="Personal")
        self.nombre = self._campo(self.diseno, self.loop, "Nombre del agente", obligatorio=True)
        self.titulo = self._campo(self.diseno, self.loop, "Título habilitante", "ARCHIVO")

    def test_guarda_las_filas_y_el_archivo_de_cada_una(self):
        datos = self._datos(respuestas={self.camas: "12", self.cocina: "No"})
        datos["formulario-" + self.loop.clave + "__filas"] = f"{FILA_A},{FILA_B}"
        datos[f"formulario-{self.nombre.clave}__{FILA_A}"] = "Ana"
        datos[f"formulario-{self.nombre.clave}__{FILA_B}"] = "Luis"
        datos[f"formulario-{self.titulo.clave}__{FILA_B}"] = _pdf("titulo.pdf")
        respuesta = self.client.post(self.crear, datos)
        self.assertEqual(respuesta.status_code, 302, respuesta.content.decode()[:2000])
        dispositivo = Dispositivo.objects.get(codigo="FA-1")
        filas = self._fila(dispositivo).respuestas[self.loop.clave]
        self.assertEqual([f["_fila"] for f in filas], [FILA_A, FILA_B])
        self.assertEqual(filas[0][self.nombre.clave], "Ana")
        adjunto = AdjuntoRespuestaAlta.objects.get(respuestas__dispositivo=dispositivo, clave=self.titulo.clave)
        self.assertEqual(adjunto.fila, FILA_B)
