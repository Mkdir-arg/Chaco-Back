"""Importación de personas por Excel, 3/7 (#1473): la validación, sin crear casos."""

from datetime import datetime, timedelta
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook

from core.models import Localidad, Municipio, Provincia
from legajos.models import Ciudadano
from programas.models import (
    FilaImportacion,
    Formulario,
    ImportacionRelevamiento,
    PreguntaGlobal,
    Relevamiento,
    TipoCampo,
)
from programas.services.importacion_relevamiento import HOJA_PERSONAS, PRIMERA_FILA_DATOS, plantilla
from programas.services.lectura_importacion import _elegidas, texto_de
from programas.services.padron import cargar_padron
from programas.services.validacion_importacion import SIN_SENAL, iniciar
from programas.tests.test_importacion_plantilla import BasePlantilla

Estado = ImportacionRelevamiento.Estado
SERVICIO = "programas.services.validacion_importacion"
PERSONA = {"sexo": "F", "nombre": "Ana", "apellido": "Paz", "fecha_nacimiento": "14/03/1991"}


@override_settings(PERSONAS_API_ACTIVA=False)
class BaseValidacion(BasePlantilla):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.usuario = User.objects.create_user("importa")
        ahora = timezone.now()
        Relevamiento.objects.filter(pk=cls.publico.pk).update(
            estado=Relevamiento.Estado.EN_CURSO,
            fecha_asignada=ahora - timedelta(days=1),
            fecha_hasta=ahora + timedelta(days=5),
        )
        cls.publico.refresh_from_db()

    def _personas(self, cantidad, **extra):
        return [{"dni": str(30000001 + n), **PERSONA, **extra} for n in range(cantidad)]

    def _excel(self, personas, modificar=None):
        libro = load_workbook(BytesIO(plantilla(self.publico)))
        hoja = libro[HOJA_PERSONAS]
        columnas = {celda.value: celda.column for celda in hoja[1]}
        for numero, persona in enumerate(personas, start=PRIMERA_FILA_DATOS):
            for clave, valor in persona.items():
                hoja.cell(row=numero, column=columnas[clave], value=valor)
        if modificar:
            modificar(hoja)
        buffer = BytesIO()
        libro.save(buffer)
        return SimpleUploadedFile("personas.xlsx", buffer.getvalue())

    def _subir(self, archivo):
        with self.captureOnCommitCallbacks(execute=True):
            importacion = iniciar(self.publico, archivo, self.usuario, ejecutor=lambda trabajo: trabajo())
        importacion.refresh_from_db()
        self.assertEqual(Formulario.objects.filter(relevamiento=self.publico, created_by=self.usuario).count(), 0)
        return importacion

    def _validar(self, personas, modificar=None):
        return self._subir(self._excel(personas, modificar))

    def _errores(self, personas, modificar=None):
        importacion = self._validar(personas, modificar)
        self.assertEqual(importacion.estado, Estado.CON_ERRORES, importacion.advertencias)
        self.assertFalse(importacion.filas.exists())
        return [texto_de(error) for error in importacion.errores]

    def _avisos(self, importacion):
        return [texto_de(aviso) for aviso in importacion.advertencias]


