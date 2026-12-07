"""Dashboard del programa Becas (análisis #366): servicio, respuestas, endpoint y exportación."""

import csv
from datetime import date, datetime, time, timedelta
from io import BytesIO, StringIO
from unittest import mock

from django.apps import apps
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from core import rbac
from legajos.models import Ciudadano
from programas.forms_reportes import DashboardBecasFiltroForm
from programas.management.commands.seed_becas import ROL_ADMIN, ROL_COORDINADOR_REGIONAL, ROL_TERRITORIAL
from programas.models import (
    AsignacionCoordinador,
    Convocatoria,
    Formulario,
    ListaEspera,
    PreguntaGlobal,
    ProgramaSiis,
    Relevamiento,
    RequisitoNativo,
    Segmento,
    Subsegmento,
    TipoCampo,
    ValidacionSIS,
)
from programas.services import dashboard_becas as svc
from programas.services.autorizacion import programa_becas
from users.models import Capacidad, RolMeta

HOY = date(2026, 9, 5)
VENTANA = svc.Filtros(desde=HOY - timedelta(days=89), hasta=HOY)  # «últimos 90 días»


class DashboardBecasBase(TestCase):
    def setUp(self):
        # Los fixtures cuelgan de HOY (fecha fija) y el form del tablero resuelve «últimos N días»
        # y «hasta no posterior a hoy» con ``timezone.localdate()``. Sin anclarlo, los casos de
        # HOY-1 salen de la ventana de 90 días a partir del 3-dic-2026 (Cambio 630).
        patch_hoy = mock.patch("django.utils.timezone.localdate", return_value=HOY)
        patch_hoy.start()
        self.addCleanup(patch_hoy.stop)
        cache.clear()
        call_command("seed_becas", stdout=StringIO())
        self.programa = ProgramaSiis.objects.create(
            nombre="Incentivo Juventud", siis_programa_id=901, siis_programa_estado=ProgramaSiis.EstadoSiis.ACTIVO
        )
        self.otro_programa = ProgramaSiis.objects.create(
            nombre="Otro programa", siis_programa_id=902, siis_programa_estado=ProgramaSiis.EstadoSiis.ACTIVO
        )
        self.segmento = Segmento.objects.create(programa=self.programa, nombre="Secundario", cupo_maximo=300)
        self.segmento_b = Segmento.objects.create(programa=self.programa, nombre="Chaco Olímpico", cupo_maximo=50)
        self.segmento_otro = Segmento.objects.create(
            programa=self.otro_programa, nombre="Ajeno al programa", cupo_maximo=10
        )

        # Estos tests miden el tablero **con** el canal del link público (embudo por
        # canal, filtro de canal, distribuciones que suman casos públicos). Desde SEC-22
        # (Ola 2 PR 5) eso exige RN-P13, que el seed no tilda (opt-in, OPS-06): se la
        # dan acá a los dos roles que leen el tablero. Sin la capacidad, el recorte lo
        # prueba `test_relevamiento_publico.RnP13FueraDeLaPantallaTests`.
        publico = Permission.objects.get(
            content_type=ContentType.objects.get_for_model(Capacidad),
            codename=rbac.codename_de("becas.relevamiento.publico"),
        )
        for rol in (ROL_ADMIN, ROL_COORDINADOR_REGIONAL):
            Group.objects.get(name=rol).permissions.add(publico)

        self.admin = self._usuario("admin-dash", ROL_ADMIN)
        self.regional = self._usuario("regional-dash", ROL_COORDINADOR_REGIONAL)
        self.otro_regional = self._usuario("regional-ajeno-dash", ROL_COORDINADOR_REGIONAL)
        self.territorial = self._usuario("territorial-dash", ROL_TERRITORIAL, first_name="Marta", last_name="Gómez")
        self.territorial_b = self._usuario("territorial-b-dash", ROL_TERRITORIAL, first_name="Luis", last_name="Ojeda")

        self.sub_propio = Subsegmento.objects.create(
            segmento=self.segmento, nombre="Resistencia", cupo_maximo=100, referente=self.regional
        )
        self.sub_ajeno = Subsegmento.objects.create(
            segmento=self.segmento, nombre="Interior", cupo_maximo=150, referente=self.otro_regional
        )
        self.conv_propia = self._convocatoria("Secundario Resistencia 2026", self.segmento, self.sub_propio)
        self.conv_ajena = self._convocatoria("Secundario Interior 2026", self.segmento, self.sub_ajeno)
        self.conv_b = self._convocatoria(
            "Chaco Olímpico 2026", self.segmento_b, activo=False, cerrada_automaticamente=True
        )
        self.conv_otro = self._convocatoria("Convocatoria de otro programa", self.segmento_otro)

        self.rel_propio = self._relevamiento(self.conv_propia, self.territorial, Relevamiento.Estado.TERMINADO)
        self.rel_publico = self._relevamiento(self.conv_propia, None, Relevamiento.Estado.EN_CURSO, publico=True)
        self.rel_ajeno = self._relevamiento(self.conv_ajena, self.territorial_b, Relevamiento.Estado.EN_REVISION)
        self.rel_b = self._relevamiento(self.conv_b, self.territorial_b, Relevamiento.Estado.ASIGNADO)
        self.rel_otro = self._relevamiento(self.conv_otro, self.territorial, Relevamiento.Estado.TERMINADO)

        self.q_laboral = PreguntaGlobal.objects.create(
            texto="Situación laboral",
            tipo=TipoCampo.SELECTOR,
            opciones=["Trabaja", "Estudia", "Busca trabajo"],
            orden=1,
        )
        self.q_transporte = PreguntaGlobal.objects.create(
            texto="¿Cómo llegás?", tipo=TipoCampo.SELECTOR_MULTIPLE, opciones=["Colectivo", "A pie", "Moto"], orden=2
        )
        PreguntaGlobal.objects.create(texto="Observaciones", tipo=TipoCampo.STRING, orden=3)
        PreguntaGlobal.objects.create(texto="Inactiva", tipo=TipoCampo.SELECTOR, opciones=["A", "B"], activo=False)
        self.r_cursa = RequisitoNativo.objects.create(
            programa=self.programa, texto="¿Cursás actualmente?", tipo=TipoCampo.SELECTOR, opciones=["Sí", "No"]
        )
        RequisitoNativo.objects.create(
            programa=self.otro_programa, texto="Requisito ajeno", tipo=TipoCampo.SELECTOR, opciones=["X"]
        )

    # --- helpers -----------------------------------------------------------
    def _usuario(self, username, rol, **extra):
        usuario = User.objects.create_user(username, password="x", **extra)
        usuario.groups.add(Group.objects.get(name=rol))
        return usuario

    def _convocatoria(self, nombre, segmento, subsegmento=None, **extra):
        valores = {
            "nombre": nombre,
            "segmento": segmento,
            "subsegmento": subsegmento,
            "fecha_inicio": date(2026, 3, 1),
            "fecha_fin": date(2026, 11, 30),
        }
        valores.update(extra)
        return Convocatoria.objects.create(**valores)

    def _relevamiento(self, convocatoria, territorial, estado, publico=False):
        return Relevamiento.objects.create(
            convocatoria=convocatoria,
            tipo=Relevamiento.Tipo.PUBLICO if publico else Relevamiento.Tipo.TERRITORIAL,
            territorial=territorial,
            fecha_asignada=date(2026, 6, 1),
            fecha_hasta=date(2026, 11, 30),
            zona="" if publico else "Zona",
            estado=estado,
        )

    def _formulario(self, relevamiento, estado=Formulario.Estado.ENVIADO, creado=None, **extra):
        valores = {
            "relevamiento": relevamiento,
            "celular": "3624000000",
            "email_contacto": "dash@example.com",
            "estado": estado,
            "datos_identificacion": {"dni": str(40000000 + Formulario.objects.count()), "nombre": "P", "apellido": "P"},
        }
        valores.update(extra)
        formulario = Formulario.objects.create(**valores)
        if creado is not None:
            momento = timezone.make_aware(datetime.combine(creado, time(12, 0)), timezone.get_current_timezone())
            Formulario.objects.filter(pk=formulario.pk).update(creado=momento)
            formulario.refresh_from_db()
        return formulario

    def _ciudadano(self, dni, localidad=None, fecha_nacimiento=None):
        return Ciudadano.objects.create(
            dni=dni, nombre="Ana", apellido="Pérez", localidad=localidad, fecha_nacimiento=fecha_nacimiento
        )

    def _usuario_sin_reportes(self):
        """Ve el programa (coordina el segmento) pero no tiene ``becas.reportes.ver``."""
        grupo = Group.objects.create(name="Becas — Solo segmentos")
        RolMeta.objects.create(grupo=grupo, programa=programa_becas(), activo=True)
        content_type = ContentType.objects.get_for_model(Capacidad)
        permiso = Permission.objects.get(content_type=content_type, codename=rbac.codename_de("becas.segmento.ver"))
        grupo.permissions.add(permiso)
        usuario = User.objects.create_user("solo-segmentos", password="x")
        usuario.groups.add(grupo)
        AsignacionCoordinador.objects.create(segmento=self.segmento, coordinador=usuario)
        return usuario


