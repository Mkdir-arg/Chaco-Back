"""Convocatoria informativa: no ocupa cupo, solo recaba información (análisis #1509).

Cada camino que lleva un caso a ``APROBADO``, a la lista de espera o a SIIS tiene su
test: la barrera vive en los servicios, no en la UI, y un caso informativo que llegue
a SIIS no se deshace desde acá.
"""

from datetime import date, timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from programas.forms import ConvocatoriaForm
from programas.management.commands.enviar_casos_siis import Command as EnviarCasosSiis
from programas.models import (
    Convocatoria,
    Formulario,
    ImportacionRelevamiento,
    ListaEspera,
    Relevamiento,
    Segmento,
    ValidacionSIS,
)
from programas.services import proceso_masivo
from programas.services.alta_de_oficio import AltaDeOficio
from programas.services.cupo import (
    CONVOCATORIA_INFORMATIVA,
    agregar_a_lista_espera,
    aprobar_de_oficio,
    aprobar_o_poner_en_espera,
    estado_relevante_becas,
    motivo_bloqueo_aprobacion,
    promover_lista_espera,
)
from programas.services.dashboard_becas import _estados_del_grafico, _pendientes, respuestas_por_persona
from programas.services.validacion_siis import validar_formulario_en_siis
from programas.tests.test_becas_revision import _BaseAprobacionTest
from programas.tests.test_proceso_masivo import _BaseProcesoTest

E = Formulario.Estado
User = get_user_model()


def _volver_informativa(convocatoria):
    """Por ``update()``: con inscriptos el modelo no deja cambiarlo."""
    Convocatoria.objects.filter(pk=convocatoria.pk).update(ocupa_cupo=False)
    convocatoria.refresh_from_db()


class _BaseInformativaTest(_BaseAprobacionTest):
    """``form_a`` listo para aprobar, pero en una convocatoria informativa."""

    def setUp(self):
        super().setUp()
        _volver_informativa(self.conv_a)
        self.form_a = Formulario.objects.select_related("relevamiento__convocatoria__segmento").get(pk=self.form_a.pk)

    def assertSigueEnviado(self):
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, E.ENVIADO)
        self.assertFalse(ListaEspera.objects.filter(formulario=self.form_a).exists())


class BarrerasDelServicioTests(_BaseInformativaTest):
    def test_no_se_aprueba_aunque_haya_cupo_y_todo_validado(self):
        with self.assertRaisesMessage(ValidationError, CONVOCATORIA_INFORMATIVA):
            aprobar_o_poner_en_espera(self.form_a, self.coord_a)
        self.assertSigueEnviado()

    def test_no_se_aprueba_de_oficio(self):
        with self.assertRaisesMessage(ValidationError, CONVOCATORIA_INFORMATIVA):
            aprobar_de_oficio(self.form_a, self.coord_a)
        self.assertSigueEnviado()

    def test_no_entra_en_lista_de_espera(self):
        with self.assertRaisesMessage(ValidationError, CONVOCATORIA_INFORMATIVA):
            agregar_a_lista_espera(self.form_a, self.seg_a, self.coord_a)
        self.assertSigueEnviado()

    def test_no_se_promueve_una_fila_de_espera_colgada(self):
        entrada = ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1)
        with self.assertRaisesMessage(ValidationError, CONVOCATORIA_INFORMATIVA):
            promover_lista_espera(
                ListaEspera.objects.select_related("formulario", "segmento").get(pk=entrada.pk), self.coord_a
            )
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, E.ENVIADO)

    def test_el_motivo_de_bloqueo_lo_explica(self):
        self.assertEqual(motivo_bloqueo_aprobacion(self.form_a), CONVOCATORIA_INFORMATIVA)

    def test_no_se_consulta_siis(self):
        with self.assertRaises(ValueError):
            validar_formulario_en_siis(self.form_a, self.coord_a)
        self.validar_compatibilidad.assert_not_called()

    def test_el_alta_de_oficio_no_acepta_un_relevamiento_informativo(self):
        with self.assertRaisesMessage(ValidationError, "informativa"):
            AltaDeOficio(self.rel_a, self.admin)

    def test_una_convocatoria_con_beneficio_sigue_aprobando(self):
        Convocatoria.objects.filter(pk=self.conv_a.pk).update(ocupa_cupo=True)
        form = Formulario.objects.get(pk=self.form_a.pk)
        self.assertEqual(aprobar_o_poner_en_espera(form, self.coord_a), "aprobado")


