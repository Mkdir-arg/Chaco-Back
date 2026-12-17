"""Grupo repetible del constructor (#1493, épica #1491, análisis #1492).

La base del loop: cómo viaja en la foto, que los lectores de «una respuesta por campo»
no lo ven, el motor de condiciones fila por fila y desde afuera, y la validación de las
filas en los tres lugares que reciben respuestas de la app (alta de Becas, relevamiento
edilicio y formularios de Dispositivos). Lo que decide el motor caso por caso, contra el
navegador, está en ``condiciones_paridad.json``.
"""

from datetime import date
from io import StringIO
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from programas.models import (
    Convocatoria,
    DisenoFormulario,
    Formulario,
    ItemDiseno,
    PreguntaGlobal,
    Relevamiento,
    Segmento,
    TipoCampo,
)
from programas.services import campo as servicio_campo
from programas.services import condiciones
from programas.services.becas import definicion_formulario
from programas.services.diseno import items_ordenados, items_planos, obtener_o_crear_diseno, serializar
from programas.services.filas import celdas, problemas_de_forma
from programas.services.foto_campos import (
    MAXIMO_FILAS,
    campos_de,
    claves_de_respuesta,
    repetibles_de,
    todos_los_campos,
)
from programas.services.respuestas import foto_definicion, legacy_desde_respuestas, planos_de
from programas.services.respuestas_dispositivo import faltantes_de
from programas.services.validacion_relevamiento import validar_respuestas_de_campo
from programas.validadores import validar_condicion_json

FILA_A = "6f1c0d3e-2b44-4f0e-9a51-1b2c3d4e5f60"
FILA_B = "0a9b8c7d-6e5f-4a3b-8c2d-1e0f9a8b7c6d"


def _campo(clave, texto, tipo="STRING", obligatorio=False, condicion=None, **extra):
    return {
        "tipo_item": "campo",
        "clave": clave,
        "texto": texto,
        "tipo": tipo,
        "obligatorio": obligatorio,
        "opciones": extra.pop("opciones", []),
        "condicion": condicion,
        **extra,
    }


def foto_familia():
    """Datos del titular, un loop «Integrantes» (nombre, edad y escuela si es menor) y un
    grupo que aparece si algún integrante tiene discapacidad."""
    return {
        "version": 3,
        "items": [
            {
                "tipo_item": "grupo",
                "clave": "g-titular",
                "titulo": "Titular",
                "items": [_campo("cp-tel", "Teléfono")],
            },
            {
                "tipo_item": "grupo",
                "clave": "g-familia",
                "titulo": "Integrantes del hogar",
                "repetible": {"etiqueta_fila": "Integrante", "texto_boton": "Agregar integrante", "maximo": 50},
                "items": [
                    _campo("cp-nombre", "Nombre", obligatorio=True),
                    _campo("cp-edad", "Edad", tipo="INT", obligatorio=True),
                    _campo(
                        "cp-escuela",
                        "Escuela",
                        obligatorio=True,
                        condicion={"modo": "todas", "reglas": [{"fuente": "cp-edad", "op": "lt", "valor": 18}]},
                    ),
                    _campo("cp-disc", "Discapacidad", tipo="SELECTOR", opciones=["Sí", "No"]),
                    _campo("cp-dni-foto", "Foto del DNI", tipo="ARCHIVO"),
                ],
            },
            {
                "tipo_item": "grupo",
                "clave": "g-apoyos",
                "titulo": "Apoyos",
                "condicion": {
                    "modo": "todas",
                    "reglas": [{"fuente": "cp-disc", "op": "es", "valor": "Sí", "filas": "alguna"}],
                },
                "items": [_campo("cp-apoyo", "¿Qué apoyo necesita?", obligatorio=True)],
            },
        ],
    }


def familia(*filas):
    return {"g-familia": list(filas)}


