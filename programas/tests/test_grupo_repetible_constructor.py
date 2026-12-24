"""Grupo repetible en el constructor (#1494, épica #1491, análisis #1492).

Marcar un grupo como repetible (con el flag del ambiente), qué no puede ser un loop
(RN-L3), qué no puede ir adentro (RN-L2), las condiciones que lo cruzan (RN-L7, RN-L9)
y lo que la pantalla recibe para el modal, el editor de condiciones y la vista previa.
"""

from django.test import override_settings

from programas.models import ItemDiseno, OrigenRequisito, PreguntaGlobal
from programas.services import constructor
from programas.services.diseno import clave_pregunta, clave_requisito
from programas.tests.test_constructor import _Base

HABILITADO = override_settings(CONSTRUCTOR_GRUPOS_REPETIBLES=True)


class _ConLoop(_Base):
    def _crear_loop(self, etiqueta_fila="Integrante"):
        resp = self._form(
            "formulario_grupo_crear",
            {"etiqueta": "Integrantes", "subtitulo": "", "canal": "ambos", "repetible": "on",
             "etiqueta_fila": etiqueta_fila, "texto_boton": "Agregar integrante"},
        )  # fmt: skip
        self.assertEqual(resp.status_code, 200, resp.content)
        return self._diseno().items.get(etiqueta="Integrantes")

    def _propio_en(self, grupo, texto="Edad", tipo="INT"):
        resp = self._form(
            "formulario_propio_crear",
            {"padre": grupo.clave, "texto": texto, "tipo": tipo, "obligatorio": "on", "canal": "ambos"},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return self._diseno().items.get(padre=grupo, propio__texto=texto)


class MarcarRepetibleTests(_ConLoop):
    def test_con_el_flag_apagado_no_se_marca(self):
        resp = self._form(
            "formulario_grupo_crear",
            {"etiqueta": "Integrantes", "subtitulo": "", "canal": "ambos", "repetible": "on"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("todavía no están habilitados", resp.json()["message"])
        self.assertFalse(self._diseno().items.filter(etiqueta="Integrantes").exists())

    @HABILITADO
    def test_un_grupo_propio_se_marca_y_la_pantalla_lo_sabe(self):
        loop = self._crear_loop()
        self.assertEqual(loop.repeticion, {"etiqueta_fila": "Integrante", "texto_boton": "Agregar integrante"})

        resp = self._form(
            "formulario_item_editar", {"etiqueta": "Integrantes", "subtitulo": "", "canal": "ambos"}, loop.clave
        )
        self.assertEqual(resp.status_code, 200)
        cuerpo = self._json("formulario_mover", {"clave": loop.clave, "padre": None, "posicion": 0}).json()
        self.assertIsNone(self._item(loop.clave).repeticion, "sin la casilla, el grupo deja de ser un loop")
        self.assertTrue(cuerpo["datos"]["repetibles"]["habilitado"])

    @HABILITADO
    def test_el_badge_y_los_datos_del_loop(self):
        loop = self._crear_loop()
        cuerpo = self._json("formulario_mover", {"clave": loop.clave, "padre": None, "posicion": 0}).json()
        self.assertIn("Repetible · Integrante", cuerpo["html"])
        dato = next(i for i in cuerpo["datos"]["items"] if i["clave"] == loop.clave)
        self.assertEqual(dato["repetible"]["etiqueta_fila"], "Integrante")
        self.assertTrue(dato["puede_ser_repetible"])
        catalogo = next(i for i in cuerpo["datos"]["items"] if i["clave"] == "g-datos_personales")
        self.assertFalse(catalogo["puede_ser_repetible"])

    @HABILITADO
    def test_un_grupo_del_catalogo_o_automatico_no_puede_ser_loop(self):
        for clave in ("g-datos_personales", "g-segmento"):
            with self.subTest(clave=clave):
                resp = self._form(
                    "formulario_item_editar",
                    {"etiqueta": "X", "subtitulo": "", "canal": "ambos", "repetible": "on"},
                    clave,
                )
                self.assertEqual(resp.status_code, 400)
                self.assertIn("Solo un grupo propio puede ser repetible", resp.json()["message"])
                self.assertIsNone(self._item(clave).repeticion)

    def test_con_el_flag_apagado_un_loop_existente_se_sigue_editando(self):
        with HABILITADO:
            loop = self._crear_loop()
        resp = self._form(
            "formulario_item_editar",
            {"etiqueta": "Hogar", "subtitulo": "", "canal": "ambos", "repetible": "on", "etiqueta_fila": "Integrante"},
            loop.clave,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(self._item(loop.clave).es_repetible)


@HABILITADO
class QueVaAdentroTests(_ConLoop):
    def test_un_requisito_del_catalogo_comun_entra(self):
        loop = self._crear_loop()
        resp = self._json(
            "formulario_mover", {"clave": clave_requisito(self.nivel), "padre": loop.clave, "posicion": 0}
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_un_dato_del_legajo_no_entra(self):
        loop = self._crear_loop()
        telefono = PreguntaGlobal.objects.get(origen=OrigenRequisito.LEGAJO, vinculo="telefono")
        resp = self._json("formulario_mover", {"clave": clave_pregunta(telefono), "padre": loop.clave, "posicion": 0})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("legajo", resp.json()["message"])
        self.assertNotEqual(self._item(clave_pregunta(telefono)).padre_id, loop.pk)

    def test_un_campo_que_va_a_siis_no_entra(self):
        loop = self._crear_loop()
        self.tenencia.destino_siis = PreguntaGlobal.DestinoSiis.choices[1][0]
        self.tenencia.save()
        resp = self._json(
            "formulario_mover", {"clave": clave_pregunta(self.tenencia), "padre": loop.clave, "posicion": 0}
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("SIIS", resp.json()["message"])

    def test_un_grupo_no_entra_en_un_loop(self):
        loop = self._crear_loop()
        resp = self._json("formulario_mover", {"clave": "g-segmento", "padre": loop.clave, "posicion": 0})
        self.assertEqual(resp.status_code, 400)


@HABILITADO
class CondicionesQueCruzanElLoopTests(_ConLoop):
    def _condicion(self, clave, **regla):
        return self._json("formulario_condicion", {"condicion": {"modo": "todas", "reglas": [regla]}}, clave)

    def _grupo_despues(self):
        resp = self._form("formulario_grupo_crear", {"etiqueta": "Apoyos", "subtitulo": "", "canal": "ambos"})
        self.assertEqual(resp.status_code, 200)
        return self._diseno().items.get(etiqueta="Apoyos")

    def test_desde_afuera_hace_falta_el_cuantificador(self):
        loop = self._crear_loop()
        edad = self._propio_en(loop)
        apoyos = self._grupo_despues()

        sin = self._condicion(apoyos.clave, fuente=edad.clave, op="lt", valor=18)
        self.assertEqual(sin.status_code, 400)
        self.assertIn("alguna, en ninguna o en todas", sin.json()["message"])

        con = self._condicion(apoyos.clave, fuente=edad.clave, op="lt", valor=18, filas="alguna")
        self.assertEqual(con.status_code, 200, con.content)
        self.assertEqual(self._item(apoyos.clave).condicion["reglas"][0]["filas"], "alguna")

    def test_adentro_de_la_fila_no_lleva_cuantificador(self):
        loop = self._crear_loop()
        edad = self._propio_en(loop)
        escuela = self._propio_en(loop, texto="Escuela", tipo="STRING")
        self.assertEqual(self._condicion(escuela.clave, fuente=edad.clave, op="lt", valor=18).status_code, 200)

    def test_la_cantidad_de_filas_como_fuente_y_desmarcar_el_loop_que_se_usa(self):
        loop = self._crear_loop()
        self._propio_en(loop)
        apoyos = self._grupo_despues()
        self.assertEqual(self._condicion(apoyos.clave, fuente=loop.clave, op="ge", valor=3).status_code, 200)

        resp = self._form(
            "formulario_item_editar", {"etiqueta": "Integrantes", "subtitulo": "", "canal": "ambos"}, loop.clave
        )
        self.assertEqual(resp.status_code, 400, "un loop que otra condición mira no se desmarca")
        self.assertEqual(
            resp.json()["message"],
            "Apoyos: Regla 1: depende de cuántas filas tiene «Integrantes», que no es un grupo repetible. "
            "Cambiá o quitá primero esa condición.",
        )
        self.assertTrue(self._item(loop.clave).es_repetible)

    def test_sacar_del_loop_un_campo_que_se_mira_con_cuantificador(self):
        loop = self._crear_loop()
        edad = self._propio_en(loop)
        apoyos = self._grupo_despues()
        self._condicion(apoyos.clave, fuente=edad.clave, op="lt", valor=18, filas="todas")
        resp = self._json("formulario_mover", {"clave": edad.clave, "padre": "g-segmento", "posicion": 0})
        self.assertEqual(resp.status_code, 400)
        mensaje = resp.json()["message"]
        self.assertIn("(en todas las filas), que no está en un grupo repetible. Cambiá o quitá primero", mensaje)
        self.assertNotIn(edad.clave, mensaje)
        self.assertEqual(self._item(edad.clave).padre_id, loop.pk)

    def test_el_editor_recibe_los_cuantificadores(self):
        operadores = constructor.operadores()
        self.assertEqual(set(operadores["cuantificadores"]), {"alguna", "ninguna", "todas"})
        self.assertEqual(operadores["cantidad_filas"], ["eq", "ge", "gt", "le", "lt", "ne"])


class CoherenciaSinPantallaTests(_Base):
    """Las reglas valen aunque el loop llegue por otro camino (un INSERT, un restore)."""

    def test_un_loop_del_catalogo_o_con_firma_es_incoherente(self):
        diseno = self._diseno()
        ItemDiseno.objects.filter(diseno=diseno, clave="g-segmento").update(repeticion={"etiqueta_fila": "X"})
        items = list(diseno.items.select_related("pregunta", "requisito", "grupo_catalogo", "padre"))
        errores = constructor.errores_de_loops(items)
        self.assertIn("g-segmento", errores)
