"""Cambio 629: «Plazas y estadías» en la app abre con ``dispositivo.ver``, ``dispositivo.admitir`` o ``emergencia.recibir_kit``.

Decisión del PM (07-dic-2026, opción B): no se implican capacidades en el ABM de Roles ni hay migración de datos; la
app de campo deja entrar a Plazas a quien tiene **alguna** de las tres sobre el edificio, con el alcance de siempre.
Lo que **no** cambia, y estos tests lo fijan:

* el backoffice sigue pidiendo ``dispositivo.ver``;
* las acciones (egresar, cambiar de plaza, reservar, sacar de servicio…) siguen pidiendo su propia capacidad.

**Mutaciones vistas en rojo** (cada una con los tests que la delatan, restauradas después):

* ``ve_plazas`` / ``pares_de_plazas`` con ``CAPACIDADES_QUE_VEN_PLAZAS = (CAP_VER,)``: fallan los tests de «ve Plazas» con
  admitir y con recibir kit, y las de las pantallas de estadías y acciones.
* ``q_plazas_en_alcance`` sin el acote de edificio de cada capacidad (``Q()`` en lugar de ``q_edificios_en_alcance``):
  fallan los de alcance por edificio e institución.
"""

from django.urls import reverse

from programas.models import MiembroEquipoDispositivo
from programas.services.plazas_app import CAPACIDADES_QUE_VEN_PLAZAS, dispositivos_de_plazas, pares_de_plazas, ve_plazas
from programas.tests.base_emergencia_api import SIN_MODULO, URL_PERFIL, _url
from programas.tests.test_api_emergencia_plazas import (
    ADMITIR,
    EDITAR,
    EGRESAR,
    VER,
    VER_CIUDADANO,
    BasePlazasApp,
)

RECIBIR_KIT = "emergencia.recibir_kit"


class BaseCapacidadDeCampo(BasePlazasApp):
    def _con_alcance_edificios(self, usuario, *edificios):
        fila = MiembroEquipoDispositivo.objects.get(usuario=usuario)
        fila.alcance = MiembroEquipoDispositivo.Alcance.EDIFICIOS
        fila.save()
        fila.edificios.add(*edificios)
        return usuario

    def _ids_de_edificios(self, usuario):
        return [item["edificio"]["id"] for item in self._get(usuario, "edificios").json()]


