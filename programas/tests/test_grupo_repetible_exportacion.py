"""Grupo repetible en la exportación y los gráficos de Becas (#1498, épica #1491, análisis #1492).

RN-L14: el reporte «Respuestas» suma una hoja por loop (xlsx) o un CSV aparte (``?loop=``) con el ID,
el DNI y el nombre del caso, el número de fila y una columna por pregunta; la hoja de casos no abre
columnas por el loop. RN-L13: un selector dentro de un loop se grafica aparte contando filas y la
pregunta general que también se hace por fila avisa.
"""

import csv
from datetime import timedelta
from io import BytesIO, StringIO

from django.db import connection
from django.test.utils import CaptureQueriesContext
from openpyxl import load_workbook

from programas.models import AdjuntoFormulario, ItemDiseno, TipoCampo
from programas.services import dashboard_becas as svc
from programas.tests.test_dashboard_becas import HOY
from programas.tests.test_export_respuestas_streaming import ExportRespuestasBase, cuerpo
from programas.tests.test_grupo_repetible import FILA_A, FILA_B

FILA_C = "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f"


class _ConLoop(ExportRespuestasBase):
    def setUp(self):
        super().setUp()
        self.loop = ItemDiseno.objects.create(
            diseno=self.diseno,
            tipo=ItemDiseno.Tipo.GRUPO,
            clave="g-hogar",
            etiqueta="Integrantes",
            orden=95,
            repeticion={"etiqueta_fila": "Integrante", "texto_boton": ""},
        )
        en_loop = {"padre": self.loop}
        self._propio("cp-nombre", "Nombre", [], orden=0, tipo=TipoCampo.STRING, **en_loop)
        self._propio("cp-parentesco", "Parentesco", ["Madre", "Hijo"], orden=1, **en_loop)
        self._propio(
            "cp-escuela",
            "Escuela",
            ["Pública", "Privada"],
            orden=2,
            condicion={"modo": "todas", "reglas": [{"fuente": "cp-parentesco", "op": "es", "valor": "Hijo"}]},
            **en_loop,
        )
        self._propio("cp-dni", "Foto del DNI", [], orden=3, tipo=TipoCampo.ARCHIVO, **en_loop)
        self.caso = self._formulario(
            self.rel_propio,
            creado=HOY - timedelta(days=1),
            ciudadano=self._ciudadano("30111222"),
            data={"globales": {}, "requisitos": {}},
            respuestas={
                "cp-madre": "Sí",
                "g-hogar": [
                    {"_fila": FILA_A, "cp-nombre": "Ana", "cp-parentesco": "Madre"},
                    {"_fila": FILA_B, "cp-nombre": "Leo", "cp-parentesco": "Hijo", "cp-escuela": "Pública"},
                    # La escuela de una madre no se pedía: no es una respuesta.
                    {"_fila": FILA_C, "cp-nombre": "Eva", "cp-parentesco": "Madre", "cp-escuela": "Privada"},
                ],
            },
        )
        AdjuntoFormulario.objects.create(formulario=self.caso, clave="cp-dni", fila=FILA_B, archivo="adj/dni-leo.jpg")

    def _propio(self, clave, texto, opciones, orden=90, condicion=None, tipo=TipoCampo.SELECTOR, padre=None):
        return ItemDiseno.objects.create(
            diseno=self.diseno,
            tipo=ItemDiseno.Tipo.CAMPO,
            clave=clave,
            padre=padre or self.grupo,
            orden=orden,
            condicion=condicion,
            propio={"texto": texto, "tipo": tipo, "opciones": opciones, "obligatorio": False},
        )