class MetricasTests(DashboardBecasBase):
    def test_totales_cierran_entre_bloques(self):
        dentro = HOY - timedelta(days=10)
        for estado in (Formulario.Estado.ENVIADO, Formulario.Estado.ENVIADO, Formulario.Estado.APROBADO):
            self._formulario(self.rel_propio, estado, creado=dentro)
        self._formulario(self.rel_publico, Formulario.Estado.RECHAZADO, creado=dentro - timedelta(days=21))
        self._formulario(self.rel_ajeno, Formulario.Estado.BAJA, creado=dentro)
        self._formulario(self.rel_propio, Formulario.Estado.APROBADO, creado=HOY - timedelta(days=200))  # fuera
        self._formulario(self.rel_otro, Formulario.Estado.APROBADO, creado=dentro)  # otro programa

        datos = svc.metricas(self.admin, self.programa, VENTANA)

        i = datos.indicadores
        self.assertEqual(i.formularios_recibidos, 5)
        self.assertEqual(sum(f["total"] for f in datos.serie_semanal), 5)
        self.assertEqual(sum(f["total"] for f in datos.estados), 5)
        self.assertEqual(sum(c["recibidos"] for c in datos.convocatorias), 5)
        self.assertEqual(sum(c["total"] for c in datos.canales), 5)
        self.assertEqual(i.aprobados, 1)
        self.assertEqual(i.pendientes, 2)
        self.assertEqual(i.tasa_aprobacion, 20.0)
        self.assertEqual({f["clave"]: f["total"] for f in datos.estados}["RECHAZADO"], 1)
        self.assertEqual(datos.embudo[0], {"etapa": "Formularios recibidos", "total": 5, "pct": 100.0})
        # La serie no salta semanas: cubre la ventana completa (13 semanas de 90 días).
        self.assertGreaterEqual(len(datos.serie_semanal), 13)
        self.assertIn("Del 08/06/2026 al 05/09/2026", datos.alcance)

    def test_convocatorias_y_relevamientos_cuentan_por_estructura(self):
        datos = svc.metricas(self.admin, self.programa, svc.Filtros(desde=HOY, hasta=HOY))

        i = datos.indicadores
        self.assertEqual(i.convocatorias_total, 3)
        self.assertEqual(i.convocatorias_activas, 2)
        self.assertEqual(i.convocatorias_cerradas_vencimiento, 1)
        self.assertEqual(i.relevamientos_total, 4)  # el de otro programa no entra
        self.assertEqual(i.relevamientos_en_curso, 1)
        self.assertEqual(i.relevamientos_publicos, 1)
        por_estado = {f["clave"]: f["total"] for f in datos.relevamientos_por_estado}
        self.assertEqual(por_estado["ASIGNADO"], 1)
        self.assertEqual(len(por_estado), len(Relevamiento.Estado.choices))
        nombres = [c["nombre"] for c in datos.convocatorias]
        self.assertIn("Chaco Olímpico 2026", nombres)
        self.assertNotIn("Convocatoria de otro programa", nombres)
        cerrada = next(c for c in datos.convocatorias if c["nombre"] == "Chaco Olímpico 2026")
        self.assertEqual(cerrada["estado"], "Cerrada por vencimiento")

    def test_regional_solo_ve_su_subsegmento(self):
        dentro = HOY - timedelta(days=5)
        self._formulario(self.rel_propio, Formulario.Estado.APROBADO, creado=dentro)
        self._formulario(self.rel_ajeno, Formulario.Estado.APROBADO, creado=dentro)
        self._formulario(self.rel_ajeno, Formulario.Estado.APROBADO, creado=dentro)

        datos = svc.metricas(self.regional, self.programa, VENTANA)

        self.assertEqual(datos.indicadores.formularios_recibidos, 1)
        self.assertEqual([c["nombre"] for c in datos.convocatorias], ["Secundario Resistencia 2026"])
        self.assertEqual(datos.indicadores.cupo_total, 100)  # distribuido en su subsegmento, no los 300 del segmento
        self.assertEqual(datos.indicadores.cupo_ocupado, 1)
        self.assertNotIn("Interior", str(datos.to_dict()))
        self.assertEqual([t["nombre"] for t in datos.territoriales], ["Marta Gómez"])

    def test_cupo_no_depende_del_periodo(self):
        self._formulario(self.rel_propio, Formulario.Estado.APROBADO, creado=HOY - timedelta(days=300))
        self._formulario(self.rel_propio, Formulario.Estado.APROBADO, creado=HOY - timedelta(days=2))

        datos = svc.metricas(self.admin, self.programa, svc.Filtros(desde=HOY - timedelta(days=6), hasta=HOY))

        self.assertEqual(datos.indicadores.formularios_recibidos, 1)
        self.assertEqual(datos.indicadores.cupo_ocupado, 2)
        self.assertEqual(datos.indicadores.cupo_total, 350)
        fila = next(c for c in datos.convocatorias if c["id"] == self.conv_propia.pk)
        self.assertEqual((fila["cupo_segmento"], fila["cupo_ocupado"]), (300, 2))

    def test_variacion_contra_periodo_anterior(self):
        ventana = svc.Filtros(desde=HOY - timedelta(days=29), hasta=HOY)
        for _ in range(3):
            self._formulario(self.rel_propio, creado=HOY - timedelta(days=3))
        for _ in range(2):
            self._formulario(self.rel_propio, creado=HOY - timedelta(days=40))

        self.assertEqual(svc.metricas(self.admin, self.programa, ventana).indicadores.variacion_periodo_anterior, 50)
        self.assertIsNone(svc.metricas(self.admin, self.programa, svc.Filtros()).indicadores.variacion_periodo_anterior)
        Formulario.objects.filter(creado__lt=timezone.now() - timedelta(days=30)).delete()
        self.assertIsNone(svc.metricas(self.admin, self.programa, ventana).indicadores.variacion_periodo_anterior)

    def test_embudo_lista_de_espera_y_canales(self):
        dentro = HOY - timedelta(days=1)
        validado = self._formulario(self.rel_propio, Formulario.Estado.APROBADO, creado=dentro, validado_renaper=True)
        forzado = self._formulario(self.rel_publico, Formulario.Estado.APROBADO, creado=dentro, identidad_forzada=True)
        espera = self._formulario(self.rel_publico, Formulario.Estado.ENVIADO, creado=dentro)
        self._formulario(self.rel_propio, Formulario.Estado.RECHAZADO, creado=dentro)
        ValidacionSIS.objects.create(formulario=validado, estado=ValidacionSIS.Estado.RECHAZADO, documento="1")
        ValidacionSIS.objects.create(
            formulario=validado, estado=ValidacionSIS.Estado.OK, documento="1"
        )  # la última manda
        ValidacionSIS.objects.create(formulario=forzado, estado=ValidacionSIS.Estado.RECHAZADO, documento="2")
        ListaEspera.objects.create(formulario=espera, segmento=self.segmento, posicion=1)
        ListaEspera.objects.create(
            formulario=self._formulario(self.rel_propio, creado=dentro),
            segmento=self.segmento,
            posicion=2,
            promovido=True,
        )

        datos = svc.metricas(self.admin, self.programa, VENTANA)

        embudo = {f["etapa"]: f["total"] for f in datos.embudo}
        self.assertEqual(embudo["Formularios recibidos"], 5)
        self.assertEqual(embudo["Identidad validada"], 2)
        self.assertEqual(embudo["Aprobados"], 2)
        self.assertEqual(embudo["Validación SIIS OK"], 1)
        self.assertEqual(embudo["En lista de espera"], 1)
        self.assertEqual(embudo["Rechazados"], 1)
        self.assertEqual(datos.indicadores.lista_espera, 1)
        canales = {c["clave"]: c["total"] for c in datos.canales}
        self.assertEqual(canales, {"TERRITORIAL": 3, "PUBLICO": 2})

    def test_embudo_de_un_programa_sin_siis_omite_la_etapa_de_siis(self):
        dentro = HOY - timedelta(days=1)
        self._formulario(self.rel_propio, Formulario.Estado.APROBADO, creado=dentro, validado_renaper=True)
        self._formulario(self.rel_propio, Formulario.Estado.RECHAZADO, creado=dentro)
        # Con SIIS la etapa está; sin SIIS, el resto del embudo no cambia.
        con_siis = [f["etapa"] for f in svc.metricas(self.admin, self.programa, VENTANA).embudo]
        self.assertIn("Validación SIIS OK", con_siis)
        ProgramaSiis.objects.filter(pk=self.programa.pk).update(siis_programa_id=None)
        self.programa.refresh_from_db()

        datos = svc.metricas(self.admin, self.programa, VENTANA)

        etapas = [f["etapa"] for f in datos.embudo]
        self.assertEqual(etapas, [e for e in con_siis if e != "Validación SIIS OK"])
        self.assertEqual({f["etapa"]: f["total"] for f in datos.embudo}["Aprobados"], 1)
        # Otro programa que sí valida sigue mostrándola.
        otro = [f["etapa"] for f in svc.metricas(self.admin, self.otro_programa, VENTANA).embudo]
        self.assertIn("Validación SIIS OK", otro)

    def test_filtros_de_canal_y_relevamiento(self):
        dentro = HOY - timedelta(days=1)
        self._formulario(self.rel_propio, creado=dentro)
        self._formulario(self.rel_publico, creado=dentro)
        self._formulario(self.rel_publico, creado=dentro)

        publico = svc.metricas(self.admin, self.programa, svc.Filtros(canal=Relevamiento.Tipo.PUBLICO))
        self.assertEqual(publico.indicadores.formularios_recibidos, 2)
        self.assertEqual(publico.indicadores.relevamientos_total, 1)
        self.assertEqual(publico.territoriales, [])
        self.assertIn("Link público", publico.alcance)

        uno = svc.metricas(self.admin, self.programa, svc.Filtros(relevamiento_id=self.rel_propio.pk))
        self.assertEqual(uno.indicadores.formularios_recibidos, 1)
        self.assertEqual(uno.indicadores.convocatorias_total, 1)
        self.assertIn(self.rel_propio.nombre, uno.alcance)

    def test_territoriales_y_localidades(self):
        Localidad = apps.get_model("core", "Localidad")
        resistencia = Localidad.objects.create(nombre="Resistencia")
        dentro = HOY - timedelta(days=1)
        self._formulario(
            self.rel_propio, Formulario.Estado.APROBADO, creado=dentro, ciudadano=self._ciudadano("1", resistencia)
        )
        self._formulario(self.rel_propio, creado=dentro, ciudadano=self._ciudadano("2", resistencia))
        self._formulario(self.rel_publico, creado=dentro, ciudadano=self._ciudadano("3"))
        self._formulario(self.rel_ajeno, creado=dentro)

        datos = svc.metricas(self.admin, self.programa, VENTANA)

        self.assertEqual(
            datos.territoriales[:2],
            [
                {"nombre": "Marta Gómez", "formularios": 2, "aprobados": 1, "relevamientos": 1},
                {"nombre": "Luis Ojeda", "formularios": 1, "aprobados": 0, "relevamientos": 2},
            ],
        )
        self.assertEqual(datos.localidades["top"][0], {"localidad": "Resistencia", "total": 2, "pct": 50.0})
        self.assertEqual(datos.localidades["top"][1]["localidad"], svc.SIN_LOCALIDAD)

    def test_sin_datos_no_rompe(self):
        datos = svc.metricas(self.admin, self.otro_programa, VENTANA)
        self.assertEqual(datos.indicadores.formularios_recibidos, 0)
        self.assertEqual(datos.embudo[0]["pct"], 0.0)
        self.assertEqual(datos.localidades, {"top": [], "detalle": []})
        vacio = svc.metricas(self.admin, self.otro_programa, svc.Filtros())
        self.assertEqual(vacio.serie_semanal, [])

    def test_presupuesto_de_consultas_no_crece_con_los_formularios(self):
        # Con datos desde el arranque: sin formularios el servicio omite las consultas
        # que no tienen sentido, y eso no es lo que se mide acá.
        self._formulario(self.rel_propio, creado=HOY - timedelta(days=3))
        self._formulario(self.rel_publico, Formulario.Estado.APROBADO, creado=HOY - timedelta(days=9))
        svc.metricas(self.admin, self.programa, VENTANA)
        with CaptureQueriesContext(connection) as pocas:
            svc.metricas(self.admin, self.programa, VENTANA)
        for _ in range(25):
            self._formulario(self.rel_propio, creado=HOY - timedelta(days=3))
            self._formulario(self.rel_publico, Formulario.Estado.APROBADO, creado=HOY - timedelta(days=9))
        with CaptureQueriesContext(connection) as muchas:
            svc.metricas(self.admin, self.programa, VENTANA)
        self.assertEqual(len(muchas), len(pocas))
        # Techo explícito: si alguien agrega una consulta por bloque, que el test lo diga.
        self.assertLessEqual(len(muchas), 20)