class PantallasDeRevisionTests(_BaseInformativaTest):
    def test_aprobar_por_pantalla_no_aprueba_ni_consulta_siis(self):
        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))
        self.assertSigueEnviado()
        self.validar_compatibilidad.assert_not_called()

    def test_aprobar_por_pantalla_dice_que_la_convocatoria_es_informativa_sin_consultar_siis(self):
        # Programa que valida con SIIS: el mensaje es el de la barrera, no el de la consulta (#1511).
        self.assertTrue(self.programa.valida_siis)
        validaciones = ValidacionSIS.objects.count()
        resp = self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]), follow=True)
        self.assertEqual([str(m) for m in resp.context["messages"]], [CONVOCATORIA_INFORMATIVA])
        self.assertEqual(ValidacionSIS.objects.count(), validaciones)
        self.validar_compatibilidad.assert_not_called()
        self.assertSigueEnviado()

    def test_rechazar_por_pantalla_no_rechaza(self):
        with patch("programas.views.revision.enviar_aviso_resolucion") as aviso:
            self.client.post(reverse("becas:formulario_rechazar", args=[self.form_a.pk]), {"motivo": "x"})
        self.assertSigueEnviado()
        aviso.assert_not_called()

    def test_el_detalle_muestra_el_aviso_y_no_las_acciones(self):
        html = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk])).content.decode()
        self.assertIn("Convocatoria informativa", html)
        self.assertNotIn('id="btn-aprobar"', html)
        self.assertNotIn('id="btn-rechazar"', html)

    def test_la_solapa_casos_de_la_convocatoria_dice_recibido(self):
        # Solo la etiqueta (#1513): el estado guardado sigue siendo ENVIADO.
        url = reverse("becas:convocatoria_detalle", args=[self.conv_a.pk])
        html = self.client.get(url).content.decode()
        self.assertIn(">Recibido</span>", html)
        self.assertNotIn(">Enviado</span>", html)
        self.assertSigueEnviado()

    def test_la_solapa_casos_de_una_convocatoria_con_beneficio_dice_enviado(self):
        Convocatoria.objects.filter(pk=self.conv_a.pk).update(ocupa_cupo=True)
        html = self.client.get(reverse("becas:convocatoria_detalle", args=[self.conv_a.pk])).content.decode()
        self.assertIn(">Enviado</span>", html)
        self.assertNotIn(">Recibido</span>", html)

    def _estado_en_la_planilla(self):
        reporte, _ = respuestas_por_persona(self.conv_a, incluir_publicos=True)
        columna = reporte.encabezados.index("Estado del caso")
        caso = reporte.encabezados.index("ID caso")
        return {fila[caso]: fila[columna] for fila in reporte.filas}[self.form_a.pk]

    def test_la_exportacion_por_persona_dice_lo_mismo_que_la_revision(self):
        self.assertEqual(self._estado_en_la_planilla(), "Recibido")
        Convocatoria.objects.filter(pk=self.conv_a.pk).update(ocupa_cupo=True)
        self.conv_a.refresh_from_db()
        self.assertEqual(self._estado_en_la_planilla(), "Enviado")

    def test_el_relevamiento_se_termina_con_casos_sin_revisar(self):
        Relevamiento.objects.filter(pk=self.rel_a.pk).update(estado=Relevamiento.Estado.EN_REVISION)
        self.client.force_login(self.admin)
        self.client.post(reverse("becas:revision_terminar", args=[self.rel_a.pk]))
        self.rel_a.refresh_from_db()
        self.assertEqual(self.rel_a.estado, Relevamiento.Estado.TERMINADO)
        self.assertSigueEnviado()