class FotoTests(SimpleTestCase):
    """Los campos de un loop son una sola clave de respuesta para los lectores de siempre."""

    def test_campos_de_no_ve_los_campos_del_loop(self):
        foto = foto_familia()
        self.assertEqual([c["clave"] for c in campos_de(foto)], ["cp-tel", "cp-apoyo"])
        self.assertEqual(
            [c["clave"] for c in todos_los_campos(foto)],
            ["cp-tel", "cp-nombre", "cp-edad", "cp-escuela", "cp-disc", "cp-dni-foto", "cp-apoyo"],
        )
        self.assertEqual(claves_de_respuesta(foto), {"cp-tel", "g-familia", "cp-apoyo"})
        [(grupo, campos)] = repetibles_de(foto)
        self.assertEqual(grupo["clave"], "g-familia")
        self.assertEqual(len(campos), 5)

    def test_los_planos_marcan_el_loop(self):
        planos = {p["clave"]: p for p in planos_de(foto_familia())}
        self.assertTrue(planos["g-familia"]["repetible"])
        self.assertNotIn("repetible", planos["g-titular"])
        self.assertEqual(planos["cp-edad"]["padre"], "g-familia")

    def test_el_loop_nunca_llega_al_contrato_anterior(self):
        """RN-L10: ``data`` lo leen SIIS, los gráficos del catálogo y la app vieja."""
        respuestas = {"cp-tel": "3624", **familia({"_fila": FILA_A, "cp-nombre": "Ana"})}
        data, fijos = legacy_desde_respuestas(respuestas, foto_familia())
        self.assertEqual(data, {"globales": {}, "requisitos": {}})
        self.assertEqual(fijos, {})


class MotorTests(SimpleTestCase):
    def _aplicar(self, respuestas):
        return condiciones.aplicar(planos_de(foto_familia()), respuestas, date(2026, 8, 28))

    def test_cada_fila_decide_sola_y_lo_oculto_se_descarta(self):
        _, ocultos, efectivas = self._aplicar(
            familia(
                {"_fila": FILA_A, "cp-nombre": "Juan", "cp-edad": "12", "cp-escuela": "N° 5"},
                {"_fila": FILA_B, "cp-nombre": "Ana", "cp-edad": "40", "cp-escuela": "no va"},
            )
        )
        self.assertEqual(
            efectivas["g-familia"],
            [
                {"_fila": FILA_A, "cp-nombre": "Juan", "cp-edad": "12", "cp-escuela": "N° 5"},
                {"_fila": FILA_B, "cp-nombre": "Ana", "cp-edad": "40"},
            ],
        )
        self.assertIn("g-apoyos", ocultos)

    def test_un_grupo_de_afuera_mira_si_alguna_fila_cumple(self):
        _, ocultos, _ = self._aplicar(familia({"_fila": FILA_A, "cp-disc": "No"}, {"_fila": FILA_B, "cp-disc": "Sí"}))
        self.assertNotIn("g-apoyos", ocultos)

    def test_sin_loops_el_motor_no_cambia(self):
        planos = [{"clave": "a", "tipo": "campo"}, {"clave": "b", "tipo": "campo", "condicion": None}]
        self.assertEqual(condiciones.aplicar(planos, {"a": "x", "b": [1]}), ({"a", "b"}, set(), {"a": "x", "b": [1]}))