class ErroresGravesTests(BaseValidacion):
    def test_las_advertencias_repetidas_se_agrupan(self):
        self._pregunta("Barrio", obligatorio=True)

        importacion = self._validar(self._personas(4))

        barrio = [a for a in importacion.advertencias if "«Barrio»" in a["mensaje"]]
        self.assertEqual([a["cantidad"] for a in barrio], [4])

    def test_el_dni_invalido_dice_fila_y_columna_y_no_crea_casos(self):
        """CA-4."""
        personas = self._personas(10)
        personas[1]["dni"] = "30A"

        errores = self._errores(personas)

        self.assertEqual(len(errores), 1)
        self.assertTrue(errores[0].startswith("Fila 4 · DNI: "), errores)
        self.assertFalse(Formulario.objects.exists())
        self.assertFalse(Ciudadano.objects.filter(dni__startswith="300000").exists())

    def test_cada_dato_obligatorio(self):
        casos = {
            "sexo": ("X", "Fila 3 · Sexo: Tiene que ser F o M."),
            "fecha_nacimiento": ("31/02/2000", "Fila 3 · Fecha de nacimiento: No es una fecha válida."),
            "nombre": ("", "Fila 3 · Nombre: Falta el dato."),
            "apellido": ("x" * 121, "Fila 3 · Apellido: No puede tener más de 120 caracteres."),
        }
        for clave, (valor, esperado) in casos.items():
            with self.subTest(clave=clave):
                errores = self._errores(self._personas(1, **{clave: valor}))
                self.assertEqual(len(errores), 1)
                self.assertTrue(errores[0].startswith(esperado), errores)

    def test_repetido_en_el_archivo(self):
        personas = self._personas(2)
        personas[1]["dni"] = "30.000.001"

        self.assertEqual(self._errores(personas), ["Fila 4 · DNI: Está repetido en el archivo (fila 3)."])

    def test_ya_tiene_caso_en_otro_relevamiento_de_la_convocatoria(self):
        """CA-5: con el DNI declarado o con el del legajo."""
        Formulario.objects.create(relevamiento=self.territorial, datos_identificacion={"dni": "30000001"})
        legajo = Ciudadano.objects.create(dni="30000002", nombre="B", apellido="B")
        Formulario.objects.create(relevamiento=self.territorial, ciudadano=legajo)

        errores = self._errores(self._personas(3))

        self.assertEqual([e.split(":")[0] for e in errores], ["Fila 3 · DNI", "Fila 4 · DNI"])

    def test_fuera_del_padron_por_dni_o_por_sexo(self):
        """CA-6."""
        cargar_padron(self.convocatoria, None, [("30000001", "F"), ("30000002", "M")])

        errores = self._errores(self._personas(3))

        self.assertEqual([e.split(" · ")[0] for e in errores], ["Fila 4", "Fila 5"])
        self.assertIn("padrón", errores[0])

    def test_mas_personas_que_lugares_del_segmento(self):
        """CA-7b. No se consulta Base de Personas por un archivo que ya no entra."""
        self.segmento.cupo_maximo = 10
        self.segmento.save(update_fields=["cupo_maximo"])

        with patch(f"{SERVICIO}.identificar") as identificar:
            errores = self._errores(self._personas(25))

        self.assertEqual(errores, ["El archivo tiene 25 personas y al segmento le quedan 10 lugares."])
        identificar.assert_not_called()

    def test_fallecida_segun_base_de_personas(self):
        with (
            override_settings(PERSONAS_API_ACTIVA=True),
            patch("programas.services.identidad.consultar_persona", return_value={"fallecido": True}),
        ):
            errores = self._errores(self._personas(1))

        self.assertEqual(errores, ["Fila 3 · DNI: Base de Personas la informa como fallecida."])

    def test_archivo_que_no_es_la_plantilla(self):
        self.assertEqual(self._errores([]), ["El archivo no tiene personas."])
        self.assertIn("no respeta la plantilla", self._errores([], lambda hoja: hoja.delete_rows(1))[0])
        self.assertEqual(
            self._errores(self._personas(1), lambda hoja: hoja.delete_cols(2)),
            ["Al archivo le faltan columnas obligatorias: Sexo."],
        )

    def test_columnas_en_otro_orden_se_leen_por_la_clave(self):
        def mover(hoja):
            hoja.move_range(f"A1:A{hoja.max_row}", cols=hoja.max_column)

        self.assertEqual(self._validar(self._personas(2), mover).estado, Estado.LISTA)


