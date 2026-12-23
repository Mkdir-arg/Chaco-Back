"""Tests de la revisión de formularios de Becas (#77)."""

import csv
import json
from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.template import TemplateDoesNotExist
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import rbac
from legajos.models import Ciudadano
from programas.forms import DatosSiisForm, FormularioRevisionForm
from programas.management.commands.seed_becas import ROL_ADMIN, ROL_COORDINADOR, ROL_TERRITORIAL
from programas.models import (
    AdjuntoFormulario,
    AsignacionCoordinador,
    Convocatoria,
    EnvioSIIS,
    Formulario,
    ListaEspera,
    PreguntaGlobal,
    ProgramaSiis,
    Relevamiento,
    Segmento,
    TipoCampo,
    TracaFormulario,
    ValidacionSIS,
)
from programas.views.cupo import promover_lista_espera_view
from programas.views.revision import formulario_aprobar, formulario_rechazar, formulario_reenviar_aviso
from users.models import Capacidad, RolMeta


class _BaseRevisionTest(TestCase):
    def setUp(self):
        # programa_becas() cachea una instancia de Programa. Cada TestCase
        # revierte la base, por lo que no debe reutilizarse la PK del caso anterior.
        cache.clear()
        call_command("seed_becas", stdout=StringIO())
        self.seg_a = Segmento.objects.create(nombre="Seg A", cupo_maximo=100)
        self.seg_b = Segmento.objects.create(nombre="Seg B", cupo_maximo=100)
        self.conv_a = Convocatoria.objects.create(
            nombre="Conv A", segmento=self.seg_a, fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31)
        )
        self.conv_b = Convocatoria.objects.create(
            nombre="Conv B", segmento=self.seg_b, fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31)
        )
        self.territorial = User.objects.create_user("terri", password="x")
        self.territorial.groups.add(Group.objects.get(name=ROL_TERRITORIAL))

        self.rel_a = Relevamiento.objects.create(
            convocatoria=self.conv_a,
            territorial=self.territorial,
            fecha_asignada=date(2026, 6, 1),
            zona="A",
            estado=Relevamiento.Estado.FINALIZADO,
        )
        self.rel_b = Relevamiento.objects.create(
            convocatoria=self.conv_b,
            territorial=self.territorial,
            fecha_asignada=date(2026, 6, 1),
            zona="B",
            estado=Relevamiento.Estado.FINALIZADO,
        )
        self.form_a = Formulario.objects.create(
            relevamiento=self.rel_a,
            celular="3624100100",
            email_contacto="a@b.com",
            data={"globales": {}, "requisitos": {}},
        )
        self.form_b = Formulario.objects.create(
            relevamiento=self.rel_b,
            celular="3624200200",
            email_contacto="b@b.com",
        )

        self.admin = User.objects.create_user("admin_becas", password="x")
        self.admin.groups.add(Group.objects.get(name=ROL_ADMIN))
        self.coord_a = User.objects.create_user("coord_a", password="x")
        self.coord_a.groups.add(Group.objects.get(name=ROL_COORDINADOR))
        AsignacionCoordinador.objects.create(segmento=self.seg_a, coordinador=self.coord_a)


class AccesoRevisionTests(_BaseRevisionTest):
    def test_coordinador_accede_revision(self):
        self.client.force_login(self.coord_a)
        self.assertEqual(self.client.get(reverse("becas:revision")).status_code, 200)

    def test_territorial_no_accede(self):
        self.client.force_login(self.territorial)
        self.assertEqual(self.client.get(reverse("becas:revision")).status_code, 302)

    def test_coordinador_formularios_fuera_de_alcance_403(self):
        self.client.force_login(self.coord_a)
        resp = self.client.get(reverse("becas:revision_formularios", args=[self.rel_b.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_coordinador_formulario_ajeno_403(self):
        self.client.force_login(self.coord_a)
        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_b.pk]))
        self.assertEqual(resp.status_code, 403)


class EdicionTrazaTests(_BaseRevisionTest):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.coord_a)

    def test_editar_genera_traza(self):
        resp = self.client.post(
            reverse("becas:formulario_detalle", args=[self.form_a.pk]),
            {
                "celular": "3624999999",  # cambia
                "email_contacto": "a@b.com",  # igual
                "apoderado_nombre": "",
                "apoderado_apellido": "",
                "apoderado_dni": "",
                "apoderado_genero": "",
                "apoderado_fecha_nacimiento": "",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.celular, "3624999999")
        traza = TracaFormulario.objects.filter(formulario=self.form_a, campo="Celular")
        self.assertEqual(traza.count(), 1)
        self.assertEqual(traza.first().valor_anterior, "3624100100")
        self.assertEqual(traza.first().valor_nuevo, "3624999999")

    def test_adjunto_imagen_muestra_thumbnail_y_preview(self):
        pregunta = PreguntaGlobal.objects.create(
            texto="Foto DNI",
            tipo=TipoCampo.ARCHIVO,
            activo=True,
        )
        self.form_a.data = {
            "globales": {str(pregunta.pk): {"archivo_adjunto": True}},
            "requisitos": {},
        }
        self.form_a.save(update_fields=["data"])
        AdjuntoFormulario.objects.create(
            formulario=self.form_a,
            pregunta_global=pregunta,
            archivo=SimpleUploadedFile("dni.jpg", b"imagen", content_type="image/jpeg"),
        )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "data-image-preview")
        self.assertContains(resp, "<img", html=False)
        self.assertContains(resp, "Ampliar imagen")

    def test_detalle_muestra_fechas_y_mapa_de_la_toma(self):
        self.form_a.gps_lat = "-34.577067"
        self.form_a.gps_lng = "-58.486240"
        self.form_a.save(update_fields=["gps_lat", "gps_lng"])

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Trazabilidad de la toma")
        self.assertContains(resp, "Fecha asignada")
        self.assertContains(resp, "Capturado en el dispositivo")
        self.assertContains(resp, "Recibido en el servidor")
        self.assertContains(resp, "Última actualización")
        self.assertContains(resp, "Mapa del lugar donde se realizó la toma")
        self.assertContains(resp, "-34.577067")
        self.assertContains(resp, "-58.486240")
        self.assertContains(resp, "https://www.google.com/maps/search/?api=1&amp;query=-34.577067,-58.486240")
        self.assertNotContains(resp, "openstreetmap")

    def test_detalle_sin_gps_informa_que_no_hay_coordenadas(self):
        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Este caso no tiene coordenadas GPS registradas.")
        self.assertNotContains(resp, "Mapa del lugar donde se realizó la toma")

    def test_detalle_muestra_respuesta_completa_de_siis(self):
        ValidacionSIS.objects.create(
            formulario=self.form_a,
            estado=ValidacionSIS.Estado.OK,
            id_programa=41,
            documento="24459123",
            id_consulta="8ef13bfb-529a-4438-a8b4-dca8b238039a",
            respuesta={
                "nombre_programa": "Chaco Subsidia",
                "id_programa": 41,
                "persona_registrada_siis": False,
                "validaciones": {
                    "padron_siis": "NUEVO_SOLICITANTE",
                    "vigencia_programa": "VIGENTE",
                    "edad_minima": "CUMPLE_EDAD_MINIMA",
                    "empleo_publico": "SIN_INCOMPATIBILIDAD",
                    "horas_docentes": "SIN_INCOMPATIBILIDAD",
                    "duplicidad_becas": "SIN_INCOMPATIBILIDAD",
                },
            },
            solicitado_por=self.admin,
        )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Compatible")
        self.assertContains(resp, "Nuevo solicitante")
        self.assertContains(resp, "Chaco Subsidia (#41)")
        self.assertContains(resp, "Empleo público")
        self.assertContains(resp, "Sin incompatibilidad")
        self.assertContains(resp, "8ef13bfb-529a-4438-a8b4-dca8b238039a")
        self.assertContains(resp, "no implica la aprobación automática")
        self.assertContains(resp, "Historial de validaciones (1)")

    def test_historial_siis_muestra_todos_los_intentos(self):
        for estado, consulta in (
            (ValidacionSIS.Estado.RECHAZADO, "11111111-1111-4111-8111-111111111111"),
            (ValidacionSIS.Estado.OK, "22222222-2222-4222-8222-222222222222"),
        ):
            ValidacionSIS.objects.create(
                formulario=self.form_a,
                estado=estado,
                id_programa=41,
                documento="24459123",
                id_consulta=consulta,
                respuesta={"nombre_programa": "Chaco Subsidia", "persona_registrada_siis": False},
                solicitado_por=self.admin,
            )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Historial de validaciones (2)")
        self.assertContains(resp, "11111111-1111-4111-8111-111111111111")
        self.assertContains(resp, "22222222-2222-4222-8222-222222222222")
        self.assertContains(resp, 'id="btn-historial-siis"', html=False)
        self.assertContains(resp, 'aria-expanded="false"', html=False)
        self.assertContains(resp, 'id="historial-validaciones-siis" class="hidden', html=False)

    def test_editar_sin_cambios_no_traza(self):
        self.client.post(
            reverse("becas:formulario_detalle", args=[self.form_a.pk]),
            {
                "celular": "3624100100",
                "email_contacto": "a@b.com",
                "apoderado_nombre": "",
                "apoderado_apellido": "",
                "apoderado_dni": "",
                "apoderado_genero": "",
                "apoderado_fecha_nacimiento": "",
            },
        )
        self.assertEqual(TracaFormulario.objects.filter(formulario=self.form_a).count(), 0)

    def test_editar_menor_sin_apoderado_muestra_errores(self):
        self.form_a.ciudadano = Ciudadano.objects.create(
            dni="60600600",
            nombre="Persona",
            apellido="Menor",
            fecha_nacimiento=date(date.today().year - 10, 1, 1),
        )
        self.form_a.save(update_fields=["ciudadano"])

        form = FormularioRevisionForm(
            data={
                "celular": "3624100100",
                "email_contacto": "a@b.com",
                "apoderado_nombre": "",
                "apoderado_apellido": "",
                "apoderado_dni": "",
                "apoderado_genero": "",
                "apoderado_fecha_nacimiento": "",
            },
            instance=self.form_a,
        )

        self.assertFalse(form.is_valid())
        self.assertEqual(
            set(form.errors),
            {
                "apoderado_nombre",
                "apoderado_apellido",
                "apoderado_dni",
                "apoderado_genero",
                "apoderado_fecha_nacimiento",
            },
        )

    def test_detalle_adulto_sin_apoderado_muestra_la_seccion_para_completarla(self):
        """Cambio 67: el apoderado se pide a toda persona, así que la sección
        editable está siempre, también en un caso anterior sin datos."""
        self.form_a.ciudadano = Ciudadano.objects.create(
            dni="60600601",
            nombre="Persona",
            apellido="Adulta",
            fecha_nacimiento=date(1990, 1, 1),
        )
        self.form_a.save(update_fields=["ciudadano"])

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Datos de contacto")
        self.assertContains(resp, "Datos del apoderado")
        self.assertContains(resp, 'name="apoderado_fecha_nacimiento"')

    def test_detalle_menor_muestra_fecha_apoderado_en_formato_html(self):
        self.form_a.ciudadano = Ciudadano.objects.create(
            dni="60600602",
            nombre="Persona",
            apellido="Menor",
            fecha_nacimiento=date(2020, 1, 1),
        )
        self.form_a.apoderado_nombre = "Ana"
        self.form_a.apoderado_apellido = "Pérez"
        self.form_a.apoderado_dni = "27111444"
        self.form_a.apoderado_genero = "F"
        self.form_a.apoderado_fecha_nacimiento = date(1993, 7, 13)
        self.form_a.save(
            update_fields=[
                "ciudadano",
                "apoderado_nombre",
                "apoderado_apellido",
                "apoderado_dni",
                "apoderado_genero",
                "apoderado_fecha_nacimiento",
            ]
        )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Datos del apoderado")
        self.assertContains(resp, 'value="1993-07-13"')