class CoherenciaTests(SimpleTestCase):
    """Lo que el constructor tiene que rechazar al cruzar un loop (RN-L6, RN-L7)."""

    def _items(self, condicion_afuera=None, condicion_adentro=None):
        return [
            {"clave": "g", "tipo": "grupo", "repetible": True},
            {"clave": "edad", "tipo": "campo", "tipo_campo": TipoCampo.INT, "padre": "g"},
            {"clave": "escuela", "tipo": "campo", "tipo_campo": TipoCampo.STRING, "padre": "g",
             "condicion": condicion_adentro},
            {"clave": "h", "tipo": "grupo"},
            {"clave": "x", "tipo": "campo", "tipo_campo": TipoCampo.STRING, "padre": "h",
             "condicion": condicion_afuera},
        ]  # fmt: skip

    def _regla(self, **regla):
        return {"modo": "todas", "reglas": [regla]}

    def test_desde_afuera_un_campo_del_loop_pide_cuantificador(self):
        errores = condiciones.validar_coherencia(self._items(self._regla(fuente="edad", op="lt", valor=18)))
        self.assertIn("elegí si se cumple en alguna", errores["x"][0])
        bien = condiciones.validar_coherencia(self._items(self._regla(fuente="edad", op="lt", valor=18, filas="todas")))
        self.assertEqual(bien, {})

    def test_adentro_de_la_fila_no_lleva_cuantificador(self):
        errores = condiciones.validar_coherencia(
            self._items(condicion_adentro=self._regla(fuente="edad", op="lt", valor=18, filas="alguna"))
        )
        self.assertIn("adentro de la fila", errores["escuela"][0])

    def test_la_cantidad_de_filas_es_un_numero_y_no_desde_adentro(self):
        bien = condiciones.validar_coherencia(self._items(self._regla(fuente="g", op="ge", valor=3)))
        self.assertEqual(bien, {})
        sin_numero = condiciones.validar_coherencia(self._items(self._regla(fuente="g", op="es", valor="3")))
        self.assertIn("cantidad de filas", sin_numero["x"][0])
        propia = condiciones.validar_coherencia(
            self._items(condicion_adentro=self._regla(fuente="g", op="ge", valor=1))
        )
        self.assertIn("su propio grupo", propia["escuela"][0])

    def test_un_campo_suelto_no_lleva_cuantificador(self):
        items = self._items() + [
            {"clave": "y", "tipo": "campo", "tipo_campo": TipoCampo.STRING, "padre": "h",
             "condicion": self._regla(fuente="x", op="completo", filas="alguna")},
        ]  # fmt: skip
        self.assertIn("no está en un grupo repetible", condiciones.validar_coherencia(items)["y"][0])

    def test_la_forma_rechaza_un_cuantificador_desconocido(self):
        with self.assertRaises(Exception) as error:
            validar_condicion_json(self._regla(fuente="edad", op="lt", valor=1, filas="casi todas"))
        self.assertIn("alguna, ninguna o todas", str(error.exception))


class FilasTests(SimpleTestCase):
    def test_celdas_sabe_que_se_mostraba_en_cada_fila(self):
        foto = foto_familia()
        _, _, efectivas = condiciones.aplicar(
            planos_de(foto), familia({"_fila": FILA_A, "cp-edad": "40"}, {"_fila": FILA_B, "cp-edad": "9"})
        )
        escuela = [(c.numero, c.visible) for c in celdas(foto, efectivas) if c.campo["clave"] == "cp-escuela"]
        self.assertEqual(escuela, [(1, False), (2, True)])

    def test_la_forma_de_las_filas(self):
        foto = foto_familia()
        self.assertEqual(problemas_de_forma(foto, familia({"_fila": FILA_A})), [])
        self.assertIn("lista de filas", problemas_de_forma(foto, {"g-familia": "x"})[0][1])
        self.assertIn("sin identificador", problemas_de_forma(foto, familia({"cp-nombre": "Ana"}))[0][1])
        self.assertIn(
            "mismo identificador", problemas_de_forma(foto, familia({"_fila": FILA_A}, {"_fila": FILA_A}))[0][1]
        )
        muchas = familia(*({"_fila": f"00000000-0000-4000-8000-{n:012d}"} for n in range(MAXIMO_FILAS + 1)))
        self.assertIn("el máximo es 50", problemas_de_forma(foto, muchas)[0][1])
        self.assertEqual(problemas_de_forma(foto, muchas, tope=False), [])


