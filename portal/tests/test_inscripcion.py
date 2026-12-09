"""Tests del paso 1 del formulario público de Becas (#293, análisis #289)."""

from datetime import date, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.http import Http404
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.services.throttle import rate_limit_excedido
from legajos.models import Ciudadano
from portal.services import inscripcion as servicio
from portal.views.inscripcion import _get_relevamiento
from programas.models import Convocatoria, Formulario, Relevamiento, Segmento
from programas.services.padron import cargar_padron


def _tolerar_render_local(exc):
    """Solo se tolera el bug conocido de ``Context.__copy__`` del test client con
    Python 3.14 + Django 4.2 (mensaje con ``dicts``). Cualquier otro
    ``AttributeError`` es un bug real y se re-lanza: uno de rate limit se
    escondió acá (revisión Cambio 41)."""
    if "dicts" not in str(exc):
        raise exc


DATOS_GRAN_BASE = {
    "success": True,
    "data": {
        "dni": "30123456",
        "nombre": "María Luján",
        "apellido": "Gómez",
        "fecha_nacimiento": "1991-03-14",
        "sexo": "F",
        "domicilio": "Av. Siempreviva 742",  # RN-P7: esto NUNCA debe viajar
    },
}


class _BaseInscripcionTest(TestCase):
    def setUp(self):
        cache.clear()
        self.segmento = Segmento.objects.create(nombre="Seg", cupo_maximo=100)
        self.convocatoria = Convocatoria.objects.create(
            nombre="Becas 2026",
            segmento=self.segmento,
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2026, 12, 31),
        )
        self.relevamiento = self._rel_publico()

    def _rel_publico(self, **extra):
        defaults = {
            "convocatoria": self.convocatoria,
            "tipo": Relevamiento.Tipo.PUBLICO,
            "fecha_asignada": timezone.now() - timedelta(days=1),
            "fecha_hasta": timezone.now() + timedelta(days=10),
        }
        defaults.update(extra)
        return Relevamiento.objects.create(**defaults)

    def _url(self, rel=None):
        rel = rel or self.relevamiento
        return reverse("portal:inscripcion_paso1", kwargs={"token": rel.token_publico})

    def _post_paso1(self, dni="30123456", sexo="F", captcha=None, rel=None):
        """Siembra el captcha en la sesión (evita el GET, que renderiza) y
        postea el paso 1 con la respuesta correcta salvo que se indique otra."""
        rel = rel or self.relevamiento
        session = self.client.session
        session[servicio.SESSION_KEY_CAPTCHA] = 7
        session[servicio.SESSION_KEY_CAPTCHA_PREGUNTA] = "¿Cuánto es 3 + 4?"
        session.save()
        return self.client.post(
            self._url(rel),
            {"dni": dni, "sexo": sexo, "captcha": captcha if captcha is not None else "7"},
        )


@override_settings(PERSONAS_API_ACTIVA=False)
class PadronComoIdentidadPaso1Tests(_BaseInscripcionTest):
    """Cambio 57: con la Gran Base apagada, el padrón de la convocatoria
    identifica a la persona en el paso 1."""

    FILA = {
        "dni": "30123456",
        "sexo": "F",
        "nombre": "María Luján",
        "apellido": "Gómez",
        "fecha_nacimiento": date(1991, 3, 14),
        "localidad_texto": "Resistencia",
    }

    @patch("programas.services.identidad.consultar_persona")
    def test_fila_con_datos_precarga_y_valida_sin_consultar(self, mock_consulta):
        cargar_padron(self.convocatoria, None, [self.FILA])
        # El DNI con puntos lo normaliza el form; el sexo del paso 1 es F/M.
        resp = self._post_paso1(dni="30.123.456", sexo="F")
        self.assertEqual(resp.status_code, 302)
        mock_consulta.assert_not_called()
        identificacion = self.client.session[servicio.clave_sesion(self.relevamiento)]
        self.assertEqual(identificacion["origen"], "padron")
        self.assertEqual(identificacion["datos"]["nombre"], "María Luján")
        self.assertEqual(identificacion["datos"]["apellido"], "Gómez")
        self.assertEqual(identificacion["datos"]["fecha_nacimiento"], "1991-03-14")
        # RN-P7: a la sesión nunca viaja el domicilio ni la localidad como texto.
        self.assertNotIn("localidad_texto", identificacion["datos"])
        self.assertNotIn("domicilio", identificacion["datos"])

    @patch("programas.services.identidad.consultar_persona")
    def test_fila_sin_datos_deja_pasar_como_manual(self, mock_consulta):
        cargar_padron(self.convocatoria, None, [("30123456", "F")])
        resp = self._post_paso1(dni="30123456", sexo="F")
        self.assertEqual(resp.status_code, 302)
        mock_consulta.assert_not_called()
        identificacion = self.client.session[servicio.clave_sesion(self.relevamiento)]
        self.assertEqual(identificacion["origen"], "manual")
        self.assertIsNone(identificacion["datos"])