class HojaDelLoopTests(_ConLoop):
    def test_una_fila_por_fila_con_lo_oculto_vacio_y_el_archivo_de_su_fila(self):
        [de_loop] = svc.respuestas_de_loops_en_lotes(self.conv_propia, incluir_publicos=True)
        self.assertEqual((de_loop.clave, de_loop.titulo), ("g-hogar", "Integrantes"))
        self.assertEqual(
            de_loop.reporte.encabezados,
            ("ID caso", "DNI", "Apellido y nombre", "N.º de fila", "Nombre", "Parentesco", "Escuela", "Foto del DNI"),
        )
        filas = list(de_loop.reporte.filas)
        self.assertEqual(
            [fila[3:] for fila in filas],
            [
                (1, "Ana", "Madre", "", ""),
                (2, "Leo", "Hijo", "Pública", "dni-leo.jpg"),
                (3, "Eva", "Madre", "", ""),
            ],
        )
        self.assertEqual({fila[:2] for fila in filas}, {(self.caso.pk, "30111222")})

    def test_la_hoja_de_casos_no_abre_columnas_por_el_loop(self):
        reporte, _ = svc.respuestas_por_persona_en_lotes(self.conv_propia, incluir_publicos=True)
        cabeceras = list(reporte.encabezados)
        for texto in ("Nombre", "Parentesco", "Escuela", "Foto del DNI"):
            self.assertNotIn(texto, cabeceras)
        self.assertFalse([c for c in cabeceras if "g-hogar" in c or "ya no está" in c])
        [fila] = [f for f in reporte.filas if f[4] == self.caso.pk]
        self.assertNotIn("dni-leo.jpg", fila)

    def test_una_respuesta_anterior_al_loop_sigue_saliendo_en_la_hoja_de_casos(self):
        # Un caso respondido antes de que el grupo fuera repetible, o de mover la pregunta
        # adentro, tiene la respuesta en la raiz y no en la lista del loop.
        clave_global = f"pg-{self.q_laboral.pk}"
        ItemDiseno.objects.filter(diseno=self.diseno, clave=clave_global).update(padre=self.loop)
        viejo = self._formulario(
            self.rel_propio,
            creado=HOY - timedelta(days=2),
            ciudadano=self._ciudadano("30111333"),
            data={"globales": {str(self.q_laboral.pk): "Si"}, "requisitos": {}},
            respuestas={"cp-parentesco": "Madre"},
        )
        reporte, _ = svc.respuestas_por_persona_en_lotes(self.conv_propia, incluir_publicos=True)
        [fila] = [f for f in reporte.filas if f[4] == viejo.pk]
        self.assertIn("Madre", fila)
        self.assertIn("Si", fila)
        self.assertEqual(sum("ya no est" in c for c in reporte.encabezados), 2)

    def test_una_convocatoria_sin_loops_no_suma_nada(self):
        self.assertEqual(svc.respuestas_de_loops_en_lotes(self.conv_ajena, incluir_publicos=True), [])
        self.assertEqual(
            svc.loops_por_convocatoria([self.conv_propia, self.conv_ajena]),
            {self.conv_propia.pk: [{"clave": "g-hogar", "titulo": "Integrantes"}]},
        )


class DescargaTests(_ConLoop):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_el_xlsx_suma_una_hoja_por_loop(self):
        libro = load_workbook(BytesIO(cuerpo(self.client.get(self._url(self.conv_propia, "xlsx")))))
        self.assertEqual(libro.sheetnames, ["Respuestas", "Integrantes"])
        filas = list(libro["Integrantes"].values)
        self.assertIn(
            ("ID caso", "DNI", "Apellido y nombre", "N.º de fila", "Nombre", "Parentesco", "Escuela", "Foto del DNI"),
            filas,
        )

    def test_el_xlsx_sin_loops_tiene_una_hoja(self):
        libro = load_workbook(BytesIO(cuerpo(self.client.get(self._url(self.conv_ajena, "xlsx")))))
        self.assertEqual(libro.sheetnames, ["Respuestas"])

    def test_el_csv_de_un_loop_es_un_archivo_aparte(self):
        respuesta = self.client.get(self._url(self.conv_propia, "csv") + "?loop=g-hogar")
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("integrantes.csv", respuesta["Content-Disposition"])
        filas = list(csv.reader(StringIO(cuerpo(respuesta).decode("utf-8-sig"))))
        self.assertIn([str(self.caso.pk), "30111222"], [f[:2] for f in filas])
        self.assertIn("Leo", [celda for fila in filas for celda in fila])

    def test_un_loop_que_no_existe_es_404(self):
        self.assertEqual(self.client.get(self._url(self.conv_propia, "csv") + "?loop=g-otro").status_code, 404)


