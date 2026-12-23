"""Seed idempotente del Programa Becas.

Crea/asegura, sin duplicar al repetirse:
1. La instancia genérica ``Programa(codigo="BECAS")`` que ancla el alcance del
   RBAC (roles de categoría "Programa") y la futura solapa del legajo.
2. Los adjuntos obligatorios fijos del formulario, modelados como
   ``PreguntaGlobal`` tipo ARCHIVO (#73 / §7.1 del análisis).
3. Los cinco roles del programa (Administrador / Coordinador / Coordinador
   Regional / Asistente de Coordinador / Territorial) integrados al RBAC (Group + RolMeta
   categoría "Programa", acotados al Programa Becas), con sus capacidades (#79).

Corre en cada arranque (``seed_datos_base``), así que **no pisa lo que la pantalla
de Roles deja editar** (Cambio 104): de un rol existente solo sincroniza las
capacidades base y el alcance (categoría Programa sobre Becas); la descripción, el
estado activo y las capacidades opt-in (``CAPACIDADES_OPT_IN``) quedan como las dejó
el administrador. Los roles se identifican **solo por nombre**: uno renombrado desde
Roles deja de ser un rol sembrado y el arranque crea otro con el nombre canónico
(ver ``asegurar_roles_becas``).

Ejecutar tras ``migrate`` (las capacidades ``becas.*`` se materializan ahí)::

    python manage.py seed_becas
"""

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import rbac
from programas.models import (
    VINCULOS_LEGAJO,
    CanalFormulario,
    GrupoRequisito,
    OrigenRequisito,
    PreguntaGlobal,
    Programa,
    TipoCampo,
)
from users.models import Capacidad
from users.services.roles import asegurar_rol_sembrado

PROGRAMA_BECAS_CODIGO = "BECAS"

# Roles del programa Becas. Nombre legible del Group → capacidades (códigos del
# catálogo, todas de alcance "programa"). El scoping fino por segmento del
# Coordinador lo aporta AsignacionCoordinador (ver services/autorizacion.py).
ROL_ADMIN = "Becas — Administrador"
ROL_COORDINADOR = "Becas — Coordinador"
ROL_COORDINADOR_REGIONAL = "Becas — Coordinador Regional"
# Se llamaba «Becas — Referente»: chocaba con el referente de un subsegmento, que es el
# Coordinador Regional (Cambio 674). La clave sigue siendo ``becas.referente``.
ROL_REFERENTE = "Becas — Asistente de Coordinador"
ROL_TERRITORIAL = "Becas — Territorial"

# OPS-06 fase 2: clave estable de cada rol sembrado → nombre con el que nace. Hasta el
# Cambio 193 el seed los reconocía por ``Group.name``, que el ABM deja renombrar, y un
# rol renombrado hacía que el arranque siguiente creara **otro** con el nombre canónico.
# El nombre de acá es el del alta; a un rol que ya existe no se lo renombra.
CLAVES_ROLES_BECAS = {
    "becas.administrador": ROL_ADMIN,
    "becas.coordinador": ROL_COORDINADOR,
    "becas.coordinador_regional": ROL_COORDINADOR_REGIONAL,
    "becas.referente": ROL_REFERENTE,
    "becas.territorial": ROL_TERRITORIAL,
}

# Capacidades opt-in (Cambio 104): solo el Administrador recibe por seed el link público
# y la importación (``CAPS_EXTRA_ADMIN_BECAS``); en los demás roles se encienden
# tildándolas en la pantalla de Roles, y el seed las **conserva** en los roles que
# ya las tienen. Antes cada arranque las borraba (``permissions.set``).
# becas.relevamiento.publico: RN-P13, análisis #289 (Cambios 41 y 91).
# Las cuatro ``*.eliminar`` (baja lógica en cascada) tampoco las siembra nadie: se tildan
# a mano desde Roles y el arranque las conserva (decisión del usuario, 18/11/2026).
# becas.relevamiento.importar: misma regla (#1471); crea casos de a cientos, se tilda a quien corresponda.
CAPACIDADES_OPT_IN = frozenset(
    {
        "becas.relevamiento.publico",
        "becas.programa.eliminar",
        "becas.segmento.eliminar",
        "becas.convocatoria.eliminar",
        "becas.relevamiento.eliminar",
        "becas.relevamiento.importar",
    }
)