class RespuestasTests(DashboardBecasBase):
    def _con_respuestas(self):
        dentro = HOY - timedelta(days=2)
        q1, q2, r = str(self.q_laboral.pk), str(self.q_transporte.pk), str(self.r_cursa.pk)
        self._formulario(
            self.rel_propio,
            creado=dentro,
            data={"globales": {q1: "Trabaja", q2: ["Colectivo", "Moto"]}, "requisitos": {r: "Sí"}},
        )
        self._formulario(
            self.rel_propio,
            creado=dentro,
            data={"globales": {q1: "Estudia", q2: ["Colectivo"]}, "requisitos": {r: "Sí"}},
        )
        self._formulario(
            self.rel_publico, creado=dentro, data={"globales": {q1: "Trabaja", q2: ["Bicicleta"]}, "requisitos": {}}
        )
        self._formulario(
            self.rel_publico, creado=dentro, data={"globales": {}, "requisitos": {}}
        )  # anterior al alta: sin la pregunta
        self._formulario(
            self.rel_ajeno, creado=dentro, data={"globales": {q1: "Busca trabajo"}, "requisitos": {r: "No"}}
        )

    def test_catalogo_solo_opciones_cerradas_con_origen(self):
        preguntas = svc.preguntas_graficables(self.admin, self.programa)
        claves = {p.clave: p for p in preguntas}
        self.assertEqual(
            set(claves),
            {f"global:{self.q_laboral.pk}", f"global:{self.q_transporte.pk}", f"requisito:{self.r_cursa.pk}"},
        )
        self.assertEqual(claves[f"requisito:{self.r_cursa.pk}"].origen, "Requisito del programa")
        self.assertTrue(claves[f"global:{self.q_transporte.pk}"].multiple)
        self.assertFalse(claves[f"global:{self.q_laboral.pk}"].multiple)

    def test_lectura_unica_de_la_respuesta(self):
        data = {"globales": {"7": "Trabaja", "8": ["A", "", None, "B"]}, "requisitos": {"3": 12}}
        self.assertEqual(svc.respuesta_de(data, "global:7"), ["Trabaja"])
        self.assertEqual(svc.respuesta_de(data, "global:8"), ["A", "B"])
        self.assertEqual(svc.respuesta_de(data, "requisito:3"), ["12"])
        self.assertEqual(svc.respuesta_de(data, "global:99"), [])
        self.assertEqual(svc.respuesta_de(None, "global:7"), [])

    def test_selector_simple_suma_la_base_y_multiple_puede_superarla(self):
        self._con_respuestas()

        laboral = svc.distribucion_respuestas(self.admin, self.programa, VENTANA, f"global:{self.q_laboral.pk}")
        self.assertEqual(laboral.base, 4)
        self.assertFalse(laboral.multiple)
        self.assertEqual(sum(o["total"] for o in laboral.opciones), laboral.base)
        self.assertEqual(laboral.opciones[0], {"opcion": "Trabaja", "total": 2, "pct": 50.0})

        transporte = svc.distribucion_respuestas(self.admin, self.programa, VENTANA, f"global:{self.q_transporte.pk}")
        self.assertEqual(transporte.base, 3)
        self.assertTrue(transporte.multiple)
        self.assertGreater(sum(o["total"] for o in transporte.opciones), transporte.base)
        etiquetas = [o["opcion"] for o in transporte.opciones]
        self.assertIn("Bicicleta", etiquetas)  # respondida y ya no en el catálogo
        self.assertIn("A pie", etiquetas)  # en el catálogo con 0
        self.assertEqual(transporte.opciones[0], {"opcion": "Colectivo", "total": 2, "pct": 66.7})

    def test_respuestas_respetan_el_alcance(self):
        self._con_respuestas()
        laboral = svc.distribucion_respuestas(self.regional, self.programa, VENTANA, f"global:{self.q_laboral.pk}")
        self.assertEqual(laboral.base, 3)
        self.assertEqual(next(o for o in laboral.opciones if o["opcion"] == "Busca trabajo")["total"], 0)
        with self.assertRaises(ValueError):
            svc.distribucion_respuestas(self.admin, self.programa, VENTANA, "global:999999")

    def test_todas_las_distribuciones_en_una_pasada(self):
        self._con_respuestas()
        svc.distribuciones_respuestas(self.admin, self.programa, VENTANA)
        with CaptureQueriesContext(connection) as consultas:
            todas = svc.distribuciones_respuestas(self.admin, self.programa, VENTANA)
        self.assertEqual(len(todas), 3)
        self.assertLessEqual(len(consultas), 12)

    def test_una_consulta_agrupada_por_pregunta(self):
        """El motor agrupa por el valor extraído: una consulta por pregunta, con una fila
        por respuesta distinta, y el resultado no depende de cuántos formularios haya."""
        self._con_respuestas()
        alcance = svc.resolver_alcance(self.admin, self.programa, VENTANA)
        catalogo = svc.preguntas_graficables(self.admin, self.programa)
        with self.assertNumQueries(len(catalogo)):
            antes = svc.distribuciones_respuestas(
                self.admin, self.programa, VENTANA, alcance=alcance, catalogo=catalogo
            )
        q1 = str(self.q_laboral.pk)
        for _ in range(7):
            self._formulario(self.rel_propio, creado=HOY - timedelta(days=2), data={"globales": {q1: "Trabaja"}})
        with self.assertNumQueries(len(catalogo)):
            despues = svc.distribuciones_respuestas(
                self.admin, self.programa, VENTANA, alcance=alcance, catalogo=catalogo
            )
        laboral_antes, laboral_despues = antes[0], despues[0]
        self.assertEqual((laboral_antes.base, laboral_despues.base), (4, 11))
        self.assertEqual(next(o for o in laboral_despues.opciones if o["opcion"] == "Trabaja")["total"], 9)

    def test_multiple_suma_cada_opcion_sea_cual_sea_el_orden_marcado(self):
        """Dos formularios que marcaron las mismas opciones en distinto orden son grupos
        distintos para el motor pero suman a las mismas opciones."""
        dentro = HOY - timedelta(days=2)
        q2 = str(self.q_transporte.pk)
        for marcadas in (["Colectivo", "Moto"], ["Moto", "Colectivo"], ["Moto"], [], None):
            self._formulario(self.rel_propio, creado=dentro, data={"globales": {q2: marcadas}, "requisitos": {}})
        transporte = svc.distribucion_respuestas(self.admin, self.programa, VENTANA, f"global:{self.q_transporte.pk}")
        self.assertEqual(transporte.base, 3)
        self.assertEqual(
            {o["opcion"]: o["total"] for o in transporte.opciones}, {"Moto": 3, "Colectivo": 2, "A pie": 0}
        )
        self.assertEqual(transporte.opciones[0], {"opcion": "Moto", "total": 3, "pct": 100.0})


