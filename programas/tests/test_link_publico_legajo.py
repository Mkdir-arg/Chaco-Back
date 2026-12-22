"""B-SEG-04: qué escribe en los legajos una inscripción del link público, y cuándo.

El link no tiene sesión: cualquiera puede tipear el documento de otra persona. SIIS y
Base de Personas van simulados en todos los tests.
"""

from datetime import date, timedelta
from unittest.mock import patch

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from legajos.models import Ciudadano
from programas.models import Formulario, ListaEspera, Relevamiento, TracaFormulario
from programas.services.becas import resolver_ciudadano_offline
from programas.services.cupo import aprobar_o_poner_en_espera, promover_lista_espera
from programas.services.identidad import CLAVE_IDENTIDAD_ACREDITADA
from programas.services.inscripcion_publica import enviar_confirmacion_inscripcion
from programas.services.padron import cargar_padron, validar_casos_pendientes
from programas.services.proceso_masivo import _solo_los_aprobables
from programas.tests.test_becas_revision import _BaseRevisionTest

DNI = "30123456"
FILA = {
    "dni": DNI,
    "sexo": "F",
    "nombre": "Pamela",
    "apellido": "Romero",
    "fecha_nacimiento": date(1990, 3, 14),
}


class _Base(_BaseRevisionTest):
    def setUp(self):
        super().setUp()
        self.publico = Relevamiento.objects.create(
            convocatoria=self.conv_a,
            tipo=Relevamiento.Tipo.PUBLICO,
            fecha_asignada=timezone.now() - timedelta(days=1),
            fecha_hasta=timezone.now() + timedelta(days=5),
        )
        # Ver los casos del link pide una capacidad aparte, que acá no se prueba.
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        self.client.force_login(self.admin)

    def _caso(self, origen="manual", relevamiento=None, **extra):
        validado = origen != "manual"
        formulario = Formulario.objects.create(
            relevamiento=relevamiento or self.publico,
            celular="3624999999",
            email_contacto="tipeado@correo.com",
            apoderado_nombre="Ana",
            apoderado_apellido="Tipeada",
            apoderado_dni="20111222",
            apoderado_genero="F",
            datos_identificacion={"dni": DNI, "sexo": "F", "nombre": "Nombre", "apellido": "Tipeado", "origen": origen},
            validado_renaper=validado,
            origen_validacion=origen if validado else "",
            **extra,
        )
        resolver_ciudadano_offline(formulario)
        formulario.refresh_from_db()
        return formulario

    def _post(self, vista, formulario, datos=None):
        respuesta = self.client.post(reverse(f"becas:{vista}", args=[formulario.pk]), datos or {}, follow=True)
        self.assertEqual(respuesta.status_code, 200)
        formulario.refresh_from_db()
        return respuesta


class EnvioTests(_Base):
    def test_sin_validar_y_sin_legajo_no_crea_a_nadie(self):
        caso = self._caso()

        self.assertIsNone(caso.ciudadano)
        self.assertEqual(caso.datos_identificacion["dni"], DNI)
        self.assertEqual(caso.dni_titular, DNI)
        self.assertFalse(Ciudadano.objects.exists())

    def test_el_legajo_que_ya_existe_se_vincula_sin_escribirle(self):
        legajo = Ciudadano.objects.create(dni=DNI, nombre="Real", apellido="Persona")
        apoderada = Ciudadano.objects.create(dni="20111222", nombre="", apellido="")

        caso = self._caso()

        self.assertEqual(caso.ciudadano, legajo)
        self.assertIsNone(caso.apoderado_ciudadano)
        for persona in (legajo, apoderada):
            antes = persona.modificado
            persona.refresh_from_db()
            self.assertEqual(persona.modificado, antes)

    def test_con_identidad_validada_crea_el_legajo_sin_contacto_ni_apoderado(self):
        caso = self._caso(origen="padron")

        self.assertEqual(caso.ciudadano.nombre, "Nombre")
        self.assertFalse(caso.ciudadano.telefono)
        self.assertFalse(caso.ciudadano.email)
        self.assertIsNone(caso.apoderado_ciudadano)
        self.assertEqual(Ciudadano.objects.count(), 1)

    def test_la_app_y_el_alta_de_oficio_no_cambian(self):
        for nombre, extra in {
            "app": {"relevamiento": self.rel_a, "created_by": self.territorial},
            "de oficio": {"created_by": self.admin},
        }.items():
            with self.subTest(nombre):
                Formulario.objects.all().delete()
                Ciudadano.objects.all().delete()
                caso = self._caso(**extra)
                self.assertEqual(caso.ciudadano.telefono, "3624999999")
                self.assertEqual(caso.apoderado_ciudadano.dni, "20111222")

    def test_corregir_el_contacto_en_la_revision_no_adelanta_la_escritura(self):
        caso = self._caso(origen="padron")

        self._post(
            "formulario_detalle",
            caso,
            {"celular": "3624111111", "email_contacto": "otro@correo.com", "apoderado_dni": "20111222"},
        )

        self.assertEqual(caso.celular, "3624111111")
        self.assertFalse(caso.ciudadano.telefono)
        self.assertEqual(Ciudadano.objects.count(), 1)