# Opt-in para el resto, pero de base en el Administrador (decisión del PM, Cambio 674).
CAPS_EXTRA_ADMIN_BECAS = ["becas.relevamiento.publico", "becas.relevamiento.importar"]


def _capacidades_admin_becas():
    """Capacidades del Administrador: todas las finas de Becas salvo ``becas.campo``
    (no opera la app del territorial, es un rol de backoffice), más el alcance
    transversal sobre el ABM de Usuarios del programa. El de Roles no: los roles los
    define solo el Administrador general (Cambio 674).

    La transversal va explícita porque ``becas.programa.administrar`` ya no la
    confiere (ver ``rbac.CAPS_ADMIN_PROGRAMA_*``). Sin ella el Administrador no vería
    los usuarios de Becas, y como ``asegurar_roles_becas`` usa
    ``permissions.set()``, una corrida del seed revertiría el traspaso de ``users.0020``.
    """
    # Las ``*.eliminar`` se excluyen a propósito: se tildan a mano desde Roles. El link
    # público y la importación entran por ``CAPS_EXTRA_ADMIN_BECAS``.
    excluidas = {"becas.campo", *CAPACIDADES_OPT_IN}
    finas = [c for c in rbac.codigos_de_capacidad() if c.startswith("becas.") and c not in excluidas]
    return finas + CAPS_EXTRA_ADMIN_BECAS + list(rbac.CAPS_ADMIN_PROGRAMA_USUARIOS)


ROLES_BECAS = {
    ROL_ADMIN: {
        "descripcion": "Acceso total al programa Becas: configuración, relevamientos y revisión.",
        "capacidades": _capacidades_admin_becas(),
    },
    ROL_COORDINADOR: {
        "descripcion": "Gestiona relevamientos y revisa formularios solo de sus segmentos asignados.",
        "capacidades": [
            "becas.usuario.territorial",
            "becas.segmento.ver",
            "becas.subsegmento.ver",
            "becas.requisito.ver",
            "becas.requisito.crear",
            # Cambio 334: corrige, reordena y borra los requisitos de sus segmentos.
            "becas.requisito.editar",
            "becas.convocatoria.ver",
            "becas.convocatoria.crear",
            "becas.convocatoria.editar",
            "becas.relevamiento.ver",
            "becas.relevamiento.crear",
            "becas.relevamiento.editar",
            "becas.revision.ver",
            "becas.revision.editar",
            # Cambio 334: sin validar la identidad no puede aprobar el caso.
            "becas.revision.identidad",
            "becas.cupo.ver",
            "becas.beneficiario.ver",
            "becas.beneficiario.editar",
            "becas.reportes.ver",
            "becas.reportes.exportar",
        ],
    },
    ROL_COORDINADOR_REGIONAL: {
        "descripcion": (
            "Opera únicamente los subsegmentos que tiene a cargo: convocatorias, relevamientos y "
            "territoriales, y consulta sus casos sin aprobarlos. Ve el segmento como contexto, pero no "
            "lo configura."
        ),
        "capacidades": [
            "becas.coordinador_regional",
            "becas.usuario.territorial",
            "becas.segmento.ver",
            "becas.subsegmento.ver",
            "becas.convocatoria.ver",
            "becas.convocatoria.crear",
            "becas.convocatoria.editar",
            "becas.relevamiento.ver",
            "becas.relevamiento.crear",
            "becas.relevamiento.editar",
            # Cambio 336: ve los casos de sus subsegmentos (bandeja, relevamiento y
            # detalle), sin ``revision.editar``: no aprueba, no rechaza ni edita.
            "becas.revision.ver",
            # Ve los beneficiarios con nombre y DNI desde Cupo; sin ``beneficiario.ver``
            # a propósito: con ella bajaría el CSV de convocatoria (Cambio 335).
            "becas.cupo.ver",
            "becas.reportes.ver",
            "becas.reportes.exportar",
        ],
    },
    ROL_REFERENTE: {
        "descripcion": "Asiste a un Coordinador y administra Territoriales de sus segmentos, sin pausar ni crear roles.",
        "capacidades": [
            "becas.referente",
            "becas.usuario.territorial",
            "becas.segmento.ver",
            "becas.subsegmento.ver",
            "becas.convocatoria.ver",
            "becas.relevamiento.ver",
            "becas.revision.ver",
            "becas.cupo.ver",
            "becas.reportes.ver",
            "becas.reportes.exportar",
        ],
    },
    ROL_TERRITORIAL: {
        "descripcion": "Opera la app de campo (sus relevamientos). Sin acceso al backoffice.",
        "capacidades": ["becas.campo"],
    },
}

