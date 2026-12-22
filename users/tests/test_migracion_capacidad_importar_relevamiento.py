"""Siembra de ``becas.relevamiento.importar`` — ``users/migrations/0054`` (#1471).

La migración declara la lista **entera** de capacidades y tilda la nueva solo en el Administrador protegido.
En los roles de Becas se tilda a mano desde Roles. La reversa la quita del Administrador.
"""

import importlib

from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase

from core import rbac
from core.tests.historico import estado_historico
from users.models import Capacidad, RolMeta

migracion = importlib.import_module("users.migrations.0054_capacidad_importar_relevamiento")
# RED-17: los modelos **de entonces**, no los de hoy.
APPS_DE_ENTONCES = estado_historico("users", "0054_capacidad_importar_relevamiento", al_final=True)
IMPORTAR = "becas_relevamiento_importar"


def _permiso(codename):
    ct = ContentType.objects.get_for_model(Capacidad)
    return Permission.objects.get_or_create(content_type=ct, codename=codename, defaults={"name": codename})[0]


def _codenames(grupo):
    return set(grupo.permissions.values_list("codename", flat=True))


class CatalogoTests(TestCase):
    def test_el_codename_y_la_etiqueta_son_los_del_catalogo(self):
        """Si alguien la renombra, la siembra quedaría sin efecto en silencio."""
        catalogo = dict(rbac.todas_las_capacidades())
        self.assertEqual([codename for codename, _ in migracion.CAPACIDADES], [IMPORTAR])
        for codename, nombre in migracion.CAPACIDADES:
            self.assertEqual(catalogo.get(codename), nombre)

    def test_la_lista_es_la_de_la_0053_mas_la_nueva(self):
        anterior = estado_historico("users", "0053_capacidades_stock", al_final=True)
        antes = set(anterior.get_model("users", "Capacidad")._meta.permissions)
        ahora = set(APPS_DE_ENTONCES.get_model("users", "Capacidad")._meta.permissions)
        self.assertEqual({c for c, _ in ahora - antes}, {IMPORTAR})
        self.assertEqual(antes - ahora, set())


class SiembraTests(TestCase):
    def setUp(self):
        self.admin = Group.objects.create(name="Administrador renombrado")
        RolMeta.objects.create(
            grupo=self.admin,
            categoria=rbac.CATEGORIA_BACKOFFICE,
            protegido=True,
            activo=True,
            clave=migracion.CLAVE_ADMINISTRADOR,
        )
        self.admin.permissions.add(_permiso("becas_relevamiento_ver"))
        self.becas = Group.objects.create(name="Becas — Coordinador")
        self.becas.permissions.add(_permiso("becas_relevamiento_ver"))

    def test_la_recibe_solo_el_administrador_y_una_vez(self):
        migracion.sembrar(APPS_DE_ENTONCES, None)
        migracion.sembrar(APPS_DE_ENTONCES, None)

        self.assertEqual(_codenames(self.admin), {"becas_relevamiento_ver", IMPORTAR})
        self.assertEqual(_codenames(self.becas), {"becas_relevamiento_ver"})
        self.assertEqual(Permission.objects.filter(codename=IMPORTAR).count(), 1)

    def test_la_reversa_la_quita_del_administrador_y_no_de_los_roles_tildados_a_mano(self):
        self.becas.permissions.add(_permiso(IMPORTAR))
        migracion.sembrar(APPS_DE_ENTONCES, None)

        migracion.quitar(APPS_DE_ENTONCES, None)

        self.assertEqual(_codenames(self.admin), {"becas_relevamiento_ver"})
        self.assertIn(IMPORTAR, _codenames(self.becas))

    def test_sin_administrador_no_falla(self):
        self.admin.delete()

        migracion.sembrar(APPS_DE_ENTONCES, None)
        migracion.quitar(APPS_DE_ENTONCES, None)

        self.assertFalse(Permission.objects.filter(codename=IMPORTAR, group__isnull=False).exists())