class ServiciosInscripcionTests(_BaseInscripcionTest):
    def test_disponibilidad(self):
        self.assertTrue(servicio.relevamiento_disponible(self.relevamiento))
        vencido = self._rel_publico(
            fecha_asignada=timezone.now() - timedelta(days=10), fecha_hasta=timezone.now() - timedelta(days=1)
        )
        self.assertFalse(servicio.relevamiento_disponible(vencido))
        pausado = self._rel_publico(pausado=True, pausa_motivo="x")
        self.assertFalse(servicio.relevamiento_disponible(pausado))
        lleno = self._rel_publico(cupo_maximo=1)
        Formulario.objects.create(
            relevamiento=lleno, celular="1", email_contacto="a@a.com", datos_identificacion={"dni": "1"}
        )
        self.assertFalse(servicio.relevamiento_disponible(lleno))
        finalizado = self._rel_publico()
        finalizado.estado = Relevamiento.Estado.FINALIZADO
        finalizado.save(update_fields=["estado"])
        self.assertFalse(servicio.relevamiento_disponible(finalizado))

    def test_duplicado_por_convocatoria_completa(self):
        territorial = User.objects.create_user("terr")
        rel_campo = Relevamiento.objects.create(
            convocatoria=self.convocatoria,
            territorial=territorial,
            fecha_asignada=date(2026, 6, 1),
            zona="Zona",
        )
        # Por identificación offline (formulario sin ciudadano resuelto).
        Formulario.objects.create(
            relevamiento=rel_campo, celular="1", email_contacto="a@a.com", datos_identificacion={"dni": "30123456"}
        )
        self.assertTrue(servicio.dni_ya_inscripto(self.convocatoria, "30123456"))
        # Por ciudadano resuelto.
        ciudadano = Ciudadano.objects.create(dni="28111222", nombre="A", apellido="B")
        Formulario.objects.create(relevamiento=rel_campo, celular="1", email_contacto="a@a.com", ciudadano=ciudadano)
        self.assertTrue(servicio.dni_ya_inscripto(self.convocatoria, "28111222"))
        # Otra convocatoria no bloquea (RN-P5 acota a la convocatoria).
        otra = Convocatoria.objects.create(
            nombre="Otra", segmento=self.segmento, fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31)
        )
        self.assertFalse(servicio.dni_ya_inscripto(otra, "30123456"))

    def test_rate_limit_por_ip(self):
        rf = RequestFactory()
        request = rf.post("/", REMOTE_ADDR="10.0.0.1")
        for _ in range(servicio.MAX_INTENTOS_IP):
            self.assertFalse(
                rate_limit_excedido(request, "inscripcion_paso1", servicio.MAX_INTENTOS_IP, servicio.VENTANA_SEGUNDOS)
            )
        self.assertTrue(
            rate_limit_excedido(request, "inscripcion_paso1", servicio.MAX_INTENTOS_IP, servicio.VENTANA_SEGUNDOS)
        )
        otra_ip = rf.post("/", REMOTE_ADDR="10.0.0.2")
        self.assertFalse(
            rate_limit_excedido(otra_ip, "inscripcion_paso1", servicio.MAX_INTENTOS_IP, servicio.VENTANA_SEGUNDOS)
        )