# Adjuntos obligatorios fijos (no configurables). El CUIL lo autocompleta RENAPER
# y el CBU es opcional, por eso no se precargan acá.
ADJUNTOS_OBLIGATORIOS = [
    ("Foto DNI - Frente", 101),
    ("Foto DNI - Dorso", 102),
    ("Certificado de domicilio", 103),
    ("Constancia de estudios", 104),
    ("Convenio de confidencialidad / uso de imagen", 105),
]


# Única fuente de los datos con que nace el Programa Becas: la usan ``seed_becas`` y
# ``crear_programas`` (Cambio 104). Son los valores que ya tienen los ambientes:
# ``crear_programas`` corre después de ``seed_becas`` en el arranque y los imponía.
PROGRAMA_BECAS_DEFAULTS = {
    "nombre": "Becas",
    "tipo": Programa.TipoPrograma.BECAS,
    "descripcion": "Programa de Becas",
    "naturaleza": Programa.Naturaleza.PERSISTENTE,
    "estado": Programa.Estado.ACTIVO,
    "icono": "graduation-cap",
    "color": "#5059BC",
    "orden": 2,
}


def asegurar_programa_becas():
    """Devuelve la instancia genérica del Programa Becas (la crea si falta).

    Si ya existe no le toca nada: el estado, el nombre, el color y el orden se editan
    desde Configuración → Programas y el arranque no los revierte (Cambio 104).

    Si no hay programa con ``codigo="BECAS"`` pero sí alguno de tipo Becas, frena con
    ``CommandError`` en vez de crear un segundo programa: es un ambiente con datos
    inconsistentes y crear otro lo taparía en silencio (antes ``crear_programas``
    fallaba ruidosamente con ``MultipleObjectsReturned``).
    """
    programa = Programa.objects.filter(codigo=PROGRAMA_BECAS_CODIGO).first()
    if programa is None:
        otros = list(
            Programa.objects.filter(tipo=Programa.TipoPrograma.BECAS).values_list("codigo", flat=True).order_by("pk")
        )
        if otros:
            raise CommandError(
                f"No existe el programa con código «{PROGRAMA_BECAS_CODIGO}», pero hay programa(s) de tipo Becas "
                f"con otro código: {', '.join(otros)}. No se crea un segundo programa Becas: corregí el código del "
                f"programa existente a «{PROGRAMA_BECAS_CODIGO}» (o su tipo, si no es el programa Becas) y volvé a "
                "correr el arranque."
            )
        programa = Programa.objects.create(codigo=PROGRAMA_BECAS_CODIGO, **PROGRAMA_BECAS_DEFAULTS)
    # Evita conservar una instancia con PK obsoleta entre recreaciones de la
    # base de test o ejecuciones idempotentes del seed. Tolera un cache caído: esto corre
    # en el arranque del contenedor y un Redis inalcanzable no puede impedir que arranque
    # (ver `invalidar_programa_becas`).
    from programas.services.autorizacion import invalidar_programa_becas

    invalidar_programa_becas()
    return programa


def asegurar_adjuntos_obligatorios():
    """Crea las PreguntaGlobal tipo ARCHIVO obligatorias fijas (idempotente)."""
    creados = 0
    for texto, orden in ADJUNTOS_OBLIGATORIOS:
        _, created = PreguntaGlobal.objects.get_or_create(
            texto=texto,
            defaults={
                "tipo": TipoCampo.ARCHIVO,
                "opciones": None,
                "activo": True,
                "obligatorio": True,
                "orden": orden,
            },
        )
        creados += int(created)
    return creados