class CacheTests(DashboardBecasBase):
    def test_cache_por_filtros_y_alcance(self):
        self._formulario(self.rel_propio, creado=HOY - timedelta(days=1))
        primero, desde_cache = svc.metricas_cacheadas(self.admin, self.programa, VENTANA)
        self.assertFalse(desde_cache)
        self._formulario(self.rel_propio, creado=HOY - timedelta(days=1))
        segundo, desde_cache = svc.metricas_cacheadas(self.admin, self.programa, VENTANA)
        self.assertTrue(desde_cache)
        self.assertEqual(segundo.indicadores.formularios_recibidos, primero.indicadores.formularios_recibidos)
        tercero, _ = svc.metricas_cacheadas(self.admin, self.programa, VENTANA, recalcular=True)
        self.assertEqual(tercero.indicadores.formularios_recibidos, 2)
        # RN-18: el regional nunca comparte entrada con el admin.
        self.assertNotEqual(
            svc.clave_cache(self.admin, self.programa, VENTANA), svc.clave_cache(self.regional, self.programa, VENTANA)
        )
        regional, desde_cache = svc.metricas_cacheadas(self.regional, self.programa, VENTANA)
        self.assertFalse(desde_cache)
        self.assertNotEqual(
            svc.clave_cache(self.admin, self.programa, VENTANA),
            svc.clave_cache(self.admin, self.programa, svc.Filtros()),
        )


