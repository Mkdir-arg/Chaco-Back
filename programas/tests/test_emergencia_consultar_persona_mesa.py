"""#1386: «Buscar persona» por DNI en «Nuevo caso» de la mesa.

La vista web **no tiene lógica de identidad**: orquesta la misma consulta que la API de la app
(``responder_consulta_de_persona``) y descuenta de la misma cubeta ``personas_campo`` (SEC-25).
Acá se prueba la puerta HTTP: quién puede preguntar, que se encuentre en el legajo, que caiga a
Base de Personas, el fallecido, el no encontrado y el tope.

Visto en rojo con la guarda rota: con ``MesaPermissionMixin.tiene_permiso`` devolviendo ``True``
sin mirar, ``test_sin_operar_ni_supervisar_la_mesa_recibe_403_sin_datos`` contesta 200 con el nombre.
"""

from unittest import mock

from django.core.cache import cache
from django.urls import reverse

from legajos.models import Ciudadano
from programas.api.throttles import ConsultaPersonasThrottle
from programas.tests.test_emergencia_alojar_vistas import BaseLlegadas
from programas.tests.test_emergencia_casos import localidad_operativa
from programas.tests.test_emergencia_mesa import URL_NUEVO, BaseMesa

URL_CONSULTAR = "/emergencia/casos/consultar-persona/"
DNI = "30111222"
BASE_DE_PERSONAS = {
    "success": True,
    "data": {"nombre": "Rosa", "apellido": "Benitez", "fecha_nacimiento": "1984-03-02"},
}


class ConsultarPersonaMesaTests(BaseMesa):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        parche = mock.patch("programas.services.identidad.consultar_persona", return_value=BASE_DE_PERSONAS)
        self.gran_base = parche.start()
        self.addCleanup(parche.stop)
        self.client.force_login(self.operador)

    def _consultar(self, **cuerpo):
        return self.client.post(URL_CONSULTAR, {"dni": DNI, **cuerpo})

    def _legajo(self, **campos):
        datos = {"dni": DNI, "nombre": "Joaquin", "apellido": "FARIÑA", "genero": "M", **campos}
        return Ciudadano.objects.create(**datos)

    def test_url(self):
        self.assertEqual(reverse("emergencia:persona_consultar"), URL_CONSULTAR)

    def test_la_pantalla_ofrece_el_boton_con_la_url_de_la_consulta(self):
        pagina = self.client.get(URL_NUEVO)

        self.assertContains(pagina, f'data-consulta-url="{URL_CONSULTAR}"')
        self.assertContains(pagina, "Buscar persona")

    def test_en_el_legajo_completa_sin_pedir_el_sexo_y_con_el_sexo_del_legajo(self):
        self._legajo()

        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cuerpo = respuesta.json()
        self.assertEqual(cuerpo["origen"], "legajo")
        self.assertEqual(cuerpo["data"]["nombre"], "Joaquin")
        self.assertEqual(cuerpo["data"]["apellido"], "FARIÑA")
        self.assertEqual(cuerpo["data"]["sexo"], "M")
        self.assertEqual(respuesta["Cache-Control"], "no-store")
        self.gran_base.assert_not_called()

    def test_con_sexo_el_legajo_gana_sobre_base_de_personas(self):
        self._legajo()

        respuesta = self._consultar(sexo="F")

        self.assertEqual(respuesta.json()["origen"], "legajo")
        self.assertEqual(respuesta.json()["data"]["sexo"], "M")

    def test_sin_legajo_y_sin_sexo_responde_no_en_legajo_y_no_llama_a_base_de_personas(self):
        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 404)
        self.assertIs(respuesta.json()["no_en_legajo"], True)
        self.gran_base.assert_not_called()

    def test_sin_legajo_y_con_sexo_consulta_base_de_personas(self):
        respuesta = self._consultar(sexo="F")

        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cuerpo = respuesta.json()
        self.assertEqual(cuerpo["origen"], "personas")
        self.assertEqual(cuerpo["data"]["nombre"], "Rosa")
        self.gran_base.assert_called_once()

    def test_fallecida(self):
        self.gran_base.return_value = {"success": False, "fallecido": True, "error": "Fallecida"}

        respuesta = self._consultar(sexo="F")

        self.assertEqual(respuesta.status_code, 404)
        self.assertIs(respuesta.json()["fallecido"], True)
        self.assertNotIn("data", respuesta.json())

    def test_no_encontrada_en_ninguna(self):
        self.gran_base.return_value = {"success": False, "error": "No se encontró", "not_found": True}

        respuesta = self._consultar(sexo="F")

        self.assertEqual(respuesta.status_code, 404)
        self.assertNotIn("fallecido", respuesta.json())

    def test_un_dni_o_un_sexo_invalidos_son_400(self):
        self.assertEqual(self._consultar(dni="abc").status_code, 400)
        self.assertEqual(self._consultar(sexo="Z").status_code, 400)

    def test_supervisar_alcanza_sin_operar(self):
        self._legajo()
        self.client.force_login(self.supervisor)

        self.assertEqual(self._consultar().status_code, 200)

    def test_sin_operar_ni_supervisar_la_mesa_recibe_403_sin_datos(self):
        self._legajo()
        self.client.force_login(self.agente)

        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 403)
        self.assertNotIn("FARIÑA", respuesta.content.decode())

    def test_sin_sesion_va_al_login(self):
        self.client.logout()

        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/?next=", respuesta["Location"])

    def test_solo_acepta_post(self):
        self.assertEqual(self.client.get(URL_CONSULTAR).status_code, 405)

    @mock.patch.object(ConsultaPersonasThrottle, "get_rate", return_value="1/hour")
    def test_agotado_el_tope_responde_429_sin_datos_y_con_espera(self, _rate):
        self._legajo()

        primera = self._consultar()
        segunda = self._consultar()

        self.assertEqual(primera.status_code, 200)
        self.assertEqual(segunda.status_code, 429)
        self.assertNotIn("FARIÑA", segunda.content.decode())
        self.assertIn("Retry-After", segunda)
        self.assertEqual(segunda.json()["success"], False)

    @mock.patch.object(ConsultaPersonasThrottle, "get_rate", return_value="1/hour")
    def test_comparte_la_cubeta_con_el_rechazo_dni_registrado(self, _rate):
        """Una consulta de la mesa gasta de ``personas_campo``: la segunda, del mismo usuario, ya no pasa."""
        self._legajo()

        self._consultar()
        espera = ConsultaPersonasThrottle().allow_request(self._request_de(self.operador), None)

        self.assertFalse(espera)

    def _request_de(self, usuario):
        from django.test import RequestFactory

        request = RequestFactory().post("/")
        request.user = usuario
        return request