class RevalidacionRenaperTests(_BaseRevisionTest):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.ciudadano = Ciudadano.objects.create(
            dni="60600600",
            nombre="Nomvre",
            apellido="Anterior",
            fecha_nacimiento=date(1990, 1, 1),
            genero="F",
        )
        self.form_a.ciudadano = self.ciudadano
        self.form_a.validado_renaper = False
        self.form_a.save(update_fields=["ciudadano", "validado_renaper"])

    def test_admin_puede_completar_genero_desde_el_detalle(self):
        self.ciudadano.genero = ""
        self.ciudadano.save(update_fields=["genero"])
        self.client.force_login(self.admin)

        resp = self.client.post(
            reverse("becas:formulario_actualizar_genero", args=[self.form_a.pk]),
            {"genero": "F"},
        )

        self.assertRedirects(resp, reverse("becas:formulario_detalle", args=[self.form_a.pk]))
        self.ciudadano.refresh_from_db()
        self.assertEqual(self.ciudadano.genero, "F")
        self.assertTrue(
            TracaFormulario.objects.filter(
                formulario=self.form_a,
                campo="Ciudadano · sexo",
                valor_nuevo="Femenino",
            ).exists()
        )

    def _caso_validado_en_otro_segmento(self, **extra):
        self.form_b.ciudadano = self.ciudadano
        self.form_b.validado_renaper = True
        for campo, valor in extra.items():
            setattr(self.form_b, campo, valor)
        self.form_b.save()

    def _cambiar_sexo(self, genero):
        url = reverse("becas:formulario_actualizar_genero", args=[self.form_a.pk])
        respuesta = self.client.post(url, {"genero": genero}, follow=True)
        self.ciudadano.refresh_from_db()
        return url, respuesta

    def test_el_sexo_validado_en_otro_caso_de_la_persona_es_de_solo_lectura(self):
        """B-SEG-02: el legajo es compartido; vale la regla más estricta de sus casos."""
        variantes = {
            "validado": {},
            "forzado": {"identidad_forzada": True, "origen_validacion": Formulario.OrigenValidacion.FORZADA},
            "rechazado": {"estado": Formulario.Estado.RECHAZADO},
        }
        for usuario in (self.admin, self.coord_a):
            for nombre, extra in variantes.items():
                with self.subTest(usuario=usuario.username, otro_caso=nombre):
                    self._caso_validado_en_otro_segmento(**extra)
                    self.client.force_login(usuario)

                    url, respuesta = self._cambiar_sexo("M")

                    self.assertEqual(self.ciudadano.genero, "F")
                    self.assertFalse(TracaFormulario.objects.filter(formulario=self.form_a).exists())
                    self.assertContains(respuesta, "el sexo es de solo lectura")
                    self.assertNotContains(respuesta, url)

    def test_el_sexo_faltante_se_completa_aunque_otro_caso_este_validado(self):
        self._caso_validado_en_otro_segmento()
        Ciudadano.objects.filter(pk=self.ciudadano.pk).update(genero="")
        self.client.force_login(self.admin)

        self._cambiar_sexo("M")

        self.assertEqual(self.ciudadano.genero, "M")

    def test_el_sexo_se_corrige_si_ningun_caso_de_la_persona_esta_validado(self):
        self._caso_validado_en_otro_segmento(validado_renaper=False)
        # Un caso validado de otra persona no cuenta.
        otra = Ciudadano.objects.create(dni="60600601", nombre="Otra", apellido="Persona", genero="F")
        Formulario.objects.create(relevamiento=self.rel_b, ciudadano=otra, validado_renaper=True)
        self.client.force_login(self.admin)

        self._cambiar_sexo("M")

        self.assertEqual(self.ciudadano.genero, "M")

    @patch("programas.views.revision.consultar_persona")
    def test_admin_revalida_corrige_ciudadano_y_registra_traza(self, consultar):
        consultar.return_value = {
            "success": True,
            "data": {
                "nombre": "Nombre",
                "apellido": "Correcto",
                "fecha_nacimiento": "1990-02-03",
                "sexo": "F",
            },
        }
        self.client.force_login(self.admin)

        resp = self.client.post(reverse("becas:formulario_revalidar_renaper", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.ciudadano.refresh_from_db()
        self.assertTrue(self.form_a.validado_renaper)
        self.assertEqual(self.ciudadano.nombre, "Nombre")
        self.assertEqual(self.ciudadano.apellido, "Correcto")
        self.assertTrue(TracaFormulario.objects.filter(formulario=self.form_a, campo="Base de Personas").exists())

    @patch("programas.views.revision.consultar_persona")
    def test_error_renaper_no_modifica_formulario(self, consultar):
        consultar.return_value = {"success": False, "error": "Servicio no disponible"}
        self.client.force_login(self.admin)

        self.client.post(reverse("becas:formulario_revalidar_renaper", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.ciudadano.refresh_from_db()
        self.assertFalse(self.form_a.validado_renaper)
        self.assertEqual(self.ciudadano.nombre, "Nomvre")
        self.assertFalse(TracaFormulario.objects.filter(formulario=self.form_a).exists())

    @patch("programas.views.revision.consultar_persona")
    def test_coordinador_revalida_un_caso_de_su_segmento(self, consultar):
        # Cambio 334: el Coordinador sembrado tiene ``becas.revision.identidad``.
        consultar.return_value = {
            "success": True,
            "data": {"nombre": "Nombre", "apellido": "Correcto", "fecha_nacimiento": "1990-02-03", "sexo": "F"},
        }
        self.client.force_login(self.coord_a)

        resp = self.client.post(reverse("becas:formulario_revalidar_renaper", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 302)
        consultar.assert_called_once()
        self.form_a.refresh_from_db()
        self.assertTrue(self.form_a.validado_renaper)

    @patch("programas.views.revision.consultar_persona")
    def test_coordinador_no_revalida_un_caso_de_otro_segmento(self, consultar):
        self.form_b.ciudadano = self.ciudadano
        self.form_b.save(update_fields=["ciudadano"])
        self.client.force_login(self.coord_a)

        resp = self.client.post(reverse("becas:formulario_revalidar_renaper", args=[self.form_b.pk]))

        self.assertEqual(resp.status_code, 403)
        consultar.assert_not_called()
        self.form_b.refresh_from_db()
        self.assertFalse(self.form_b.validado_renaper)


class ReportesBecasTests(_BaseRevisionTest):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.ciudadano = Ciudadano.objects.create(
            dni="70700700", nombre="Ana", apellido="Pérez", fecha_nacimiento=date(1990, 1, 1), genero="F"
        )
        self.form_a.ciudadano = self.ciudadano
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save(update_fields=["ciudadano", "estado"])

    def _csv(self, response):
        return list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))

    def test_beneficiarios_exporta_columnas_y_solo_aprobados(self):
        Formulario.objects.create(
            relevamiento=self.rel_a,
            celular="1",
            email_contacto="pendiente@example.com",
            estado=Formulario.Estado.ENVIADO,
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("becas:convocatoria_export_beneficiarios", args=[self.conv_a.pk]))
        rows = self._csv(response)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(rows[0], ["Nombre", "DNI", "Segmento", "Convocatoria", "Fecha de aprobación"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "70700700")

    def test_avance_exporta_conteos_por_estado(self):
        Formulario.objects.create(
            relevamiento=self.rel_a,
            celular="1",
            email_contacto="rechazado@example.com",
            estado=Formulario.Estado.RECHAZADO,
        )
        self.client.force_login(self.admin)

        rows = self._csv(self.client.get(reverse("becas:convocatoria_export_relevamientos", args=[self.conv_a.pk])))

        self.assertEqual(rows[0][-3:], ["Enviados", "Aprobados", "Rechazados"])
        self.assertEqual(rows[1][-3:], ["0", "1", "1"])

    def test_lista_espera_exporta_solo_no_promovidos(self):
        ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1)
        self.client.force_login(self.admin)

        rows = self._csv(self.client.get(reverse("becas:convocatoria_export_lista_espera", args=[self.conv_a.pk])))

        self.assertEqual(rows[0], ["Posición", "Nombre", "DNI", "Segmento", "Fecha de ingreso"])
        self.assertEqual(rows[1][0:3], ["1", "Ana Pérez", "70700700"])

    def test_coordinador_exporta_su_convocatoria_y_no_la_ajena(self):
        """Cambio 335: el Coordinador sembrado baja el CSV de **su** convocatoria.

        Hasta acá el gate era ``es_admin_becas`` y este test fijaba el 403. El PM decidió
        el 17/10/2026 que el CSV de convocatoria también lo baja el Coordinador
        (``puede_exportar_convocatoria``: ``beneficiario.ver`` y ``reportes.exportar``).
        El alcance no cambia: la convocatoria de otro segmento sigue sin existir para él.
        """
        self.client.force_login(self.coord_a)

        propia = self.client.get(reverse("becas:convocatoria_export_beneficiarios", args=[self.conv_a.pk]))
        ajena = self.client.get(reverse("becas:convocatoria_export_beneficiarios", args=[self.conv_b.pk]))

        self.assertEqual(propia.status_code, 200)
        self.assertIn("attachment", propia.headers.get("Content-Disposition", ""))
        self.assertEqual(self._csv(propia)[1][1], "70700700")
        self.assertEqual(ajena.status_code, 404)
        self.assertNotIn("attachment", ajena.headers.get("Content-Disposition", ""))


class _BaseAprobacionTest(_BaseRevisionTest):
    """Formulario listo para aprobar: identidad validada, programa SIIS y una
    validación OK que corresponde al DNI y al programa actuales."""

    def setUp(self):
        super().setUp()
        self.siis = patch("programas.services.validacion_siis.validar_compatibilidad")
        self.validar_compatibilidad = self.siis.start()
        self.addCleanup(self.siis.stop)
        self.validar_compatibilidad.return_value = {
            "success": True,
            "compatible": True,
            "data": {
                "id_programa": 41,
                "id_consulta": "8ef13bfb-529a-4438-a8b4-dca8b238039a",
                "validaciones": {},
            },
        }
        self.ciudadano = Ciudadano.objects.create(
            dni="24459123", nombre="Persona", apellido="Compatible", fecha_nacimiento=date(1975, 2, 20), genero="F"
        )
        self.programa = ProgramaSiis.objects.create(nombre="Programa SIIS", siis_programa_id=41)
        self.seg_a.programa = self.programa
        self.seg_a.save(update_fields=["programa"])
        self.form_a.ciudadano = self.ciudadano
        self.form_a.validado_renaper = True
        self.form_a.save(update_fields=["ciudadano", "validado_renaper"])
        self.validacion = ValidacionSIS.objects.create(
            formulario=self.form_a,
            estado=ValidacionSIS.Estado.OK,
            id_programa=41,
            documento=self.ciudadano.dni,
            respuesta={"resultado": "OK", "apto": True},
            solicitado_por=self.admin,
        )
        self.client.force_login(self.coord_a)


class ValidacionUsaElPlanPisadoTests(_BaseAprobacionTest):
    """Cambio 82: si el programa tiene un ``id_plan_soc`` cargado a mano, la
    consulta de compatibilidad va con ese, no con el del catálogo.

    Es la razón de ser del override: cuando SIIS responde ``programa
    INEXISTENTE`` al id que trajo la API, validar con el id del catálogo no
    puede dar otra cosa que rechazo.
    """

    def test_valida_con_el_id_pisado(self):
        self.programa.siis_id_plan_soc = 90
        self.programa.save(update_fields=["siis_id_plan_soc"])
        self.client.post(reverse("becas:formulario_validar_sis", args=[self.form_a.pk]))
        self.assertEqual(self.validar_compatibilidad.call_args.args[1], 90)
        self.assertEqual(self.form_a.validaciones_sis.order_by("-creado").first().id_programa, 90)

    def test_sin_override_valida_con_el_id_del_catalogo(self):
        self.client.post(reverse("becas:formulario_validar_sis", args=[self.form_a.pk]))
        self.assertEqual(self.validar_compatibilidad.call_args.args[1], 41)

    def test_la_validacion_vieja_deja_de_corresponder_al_pisar_el_plan(self):
        """La validación guardada con el id anterior ya no habilita: hay que
        rehacerla contra el programa que hoy se consulta."""
        from programas.services.cupo import motivo_bloqueo_aprobacion

        self.programa.siis_id_plan_soc = 90
        self.programa.save(update_fields=["siis_id_plan_soc"])
        self.assertEqual(
            motivo_bloqueo_aprobacion(self.form_a),
            "La validación SIIS no corresponde al programa actual del formulario.",
        )


class VeredictoSiisNoBloqueaTests(_BaseAprobacionTest):
    """Cambio 81: la consulta a SIIS es obligatoria, su veredicto no.

    La aprobación es técnica y la resuelve el revisor: un rechazo de
    compatibilidad o un error del servicio se advierten, pero no retienen a la
    persona. Lo que sigue siendo obligatorio es haber consultado.
    """

    def _responde(self, compatible=True, exito=True, motivo=None):
        self.validar_compatibilidad.return_value = {
            "success": exito,
            "compatible": compatible,
            "error": None if exito else "No se pudo conectar con SIIS.",
            "data": {
                "id_programa": 41,
                "validaciones": {"edad_minima": motivo} if motivo else {},
            },
        }

    def test_se_aprueba_aunque_siis_rechace(self):
        self.validacion.estado = ValidacionSIS.Estado.RECHAZADO
        self.validacion.save(update_fields=["estado"])
        self._responde(compatible=False)

        resp = self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]), follow=True)

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.assertContains(resp, "no es compatible")

    def test_se_aprueba_aunque_siis_falle(self):
        self.validacion.estado = ValidacionSIS.Estado.ERROR
        self.validacion.save(update_fields=["estado"])
        self._responde(exito=False, compatible=False)

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)

    def test_sin_ninguna_validacion_sigue_bloqueado(self):
        from programas.services.cupo import motivo_bloqueo_aprobacion

        self.form_a.validaciones_sis.all().delete()

        self.assertIn("validación SIIS", motivo_bloqueo_aprobacion(self.form_a))

    def test_una_validacion_de_otro_dni_no_habilita(self):
        from programas.services.cupo import motivo_bloqueo_aprobacion

        self.validacion.documento = "30111222"
        self.validacion.save(update_fields=["documento"])

        self.assertIn("DNI", motivo_bloqueo_aprobacion(self.form_a))

    def test_un_rechazo_no_es_motivo_de_bloqueo_pero_si_de_advertencia(self):
        from programas.services.cupo import advertencia_aprobacion, motivo_bloqueo_aprobacion

        self.validacion.estado = ValidacionSIS.Estado.RECHAZADO
        self.validacion.motivo = "No alcanza la edad mínima exigida por el programa."
        self.validacion.save(update_fields=["estado", "motivo"])

        self.assertIsNone(motivo_bloqueo_aprobacion(self.form_a))
        aviso = advertencia_aprobacion(self.form_a)
        self.assertIn("no es compatible", aviso)
        self.assertIn("edad mínima", aviso)

    def test_con_validacion_compatible_no_hay_advertencia(self):
        from programas.services.cupo import advertencia_aprobacion

        self.assertIsNone(advertencia_aprobacion(self.form_a))

    def test_la_pantalla_avisa_sin_deshabilitar_el_boton(self):
        self.validacion.estado = ValidacionSIS.Estado.RECHAZADO
        self.validacion.save(update_fields=["estado"])

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertIsNone(resp.context["motivo_bloqueo_aprobacion"])
        self.assertIn("no es compatible", resp.context["advertencia_aprobacion"])
        self.assertNotContains(resp, "Aprobación bloqueada")