class FormTests(DashboardBecasBase):
    def test_periodo_a_fechas_y_limpieza_dependiente(self):
        form = DashboardBecasFiltroForm(
            {
                "periodo": "30",
                "segmento": self.segmento_b.pk,
                "convocatoria": self.conv_propia.pk,
                "relevamiento": self.rel_propio.pk,
            },
            user=self.admin,
            programa=self.programa,
        )
        self.assertTrue(form.is_valid(), form.errors)
        filtros = form.filtros()
        self.assertEqual((filtros.hasta - filtros.desde).days, 29)
        self.assertEqual(filtros.segmento_id, self.segmento_b.pk)
        self.assertIsNone(filtros.convocatoria_id)  # RN-6: de otro segmento, se limpia
        self.assertIsNone(filtros.relevamiento_id)  # RN-5: sin convocatoria, se limpia
        self.assertEqual(form.clave_pregunta(), f"global:{self.q_laboral.pk}")

    def test_periodo_personalizado_invalido_y_todo(self):
        form = DashboardBecasFiltroForm(
            {"periodo": "custom", "desde": "2026-09-05", "hasta": "2026-09-01"}, user=self.admin, programa=self.programa
        )
        self.assertFalse(form.is_valid())
        form = DashboardBecasFiltroForm(
            {"periodo": "todo", "pregunta": "global:404"}, user=self.admin, programa=self.programa
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.filtros().con_ventana)
        self.assertEqual(form.clave_pregunta(), f"global:{self.q_laboral.pk}")  # clave vieja cae a la primera

    def test_querysets_recortados_por_programa_y_alcance(self):
        form = DashboardBecasFiltroForm(user=self.regional, programa=self.programa)
        self.assertEqual(list(form.fields["convocatoria"].queryset), [self.conv_propia])
        self.assertNotIn(self.segmento_otro, form.fields["segmento"].queryset)
        opciones = form.relevamientos_de(self.conv_propia)
        self.assertEqual({o["id"] for o in opciones}, {self.rel_propio.pk, self.rel_publico.pk})