class AltaDeLaAppTests(TestCase):
    """El alta de Becas observa y guarda igual (G1-05, RN-L5)."""

    def _revisar(self, respuestas):
        formulario = Formulario(definicion=foto_familia(), respuestas=respuestas, observaciones_carga="")
        return servicio_campo.revisar_carga(formulario, relevamiento=SimpleNamespace(convocatoria=None))

    def test_guarda_las_filas_efectivas_y_observa_lo_que_falta(self):
        revision = self._revisar(
            familia(
                {"_fila": FILA_A, "cp-nombre": "Juan", "cp-edad": "12"},
                {"_fila": FILA_B, "cp-nombre": "Ana", "cp-edad": "cuarenta", "cp-escuela": "no va"},
            )
        )
        self.assertEqual(revision.respuestas["g-familia"][0], {"_fila": FILA_A, "cp-nombre": "Juan", "cp-edad": "12"})
        self.assertIn("Falta la respuesta obligatoria «Escuela (Integrante 1)».", revision.observaciones)
        self.assertIn("«Edad (Integrante 2)» esperaba un número y llegó «cuarenta».", revision.observaciones)
        self.assertFalse(any("no pertenece a la definición" in o for o in revision.observaciones))

    def test_mas_filas_que_el_tope_se_guardan_con_observacion(self):
        filas = [{"_fila": f"00000000-0000-4000-8000-{n:012d}", "cp-nombre": "X", "cp-edad": "30"} for n in range(60)]
        revision = self._revisar(familia(*filas))
        self.assertEqual(len(revision.respuestas["g-familia"]), 60)
        self.assertTrue(any("el máximo es 50" in o for o in revision.observaciones))

    def test_una_respuesta_suelta_a_un_campo_del_loop_se_observa(self):
        """Una app que no entiende loops manda el campo de la fila en el primer nivel."""
        revision = self._revisar({"cp-edad": "40"})
        self.assertIn("La respuesta «cp-edad» no pertenece a la definición del canal app.", revision.observaciones)

    def test_lo_oculto_en_una_fila_se_descarta_con_aviso(self):
        revision = self._revisar(familia({"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": "40", "cp-escuela": "X"}))
        self.assertNotIn("cp-escuela", revision.respuestas["g-familia"][0])
        self.assertIn(
            "Se descartó la respuesta a «Escuela» en Integrante 1: no correspondía pedirla.", revision.observaciones
        )


class RelevamientoYDispositivosTests(SimpleTestCase):
    def test_el_relevamiento_valida_cada_celda_y_exige_los_obligatorios(self):
        efectivas, errores = validar_respuestas_de_campo(
            foto_familia(), familia({"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": "40"})
        )
        self.assertEqual(errores, {})
        self.assertEqual(efectivas["g-familia"], [{"_fila": FILA_A, "cp-nombre": "Ana", "cp-edad": "40"}])

        _, errores = validar_respuestas_de_campo(
            foto_familia(), familia({"_fila": FILA_A, "cp-edad": "x"}, {"_fila": FILA_B, "cp-edad": "30"})
        )
        # Todo lo del loop va bajo su clave, una frase por celda, con la fila en el texto.
        self.assertEqual(set(errores), {"g-familia"})
        self.assertIn("Edad (Integrante 1)", errores["g-familia"])
        self.assertIn("«Nombre (Integrante 1)» es obligatorio.", errores["g-familia"])
        self.assertIn("«Nombre (Integrante 2)» es obligatorio.", errores["g-familia"])

    def test_una_pregunta_del_catalogo_con_grupo_sigue_siendo_un_campo_suelto(self):
        """Auditoría del #1500: el campo del catálogo trae su ``grupo`` del catálogo (un dict). No es la
        marca del loop: falta como siempre, bajo su clave."""
        foto = foto_familia()
        foto["items"][0]["items"].append(
            _campo("pg-7", "Nivel educativo", obligatorio=True, grupo={"clave": "educacion", "nombre": "Educación"})
        )
        _, errores = validar_respuestas_de_campo(foto, {})
        self.assertEqual(errores["pg-7"], "«Nivel educativo» es obligatorio.")

    def test_faltantes_de_dispositivos_nombra_la_fila(self):
        faltan = faltantes_de(foto_familia(), familia({"_fila": FILA_A, "cp-nombre": "Ana"}))
        self.assertEqual(
            [(c["clave"], c["texto"], c["loop"], c["fila"]) for c in faltan],
            [("cp-edad", "Edad (Integrante 1)", "g-familia", FILA_A)],
        )