class GraficosPorFilaTests(_ConLoop):
    def _preguntas(self):
        return {p.clave: p for p in svc.preguntas_graficables(self.admin, self.programa)}

    def test_el_selector_del_loop_se_grafica_aparte_contando_filas(self):
        preguntas = self._preguntas()
        clave = f"fila:{self.conv_propia.pk}:cp-parentesco"
        self.assertIn(clave, preguntas)
        self.assertNotIn("cp-parentesco", preguntas, "no es una pregunta de casos")
        self.assertIn("Por fila en «Integrantes»", preguntas[clave].origen)

        filtros = svc.Filtros()
        dist = svc.distribucion_respuestas(self.admin, self.programa, filtros, clave, catalogo=preguntas.values())
        self.assertEqual((dist.base, dist.unidad), (3, "filas"))
        self.assertEqual({o["opcion"]: o["total"] for o in dist.opciones}, {"Madre": 2, "Hijo": 1})

        escuela = svc.distribucion_respuestas(
            self.admin, self.programa, filtros, f"fila:{self.conv_propia.pk}:cp-escuela", catalogo=preguntas.values()
        )
        self.assertEqual(escuela.base, 1, "la escuela de Eva no se pedía")
        self.assertEqual({o["opcion"]: o["total"] for o in escuela.opciones}, {"Pública": 1, "Privada": 0})
        self.assertEqual(dist.to_dict()["unidad"], "filas")

    def test_la_pregunta_general_que_tambien_se_hace_por_fila_avisa(self):
        item = self.diseno.items.get(clave=f"pg-{self.q_laboral.pk}")
        item.padre = self.loop
        item.save(update_fields=["padre"])
        preguntas = self._preguntas()
        self.assertIn("por fila", preguntas[f"global:{self.q_laboral.pk}"].aviso)
        self.assertIn(f"fila:{self.conv_propia.pk}:pg-{self.q_laboral.pk}", preguntas)
        self.assertEqual(preguntas[f"global:{self.q_transporte.pk}"].aviso, "")


class GraficosPorFilaOptimizadosTests(_ConLoop):
    """La pregunta por fila corre el motor de condiciones solo si el loop o sus campos
    tienen condición, y las preguntas del mismo loop se cuentan en una sola pasada."""

    def _preguntas(self):
        return {p.clave: p for p in svc.preguntas_graficables(self.admin, self.programa)}

    def test_con_condicion_en_el_loop_lleva_plan(self):
        preguntas = self._preguntas()
        self.assertTrue(preguntas[f"fila:{self.conv_propia.pk}:cp-parentesco"].plan)

    def test_sin_condicion_no_lleva_plan_y_cuenta_igual(self):
        ItemDiseno.objects.filter(diseno=self.diseno, clave="cp-escuela").update(condicion=None)
        preguntas = self._preguntas()
        clave = f"fila:{self.conv_propia.pk}:cp-escuela"
        self.assertEqual(preguntas[clave].plan, ())
        dist = svc.distribucion_respuestas(self.admin, self.programa, svc.Filtros(), clave, catalogo=preguntas.values())
        # Sin condición, la escuela de Eva sí es una respuesta.
        self.assertEqual({o["opcion"]: o["total"] for o in dist.opciones}, {"Pública": 1, "Privada": 1})

    def test_dos_selectores_del_mismo_loop_cuestan_lo_mismo_que_uno(self):
        preguntas = self._preguntas()
        claves = [f"fila:{self.conv_propia.pk}:cp-parentesco", f"fila:{self.conv_propia.pk}:cp-escuela"]
        alcance = svc.resolver_alcance(self.admin, self.programa, svc.Filtros())
        catalogo = list(preguntas.values())
        with CaptureQueriesContext(connection) as una:
            svc.distribuciones_respuestas(
                self.admin, self.programa, svc.Filtros(), claves=claves[:1], alcance=alcance, catalogo=catalogo
            )
        with CaptureQueriesContext(connection) as dos:
            resultado = svc.distribuciones_respuestas(
                self.admin, self.programa, svc.Filtros(), claves=claves, alcance=alcance, catalogo=catalogo
            )
        self.assertEqual(len(dos), len(una))
        self.assertEqual([d.base for d in resultado], [3, 1])
