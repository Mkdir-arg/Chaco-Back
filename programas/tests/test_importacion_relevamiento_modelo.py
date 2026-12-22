"""Importación de personas por Excel, 1/7 (#1471): modelo, capacidad y marca de origen.

No hay servicios ni pantallas todavía: se prueba lo que la base, el catálogo y la marca garantizan solos.
"""

from io import StringIO

from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models import UniqueConstraint
from django.test import TestCase
from django.utils import timezone

from core import rbac
from programas.management.commands.seed_becas import CAPACIDADES_OPT_IN, ROL_ADMIN, ROL_COORDINADOR
from programas.models import (
    Convocatoria,
    Formulario,
    ImportacionRelevamiento,
    Relevamiento,
    Segmento,
    TracaFormulario,
)
from programas.services import marca_de_oficio, marca_importacion
from programas.services.becas import registrar_traza

IMPORTAR = "becas.relevamiento.importar"
Estado = ImportacionRelevamiento.Estado


class BaseImportacion(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("importa", password="x")
        segmento = Segmento.objects.create(nombre="Segmento", cupo_maximo=100)
        convocatoria = Convocatoria.objects.create(
            nombre="Convocatoria", segmento=segmento, fecha_inicio="2026-01-01", fecha_fin="2026-12-31"
        )
        cls.relevamiento, cls.otro = (
            Relevamiento.objects.create(
                convocatoria=convocatoria, tipo=Relevamiento.Tipo.PUBLICO, fecha_asignada=timezone.now()
            )
            for _ in range(2)
        )

    def _importacion(self, relevamiento=None, **extra):
        return ImportacionRelevamiento.objects.create(
            relevamiento=relevamiento or self.relevamiento, usuario=self.usuario, **extra
        )


class UnaSolaEnCursoTests(BaseImportacion):
    """RF-10, garantizado por la base y no por una consulta previa."""

    def test_no_puede_haber_dos_en_curso_en_el_mismo_relevamiento(self):
        self._importacion(estado=Estado.EN_CURSO)

        with self.assertRaises(IntegrityError), transaction.atomic():
            self._importacion(estado=Estado.EN_CURSO)

    def test_tampoco_pasando_a_en_curso_una_que_estaba_lista(self):
        self._importacion(estado=Estado.EN_CURSO)
        lista = self._importacion(estado=Estado.LISTA)
        lista.estado = Estado.EN_CURSO

        with self.assertRaises(IntegrityError), transaction.atomic():
            lista.save(update_fields=["estado"])

    def test_otro_relevamiento_puede_importar_a_la_vez(self):
        self._importacion(estado=Estado.EN_CURSO)
        self._importacion(self.otro, estado=Estado.EN_CURSO)

        self.assertEqual(ImportacionRelevamiento.objects.filter(estado=Estado.EN_CURSO).count(), 2)

    def test_las_que_no_corren_conviven(self):
        for estado in (Estado.VALIDANDO, Estado.CON_ERRORES, Estado.LISTA, Estado.TERMINADA) * 2:
            self._importacion(estado=estado)

        self.assertEqual(self.relevamiento.importaciones.count(), 8)

    def test_al_terminar_deja_lugar_a_la_siguiente(self):
        primera = self._importacion(estado=Estado.EN_CURSO)
        primera.estado = Estado.TERMINADA
        primera.save(update_fields=["estado"])

        primera.refresh_from_db()
        self.assertIsNone(primera.clave_en_curso)
        self._importacion(estado=Estado.EN_CURSO)

    def test_un_update_que_olvida_la_clave_choca_con_la_base(self):
        """``update()`` no pasa por ``save()``: sin el CHECK, la regla se saltearía en silencio."""
        lista = self._importacion(estado=Estado.LISTA)
        corriendo = self._importacion(estado=Estado.EN_CURSO)
        filas = ImportacionRelevamiento.objects

        for pk, cambios in (
            (lista.pk, {"estado": Estado.EN_CURSO}),
            (lista.pk, {"estado": Estado.EN_CURSO, "clave_en_curso": self.otro.pk}),
            (corriendo.pk, {"estado": Estado.TERMINADA}),
        ):
            with self.subTest(cambios=cambios), self.assertRaises(IntegrityError), transaction.atomic():
                filas.filter(pk=pk).update(**cambios)

    def test_el_unique_no_es_condicional(self):
        """MySQL y MariaDB descartan los UNIQUE con ``condition``: pasaría acá y no existiría en producción."""
        unicos = [r for r in ImportacionRelevamiento._meta.constraints if isinstance(r, UniqueConstraint)]

        self.assertEqual([(r.fields, r.condition) for r in unicos], [(("clave_en_curso",), None)])


class ModeloTests(BaseImportacion):
    def test_nace_validando_y_en_cero(self):
        importacion = ImportacionRelevamiento.objects.get(pk=self._importacion().pk)

        self.assertEqual(importacion.estado, Estado.VALIDANDO)
        self.assertEqual((importacion.total_filas, importacion.procesadas, importacion.cupo_ampliado), (0, 0, 0))
        self.assertEqual((importacion.errores, importacion.advertencias), ([], []))
        self.assertIsNone(importacion.latido)
        self.assertIsNone(importacion.terminada_en)

    def test_el_historial_sobrevive_a_la_baja_del_usuario(self):
        importacion = self._importacion()
        self.usuario.delete()

        importacion.refresh_from_db()
        self.assertIsNone(importacion.usuario)


class MarcaDeOrigenTests(BaseImportacion):
    """RF-11: la marca es una traza, no una columna."""

    def setUp(self):
        self.importado, self.de_campo = (
            Formulario.objects.create(relevamiento=self.relevamiento, numero=n) for n in (1, 2)
        )

    def test_es_importado_solo_con_la_traza(self):
        registrar_traza(self.de_campo, self.usuario, [("celular", "", "importacion")])
        marca_de_oficio.marcar(self.de_campo, self.usuario)
        marca_importacion.marcar(self.importado, self.usuario)

        self.assertTrue(marca_importacion.es_importado(self.importado.pk))
        self.assertFalse(marca_importacion.es_importado(self.de_campo.pk))

    def test_marcada_filtra_y_excluye_en_un_queryset(self):
        marca_importacion.marcar(self.importado, self.usuario)

        casos = Formulario.objects.filter(relevamiento=self.relevamiento)
        self.assertEqual(list(casos.filter(marca_importacion.marcada())), [self.importado])
        self.assertEqual(list(casos.filter(~marca_importacion.marcada())), [self.de_campo])

    def test_marcar_dos_veces_deja_una_sola_traza_con_quien_importo(self):
        self.assertTrue(marca_importacion.marcar(self.importado, self.usuario))
        self.assertFalse(marca_importacion.marcar(self.importado, self.usuario))

        traza = TracaFormulario.objects.get(formulario=self.importado, campo="importacion")
        self.assertEqual(traza.editado_por, self.usuario)


class CapacidadTests(TestCase):
    """RN-10 y RF-13."""

    def test_se_ofrece_en_roles_dentro_de_becas_relevamientos(self):
        solapa = next(t for t in rbac.arbol_por_tabs() if t["id"] == "becas")
        modulo = next(m for m in solapa["modulos"] if m["modulo"] == "becas_relevamientos")

        self.assertIn(IMPORTAR, [c["codigo"] for c in modulo["capacidades"]])

    def test_se_evalua_con_alcance_de_programa(self):
        self.assertTrue(rbac.es_codigo_de_programa(IMPORTAR))

    def test_ningun_rol_de_becas_nace_con_ella_y_el_arranque_conserva_la_tildada(self):
        call_command("seed_becas", stdout=StringIO())
        self.assertIn(IMPORTAR, CAPACIDADES_OPT_IN)
        admin, coordinador = (Group.objects.get(name=n) for n in (ROL_ADMIN, ROL_COORDINADOR))
        for rol in (admin, coordinador):
            self.assertNotIn(IMPORTAR, rbac.capacidades_de_grupo(rol))

        coordinador.permissions.add(Permission.objects.get(codename=rbac.codename_de(IMPORTAR)))
        call_command("seed_becas", stdout=StringIO())

        self.assertIn(IMPORTAR, rbac.capacidades_de_grupo(coordinador))
        self.assertNotIn(IMPORTAR, rbac.capacidades_de_grupo(admin))