class CupoDelSegmentoTests(_BaseInformativaTest):
    def test_los_informativos_no_aparecen_como_pendientes_de_cupo(self):
        self.client.force_login(self.admin)
        ctx = self.client.get(reverse("becas:cupo_segmento", args=[self.seg_a.pk])).context
        self.assertEqual(ctx["n_pendientes"], 0)

    def test_con_beneficio_siguen_apareciendo(self):
        Convocatoria.objects.filter(pk=self.conv_a.pk).update(ocupa_cupo=True)
        self.client.force_login(self.admin)
        ctx = self.client.get(reverse("becas:cupo_segmento", args=[self.seg_a.pk])).context
        self.assertEqual(ctx["n_pendientes"], 1)


class SiisYMasivoTests(_BaseProcesoTest):
    def setUp(self):
        super().setUp()
        self.enviado = self._caso()
        self.aprobado = self._caso(E.APROBADO)
        _volver_informativa(self.convocatoria)

    def test_el_masivo_no_toma_casos_informativos(self):
        encontrados = set(proceso_masivo.candidatos(programa=self.programa).values_list("pk", flat=True))
        self.assertEqual(encontrados, set())

    def test_enviar_casos_siis_no_los_toma_aunque_se_pidan_los_enviados(self):
        comando = EnviarCasosSiis(stdout=StringIO())
        opciones = vars(comando.create_parser("manage.py", "enviar_casos_siis").parse_args(["--sin-filtro-materias"]))
        casos = comando._casos(opciones, [E.APROBADO, E.ENVIADO])
        self.assertEqual(list(casos), [])

    def test_con_beneficio_el_comando_si_los_toma(self):
        Convocatoria.objects.filter(pk=self.convocatoria.pk).update(ocupa_cupo=True)
        comando = EnviarCasosSiis(stdout=StringIO())
        opciones = vars(comando.create_parser("manage.py", "enviar_casos_siis").parse_args(["--sin-filtro-materias"]))
        self.assertEqual(
            {c[0] for c in comando._casos(opciones, [E.APROBADO, E.ENVIADO])}, {self.enviado.pk, self.aprobado.pk}
        )