class AprobacionTests(_Base):
    def _verificar_volcado(self, caso):
        caso.refresh_from_db()
        self.assertEqual(caso.estado, Formulario.Estado.APROBADO)
        self.assertEqual(caso.ciudadano.telefono, "3624999999")
        self.assertEqual(caso.ciudadano.email, "tipeado@correo.com")
        self.assertEqual(caso.apoderado_ciudadano.dni, "20111222")

    @patch("programas.services.cupo.validar_aprobacion")
    def test_al_aprobar_pasan_el_contacto_y_el_apoderado(self, _validar):
        caso = self._caso(origen="padron")

        self.assertEqual(aprobar_o_poner_en_espera(caso, self.admin), "aprobado")

        self._verificar_volcado(caso)

    @patch("programas.services.cupo.validar_aprobacion")
    def test_en_lista_de_espera_todavia_no_y_al_promover_si(self, _validar):
        self.seg_a.cupo_maximo = 0
        self.seg_a.save(update_fields=["cupo_maximo"])
        caso = self._caso(origen="padron")

        self.assertEqual(aprobar_o_poner_en_espera(caso, self.admin), "lista_espera")
        caso.refresh_from_db()
        self.assertFalse(caso.ciudadano.telefono)
        self.assertIsNone(caso.apoderado_ciudadano)

        self.seg_a.cupo_maximo = 5
        self.seg_a.save(update_fields=["cupo_maximo"])
        promover_lista_espera(ListaEspera.objects.get(formulario=caso), self.admin)

        self._verificar_volcado(caso)

    @patch("programas.services.cupo.validar_aprobacion")
    def test_la_aprobacion_no_pisa_lo_que_el_legajo_ya_tenia(self, _validar):
        Ciudadano.objects.create(dni=DNI, nombre="Real", apellido="Persona", telefono="111", email="real@correo.com")
        caso = self._caso(origen="padron")

        aprobar_o_poner_en_espera(caso, self.admin)

        caso.refresh_from_db()
        self.assertEqual((caso.ciudadano.nombre, caso.ciudadano.telefono), ("Real", "111"))
        self.assertEqual(caso.ciudadano.email, "real@correo.com")

    def _casos_con_el_apoderado_corregido(self, origen):
        """El DNI del apoderado se corrige en su legajo y el caso conserva el que se declaró."""
        for nombre, extra in {
            "app": {"relevamiento": self.rel_a, "created_by": self.territorial},
            "link, de antes de B-SEG-04": {},
        }.items():
            with self.subTest(nombre):
                Formulario.objects.all().delete()
                Ciudadano.objects.all().delete()
                titular = Ciudadano.objects.create(dni=DNI, nombre="Real", apellido="Persona")
                caso = self._caso(origen=origen, **extra)
                self.assertEqual(caso.ciudadano, titular)
                apoderada = caso.apoderado_ciudadano or Ciudadano.objects.create(dni="20111222", nombre="Ana")
                apoderada.dni = "20999888"
                apoderada.save()
                Formulario.objects.filter(pk=caso.pk).update(apoderado_ciudadano=apoderada)

                yield Formulario.objects.get(pk=caso.pk)

                caso.refresh_from_db()
                self.assertEqual(caso.apoderado_ciudadano, apoderada)
                self.assertFalse(Ciudadano.objects.filter(dni="20111222").exists())

    @patch("programas.services.cupo.validar_aprobacion")
    def test_aprobar_no_cambia_un_apoderado_ya_vinculado(self, _validar):
        for caso in self._casos_con_el_apoderado_corregido("padron"):
            self.assertEqual(aprobar_o_poner_en_espera(caso, self.admin), "aprobado")

    def test_validar_a_mano_no_cambia_un_apoderado_ya_vinculado(self):
        for caso in self._casos_con_el_apoderado_corregido("manual"):
            self._post("formulario_forzar_identidad", caso, {"motivo": "Presentó el DNI en la oficina"})
            self.assertTrue(caso.identidad_forzada)


