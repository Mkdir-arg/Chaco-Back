"""Cambio 634 · General San Martín y Las Palmas vuelven al Chaco (`core.0005`) y el fixture nace bien."""

import importlib
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from core.models import Localidad, Municipio, Provincia
from core.services.ubicaciones_localidades import clave, conciliar, leer_csv
from core.tests.historico import estado_historico

MIGRACION = "0005_municipios_chaco_general_san_martin_las_palmas"
modulo = importlib.import_module(f"core.migrations.{MIGRACION}")

#: Filas del CSV del Chaco que NO están en el catálogo del Chaco y no se tocan en este cambio:
#: ya eran las 17 sin conciliar antes del Cambio 634 (otros nombres o municipios en el fixture).
EXCEPCIONES_CONOCIDAS = {
    ("El Salvaje", "Pampa del Indio"),
    ("Paralelo 28", "Florencia"),
}


def _historico():
    return estado_historico("core", MIGRACION)


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.chaco = Provincia.objects.create(nombre="Chaco")
        cls.buenos_aires = Provincia.objects.create(nombre="Buenos Aires")
        cls.cordoba = Provincia.objects.create(nombre="Córdoba")
        cls.sm_ba = Municipio.objects.create(nombre="General San Martín", provincia=cls.buenos_aires)
        cls.lp_cba = Municipio.objects.create(nombre="Las Palmas", provincia=cls.cordoba)
        cls.sm_chaco_loc = Localidad.objects.create(nombre="General José de San Martín", municipio=cls.sm_ba)
        cls.lobo = Localidad.objects.create(nombre="Laguna Lobo", municipio=cls.sm_ba)
        cls.ballester = Localidad.objects.create(nombre="Villa Ballester", municipio=cls.sm_ba)
        cls.palmas = Localidad.objects.create(nombre="Las Palmas", municipio=cls.lp_cba)
        cls.potrero = Localidad.objects.create(nombre="El Potrero", municipio=cls.lp_cba)

    def _migrar(self):
        modulo.mover_al_chaco(_historico(), None)

    def _revertir(self):
        modulo.devolver_a_origen(_historico(), None)

    def _ciudadano(self, dni, localidad, municipio, provincia):
        from legajos.models import Ciudadano

        return Ciudadano.objects.create(
            dni=dni, nombre="A", apellido="B", localidad=localidad, municipio=municipio, provincia=provincia
        )

    def _ubicacion(self, localidad):
        localidad.refresh_from_db()
        return localidad.municipio.nombre, localidad.municipio.provincia.nombre


class MoverAlChacoTests(_Base):
    def test_mueve_las_localidades_del_chaco_y_deja_las_de_otra_provincia(self):
        self._migrar()

        self.assertEqual(self._ubicacion(self.sm_chaco_loc), ("General San Martín", "Chaco"))
        self.assertEqual(self._ubicacion(self.lobo), ("General San Martín", "Chaco"))
        self.assertEqual(self._ubicacion(self.palmas), ("Las Palmas", "Chaco"))
        self.assertEqual(self._ubicacion(self.ballester), ("General San Martín", "Buenos Aires"))
        self.assertEqual(self._ubicacion(self.potrero), ("Las Palmas", "Córdoba"))

    def test_arrastra_municipio_y_provincia_de_los_ciudadanos(self):
        arrastrado = self._ciudadano("30111222", self.lobo, self.sm_ba, self.buenos_aires)
        sin_municipio = self._ciudadano("30111223", self.palmas, None, None)
        del_partido = self._ciudadano("30111224", self.ballester, self.sm_ba, self.buenos_aires)

        self._migrar()

        for c in (arrastrado, sin_municipio, del_partido):
            c.refresh_from_db()
        self.assertEqual((arrastrado.municipio.provincia_id, arrastrado.provincia_id), (self.chaco.id,) * 2)
        self.assertEqual(arrastrado.municipio.nombre, "General San Martín")
        self.assertIsNone(sin_municipio.municipio_id)
        self.assertEqual((del_partido.municipio_id, del_partido.provincia_id), (self.sm_ba.id, self.buenos_aires.id))

    def test_es_idempotente(self):
        self._ciudadano("30111222", self.lobo, self.sm_ba, self.buenos_aires)
        self._migrar()
        foto = (
            sorted(Localidad.objects.values_list("id", "municipio_id")),
            sorted(Municipio.objects.values_list("id", "nombre", "provincia_id")),
        )

        self._migrar()

        self.assertEqual(
            foto,
            (
                sorted(Localidad.objects.values_list("id", "municipio_id")),
                sorted(Municipio.objects.values_list("id", "nombre", "provincia_id")),
            ),
        )

    def test_no_mueve_una_localidad_si_el_destino_ya_tiene_una_igual(self):
        destino = Municipio.objects.create(nombre="General San Martín", provincia=self.chaco)
        Localidad.objects.create(nombre="Laguna Lobo", municipio=destino)

        with mock.patch("builtins.print") as imprimir:
            self._migrar()

        self.lobo.refresh_from_db()
        self.assertEqual(self.lobo.municipio_id, self.sm_ba.id)
        self.assertTrue(any("Laguna Lobo" in str(llamada) for llamada in imprimir.call_args_list))
        self.assertEqual(self._ubicacion(self.sm_chaco_loc), ("General San Martín", "Chaco"))

    def test_no_rompe_si_faltan_filas(self):
        Localidad.objects.all().delete()
        Municipio.objects.all().delete()
        self._migrar()
        Provincia.objects.filter(nombre="Chaco").delete()
        self._migrar()
        self._revertir()

        self.assertFalse(Municipio.objects.exists())

    def test_no_crea_el_municipio_destino_si_no_hay_nada_que_mover(self):
        Localidad.objects.filter(municipio=self.lp_cba).delete()

        self._migrar()

        self.assertFalse(Municipio.objects.filter(nombre="Las Palmas", provincia=self.chaco).exists())