# Catálogo protegido (Cambio 58, D5): los bloques que antes eran fijos en el
# código pasan a ser requisitos generales agrupados y vinculados al legajo.
# Cada grupo: (clave, nombre, subtítulo, orden, condición por defecto, campos);
# cada campo: (origen, vínculo, etiqueta, obligatorio). El tipo y las opciones
# salen de VINCULOS_LEGAJO, nunca de acá.
# Cambio 67: el apoderado se le pide a **toda** persona que se inscribe, sin
# mirar la edad, así que el grupo nace sin condición por defecto y con sus cinco
# campos obligatorios. Antes nacía con «edad < 18» (RN-22 del Cambio 41). Una
# convocatoria puede volver a condicionarlo desde su constructor.
CONDICION_APODERADO = None
CATALOGO_PROTEGIDO = [
    (
        "datos_personales",
        "Datos personales",
        "Los datos de la persona que se inscribe.",
        0,
        None,
        [
            (OrigenRequisito.LEGAJO, "nombre", "Nombre", True),
            (OrigenRequisito.LEGAJO, "apellido", "Apellido", True),
            (OrigenRequisito.LEGAJO, "dni", "DNI", True),
            (OrigenRequisito.LEGAJO, "fecha_nacimiento", "Fecha de nacimiento", True),
            (OrigenRequisito.LEGAJO, "genero", "Sexo", True),
        ],
    ),
    (
        "contacto",
        "Contacto",
        "",
        1,
        None,
        [
            (OrigenRequisito.LEGAJO, "telefono", "Celular", True),
            (OrigenRequisito.LEGAJO, "email", "Correo electrónico", False),
        ],
    ),
    (
        "apoderado",
        "Apoderado",
        "Necesitamos los datos de un adulto responsable.",
        2,
        CONDICION_APODERADO,
        [
            (OrigenRequisito.PERSONA_VINCULADA, "nombre", "Nombre del apoderado", True),
            (OrigenRequisito.PERSONA_VINCULADA, "apellido", "Apellido del apoderado", True),
            (OrigenRequisito.PERSONA_VINCULADA, "dni", "DNI del apoderado", True),
            (OrigenRequisito.PERSONA_VINCULADA, "genero", "Sexo del apoderado", True),
            (OrigenRequisito.PERSONA_VINCULADA, "fecha_nacimiento", "Fecha de nacimiento del apoderado", True),
        ],
    ),
]
GRUPO_CUESTIONARIO = ("cuestionario", "Cuestionario social", "", 10)


def asegurar_catalogo_protegido():
    """Siembra los grupos protegidos con sus campos vinculados y manda al
    «Cuestionario social» toda pregunta que no tenga grupo. Idempotente: la
    identidad de un campo protegido es (origen, vínculo); el texto, el grupo y
    el orden se pueden haber cambiado desde el backoffice y no se pisan."""
    creados = 0
    ordenes_usados = set(PreguntaGlobal.objects.values_list("orden", flat=True))

    def orden_libre(desde):
        while desde in ordenes_usados:
            desde += 1
        ordenes_usados.add(desde)
        return desde

    for clave, nombre, subtitulo, orden, condicion, campos in CATALOGO_PROTEGIDO:
        grupo, _ = GrupoRequisito.objects.get_or_create(
            clave=clave,
            defaults={
                "nombre": nombre,
                "subtitulo": subtitulo,
                "orden": orden,
                "protegido": True,
                "condicion_defecto": condicion,
            },
        )
        if not grupo.protegido:
            grupo.protegido = True
            grupo.save(update_fields=["protegido", "modificado"])
        for indice, (origen, vinculo, etiqueta, obligatorio) in enumerate(campos):
            info = VINCULOS_LEGAJO[vinculo]
            _, created = PreguntaGlobal.objects.get_or_create(
                origen=origen,
                vinculo=vinculo,
                defaults={
                    "texto": etiqueta,
                    "tipo": info["tipo"],
                    "opciones": info["opciones"],
                    "grupo": grupo,
                    "protegido": True,
                    "obligatorio": obligatorio,
                    "activo": True,
                    "canal": CanalFormulario.AMBOS,
                    # Desde 1000: el rango bajo queda libre para las preguntas que
                    # carga el operador (el orden del catálogo es único, Cambio 23).
                    "orden": orden_libre(1000 + orden * 10 + indice + 1),
                },
            )
            creados += int(created)

    clave, nombre, subtitulo, orden = GRUPO_CUESTIONARIO
    cuestionario, _ = GrupoRequisito.objects.get_or_create(
        clave=clave, defaults={"nombre": nombre, "subtitulo": subtitulo, "orden": orden}
    )
    PreguntaGlobal.objects.filter(grupo__isnull=True).update(grupo=cuestionario)
    return creados