class CheckDeLaConvocatoriaTests(TestCase):
    def setUp(self):
        self.segmento = Segmento.objects.create(nombre="Seg", cupo_maximo=10)
        self.conv = Convocatoria.objects.create(
            nombre="Encuesta", segmento=self.segmento, fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31)
        )
        self.territorial = User.objects.create_user("terri_info", password="x")

    def _relevamiento(self):
        return Relevamiento.objects.create(
            convocatoria=self.conv, territorial=self.territorial, fecha_asignada=date(2026, 6, 1), zona="A"
        )

    def test_nace_ocupando_cupo(self):
        self.assertTrue(self.conv.ocupa_cupo)
        self.assertFalse(self.conv.es_informativa)

    def test_sin_relevamientos_se_puede_cambiar(self):
        conv = Convocatoria.objects.get(pk=self.conv.pk)
        conv.ocupa_cupo = False
        conv.full_clean()

    def test_con_relevamientos_sin_inscriptos_se_puede_cambiar(self):
        self._relevamiento()
        conv = Convocatoria.objects.get(pk=self.conv.pk)
        conv.ocupa_cupo = False
        conv.full_clean()
        form = ConvocatoriaForm(instance=conv)
        self.assertFalse(form.fields["ocupa_cupo"].disabled)
        self.assertTrue(form.fields["segmento"].disabled)

    def test_con_inscriptos_no_se_puede_cambiar_en_ningun_estado(self):
        caso = Formulario.objects.create(relevamiento=self._relevamiento())
        for estado in E.values:
            for guardado in (True, False):
                with self.subTest(estado=estado, ocupa_cupo=guardado):
                    Formulario.objects.filter(pk=caso.pk).update(estado=estado)
                    Convocatoria.objects.filter(pk=self.conv.pk).update(ocupa_cupo=guardado)
                    conv = Convocatoria.objects.get(pk=self.conv.pk)
                    conv.ocupa_cupo = not guardado
                    with self.assertRaises(ValidationError) as ctx:
                        conv.full_clean()
                    self.assertEqual(list(ctx.exception.message_dict), ["ocupa_cupo"])

    def test_una_importacion_en_curso_cuenta_como_inscriptos(self):
        rel = self._relevamiento()
        importacion = ImportacionRelevamiento.objects.create(relevamiento=rel, usuario=self.territorial)
        self.assertEqual(self.conv.inscriptos_por_relevamiento(), [False])
        importacion.estado = ImportacionRelevamiento.Estado.EN_CURSO
        importacion.save()
        self.assertEqual(self.conv.inscriptos_por_relevamiento(), [True])

    def test_alcanza_con_un_relevamiento_con_inscriptos(self):
        self._relevamiento()
        Formulario.objects.create(relevamiento=self._relevamiento())
        with self.assertNumQueries(1):
            self.assertCountEqual(self.conv.inscriptos_por_relevamiento(), [False, True])

    def test_el_form_lo_deshabilita_con_inscriptos(self):
        Formulario.objects.create(relevamiento=self._relevamiento())
        form = ConvocatoriaForm(instance=Convocatoria.objects.get(pk=self.conv.pk))
        self.assertTrue(form.fields["ocupa_cupo"].disabled)


class PantallasDeLaConvocatoriaTests(TestCase):
    """El check viaja en cada pantalla que guarda la convocatoria: un checkbox que no
    se dibuja no viaja en el POST y Django lo lee como falso (volvía informativa a
    toda convocatoria creada desde el modal)."""

    def setUp(self):
        # Las pantallas de Becas resuelven el programa: sin el seed redirigen.
        call_command("seed_becas", stdout=StringIO())
        self.admin = User.objects.create_superuser("admin_info", password="x")
        self.client.force_login(self.admin)
        self.segmento = Segmento.objects.create(nombre="Seg", cupo_maximo=10)
        self.conv = Convocatoria.objects.create(
            nombre="Beca", segmento=self.segmento, fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31)
        )

    def _input_ocupa_cupo(self, html):
        import re

        return re.search(r"<input[^>]*name=\"ocupa_cupo\"[^>]*>", html)

    def test_el_modal_de_alta_lo_dibuja_tildado(self):
        respuesta = self.client.get(reverse("becas:convocatorias"))
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        campo = self._input_ocupa_cupo(html)
        self.assertIsNotNone(campo)
        self.assertIn("checked", campo.group(0))

    def test_la_edicion_del_detalle_lo_dibuja_con_el_valor_guardado(self):
        respuesta = self.client.get(reverse("becas:convocatoria_detalle", args=[self.conv.pk]))
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        campo = self._input_ocupa_cupo(html)
        self.assertIsNotNone(campo)
        self.assertIn("checked", campo.group(0))

    def _guardar(self, **cambios):
        datos = {
            "nombre": "Beca",
            "segmento": self.segmento.pk,
            "fecha_inicio": "2026-01-01",
            "fecha_fin": (timezone.localdate() + timedelta(days=30)).isoformat(),
            "activo": "True",
        }
        respuesta = self.client.post(reverse("becas:convocatoria_editar", args=[self.conv.pk]), datos | cambios)
        self.conv.refresh_from_db()
        return respuesta

    def _relevamiento(self):
        return Relevamiento.objects.create(
            convocatoria=self.conv, territorial=self.admin, fecha_asignada=date(2026, 6, 1), zona="A"
        )

    def test_la_edicion_lo_cambia_ida_y_vuelta_sin_inscriptos(self):
        self._relevamiento()
        self.assertEqual(self._guardar().status_code, 302)
        self.assertFalse(self.conv.ocupa_cupo)
        self.assertEqual(self._guardar(ocupa_cupo="on").status_code, 302)
        self.assertTrue(self.conv.ocupa_cupo)

    def test_la_edicion_con_inscriptos_conserva_el_valor_y_guarda_el_resto(self):
        Formulario.objects.create(relevamiento=self._relevamiento())
        self.assertEqual(self._guardar(nombre="Otro nombre").status_code, 302)
        self.assertTrue(self.conv.ocupa_cupo)
        self.assertEqual(self.conv.nombre, "Otro nombre")

    def test_un_inscripto_que_entra_mientras_se_guarda_frena_el_cambio(self):
        rel = self._relevamiento()
        original = ConvocatoriaForm.is_valid

        def is_valid(form):
            valido = original(form)
            Formulario.objects.create(relevamiento=rel)
            return valido

        with patch.object(ConvocatoriaForm, "is_valid", is_valid):
            respuesta = self._guardar()
        self.assertContains(respuesta, Convocatoria.OCUPA_CUPO_CONGELADO)
        self.assertTrue(self.conv.ocupa_cupo)

    def test_el_form_sin_el_check_en_el_post_lo_toma_como_destildado(self):
        """Por eso las pantallas lo dibujan: es la regla de Django para un checkbox."""
        form = ConvocatoriaForm(
            data={"nombre": "X", "segmento": self.segmento.pk, "fecha_inicio": "2026-02-01", "fecha_fin": "2026-11-30"}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["ocupa_cupo"])