class Paso1FlujoTests(_BaseInscripcionTest):
    def test_un_dni_con_letras_se_rechaza_y_no_consulta(self):
        """#1441: «3012345A» no se vuelve «3012345»; el paso 1 vuelve con el error en el campo."""
        for dni in ("3012345A", "3O123456", "abc"):
            with self.subTest(dni=dni), patch("programas.services.identidad.consultar_persona") as mock_consulta:
                try:
                    resp = self._post_paso1(dni=dni)
                except AttributeError as exc:
                    _tolerar_render_local(exc)
                    return
                self.assertEqual(resp.status_code, 200)
                self.assertIn("dni", resp.context["form"].errors)
                mock_consulta.assert_not_called()

    def test_token_invalido_404(self):
        try:
            resp = self.client.get(reverse("portal:inscripcion_paso1", kwargs={"token": uuid4()}))
        except AttributeError as exc:
            _tolerar_render_local(exc)
            return
        self.assertEqual(resp.status_code, 404)

    @patch("programas.services.identidad.consultar_persona", return_value=DATOS_GRAN_BASE)
    def test_match_redirige_con_datos_basicos_en_sesion(self, mock_consulta):
        resp = self._post_paso1()
        self.assertRedirects(
            resp,
            reverse("portal:inscripcion_paso2", kwargs={"token": self.relevamiento.token_publico}),
            fetch_redirect_response=False,
        )
        mock_consulta.assert_called_once_with("30123456", "F")
        sesion = self.client.session[servicio.clave_sesion(self.relevamiento)]
        self.assertEqual(sesion["origen"], "personas")
        self.assertEqual(sesion["datos"]["nombre"], "María Luján")
        # RN-P7: solo datos básicos — el domicilio de Gran Base no viaja.
        self.assertNotIn("domicilio", sesion["datos"])

    @patch("programas.services.identidad.consultar_persona", return_value={"success": False, "not_found": True})
    def test_sin_match_avanza_como_manual(self, mock_consulta):
        resp = self._post_paso1()
        self.assertEqual(resp.status_code, 302)
        sesion = self.client.session[servicio.clave_sesion(self.relevamiento)]
        self.assertEqual(sesion["origen"], "manual")
        self.assertIsNone(sesion["datos"])

    @patch("programas.services.identidad.consultar_persona", return_value={"success": False, "fallecido": True})
    def test_fallecido_no_avanza(self, mock_consulta):
        try:
            self._post_paso1()
        except AttributeError as exc:
            _tolerar_render_local(exc)
        self.assertNotIn(servicio.clave_sesion(self.relevamiento), self.client.session)

    @patch("programas.services.identidad.consultar_persona")
    def test_captcha_incorrecto_no_consulta_identidad(self, mock_consulta):
        try:
            self._post_paso1(captcha="999")
        except AttributeError as exc:
            _tolerar_render_local(exc)
        mock_consulta.assert_not_called()
        self.assertNotIn(servicio.clave_sesion(self.relevamiento), self.client.session)

    @patch("programas.services.identidad.consultar_persona")
    def test_padron_bloquea_a_quien_no_figura_sin_consultar(self, mock_consulta):
        cargar_padron(self.relevamiento, None, [("28111222", "M")])
        try:
            self._post_paso1(dni="30123456", sexo="F")
        except AttributeError as exc:
            _tolerar_render_local(exc)
        mock_consulta.assert_not_called()
        self.assertNotIn(servicio.clave_sesion(self.relevamiento), self.client.session)

    @patch("programas.services.identidad.consultar_persona", return_value=DATOS_GRAN_BASE)
    def test_padron_deja_pasar_a_quien_figura_normalizado(self, mock_consulta):
        cargar_padron(self.relevamiento, None, [("30123456", "F")])
        resp = self._post_paso1(dni="30123456", sexo="F")
        self.assertEqual(resp.status_code, 302)
        mock_consulta.assert_called_once()

    @patch("programas.services.identidad.consultar_persona", return_value=DATOS_GRAN_BASE)
    def test_duplicado_en_convocatoria_no_avanza_ni_consulta(self, mock_consulta):
        Formulario.objects.create(
            relevamiento=self.relevamiento,
            celular="1",
            email_contacto="a@a.com",
            datos_identificacion={"dni": "30123456"},
        )
        try:
            self._post_paso1(dni="30123456", sexo="F")
        except AttributeError as exc:
            _tolerar_render_local(exc)
        mock_consulta.assert_not_called()
        self.assertNotIn(servicio.clave_sesion(self.relevamiento), self.client.session)

    @patch("programas.services.identidad.consultar_persona", return_value=DATOS_GRAN_BASE)
    def test_rate_limit_corta_sin_consultar(self, mock_consulta):
        with (
            patch.object(servicio, "MAX_INTENTOS_IP", 0),
            patch("portal.views.inscripcion.paso1_excedido", return_value=True),
        ):
            try:
                self._post_paso1()
            except AttributeError as exc:
                _tolerar_render_local(exc)
        mock_consulta.assert_not_called()

    def test_paso2_sin_paso1_redirige(self):
        resp = self.client.get(reverse("portal:inscripcion_paso2", kwargs={"token": self.relevamiento.token_publico}))
        self.assertRedirects(resp, self._url(), fetch_redirect_response=False)

    def test_no_disponible_para_vencido(self):
        vencido = self._rel_publico(
            fecha_asignada=timezone.now() - timedelta(days=10), fecha_hasta=timezone.now() - timedelta(days=1)
        )
        try:
            resp = self.client.get(self._url(vencido))
        except AttributeError as exc:
            _tolerar_render_local(exc)
            return
        self.assertTemplateUsed(resp, "portal/inscripcion/no_disponible.html")
        self.assertContains(resp, "ya no admite inscripciones")
        self.assertNotContains(resp, "todavía no está abierto")

    def test_no_disponible_distingue_aun_no_abierto(self):
        """Si lo único que falta es la fecha de inicio se dice eso; el resto de
        los motivos (vencido, pausado, cupo, cerrado) comparte el texto genérico."""
        futuro = self._rel_publico(
            fecha_asignada=timezone.now() + timedelta(days=3), fecha_hasta=timezone.now() + timedelta(days=10)
        )
        try:
            resp = self.client.get(self._url(futuro))
        except AttributeError as exc:
            _tolerar_render_local(exc)
            return
        self.assertTemplateUsed(resp, "portal/inscripcion/no_disponible.html")
        self.assertContains(resp, "todavía no está abierto")
        self.assertNotContains(resp, "ya no admite inscripciones")

    def test_aun_no_abierto_pausado_muestra_el_generico(self):
        """La pausa no revela motivo aunque la fecha de inicio esté en el futuro (RN-P4)."""
        pausado = self._rel_publico(
            fecha_asignada=timezone.now() + timedelta(days=3),
            fecha_hasta=timezone.now() + timedelta(days=10),
            pausado=True,
        )
        self.assertFalse(servicio.relevamiento_aun_no_abierto(pausado))


