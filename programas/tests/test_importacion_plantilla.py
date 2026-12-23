"""Importación de personas por Excel, 2/7 (#1472): la plantilla del relevamiento."""

from io import BytesIO, StringIO

from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from core import rbac
from core.models import Localidad, Municipio, Provincia
from programas.management.commands.seed_becas import ROL_ADMIN, ROL_COORDINADOR
from programas.models import (
    AsignacionCoordinador,
    CanalFormulario,
    Convocatoria,
    ItemDiseno,
    OrigenRequisito,
    PreguntaGlobal,
    Relevamiento,
    RequisitoNativo,
    Segmento,
    TipoCampo,
)
from programas.services import diseno
from programas.services.importacion_relevamiento import (
    COLUMNAS_APODERADO,
    COLUMNAS_PERSONA,
    FILA_CLAVES,
    FILA_ENCABEZADOS,
    HOJA_INSTRUCCIONES,
    HOJA_LOCALIDADES,
    HOJA_PERSONAS,
    plantilla,
)

IMPORTAR = "becas.relevamiento.importar"
CLAVES_PERSONA = [columna.clave for columna in COLUMNAS_PERSONA]
CLAVES_APODERADO = [columna.clave for columna in COLUMNAS_APODERADO]


class BasePlantilla(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_becas", stdout=StringIO())
        cls.segmento = Segmento.objects.create(nombre="Segmento", cupo_maximo=100)
        cls.convocatoria = Convocatoria.objects.create(
            nombre="Convocatoria", segmento=cls.segmento, fecha_inicio="2026-01-01", fecha_fin="2026-12-31"
        )
        cls.publico = Relevamiento.objects.create(
            convocatoria=cls.convocatoria, tipo=Relevamiento.Tipo.PUBLICO, fecha_asignada=timezone.now()
        )
        cls.territorial = Relevamiento.objects.create(
            convocatoria=cls.convocatoria,
            territorial=User.objects.create_user("territorial"),
            fecha_asignada=timezone.now(),
        )

    def _pregunta(self, texto, tipo=TipoCampo.STRING, **extra):
        pregunta = PreguntaGlobal.objects.create(texto=texto, tipo=tipo, **extra)
        return f"pg-{pregunta.pk}"

    def _libro(self, relevamiento=None):
        return load_workbook(BytesIO(plantilla(relevamiento or self.publico)))

    def _claves(self, relevamiento=None):
        return [celda.value for celda in self._libro(relevamiento)[HOJA_PERSONAS][FILA_CLAVES]]


class ColumnasTests(BasePlantilla):
    def test_las_fijas_van_primero_con_la_clave_oculta_y_el_encabezado_a_la_vista(self):
        hoja = self._libro()[HOJA_PERSONAS]

        self.assertEqual([c.value for c in hoja[FILA_CLAVES]][:7], CLAVES_PERSONA)
        self.assertEqual([c.value for c in hoja[FILA_ENCABEZADOS]][:7], [c.titulo for c in COLUMNAS_PERSONA])
        self.assertTrue(hoja.row_dimensions[FILA_CLAVES].hidden)
        self.assertFalse(hoja.row_dimensions[FILA_ENCABEZADOS].hidden)
        self.assertEqual(hoja.max_row, FILA_ENCABEZADOS, "una fila de ejemplo se importaría como una persona")
        self.assertEqual(
            [c.clave for c in COLUMNAS_PERSONA if c.obligatoria],
            ["dni", "sexo", "nombre", "apellido", "fecha_nacimiento"],
        )

    def test_la_columna_es_texto_para_no_perder_ceros_ni_dar_vuelta_fechas(self):
        self.assertEqual(self._libro()[HOJA_PERSONAS].column_dimensions["A"].number_format, "@")

    def test_cada_canal_trae_sus_campos(self):
        ambos = self._pregunta("En los dos")
        link = self._pregunta("Solo link", canal=CanalFormulario.LINK)
        app = self._pregunta("Solo app", canal=CanalFormulario.APP)
        requisito = RequisitoNativo.objects.create(segmento=self.segmento, texto="Requisito", tipo=TipoCampo.INT)

        publico, territorial = self._claves(self.publico), self._claves(self.territorial)

        self.assertLessEqual({ambos, link, f"rn-{requisito.pk}"}, set(publico))
        self.assertNotIn(app, publico)
        self.assertLessEqual({ambos, app, f"rn-{requisito.pk}"}, set(territorial))
        self.assertNotIn(link, territorial)

    def test_solo_los_datos_del_apoderado_que_el_formulario_pide(self):
        PreguntaGlobal.objects.filter(origen=OrigenRequisito.PERSONA_VINCULADA, vinculo="fecha_nacimiento").update(
            activo=False
        )

        claves = self._claves()

        self.assertIn("apoderado_dni", claves)
        self.assertNotIn("apoderado_fecha_nacimiento", claves)

    def test_sin_archivo_ni_firma(self):
        archivo = self._pregunta("Foto del DNI", TipoCampo.ARCHIVO)
        firma = self._pregunta("Firma", TipoCampo.FIRMA)

        for relevamiento in (self.publico, self.territorial):
            self.assertFalse({archivo, firma} & set(self._claves(relevamiento)))

    def test_lo_vinculado_al_legajo_no_se_repite(self):
        vinculadas = {
            f"pg-{pk}"
            for pk in PreguntaGlobal.objects.exclude(origen=OrigenRequisito.PREGUNTA).values_list("pk", flat=True)
        }
        claves = self._claves()

        self.assertTrue(vinculadas)
        self.assertFalse(vinculadas & set(claves))
        self.assertEqual(len(claves), len(set(claves)))

    def test_el_apoderado_solo_si_el_formulario_lo_pide(self):
        self.assertEqual(self._claves()[7:12], CLAVES_APODERADO)

        PreguntaGlobal.objects.filter(origen=OrigenRequisito.PERSONA_VINCULADA).update(activo=False)

        self.assertFalse(set(CLAVES_APODERADO) & set(self._claves()))

    def test_campo_propio_si_y_grupo_repetible_no(self):
        disenio, _ = diseno.obtener_o_crear_diseno(self.convocatoria)
        for orden, (titulo, repeticion) in enumerate((("Suelto", None), ("Integrantes", {"etiqueta_fila": "I"})), 90):
            grupo = ItemDiseno.objects.create(
                diseno=disenio,
                tipo=ItemDiseno.Tipo.GRUPO,
                clave=f"g-{orden}",
                etiqueta=titulo,
                orden=orden,
                repeticion=repeticion,
            )
            ItemDiseno.objects.create(
                diseno=disenio,
                tipo=ItemDiseno.Tipo.CAMPO,
                clave=f"cp-{orden}",
                orden=0,
                padre=grupo,
                propio={"texto": titulo, "tipo": "STRING"},
            )

        claves = self._claves()

        self.assertIn("cp-90", claves)
        self.assertNotIn("cp-91", claves)
        self.assertIn("se repiten: Integrantes.", self._instrucciones())

    def _instrucciones(self):
        hoja = self._libro()[HOJA_INSTRUCCIONES]
        return "\n".join(" | ".join(str(v) for v in fila if v) for fila in hoja.iter_rows(values_only=True))


class InstruccionesTests(BasePlantilla):
    def _filas(self, hoja=HOJA_INSTRUCCIONES):
        return [tuple(v for v in fila if v is not None) for fila in self._libro()[hoja].iter_rows(values_only=True)]

    def test_formatos_opciones_y_separador(self):
        self._pregunta("Nivel", TipoCampo.SELECTOR, opciones=["Primario", "Secundario"])
        self._pregunta("Ayudas", TipoCampo.SELECTOR_MULTIPLE, opciones=["Tarjeta"])

        filas = self._filas()

        self.assertIn(("DNI", "Sí", "Solo números, sin puntos"), filas)
        self.assertIn(("Celular", "No", "Texto"), filas)
        self.assertIn(("Ayudas", "No", "Una o más opciones válidas, separadas por «;»"), filas)
        for opcion in (("Nivel", "Primario"), ("Nivel", "Secundario"), ("Ayudas", "Tarjeta")):
            self.assertIn(opcion, filas)

    def test_lo_que_parece_formula_queda_como_texto_exacto(self):
        self._pregunta("=1+1", TipoCampo.SELECTOR, opciones=["-Otro", "=HYPERLINK(1)"])

        libro = self._libro()
        celdas = [c for hoja in libro for fila in hoja.iter_rows() for c in fila if c.value is not None]

        self.assertFalse([c.value for c in celdas if c.data_type == "f"])
        self.assertLessEqual({"=1+1", "-Otro", "=HYPERLINK(1)"}, {c.value for c in celdas})

    def test_provincia_y_localidad_salen_del_catalogo(self):
        chaco = Provincia.objects.create(nombre="Chaco")
        Localidad.objects.create(
            nombre="Resistencia", municipio=Municipio.objects.create(nombre="San Fernando", provincia=chaco)
        )
        self.assertNotIn(HOJA_LOCALIDADES, self._libro().sheetnames)
        fuentes = PreguntaGlobal.FuenteOpciones
        provincia = PreguntaGlobal.objects.create(
            texto="Provincia", tipo=TipoCampo.SELECTOR, fuente_opciones=fuentes.PROVINCIA
        )
        PreguntaGlobal.objects.create(
            texto="Localidad", tipo=TipoCampo.SELECTOR, fuente_opciones=fuentes.LOCALIDAD, depende_de=provincia
        )

        self.assertIn(("Provincia", "Chaco"), self._filas())
        self.assertIn(("Chaco", "Resistencia"), self._filas(HOJA_LOCALIDADES))


class PermisoTests(BasePlantilla):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.permiso = Permission.objects.get(codename=rbac.codename_de(IMPORTAR))

    def _cliente(self, nombre, rol):
        """Un cliente por usuario: el backoffice admite una sola sesión."""
        usuario = User.objects.create_user(nombre)
        usuario.groups.add(Group.objects.get(name=rol))
        cliente = Client()
        cliente.force_login(usuario)
        return usuario, cliente

    def _estado(self, cliente, relevamiento=None):
        relevamiento = relevamiento or self.territorial
        return cliente.get(reverse("becas:relevamiento_importacion_plantilla", args=[relevamiento.pk])).status_code

    def test_sin_la_capacidad_da_403_aunque_administre_becas(self):
        # El link público es otra capacidad, independiente de importar (RN-P13).
        publico = Permission.objects.get(codename=rbac.codename_de("becas.relevamiento.publico"))
        Group.objects.get(name=ROL_ADMIN).permissions.remove(self.permiso, publico)
        _, cliente = self._cliente("admin", ROL_ADMIN)
        self.assertEqual(self._estado(cliente), 403)

        Group.objects.get(name=ROL_ADMIN).permissions.add(self.permiso)
        self.assertEqual(self._estado(cliente, self.publico), 403)
        Group.objects.get(name=ROL_ADMIN).permissions.add(publico)

        respuesta = cliente.get(reverse("becas:relevamiento_importacion_plantilla", args=[self.publico.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(f"plantilla-personas-relevamiento-{self.publico.pk}.xlsx", respuesta["Content-Disposition"])
        self.assertIn(HOJA_PERSONAS, load_workbook(BytesIO(respuesta.content)).sheetnames)

    def test_el_coordinador_solo_en_sus_segmentos(self):
        Group.objects.get(name=ROL_COORDINADOR).permissions.add(self.permiso)
        propio, cliente = self._cliente("coordinador", ROL_COORDINADOR)
        _, ajeno = self._cliente("ajeno", ROL_COORDINADOR)
        AsignacionCoordinador.objects.create(segmento=self.segmento, coordinador=propio)

        self.assertEqual(self._estado(cliente), 200)
        self.assertEqual(self._estado(ajeno), 403)

    def test_relevamiento_eliminado_da_404(self):
        Group.objects.get(name=ROL_ADMIN).permissions.add(self.permiso)
        _, cliente = self._cliente("admin", ROL_ADMIN)
        Relevamiento.objects.filter(pk=self.territorial.pk).update(eliminado_en=timezone.now())

        self.assertEqual(self._estado(cliente), 404)

    def test_la_capacidad_de_otro_programa_no_alcanza(self):
        """SEC-06: el rol de Becas da el alcance y el de otro programa trae la capacidad."""
        from programas.models import Programa
        from users.models import RolMeta

        otro = Programa.objects.exclude(codigo="BECAS").first() or Programa.objects.create(codigo="OTRO", nombre="Otro")
        rol = Group.objects.create(name="Rol de otro programa")
        RolMeta.objects.create(grupo=rol, categoria="Programa", programa=otro)
        rol.permissions.add(self.permiso)
        Group.objects.get(name=ROL_ADMIN).permissions.remove(self.permiso)
        usuario, cliente = self._cliente("mixto", ROL_ADMIN)
        usuario.groups.add(rol)

        self.assertTrue(rbac.puede(usuario, IMPORTAR))
        self.assertEqual(self._estado(cliente), 403)