class ReversaTests(_Base):
    def test_la_reversa_deja_todo_como_estaba(self):
        c = self._ciudadano("30111222", self.lobo, self.sm_ba, self.buenos_aires)
        antes = sorted(Localidad.objects.values_list("id", "municipio_id"))
        self._migrar()

        self._revertir()

        self.assertEqual(antes, sorted(Localidad.objects.values_list("id", "municipio_id")))
        c.refresh_from_db()
        self.assertEqual((c.municipio_id, c.provincia_id), (self.sm_ba.id, self.buenos_aires.id))
        self.assertFalse(Municipio.objects.filter(provincia=self.chaco).exists())

    def test_la_reversa_conserva_el_municipio_del_chaco_si_quedan_localidades_propias(self):
        self._migrar()
        destino = Municipio.objects.get(nombre="General San Martín", provincia=self.chaco)
        Localidad.objects.create(nombre="Alta posterior", municipio=destino)

        self._revertir()

        self.assertTrue(Municipio.objects.filter(pk=destino.pk).exists())
        self.assertEqual(self._ubicacion(self.lobo), ("General San Martín", "Buenos Aires"))


class FixtureTests(TestCase):
    def test_toda_fila_del_csv_del_chaco_tiene_su_localidad_en_un_municipio_del_chaco(self):
        call_command("loaddata", "localidad_municipio_provincia", stdout=StringIO(), verbosity=0)
        localidades = list(Localidad.objects.filter(municipio__provincia__nombre="Chaco").select_related("municipio"))
        existentes = {(clave(loc.nombre), clave(loc.municipio.nombre)) for loc in localidades}
        excepciones = {(clave(n), clave(m)) for n, m in EXCEPCIONES_CONOCIDAS}

        faltan = [
            (f.nombre, f.municipio)
            for f in leer_csv()
            if (clave(f.nombre), clave(f.municipio)) not in existentes
            and (clave(f.nombre), clave(f.municipio)) not in excepciones
        ]

        self.assertEqual(faltan, [], "filas del CSV del Chaco sin localidad en un municipio del Chaco del fixture")

    def test_las_29_localidades_estan_en_el_chaco_y_el_partido_bonaerense_conserva_las_suyas(self):
        call_command("loaddata", "localidad_municipio_provincia", stdout=StringIO(), verbosity=0)

        sm = Localidad.objects.get(nombre="General José de San Martín")
        self.assertEqual(sm.municipio.provincia.nombre, "Chaco")
        self.assertEqual(Localidad.objects.get(nombre="Mongay").municipio.provincia.nombre, "Chaco")
        self.assertEqual(
            Localidad.objects.get(
                nombre="Villa Ballester", municipio__nombre="General San Martín"
            ).municipio.provincia.nombre,
            "Buenos Aires",
        )
        self.assertEqual(
            Localidad.objects.get(nombre="El Potrero", municipio__nombre="Las Palmas").municipio.provincia.nombre,
            "Córdoba",
        )

    def test_conciliar_sobre_el_fixture(self):
        call_command("loaddata", "localidad_municipio_provincia", stdout=StringIO(), verbosity=0)
        localidades = Localidad.objects.filter(municipio__provincia__nombre="Chaco").select_related("municipio")

        resultado = conciliar(localidades, leer_csv())

        # Antes del Cambio 634: 761 de 778. Las 29 movidas suman 807 localidades y 790 conciliadas.
        self.assertEqual((len(resultado.asignadas), localidades.count()), (790, 807))
