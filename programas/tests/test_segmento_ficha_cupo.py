"""Ficha del segmento: ocupado y disponible por subsegmento, y «Beneficiarios» (#1466).

Los números salen del mismo conteo que la pantalla de Cupo (``get_cupo_stats``): formularios
APROBADO de las convocatorias del segmento, abiertos por subsegmento en una sola consulta.
"""

from datetime import date
from io import StringIO

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from programas.management.commands.seed_becas import ROL_ADMIN
from programas.models import Convocatoria, Formulario, Relevamiento, Segmento, Subsegmento
from programas.services.cupo import get_cupo_stats, ocupados_por_subsegmento
from programas.tests.base_becas import BecasPantallaTestCase

E = Formulario.Estado


class _Base(BecasPantallaTestCase):
    def setUp(self):
        super().setUp()
        call_command("seed_becas", stdout=StringIO())
        self.admin = User.objects.create_user("admin_ficha", password="x")
        self.admin.groups.add(Group.objects.get(name=ROL_ADMIN))
        self.client.force_login(self.admin)
        self.segmento = Segmento.objects.create(nombre="Seg ficha", cupo_maximo=5)
        self.sub_a = Subsegmento.objects.create(segmento=self.segmento, nombre="Sub A", cupo_maximo=3)
        self.sub_b = Subsegmento.objects.create(segmento=self.segmento, nombre="Sub B", cupo_maximo=2)
        self._celular = 0

    def convocatoria(self, nombre, subsegmento=None, **extra):
        return Convocatoria.objects.create(
            nombre=nombre,
            segmento=self.segmento,
            subsegmento=subsegmento,
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2026, 12, 31),
            **extra,
        )

    def casos(self, convocatoria, cantidad, estado=E.APROBADO):
        rel = Relevamiento.objects.create(
            convocatoria=convocatoria, territorial=self.admin, fecha_asignada=date(2026, 6, 1), zona="Z"
        )
        for _ in range(cantidad):
            self._celular += 1
            Formulario.objects.create(relevamiento=rel, celular=f"36240{self._celular:05d}", estado=estado)

    def ficha(self):
        resp = self.client.get(reverse("becas:segmento_detalle", args=[self.segmento.pk]))
        self.assertEqual(resp.status_code, 200)
        return resp


class OcupadoPorSubsegmentoTests(_Base):
    def test_dos_aprobados_en_a_y_uno_en_b(self):
        self.casos(self.convocatoria("Conv A", self.sub_a), 2)
        self.casos(self.convocatoria("Conv B", self.sub_b), 1)
        resp = self.ficha()
        por_id = {s.pk: s for s in resp.context["subsegmentos"]}
        self.assertEqual((por_id[self.sub_a.pk].ocupado, por_id[self.sub_a.pk].disponible), (2, 1))
        self.assertEqual((por_id[self.sub_b.pk].ocupado, por_id[self.sub_b.pk].disponible), (1, 1))
        self.assertEqual(resp.context["subsegmentos_ocupado_total"], 3)
        self.assertEqual(resp.context["subsegmentos_disponible_total"], 2)
        self.assertContains(resp, 'aria-label="Beneficiarios: 3 de 5.')

    def test_solo_cuentan_los_aprobados(self):
        self.casos(self.convocatoria("Conv A", self.sub_a), 1)
        self.casos(self.convocatoria("Conv A2", self.sub_a), 2, estado=E.ENVIADO)
        self.casos(self.convocatoria("Conv A3", self.sub_a), 1, estado=E.RECHAZADO)
        self.assertEqual(ocupados_por_subsegmento(self.segmento), {self.sub_a.pk: 1})

    def test_subsegmento_excedido_no_muestra_negativo_y_avisa(self):
        self.casos(self.convocatoria("Conv B", self.sub_b), 3)  # cupo 2, 3 aprobados, al segmento le sobra lugar
        resp = self.ficha()
        sub = next(s for s in resp.context["subsegmentos"] if s.pk == self.sub_b.pk)
        self.assertEqual((sub.ocupado, sub.disponible, sub.excedido), (3, 0, 1))
        self.assertContains(resp, "(excedido en 1)")

    def test_aprobado_sin_subsegmento_cuenta_en_beneficiarios_y_se_aclara(self):
        self.casos(self.convocatoria("Conv A", self.sub_a), 1)
        self.casos(self.convocatoria("Conv sin sub"), 2)
        resp = self.ficha()
        self.assertEqual(resp.context["subsegmentos_sin_subsegmento"], 2)
        self.assertContains(resp, "Sin subsegmento (convocatorias del segmento")
        self.assertEqual(resp.context["cupo_stats"]["cupo_ocupado"], 3)

    def test_beneficiarios_coincide_con_get_cupo_stats_y_con_la_pantalla_de_cupo(self):
        self.casos(self.convocatoria("Conv A", self.sub_a), 2)
        self.casos(self.convocatoria("Conv sin sub"), 1)
        resp = self.ficha()
        stats = get_cupo_stats(self.segmento)
        self.assertEqual(resp.context["cupo_stats"], stats)
        self.assertEqual(sum(ocupados_por_subsegmento(self.segmento).values()), stats["cupo_ocupado"])
        cupo = self.client.get(reverse("becas:cupo_segmento", args=[self.segmento.pk]))
        self.assertEqual(cupo.context["stats"]["cupo_ocupado"], stats["cupo_ocupado"])

    def test_convocatoria_informativa_no_ocupa_cupo(self):
        informativa = self.convocatoria("Conv info", self.sub_a)
        self.casos(informativa, 2, estado=E.ENVIADO)  # sus casos no se aprueban (RN-I2)
        Convocatoria.objects.filter(pk=informativa.pk).update(ocupa_cupo=False)
        self.casos(self.convocatoria("Conv A", self.sub_a), 1)
        resp = self.ficha()
        sub = next(s for s in resp.context["subsegmentos"] if s.pk == self.sub_a.pk)
        self.assertEqual((sub.ocupado, sub.disponible), (1, 2))
        self.assertEqual(resp.context["cupo_stats"]["cupo_ocupado"], 1)

    def test_indicadores_con_los_nombres_nuevos(self):
        resp = self.ficha()
        self.assertContains(resp, "Sin distribuir")
        self.assertContains(resp, "Beneficiarios")
        self.assertContains(resp, reverse("becas:cupo_segmento", args=[self.segmento.pk]))
        self.assertNotContains(resp, "Cupo disponible</p>")