class DisenoTests(TestCase):
    """El diseño guardado sirve el loop en la foto y la app vieja no lo recibe suelto."""

    def setUp(self):
        call_command("seed_becas", stdout=StringIO())
        segmento = Segmento.objects.create(nombre="Educación", cupo_maximo=100)
        self.convocatoria = Convocatoria.objects.create(
            nombre="Becas 2026", segmento=segmento, fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31)
        )
        territorial = User.objects.create_user("terri-loop", password="x")
        self.relevamiento = Relevamiento.objects.create(
            convocatoria=self.convocatoria, territorial=territorial, fecha_asignada=date(2026, 3, 1), zona="Zona 1"
        )
        self.nivel = PreguntaGlobal.objects.create(
            texto="Nivel educativo", tipo=TipoCampo.SELECTOR, opciones=["Primario", "Secundario"], orden=700
        )
        self.diseno, _ = obtener_o_crear_diseno(self.convocatoria)
        self.loop = ItemDiseno.objects.create(
            diseno=self.diseno,
            tipo=ItemDiseno.Tipo.GRUPO,
            clave="g-familia",
            etiqueta="Integrantes",
            orden=99,
            repeticion={"etiqueta_fila": "Integrante", "texto_boton": ""},
        )
        ItemDiseno.objects.filter(diseno=self.diseno, clave=f"pg-{self.nivel.pk}").update(padre=self.loop)
        ItemDiseno.objects.create(
            diseno=self.diseno,
            tipo=ItemDiseno.Tipo.CAMPO,
            clave="cp-nombre",
            padre=self.loop,
            orden=0,
            propio={"texto": "Nombre", "tipo": TipoCampo.STRING, "obligatorio": True},
        )

    def test_la_foto_lleva_el_loop_con_sus_valores_por_defecto(self):
        grupos = {g["clave"]: g for g in serializar(items_ordenados(self.diseno))}
        self.assertEqual(
            grupos["g-familia"]["repetible"],
            {"etiqueta_fila": "Integrante", "texto_boton": "Agregar otro", "maximo": MAXIMO_FILAS},
        )
        self.assertTrue(all("repetible" not in g for clave, g in grupos.items() if clave != "g-familia"))
        planos = {p["clave"]: p for p in items_planos(items_ordenados(self.diseno))}
        self.assertTrue(planos["g-familia"]["repetible"])

    def test_la_pregunta_del_catalogo_en_el_loop_no_sale_en_las_listas_planas(self):
        definicion = definicion_formulario(self.relevamiento, con_catalogos=False)
        self.assertNotIn(self.nivel.pk, [p["id"] for p in definicion["globales"]])
        [(grupo, campos)] = repetibles_de(definicion)
        self.assertIn(f"pg-{self.nivel.pk}", [c["clave"] for c in campos])
        self.assertNotIn(f"pg-{self.nivel.pk}", [c["clave"] for c in campos_de(foto_definicion(self.relevamiento))])

    def test_un_grupo_comun_no_cambia(self):
        self.assertFalse(ItemDiseno(tipo=ItemDiseno.Tipo.GRUPO).es_repetible)
        self.assertFalse(ItemDiseno(tipo=ItemDiseno.Tipo.CAMPO, repeticion={}).es_repetible)
        self.assertTrue(DisenoFormulario.objects.filter(pk=self.diseno.pk).exists())
