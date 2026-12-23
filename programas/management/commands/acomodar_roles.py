"""Deja los roles de una base que ya existe igual que los del sembrado (Cambio 674).

El arranque crea los roles que faltan, pero respeta lo que se editó desde la pantalla de Roles.
Este comando es el paso explícito que los empareja con el código. **Por defecto no escribe**::

    python manage.py acomodar_roles                                # muestra el plan
    python manage.py acomodar_roles --aplicar                      # lo aplica
    python manage.py acomodar_roles --desactivar "Rol X" --aplicar # suma un rol con usuarios

Qué hace, en una sola transacción:

1. **Roles del sistema:** los identifica por su clave. Crea los que faltan y a los demás les deja el
   nombre, la descripción, el programa, el estado activo y las capacidades del código. En los de
   Becas conserva las capacidades opt-in que se hayan tildado a mano.
2. **«Dashboard» y «Reportes»:** quien tenga alguno recibe «Consulta general», que los une. Si al rol
   se le sumó a mano algo que «Consulta general» no trae, no se toca y se informa, salvo que se lo
   nombre en ``--desactivar``.
3. **Roles retirados y roles creados a mano:** los desactiva. No borra ninguno: se reactivan desde
   Roles. Uno con usuarios activos **no** se toca y se informa, salvo que se lo nombre en
   ``--desactivar``.

No toca los marcadores «Ciudadanos» y «Responsable» ni los dos grupos de operadores de Conversaciones. Si el cambio dejara al sistema o a un programa
sin administrador, se cancela entero. El plan es la misma corrida deshecha al final, así que muestra
exactamente lo que ``--aplicar`` haría. No imprime datos de personas, solo cantidades.
"""

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import rbac
from programas.management.commands.seed_becas import (
    CAPACIDADES_OPT_IN,
    CLAVES_ROLES_BECAS,
    PROGRAMA_BECAS_CODIGO,
    ROLES_BECAS,
)
from programas.models import Programa
from programas.services.roles_sembrados import ROLES_DISPOSITIVOS_EMERGENCIA, RolSembrado
from users.management.commands.seed_datos_base import GRUPOS_FUNCIONALES, ROLES_MENU
from users.management.commands.seed_rbac import (
    CAPS_COMUNICACIONES,
    CLAVE_COMUNICACIONES,
    DEFAULTS_COMUNICACIONES,
    ROL_COMUNICACIONES,
)
from users.models import Capacidad, RolMeta
from users.services.roles import DEFAULTS_ADMINISTRADOR

CLAVE_CONSULTA_GENERAL = "menu.consulta_general"

#: Roles que el sistema sembraba y ya no, y que se unen en «Consulta general».
CLAVES_UNIDAS = ("menu.dashboard", "menu.reportes")

#: Grupos que Conversaciones busca por nombre y crea `setup_conversaciones`: no son roles de más.
GRUPOS_CONVERSACIONES = ("Conversaciones", "OperadorCharla")


def roles_del_sistema():
    """Todos los roles que siembra el código, leídos de las mismas definiciones que usan los seeds.

    ``programa=None`` es un rol general.
    """
    generales = [
        RolSembrado(
            rbac.CLAVE_ROL_ADMINISTRADOR,
            rbac.ROL_ADMINISTRADOR,
            DEFAULTS_ADMINISTRADOR["descripcion"],
            tuple(rbac.codigos_de_capacidad()),
            None,
        ),
        RolSembrado(
            CLAVE_COMUNICACIONES,
            ROL_COMUNICACIONES,
            DEFAULTS_COMUNICACIONES["descripcion"],
            tuple(CAPS_COMUNICACIONES),
            None,
        ),
    ]
    generales += [
        RolSembrado(clave, nombre, descripcion, tuple(capacidades), None)
        for clave, nombre, _categoria, descripcion, capacidades in ROLES_MENU
    ]
    becas = [
        RolSembrado(
            clave,
            nombre,
            ROLES_BECAS[nombre]["descripcion"],
            tuple(ROLES_BECAS[nombre]["capacidades"]),
            PROGRAMA_BECAS_CODIGO,
        )
        for clave, nombre in CLAVES_ROLES_BECAS.items()
    ]
    return [*generales, *becas, *ROLES_DISPOSITIVOS_EMERGENCIA]


def _usuarios_activos(group):
    return group.user_set.filter(is_active=True).count()