class LaCapacidadDeCampoAbrePlazasTests(BaseCapacidadDeCampo):
    def test_la_definicion_son_las_tres_capacidades(self):
        self.assertEqual(set(CAPACIDADES_QUE_VEN_PLAZAS), {VER, ADMITIR, RECIBIR_KIT})

    def test_stock_ver_mas_admitir_ve_plazas_sin_dispositivo_ver(self):
        usuario = self._guardia("stock_admite", ["stock.ver", ADMITIR], [self.sede])

        self.assertTrue(ve_plazas(usuario))
        self.assertTrue(self._como(usuario).get(URL_PERFIL).json()["plazas"])
        self.assertEqual(self._ids_de_edificios(usuario), [self.edificio_a.pk, self.edificio_b.pk])
        self.assertEqual(self._mapa(usuario).status_code, 200)
        self.assertEqual(self._get(usuario, "edificio-estadias", self.sede.pk, self.edificio_a.pk).status_code, 200)

    def test_stock_ver_mas_recibir_kit_ve_plazas_sin_dispositivo_ver(self):
        usuario = self._guardia("stock_kit", ["stock.ver", RECIBIR_KIT], [self.sede])

        self.assertTrue(ve_plazas(usuario))
        self.assertTrue(self._como(usuario).get(URL_PERFIL).json()["plazas"])
        self.assertEqual(self._ids_de_edificios(usuario), [self.edificio_a.pk, self.edificio_b.pk])
        mapa = self._mapa(usuario)
        self.assertEqual(mapa.status_code, 200)
        sin_nada = {"admitir": False, "editar": False, "egresar": False, "ver_personas": False}
        self.assertEqual(mapa.json()["puede"], sin_nada)
        self.assertEqual(self._get(usuario, "edificio-estadias", self.sede.pk, self.edificio_a.pk).status_code, 200)

    def test_con_admitir_las_pantallas_de_estadias_dejan_de_dar_404(self):
        """Las pantallas que la tarjeta abre: cambiar de plaza responde, no 404."""

        usuario = self._guardia("admite", [ADMITIR], [self.sede])
        estadia = self._alojar(self._plaza(self.sector_a1, 0))

        respuesta = self._como(usuario).get(_url("estadia-plazas-para-cambio", estadia.pk))

        self.assertEqual(respuesta.status_code, 200)

    def test_con_recibir_kit_las_acciones_no_se_ofrecen_y_las_escrituras_son_403_no_404(self):
        """Abrir la lectura no habilita escribir: sin la capacidad propia, la acción es 403 ``SIN_PERMISO``."""

        usuario = self._guardia("solo_kit", [RECIBIR_KIT], [self.sede])
        plaza = self._plaza(self.sector_a1, 0)
        estadia = self._alojar(self._plaza(self.sector_a1, 1))

        plazas = self._plazas_del_mapa(self._mapa(usuario).json())
        self.assertTrue(plazas)
        self.assertTrue(all(p["acciones"] == [] for p in plazas.values()))
        egreso = self._como(usuario).post(_url("estadia-egresar", estadia.pk), {}, format="json")
        cambio = self._como(usuario).post(_url("estadia-cambiar-plaza", estadia.pk), {}, format="json")
        sacar = self._como(usuario).post(_url("plaza-fuera-servicio", plaza.pk), {"motivo": "x"}, format="json")
        for respuesta in (egreso, cambio, sacar):
            with self.subTest(url=respuesta.request["PATH_INFO"]):
                self.assertEqual(respuesta.status_code, 403)
                self.assertEqual(respuesta.json()["code"], "SIN_PERMISO")

    def test_con_admitir_sin_egresar_el_egreso_sigue_siendo_403(self):
        usuario = self._guardia("admite_sin_egresar", [ADMITIR, VER_CIUDADANO], [self.sede])
        estadia = self._alojar(self._plaza(self.sector_a1, 0))

        respuesta = self._como(usuario).post(_url("estadia-egresar", estadia.pk), {}, format="json")

        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()["code"], "SIN_PERMISO")

    def test_las_acciones_de_cama_se_resuelven_para_quien_solo_tiene_admitir(self):
        """La cama es visible (no 404) y ``dispositivo.editar`` sigue siendo la que decide sacarla de servicio."""

        usuario = self._guardia("admite_cama", [ADMITIR], [self.sede])
        editor = self._guardia("edita_cama", [ADMITIR, EDITAR], [self.sede])
        plaza = self._plaza(self.sector_a1, 0)

        sin_editar = self._como(usuario).post(_url("plaza-fuera-servicio", plaza.pk), {"motivo": "x"}, format="json")
        con_editar = self._como(editor).post(_url("plaza-fuera-servicio", plaza.pk), {"motivo": "x"}, format="json")

        self.assertEqual(sin_editar.status_code, 403)
        self.assertEqual(con_editar.status_code, 200)