class PieDeContactoTests(_BaseInscripcionTest):
    """En el paso 1 el pie muestra solo la casilla; el WhatsApp va del paso 2 en adelante."""

    CONTACTO = "consultasincentivojunvetud@gmail.com"

    def test_paso1_muestra_la_casilla_pero_no_el_whatsapp(self):
        try:
            resp = self.client.get(self._url())
        except AttributeError as exc:
            _tolerar_render_local(exc)
            return
        self.assertTemplateUsed(resp, "portal/inscripcion/paso1.html")
        self.assertContains(resp, self.CONTACTO)
        self.assertNotContains(resp, "3625153720")

    @patch("programas.services.identidad.consultar_persona", return_value=DATOS_GRAN_BASE)
    def test_paso2_si_lo_muestra(self, mock_consulta):
        self._post_paso1()
        try:
            resp = self.client.get(
                reverse("portal:inscripcion_paso2", kwargs={"token": self.relevamiento.token_publico})
            )
        except AttributeError as exc:
            _tolerar_render_local(exc)
            return
        self.assertTemplateUsed(resp, "portal/inscripcion/paso2.html")
        self.assertContains(resp, self.CONTACTO)
        self.assertContains(resp, "3625153720")


class TokenPublicoEnCualquierFormaTests(_BaseInscripcionTest):
    """Cambio 99: MariaDB guarda ``token_publico`` con guiones y una base
    restaurada desde PRD (MySQL) lo trae en hex de 32. El link tiene que
    encontrar el relevamiento con las dos formas, en una sola consulta."""

    def _guardar_token_como(self, rel, texto):
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE programas_relevamiento SET token_publico = %s WHERE id = %s",
                [texto, rel.pk],
            )

    def _paso2(self, token):
        # El paso 2 sin paso 1 redirige al paso 1 sin renderizar: 302 = el
        # relevamiento se encontró, 404 = no.
        return self.client.get(reverse("portal:inscripcion_paso2", kwargs={"token": token}))

    def test_encuentra_el_token_guardado_en_hex(self):
        token = self.relevamiento.token_publico
        self._guardar_token_como(self.relevamiento, token.hex)
        self.assertRedirects(self._paso2(token), self._url(), fetch_redirect_response=False)

    def test_encuentra_el_token_guardado_con_guiones(self):
        token = self.relevamiento.token_publico
        self._guardar_token_como(self.relevamiento, str(token))
        self.assertRedirects(self._paso2(token), self._url(), fetch_redirect_response=False)

    def test_la_busqueda_es_una_sola_consulta(self):
        token = self.relevamiento.token_publico
        self._guardar_token_como(self.relevamiento, str(token))
        with self.assertNumQueries(1):
            rel = _get_relevamiento(token)
            rel.convocatoria.segmento.programa
        self.assertEqual(rel.pk, self.relevamiento.pk)
        self.assertEqual(rel.token_publico, token)

    def test_token_inexistente_da_404(self):
        with self.assertRaises(Http404):
            _get_relevamiento(uuid4())
        try:
            resp = self._paso2(uuid4())
        except AttributeError as exc:
            _tolerar_render_local(exc)
            return
        self.assertEqual(resp.status_code, 404)

    def test_relevamiento_territorial_con_token_da_404(self):
        territorial = User.objects.create_user("terri_token", password="x")
        rel = self._rel_publico(tipo=Relevamiento.Tipo.TERRITORIAL, territorial=territorial)
        token = uuid4()
        self._guardar_token_como(rel, str(token))
        with self.assertRaises(Http404):
            _get_relevamiento(token)