class AprobarRechazarTests(_BaseAprobacionTest):
    def test_aprobar(self):
        resp = self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))
        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.validar_compatibilidad.assert_called_once()

    def test_no_aprueba_identidad_sin_validar(self):
        self.form_a.validado_renaper = False
        self.form_a.save(update_fields=["validado_renaper"])

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)

    def test_aprobar_dispara_validacion_siis_aunque_no_haya_previa(self):
        self.validacion.delete()

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.assertTrue(self.form_a.validaciones_sis.filter(estado=ValidacionSIS.Estado.OK).exists())

    def test_aprueba_igual_si_siis_rechaza_y_deja_constancia(self):
        # Cambio 81: el veredicto de SIIS ya no retiene a la persona. La consulta
        # se hace y queda registrada; aprobar o no es decisión del revisor.
        self.validar_compatibilidad.return_value = {
            "success": True,
            "compatible": False,
            "data": {"id_programa": 41, "validaciones": {"empleo_publico": "INCOMPATIBLE_PLANTA"}},
        }

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        ultima = self.form_a.validaciones_sis.order_by("-creado", "-id").first()
        self.assertEqual(ultima.estado, ValidacionSIS.Estado.RECHAZADO)

    def test_no_aprueba_si_el_segmento_no_tiene_programa(self):
        self.seg_a.programa = None
        self.seg_a.save(update_fields=["programa"])

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)

    def test_promueve_desde_lista_de_espera_aunque_siis_haya_rechazado(self):
        # Mismo criterio que la aprobación (Cambio 81): el veredicto no frena.
        entrada = ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1)
        self.validacion.estado = ValidacionSIS.Estado.RECHAZADO
        self.validacion.save(update_fields=["estado"])

        self.client.post(reverse("becas:lista_espera_promover", args=[entrada.pk]))

        entrada.refresh_from_db()
        self.form_a.refresh_from_db()
        self.assertTrue(entrada.promovido)
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)

    def test_no_promueve_sin_ninguna_validacion_siis(self):
        entrada = ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1)
        self.form_a.validaciones_sis.all().delete()

        self.client.post(reverse("becas:lista_espera_promover", args=[entrada.pk]))

        entrada.refresh_from_db()
        self.form_a.refresh_from_db()
        self.assertFalse(entrada.promovido)
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)

    def test_detalle_explica_por_que_la_aprobacion_esta_bloqueada(self):
        self.form_a.validado_renaper = False
        self.form_a.save(update_fields=["validado_renaper"])

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Aprobación bloqueada")
        self.assertContains(resp, "La identidad debe estar validada antes de aprobar")
        self.assertContains(resp, 'disabled aria-disabled="true"', html=False)

    def test_rechazar_sin_motivo_falla(self):
        self.client.post(reverse("becas:formulario_rechazar", args=[self.form_a.pk]), {"motivo": ""})
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)

    def test_rechazar_con_motivo(self):
        self.client.post(
            reverse("becas:formulario_rechazar", args=[self.form_a.pk]),
            {"motivo": "Documentación incompleta"},
        )
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.RECHAZADO)
        self.assertEqual(self.form_a.motivo_rechazo, "Documentación incompleta")
        self.validar_compatibilidad.assert_called_once()

    def test_rechazar_registra_error_si_siis_no_responde(self):
        self.validar_compatibilidad.return_value = {"success": False, "error": "Timeout", "data": {}}

        self.client.post(
            reverse("becas:formulario_rechazar", args=[self.form_a.pk]),
            {"motivo": "Documentación incompleta"},
        )

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.RECHAZADO)
        self.assertEqual(self.form_a.validaciones_sis.first().estado, ValidacionSIS.Estado.ERROR)

    def test_coordinador_puede_validar_siis_manualmente(self):
        response = self.client.post(reverse("becas:formulario_validar_sis", args=[self.form_a.pk]))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.form_a.validaciones_sis.count(), 2)
        self.assertEqual(
            str(self.form_a.validaciones_sis.first().id_consulta),
            "8ef13bfb-529a-4438-a8b4-dca8b238039a",
        )

    def test_coordinador_ve_boton_validar_siis(self):
        response = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(response, "Reintentar validación SIIS")


class TransicionesRelevamientoTests(_BaseRevisionTest):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.coord_a)

    def test_terminar_desde_finalizado(self):
        """A EN_REVISION se llega solo por fecha, así que terminar también sale
        de FINALIZADO: si no, un relevamiento cerrado a mano no se podría
        cerrar hasta que venciera (decisión del PM, 27/08/2026)."""
        self.rel_a.estado = Relevamiento.Estado.FINALIZADO
        self.rel_a.save(update_fields=["estado"])
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save()

        self.client.post(reverse("becas:revision_terminar", args=[self.rel_a.pk]))

        self.rel_a.refresh_from_db()
        self.assertEqual(self.rel_a.estado, Relevamiento.Estado.TERMINADO)

    def test_terminar_rechaza_estado_en_curso(self):
        self.rel_a.estado = Relevamiento.Estado.EN_CURSO
        self.rel_a.save(update_fields=["estado"])
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save()

        self.client.post(reverse("becas:revision_terminar", args=[self.rel_a.pk]))

        self.rel_a.refresh_from_db()
        self.assertEqual(self.rel_a.estado, Relevamiento.Estado.EN_CURSO)

    def test_terminar_bloqueado_con_pendientes(self):
        self.rel_a.estado = Relevamiento.Estado.EN_REVISION
        self.rel_a.save()
        self.client.post(reverse("becas:revision_terminar", args=[self.rel_a.pk]))
        self.rel_a.refresh_from_db()
        self.assertEqual(self.rel_a.estado, Relevamiento.Estado.EN_REVISION)  # sigue, hay pendiente

    def test_terminar_ok_sin_pendientes(self):
        self.rel_a.estado = Relevamiento.Estado.EN_REVISION
        self.rel_a.save()
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save()
        self.client.post(reverse("becas:revision_terminar", args=[self.rel_a.pk]))
        self.rel_a.refresh_from_db()
        self.assertEqual(self.rel_a.estado, Relevamiento.Estado.TERMINADO)


class BeneficiarioScopingTests(_BaseRevisionTest):
    """El Coordinador tiene becas.beneficiario.editar, pero solo puede
    gestionar beneficiarios de los segmentos que tiene asignados (#78)."""

    def setUp(self):
        super().setUp()
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save()
        self.form_b.estado = Formulario.Estado.APROBADO
        self.form_b.save()

    def test_coordinador_da_de_baja_beneficiario_de_su_segmento(self):
        self.client.force_login(self.coord_a)
        resp = self.client.post(reverse("becas:beneficiario_dar_baja", args=[self.form_a.pk]))
        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.BAJA)

    def test_coordinador_no_da_de_baja_beneficiario_de_otro_segmento(self):
        self.client.force_login(self.coord_a)
        resp = self.client.post(reverse("becas:beneficiario_dar_baja", args=[self.form_b.pk]))
        self.assertEqual(resp.status_code, 403)
        self.form_b.refresh_from_db()
        self.assertEqual(self.form_b.estado, Formulario.Estado.APROBADO)

    def test_admin_da_de_baja_beneficiario_de_cualquier_segmento(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse("becas:beneficiario_dar_baja", args=[self.form_b.pk]))
        self.assertEqual(resp.status_code, 302)
        self.form_b.refresh_from_db()
        self.assertEqual(self.form_b.estado, Formulario.Estado.BAJA)


class _BaseAvisoResolucionTest(_BaseAprobacionTest):
    """``rel_a`` es territorial y con el toggle encendido: el escenario que
    habilita el Cambio 44 (antes el toggle solo existía en los públicos)."""

    def setUp(self):
        super().setUp()
        # El aviso es opt-in: sin el toggle el servicio corta antes de armar nada.
        self.rel_a.confirmar_por_email = True
        self.rel_a.save(update_fields=["confirmar_por_email"])