class ElAlcanceNoSeAmpliaTests(BaseCapacidadDeCampo):
    def test_admitir_en_un_edificio_no_ve_plazas_del_otro(self):
        usuario = self._con_alcance_edificios(self._guardia("admite_a", [ADMITIR], [self.sede]), self.edificio_a)
        estadia_b = self._alojar(self._plaza(self.sector_b, 0))
        estadia_a = self._alojar(self._plaza(self.sector_a1, 0))

        self.assertEqual(self._ids_de_edificios(usuario), [self.edificio_a.pk])
        self.assertEqual(self._mapa(usuario, edificio=self.edificio_a).status_code, 200)
        self.assertEqual(self._mapa(usuario, edificio=self.edificio_b).status_code, 404)
        self.assertEqual(self._get(usuario, "edificio-estadias", self.sede.pk, self.edificio_b.pk).status_code, 404)
        self.assertEqual(self._como(usuario).get(_url("estadia-plazas-para-cambio", estadia_b.pk)).status_code, 404)
        self.assertEqual(self._como(usuario).get(_url("estadia-plazas-para-cambio", estadia_a.pk)).status_code, 200)
        cama_b = self._plaza(self.sector_b, 1)
        sacar = self._como(usuario).post(_url("plaza-fuera-servicio", cama_b.pk), {"motivo": "x"}, format="json")
        self.assertEqual(sacar.status_code, 404)

    def test_recibir_kit_en_un_edificio_no_ve_plazas_del_otro(self):
        usuario = self._con_alcance_edificios(self._guardia("kit_b", [RECIBIR_KIT], [self.sede]), self.edificio_b)

        self.assertEqual(self._ids_de_edificios(usuario), [self.edificio_b.pk])
        self.assertEqual(self._mapa(usuario, edificio=self.edificio_a).status_code, 404)

    def test_admitir_en_otra_institucion_no_ve_la_nuestra(self):
        usuario = self._guardia("admite_ajena", [ADMITIR], [self.ajena])

        self.assertEqual(self._ids_de_edificios(usuario), [self.edificio_ajeno.pk])
        self.assertEqual(self._mapa(usuario).status_code, 404)
        self.assertEqual(self._mapa(usuario, self.ajena, self.edificio_ajeno).status_code, 200)

    def test_cada_capacidad_trae_su_propio_alcance_y_no_se_mezclan(self):
        """``dispositivo.ver`` limitado al edificio A y ``admitir`` en la otra institución: la unión no cruza los
        alcances (el edificio B de nuestra institución sigue fuera)."""

        usuario = self._guardia("ver_a_admite_ajena", [VER], [self.sede])
        self._con_alcance_edificios(usuario, self.edificio_a)
        self._sumar_rol(usuario, [ADMITIR], self.dispositivos, [self.ajena])
        usuario = type(usuario).objects.get(pk=usuario.pk)

        self.assertEqual(sorted(self._ids_de_edificios(usuario)), sorted([self.edificio_a.pk, self.edificio_ajeno.pk]))
        self.assertEqual(self._mapa(usuario, edificio=self.edificio_b).status_code, 404)


class SinNingunaDeLasTresNoVeTests(BaseCapacidadDeCampo):
    def test_sin_ver_ni_admitir_ni_recibir_kit_no_ve_plazas(self):
        usuario = self._guardia("otras", [EGRESAR, EDITAR, VER_CIUDADANO, "stock.ver"], [self.sede])

        self.assertFalse(ve_plazas(usuario))
        self.assertFalse(dispositivos_de_plazas(usuario).exists())
        self.assertFalse(pares_de_plazas(usuario).exists())
        self.assertEqual(self._get(usuario, "edificios").status_code, 403)
        self.assertEqual(self._get(usuario, "edificios").json(), SIN_MODULO)

    def test_el_agente_y_el_anonimo_no_ven(self):
        self.assertFalse(ve_plazas(self.agente))
        self.assertFalse(ve_plazas(None))


class ElBackofficeSigueExigiendoVerTests(BaseCapacidadDeCampo):
    """``dispositivo.ver`` no cambia en la web: quien solo admite o recibe kits sigue sin verla."""

    def _pantallas(self):
        return {
            "detalle de la institución": reverse("dispositivos:detalle", args=[self.sede.pk]),
            "página operativa del edificio": reverse(
                "dispositivos:edificio_operativo", args=[self.sede.pk, self.edificio_a.pk]
            ),
        }

    def test_con_ver_la_web_abre(self):
        """Contraste: con ``dispositivo.ver`` las mismas pantallas responden 200."""

        usuario = self._guardia("ve_web", [VER], [self.sede])
        self.client.force_login(usuario)

        for nombre, url in self._pantallas().items():
            with self.subTest(pantalla=nombre):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_solo_admitir_o_recibir_kit_no_entra_a_la_web(self):
        for capacidad in (ADMITIR, RECIBIR_KIT):
            usuario = self._guardia(f"campo_{capacidad.replace('.', '_')}", [capacidad], [self.sede])
            self.client.force_login(usuario)
            for nombre, url in self._pantallas().items():
                with self.subTest(capacidad=capacidad, pantalla=nombre):
                    self.assertIn(self.client.get(url).status_code, (302, 403, 404))