class AdvertenciasTests(BaseValidacion):
    def test_una_respuesta_invalida_no_frena(self):
        """CA-9 y RN-5."""
        numero = self._pregunta("Hijos", TipoCampo.INT)
        opcion = self._pregunta("Nivel", TipoCampo.SELECTOR, opciones=["Primario"])
        fecha = self._pregunta("Turno", TipoCampo.DATE)

        importacion = self._validar(
            self._personas(1, **{numero: "abc", opcion: "Otro", fecha: "mañana", "email_contacto": "ana@"})
        )

        self.assertEqual(importacion.estado, Estado.LISTA)
        avisos = "\n".join(self._avisos(importacion))
        for esperado in ("Fila 3: «Hijos» esperaba un número", "«Nivel» llegó con una opción", "Fila 3 · Turno: Se"):
            self.assertIn(esperado, avisos)
        fila = importacion.filas.get()
        # El revisor ve lo que se escribió, salvo lo que no se puede guardar: eso queda como observación.
        self.assertEqual(fila.datos["respuestas"], {numero: "abc", opcion: "Otro"})
        self.assertNotIn("email_contacto", fila.datos["fijos"])
        self.assertEqual(len(fila.observaciones), 2)

    def test_normaliza_lo_que_se_puede(self):
        numero = self._pregunta("Hijos", TipoCampo.INT)
        opcion = self._pregunta("Nivel", TipoCampo.SELECTOR, opciones=["Primario"])
        varias = self._pregunta("Ayudas", TipoCampo.SELECTOR_MULTIPLE, opciones=["Tarjeta", "Beca"])
        fecha = self._pregunta("Turno", TipoCampo.DATE)

        importacion = self._validar(
            [
                {
                    "dni": 30000001.0,
                    "sexo": "femenino",
                    "nombre": " Ana  María ",
                    "apellido": "Paz",
                    "fecha_nacimiento": datetime(1991, 3, 14),
                    "celular": 3624000000.0,
                    numero: 2.0,
                    opcion: "PRIMARIO",
                    varias: "beca ; Tarjeta;",
                    fecha: "01/02/2999",
                }
            ]
        )

        datos = importacion.filas.get().datos
        self.assertEqual(
            datos["persona"],
            {
                "dni": "30000001",
                "sexo": "F",
                "nombre": "Ana María",
                "apellido": "Paz",
                "fecha_nacimiento": "1991-03-14",
            },
        )
        self.assertEqual(datos["fijos"], {"celular": "3624000000"})
        self.assertEqual(
            datos["respuestas"],
            {numero: 2, opcion: "Primario", varias: ["Beca", "Tarjeta"], fecha: "2999-02-01"},
        )

    def test_columna_de_un_campo_que_ya_no_existe(self):
        clave = self._pregunta("Vieja")
        archivo = self._excel(self._personas(1, **{clave: "algo"}))
        PreguntaGlobal.objects.filter(texto="Vieja").update(activo=False)

        importacion = self._subir(archivo)

        self.assertEqual(importacion.estado, Estado.LISTA)
        self.assertIn("La columna «Vieja» ya no está en el formulario. No se importa.", self._avisos(importacion))
        self.assertEqual(importacion.filas.get().datos["respuestas"], {})

    def test_diferencias_con_el_padron_y_con_el_legajo(self):
        """G-2."""
        cargar_padron(
            self.convocatoria, None, [{"dni": "30000001", "sexo": "F", "nombre": "Anabel", "apellido": "PAZ"}]
        )
        Ciudadano.objects.create(dni="30000001", nombre="Ana", apellido="Pérez")

        importacion = self._validar(self._personas(1))

        fila = importacion.filas.get()
        self.assertEqual(
            fila.observaciones,
            [
                "El nombre del Excel es «Ana» y en el padrón figura «Anabel».",
                "El apellido del Excel es «Paz» y en el legajo figura «Pérez».",
            ],
        )
        self.assertEqual((fila.identidad["origen"], fila.identidad["validado"]), ("padron", True))

    def test_base_de_personas_caida_se_avisa_una_sola_vez(self):
        with (
            override_settings(PERSONAS_API_ACTIVA=True),
            patch("programas.services.identidad.consultar_persona", return_value={"success": False, "error": "caída"}),
        ):
            importacion = self._validar(self._personas(3))

        self.assertEqual(importacion.estado, Estado.LISTA)
        self.assertEqual(sum("Base de Personas no respondió por 3" in a for a in self._avisos(importacion)), 1)