class Command(BaseCommand):
    help = "Empareja los roles de la base con los del código y desactiva los que sobran. Sin --aplicar no escribe."

    def add_arguments(self, parser):
        parser.add_argument("--aplicar", action="store_true", help="Escribe los cambios. Sin esto, solo los muestra.")
        parser.add_argument(
            "--desactivar",
            action="append",
            default=[],
            metavar="ROL",
            help="Nombre exacto de un rol retirado o creado a mano que se desactiva aunque tenga usuarios. Repetible.",
        )

    def handle(self, *args, **options):
        aplicar = options["aplicar"]
        self.stdout.write(self.style.MIGRATE_HEADING("=== Acomodar roles" + ("" if aplicar else " (plan)") + " ==="))
        try:
            with transaction.atomic():
                # Primera sentencia de la transacción: ver `rbac.tomar_candado_de_administracion`.
                rbac.tomar_candado_de_administracion()
                self._acomodar(options["desactivar"])
                if not aplicar:
                    transaction.set_rollback(True)
        except rbac.SinAdministradorError as error:
            raise CommandError(f"No se cambió nada. {error}") from error
        if aplicar:
            self.stdout.write(self.style.SUCCESS("\nListo: cambios aplicados."))
        else:
            self.stdout.write("\nNo se escribió nada. Para aplicarlo, repetí el comando con --aplicar.")

    def _acomodar(self, forzados):
        habia_admin = rbac.usuarios_que_administran().exists()
        programas = list(Programa.objects.all())
        con_admin = [p for p in programas if rbac.usuarios_que_administran_programa(p).exists()]
        con_acceso = self._usuarios_con_rol_activo()

        self._emparejar_sistema({p.codigo: p for p in programas})
        self._unir_consulta_general(forzados)
        self._desactivar_sobrantes(forzados)

        sin_acceso = len(con_acceso - self._usuarios_con_rol_activo())
        if sin_acceso:
            self.stdout.write(
                self.style.WARNING(
                    f"\n{sin_acceso} usuario(s) quedan sin ningún rol activo: asignales uno desde Usuarios."
                )
            )
        # Solo se exige lo que ya había: una base sin administrador también se tiene que poder acomodar.
        if habia_admin:
            rbac.asegurar_admin_restante()
        for programa in con_admin:
            rbac.asegurar_admin_restante(programa=programa)

    @staticmethod
    def _usuarios_con_rol_activo():
        return set(User.objects.filter(is_active=True, groups__meta__activo=True).values_list("pk", flat=True))

    # -- 1. Roles del sistema ------------------------------------------------

    def _emparejar_sistema(self, programas):
        self.stdout.write(self.style.MIGRATE_LABEL("\nRoles del sistema"))
        ct = ContentType.objects.get_for_model(Capacidad)
        permisos = {p.codename: p for p in Permission.objects.filter(content_type=ct)}
        faltan = {codename for codename, _etiqueta in rbac.todas_las_capacidades()} - set(permisos)
        if faltan:
            raise CommandError(f"Faltan permisos en la base ({len(faltan)}): corré antes `migrate`.")
        metas = {m.clave: m for m in RolMeta.objects.exclude(clave=None).select_related("grupo", "programa")}
        for rol in roles_del_sistema():
            programa = programas.get(rol.programa) if rol.programa else None
            if rol.programa and programa is None:
                self._aviso(f"{rol.nombre}: el programa {rol.programa} no existe en esta base, se saltea")
                continue
            self._emparejar(rol, metas.get(rol.clave), programa, permisos)

    def _emparejar(self, rol, meta, programa, permisos):
        ocupantes = Group.objects.filter(name=rol.nombre)
        es_nuevo = meta is None
        if es_nuevo:
            # No se adopta un rol ajeno con ese nombre: le cambiaría los permisos a sus usuarios.
            if ocupantes.exists():
                self._aviso(f"{rol.nombre}: hay otro rol con ese nombre y sin su clave. Renombralo y repetí el comando")
                return
            meta = RolMeta(grupo=Group.objects.create(name=rol.nombre), clave=rol.clave)
            cambios = ["se crea"]
        else:
            cambios = []
            if meta.grupo.name != rol.nombre:
                if ocupantes.exclude(pk=meta.grupo_id).exists():
                    self._aviso(f"{meta.grupo.name}: no se renombra a «{rol.nombre}», ese nombre ya lo usa otro rol")
                else:
                    cambios.append(f"antes se llamaba «{meta.grupo.name}»")
                    meta.grupo.name = rol.nombre
                    meta.grupo.save(update_fields=["name"])
            if not meta.activo:
                cambios.append("se reactiva")

        destino = {
            "descripcion": rol.descripcion,
            "categoria": rbac.CATEGORIA_PROGRAMA if programa else rbac.CATEGORIA_BACKOFFICE,
            "programa": programa,
            "protegido": rol.clave == rbac.CLAVE_ROL_ADMINISTRADOR,
            "activo": True,
        }
        if not es_nuevo and (meta.categoria, meta.programa) != (destino["categoria"], destino["programa"]):
            cambios.append("se corrige su alcance")
        if not es_nuevo and meta.descripcion != rol.descripcion:
            cambios.append("se actualiza la descripción")
        for campo, valor in destino.items():
            setattr(meta, campo, valor)
        meta.save()

        actuales = set(rbac.capacidades_de_grupo(meta.grupo))
        finales = set(rol.capacidades)
        if rol.programa == PROGRAMA_BECAS_CODIGO:
            finales |= actuales & CAPACIDADES_OPT_IN
        if finales != actuales:
            meta.grupo.permissions.set([permisos[rbac.codename_de(c)] for c in finales])
            if not es_nuevo:
                cambios += [f"+ {c}" for c in sorted(finales - actuales)] + [
                    f"- {c}" for c in sorted(actuales - finales)
                ]
        self.stdout.write(
            f"  {'✎' if cambios else '·'} {meta.grupo.name}" + (f": {', '.join(cambios)}" if cambios else "")
        )

    # -- 2. «Dashboard» y «Reportes» → «Consulta general» ----------------------

    def _unir_consulta_general(self, forzados):
        destino = Group.objects.filter(meta__clave=CLAVE_CONSULTA_GENERAL).first()
        if destino is None:  # nombre ocupado: ya se avisó, y los dos roles viejos conservan a su gente
            return
        for meta in RolMeta.objects.filter(clave__in=CLAVES_UNIDAS, activo=True).select_related("grupo"):
            usuarios = list(meta.grupo.user_set.all())
            if not usuarios:
                continue
            pierden = set(rbac.capacidades_de_grupo(meta.grupo)) - set(rbac.capacidades_de_grupo(destino))
            if pierden:
                self._aviso(f"{meta.grupo.name}: «{destino.name}» no trae {', '.join(sorted(pierden))}")
                if meta.grupo.name not in forzados:
                    continue
            destino.user_set.add(*usuarios)
            meta.grupo.user_set.clear()
            self.stdout.write(f"  → {len(usuarios)} usuario(s) pasan de «{meta.grupo.name}» a «{destino.name}»")

    # -- 3. Roles que sobran ---------------------------------------------------

    def _desactivar_sobrantes(self, forzados):
        self.stdout.write(self.style.MIGRATE_LABEL("\nRoles retirados y roles creados a mano"))
        del_sistema = {rol.clave for rol in roles_del_sistema()}
        sobrantes = [
            grupo
            for grupo in Group.objects.exclude(name__in=[*GRUPOS_FUNCIONALES, *GRUPOS_CONVERSACIONES])
            .select_related("meta")
            .order_by("name")
            if getattr(getattr(grupo, "meta", None), "clave", None) not in del_sistema
        ]
        desconocidos = set(forzados) - {grupo.name for grupo in sobrantes}
        if desconocidos:
            raise CommandError(
                "--desactivar solo acepta roles retirados o creados a mano, con su nombre exacto. "
                f"No encontré: {', '.join(sorted(desconocidos))}"
            )
        for grupo in sobrantes:
            meta = getattr(grupo, "meta", None) or RolMeta(grupo=grupo)
            if meta.pk and not meta.activo:
                self.stdout.write(f"  · {grupo.name}: ya estaba inactivo")
                continue
            usuarios = _usuarios_activos(grupo)
            if usuarios and grupo.name not in forzados:
                self._aviso(f"{grupo.name}: tiene {usuarios} usuario(s) activo(s), no se toca")
                continue
            meta.activo = False
            meta.save()
            self.stdout.write(
                f"  ✗ {grupo.name}: se desactiva" + (f" ({usuarios} usuario(s) activo(s))" if usuarios else "")
            )
        if not sobrantes:
            self.stdout.write("  · No hay")

    def _aviso(self, texto):
        self.stdout.write(self.style.WARNING(f"  ! {texto}"))