class MutacionTests(BaseMesa):
    def test_la_capacidad_que_se_exige_es_la_de_la_mesa(self):
        """Quien solo ve la situación no opera la mesa: 403."""
        solo_situacion = self._persona_de_mesa("sit", ["emergencia.ver_situacion"], "Si", "Tu")
        self.client.force_login(solo_situacion)

        self.assertEqual(self.client.post(URL_CONSULTAR, {"dni": DNI}).status_code, 403)


class ConsultarPersonaGuardiaTests(BaseLlegadas):
    """La puerta del dispositivo: ``dispositivo.admitir`` con alcance sobre ese dispositivo (``GuardiaView``)."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        parche = mock.patch("programas.services.identidad.consultar_persona", return_value=BASE_DE_PERSONAS)
        parche.start()
        self.addCleanup(parche.stop)
        self.url = self._url("consultar_persona")
        Ciudadano.objects.create(dni=DNI, nombre="Joaquin", apellido="FARIÑA", genero="M")

    def _consultar(self, url=None, **cuerpo):
        return self.client.post(url or self.url, {"dni": DNI, **cuerpo})

    def test_url(self):
        self.assertEqual(self.url, f"/dispositivos/{self.club.pk}/emergencia/llegadas/consultar-persona/")

    def test_el_formulario_de_la_puerta_ofrece_el_boton_con_la_url_de_su_dispositivo(self):
        for nombre in ("avisar", "ingreso_directo"):
            with self.subTest(pantalla=nombre):
                pagina = self.client.get(self._url(nombre))
                self.assertContains(pagina, f'data-consulta-url="{self.url}"')

    def test_la_guardia_con_alcance_consulta_el_legajo(self):
        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()["origen"], "legajo")
        self.assertEqual(respuesta.json()["data"]["nombre"], "Joaquin")
        self.assertEqual(respuesta["Cache-Control"], "no-store")

    def test_sin_legajo_con_sexo_consulta_base_de_personas(self):
        Ciudadano.objects.all().delete()

        respuesta = self._consultar(sexo="F")

        self.assertEqual(respuesta.json()["origen"], "personas")

    def test_sin_alcance_sobre_este_dispositivo_es_404_sin_datos(self):
        self.client.force_login(self.guardia_escuela)

        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 404)
        self.assertNotIn("FARIÑA", respuesta.content.decode())

    def test_la_guardia_de_otro_dispositivo_si_puede_en_el_suyo(self):
        self.client.force_login(self.guardia_escuela)

        self.assertEqual(self._consultar(self._url("consultar_persona", dispositivo=self.escuela)).status_code, 200)

    def test_sin_la_capacidad_de_admitir_es_403_sin_datos(self):
        self.client.force_login(self.operador)

        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 403)
        self.assertNotIn("FARIÑA", respuesta.content.decode())

    def test_sin_sesion_va_al_login(self):
        self.client.logout()

        respuesta = self._consultar()

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/?next=", respuesta["Location"])

    def test_solo_acepta_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    @mock.patch.object(ConsultaPersonasThrottle, "get_rate", return_value="1/hour")
    def test_agotado_el_tope_responde_429_sin_datos(self, _rate):
        primera = self._consultar()
        segunda = self._consultar()

        self.assertEqual(primera.status_code, 200)
        self.assertEqual(segunda.status_code, 429)
        self.assertNotIn("FARIÑA", segunda.content.decode())
        self.assertIn("Retry-After", segunda)

    @mock.patch.object(ConsultaPersonasThrottle, "get_rate", return_value="1/hour")
    def test_comparte_la_cubeta_con_la_mesa(self, _rate):
        """Una consulta de la puerta gasta de ``personas_campo``: la del mismo usuario en la mesa ya no pasa."""
        self._consultar()
        from django.test import RequestFactory

        request = RequestFactory().post("/")
        request.user = self.guardia

        self.assertFalse(ConsultaPersonasThrottle().allow_request(request, None))


CLAVES_PERMITIDAS = {"nombre", "apellido", "sexo"}


class SoloLoQueCompletaElFormularioTests(BaseLlegadas):
    """La web no recibe fecha de nacimiento ni localidad: la pantalla no exige ``ciudadano.ver`` (auditoría de #1521).

    Visto en rojo devolviendo ``consulta.data`` entero: la fecha de nacimiento y la localidad llegan en las dos puertas.
    """

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        parche = mock.patch("programas.services.identidad.consultar_persona", return_value=BASE_DE_PERSONAS)
        parche.start()
        self.addCleanup(parche.stop)
        self.mesa = self._persona_de_mesa("mesa-datos", ["emergencia.operar"], "Mara", "Gil")

    def _puertas(self):
        """Las dos puertas web: la mesa y la puerta del dispositivo, cada una con su usuario."""
        return (
            ("mesa", self.mesa, URL_CONSULTAR),
            ("puerta", self.guardia, self._url("consultar_persona")),
        )

    def _legajo_con_todo(self):
        from core.models import Localidad

        localidad = Localidad.objects.first() or localidad_operativa("Resistencia")
        return Ciudadano.objects.create(
            dni=DNI,
            nombre="Joaquin",
            apellido="FARIÑA",
            genero="M",
            fecha_nacimiento="1984-03-02",
            localidad=localidad,
        )

    def test_desde_el_legajo_solo_viajan_nombre_apellido_y_sexo(self):
        self._legajo_con_todo()
        for nombre, usuario, url in self._puertas():
            with self.subTest(puerta=nombre):
                self.client.force_login(usuario)
                respuesta = self.client.post(url, {"dni": DNI})
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                cuerpo = respuesta.json()
                self.assertEqual(cuerpo["origen"], "legajo")
                self.assertEqual(set(cuerpo["data"]), CLAVES_PERMITIDAS)
                self.assertEqual(cuerpo["data"], {"nombre": "Joaquin", "apellido": "FARIÑA", "sexo": "M"})
                self.assertEqual(set(cuerpo), {"success", "origen", "data"})

    def test_una_clave_nueva_de_la_consulta_de_la_app_no_llega_a_la_web(self):
        """Lista blanca también en el primer nivel: visto en rojo filtrando solo ``data`` y ``datos_api``."""
        consulta = {
            "success": True,
            "origen": "personas",
            "data": {"nombre": "Ana", "apellido": "Paz", "sexo": "F", "domicilio": "Mitre 1"},
            "diferencias": {"fecha_nacimiento": ["1984-03-02", "1985-03-02"]},
        }
        with mock.patch("programas.respuestas_personas.responder_consulta_de_persona", return_value=(consulta, 200)):
            for nombre, usuario, url in self._puertas():
                with self.subTest(puerta=nombre):
                    self.client.force_login(usuario)
                    cuerpo = self.client.post(url, {"dni": DNI, "sexo": "F"}).json()
                    self.assertEqual(set(cuerpo), {"success", "origen", "data"})
                    self.assertEqual(set(cuerpo["data"]), CLAVES_PERMITIDAS)

    def test_el_boton_y_las_sugerencias_completan_los_mismos_campos(self):
        self.client.force_login(self.mesa)
        form = self.client.get(URL_NUEVO).context["form"]
        self.assertEqual(form.completa_nombre_y_apellido, "nombre:id_nombre,apellido:id_apellido")
        for nombre, usuario, url in (("mesa", self.mesa, URL_NUEVO), ("puerta", self.guardia, self._url("avisar"))):
            with self.subTest(puerta=nombre):
                self.client.force_login(usuario)
                self.assertContains(self.client.get(url), f'data-consulta-completa="{form.completa_nombre_y_apellido}"')

    def test_desde_base_de_personas_solo_viajan_nombre_apellido_y_sexo(self):
        for nombre, usuario, url in self._puertas():
            with self.subTest(puerta=nombre):
                self.client.force_login(usuario)
                respuesta = self.client.post(url, {"dni": DNI, "sexo": "F"})
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                cuerpo = respuesta.json()
                self.assertEqual(cuerpo["origen"], "personas")
                self.assertEqual(set(cuerpo["data"]), CLAVES_PERMITIDAS)
                self.assertNotIn("1984-03-02", respuesta.content.decode())