class ResultadoTests(BaseValidacion):
    def test_lista_guarda_las_filas_y_conserva_el_archivo(self):
        importacion = self._validar(self._personas(3))

        self.assertEqual((importacion.estado, importacion.total_filas, importacion.procesadas), (Estado.LISTA, 3, 0))
        self.assertEqual(list(importacion.filas.values_list("numero", flat=True)), [3, 4, 5])
        self.assertTrue(importacion.archivo.storage.exists(importacion.archivo.name))
        self.assertEqual(importacion.usuario, self.usuario)

    def test_la_copia_marcada_reemplaza_al_excel_subido_y_se_puede_volver_a_subir(self):
        personas = self._personas(2)
        personas[1]["dni"] = "30A"
        importacion = self._validar(personas)

        libro = load_workbook(BytesIO(importacion.archivo.read()))
        hoja = libro[HOJA_PERSONAS]
        self.assertTrue(hoja.row_dimensions[1].hidden)
        self.assertEqual(hoja.cell(1, hoja.max_column).value, "errores")
        self.assertTrue(hoja.cell(4, hoja.max_column).value.startswith("DNI: "))
        self.assertIsNone(hoja.cell(3, hoja.max_column).value)
        self.assertEqual(hoja.cell(4, 1).fill.fgColor.rgb, "00FFC7CE")
        self.assertNotEqual(hoja.cell(3, 1).fill.fgColor.rgb, "00FFC7CE")
        self.assertEqual(hoja.cell(4, 1).value, "30A")

        hoja.cell(4, 1).value = "30000002"
        buffer = BytesIO()
        libro.save(buffer)
        marcado = importacion.archivo.name
        corregida = self._subir(SimpleUploadedFile("corregido.xlsx", buffer.getvalue()))

        self.assertEqual(corregida.estado, Estado.LISTA)
        self.assertFalse([a for a in self._avisos(corregida) if "columna" in a])
        self.assertFalse(corregida.archivo.storage.exists(marcado))

    def test_el_excel_subido_no_queda_en_el_disco(self):
        """G-5."""
        storage = ImportacionRelevamiento._meta.get_field("archivo").storage
        with patch.object(storage, "delete", wraps=storage.delete) as borrar:
            importacion = self._validar([])

        self.assertEqual(importacion.archivo.name, "")
        borrar.assert_called_once()
        self.assertFalse(storage.exists(borrar.call_args.args[0]))

    def test_si_la_validacion_revienta_no_queda_validando(self):
        with (
            patch(f"{SERVICIO}.leer", side_effect=RuntimeError("Ana Paz 30000001")),
            self.assertLogs(SERVICIO, "ERROR"),
        ):
            errores = self._errores(self._personas(1))

        self.assertEqual(errores, ["No se pudo terminar la validación. Volvé a subir el archivo."])

    def test_no_crece_en_consultas_con_las_filas(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        fuentes = PreguntaGlobal.FuenteOpciones
        chaco = Provincia.objects.create(nombre="Chaco")
        Localidad.objects.create(
            nombre="Resistencia", municipio=Municipio.objects.create(nombre="San Fernando", provincia=chaco)
        )
        provincia = self._pregunta("Provincia", TipoCampo.SELECTOR, fuente_opciones=fuentes.PROVINCIA)
        localidad = self._pregunta(
            "Localidad",
            TipoCampo.SELECTOR,
            fuente_opciones=fuentes.LOCALIDAD,
            depende_de_id=int(provincia.removeprefix("pg-")),
        )
        donde = {provincia: "Chaco", localidad: "Resistencia"}

        medidas = []
        for cantidad in (2, 20):
            with CaptureQueriesContext(connection) as consultas:
                self._validar(self._personas(cantidad, **donde))
            medidas.append(len(consultas))
        # La segunda subida además cierra la primera.
        self.assertLessEqual(medidas[1] - medidas[0], 4, medidas)


class SubidaTests(BaseValidacion):
    def _rechaza(self, archivo=None):
        with self.assertRaises(ValidationError) as ctx:
            iniciar(self.publico, archivo or self._excel(self._personas(1)), self.usuario, ejecutor=lambda t: t())
        return ctx.exception.messages[0]

    def test_estado_y_periodo(self):
        """RN-1."""
        ayer = timezone.now() - timedelta(hours=1)
        for cambios, esperado in (
            ({"estado": Relevamiento.Estado.FINALIZADO}, "asignado o en curso"),
            ({"fecha_hasta": ayer}, "fuera de su período"),
            ({"pausado": True, "pausa_motivo": "Lluvia"}, "pausado: Lluvia"),
        ):
            with self.subTest(cambios=cambios):
                Relevamiento.objects.filter(pk=self.publico.pk).update(**cambios)
                self.assertIn(esperado, self._rechaza())
                Relevamiento.objects.filter(pk=self.publico.pk).update(
                    estado=Relevamiento.Estado.EN_CURSO, fecha_hasta=timezone.now() + timedelta(days=5), pausado=False
                )
        self.assertFalse(ImportacionRelevamiento.objects.exists())

    def test_lo_que_no_es_un_excel(self):
        self.assertIn("(.xlsx)", self._rechaza(SimpleUploadedFile("personas.csv", b"a;b")))
        self.assertIn("no es un Excel", self._rechaza(SimpleUploadedFile("personas.xlsx", b"nada")))

    def test_una_a_la_vez(self):
        """RF-10."""
        corriendo = ImportacionRelevamiento.objects.create(relevamiento=self.publico, estado=Estado.EN_CURSO)
        self.assertIn("importación en curso", self._rechaza())
        corriendo.delete()

        validando = ImportacionRelevamiento.objects.create(relevamiento=self.publico, latido=timezone.now())
        self.assertIn("validando otro archivo", self._rechaza())

        ImportacionRelevamiento.objects.filter(pk=validando.pk).update(latido=timezone.now() - SIN_SENAL)
        self.assertEqual(self._validar(self._personas(1)).estado, Estado.LISTA)
        validando.refresh_from_db()
        self.assertEqual(validando.estado, Estado.CON_ERRORES)
        self.assertIn("se interrumpió", validando.errores[0]["mensaje"])

    def test_una_lista_sin_confirmar_se_reemplaza_y_pierde_sus_datos(self):
        primera = self._validar(self._personas(2))
        archivo = primera.archivo.name

        self._validar(self._personas(1))

        primera.refresh_from_db()
        self.assertEqual((primera.estado, primera.archivo.name), (Estado.CON_ERRORES, ""))
        self.assertFalse(primera.archivo.storage.exists(archivo))
        self.assertEqual(FilaImportacion.objects.count(), 1)


class SeparadorTests(SimpleTestCase):
    def test_una_opcion_puede_tener_el_separador_adentro(self):
        opciones = ("Sí; a veces", "No", "Sí")

        self.assertEqual(_elegidas("sí;a veces; no", opciones), ["Sí; a veces", "No"])
        self.assertEqual(_elegidas("Sí; No; Sí", opciones), ["Sí", "No"])
        self.assertEqual(_elegidas("Nunca; No", opciones), ["Nunca", "No"])
