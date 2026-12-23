"""
Seed idempotente del RBAC. Reemplaza a ``create_groups`` y ``setup_grupos``.

Hace, sin duplicar nada al repetirse:
1. Asegura las ``Permission`` del catálogo de capacidades (``core.rbac.CATALOGO``).
2. Crea/asegura ``RolMeta`` para cada ``Group`` existente (con su categoría).
3. Crea/asegura el rol protegido ``Administrador`` con **todas** las capacidades,
   y crea «Comunicaciones» si falta (si existe, no lo toca). «Operador de backoffice» ya no
   se siembra (Cambio 674): lo retira ``acomodar_roles``.
4. Asigna el rol ``Administrador`` a los superusuarios (acceso garantizado).

Ejecutar tras cada ``migrate``::

    python manage.py seed_rbac
"""

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand
from django.db import transaction

from core import rbac
from users.models import Capacidad, RolMeta
from users.services.roles import DEFAULTS_ADMINISTRADOR, asegurar_rol_sembrado

# Categoría inicial sugerida para los grupos legacy conocidos (cosmético).
#: Clave estable del Administrador (OPS-06 fase 2). El rol
#: se reconoce por la clave, no por el nombre: renombrarlo desde el ABM ya no hace que
#: el arranque siguiente cree un duplicado con el nombre canónico.
CLAVE_ADMINISTRADOR = rbac.CLAVE_ROL_ADMINISTRADOR

_CATEGORIA_POR_GRUPO = {
    rbac.GRUPO_CIUDADANO_PORTAL: rbac.CATEGORIA_PORTAL,
}

#: Rol de Notificaciones (análisis 007) y lo que trae al crearse.
ROL_COMUNICACIONES = "Comunicaciones"
#: Clave estable (OPS-06 fase 2): la misma que pone `users.0035`.
CLAVE_COMUNICACIONES = "notificaciones.comunicaciones"
CAPS_COMUNICACIONES = ["notificacion.ver", "notificacion.gestionar", "notificacion.enviar"]
DEFAULTS_COMUNICACIONES = {
    "descripcion": (
        "Arma, prueba y envía campañas de correo masivo desde Notificaciones: lista de "
        "destinatarios en Excel y cuerpo en HTML."
    ),
    "categoria": rbac.CATEGORIA_BACKOFFICE,
    "protegido": False,
    "activo": True,
}


class Command(BaseCommand):
    help = "Siembra el RBAC (capacidades, RolMeta y rol Administrador). Idempotente."

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write(self.style.MIGRATE_HEADING("=== Seed RBAC ===\n"))

        ct = ContentType.objects.get_for_model(Capacidad)

        # 1. Capacidades (Permission). migrate ya las crea; idempotente por las dudas.
        self.stdout.write(self.style.MIGRATE_LABEL("Capacidades..."))
        codename_a_perm = {}
        for codename, etiqueta in rbac.todas_las_capacidades():
            perm, created = Permission.objects.get_or_create(
                codename=codename, content_type=ct, defaults={"name": etiqueta}
            )
            if perm.name != etiqueta:
                perm.name = etiqueta
                perm.save(update_fields=["name"])
            codename_a_perm[codename] = perm
            self.stdout.write(("  ✓ " if created else "  · ") + codename)

        # 2. RolMeta para cada grupo existente.
        self.stdout.write(self.style.MIGRATE_LABEL("\nRolMeta de grupos existentes..."))
        for group in Group.objects.all():
            categoria = _CATEGORIA_POR_GRUPO.get(group.name, rbac.CATEGORIA_BACKOFFICE)
            _, created = RolMeta.objects.get_or_create(
                grupo=group,
                defaults={
                    "categoria": categoria,
                    # El marcador de identidad del portal se protege para que no se
                    # edite/elimine/desactive desde el ABM de roles.
                    "protegido": group.name == rbac.GRUPO_CIUDADANO_PORTAL,
                },
            )
            if created:
                self.stdout.write(self.style.SUCCESS(f"  ✓ RolMeta creada: {group.name}"))

        # 3. Rol Administrador protegido con todas las capacidades.
        self.stdout.write(self.style.MIGRATE_LABEL("\nRol Administrador..."))
        admin_group, admin_meta, _ = asegurar_rol_sembrado(
            CLAVE_ADMINISTRADOR, rbac.ROL_ADMINISTRADOR, DEFAULTS_ADMINISTRADOR
        )
        # El Administrador sí se realinea en cada arranque: es el rol protegido que
        # garantiza el acceso de emergencia, y el ABM no lo deja editar.
        for campo, valor in DEFAULTS_ADMINISTRADOR.items():
            setattr(admin_meta, campo, valor)
        admin_meta.save(update_fields=list(DEFAULTS_ADMINISTRADOR))
        admin_group.permissions.set(list(codename_a_perm.values()))
        self.stdout.write(self.style.SUCCESS("  ✓ Administrador con todas las capacidades"))

        # 3b. Rol «Comunicaciones» (análisis 007): las tres capacidades de Notificaciones.
        # Se siembra solo al crearlo (Cambio 104), así lo que se cambie
        # desde la pantalla de Roles sobrevive al arranque. En una base que ya existía lo
        # crea `users.0035`, con la misma clave, el mismo nombre, la misma categoría y las mismas tres.
        self.stdout.write(self.style.MIGRATE_LABEL("\nRol Comunicaciones..."))
        com_group, _com_meta, com_creado = asegurar_rol_sembrado(
            CLAVE_COMUNICACIONES,
            ROL_COMUNICACIONES,
            DEFAULTS_COMUNICACIONES,
        )
        if com_creado:
            com_group.permissions.set([codename_a_perm[rbac.codename_de(c)] for c in CAPS_COMUNICACIONES])
            self.stdout.write(
                self.style.SUCCESS(f"  ✓ Comunicaciones creado con {len(CAPS_COMUNICACIONES)} capacidades")
            )
        else:
            self.stdout.write("  · Comunicaciones ya existe (no se tocan sus capacidades ni su estado)")

        # 4. Asignar Administrador a los superusuarios (garantiza acceso post-deploy).
        superusers = User.objects.filter(is_superuser=True)
        for su in superusers:
            su.groups.add(admin_group)
        if superusers:
            self.stdout.write(self.style.SUCCESS(f"  ✓ Rol asignado a {superusers.count()} superusuario(s)"))
        else:
            self.stdout.write(
                self.style.WARNING(
                    "  ! No hay superusuarios: asigná el rol Administrador a un usuario "
                    "manualmente o creá un superusuario para no quedar sin acceso."
                )
            )

        self.stdout.write(self.style.SUCCESS("\nSeed RBAC completo."))