class ConsultasDeLaFichaTests(_Base):
    def _consultas(self):
        with CaptureQueriesContext(connection) as ctx:
            self.ficha()
        return len(ctx)

    def test_las_consultas_no_crecen_con_la_cantidad_de_subsegmentos(self):
        self.casos(self.convocatoria("Conv A", self.sub_a), 1)
        self._consultas()  # calienta cachés de proceso
        antes = self._consultas()
        for n in range(4):
            sub = Subsegmento.objects.create(segmento=self.segmento, nombre=f"Extra {n}", cupo_maximo=0)
            self.casos(self.convocatoria(f"Conv extra {n}", sub), 1)
        self.assertEqual(self._consultas(), antes)


class EtiquetaRecibidoTests(_Base):
    """Cambio 650 (#1513): el ENVIADO de una convocatoria informativa se muestra «Recibido».

    Solo cambia la etiqueta: el estado guardado sigue siendo ENVIADO.
    """

    def _caso(self, nombre, informativa):
        conv = self.convocatoria(nombre, self.sub_a)
        self.casos(conv, 1, estado=E.ENVIADO)
        if informativa:
            Convocatoria.objects.filter(pk=conv.pk).update(ocupa_cupo=False)
        return Formulario.objects.get(relevamiento__convocatoria=conv)

    def test_informativa_muestra_recibido_y_no_cambia_el_estado(self):
        caso = self._caso("Conv info", informativa=True)
        for url in (
            reverse("becas:revision_formularios", args=[caso.relevamiento_id]),
            reverse("becas:formulario_detalle", args=[caso.pk]),
        ):
            resp = self.client.get(url)
            self.assertContains(resp, 'badge-dot">Recibido</span>', msg_prefix=url)
            self.assertNotContains(resp, 'badge-dot">Enviado</span>', msg_prefix=url)
        caso.refresh_from_db()
        self.assertEqual(caso.estado, E.ENVIADO)

    def test_convocatoria_que_ocupa_cupo_sigue_diciendo_enviado(self):
        caso = self._caso("Conv normal", informativa=False)
        for url in (
            reverse("becas:revision_formularios", args=[caso.relevamiento_id]),
            reverse("becas:formulario_detalle", args=[caso.pk]),
        ):
            resp = self.client.get(url)
            self.assertContains(resp, 'badge-dot">Enviado</span>', msg_prefix=url)
            self.assertNotContains(resp, 'badge-dot">Recibido</span>', msg_prefix=url)