def asegurar_roles_becas(programa):
    """Crea/asegura los cinco roles del programa con sus capacidades (idempotente).

    Los roles se identifican por su **clave estable** (``RolMeta.clave``, OPS-06 fase 2)
    y solo caen al nombre canónico cuando todavía ninguna fila la tiene. Un rol que
    falta se crea activo, con su descripción y sus capacidades base. De un rol que ya
    existe solo se sincronizan las capacidades —quedan exactamente las base del código
    (Cambio 29) más las opt-in que el administrador le haya tildado (Cambio 104)— y el
    alcance (categoría Programa sobre Becas). **La descripción, el nombre y el estado
    activo no se tocan** (D-O06).

    Un rol renombrado desde Roles ya no se duplica: la clave lo sigue reconociendo y el
    nombre nuevo queda. Lo que la clave no puede arreglar hacia atrás es un rol
    renombrado **antes** de que ``users.0030`` corriera: ese quedó sin clave y el seed
    crea el canónico, como venía pasando. Es un paso del PM, no del código.

    Requiere que las ``Permission`` de las capacidades ``becas.*`` existan (las
    materializa ``migrate`` desde ``Capacidad.Meta.permissions``); por las dudas
    se aseguran con get_or_create, igual que en ``seed_rbac``.
    """
    ct = ContentType.objects.get_for_model(Capacidad)
    etiquetas = dict(rbac.todas_las_capacidades())  # codename -> etiqueta

    def _perm(codigo):
        codename = rbac.codename_de(codigo)
        perm, _ = Permission.objects.get_or_create(
            content_type=ct, codename=codename, defaults={"name": etiquetas.get(codename, codigo)}
        )
        return perm

    opt_in = [rbac.codename_de(c) for c in CAPACIDADES_OPT_IN]

    for clave, nombre in CLAVES_ROLES_BECAS.items():
        cfg = ROLES_BECAS[nombre]
        # Descripción, protegido y activo solo al crear la RolMeta: si existe, son del
        # ABM. La categoría y el programa sí se alinean, como las capacidades base: sin
        # ellos las capacidades becas.* no se evalúan contra el Programa Becas.
        group, meta, _ = asegurar_rol_sembrado(
            clave,
            nombre,
            {
                "descripcion": cfg["descripcion"],
                "categoria": rbac.CATEGORIA_PROGRAMA,
                "protegido": False,
                "activo": True,
                "programa": programa,
            },
        )
        if meta.categoria != rbac.CATEGORIA_PROGRAMA or meta.programa_id != programa.pk:
            meta.categoria = rbac.CATEGORIA_PROGRAMA
            meta.programa = programa
            meta.save(update_fields=["categoria", "programa"])
        conservar = set(group.permissions.filter(content_type=ct, codename__in=opt_in))
        group.permissions.set({_perm(c) for c in cfg["capacidades"]} | conservar)


class Command(BaseCommand):
    help = "Siembra el Programa Becas (programa genérico + adjuntos + roles RBAC). Idempotente."

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write(self.style.MIGRATE_HEADING("=== Seed Becas ===\n"))

        programa = asegurar_programa_becas()
        self.stdout.write(self.style.SUCCESS(f"  ✓ Programa: {programa.nombre} ({programa.codigo})"))

        creados = asegurar_adjuntos_obligatorios()
        self.stdout.write(
            self.style.SUCCESS(
                f"  ✓ Adjuntos obligatorios asegurados ({creados} nuevos, {len(ADJUNTOS_OBLIGATORIOS)} totales)"
            )
        )

        protegidos = asegurar_catalogo_protegido()
        self.stdout.write(
            self.style.SUCCESS(
                f"  ✓ Catálogo protegido asegurado ({protegidos} campos nuevos; "
                f"grupos {', '.join(c[1] for c in CATALOGO_PROTEGIDO)} + {GRUPO_CUESTIONARIO[1]})"
            )
        )

        asegurar_roles_becas(programa)
        self.stdout.write(self.style.SUCCESS(f"  ✓ Roles RBAC asegurados: {', '.join(ROLES_BECAS)}"))

        self.stdout.write(self.style.SUCCESS("\nSeed Becas completo."))