class AvisoResolucionCableadoTests(_BaseAvisoResolucionTest):
    """Cada vista avisa con el desenlace que realmente ocurrió (Cambio 44)."""

    def _ocupar_todo_el_cupo(self):
        """Deja el segmento sin cupo para que Aprobar caiga en lista de espera."""
        self.seg_a.cupo_maximo = 1
        self.seg_a.save(update_fields=["cupo_maximo"])
        Formulario.objects.create(
            relevamiento=self.rel_a,
            celular="3624300300",
            email_contacto="ocupa@b.com",
            estado=Formulario.Estado.APROBADO,
        )

    @patch("programas.views.revision.enviar_aviso_resolucion")
    def test_aprobar_con_cupo_avisa_aprobado(self, aviso):
        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        aviso.assert_called_once()
        self.assertEqual(aviso.call_args.args[0].pk, self.form_a.pk)
        self.assertEqual(aviso.call_args.args[1], "aprobado")

    @patch("programas.views.revision.enviar_aviso_resolucion")
    def test_aprobar_sin_cupo_avisa_lista_de_espera(self, aviso):
        self._ocupar_todo_el_cupo()

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        # Sin cupo el formulario sigue ENVIADO: avisar «aprobado» sería mentirle.
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)
        self.assertTrue(ListaEspera.objects.filter(formulario=self.form_a, promovido=False).exists())
        aviso.assert_called_once()
        self.assertEqual(aviso.call_args.args[1], "lista_espera")

    @patch("programas.views.revision.enviar_aviso_resolucion")
    def test_aprobacion_bloqueada_no_avisa(self, aviso):
        self.form_a.validado_renaper = False
        self.form_a.save(update_fields=["validado_renaper"])

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)
        aviso.assert_not_called()

    @patch("programas.views.revision.enviar_aviso_resolucion")
    def test_rechazar_avisa_con_el_motivo_textual(self, aviso):
        motivo = "Falta el certificado de alumno regular."

        self.client.post(reverse("becas:formulario_rechazar", args=[self.form_a.pk]), {"motivo": motivo})

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.RECHAZADO)
        aviso.assert_called_once()
        self.assertEqual(aviso.call_args.args[0].pk, self.form_a.pk)
        self.assertEqual(aviso.call_args.args[1], "rechazado")
        self.assertEqual(aviso.call_args.kwargs["motivo"], motivo)

    @patch("programas.views.revision.enviar_aviso_resolucion")
    def test_rechazo_sin_motivo_no_avisa(self, aviso):
        self.client.post(reverse("becas:formulario_rechazar", args=[self.form_a.pk]), {"motivo": ""})

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)
        aviso.assert_not_called()

    @patch("programas.views.cupo.enviar_aviso_resolucion")
    def test_promover_desde_lista_de_espera_avisa_promovido(self, aviso):
        entrada = ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1)

        self.client.post(reverse("becas:lista_espera_promover", args=[entrada.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        aviso.assert_called_once()
        self.assertEqual(aviso.call_args.args[0].pk, self.form_a.pk)
        self.assertEqual(aviso.call_args.args[1], "promovido")

    @patch("programas.views.cupo.enviar_aviso_resolucion")
    def test_promocion_que_no_prospera_no_avisa(self, aviso):
        entrada = ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1, promovido=True)

        self.client.post(reverse("becas:lista_espera_promover", args=[entrada.pk]))

        aviso.assert_not_called()

    @patch("programas.views.revision.enviar_aviso_resolucion")
    def test_validar_siis_no_avisa(self, aviso):
        """La prevalidación (Cambio 34) no resuelve el caso: no es un desenlace."""
        self.client.post(reverse("becas:formulario_validar_sis", args=[self.form_a.pk]))

        aviso.assert_not_called()


class ResolucionCoherenteTests(_BaseAvisoResolucionTest):
    """Los tres huecos que destapó la revisión del Cambio 44."""

    def test_no_se_puede_rechazar_un_formulario_ya_resuelto(self):
        """Sin la guarda, un doble clic rechazaba dos veces y mandaba dos correos."""
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save(update_fields=["estado"])

        with patch("programas.views.revision.enviar_aviso_resolucion") as aviso:
            self.client.post(
                reverse("becas:formulario_rechazar", args=[self.form_a.pk]),
                {"motivo": "no corresponde"},
            )

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        aviso.assert_not_called()

    @patch("programas.views.revision.enviar_aviso_resolucion")
    def test_el_rechazo_de_una_carga_duplicada_no_avisa(self, aviso):
        """Las dos cargas son de la misma persona: rechazar el duplicado es
        limpieza, no la resolución de su inscripción. La que sobrevive avisa
        cuando se resuelva de verdad."""
        previo = Formulario.objects.create(
            relevamiento=self.rel_a,
            celular="3624300300",
            email_contacto="mismo@b.com",
            estado=Formulario.Estado.ENVIADO,
        )
        self.form_a.conflicto_duplicado = True
        self.form_a.duplicado_de = previo
        self.form_a.save(update_fields=["conflicto_duplicado", "duplicado_de"])

        self.client.post(
            reverse("becas:formulario_resolver_duplicado", args=[self.form_a.pk]),
            {"decision": "conservar_previo"},
        )

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.RECHAZADO)
        aviso.assert_not_called()

    @patch("programas.views.cupo.enviar_aviso_resolucion")
    def test_el_alta_manual_a_lista_de_espera_avisa(self, aviso):
        """Mismo desenlace que aprobar sin cupo, mismo aviso."""
        self.client.post(reverse("becas:formulario_agregar_espera", args=[self.form_a.pk]))

        aviso.assert_called_once()
        self.assertEqual(aviso.call_args.args[1], "lista_espera")


class AvisoResolucionEnvioRealTests(_BaseAvisoResolucionTest):
    """El correo se arma y sale de verdad, y nunca rompe la acción del técnico:
    cuando la vista llama al servicio, la aprobación o el rechazo ya están
    commiteados y no hay forma de retractarlos (criterio del Cambio 41).

    Estas pruebas llaman a la vista con ``RequestFactory`` en vez de
    ``self.client``: bajo Python 3.14 + Django 4.2 el test client instrumenta
    el render de plantillas y revienta en ``Context.__copy__``, lo que alcanza
    también al ``render_to_string`` del correo y dejaría el ``outbox`` vacío
    por un motivo ajeno al cambio. Es el mismo desvío que hace
    ``test_avisos_resolucion`` al ejercitar el servicio suelto.
    """

    def _llamar(self, vista, pk, **data):
        request = RequestFactory().post("/", data)
        request.user = self.coord_a
        request.session = self.client.session
        request._messages = FallbackStorage(request)
        return vista(request, pk)

    def test_territorial_con_el_toggle_encendido_manda_el_aviso(self):
        """La regresión que habilita el cambio: ``rel_a`` no es público."""
        self.assertFalse(self.rel_a.es_publico)

        resp = self._llamar(formulario_aprobar, self.form_a.pk)

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["a@b.com"])
        self.assertEqual(mail.outbox[0].subject, "Tu inscripción fue aprobada — Conv A")

    def test_alta_de_oficio_aprobada_desde_pantalla_no_manda_aviso(self):
        """Decisión del PM (07-nov-2026, Cambio 421): al caso de oficio nunca se
        le manda el aviso. El contraste (caso común, mismas condiciones, sí
        manda) es ``test_territorial_con_el_toggle_encendido_manda_el_aviso``."""
        from programas.services.marca_de_oficio import marcar

        marcar(self.form_a, self.coord_a)

        resp = self._llamar(formulario_aprobar, self.form_a.pk)

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.assertEqual(self.form_a.email_contacto, "a@b.com")
        self.assertTrue(self.rel_a.confirmar_por_email)
        self.assertEqual(len(mail.outbox), 0)

    def test_reenvio_manual_a_un_caso_de_oficio_avisa_el_motivo_y_no_manda(self):
        from programas.services.marca_de_oficio import marcar

        Formulario.objects.filter(pk=self.form_a.pk).update(estado=Formulario.Estado.APROBADO)
        marcar(self.form_a, self.coord_a)
        request = RequestFactory().post("/")
        request.user = self.coord_a
        request.session = self.client.session
        request._messages = FallbackStorage(request)

        resp = formulario_reenviar_aviso(request, self.form_a.pk)

        self.assertEqual(resp.status_code, 302)
        textos = [str(m) for m in request._messages]
        self.assertEqual(textos, ["A un caso de alta de oficio no se le manda el aviso al ciudadano."])
        self.assertEqual(len(mail.outbox), 0)

    def test_el_rechazo_manda_el_motivo_textual(self):
        motivo = "Falta el certificado de alumno regular."

        self._llamar(formulario_rechazar, self.form_a.pk, motivo=motivo)

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.RECHAZADO)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Novedades sobre tu inscripción — Conv A")
        self.assertIn(motivo, mail.outbox[0].body)

    def test_la_promocion_manda_el_aviso(self):
        entrada = ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1)

        self._llamar(promover_lista_espera_view, entrada.pk)

        entrada.refresh_from_db()
        self.assertTrue(entrada.promovido)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Tu inscripción fue aprobada — Conv A")
        self.assertIn("Se liberó un lugar", mail.outbox[0].body)

    def test_toggle_apagado_no_manda_nada(self):
        self.rel_a.confirmar_por_email = False
        self.rel_a.save(update_fields=["confirmar_por_email"])

        self._llamar(formulario_aprobar, self.form_a.pk)

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.assertEqual(len(mail.outbox), 0)

    def test_smtp_caido_no_voltea_la_aprobacion(self):
        with patch(
            "programas.services.avisos_resolucion.EmailMultiAlternatives.send",
            side_effect=OSError("smtp caído"),
        ):
            with self.assertLogs("programas.services.avisos_resolucion", level="ERROR"):
                resp = self._llamar(formulario_aprobar, self.form_a.pk)

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.assertEqual(len(mail.outbox), 0)

    def test_smtp_caido_no_voltea_el_rechazo(self):
        with patch(
            "programas.services.avisos_resolucion.EmailMultiAlternatives.send",
            side_effect=OSError("smtp caído"),
        ):
            with self.assertLogs("programas.services.avisos_resolucion", level="ERROR"):
                resp = self._llamar(formulario_rechazar, self.form_a.pk, motivo="Documentación incompleta")

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.RECHAZADO)
        self.assertEqual(self.form_a.motivo_rechazo, "Documentación incompleta")

    def test_smtp_caido_no_voltea_la_promocion(self):
        entrada = ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=1)

        with patch(
            "programas.services.avisos_resolucion.EmailMultiAlternatives.send",
            side_effect=OSError("smtp caído"),
        ):
            with self.assertLogs("programas.services.avisos_resolucion", level="ERROR"):
                resp = self._llamar(promover_lista_espera_view, entrada.pk)

        self.assertEqual(resp.status_code, 302)
        entrada.refresh_from_db()
        self.form_a.refresh_from_db()
        self.assertTrue(entrada.promovido)
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)

    def test_una_plantilla_rota_tampoco_voltea_la_aprobacion(self):
        """El armado del correo está dentro del mismo blindaje que el envío: si
        quedara afuera, un error de plantilla daría un 500 sobre una aprobación
        ya guardada, que es justo lo que el cambio se propone evitar."""
        with patch(
            "programas.services.avisos_resolucion.render_to_string",
            side_effect=TemplateDoesNotExist("resolucion_body.txt"),
        ):
            with self.assertLogs("programas.services.avisos_resolucion", level="ERROR"):
                resp = self._llamar(formulario_aprobar, self.form_a.pk)

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.assertEqual(len(mail.outbox), 0)


