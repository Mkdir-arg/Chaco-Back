"""``acomodar_roles``: empareja los roles de una base existente con los del código (Cambio 674)."""

from io import StringIO

from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core import rbac
from programas.management.commands.acomodar_roles import roles_del_sistema
from programas.models import Programa
from users.models import RolMeta


def _correr(*args):
    salida = StringIO()
    call_command("acomodar_roles", *args, stdout=salida)
    return salida.getvalue()


def _permisos(codigos):
    return Permission.objects.filter(
        content_type__app_label="users", codename__in=[rbac.codename_de(c) for c in codigos]
    )


def _rol(nombre, codigos=(), clave=None, programa=None, activo=True):
    grupo = Group.objects.create(name=nombre)
    categoria = rbac.CATEGORIA_PROGRAMA if programa else rbac.CATEGORIA_BACKOFFICE
    RolMeta.objects.create(grupo=grupo, clave=clave, categoria=categoria, programa=programa, activo=activo)
    grupo.permissions.set(_permisos(codigos))
    return grupo


def _usuario(nombre, *grupos):
    usuario = User.objects.create_user(nombre)
    usuario.groups.set(grupos)
    return usuario


def _foto():
    return {
        g.name: (
            g.meta.clave,
            g.meta.activo,
            g.meta.descripcion,
            g.meta.programa_id,
            frozenset(rbac.capacidades_de_grupo(g)),
            frozenset(g.user_set.values_list("pk", flat=True)),
        )
        for g in Group.objects.filter(meta__isnull=False).select_related("meta")
    }


class AcomodarRolesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # En la base real lo crea una migración, que la suite saltea.
        Programa.objects.create(codigo="DISPOSITIVOS", nombre="Dispositivos", tipo=Programa.TipoPrograma.DISPOSITIVOS)
        call_command("seed_datos_base", stdout=StringIO())
        cls.becas = Programa.objects.get(codigo="BECAS")
        cls.jefe = _usuario("jefe", Group.objects.get(name=rbac.ROL_ADMINISTRADOR))

    def _activo(self, grupo):
        return RolMeta.objects.get(grupo=grupo).activo

    def _por_clave(self, clave):
        return RolMeta.objects.get(clave=clave).grupo

    def test_una_base_nueva_ya_esta_acomodada(self):
        """El sembrado y el comando leen las mismas definiciones: sobre lo recién sembrado no hay nada que hacer."""
        antes = _foto()

        salida = _correr("--aplicar")

        self.assertEqual(_foto(), antes)
        for marca in ("✎", "✗", "!"):
            self.assertNotIn(f"  {marca} ", salida)

    def test_sin_aplicar_no_escribe_nada(self):
        reportes = _rol("Reportes", ["reporte.ver"], clave="menu.reportes")
        _usuario("lector", reportes)
        _rol("Rol a mano", ["mapa.ver"])
        self._por_clave("becas.referente").permissions.clear()
        antes = _foto()

        salida = _correr()

        self.assertEqual(_foto(), antes)
        self.assertIn("No se escribió nada", salida)
        self.assertIn("Rol a mano: se desactiva", salida)

    def test_empareja_nombre_estado_y_capacidades(self):
        grupo = self._por_clave("dispositivos.supervision_red")
        grupo.name = "Supervisión vieja"
        grupo.save()
        grupo.permissions.set(_permisos(["dispositivo.ver", "dispositivo.crear"]))
        RolMeta.objects.filter(grupo=grupo).update(activo=False, descripcion="otra")
        persona = _usuario("supervisora", grupo)

        _correr("--aplicar")

        rol = next(r for r in roles_del_sistema() if r.clave == "dispositivos.supervision_red")
        grupo = Group.objects.select_related("meta").get(pk=grupo.pk)
        self.assertEqual(grupo.name, rol.nombre)
        self.assertEqual(grupo.meta.descripcion, rol.descripcion)
        self.assertTrue(grupo.meta.activo)
        self.assertEqual(set(rbac.capacidades_de_grupo(grupo)), set(rol.capacidades))
        self.assertIn(persona, grupo.user_set.all())

    def test_becas_conserva_las_opt_in_tildadas_a_mano(self):
        asistente = self._por_clave("becas.referente")
        asistente.permissions.add(*_permisos(["becas.relevamiento.publico", "becas.programa.administrar"]))

        _correr("--aplicar")

        codigos = rbac.capacidades_de_grupo(asistente)
        self.assertIn("becas.relevamiento.publico", codigos)
        self.assertNotIn("becas.programa.administrar", codigos)

    def test_dashboard_y_reportes_pasan_a_consulta_general(self):
        dashboard = _rol("Dashboard", ["dashboard.ver"], clave="menu.dashboard")
        reportes = _rol("Reportes", ["reporte.ver"], clave="menu.reportes")
        ambos = _usuario("ambos", dashboard, reportes)
        uno = _usuario("uno", reportes)

        _correr("--aplicar")

        for usuario in (ambos, uno):
            self.assertEqual([g.name for g in usuario.groups.all()], ["Consulta general"])
        self.assertFalse(self._activo(dashboard))
        self.assertFalse(self._activo(reportes))

    def test_no_pasa_a_consulta_general_a_quien_perderia_una_capacidad(self):
        reportes = _rol("Reportes", ["reporte.ver", "ciudadano.ver"], clave="menu.reportes")
        ana = _usuario("ana", reportes)

        salida = _correr("--aplicar")

        self.assertIn("Reportes: «Consulta general» no trae ciudadano.ver", salida)
        self.assertTrue(self._activo(reportes))
        self.assertEqual(list(ana.groups.all()), [reportes])

        _correr("--desactivar", "Reportes", "--aplicar")

        self.assertFalse(self._activo(reportes))
        self.assertEqual(list(ana.groups.all()), [self._por_clave("menu.consulta_general")])

    def test_los_grupos_de_conversaciones_siguen_activos(self):
        grupos = [_rol("Conversaciones"), _rol("OperadorCharla")]

        _correr("--aplicar")

        self.assertTrue(all(self._activo(g) for g in grupos))

    def test_un_rol_a_mano_con_usuarios_no_se_toca_salvo_que_se_lo_nombre(self):
        a_mano = _rol("QA propio", ["mapa.ver"])
        _usuario("probador", a_mano)

        salida = _correr("--aplicar")
        self.assertTrue(self._activo(a_mano))
        self.assertIn("QA propio: tiene 1 usuario(s) activo(s), no se toca", salida)

        salida = _correr("--desactivar", "QA propio", "--aplicar")
        self.assertFalse(self._activo(a_mano))
        self.assertIn("1 usuario(s) quedan sin ningún rol activo", salida)

    def test_un_retirado_con_usuarios_se_informa(self):
        operador = _rol("Operador de backoffice", ["usuario.administrar"], clave="sistema.operador_backoffice")
        _usuario("operadora", operador)
        administracion = _rol("Administración", ["rol.administrar"], clave="menu.administracion")

        _correr("--aplicar")

        self.assertTrue(self._activo(operador))
        self.assertFalse(self._activo(administracion))

    def test_desactivar_no_acepta_un_rol_del_sistema_ni_uno_inexistente(self):
        for nombre in (rbac.ROL_ADMINISTRADOR, "Ciudadanos", "No existe"):
            with self.subTest(nombre), self.assertRaises(CommandError):
                _correr("--desactivar", nombre, "--aplicar")

    def test_los_marcadores_siguen_activos(self):
        _correr("--aplicar")

        self.assertEqual(RolMeta.objects.filter(grupo__name__in=["Ciudadanos", "Responsable"], activo=True).count(), 2)

    def test_un_rol_sin_meta_queda_inactivo(self):
        """Sin ``RolMeta`` no otorga nada, pero el arranque se la crearía activa."""
        suelto = Group.objects.create(name="Suelto")

        _correr("--aplicar")

        self.assertFalse(self._activo(suelto))

    def test_nombre_ocupado_no_adopta_el_rol_ajeno(self):
        self._por_clave("emergencia.administrador").delete()
        ajeno = _rol("Emergencia — Administrador", ["mapa.ver"])
        _usuario("ajena", ajeno)

        salida = _correr("--aplicar")

        self.assertIn("hay otro rol con ese nombre", salida)
        self.assertEqual(rbac.capacidades_de_grupo(ajeno), ["mapa.ver"])
        self.assertIsNone(RolMeta.objects.get(grupo=ajeno).clave)

    def test_no_deja_al_programa_sin_administrador(self):
        propio = _rol("Admin a mano", ["programa.usuario.administrar"], programa=self.becas)
        _usuario("admin-becas", propio)
        antes = _foto()

        with self.assertRaisesMessage(CommandError, "sin ningún administrador"):
            _correr("--desactivar", "Admin a mano", "--aplicar")

        self.assertEqual(_foto(), antes)

    def test_segunda_corrida_no_cambia_nada(self):
        _rol("Rol a mano", ["mapa.ver"])
        _correr("--aplicar")
        antes = _foto()

        salida = _correr("--aplicar")

        self.assertEqual(_foto(), antes)
        self.assertNotIn("✎", salida)
        self.assertIn("Rol a mano: ya estaba inactivo", salida)