class EndpointTests(DashboardBecasBase):
    def _url(self, **params):
        base = reverse("becas:programa_dashboard_datos", args=[self.programa.pk])
        if params:
            base += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        return base

    def test_admin_recibe_datos_coherentes_con_el_servicio(self):
        self._formulario(
            self.rel_propio,
            creado=HOY - timedelta(days=1),
            data={"globales": {str(self.q_laboral.pk): "Trabaja"}, "requisitos": {}},
        )
        self.client.force_login(self.admin)

        respuesta = self.client.get(self._url(periodo="90", convocatoria=self.conv_propia.pk))

        self.assertEqual(respuesta.status_code, 200)
        cuerpo = respuesta.json()
        self.assertEqual(set(cuerpo), {"datos", "desde_cache", "respuestas", "opciones", "filtros_aplicados", "avisos"})
        self.assertEqual(cuerpo["datos"]["indicadores"]["formularios_recibidos"], 1)
        self.assertEqual(cuerpo["respuestas"]["clave"], f"global:{self.q_laboral.pk}")
        self.assertEqual(len(cuerpo["opciones"]["relevamientos"]), 2)
        self.assertEqual(cuerpo["filtros_aplicados"]["convocatoria"], self.conv_propia.pk)
        self.assertFalse(cuerpo["desde_cache"])
        self.assertTrue(
            self.client.get(self._url(periodo="90", convocatoria=self.conv_propia.pk)).json()["desde_cache"]
        )

    def test_filtros_invalidos_devuelven_400(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(self._url(periodo="custom", desde="2026-09-05", hasta="2026-01-01"))
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("errores", respuesta.json())

    def test_sin_capacidad_de_reportes_no_ve_la_solapa_y_el_endpoint_da_403(self):
        usuario = self._usuario_sin_reportes()
        self.client.force_login(usuario)
        pantalla = self.client.get(reverse("becas:programa_detalle", args=[self.programa.pk]))
        self.assertEqual(pantalla.status_code, 200)
        self.assertNotContains(pantalla, 'id="tab-dashboard"')
        self.assertEqual(self.client.get(self._url()).status_code, 403)

    def test_admin_ve_la_solapa_y_el_regional_no_ve_programas_ajenos(self):
        self.client.force_login(self.admin)
        pantalla = self.client.get(reverse("becas:programa_detalle", args=[self.programa.pk]))
        self.assertContains(pantalla, 'id="tab-dashboard"')
        self.assertContains(pantalla, reverse("becas:programa_dashboard_datos", args=[self.programa.pk]))
        self.client.force_login(self.regional)
        ajeno = self.client.get(reverse("becas:programa_dashboard_datos", args=[self.otro_programa.pk]))
        self.assertEqual(ajeno.status_code, 403)
        propio = self.client.get(self._url())
        self.assertEqual(propio.status_code, 200)
        self.assertEqual(propio.json()["datos"]["indicadores"]["cupo_total"], 100)

    def test_anonimo_redirige_al_login(self):
        respuesta = self.client.get(self._url())
        self.assertEqual(respuesta.status_code, 302)


class ExportacionTests(DashboardBecasBase):
    def _url(self, formato, **params):
        base = reverse("becas:programa_dashboard_exportar", args=[self.programa.pk, formato])
        if params:
            base += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        return base

    def test_xlsx_una_hoja_por_bloque_con_alcance(self):
        self._formulario(
            self.rel_propio,
            Formulario.Estado.APROBADO,
            creado=HOY - timedelta(days=1),
            data={"globales": {str(self.q_laboral.pk): "=Trabaja"}, "requisitos": {}},
        )
        self.client.force_login(self.admin)

        respuesta = self.client.get(self._url("xlsx", periodo="90"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("becas_dashboard_incentivo-juventud_", respuesta["Content-Disposition"])
        libro = load_workbook(BytesIO(respuesta.content), read_only=True)
        self.assertEqual(
            libro.sheetnames,
            [
                "Resumen",
                "Semanas",
                "Estados",
                "Canales",
                "Convocatorias",
                "Relevamientos",
                "Embudo",
                "Territoriales",
                "Localidades",
                "Respuestas",
            ],
        )
        filas = list(libro["Convocatorias"].iter_rows(values_only=True))
        self.assertTrue(str(filas[0][0]).startswith("Alcance: Del "))
        self.assertEqual(filas[2][0], "Convocatoria")
        self.assertIn("Secundario Resistencia 2026", [f[0] for f in filas[3:]])
        resumen = {f[0]: f[1] for f in list(libro["Resumen"].iter_rows(values_only=True))[2:]}
        self.assertEqual(resumen["Formularios recibidos"], 1)
        respuestas = list(libro["Respuestas"].iter_rows(values_only=True))
        self.assertIn("'=Trabaja", [f[3] for f in respuestas[3:]])  # fórmula neutralizada

    def test_csv_de_un_bloque_y_errores(self):
        self._formulario(self.rel_propio, creado=HOY - timedelta(days=1))
        self.client.force_login(self.admin)

        respuesta = self.client.get(self._url("csv", periodo="90", bloque="convocatorias"))
        self.assertEqual(respuesta.status_code, 200)
        contenido = respuesta.content.decode("utf-8-sig")
        filas = list(csv.reader(StringIO(contenido)))
        self.assertTrue(filas[0][0].startswith("Alcance: "))
        self.assertEqual(filas[2][0], "Convocatoria")
        self.assertIn("Secundario Resistencia 2026", [f[0] for f in filas[3:]])

        self.assertEqual(self.client.get(self._url("csv", bloque="inexistente")).status_code, 400)
        self.assertEqual(self.client.get(self._url("pdf")).status_code, 400)
        self.assertEqual(
            self.client.get(self._url("xlsx", periodo="custom", desde="2026-09-05", hasta="2026-01-01")).status_code,
            400,
        )

    def test_sin_capacidad_de_exportar_devuelve_403(self):
        grupo = Group.objects.create(name="Becas — Reportes solo ver")
        RolMeta.objects.create(grupo=grupo, programa=programa_becas(), activo=True)
        content_type = ContentType.objects.get_for_model(Capacidad)
        for codigo in ("becas.reportes.ver", "becas.segmento.ver"):
            grupo.permissions.add(Permission.objects.get(content_type=content_type, codename=rbac.codename_de(codigo)))
        usuario = User.objects.create_user("solo-ver-dash", password="x")
        usuario.groups.add(grupo)
        AsignacionCoordinador.objects.create(segmento=self.segmento, coordinador=usuario)
        self.client.force_login(usuario)

        self.assertEqual(
            self.client.get(reverse("becas:programa_dashboard_datos", args=[self.programa.pk])).status_code, 200
        )
        self.assertEqual(self.client.get(self._url("xlsx")).status_code, 403)
        pantalla = self.client.get(reverse("becas:programa_detalle", args=[self.programa.pk]))
        self.assertContains(pantalla, 'id="tab-dashboard"')
        self.assertNotContains(pantalla, reverse("becas:programa_dashboard_exportar", args=[self.programa.pk, "xlsx"]))


class DatosConFormasRarasTests(DashboardBecasBase):
    """Filas viejas o de otros canales pueden traer el JSON con otra forma: no tiran el tablero."""

    def test_respuesta_de_tolera_string_dicts_y_bolsas_invalidas(self):
        self.assertEqual(svc.respuesta_de('{"globales": {"7": "Trabaja"}}', "global:7"), ["Trabaja"])
        self.assertEqual(
            svc.respuesta_de({"globales": {"7": {"valor": "Estudia", "etiqueta": "Estudia"}}}, "global:7"), ["Estudia"]
        )
        self.assertEqual(svc.respuesta_de({"globales": ["no", "es", "dict"]}, "global:7"), [])
        self.assertEqual(svc.respuesta_de({"globales": {"7": [{"valor": "A"}, "B", {}]}}, "global:7"), ["A", "B"])
        self.assertEqual(svc.respuesta_de("basura no json", "global:7"), [])
        self.assertEqual(svc.respuesta_de(12, "global:7"), [])

    def test_opciones_con_formas_viejas_se_normalizan(self):
        self.assertEqual(svc._opciones_texto(["A", "B", "A", ""]), ["A", "B"])
        self.assertEqual(svc._opciones_texto('["Sí", "No"]'), ["Sí", "No"])
        self.assertEqual(svc._opciones_texto("Uno\nDos\n"), ["Uno", "Dos"])
        self.assertEqual(svc._opciones_texto([{"valor": "x", "etiqueta": "Equis"}, {"value": "y"}]), ["Equis", "y"])
        self.assertEqual(svc._opciones_texto({"a": "Alfa", "b": "Beta"}), ["Alfa", "Beta"])
        self.assertEqual(svc._opciones_texto(None), [])
        self.assertEqual(svc._opciones_texto(42), [])

    def test_formularios_con_data_rara_no_rompen_las_respuestas(self):
        dentro = HOY - timedelta(days=2)
        q1 = str(self.q_laboral.pk)
        self._formulario(self.rel_propio, creado=dentro, data={"globales": {q1: "Trabaja"}, "requisitos": {}})
        self._formulario(self.rel_propio, creado=dentro, data='{"globales": {"%s": "Estudia"}}' % q1)
        self._formulario(self.rel_propio, creado=dentro, data={"globales": [1, 2, 3], "requisitos": None})
        self._formulario(self.rel_propio, creado=dentro, data=[])  # lista en vez de dict: forma inválida pero no nula
        PreguntaGlobal.objects.filter(pk=self.q_transporte.pk).update(
            opciones=[{"valor": "bus", "etiqueta": "Colectivo"}, "A pie"]
        )

        laboral = svc.distribucion_respuestas(self.admin, self.programa, VENTANA, f"global:{q1}")
        # La fila con ``data`` guardado como texto no tiene claves JSON para el motor:
        # cuenta como sin respuesta (no rompe). Solo la fila bien formada entra en la base.
        self.assertEqual(laboral.base, 1)
        transporte = next(
            p
            for p in svc.preguntas_graficables(self.admin, self.programa)
            if p.clave == f"global:{self.q_transporte.pk}"
        )
        self.assertEqual(transporte.opciones, ["Colectivo", "A pie"])
        datos = svc.metricas(self.admin, self.programa, VENTANA)
        self.assertEqual(datos.indicadores.formularios_recibidos, 4)

    def test_endpoint_degrada_si_falla_solo_la_pregunta(self):
        from unittest import mock

        self._formulario(self.rel_propio, creado=HOY - timedelta(days=1))
        self.client.force_login(self.admin)
        with mock.patch(
            "programas.services.dashboard_becas.distribuciones_respuestas", side_effect=TypeError("unhashable")
        ):
            respuesta = self.client.get(
                reverse("becas:programa_dashboard_datos", args=[self.programa.pk]) + "?periodo=90"
            )
        self.assertEqual(respuesta.status_code, 200)
        cuerpo = respuesta.json()
        self.assertEqual(cuerpo["datos"]["indicadores"]["formularios_recibidos"], 1)
        self.assertIsNone(cuerpo["respuestas"])
        self.assertEqual(len(cuerpo["avisos"]), 1)
        self.assertIn("TypeError", cuerpo["avisos"][0])

    def test_endpoint_informa_la_etapa_si_fallan_las_metricas(self):
        from unittest import mock

        self.client.force_login(self.admin)
        with mock.patch("programas.services.dashboard_becas.metricas", side_effect=ValueError("boom")):
            respuesta = self.client.get(
                reverse("becas:programa_dashboard_datos", args=[self.programa.pk]) + "?periodo=90"
            )
        self.assertEqual(respuesta.status_code, 500)
        self.assertIn("las métricas", respuesta.json()["errores"][0])
        self.assertIn("ValueError", respuesta.json()["errores"][0])
        self.assertNotIn("boom", respuesta.json()["errores"][0])


class RespuestasPorPersonaTests(DashboardBecasBase):
    """Cambio 65: Excel con un registro por caso y una columna por pregunta."""

    def _armar_casos(self):
        from programas.models import AdjuntoFormulario

        Localidad = apps.get_model("core", "Localidad")
        q1, q2, r = str(self.q_laboral.pk), str(self.q_transporte.pk), str(self.r_cursa.pk)
        q_archivo = PreguntaGlobal.objects.create(texto="Constancia", tipo=TipoCampo.ARCHIVO, orden=9)
        borrada = PreguntaGlobal.objects.create(texto="Pregunta vieja", tipo=TipoCampo.STRING, activo=False, orden=10)
        ciudadana = self._ciudadano("30111222", Localidad.objects.create(nombre="Resistencia"))
        f1 = self._formulario(
            self.rel_propio,
            Formulario.Estado.APROBADO,
            creado=HOY - timedelta(days=3),
            ciudadano=ciudadana,
            validado_renaper=True,
            data={
                "globales": {q1: "Trabaja", q2: ["Colectivo", "Moto"], str(borrada.pk): "texto viejo"},
                "requisitos": {r: "Sí"},
            },
        )
        AdjuntoFormulario.objects.create(
            formulario=f1, pregunta_global=q_archivo, archivo="becas/adjuntos/2026/09/abc123.pdf"
        )
        f2 = self._formulario(
            self.rel_publico,
            creado=HOY - timedelta(days=1),
            datos_identificacion={"dni": "40999888", "nombre": "Juan", "apellido": "Pérez"},
            data={"globales": {q1: "Estudia"}, "requisitos": {}},
        )
        self._formulario(self.rel_ajeno, creado=HOY - timedelta(days=1))  # otra convocatoria: no entra
        return f1, f2, q_archivo, borrada

    def test_fecha_de_nacimiento_del_titular_va_despues_del_nombre(self):
        cab = list(svc.COLUMNAS_FIJAS)
        self.assertEqual(cab[cab.index("Apellido y nombre") + 1], "Fecha de nacimiento")

        def fechas():
            reporte, _ = svc.respuestas_por_persona(self.conv_propia, incluir_publicos=True)
            enc = list(reporte.encabezados)
            return {fila[enc.index("ID caso")]: fila[enc.index("Fecha de nacimiento")] for fila in reporte.filas}

        con_legajo = self._formulario(
            self.rel_propio, ciudadano=self._ciudadano("30111222", fecha_nacimiento=date(1990, 7, 5))
        )
        sin_legajo = self._formulario(
            self.rel_publico,
            datos_identificacion={"dni": "40999888", "fecha_nacimiento": "2005-03-14"},
        )
        legajo_sin_fecha = self._formulario(self.rel_propio, ciudadano=self._ciudadano("30111223"))
        imposible = self._formulario(
            self.rel_publico,
            datos_identificacion={"dni": "40999887", "fecha_nacimiento": "2000-02-30"},
        )
        sin_ninguna = self._formulario(self.rel_publico, datos_identificacion={"dni": "40999889"})

        por_caso = fechas()
        self.assertEqual(por_caso[con_legajo.pk], "05/07/1990")
        self.assertEqual(por_caso[sin_legajo.pk], "14/03/2005")
        self.assertEqual(por_caso[legajo_sin_fecha.pk], "")
        self.assertEqual(por_caso[imposible.pk], "2000-02-30")
        self.assertEqual(por_caso[sin_ninguna.pk], "")

    def test_un_registro_por_caso_y_una_columna_por_pregunta(self):
        f1, f2, q_archivo, borrada = self._armar_casos()

        reporte, alcance = svc.respuestas_por_persona(self.conv_propia, incluir_publicos=True)

        self.assertEqual(len(reporte.filas), 2)
        cab = list(reporte.encabezados)
        self.assertEqual(cab[: len(svc.COLUMNAS_FIJAS)], list(svc.COLUMNAS_FIJAS))
        self.assertIn("Situación laboral", cab)
        self.assertIn("¿Cómo llegás?", cab)
        self.assertIn("¿Cursás actualmente?", cab)
        self.assertIn("Constancia", cab)
        self.assertIn("Pregunta vieja (ya no está en el formulario)", cab)
        self.assertNotIn("Observaciones", cab[: len(svc.COLUMNAS_FIJAS)])
        fila1 = dict(zip(cab, reporte.filas[0]))
        fila2 = dict(zip(cab, reporte.filas[1]))
        self.assertEqual(fila1["ID relevamiento"], self.rel_propio.pk)
        self.assertEqual(fila1["Relevamiento"], self.rel_propio.nombre)
        self.assertEqual(fila1["Canal"], "Territorial")
        self.assertEqual(fila1["Territorial"], "Marta Gómez")
        self.assertEqual(fila1["ID caso"], f1.pk)
        self.assertEqual(fila1["Estado del caso"], "Aprobado")
        self.assertEqual(fila1["ID ciudadano"], f1.ciudadano_id)
        self.assertEqual(fila1["DNI"], "30111222")
        self.assertEqual(fila1["Apellido y nombre"], "Pérez, Ana")
        self.assertEqual(fila1["Identidad validada"], "Sí")
        self.assertEqual(fila1["Situación laboral"], "Trabaja")
        self.assertEqual(fila1["¿Cómo llegás?"], "Colectivo | Moto")
        self.assertEqual(fila1["¿Cursás actualmente?"], "Sí")
        self.assertEqual(fila1["Constancia"], "abc123.pdf")
        self.assertEqual(fila1["Pregunta vieja (ya no está en el formulario)"], "texto viejo")
        self.assertEqual(fila2["Canal"], "Link público")
        self.assertEqual(fila2["Territorial"], "")
        self.assertEqual(fila2["ID ciudadano"], "")
        self.assertEqual(fila2["DNI"], "40999888")
        self.assertEqual(fila2["Apellido y nombre"], "Pérez, Juan")
        self.assertEqual(fila2["Identidad validada"], "No")
        self.assertEqual(fila2["Situación laboral"], "Estudia")
        self.assertEqual(fila2["¿Cómo llegás?"], "")
        self.assertIn("2 casos", alcance)
        self.assertIn(self.conv_propia.nombre, alcance)

    def test_endpoint_excel_permisos_y_alcance(self):
        self._armar_casos()
        url = reverse("becas:programa_dashboard_respuestas", args=[self.programa.pk, self.conv_propia.pk, "xlsx"])
        self.client.force_login(self.admin)

        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("becas_respuestas_secundario-resistencia-2026_", respuesta["Content-Disposition"])
        libro = load_workbook(BytesIO(respuesta.content), read_only=True)
        filas = list(libro["Respuestas"].iter_rows(values_only=True))
        self.assertTrue(str(filas[0][0]).startswith("Alcance: Convocatoria "))
        self.assertEqual(filas[2][:3], ("ID relevamiento", "Relevamiento", "Canal"))
        self.assertEqual(len(filas) - 3, 2)

        # Convocatoria de otro programa o fuera del alcance: 404, nunca datos ajenos.
        self.assertEqual(
            self.client.get(
                reverse("becas:programa_dashboard_respuestas", args=[self.programa.pk, self.conv_otro.pk, "xlsx"])
            ).status_code,
            404,
        )
        self.client.force_login(self.regional)
        self.assertEqual(
            self.client.get(
                reverse("becas:programa_dashboard_respuestas", args=[self.programa.pk, self.conv_ajena.pk, "xlsx"])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("becas:programa_dashboard_respuestas", args=[self.programa.pk, self.conv_propia.pk, "xlsx"])
            ).status_code,
            200,
        )
        self.client.force_login(self._usuario_sin_reportes())
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_pantalla_muestra_el_boton_y_la_url_del_pop_up(self):
        self.client.force_login(self.admin)
        pantalla = self.client.get(reverse("becas:programa_detalle", args=[self.programa.pk]))
        self.assertContains(pantalla, "Exportar por persona")
        self.assertContains(pantalla, 'id="dash-form-respuestas"')
        self.assertContains(
            pantalla, reverse("becas:programa_dashboard_respuestas", args=[self.programa.pk, 0, "FORMATO"])
        )

    def test_apoderado_gps_y_consultas_constantes(self):
        """Las columnas fijas salen de ``values`` (sin instanciar el caso ni sus relaciones)
        con el mismo texto de siempre, y la cantidad de consultas no crece con los casos."""
        self._armar_casos()
        apoderada = self._ciudadano("22333444")
        con_legajo = self._formulario(
            self.rel_propio,
            apoderado_ciudadano=apoderada,
            gps_lat="-27.451234",
            gps_lng="-58.986543",
            data={"globales": {str(self.q_laboral.pk): "Estudia"}, "requisitos": {}},
        )
        manual = self._formulario(
            self.rel_publico,
            apoderado_apellido="Gómez",
            apoderado_nombre="Luis",
            apoderado_dni="20111222",
            data={"globales": {}, "requisitos": {}},
        )
        svc.respuestas_por_persona(self.conv_propia, incluir_publicos=True)
        with CaptureQueriesContext(connection) as pocas:
            reporte, _ = svc.respuestas_por_persona(self.conv_propia, incluir_publicos=True)
        cab = list(reporte.encabezados)
        filas = {fila[cab.index("ID caso")]: dict(zip(cab, fila)) for fila in reporte.filas}
        self.assertEqual(filas[con_legajo.pk]["Apoderado"], "Pérez, Ana (22333444)")
        self.assertEqual(filas[con_legajo.pk]["GPS"], "-27.451234, -58.986543")
        self.assertEqual(filas[con_legajo.pk]["Estado del caso"], "Enviado")
        self.assertEqual(filas[con_legajo.pk]["Situación laboral"], "Estudia")
        self.assertEqual(filas[manual.pk]["Apoderado"], "Gómez, Luis (20111222)")
        self.assertEqual(filas[manual.pk]["GPS"], "")
        self.assertEqual(filas[manual.pk]["Apellido y nombre"], "P, P")
        # El orden es por relevamiento y número, como siempre.
        self.assertEqual([f[cab.index("ID relevamiento")] for f in reporte.filas], sorted(f[0] for f in reporte.filas))
        for i in range(10):
            self._formulario(self.rel_propio, ciudadano=self._ciudadano(str(60000000 + i)))
        with CaptureQueriesContext(connection) as muchas:
            reporte, _ = svc.respuestas_por_persona(self.conv_propia, incluir_publicos=True)
        self.assertEqual(len(reporte.filas), 14)
        self.assertEqual(len(muchas), len(pocas))
        self.assertLessEqual(len(muchas), 10)


#: Esquema del JSON de `programa_dashboard_datos`, clave por clave (RED-37, Ola 7).
#:
#: Un `dict` describe un objeto y se compara **por igualdad** de claves; una lista
#: de un elemento describe «lista de esto» y se aplica a cada ítem; `None`
#: significa «hoja: no se mira adentro». Lo que fija es el **conjunto exacto** de
#: claves de cada nivel, porque `becas-dashboard.js` las lee a mano y sin
#: fallback: `datos.localidades.top.map(f => f.localidad)` sobre una clave
#: renombrada pinta un gráfico de `undefined`, sin error en consola y sin 500.
ESQUEMA_DASHBOARD_BECAS = {
    "datos": {
        "programa_id": None,
        "programa_nombre": None,
        "filtros": {
            "canal": None,
            "convocatoria_id": None,
            "desde": None,
            "hasta": None,
            "relevamiento_id": None,
            "segmento_id": None,
        },
        "alcance": None,
        "calculado_en": None,
        "indicadores": {
            "convocatorias_total": None,
            "convocatorias_activas": None,
            "convocatorias_cerradas_vencimiento": None,
            "relevamientos_total": None,
            "relevamientos_en_curso": None,
            "relevamientos_publicos": None,
            "formularios_recibidos": None,
            "variacion_periodo_anterior": None,
            "aprobados": None,
            "tasa_aprobacion": None,
            "pendientes": None,
            "cupo_total": None,
            "cupo_ocupado": None,
            "lista_espera": None,
        },
        "serie_semanal": [{"semana": None, "hasta": None, "total": None}],
        "estados": [{"clave": None, "etiqueta": None, "total": None}],
        "canales": [{"clave": None, "etiqueta": None, "total": None}],
        "convocatorias": [
            {
                "id": None,
                "nombre": None,
                "segmento": None,
                "subsegmento": None,
                "estado": None,
                "activa": None,
                "fecha_inicio": None,
                "fecha_fin": None,
                "relevamientos": None,
                "en_curso": None,
                "recibidos": None,
                "aprobados": None,
                "rechazados": None,
                "bajas": None,
                "pendientes": None,
                "revisado_pct": None,
                "cupo_segmento": None,
                "cupo_ocupado": None,
            }
        ],
        "relevamientos_por_estado": [{"clave": None, "etiqueta": None, "total": None}],
        "embudo": [{"etapa": None, "total": None, "pct": None}],
        "territoriales": [{"nombre": None, "formularios": None, "aprobados": None, "relevamientos": None}],
        "localidades": {
            "top": [{"localidad": None, "total": None, "pct": None}],
            "detalle": [{"localidad": None, "total": None, "pct": None}],
        },
    },
    "desde_cache": None,
    "respuestas": {
        "clave": None,
        "texto": None,
        "tipo": None,
        "origen": None,
        "multiple": None,
        "base": None,
        "opciones": [{"opcion": None, "total": None, "pct": None}],
    },
    "avisos": [],
    "opciones": {"relevamientos": [{"id": None, "nombre": None, "tipo": None, "territorial": None, "estado": None}]},
    "filtros_aplicados": {
        "periodo": None,
        "segmento": None,
        "convocatoria": None,
        "relevamiento": None,
        "canal": None,
        "pregunta": None,
    },
}


class EsquemaDelJsonTests(DashboardBecasBase):
    """RED-37 (Ola 7): el JSON del tablero de Becas tiene esquema fijado.

    El endpoint no es DRF, así que no entra al OpenAPI: su contrato lo fija este
    test. Son ~60 claves anidadas que `static/custom/js/becas-dashboard.js` lee
    **a mano** —`datos.embudo.map(f => f.etapa)`, `datos.indicadores.cupo_total`,
    `cuerpo.filtros_aplicados.pregunta`—, sin un solo `||` de fallback y sin
    `try`. Renombrar una en el servicio deja el bloque del tablero en blanco o en
    `NaN`, con 200, sin error en consola y sin ningún test en rojo.

    Qué **no** toca este test: la caché por modelo (RED-51, #648) y el freno de
    30 s de «Actualizar» (G1b-12), que miden `CacheTests` y
    `test_dashboard_exports.py`. Acá se mide la forma, no la frescura.
    """

    def _url(self, **params):
        base = reverse("becas:programa_dashboard_datos", args=[self.programa.pk])
        return base + "?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else base

    def _comparar(self, esperado, real, ruta="cuerpo"):
        if esperado is None:
            return
        if isinstance(esperado, dict):
            self.assertIsInstance(real, dict, f"{ruta}: se esperaba un objeto")
            self.assertEqual(set(esperado), set(real), f"{ruta}: cambió el conjunto de claves")
            for clave, sub in esperado.items():
                self._comparar(sub, real[clave], f"{ruta}.{clave}")
            return
        self.assertIsInstance(real, list, f"{ruta}: se esperaba una lista")
        if not esperado:
            return
        for i, item in enumerate(real):
            self._comparar(esperado[0], item, f"{ruta}[{i}]")

    def _cuerpo_rico(self):
        """Un recorte con al menos un ítem en cada lista, para que el esquema se
        mida también adentro de los arreglos y no solo en el primer nivel."""
        self._formulario(
            self.rel_propio,
            creado=HOY - timedelta(days=1),
            data={"globales": {str(self.q_laboral.pk): "Trabaja"}, "requisitos": {}},
        )
        self.client.force_login(self.admin)
        return self.client.get(self._url(periodo="90", convocatoria=self.conv_propia.pk)).json()

    def test_el_json_del_tablero_tiene_el_esquema_declarado(self):
        self._comparar(ESQUEMA_DASHBOARD_BECAS, self._cuerpo_rico())

    def test_las_listas_del_esquema_traen_al_menos_un_item_en_el_caso_rico(self):
        """Si vinieran todas vacías, el test de arriba no miraría nada adentro."""
        datos = self._cuerpo_rico()["datos"]

        for clave in ("serie_semanal", "estados", "canales", "convocatorias", "relevamientos_por_estado", "embudo"):
            with self.subTest(clave=clave):
                self.assertTrue(datos[clave], f"datos.{clave} vino vacío: el esquema de su ítem no se verificó")

    def test_una_pregunta_inexistente_cae_a_la_primera_y_no_borra_la_clave(self):
        """`pintarRespuestas(cuerpo.respuestas)` se llama siempre: la clave no se
        puede ir del cuerpo aunque el filtro pedido no exista (RN-5)."""
        self.client.force_login(self.admin)

        cuerpo = self.client.get(self._url(periodo="90", pregunta="global:999999")).json()

        self.assertIn("respuestas", cuerpo)
        self._comparar(ESQUEMA_DASHBOARD_BECAS["respuestas"], cuerpo["respuestas"], "cuerpo.respuestas")
        self.assertEqual(cuerpo["filtros_aplicados"]["pregunta"], cuerpo["respuestas"]["clave"])

    def test_el_error_de_metricas_sigue_llegando_en_errores(self):
        """`becas-dashboard.js:188` lee `(cuerpo.errores || []).join(' ')`: es una
        **lista**, no el `errores` por campo del constructor."""
        self.client.force_login(self.admin)

        cuerpo = self.client.get(self._url(periodo="custom", desde="2026-09-05", hasta="2026-01-01")).json()

        self.assertEqual(set(cuerpo), {"errores"})
        self.assertIsInstance(cuerpo["errores"], list)