class ForzarIdentidadTests(_BaseRevisionTest):
    """Salida de emergencia cuando Base de Personas no valida (27/08/2026)."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.form_a.ciudadano = Ciudadano.objects.create(
            dni="30300300",
            nombre="Persona",
            apellido="Sin Fuente",
            genero="F",
            fecha_nacimiento=date(1990, 5, 5),
        )
        self.form_a.save(update_fields=["ciudadano"])
        self.url = reverse("becas:formulario_forzar_identidad", args=[self.form_a.pk])

    def test_sin_ciudadano_no_se_puede_forzar(self):
        self.form_b.refresh_from_db()
        url_b = reverse("becas:formulario_forzar_identidad", args=[self.form_b.pk])

        self.client.post(url_b, {"motivo": "La fuente no responde desde ayer"})

        self.form_b.refresh_from_db()
        self.assertFalse(self.form_b.validado_renaper)

    def test_forzar_marca_validado_y_deja_traza(self):
        self.assertFalse(self.form_a.validado_renaper)

        respuesta = self.client.post(self.url, {"motivo": "El DNI no figura en Base de Personas"})

        self.assertRedirects(respuesta, reverse("becas:formulario_detalle", args=[self.form_a.pk]))
        self.form_a.refresh_from_db()
        self.assertTrue(self.form_a.validado_renaper)
        self.assertTrue(self.form_a.identidad_forzada)
        self.assertEqual(self.form_a.identidad_forzada_motivo, "El DNI no figura en Base de Personas")
        traza = self.form_a.trazas.filter(campo="Validación de identidad").first()
        self.assertIsNotNone(traza)
        self.assertIn("Validada manualmente", traza.valor_nuevo)

    def test_forzar_no_toca_los_datos_de_la_persona(self):
        ciudadano = self.form_a.ciudadano
        nombre, apellido, genero = ciudadano.nombre, ciudadano.apellido, ciudadano.genero

        self.client.post(self.url, {"motivo": "La fuente no responde desde ayer"})

        ciudadano.refresh_from_db()
        self.assertEqual((ciudadano.nombre, ciudadano.apellido, ciudadano.genero), (nombre, apellido, genero))

    def test_motivo_corto_se_rechaza(self):
        self.client.post(self.url, {"motivo": "porque"})

        self.form_a.refresh_from_db()
        self.assertFalse(self.form_a.validado_renaper)

    def test_sin_motivo_se_rechaza(self):
        self.client.post(self.url, {})

        self.form_a.refresh_from_db()
        self.assertFalse(self.form_a.validado_renaper)

    def test_no_se_puede_forzar_dos_veces(self):
        self.client.post(self.url, {"motivo": "El DNI no figura en Base de Personas"})

        self.client.post(self.url, {"motivo": "Otro motivo cualquiera para probar"})

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.identidad_forzada_motivo, "El DNI no figura en Base de Personas")

    def test_solo_acepta_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.form_a.refresh_from_db()
        self.assertFalse(self.form_a.validado_renaper)

    def test_desbloquea_la_identidad_como_motivo_de_bloqueo(self):
        from programas.services.cupo import motivo_bloqueo_aprobacion

        self.assertIn("identidad", motivo_bloqueo_aprobacion(self.form_a).lower())

        self.client.post(self.url, {"motivo": "El DNI no figura en Base de Personas"})

        self.form_a.refresh_from_db()
        motivo = motivo_bloqueo_aprobacion(self.form_a)
        self.assertTrue(motivo is None or "identidad" not in motivo.lower())


class BandejasPaginadasTests(_BaseRevisionTest):
    """Las bandejas de revisión traen solo la página visible.

    Antes, la revisión de un relevamiento renderizaba todos sus casos y la marca de
    carga duplicada se anotaba con un ``Exists`` correlacionado que MySQL resolvía
    escaneando la tabla entera por cada fila: 206 s medidos contra 40.000 casos, muy
    por encima del ``read_timeout`` de 10 s de producción.
    """

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        # 60 casos para que la primera página (50) no los cubra a todos.
        self.casos = [
            Formulario.objects.create(relevamiento=self.rel_a, celular=f"36241{numero:05d}") for numero in range(60)
        ]

    def test_la_revision_de_un_relevamiento_pagina(self):
        resp = self.client.get(reverse("becas:revision_formularios", args=[self.rel_a.pk]))

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["is_paginated"])
        self.assertEqual(len(resp.context["formularios"]), 50)
        # 61 = los 60 de este test más el que crea la base.
        self.assertEqual(resp.context["page_obj"].paginator.count, 61)

    def test_la_segunda_pagina_trae_el_resto(self):
        resp = self.client.get(reverse("becas:revision_formularios", args=[self.rel_a.pk]), {"page": 2})

        self.assertEqual(len(resp.context["formularios"]), 11)
        self.assertEqual(resp.context["page_obj"].number, 2)

    def test_el_filtro_por_estado_pagina_sobre_lo_filtrado(self):
        for caso in self.casos[:3]:
            caso.estado = Formulario.Estado.APROBADO
            caso.save(update_fields=["estado"])

        resp = self.client.get(
            reverse("becas:revision_formularios", args=[self.rel_a.pk]),
            {"estado": Formulario.Estado.APROBADO},
        )

        self.assertEqual(resp.context["page_obj"].paginator.count, 3)
        self.assertFalse(resp.context["is_paginated"])

    def test_la_marca_de_carga_duplicada_sigue_llegando_a_la_plantilla(self):
        original = self.casos[0]
        Formulario.objects.create(
            relevamiento=self.rel_a,
            celular="3624999999",
            duplicado_de=original,
            conflicto_duplicado=True,
            conflicto_resuelto=False,
        )

        resp = self.client.get(reverse("becas:revision_formularios", args=[self.rel_a.pk]))

        marcados = {f.pk for f in resp.context["formularios"] if f.tiene_carga_duplicada_pendiente}
        self.assertEqual(marcados, {original.pk})

    def test_la_marca_no_aparece_si_el_conflicto_ya_se_resolvio(self):
        original = self.casos[0]
        Formulario.objects.create(
            relevamiento=self.rel_a,
            celular="3624999998",
            duplicado_de=original,
            conflicto_duplicado=True,
            conflicto_resuelto=True,
        )

        resp = self.client.get(reverse("becas:revision_formularios", args=[self.rel_a.pk]))

        self.assertEqual([f for f in resp.context["formularios"] if f.tiene_carga_duplicada_pendiente], [])

    def test_la_bandeja_de_personas_pagina_y_respeta_el_alcance(self):
        resp = self.client.get(reverse("becas:revision"))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context["formularios"]), 25)
        # El admin ve los dos segmentos: 61 de rel_a más 1 de rel_b.
        self.assertEqual(resp.context["page_obj"].paginator.count, 62)

    def test_el_coordinador_solo_ve_su_segmento_en_la_bandeja(self):
        self.client.force_login(self.coord_a)

        resp = self.client.get(reverse("becas:revision"))

        self.assertEqual(resp.context["page_obj"].paginator.count, 61)
        self.assertNotIn(self.form_b.pk, {f.pk for f in resp.context["formularios"]})

    def test_la_pagina_llega_ordenada_como_la_bandeja(self):
        """La página se elige con una consulta liviana y se rehidrata después:
        el orden tiene que ser el mismo en las dos."""
        resp = self.client.get(reverse("becas:revision"))

        pks = [f.pk for f in resp.context["formularios"]]
        esperado = sorted(pks, key=lambda pk: (-Formulario.objects.get(pk=pk).creado.timestamp(), -pk))
        self.assertEqual(pks, esperado)

    def test_los_pendientes_son_de_todo_el_relevamiento_aunque_se_filtre_por_estado(self):
        """El total y los pendientes salen de un solo recorrido del relevamiento. Con
        filtro por estado el paginador cuenta lo filtrado y los pendientes no cambian."""
        for caso in self.casos[:3]:
            caso.estado = Formulario.Estado.APROBADO
            caso.save(update_fields=["estado"])

        sin_filtro = self.client.get(reverse("becas:revision_formularios", args=[self.rel_a.pk]))
        con_filtro = self.client.get(
            reverse("becas:revision_formularios", args=[self.rel_a.pk]),
            {"estado": Formulario.Estado.APROBADO},
        )

        self.assertEqual(sin_filtro.context["page_obj"].paginator.count, 61)
        self.assertEqual(sin_filtro.context["pendientes"], 58)
        self.assertEqual(con_filtro.context["page_obj"].paginator.count, 3)
        self.assertEqual(con_filtro.context["pendientes"], 58)

    def test_la_bandeja_de_personas_excluye_los_publicos_sin_la_capacidad(self):
        """El recorte por relevamientos visibles (sin join con la convocatoria) da el
        mismo conjunto que antes: sin ``becas.relevamiento.publico`` los casos del link
        no existen para el usuario, y con la capacidad aparecen."""
        rel_publico = Relevamiento.objects.create(
            convocatoria=self.conv_a,
            tipo=Relevamiento.Tipo.PUBLICO,
            fecha_asignada=date(2026, 6, 1),
        )
        caso_publico = Formulario.objects.create(relevamiento=rel_publico, celular="3624777777")

        resp = self.client.get(reverse("becas:revision"))
        self.assertEqual(resp.context["page_obj"].paginator.count, 62)
        self.assertNotIn(caso_publico.pk, [f.pk for f in resp.context["formularios"]])

        content_type = ContentType.objects.get_for_model(Capacidad)
        permiso, _ = Permission.objects.get_or_create(
            content_type=content_type,
            codename=rbac.codename_de("becas.relevamiento.publico"),
            defaults={"name": "Formulario público"},
        )
        Group.objects.get(name=ROL_ADMIN).permissions.add(permiso)

        resp = self.client.get(reverse("becas:revision"))
        self.assertEqual(resp.context["page_obj"].paginator.count, 63)
        self.assertIn(caso_publico.pk, [f.pk for f in resp.context["formularios"]])

    def test_la_pagina_no_arrastra_los_json_que_la_bandeja_no_muestra(self):
        """La foto del formulario (``definicion``) pesa ~7 KB por caso y ninguna bandeja
        la abre: viaja diferida junto con los otros JSON."""
        resp = self.client.get(reverse("becas:revision"))

        diferidos = resp.context["formularios"][0].get_deferred_fields()
        self.assertTrue({"data", "respuestas", "definicion", "datos_siis"} <= diferidos)


class EnvioSiisAlAprobarTests(_BaseAprobacionTest):
    """Alta del beneficiario en SIIS: se dispara en las dos puertas a APROBADO y
    nunca revierte la aprobación."""

    def setUp(self):
        super().setUp()
        self.programa.siis_programa_datos = {"id": 41, "jurisdiccion_id": 28}
        self.programa.siis_funcion_id = 4
        self.programa.save()
        self.enviar = patch("programas.views.revision.enviar_beneficiario_a_siis").start()
        self.enviar_cupo = patch("programas.views.cupo.enviar_beneficiario_a_siis").start()
        self.addCleanup(patch.stopall)
        for mock in (self.enviar, self.enviar_cupo):
            mock.return_value = EnvioSIIS(
                formulario=self.form_a, estado=EnvioSIIS.Estado.INCOMPLETO, detalles={"loc_actual": "x"}
            )

    def test_aprobar_con_cupo_dispara_el_envio(self):
        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.enviar.assert_called_once()
        self.assertEqual(self.enviar.call_args.args[0].pk, self.form_a.pk)

    def test_aprobar_a_lista_de_espera_no_dispara(self):
        self.seg_a.cupo_maximo = 0
        self.seg_a.save(update_fields=["cupo_maximo"])

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)
        self.enviar.assert_not_called()

    def test_promover_dispara_el_envio(self):
        self.seg_a.cupo_maximo = 0
        self.seg_a.save(update_fields=["cupo_maximo"])
        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))
        lista = ListaEspera.objects.get(formulario=self.form_a)
        self.seg_a.cupo_maximo = 10
        self.seg_a.save(update_fields=["cupo_maximo"])
        self.client.force_login(self.admin)

        self.client.post(reverse("becas:lista_espera_promover", args=[lista.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.enviar_cupo.assert_called_once()

    def test_una_falla_del_envio_no_revierte_la_aprobacion(self):
        self.enviar.side_effect = RuntimeError("boom")

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)


def _catalogo_siis_falso(nombre):
    return {
        "provincias": [{"id": 22, "nombre": "Chaco"}, {"id": 18, "nombre": "Corrientes"}],
        "localidades": [
            {"id": 37, "nombre": "Juan José Castelli", "id_provincia": 22},
            {"id": 51, "nombre": "Goya", "id_provincia": 18},
        ],
        "estados-civiles": [{"id": 1, "nombre": "Soltero/a"}],
        "jurisdicciones": [{"id": 28, "nombre": "Ministerio de Desarrollo Humano"}],
    }[nombre]


def _programas_siis_falsos():
    return [{"id": 79, "nombre": "Ñachec", "estado": "ACTIVO"}]


def _funciones_siis_falsas(id_programa):
    return [{"id": 4, "nombre": "Ñachec Colaboradores nivel 4", "id_programa": id_programa}]


class ReenvioYDatosSiisTests(_BaseAprobacionTest):
    """Reenvío manual del alta y corrección de datos para SIIS desde el caso."""

    def setUp(self):
        super().setUp()
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save(update_fields=["estado"])
        self.enviar = patch("programas.views.revision.enviar_beneficiario_a_siis").start()
        patch("programas.forms.catalogo", side_effect=_catalogo_siis_falso).start()
        patch("programas.forms.catalogo_geografico", side_effect=_catalogo_siis_falso).start()
        patch("programas.forms.listar_programas", side_effect=_programas_siis_falsos).start()
        patch("programas.views.revision.catalogo_geografico", side_effect=_catalogo_siis_falso).start()
        self.addCleanup(patch.stopall)
        self.enviar.return_value = EnvioSIIS(formulario=self.form_a, estado=EnvioSIIS.Estado.ENVIADO, siis_id=26)

    def test_reenviar_requiere_post_y_capacidad(self):
        resp = self.client.get(reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))
        self.assertEqual(resp.status_code, 405)

        self.client.force_login(self.territorial)
        resp = self.client.post(reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(reverse("becas:formulario_detalle", args=[self.form_a.pk]), resp["Location"])
        self.enviar.assert_not_called()

    def test_reenviar_llama_al_servicio(self):
        resp = self.client.post(reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))

        self.assertRedirects(
            resp, reverse("becas:formulario_detalle", args=[self.form_a.pk]), fetch_redirect_response=False
        )
        self.enviar.assert_called_once()

    def test_reenviar_no_aplica_a_casos_no_aprobados(self):
        self.form_a.estado = Formulario.Estado.ENVIADO
        self.form_a.save(update_fields=["estado"])

        self.client.post(reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))

        self.enviar.assert_not_called()

    def test_guardar_datos_siis_con_traza_y_sin_enviar(self):
        resp = self.client.post(
            reverse("becas:formulario_datos_siis", args=[self.form_a.pk]),
            {
                "prov_actual": "22",
                "loc_actual": "37",
                "barrio_actual": "Barrio 108",
                "calle_actual": "Los Alamos",
                "nro_actual": "15",
            },
        )

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.datos_siis["loc_actual"], 37)
        self.assertEqual(self.form_a.datos_siis["nro_actual"], 15)
        self.assertEqual(self.form_a.datos_siis["barrio_actual"], "Barrio 108")
        self.assertNotIn("piso_actual", self.form_a.datos_siis)
        self.assertTrue(self.form_a.trazas.filter(campo__startswith="Datos SIIS").exists())
        self.enviar.assert_not_called()

    def test_datos_siis_valida_barrio_corto_y_localidad_fuera_del_catalogo(self):
        form = DatosSiisForm({"barrio_actual": "Sur", "loc_actual": "999", "prov_actual": "22"})

        self.assertFalse(form.is_valid())
        self.assertIn("barrio_actual", form.errors)
        self.assertIn("loc_actual", form.errors)

    def test_guardar_los_ids_de_la_integracion_desde_el_caso(self):
        """Los tres ids del programa se pueden completar acá cuando el vínculo
        con SIIS no los informa, sin frenar el caso."""
        resp = self.client.post(
            reverse("becas:formulario_datos_siis", args=[self.form_a.pk]),
            {"id_plan_soc": "79", "jurid": "28", "id_fun_x_plan": "4"},
        )

        self.assertEqual(resp.status_code, 302)
        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.datos_siis["id_plan_soc"], 79)
        self.assertEqual(self.form_a.datos_siis["jurid"], 28)
        self.assertEqual(self.form_a.datos_siis["id_fun_x_plan"], 4)
        self.enviar.assert_not_called()

    def test_funciones_json_lista_las_del_programa(self):
        with patch("programas.views.revision.funciones_programa", side_effect=_funciones_siis_falsas):
            resp = self.client.get(reverse("becas:siis_funciones") + "?programa=79")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"funciones": [{"id": 4, "nombre": "Ñachec Colaboradores nivel 4"}]})

    def test_funciones_json_sin_programa_no_consulta_a_siis(self):
        with patch("programas.views.revision.funciones_programa") as funciones:
            resp = self.client.get(reverse("becas:siis_funciones"))

        self.assertEqual(resp.json(), {"funciones": []})
        funciones.assert_not_called()

    def test_localidades_json_filtra_por_provincia(self):
        resp = self.client.get(reverse("becas:siis_localidades") + "?provincia=22")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"localidades": [{"id": 37, "nombre": "Juan José Castelli"}]})


class QuitarCorreccionSiisTests(_BaseAprobacionTest):
    """SIIS-17: una corrección cargada mal no se podía borrar, y dos a la vez se pisaban.

    El formulario descarta lo vacío (`como_datos_siis`), así que el único modo de
    deshacer una corrección equivocada era cargarle otra encima; y el merge
    `{**anteriores, **nuevos}` leía `anteriores` de la instancia traída al
    principio del request, así que de dos guardados simultáneos el segundo
    borraba lo del primero. Un `id_plan_soc` mal corregido viaja a SIIS y SIIS no
    tiene baja: por eso una ficha BAJA tiene este tamaño.
    """

    def setUp(self):
        super().setUp()
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.datos_siis = {"barrio_actual": "Barrio 108", "prov_actual": 22, "loc_actual": 37}
        self.form_a.save(update_fields=["estado", "datos_siis"])
        patch("programas.forms.catalogo", side_effect=_catalogo_siis_falso).start()
        patch("programas.forms.catalogo_geografico", side_effect=_catalogo_siis_falso).start()
        patch("programas.forms.listar_programas", side_effect=_programas_siis_falsos).start()
        patch("programas.views.revision.catalogo_geografico", side_effect=_catalogo_siis_falso).start()
        self.addCleanup(patch.stopall)
        self.url = reverse("becas:formulario_datos_siis", args=[self.form_a.pk])

    def correcciones(self):
        self.form_a.refresh_from_db()
        return self.form_a.datos_siis

    def test_quitar_borra_la_clave_y_deja_traza(self):
        self.client.post(self.url, {"quitar": ["barrio_actual"]})

        self.assertNotIn("barrio_actual", self.correcciones())
        self.assertEqual(self.correcciones()["loc_actual"], 37)
        self.assertTrue(self.form_a.trazas.filter(valor_nuevo="(sin corrección)").exists())

    def test_quitar_dos_de_una_vez(self):
        self.client.post(self.url, {"quitar": ["barrio_actual", "loc_actual"]})

        self.assertEqual(self.correcciones(), {"prov_actual": 22})

    def test_solo_se_puede_quitar_lo_que_esta_corregido(self):
        """El select de quitar se arma con lo que hay guardado: pedir un campo
        que nadie corrigió es un POST armado a mano, y no borra nada."""
        resp = self.client.post(self.url, {"quitar": ["calle_actual"]})

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.correcciones(), {"barrio_actual": "Barrio 108", "prov_actual": 22, "loc_actual": 37})

    def test_quitar_y_completar_el_mismo_campo_a_la_vez_no_se_guarda(self):
        """El modal no es AJAX y la vista redirige con un solo aviso (ALR-8), así
        que el error tiene que salir **ahí**: en el template no hay bloque de
        errores donde pudiera verse, y sin esto el guardado no haría nada sin
        decir por qué."""
        resp = self.client.post(self.url, {"quitar": ["barrio_actual"], "barrio_actual": "Barrio Sur"}, follow=True)

        self.assertEqual(self.correcciones()["barrio_actual"], "Barrio 108")
        mensajes = [str(m) for m in resp.context["messages"]]
        self.assertEqual(len(mensajes), 1, mensajes)
        self.assertIn("Quitar corrección:", mensajes[0])
        self.assertIn("no puede quitarse y completarse", mensajes[0])

    def test_sin_correcciones_guardadas_el_modal_no_ofrece_quitar(self):
        self.form_a.datos_siis = {}
        self.form_a.save(update_fields=["datos_siis"])

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertNotContains(resp, "Quitar corrección")

    def test_el_modal_ofrece_quitar_lo_que_ya_esta_corregido(self):
        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Quitar corrección")
        self.assertContains(resp, 'value="barrio_actual"')

    def test_la_localidad_se_valida_contra_la_provincia_ya_guardada(self):
        """Guardar solo la localidad no manda la provincia en el POST, y sin
        provincia la validación cruzada no corría: entraba una localidad de otra
        provincia y SIIS la aceptaba igual, con el domicilio equivocado."""
        resp = self.client.post(self.url, {"loc_actual": "51"})

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.correcciones()["loc_actual"], 37)

    def test_si_se_quita_la_provincia_la_localidad_nueva_no_se_valida_contra_ella(self):
        resp = self.client.post(self.url, {"quitar": ["prov_actual"], "loc_actual": "51"})

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.correcciones(), {"barrio_actual": "Barrio 108", "loc_actual": 51})

    def test_lo_que_guardo_otro_en_el_medio_no_se_pierde(self):
        """El merge se hacía con la foto del principio del request. Dos
        coordinadores en el mismo caso: el segundo en confirmar borraba la
        corrección del primero sin que quedara rastro."""

        def guardar_en_el_medio(form):
            Formulario.objects.filter(pk=self.form_a.pk).update(
                datos_siis={**self.form_a.datos_siis, "calle_actual": "Los Álamos"}
            )
            return {"nro_actual": 15}

        with patch.object(DatosSiisForm, "como_datos_siis", guardar_en_el_medio):
            self.client.post(self.url, {"nro_actual": "15"})

        self.assertEqual(self.correcciones()["calle_actual"], "Los Álamos")
        self.assertEqual(self.correcciones()["nro_actual"], 15)

    def test_sin_la_capacidad_no_se_quita_nada(self):
        self.client.force_login(self.territorial)

        self.client.post(self.url, {"quitar": ["barrio_actual"]})

        self.assertEqual(self.correcciones()["barrio_actual"], "Barrio 108")

    def test_anonimo_no_llega_a_la_vista(self):
        self.client.logout()

        resp = self.client.post(self.url, {"quitar": ["barrio_actual"]})

        self.assertEqual(resp.status_code, 302)
        self.assertIn("next=", resp["Location"])
        self.assertEqual(self.correcciones()["barrio_actual"], "Barrio 108")


class UiEnvioSiisTests(_BaseAprobacionTest):
    """La sección "Envío a SIIS" del detalle: solo en casos aprobados, con el
    desenlace del último intento, el detalle por campo y las acciones."""

    def setUp(self):
        super().setUp()
        patch("programas.forms.catalogo", side_effect=_catalogo_siis_falso).start()
        patch("programas.forms.catalogo_geografico", side_effect=_catalogo_siis_falso).start()
        patch("programas.forms.listar_programas", side_effect=_programas_siis_falsos).start()
        self.addCleanup(patch.stopall)

    def _aprobar(self):
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save(update_fields=["estado"])

    def test_la_seccion_no_aparece_en_casos_no_aprobados(self):
        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertNotContains(resp, "Envío a SIIS")

    def test_sin_intentos_invita_a_informar(self):
        self._aprobar()

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Envío a SIIS")
        self.assertContains(resp, "todavía no fue informado a SIIS")
        self.assertContains(resp, reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))

    def test_muestra_estado_detalles_y_acciones(self):
        self._aprobar()
        EnvioSIIS.objects.create(
            formulario=self.form_a,
            estado=EnvioSIIS.Estado.INCOMPLETO,
            documento=self.ciudadano.dni,
            detalles={"loc_actual": "La localidad no coincide con el catálogo de SIIS: elegila de la lista."},
        )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Datos incompletos")
        self.assertContains(resp, "elegila de la lista")
        self.assertContains(resp, reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))
        self.assertContains(resp, reverse("becas:formulario_datos_siis", args=[self.form_a.pk]))

    def test_el_rechazo_de_siis_lista_los_mensajes_por_campo(self):
        self._aprobar()
        EnvioSIIS.objects.create(
            formulario=self.form_a,
            estado=EnvioSIIS.Estado.RECHAZADO,
            documento=self.ciudadano.dni,
            codigo_error="DATOS_INVALIDOS",
            detalles={"barrio_actual": ["El campo barrio_actual debe contener al menos 4 caracteres."]},
        )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Rechazado por SIIS")
        self.assertContains(resp, "al menos 4 caracteres")

    def test_lo_que_frena_datanach_no_se_muestra_como_rechazo_de_siis(self):
        """El control local corta antes de la red: atribuírselo a SIIS manda a reclamar a quien no lo vio."""
        self._aprobar()
        for codigo in sorted(EnvioSIIS.CODIGOS_SIN_LLAMAR_A_SIIS):
            with self.subTest(codigo=codigo):
                EnvioSIIS.objects.create(
                    formulario=self.form_a,
                    estado=EnvioSIIS.Estado.RECHAZADO,
                    documento=self.ciudadano.dni,
                    codigo_error=codigo,
                    detalles={"_": ["Motivo del control local."]},
                )

                resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

                self.assertContains(resp, "No informado")
                self.assertContains(resp, "Por qué no se informó:")
                self.assertContains(resp, "Motivo del control local.")
                self.assertNotContains(resp, "Rechazado por SIIS")
                self.assertNotContains(resp, "SIIS señaló:")
                self.assertEqual(resp.context["detalles_envio_siis"], [("", "Motivo del control local.")])

    def test_los_codigos_sin_llamar_son_los_que_escribe_el_servicio(self):
        from programas.services import marca_de_oficio, siis_envio

        self.assertIn(siis_envio.CODIGO_EXCLUIDO, EnvioSIIS.CODIGOS_SIN_LLAMAR_A_SIIS)
        self.assertIn(marca_de_oficio.CODIGO_ERROR, EnvioSIIS.CODIGOS_SIN_LLAMAR_A_SIIS)

    def test_un_caso_sin_legajo_muestra_nombre_y_dni(self):
        self.form_a.ciudadano = None
        self.form_a.datos_identificacion = {"dni": "30999111", "nombre": "Inés", "apellido": "Primera"}
        self.form_a.save()

        detalle = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(detalle, "Inés Primera · DNI 30999111")

    def test_enviado_muestra_el_id_y_oculta_las_acciones(self):
        self._aprobar()
        EnvioSIIS.objects.create(
            formulario=self.form_a,
            estado=EnvioSIIS.Estado.ENVIADO,
            documento=self.ciudadano.dni,
            siis_id=26,
        )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "ID SIIS")
        self.assertContains(resp, "#26")
        self.assertNotContains(resp, reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))

    def _coordinador_solo_lectura(self):
        """Mismo alcance que ``coord_a`` pero sin ``becas.revision.editar``."""
        base = Group.objects.get(name=ROL_COORDINADOR)
        grupo = Group.objects.create(name="Coordinador solo lectura")
        grupo.permissions.set(base.permissions.exclude(codename="becas_revision_editar"))
        meta = base.meta
        RolMeta.objects.create(grupo=grupo, categoria=meta.categoria, programa=meta.programa, activo=True)
        lector = User.objects.create_user("lector_a", password="x")
        lector.groups.add(grupo)
        AsignacionCoordinador.objects.create(segmento=self.seg_a, coordinador=lector)
        return lector

    def test_sin_capacidad_de_editar_se_ve_el_estado_pero_no_las_acciones(self):
        self._aprobar()
        EnvioSIIS.objects.create(
            formulario=self.form_a,
            estado=EnvioSIIS.Estado.ERROR,
            documento=self.ciudadano.dni,
            codigo_error="ERROR_BD_LEGACY",
        )
        self.client.force_login(self._coordinador_solo_lectura())

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Error técnico")
        self.assertNotContains(resp, reverse("becas:formulario_enviar_siis", args=[self.form_a.pk]))

    def test_el_historial_aparece_con_mas_de_un_intento(self):
        self._aprobar()
        for codigo in ("ERROR_BD_LEGACY", "ERROR_INTERNO"):
            EnvioSIIS.objects.create(
                formulario=self.form_a, estado=EnvioSIIS.Estado.ERROR, documento=self.ciudadano.dni, codigo_error=codigo
            )

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertContains(resp, "Historial de envíos (2)")
        self.assertContains(resp, "ERROR_BD_LEGACY")


class ContextoDetalleTests(_BaseRevisionTest):
    """RED-54: el contexto del detalle de revisión, fijado clave por clave.

    ``formulario_detalle`` son 155 líneas y ~36 claves que consume un template de
    1.079. Las Olas 1, 2, 3 y 5 tocan esta vista (SIIS-01, SEC-21, BEC-09,
    FE-07): una clave que deje de ponerse se renderiza como cadena vacía y la
    sección desaparece de la pantalla **sin 500 y sin ningún test en rojo**.

    La comparación es por igualdad en los dos sentidos a propósito: si alguien
    agrega una clave tiene que anotarla acá, y si alguien saca una, este test lo
    dice. Las del entorno (builtins y context processors) van aparte para que el
    diff muestre de qué lado está el cambio.
    """

    CLAVES_DE_LA_VISTA = frozenset(
        {
            "advertencia_aprobacion",
            "sexo_display",
            # Análisis #1509: convocatoria informativa, sin acciones de resolución.
            "es_informativo",
            # G1-14: el panel «Aviso al ciudadano». ``resultado_aviso`` vacío
            # significa «el caso no está resuelto» y el panel no se dibuja.
            "aviso_por_correo_activo",
            "bloques",
            "conflicto_pendiente",
            "convocatoria_tiene_padron",
            "datos_siis_form",
            "detalle_siis",
            "detalles_envio_siis",
            "envio_siis",
            # Cambio 127 (SIIS-01): el envío que **ocupa** el caso, que no siempre
            # es el último (``envio_siis``). Es el que decide si la pantalla ofrece
            # reenviar: con uno vigente el servicio no llamaría a SIIS igual.
            "envio_siis_activo",
            "form",
            "formulario",
            "formulario_comparacion",
            "forzar_identidad_form",
            "genero_form",
            "globales_list",
            "gran_base_activa",
            "historial_envios_sis",
            "historial_validaciones_sis",
            "mapa",
            "migas_origen",
            "mostrar_apoderado",
            "motivo_bloqueo_aprobacion",
            "next_qs",
            # G1-05: lo que el servidor observó al recibir la carga de la app,
            # ya armado en una sola cadena para la alerta inline.
            "observaciones_carga",
            "posicion_espera",
            # Cambio 336: la puerta del POST (``revision.editar``) para contacto y
            # duplicado; quien solo tiene ``revision.ver`` ve el caso sin esos formularios.
            "puede_editar_caso",
            "puede_enviar_siis",
            "puede_reenviar_aviso",
            "puede_revalidar_renaper",
            "sexo_protegido",
            "tiene_dni",
            "puede_validar_siis",
            "puede_ver_cupo",
            "relevamiento",
            "requisitos_segmento",
            "requisitos_subsegmento",
            # Falso solo si el programa del caso no valida con SIIS: sin tarjetas de SIIS.
            "siis_aplica",
            "resultado_aviso",
            "tiene_conflicto_duplicado_pendiente",
            "titulo_caso",
            "trazas",
            "importacion",
            "puede_editar_respuestas",
            "ultimo_aviso",
            "validacion_sis",
            # #347 (E7): la versión vigente del diseño, para avisar solo cuando
            # la foto del caso es de otra versión.
            "version_vigente",
            "volver_label",
            "volver_url",
        }
    )

    #: Builtins del engine y context processors de ``config/settings.py``.
    CLAVES_DEL_ENTORNO = frozenset(
        {
            "DEFAULT_MESSAGE_LEVELS",
            "False",
            "None",
            "True",
            "csrf_token",
            "gtm_container_id",
            "messages",
            "perms",
            "puede_alertas_sensibles",
            # `puede_conversaciones` salió con el apagado de la app (G1-01 fase 2):
            # lo publicaba el mismo context processor, que además se mudó a `core`
            # (RED-13). El resto de este bloque es lo que presta el shell.
            "request",
            "session_idle_timeout_minutes",
            "session_idle_warning_seconds",
            "user",
            "user_groups_list",
            "user_is_superuser",
            "user_primary_group",
            "websockets_enabled",
        }
    )

    def setUp(self):
        super().setUp()
        self.ciudadano = Ciudadano.objects.create(
            dni="30123456", nombre="Ana", apellido="Gomez", fecha_nacimiento=date(1998, 4, 2), genero="F"
        )
        self.form_a.ciudadano = self.ciudadano
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.gps_lat = -27.451
        self.form_a.gps_lng = -58.986
        self.form_a.save(update_fields=["ciudadano", "estado", "gps_lat", "gps_lng"])
        self.client.force_login(self.admin)

    def _caso_completo(self):
        """Adjunto, respuesta, una validación y un envío fallido: el caso rico."""
        pregunta = PreguntaGlobal.objects.create(texto="Foto DNI", tipo=TipoCampo.ARCHIVO, orden=1)
        AdjuntoFormulario.objects.create(
            formulario=self.form_a,
            pregunta_global=pregunta,
            archivo=SimpleUploadedFile("dni.jpg", b"imagen", content_type="image/jpeg"),
        )
        texto = PreguntaGlobal.objects.create(texto="Ocupación", tipo=TipoCampo.STRING, orden=2)
        self.form_a.data = {"globales": {str(texto.pk): "Estudiante"}, "requisitos": {}}
        self.form_a.save(update_fields=["data"])
        ValidacionSIS.objects.create(formulario=self.form_a, estado=ValidacionSIS.Estado.OK, solicitado_por=self.admin)
        EnvioSIIS.objects.create(
            formulario=self.form_a,
            estado=EnvioSIIS.Estado.RECHAZADO,
            documento=self.ciudadano.dni,
            codigo_error="DATOS_INVALIDOS",
            detalles={"barrio_actual": ["El campo barrio_actual debe contener al menos 4 caracteres."]},
            solicitado_por=self.admin,
        )
        TracaFormulario.objects.create(
            formulario=self.form_a, editado_por=self.admin, campo="Celular", valor_anterior="1", valor_nuevo="2"
        )

    def _claves(self, response):
        # ``response.context`` es la lista de contextos de todos los templates
        # renderizados (incluye los locales de cada ``include``); el de la vista
        # es el primero.
        return set(response.context[0].flatten())

    def test_claves_del_contexto_del_detalle(self):
        self._caso_completo()

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 200)
        claves = self._claves(resp)
        self.assertEqual(claves - self.CLAVES_DEL_ENTORNO, set(self.CLAVES_DE_LA_VISTA))
        self.assertEqual(claves - self.CLAVES_DE_LA_VISTA, set(self.CLAVES_DEL_ENTORNO))
        # Las que la pantalla usa para decidir si una sección existe: sin ellas
        # la sección desaparece en silencio.
        self.assertEqual(resp.context["validacion_sis"].estado, ValidacionSIS.Estado.OK)
        self.assertEqual(resp.context["envio_siis"].codigo_error, "DATOS_INVALIDOS")
        self.assertEqual(len(resp.context["historial_envios_sis"]), 1)
        self.assertEqual(resp.context["detalles_envio_siis"][0][0], "barrio_actual")
        self.assertEqual(len(resp.context["trazas"]), 1)
        self.assertIn("puntos", resp.context["mapa"])
        self.assertTrue(resp.context["puede_enviar_siis"])
        self.assertTrue(resp.context["mostrar_apoderado"])
        self.assertEqual(resp.context["titulo_caso"], "Caso " + str(self.form_a.numero))

    def test_detalle_de_caso_minimo_no_rompe(self):
        """El otro extremo: sin ciudadano, sin GPS, sin adjuntos y sin SIIS."""
        self.form_a.ciudadano = None
        self.form_a.estado = Formulario.Estado.ENVIADO
        self.form_a.gps_lat = None
        self.form_a.gps_lng = None
        self.form_a.data = {}
        self.form_a.save()

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._claves(resp) - self.CLAVES_DEL_ENTORNO, set(self.CLAVES_DE_LA_VISTA))
        self.assertIsNone(resp.context["mapa"])
        self.assertIsNone(resp.context["validacion_sis"])
        self.assertIsNone(resp.context["envio_siis"])
        self.assertIsNone(resp.context["datos_siis_form"])
        self.assertEqual(resp.context["historial_envios_sis"], [])
        self.assertEqual(resp.context["detalles_envio_siis"], [])
        self.assertIsNone(resp.context["posicion_espera"])
        self.assertFalse(resp.context["tiene_conflicto_duplicado_pendiente"])

    def test_un_caso_en_espera_informa_la_posicion_y_el_acceso_a_cupo(self):
        self.form_a.estado = Formulario.Estado.ENVIADO
        self.form_a.save(update_fields=["estado"])
        ListaEspera.objects.create(formulario=self.form_a, segmento=self.seg_a, posicion=3)

        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

        self.assertEqual(resp.context["posicion_espera"], 3)
        self.assertTrue(resp.context["puede_ver_cupo"])


class ConsultasDetalleTests(_BaseRevisionTest):
    """RED-54: el número de consultas del detalle, clavado en el de hoy.

    ``assertNumQueries`` es **igualdad**, no un techo: el test se pone rojo en
    los dos sentidos y eso es a propósito. Si sube, alguien agregó una consulta
    por fila o perdió un ``select_related`` en la pantalla más cara de Becas (la
    que dio 500 por timeout contra la base de ECOM). Si baja, alguien la
    optimizó y tiene que bajar el número **en el mismo commit**, que es lo que
    deja el ratchet por escrito: el número solo puede ir para abajo a mano.
    """

    #: Medido hoy sobre el caso aprobado con una validación y un envío.
    CONSULTAS = 15

    def setUp(self):
        super().setUp()
        self.ciudadano = Ciudadano.objects.create(
            dni="30123457", nombre="Ana", apellido="Gomez", fecha_nacimiento=date(1998, 4, 2), genero="F"
        )
        self.form_a.ciudadano = self.ciudadano
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save(update_fields=["ciudadano", "estado"])
        self.client.force_login(self.admin)
        ValidacionSIS.objects.create(formulario=self.form_a, estado=ValidacionSIS.Estado.OK)
        EnvioSIIS.objects.create(formulario=self.form_a, estado=EnvioSIIS.Estado.ERROR, documento=self.ciudadano.dni)

    def test_presupuesto_de_consultas(self):
        url = reverse("becas:formulario_detalle", args=[self.form_a.pk])
        self.client.get(url)  # calienta las cachés por proceso (capacidades, programa)
        with self.assertNumQueries(self.CONSULTAS):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_mas_intentos_de_siis_no_agregan_consultas(self):
        """Lo que caza un N+1: el historial tiene que viajar en una consulta."""
        url = reverse("becas:formulario_detalle", args=[self.form_a.pk])
        self.client.get(url)
        with self.assertNumQueries(self.CONSULTAS):
            self.client.get(url)
        for _ in range(5):
            EnvioSIIS.objects.create(
                formulario=self.form_a, estado=EnvioSIIS.Estado.ERROR, documento=self.ciudadano.dni
            )
            ValidacionSIS.objects.create(formulario=self.form_a, estado=ValidacionSIS.Estado.ERROR)
        with self.assertNumQueries(self.CONSULTAS):
            self.assertEqual(self.client.get(url).status_code, 200)


class PantallaEnvioSiisTests(_BaseRevisionTest):
    """SIIS-01 y BEC-14 en la pantalla: no se ofrece lo que el servicio no haría."""

    def setUp(self):
        super().setUp()
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save(update_fields=["estado"])
        self.client.force_login(self.admin)
        self.url = reverse("becas:formulario_detalle", args=[self.form_a.pk])

    def _detalle(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_sin_envio_se_ofrece_informar(self):
        respuesta = self._detalle()
        self.assertIsNone(respuesta.context["envio_siis_activo"])
        self.assertContains(respuesta, "Informar a SIIS")
        # El guard de un solo envío viaja en el form, no en el botón.
        self.assertContains(respuesta, "data-un-solo-envio")

    def test_con_un_envio_en_vuelo_no_se_ofrece_reenviar(self):
        EnvioSIIS.objects.create(formulario=self.form_a, estado=EnvioSIIS.Estado.EN_PROCESO, documento="1")
        respuesta = self._detalle()
        self.assertIsNotNone(respuesta.context["envio_siis_activo"])
        self.assertNotContains(respuesta, "Reenviar a SIIS")
        self.assertContains(respuesta, "El alta se está informando a SIIS")

    def test_con_un_resultado_incierto_se_explica_por_que_no_se_reenvia(self):
        envio = EnvioSIIS.objects.create(formulario=self.form_a, estado=EnvioSIIS.Estado.INCIERTO, documento="1")
        respuesta = self._detalle()
        self.assertEqual(respuesta.context["envio_siis_activo"], envio)
        self.assertNotContains(respuesta, "Reenviar a SIIS")
        self.assertContains(respuesta, "No sabemos si SIIS registró el alta")

    def test_con_un_error_tecnico_si_se_ofrece_reenviar(self):
        """El contraste: cuando consta que no llegó, la pantalla deja reintentar."""
        EnvioSIIS.objects.create(formulario=self.form_a, estado=EnvioSIIS.Estado.ERROR, documento="1")
        respuesta = self._detalle()
        self.assertIsNone(respuesta.context["envio_siis_activo"])
        self.assertContains(respuesta, "Reenviar a SIIS")

    def test_un_envio_incompleto_mas_nuevo_no_tapa_al_vigente(self):
        """``envio_siis`` es el último; el que ocupa el caso puede ser otro."""
        vigente = EnvioSIIS.objects.create(formulario=self.form_a, estado=EnvioSIIS.Estado.ENVIADO, documento="1")
        ultimo = EnvioSIIS.objects.create(formulario=self.form_a, estado=EnvioSIIS.Estado.INCOMPLETO, documento="1")
        respuesta = self._detalle()
        self.assertEqual(respuesta.context["envio_siis"], ultimo)
        self.assertEqual(respuesta.context["envio_siis_activo"], vigente)
        self.assertNotContains(respuesta, "Reenviar a SIIS")

    def test_el_segundo_post_de_aprobar_no_consulta_a_siis(self):
        """BEC-14: el doble clic llegaba dos veces y las dos consultaban SIIS."""
        self.form_a.estado = Formulario.Estado.ENVIADO
        self.form_a.save(update_fields=["estado"])
        url = reverse("becas:formulario_aprobar", args=[self.form_a.pk])
        with (
            patch("programas.views.revision.validar_formulario_en_siis") as validar,
            patch("programas.views.revision.aprobar_o_poner_en_espera", return_value="aprobado"),
            patch("programas.views.revision.enviar_beneficiario_a_siis"),
            patch("programas.views.revision.enviar_aviso_resolucion"),
        ):
            validar.return_value = ValidacionSIS(estado=ValidacionSIS.Estado.OK)
            self.client.post(url)
            self.assertEqual(validar.call_count, 1)
            # El segundo clic llega con el caso ya aprobado por el primero.
            Formulario.objects.filter(pk=self.form_a.pk).update(estado=Formulario.Estado.APROBADO)
            self.client.post(url)
            self.assertEqual(validar.call_count, 1)


class MapaDelCasoTests(_BaseRevisionTest):
    """SEC-33 · El mapa del caso no se carga solo.

    Abrir un caso con GPS mandaba las coordenadas exactas del domicilio de la
    persona a OpenStreetMap —con la IP del backoffice y el `Referer` de la
    pantalla— en **cada** apertura, la mirara alguien o no. Ahora el mapa es la pieza
    Mapa con capas a pedido (Cambio 493, fase 4): lo pide quien lo necesita con «Ver mapa»,
    y a Google le llega el origen del sitio, nunca la ruta del caso.
    """

    def setUp(self):
        super().setUp()
        self.form_a.gps_lat = Decimal("-27.451000")
        self.form_a.gps_lng = Decimal("-58.986800")
        self.form_a.save(update_fields=["gps_lat", "gps_lng"])
        self.client.force_login(self.admin)

    def _detalle(self):
        return self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))

    @override_settings(GOOGLE_MAPS_API_KEY="AIza-prueba")
    def test_abrir_el_caso_no_pide_nada_a_google(self):
        html = self._detalle().content.decode()

        # La pieza va a pedido: el script de Google lo pide nodo-mapa.js recién con «Ver mapa».
        self.assertIn('data-mapa-capas="toma"', html)
        self.assertIn("data-a-pedido", html)
        self.assertIn("data-mapa-ver", html)
        self.assertNotIn("maps.googleapis.com", html)
        self.assertNotIn("<iframe", html)

    @override_settings(GOOGLE_MAPS_API_KEY="AIza-prueba")
    def test_el_punto_es_solo_el_lugar_de_la_toma(self):
        html = self._detalle().content.decode()
        inicio = html.index('id="mapa-capas-toma-puntos"')
        puntos = json.loads(html[html.index(">", inicio) + 1 : html.index("</script>", inicio)])

        self.assertEqual(
            puntos,
            [
                {
                    "id": "toma",
                    "capa": "toma",
                    "lat": -27.451,
                    "lng": -58.9868,
                    "etiqueta": "Lugar de la toma",
                    "icono": "fa-location-dot",
                    "tono": "brand",
                    "titulo": "Lugar de la toma",
                }
            ],
        )

    @override_settings(GOOGLE_MAPS_API_KEY="")
    def test_sin_key_queda_el_enlace_externo(self):
        html = self._detalle().content.decode()

        self.assertIn("El mapa no está disponible en este ambiente", html)
        self.assertIn("https://www.google.com/maps/search/?api=1&amp;query=-27.451000,-58.986800", html)

    def test_un_caso_sin_gps_sigue_diciendo_que_no_hay(self):
        self.form_a.gps_lat = None
        self.form_a.gps_lng = None
        self.form_a.save(update_fields=["gps_lat", "gps_lng"])

        self.assertContains(self._detalle(), "no tiene coordenadas GPS")


class ProgramaSinSiisTests(_BaseAprobacionTest):
    """Un programa que no valida con SIIS: los casos se revisan sin la consulta de
    compatibilidad ni el alta. Un segmento sin programa (dato histórico) no es lo mismo
    y sigue bloqueando (``AprobarRechazarTests``)."""

    def setUp(self):
        super().setUp()
        self.programa.siis_programa_id = None
        self.programa.siis_programa_datos = {}
        self.programa.siis_programa_estado = ""
        self.programa.save()
        self.validacion.delete()
        self.enviar = patch("programas.views.revision.enviar_beneficiario_a_siis").start()
        self.enviar_cupo = patch("programas.views.cupo.enviar_beneficiario_a_siis").start()
        self.addCleanup(patch.stopall)

    def _traza_siis(self):
        return TracaFormulario.objects.filter(formulario=self.form_a, campo__icontains="SIIS")

    def test_se_aprueba_sin_consultar_ni_informar_a_siis(self):
        resp = self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]), follow=True)

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.validar_compatibilidad.assert_not_called()
        self.enviar.assert_not_called()
        self.assertFalse(self.form_a.validaciones_sis.exists())
        self.assertFalse(self.form_a.envios_sis.exists())
        textos = " ".join(str(m) for m in resp.context["messages"])
        self.assertIn("Caso aprobado.", textos)
        self.assertNotIn("SIIS", textos)

    def test_el_motivo_de_bloqueo_no_pide_la_consulta(self):
        from programas.services.cupo import advertencia_aprobacion, motivo_bloqueo_aprobacion

        self.assertIsNone(motivo_bloqueo_aprobacion(self.form_a))
        self.assertIsNone(advertencia_aprobacion(self.form_a))

    def test_se_rechaza_sin_traza_ni_avisos_de_siis(self):
        resp = self.client.post(
            reverse("becas:formulario_rechazar", args=[self.form_a.pk]), {"motivo": "No cumple"}, follow=True
        )

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.RECHAZADO)
        self.validar_compatibilidad.assert_not_called()
        self.assertFalse(self._traza_siis().exists())
        self.assertFalse(self.form_a.validaciones_sis.exists())
        textos = " ".join(str(m) for m in resp.context["messages"])
        self.assertNotIn("SIIS", textos)

    def test_los_endpoints_de_siis_rechazan_la_operacion(self):
        self.form_a.estado = Formulario.Estado.APROBADO
        self.form_a.save(update_fields=["estado"])
        for nombre in ("formulario_validar_sis", "formulario_enviar_siis", "formulario_datos_siis"):
            with self.subTest(nombre):
                resp = self.client.post(reverse(f"becas:{nombre}", args=[self.form_a.pk]), follow=True)
                self.assertEqual(resp.status_code, 200)
                textos = [str(m) for m in resp.context["messages"]]
                self.assertIn("Este programa no valida con SIIS.", textos)
        self.validar_compatibilidad.assert_not_called()
        self.enviar.assert_not_called()
        self.assertFalse(self.form_a.validaciones_sis.exists())
        self.assertFalse(self.form_a.envios_sis.exists())

    def test_el_detalle_no_muestra_las_tarjetas_de_siis(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context["siis_aplica"])
        self.assertContains(resp, "Aprobar")
        self.assertNotContains(resp, "Resultado SIIS")
        self.assertNotContains(resp, "Alta en SIIS")
        self.assertNotContains(resp, "#None")

    def test_el_detalle_de_un_programa_con_siis_si_aplica(self):
        self.programa.siis_programa_id = 41
        self.programa.save()
        resp = self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))
        self.assertTrue(resp.context["siis_aplica"])

    def test_el_detalle_sin_siis_no_lee_validaciones_ni_envios(self):
        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as consultas:
            self.client.get(reverse("becas:formulario_detalle", args=[self.form_a.pk]))
        tablas = " ".join(q["sql"] for q in consultas.captured_queries)
        self.assertNotIn("programas_validacionsis", tablas)
        self.assertNotIn("programas_enviosiis", tablas)

    def test_promover_desde_la_lista_de_espera_no_informa_a_siis(self):
        self.seg_a.cupo_maximo = 0
        self.seg_a.save(update_fields=["cupo_maximo"])
        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))
        lista = ListaEspera.objects.get(formulario=self.form_a)
        self.seg_a.cupo_maximo = 10
        self.seg_a.save(update_fields=["cupo_maximo"])
        self.client.force_login(self.admin)

        self.client.post(reverse("becas:lista_espera_promover", args=[lista.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.APROBADO)
        self.enviar_cupo.assert_not_called()
        self.validar_compatibilidad.assert_not_called()

    def test_un_segmento_sin_programa_sigue_bloqueando(self):
        self.seg_a.programa = None
        self.seg_a.save(update_fields=["programa"])

        self.client.post(reverse("becas:formulario_aprobar", args=[self.form_a.pk]))

        self.form_a.refresh_from_db()
        self.assertEqual(self.form_a.estado, Formulario.Estado.ENVIADO)