class EstadoDeLaPersonaTests(SimpleTestCase):
    def test_solo_informativa_dice_respondio_formulario(self):
        self.assertEqual(estado_relevante_becas(set(), False, respondio_informativa=True)[0], "Respondió formulario")

    def test_con_un_caso_con_beneficio_manda_ese(self):
        self.assertEqual(estado_relevante_becas({E.APROBADO}, False, respondio_informativa=True)[0], "Beneficiario")
        self.assertEqual(estado_relevante_becas({E.ENVIADO}, False, respondio_informativa=True)[0], "Pendiente")

    def test_sin_informativas_no_cambia(self):
        self.assertEqual(estado_relevante_becas({E.ENVIADO}, False)[0], "Pendiente")


class TableroTests(SimpleTestCase):
    def test_el_grafico_de_estados_separa_los_recibidos_sin_cambiar_el_total(self):
        class Conv:
            def __init__(self, pk, ocupa_cupo):
                self.pk, self.ocupa_cupo = pk, ocupa_cupo

        forms_por_conv = {1: {E.ENVIADO: 1, E.APROBADO: 2}, 2: {E.ENVIADO: 1}}
        por_estado = {E.ENVIADO: 2, E.APROBADO: 2}
        convocatorias = [Conv(1, True), Conv(2, False)]
        estados = {f["clave"]: f for f in _estados_del_grafico(por_estado, forms_por_conv, convocatorias)}
        self.assertEqual((estados["RECIBIDO"]["total"], estados["RECIBIDO"]["etiqueta"]), (1, "Recibido"))
        self.assertEqual(estados[E.ENVIADO]["total"], 1)
        self.assertEqual(sum(f["total"] for f in estados.values()), 4)
        self.assertEqual(_pendientes(forms_por_conv, convocatorias), 1)

    def test_los_pendientes_no_cuentan_las_informativas(self):
        class Conv:
            def __init__(self, pk, ocupa_cupo):
                self.pk, self.ocupa_cupo = pk, ocupa_cupo

        forms_por_conv = {1: {E.ENVIADO: 3, E.APROBADO: 2}, 2: {E.ENVIADO: 5}}
        self.assertEqual(_pendientes(forms_por_conv, [Conv(1, True), Conv(2, False)]), 3)