class ComprobanteTests(_Base):
    def test_el_correo_es_igual_exista_o_no_el_legajo(self):
        self.publico.confirmar_por_email = True
        self.publico.save(update_fields=["confirmar_por_email"])
        cuerpos = []
        for existe in (False, True):
            Formulario.objects.all().delete()
            if existe:
                Ciudadano.objects.create(dni=DNI, nombre="Real", apellido="Persona")
            caso = self._caso()
            self.assertTrue(enviar_confirmacion_inscripcion(caso))
            cuerpos.append(mail.outbox[-1].body.splitlines()[0])
        self.assertEqual(cuerpos, ["Hola,", "Hola,"])


class ValidarUnCasoSinLegajoTests(_Base):
    """Las cuatro acciones de identidad funcionan sobre lo declarado."""

    def setUp(self):
        super().setUp()
        self.caso = self._caso()

    def test_el_detalle_ofrece_las_acciones(self):
        respuesta = self.client.get(reverse("becas:formulario_detalle", args=[self.caso.pk]))

        self.assertContains(respuesta, reverse("becas:formulario_actualizar_genero", args=[self.caso.pk]))
        self.assertContains(respuesta, "sin legajo hasta validar la identidad")

    def test_corregir_el_sexo_escribe_en_el_caso(self):
        self._post("formulario_actualizar_genero", self.caso, {"genero": "M"})

        self.assertEqual(self.caso.datos_identificacion["sexo"], "M")
        self.assertFalse(Ciudadano.objects.exists())
        self.assertTrue(TracaFormulario.objects.filter(formulario=self.caso, campo="Ciudadano · sexo").exists())

    @override_settings(PERSONAS_API_ACTIVA=True)
    @patch("programas.views.revision.consultar_persona")
    def test_revalidar_crea_el_legajo_con_la_identidad_de_la_fuente(self, consultar):
        consultar.return_value = {
            "success": True,
            "data": {"nombre": "Pamela", "apellido": "Romero", "fecha_nacimiento": "1990-03-14", "sexo": "FEMENINO"},
        }

        self._post("formulario_revalidar_renaper", self.caso)

        consultar.assert_called_once_with(DNI, "F")
        self.assertTrue(self.caso.validado_renaper)
        self.assertEqual(self.caso.origen_validacion, "personas")
        legajo = self.caso.ciudadano
        self.assertEqual((legajo.nombre, legajo.apellido, legajo.genero), ("Pamela", "Romero", "F"))
        self.assertEqual(legajo.fecha_nacimiento, date(1990, 3, 14))
        self.assertFalse(legajo.telefono)

    @override_settings(PERSONAS_API_ACTIVA=True)
    @patch("programas.views.revision.consultar_persona")
    def test_revalidar_sin_nombre_no_valida(self, consultar):
        consultar.return_value = {"success": True, "data": {"nombre": "", "apellido": ""}}

        self._post("formulario_revalidar_renaper", self.caso)

        self.assertFalse(self.caso.validado_renaper)
        self.assertFalse(Ciudadano.objects.exists())

    def test_validar_contra_el_padron_crea_el_legajo_con_el_padron(self):
        cargar_padron(self.conv_a, None, [FILA])
        # `cargar_padron` puede cruzar los pendientes: el caso vuelve a «sin validar».
        Formulario.objects.filter(pk=self.caso.pk).update(validado_renaper=False, origen_validacion="")

        self._post("formulario_validar_padron", self.caso)

        self.assertEqual(self.caso.origen_validacion, "padron")
        self.assertEqual(self.caso.ciudadano.nombre, "Pamela")

    def test_forzar_crea_el_legajo_con_lo_declarado(self):
        self._post("formulario_forzar_identidad", self.caso, {"motivo": "Presentó el DNI en la oficina"})

        self.assertTrue(self.caso.identidad_forzada)
        self.assertEqual(self.caso.ciudadano.apellido, "Tipeado")
        self.assertFalse(self.caso.ciudadano.telefono)

    def test_el_cruce_del_padron_le_gana_a_lo_declarado(self):
        cargar_padron(self.conv_a, None, [FILA])
        Formulario.objects.filter(pk=self.caso.pk).update(validado_renaper=False, origen_validacion="")
        validar_casos_pendientes(self.conv_a, self.admin)
        self.caso.refresh_from_db()

        self.assertTrue(self.caso.validado_renaper)
        legajo = self.caso.ciudadano
        self.assertEqual((legajo.nombre, legajo.apellido, legajo.genero), ("Pamela", "Romero", "F"))
        self.assertEqual(legajo.fecha_nacimiento, date(1990, 3, 14))
        self.assertFalse(legajo.telefono)
        self.assertIsNone(self.caso.datos_identificacion)
        self.assertEqual(self.caso.dni_titular, DNI)

    def test_lo_que_valida_el_cruce_queda_listo_para_el_masivo(self):
        cargar_padron(self.conv_a, None, [FILA])

        aprobables = _solo_los_aprobables(Formulario.objects.filter(relevamiento=self.publico))

        self.assertEqual([caso.pk for caso in aprobables], [self.caso.pk])

    def test_el_cruce_usa_el_legajo_que_aparecio_despues_del_envio(self):
        legajo = Ciudadano.objects.create(dni=DNI, nombre="Real", apellido="Persona")

        cargar_padron(self.conv_a, None, [FILA])

        self.caso.refresh_from_db()
        self.assertEqual(self.caso.ciudadano, legajo)
        self.assertEqual((self.caso.ciudadano.nombre, self.caso.ciudadano.genero), ("Real", "F"))
        self.assertIn(CLAVE_IDENTIDAD_ACREDITADA, self.caso.datos_siis)

    def test_el_sexo_acreditado_no_se_edita_aunque_no_haya_legajo(self):
        Formulario.objects.filter(pk=self.caso.pk).update(validado_renaper=True, origen_validacion="padron")

        self._post("formulario_actualizar_genero", self.caso, {"genero": "M"})

        self.assertEqual(self.caso.datos_identificacion["sexo"], "F")
        respuesta = self.client.get(reverse("becas:formulario_detalle", args=[self.caso.pk]))
        self.assertEqual(respuesta.context["sexo_display"], "Femenino")
        self.assertNotContains(respuesta, "sin legajo hasta validar la identidad")

    def test_pendientes_de_validacion_muestra_lo_declarado(self):
        respuesta = self.client.get(reverse("becas:renaper_pendientes"))

        self.assertContains(respuesta, "Nombre Tipeado")
        self.assertContains(respuesta, f"({DNI})")

    def test_la_bandeja_lo_encuentra_por_dni(self):
        respuesta = self.client.get(reverse("becas:revision"), {"dni": "30.123.456"})

        self.assertEqual([f.pk for f in respuesta.context["formularios"]], [self.caso.pk])
