"""
Motor de autorización por **capacidades** (RBAC) del backoffice.

Pieza única de autorización del sistema. Una "capacidad" (`modulo.accion`,
p. ej. ``ciudadano.ver``) es un ``django.contrib.auth.Permission`` real, anclado
al modelo ``users.Capacidad`` y tildado sobre cada Rol (``Group``) mediante
``group.permissions``. La fachada ``puede()`` traduce el código de capacidad al
identificador nativo ``"<app_label>.<codename>"`` y delega en ``user.has_perm``,
reusando el cache por request, el bypass de superusuario y la resolución
usuario→grupos→permisos que ya provee Django.

Reglas:
- La autorización resuelve **solo** por capacidad, nunca por nombre de grupo.
- ``is_superuser`` (activo) tiene bypass total (lo da ``User.has_perm``).
- El grupo ``Ciudadanos`` es un **marcador de identidad** del portal, no una
  capacidad de backoffice (ver :func:`es_ciudadano_portal`).
"""

from functools import wraps

from django.contrib.auth.models import Permission, User
from django.db import transaction
from django.db.models import Prefetch, Q, prefetch_related_objects

# App donde vive el modelo ancla ``Capacidad`` (define el app_label de los permisos).
APP_LABEL = "users"
# Su nombre en ``django_content_type`` (``users.Capacidad`` en minúsculas), para pedir el
# content type sin importar el modelo (ver :func:`_content_type_de_capacidad`).
MODELO_ANCLA = "capacidad"

# ---------------------------------------------------------------------------
# Catálogo curado de capacidades (fuente única: alimenta el seed, el árbol del
# ABM de Roles y el modelo ancla ``users.Capacidad``).
# Cada módulo: clave técnica, etiqueta visible y lista de (codigo, etiqueta).
# ---------------------------------------------------------------------------
CATALOGO = [
    {
        "modulo": "ciudadanos",
        "label": "Ciudadanos / Legajos",
        "tab": "general",
        "capacidades": [
            ("ciudadano.ver", "Ver ciudadanos y legajos"),
            ("ciudadano.crear", "Crear ciudadanos"),
            ("ciudadano.editar", "Editar ciudadanos"),
            ("ciudadano.sensible", "Ver datos sensibles"),
            # SEC-20 / D-20: descargar el padrón entero (~100k DNI) es otra cosa que
            # consultar una ficha. Se siembra a los roles que ya tienen
            # ``ciudadano.editar`` (users.0028).
            ("ciudadano.exportar", "Exportar el padrón de ciudadanos"),
        ],
    },
    {
        "modulo": "programas",
        "label": "Programas",
        "tab": "administracion",
        "alcance": "programa",  # módulo "de programa": sus capacidades se evalúan con alcance
        "capacidades": [
            ("programa.configurar", "Configurar programas"),
            ("programa.usuario.administrar", "Administrar los usuarios de su programa"),
            ("programa.rol.administrar", "Administrar los roles de su programa"),
        ],
    },
    {
        "modulo": "dispositivos",
        "label": "Dispositivos",
        "tab": "dispositivos",
        "alcance": "programa",
        "programas": ("DISPOSITIVOS",),
        "capacidades": [
            ("dispositivo.ver", "Ver dispositivos"),
            ("dispositivo.crear", "Crear dispositivos"),
            ("dispositivo.editar", "Editar dispositivos"),
            ("dispositivo.validar", "Validar dispositivos"),
            ("dispositivo.admitir", "Admitir personas en dispositivos"),
            ("dispositivo.egresar", "Registrar egresos de dispositivos"),
            # MVP v2, etapa 3 (#695): «Cargar novedades» del bloque Bitácora del mockup
            # P15. Separada de `admitir` porque cargar la bitácora del turno no es alojar
            # a nadie. `users.0036` la siembra en los roles que ya admiten.
            ("dispositivo.bitacora", "Cargar novedades en la bitácora del turno"),
            # Cambio 410: ver TODOS los dispositivos sin ser parte del Equipo. Solo lectura:
            # opera únicamente quien integra el Equipo del dispositivo o administra el programa.
            ("dispositivo.ver_todos", "Ver todos los dispositivos (solo lectura)"),
            # Sección «Edificios» del menú de Dispositivos (#1164). Separada de
            # `dispositivo.ver` para darla o quitarla por rol; `users.0048` la siembra en los
            # roles que ya ven dispositivos. `ver_todos` también la amplía a toda la red.
            ("edificio.ver", "Ver edificios"),
        ],
    },
    {
        # Relevamiento edilicio de Dispositivos (MVP v2, etapa 4 · #700). El modelo es
        # `InspeccionEdificio` porque «relevamiento» ya es de Becas (módulo
        # `relevamientos` y `becas_relevamientos`). Dos capacidades y no una porque son
        # dos personas distintas: quien asigna no carga, y el agente solo ve lo suyo.
        "modulo": "inspecciones",
        "label": "Relevamientos edilicios",
        "tab": "dispositivos",
        "alcance": "programa",
        "programas": ("DISPOSITIVOS",),
        "capacidades": [
            ("inspeccion.asignar", "Crear, asignar, reasignar y cancelar relevamientos edilicios"),
            ("inspeccion.relevar", "Cargar el resultado de los relevamientos edilicios asignados"),
            # Alta de agentes desde el modal de asignar (28-oct-2026). Operativa: la puede delegar
            # el admin del programa y NO abre el ABM de Usuarios (no está en
            # `CAPS_ENTRADA_ABM_USUARIOS`). Solo permite crear un usuario con el rol sembrado de agente.
            ("inspeccion.agente.crear", "Dar de alta agentes de relevamiento edilicio"),
        ],
    },
    {
        # Emergencia (PR 1 del módulo). ``recibir_kit`` va en un módulo propio y acotado a
        # DISPOSITIVOS, no en ``emergencia``: se evalúa con ``puede_operar_dispositivo``,
        # que mira los roles del programa Dispositivos y el Equipo del dispositivo. En un
        # módulo acotado a EMERGENCIA no se podría tildar en el rol de la guardia (SEC-06)
        # y nadie la tendría nunca.
        "modulo": "dispositivos_emergencia",
        "label": "Emergencia en el dispositivo",
        "tab": "dispositivos",
        "alcance": "programa",
        "programas": ("DISPOSITIVOS",),
        "capacidades": [
            ("emergencia.recibir_kit", "Confirmar la recepción de kits de emergencia en su dispositivo"),
        ],
    },
    {
        # Stock de insumos por edificio (análisis 010, RN-010-13). Módulo propio y acotado a DISPOSITIVOS por
        # el mismo motivo que ``dispositivos_emergencia``: se evalúan con ``puede_operar_edificio`` (Equipo del
        # dispositivo y alcance por edificio), así que tienen que poder tildarse en los roles de ese programa.
        # Cada acción exige además ``stock.ver`` sobre el mismo edificio; entregar exige ``ciudadano.ver``.
        # ``dispositivo.ver_todos`` amplía solo ``stock.ver``. Recibir kits sigue siendo
        # ``emergencia.recibir_kit``: la suma al stock es consecuencia de la recepción.
        "modulo": "dispositivos_stock",
        "label": "Stock de insumos",
        "tab": "dispositivos",
        "alcance": "programa",
        "programas": ("DISPOSITIVOS",),
        "capacidades": [
            ("stock.ver", "Ver el stock de insumos de sus edificios"),
            ("stock.entregar", "Entregar insumos a personas desde el stock de su edificio"),
            ("stock.ingresar", "Cargar ingresos manuales y traspasar stock entre edificios"),
            ("stock.ajustar", "Ajustar el stock de un edificio por conteo"),
        ],
    },
    {
        # Mesa de Emergencia. Las cinco se evalúan con alcance sobre el programa EMERGENCIA
        # (``programas.services.emergencia_programa.puede_en_programa_emergencia``) y solo
        # se pueden tildar en un rol de ese programa.
        "modulo": "emergencia",
        "label": "Emergencia",
        "tab": "emergencia",
        "alcance": "programa",
        "programas": ("EMERGENCIA",),
        "capacidades": [
            ("emergencia.relevar", "Relevar familias en campo (app de campo de Emergencia)"),
            ("emergencia.operar", "Operar la mesa de Emergencia (casos, derivaciones y entregas de kits)"),
            (
                "emergencia.supervisar",
                "Supervisar la mesa de Emergencia (tablero, reasignar casos y configuración)",
            ),
            # E8 (análisis 009, §3.2): las autoridades miran la situación sin operar la mesa.
            # Supervisar la implica (``puede_ver_situacion``); no es de campo.
            (
                "emergencia.ver_situacion",
                "Ver la situación de la emergencia (tablero estratégico y mapa, sin datos personales)",
            ),
            # Cambio 588: la supervisión corrige la mesa. Es propia: ni la guardia ni quien solo opera o supervisa
            # la tienen; el Administrador la recibe por la migración y cualquier otro rol la tilda el PM.
            (
                "emergencia.cerrar_reabrir",
                "Cerrar desde la mesa una familia alojada o un ingreso parcial, y reabrir un caso cerrado",
            ),
        ],
    },
    {
        "modulo": "relevamientos",
        "label": "Relevamientos",
        "tab": "general",
        "alcance": "programa",  # módulo "de programa": sus capacidades se evalúan con alcance
        "capacidades": [
            ("relevamiento.ver", "Ver relevamientos"),
            ("relevamiento.gestionar", "Gestionar relevamientos"),
        ],
    },
    {
        "modulo": "becas_admin",
        "label": "Becas — Administración",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",  # módulo "de programa": sus capacidades se evalúan con alcance
        "capacidades": [
            ("becas.programa.administrar", "Administrar el programa Becas (acceso total, asigna coordinadores)"),
            ("becas.usuario.territorial", "Crear y administrar territoriales de los segmentos coordinados"),
            ("becas.referente", "Operar como Referente dentro del alcance de su Coordinador"),
            ("becas.coordinador_regional", "Operar como Coordinador Regional dentro de su subsegmento asignado"),
            # La semilla se la da solo al rol «Becas — Administrador» (decisión del PM
            # del 17/10/2026, Cambio 332). En los otros roles sembrados un tilde a mano
            # se revierte en el próximo arranque. Aprueba casos en lote y los registra
            # en SIIS sin vuelta atrás.
            (
                "becas.programa.proceso_masivo",
                "Ejecutar el proceso masivo a SIIS (aprueba e informa altas en lote)",
            ),
            (
                "becas.programa.eliminar",
                "Eliminar programas (baja lógica en cascada: segmentos, convocatorias y relevamientos)",
            ),
        ],
    },
    {
        "modulo": "becas_segmentos",
        "label": "Becas — Segmentos",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.segmento.ver", "Ver segmentos"),
            ("becas.segmento.crear", "Crear segmentos"),
            ("becas.segmento.editar", "Editar segmentos (incluye activar/desactivar)"),
            ("becas.segmento.eliminar", "Eliminar segmentos (baja lógica en cascada: convocatorias y relevamientos)"),
        ],
    },
    {
        "modulo": "becas_subsegmentos",
        "label": "Becas — Subsegmentos",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.subsegmento.ver", "Ver subsegmentos"),
            ("becas.subsegmento.crear", "Crear subsegmentos"),
            ("becas.subsegmento.editar", "Editar subsegmentos (incluye eliminar)"),
        ],
    },
    {
        "modulo": "becas_requisitos",
        "label": "Becas — Requisitos",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.requisito.ver", "Ver requisitos nativos"),
            ("becas.requisito.crear", "Crear requisitos nativos"),
            ("becas.requisito.editar", "Editar requisitos nativos (incluye eliminar)"),
        ],
    },
    {
        "modulo": "becas_preguntas",
        "label": "Becas — Preguntas globales",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.pregunta.ver", "Ver preguntas globales (requisitos generales)"),
            ("becas.pregunta.crear", "Crear preguntas globales"),
            ("becas.pregunta.editar", "Editar preguntas globales (incluye activar/desactivar/eliminar)"),
        ],
    },
    {
        "modulo": "becas_coordinadores",
        "label": "Becas — Coordinadores",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.coordinador.ver", "Ver coordinadores asignados a segmentos"),
            ("becas.coordinador.crear", "Asignar coordinador a un segmento"),
            ("becas.coordinador.editar", "Desasignar coordinador de un segmento"),
        ],
    },
    {
        "modulo": "becas_convocatorias",
        "label": "Becas — Convocatorias",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            # Cambio 335: ver una convocatoria NO habilita sus CSV. Los baja quien administra
            # Becas o tiene ``becas.beneficiario.ver`` y ``becas.reportes.exportar``
            # (``programas.services.autorizacion.puede_exportar_convocatoria``).
            ("becas.convocatoria.ver", "Ver convocatorias"),
            ("becas.convocatoria.crear", "Crear convocatorias"),
            ("becas.convocatoria.editar", "Editar convocatorias (incluye activar/desactivar)"),
            ("becas.convocatoria.eliminar", "Eliminar convocatorias (baja lógica en cascada: relevamientos)"),
        ],
    },
    {
        "modulo": "becas_relevamientos",
        "label": "Becas — Relevamientos",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.relevamiento.ver", "Ver relevamientos de Becas"),
            ("becas.relevamiento.crear", "Crear relevamientos de Becas"),
            ("becas.relevamiento.editar", "Editar relevamientos (reasignar territorial, reprogramar)"),
            ("becas.relevamiento.publico", "Crear y ver relevamientos de formulario público (link de inscripción)"),
            ("becas.relevamiento.eliminar", "Eliminar relevamientos sin casos cargados (baja lógica)"),
            ("becas.relevamiento.importar", "Importar personas por Excel a un relevamiento"),
        ],
    },
    {
        "modulo": "becas_revision",
        "label": "Becas — Revisión",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.revision.ver", "Ver relevamientos en revisión y sus formularios"),
            ("becas.revision.editar", "Revisar formularios de Becas (iniciar, aprobar, rechazar, terminar)"),
            # Cambio 334: aprobar exige identidad validada, así que quien revisa sin
            # administrar el programa necesita esta salida (se siembra al Coordinador).
            (
                "becas.revision.identidad",
                "Validar la identidad de un caso: revalidar RENAPER, forzar identidad, validar padrón y corregir género",
            ),
        ],
    },
    {
        "modulo": "becas_cupo",
        "label": "Becas — Cupo",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.cupo.ver", "Ver ocupación y capacidad de cupo por segmento"),
        ],
    },
    {
        "modulo": "becas_beneficiarios",
        "label": "Becas — Beneficiarios",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.beneficiario.ver", "Ver beneficiarios, lista de espera y pendientes"),
            ("becas.beneficiario.editar", "Dar de baja, promover y agregar a lista de espera beneficiarios"),
        ],
    },
    {
        "modulo": "becas_reportes",
        "label": "Becas — Reportes",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.reportes.ver", "Ver reportes de Becas"),
            ("becas.reportes.exportar", "Exportar reportes de Becas"),
        ],
    },
    {
        "modulo": "becas_campo",
        "label": "Becas — Campo",
        "tab": "becas",
        "programas": ("BECAS",),  # SEC-06
        "alcance": "programa",
        "capacidades": [
            ("becas.campo", "Operar la app de campo de Becas (territorial)"),
        ],
    },
    {
        "modulo": "conversaciones",
        "label": "Conversaciones",
        "tab": "general",
        "capacidades": [
            ("conversacion.operar", "Operar conversaciones"),
            ("conversacion.configurar", "Configurar conversaciones"),
            ("conversacion.metricas", "Ver métricas de conversaciones"),
        ],
    },
    {
        "modulo": "dashboard",
        "label": "Dashboard",
        "tab": "general",
        "capacidades": [
            ("dashboard.ver", "Ver dashboard"),
        ],
    },
    {
        "modulo": "reportes",
        "label": "Reportes",
        "tab": "general",
        "capacidades": [
            ("reporte.ver", "Ver reportes"),
        ],
    },
    {
        # Mapa de Google Maps (`/mapa/`). Global, sin alcance de programa: las capas que
        # muestra (dispositivos, edificios, casos de Emergencia) se tienen que filtrar
        # además con la capacidad de lectura de cada módulo: `mapa.ver` no abre datos que
        # el usuario no pudiera ver por otro lado.
        "modulo": "mapa",
        "label": "Mapa",
        "tab": "general",
        "capacidades": [
            ("mapa.ver", "Ver el mapa"),
            ("mapa.editar", "Agregar, mover y eliminar puntos del mapa"),
        ],
    },
    {
        # Campañas de correo masivo (análisis 007). Global, sin alcance de programa.
        # Enviar va separado de gestionar a propósito: el envío no se deshace y
        # conviene poder dárselo a menos gente que el armado (RN-007-12).
        "modulo": "notificaciones",
        "label": "Notificaciones",
        "tab": "general",
        "capacidades": [
            ("notificacion.ver", "Ver campañas de correo y su resultado"),
            ("notificacion.gestionar", "Crear, editar, duplicar y eliminar campañas de correo, y mandar pruebas"),
            ("notificacion.enviar", "Enviar, detener y reanudar campañas de correo"),
        ],
    },
    {
        "modulo": "configuracion",
        "label": "Configuración (geografía)",
        "tab": "administracion",
        "capacidades": [
            ("config.ver", "Ver configuración"),
            ("config.administrar", "Administrar configuración"),
        ],
    },
    {
        "modulo": "sistema",
        "label": "Sistema",
        "tab": "administracion",
        "capacidades": [
            ("usuario.administrar", "Administrar usuarios"),
            ("rol.administrar", "Administrar roles"),
        ],
    },
]

# Alcance de un Rol (``RolMeta.categoria``; el nombre de la columna se conserva).
# Los valores guardados NO cambian de string: ``Backoffice`` es el alcance «Global» y
# ``Programa`` el de «De un programa» (lo acota ``RolMeta.programa``). ``Portal`` es solo
# interno: marca el grupo ``Ciudadanos`` y nunca se ofrece en un combo ni en un filtro.
CATEGORIA_BACKOFFICE = "Backoffice"
CATEGORIA_PORTAL = "Portal"
CATEGORIA_PROGRAMA = "Programa"
# Los que un operador puede elegir/filtrar, en el orden en que se muestran.
CATEGORIAS_ROL = [
    CATEGORIA_BACKOFFICE,
    CATEGORIA_PROGRAMA,
]
# Todo lo que puede haber guardado, para agrupar listados (``Portal`` incluido).
CATEGORIAS_ROL_TODAS = CATEGORIAS_ROL + [CATEGORIA_PORTAL]
ETIQUETAS_CATEGORIA = {
    CATEGORIA_BACKOFFICE: "Global",
    CATEGORIA_PROGRAMA: "De un programa",
    CATEGORIA_PORTAL: "Portal (identidad ciudadana)",
}
CATEGORIAS_ROL_CHOICES = [(c, ETIQUETAS_CATEGORIA[c]) for c in CATEGORIAS_ROL]
# Para el modelo: incluye ``Portal``, que existe en la base pero no se ofrece.
CATEGORIAS_ROL_MODELO_CHOICES = CATEGORIAS_ROL_CHOICES + [(CATEGORIA_PORTAL, ETIQUETAS_CATEGORIA[CATEGORIA_PORTAL])]

# Metadatos de los tabs para el ABM de Roles (panel de capacidades).
TABS_CAPACIDADES = [
    {"id": "general", "label": "General", "icon": "fa-table-columns"},
    {"id": "administracion", "label": "Administración", "icon": "fa-gear"},
    {"id": "becas", "label": "Becas", "icon": "fa-graduation-cap"},
    {"id": "dispositivos", "label": "Dispositivos", "icon": "fa-building"},
    {"id": "emergencia", "label": "Emergencia", "icon": "fa-life-ring"},
]

# Capacidades que dan acceso de administración del propio RBAC (para auto-protección).
CAPS_ADMINISTRACION = ("usuario.administrar", "rol.administrar")

# Capacidades que, en un rol con ``RolMeta.programa`` seteado, acotan a su portador
# a administrar ESE programa. Van separadas por ABM: se puede dar la gestión de
# usuarios del programa sin la de sus roles, y viceversa.
#
# Acá solo van capacidades **transversales**: ningún programa confiere este alcance
# con su propia capacidad paraguas. Así un programa nuevo delega la gestión de sus
# usuarios y roles tildando estas dos, sin inventar una capacidad propia, y se le
# puede quitar sin desarmarle el rol.
#
# Quedaron afuera a propósito:
# - ``programa.configurar``: habilita el wizard global de programas (crear/editar
#   cualquiera), que es potestad de sistema y no un alcance acotado.
# - ``becas.programa.administrar``: es la paraguas del dominio Becas (reportes,
#   RENAPER, pausas, alta de coordinadores). Confería además este alcance, lo que
#   hacía imposible quitarle los ABM al Administrador de Becas sin vaciarle el rol.
#   La migración ``users.0020`` le pasó estas dos a los roles que la tenían.
CAPS_ADMIN_PROGRAMA_USUARIOS = ("programa.usuario.administrar",)
CAPS_ADMIN_PROGRAMA_ROLES = ("programa.rol.administrar",)

# Unión de ambas: "administra algo de este programa". La usa el check de "no dejar
# un programa sin administrador", que no distingue de qué ABM se trata.
CAPS_ADMIN_PROGRAMA = tuple(dict.fromkeys(CAPS_ADMIN_PROGRAMA_USUARIOS + CAPS_ADMIN_PROGRAMA_ROLES))

# Capacidades que abren cada ABM. Se derivan del alcance para que la puerta y el
# alcance no puedan quedar desalineados (entrar y no ver nada, o al revés).
CAPS_ENTRADA_ABM_USUARIOS = ("usuario.administrar", *CAPS_ADMIN_PROGRAMA_USUARIOS, "becas.usuario.territorial")
CAPS_ENTRADA_ABM_ROLES = ("rol.administrar", *CAPS_ADMIN_PROGRAMA_ROLES)

# SEC-36 · Puerta del catálogo de programas (`/configuracion/programas/`), que
# estaba con solo `login_required`: cualquier cuenta de backoffice —incluida una
# recién creada y sin rol— veía el nombre, el código, la subsecretaría y el estado
# de todos los programas del organismo. Las tres son las capacidades que ya
# existen para esa pantalla: la del wizard que sale de ahí (`programa.configurar`)
# y las dos de la sección Configuración, que es donde vive el catálogo. No se
# inventa ninguna, así que ningún rol sembrado pierde lo que tenía.
CAPS_ENTRADA_PROGRAMAS = ("programa.configurar", "config.ver", "config.administrar")

# Nombre del rol protegido y del marcador de identidad del portal.
ROL_ADMINISTRADOR = "Administrador"
# Identidad estable del rol Administrador (``RolMeta.clave``): el nombre se puede renombrar desde el ABM.
CLAVE_ROL_ADMINISTRADOR = "sistema.administrador"
GRUPO_CIUDADANO_PORTAL = "Ciudadanos"

#: Único programa cuyo dominio evalúa ``programa.configurar`` **con alcance**
#: (``programas.services.dispositivos.puede_configurar_dispositivos``). Por eso es el
#: único donde un admin de programa puede delegarla (SEC-07). Vive acá y no en
#: ``programas`` porque ``core`` no puede importar esa app.
CODIGO_PROGRAMA_DISPOSITIVOS = "DISPOSITIVOS"

#: Programa de la mesa de Emergencia. Las capacidades del módulo ``emergencia`` se evalúan
#: con alcance sobre este programa (RU-7). Vive acá por el mismo motivo que el de arriba.
CODIGO_PROGRAMA_EMERGENCIA = "EMERGENCIA"


class SinAdministradorError(Exception):
    """La operación dejaría al sistema sin ningún usuario que pueda administrar."""


class SinAdministradorProgramaError(SinAdministradorError):
    """La operación dejaría a un **programa** sin ningún administrador.

    Subclase de :class:`SinAdministradorError` para que los ``except`` ya
    existentes la sigan capturando.
    """


# ---------------------------------------------------------------------------
# Catálogo: helpers de traducción código ↔ permiso Django
# ---------------------------------------------------------------------------
def codename_de(codigo):
    """``"ciudadano.ver"`` -> ``"ciudadano_ver"`` (codename Django)."""
    return codigo.replace(".", "_")


def perm_de(codigo):
    """``"ciudadano.ver"`` -> ``"users.ciudadano_ver"`` (identificador ``has_perm``)."""
    return f"{APP_LABEL}.{codename_de(codigo)}"


def todas_las_capacidades():
    """Lista plana ``[(codename, etiqueta), ...]`` para ``Capacidad.Meta.permissions``."""
    return [(codename_de(codigo), etiqueta) for modulo in CATALOGO for (codigo, etiqueta) in modulo["capacidades"]]


def codigos_de_capacidad():
    """Lista de códigos de capacidad (``"ciudadano.ver"``...)."""
    return [codigo for modulo in CATALOGO for (codigo, _etiqueta) in modulo["capacidades"]]


def codigos_de_programa():
    """Códigos de capacidad de los módulos "de programa" (``alcance == "programa"``).

    Estas son las únicas capacidades que se evalúan con alcance de Programa; el
    resto son globales y el parámetro ``programa`` las ignora (ver :func:`puede`).
    """
    return {
        codigo
        for modulo in CATALOGO
        if modulo.get("alcance") == "programa"
        for (codigo, _etiqueta) in modulo["capacidades"]
    }


def es_codigo_de_programa(codigo):
    """¿La capacidad ``codigo`` pertenece a un módulo "de programa"?"""
    return codigo in codigos_de_programa()


def capacidades_de_grupo(group):
    """Códigos de capacidad (``"ciudadano.ver"``...) que tiene tildados un rol."""
    codenames = set(group.permissions.values_list("codename", flat=True))
    return [c for c in codigos_de_capacidad() if codename_de(c) in codenames]


def _modulo_asignable_en_programa(modulo, programa):
    """Indica si un módulo de programa puede asignarse en ``programa``.

    Los módulos sin una lista ``programas`` conservan la compatibilidad: están
    disponibles en todos los programas. Los módulos especializados evitan que
    un administrador de Becas otorgue capacidades de Dispositivos por error.

    **SEC-06:** los trece módulos ``becas_*`` declaran ``"programas": ("BECAS",)``.
    Sin eso, el árbol del ABM le ofrecía ``becas.programa.administrar`` al admin de
    roles de **Dispositivos**, que se la tildaba a un rol de su programa y bajaba el
    padrón con DNI de cualquier convocatoria de Becas (los gates de los exports
    evaluaban la capacidad **sin** alcance). Lo que se cierra acá es que se pueda
    **otorgar**; lo que ya estaba otorgado lo quita ``users.0031``, y que los gates
    la evalúen con alcance es el cambio de los exports, el masivo y RENAPER.

    El módulo ``relevamientos`` (``relevamiento.ver`` / ``relevamiento.gestionar``)
    queda sin lista a propósito: la ficha lo dejaba sujeto a que el PM confirmara
    que es solo de Becas y hoy no lo consume ninguna vista, solo un templatetag.
    Acotarlo sin esa confirmación sería sacarle una capacidad a un rol por una
    suposición.
    """

    codigos_programa = modulo.get("programas")
    return not codigos_programa or programa is None or getattr(programa, "codigo", programa) in codigos_programa


#: Etiquetas ampliadas que se dibujan **solo al renderizar** el árbol, por programa del rol.
#: No tocan ``CATALOGO``: el ``AlterModelOptions`` de ``users.Capacidad`` declara el nombre de
#: cada permiso, así que cambiarlo ahí genera migración y cambia el texto para todos.
ETIQUETAS_POR_PROGRAMA = {
    CODIGO_PROGRAMA_DISPOSITIVOS: {
        "programa.configurar": (
            "Configurar programas (en Dispositivos: tipos, formularios y alcance total sobre las instituciones)"
        ),
    },
}


def _etiqueta_para_programa(codigo, etiqueta, programa):
    """La etiqueta de ``codigo`` tal como se muestra en un rol de ``programa`` (o la original)."""
    codigo_programa = getattr(programa, "codigo", programa)
    return ETIQUETAS_POR_PROGRAMA.get(codigo_programa, {}).get(codigo, etiqueta)


def arbol_capacidades(codigos_activos=(), solo_programa=False, programa=None, permitidas=None, programa_etiquetas=None):
    """Catálogo agrupado por módulo, marcando las capacidades activas.

    Estructura lista para renderizar el árbol del ABM de Roles::

        [{"modulo", "label", "capacidades": [{"codigo", "label", "checked"}]}]

    Con ``solo_programa=True`` se limita a los módulos "de programa"
    (``alcance == "programa"``). Si también se informa ``programa``, excluye
    los módulos especializados para otros programas. ``permitidas`` recorta a un
    conjunto de códigos concreto (lo que el operador puede delegar: ver
    :func:`capacidades_delegables`) y deja afuera los módulos que quedan vacíos. El
    default es retrocompatible: devuelve el catálogo completo.

    Las etiquetas se ajustan al programa del rol (:data:`ETIQUETAS_POR_PROGRAMA`): el de
    ``programa_etiquetas`` o, si no viene, el de ``programa``. Se separan porque ``programa``
    además **filtra módulos** y un admin global, que ve todos, igual edita un rol de un programa.
    """
    activos = set(codigos_activos)
    programa_etiquetas = programa if programa_etiquetas is None else programa_etiquetas
    modulos = []
    for modulo in CATALOGO:
        if solo_programa and modulo.get("alcance") != "programa":
            continue
        if not _modulo_asignable_en_programa(modulo, programa):
            continue
        capacidades = [
            {
                "codigo": codigo,
                "label": _etiqueta_para_programa(codigo, etiqueta, programa_etiquetas),
                "checked": codigo in activos,
            }
            for (codigo, etiqueta) in modulo["capacidades"]
            if permitidas is None or codigo in permitidas
        ]
        if not capacidades:
            continue
        modulos.append(
            {
                "modulo": modulo["modulo"],
                "label": modulo["label"],
                "alcance": modulo.get("alcance"),
                "capacidades": capacidades,
            }
        )
    return modulos


def capacidades_de_programa_asignables(programa):
    """Códigos "de programa" que el catálogo permite tildar en un rol de ``programa``.

    Es el techo del ABM para un admin de programa: los módulos con ``alcance``
    ``programa``, salteando los especializados en **otro** programa (SEC-06).
    """
    return {
        codigo
        for modulo in arbol_capacidades(solo_programa=True, programa=programa)
        for codigo in (c["codigo"] for c in modulo["capacidades"])
    }


def capacidades_fuera_del_programa(programa):
    """Capacidades "de programa" que **no** corresponden a un rol de ``programa``.

    Es el complemento de :func:`capacidades_de_programa_asignables` dentro de
    :func:`codigos_de_programa`: para un rol de DISPOSITIVOS son los trece módulos
    ``becas_*``. Con ``programa=None`` —un rol que no es de
    programa— es el conjunto vacío: ahí no hay contra qué comparar y un rol global puede
    tener cualquier capacidad.

    Lo usa el guardado del ABM para que **mover** un rol de programa no le deje las
    capacidades del anterior (es la misma limpieza que hizo ``users.0031`` de una vez).
    """
    return codigos_de_programa() - capacidades_de_programa_asignables(programa)


def capacidades_no_delegables(programa):
    """Capacidades que un admin **de programa** no puede repartir, ni tildando ni en un rol.

    Son las que convierten a su portador en administrador —de los ABM del programa
    (:data:`CAPS_ADMIN_PROGRAMA`) o del sistema entero
    (:data:`CAPS_ADMINISTRACION`)— y ``programa.configurar``, que habilita el wizard de
    programas y es potestad de sistema (SEC-07).

    DISPOSITIVOS es la excepción de ``programa.configurar``: es el único programa que la
    evalúa **con alcance** (``puede_configurar_dispositivos``), así que ahí delegarla no
    sale del programa.

    Delegar la administración es lo que rompe la separación del Cambio 20: quien solo
    administra roles se tildaba ``programa.usuario.administrar`` sobre su propio rol y se
    quedaba con las dos puntas, y quien solo administraba usuarios se asignaba un rol que
    traía ``programa.rol.administrar`` (G1b-02). Eso vuelve al rol **global**.
    """
    bloqueadas = set(CAPS_ADMIN_PROGRAMA) | set(CAPS_ADMINISTRACION)
    if getattr(programa, "codigo", programa) != CODIGO_PROGRAMA_DISPOSITIVOS:
        bloqueadas.add("programa.configurar")
    return bloqueadas


def capacidades_delegables(programa):
    """Capacidades que un operador **no global** puede tildar en un rol de ``programa``.

    Fuente única de la regla: la consultan el árbol que dibuja el ABM de Roles, el
    ``clean`` del formulario y el servicio que guarda (para no pisar lo que el operador
    no ve, G1b-06).

    Es el techo del catálogo para ese programa (:func:`capacidades_de_programa_asignables`,
    que desde SEC-06 ya no ofrece los módulos ``becas_*`` fuera de Becas) **menos**
    :func:`capacidades_no_delegables`.

    **Desvío de la ficha, a propósito.** G1b-02 proponía además recortar a «lo que el
    operador tiene en ese programa». Medido contra el ABM real, eso lo rompe: un rol con
    ``programa.rol.administrar`` y nada más —que es exactamente como lo arma el Cambio
    20— quedaba sin poder crear un rol con una sola capacidad, y un admin de los usuarios
    de un programa no podía asignar ningún rol operativo del suyo. Y no compra
    seguridad: quien administra los dos ABM de su programa ya puede fabricar un rol y
    asignárselo, así que el recorte solo movía el trámite. Lo que sí escala —salir del
    programa o volverse administrador— lo cierran el catálogo de SEC-06, esta lista y
    ``puede_editar_rol`` (nadie no global edita su propio rol).

    El admin **global** no pasa por acá: puede tildar todo el catálogo.
    """
    return capacidades_de_programa_asignables(programa) - capacidades_no_delegables(programa)


def puede_asignar_capacidades(programa, codigos):
    """¿Un operador **no global** puede asignar un rol que otorga ``codigos``? (G1b-02).

    Un rol es un paquete: el combo del ABM de Usuarios ofrecía todos los roles del
    programa sin mirar qué otorgaban, así que quien solo administraba *usuarios* se
    asignaba el rol de al lado —que traía ``programa.rol.administrar``— y se quedaba con
    las dos puntas. Es la misma lista que no se puede tildar a mano.
    """
    return not (set(codigos) & capacidades_no_delegables(programa))


def arbol_por_tabs(codigos_activos=(), solo_programa=False, programa=None, permitidas=None, programa_etiquetas=None):
    """Catálogo agrupado por tab para el panel de capacidades del ABM de Roles.

    Devuelve la lista de tabs definida en :data:`TABS_CAPACIDADES`, cada una con
    los módulos que le corresponden y las capacidades marcadas según
    ``codigos_activos``. Los tabs sin módulos no se devuelven (un admin de programa no ve solapas vacías).

    Con ``solo_programa=True`` solo incluye módulos con ``alcance == "programa"``.
    ``programa`` aplica la misma restricción de módulos especializados que
    :func:`arbol_capacidades` (y ``programa_etiquetas``, igual que ahí).
    """
    activos = set(codigos_activos)
    programa_etiquetas = programa if programa_etiquetas is None else programa_etiquetas
    tabs = {t["id"]: {"id": t["id"], "label": t["label"], "icon": t["icon"], "modulos": []} for t in TABS_CAPACIDADES}
    for modulo in CATALOGO:
        if solo_programa and modulo.get("alcance") != "programa":
            continue
        if not _modulo_asignable_en_programa(modulo, programa):
            continue
        tab_id = modulo.get("tab", "general")
        if tab_id not in tabs:
            continue
        capacidades = [
            {
                "codigo": codigo,
                "label": _etiqueta_para_programa(codigo, etiqueta, programa_etiquetas),
                "checked": codigo in activos,
            }
            for (codigo, etiqueta) in modulo["capacidades"]
            if permitidas is None or codigo in permitidas
        ]
        if not capacidades:
            continue
        tabs[tab_id]["modulos"].append(
            {"modulo": modulo["modulo"], "label": modulo["label"], "capacidades": capacidades}
        )
    return [t for t in tabs.values() if t["modulos"]]


# ---------------------------------------------------------------------------
# Núcleo de autorización
# ---------------------------------------------------------------------------
def _filas_de_capacidad(user):
    """``(codename, programa del rol)`` de los roles **activos** del usuario.

    Una sola consulta por request para todos los alcances. Cada fila empareja la
    capacidad con el programa de **su propio** rol, que es justo lo que exige la regla
    del ``filter`` único documentada en :func:`_capacidades_activas_en_programa`: nada
    se cuela de otro programa. El ``order_by()`` vacío saca el orden por defecto de
    ``Permission``, que agregaba un join a ``django_content_type`` y dos columnas al
    ``DISTINCT`` sin aportar nada.
    """
    filas = getattr(user, "_caps_filas_cache", None)
    if filas is None:
        filas = tuple(
            Permission.objects.filter(group__user=user, group__meta__activo=True)
            .values_list("codename", "group__meta__programa_id")
            .order_by()
            .distinct()
        )
        user._caps_filas_cache = filas
    return filas


def _capacidades_activas(user):
    """Set de códigos de capacidad **efectivos** del usuario.

    Solo cuentan las capacidades otorgadas por roles **activos** (un rol
    desactivado deja de surtir efecto, aunque el usuario lo conserve asignado).
    El superusuario activo tiene todas; el inactivo, ninguna. Se cachea por
    request en el propio objeto ``user`` (una sola query por request).
    """
    cache = getattr(user, "_caps_activas_cache", None)
    if cache is not None:
        return cache
    if not getattr(user, "is_active", False):
        cache = frozenset()
    elif user.is_superuser:
        cache = frozenset(codigos_de_capacidad())
    else:
        codenames = {codename for codename, _programa in _filas_de_capacidad(user)}
        cache = frozenset(c for c in codigos_de_capacidad() if codename_de(c) in codenames)
    user._caps_activas_cache = cache
    return cache


def _capacidades_activas_en_programa(user, programa):
    """Set de códigos "de programa" efectivos del usuario **para un Programa**.

    Cuentan los roles **activos** del usuario cuyo ``RolMeta.programa`` es el
    programa indicado **o** es nulo (roles globales que igual tengan la
    capacidad — RN-3). Superusuario activo tiene todas; inactivo, ninguna. Se
    cachea por request y por programa en ``user._caps_programa_cache``.
    """
    programa_pk = getattr(programa, "pk", programa)
    cache = getattr(user, "_caps_programa_cache", None)
    if cache is None:
        cache = {}
        user._caps_programa_cache = cache
    if programa_pk in cache:
        return cache[programa_pk]

    de_programa = codigos_de_programa()
    if not getattr(user, "is_active", False):
        resultado = frozenset()
    elif user.is_superuser:
        resultado = frozenset(de_programa)
    else:
        # IMPORTANTE: cada fila trae la capacidad junto con el programa de la MISMA fila
        # de Group (el rol que tiene la capacidad debe ser, él mismo, del programa X o
        # global, y del usuario, y activo). Filtrar en dos pasos sobre ``group`` crearía
        # joins separados y daría falsos positivos (p. ej. una cap de otro programa "se
        # cuela" porque un rol global cualquiera la tiene). Por eso el filtro por programa
        # se aplica sobre la fila ya emparejada, no en otra consulta.
        codenames = {
            codename
            for codename, programa_del_rol in _filas_de_capacidad(user)
            if programa_del_rol is None or programa_del_rol == programa_pk
        }
        resultado = frozenset(c for c in de_programa if codename_de(c) in codenames)
    cache[programa_pk] = resultado
    return resultado


def puede(user, codigo, programa=None):
    """¿El usuario tiene la capacidad ``codigo`` (p. ej. ``"ciudadano.ver"``)?

    Resuelve **solo por roles activos**: superusuario activo siempre pasa;
    usuario inactivo, anónimo o cuyo único rol está desactivado, nunca.

    ``programa`` (opcional) acota la evaluación cuando ``codigo`` es de un módulo
    "de programa": solo cuentan los roles con ``RolMeta.programa`` igual a ese
    programa (o globales que tengan la capacidad). **Retrocompatible:** con
    ``programa=None`` —y para capacidades globales, que ignoran el alcance— el
    resultado es idéntico al comportamiento histórico.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if programa is None or not es_codigo_de_programa(codigo):
        return codigo in _capacidades_activas(user)
    return codigo in _capacidades_activas_en_programa(user, programa)


def puede_alguna(user, codigos, programa=None):
    """¿Tiene al menos una de las capacidades indicadas? (con alcance opcional)."""
    return any(puede(user, c, programa=programa) for c in codigos)


def puede_sin_programa(user, codigo):
    """¿Tiene la capacidad por un rol **sin programa**? (SEC-07).

    ``puede(user, codigo)`` sin alcance contesta «la tiene por algún rol», y para
    una capacidad de módulo "de programa" eso incluye los roles acotados a **otro**
    programa: el admin de roles de Becas se tildaba ``programa.configurar`` en un rol
    de Becas y editaba el wizard de Dispositivos. ``puede(user, codigo,
    programa=X)`` tampoco sirve para la pregunta de las acciones **globales** (crear
    un programa, que todavía no tiene pk): ahí cuenta solo el rol global.

    Esta es esa tercera pregunta: la capacidad tiene que venir de un rol cuyo
    ``RolMeta.programa`` sea nulo —categorías Backoffice y Sistema—. Superusuario
    activo pasa; usuario inactivo o anónimo, no.

    Para capacidades **globales** (módulos sin ``alcance``) el resultado coincide
    con ``puede``: esos roles no acotan nada, pero la respuesta sigue siendo
    «¿la tiene un rol sin programa?», que es lo que se quiere preguntar.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if not getattr(user, "is_active", False):
        return False
    if user.is_superuser:
        return codigo in codigos_de_capacidad()
    objetivo = codename_de(codigo)
    return any(
        codename == objetivo and programa_del_rol is None for codename, programa_del_rol in _filas_de_capacidad(user)
    )


def nombres_de_grupos(user):
    """Nombres de grupos del usuario, cacheados durante la solicitud actual."""
    cache = getattr(user, "_group_names_cache", None)
    if cache is None:
        prefetched = getattr(user, "_prefetched_objects_cache", {})
        groups = prefetched.get("groups")
        if groups is None:
            prefetch_related_objects(
                [user],
                Prefetch("groups", queryset=user.groups.model.objects.order_by("pk")),
            )
            groups = user._prefetched_objects_cache["groups"]
        cache = tuple(group.name for group in groups)
        user._group_names_cache = cache
    return cache


def es_ciudadano_portal(user):
    """¿El usuario es un ciudadano del portal? (marcador de identidad, no capacidad).

    Se cachea por request. El middleware del portal y ``ciudadano_required`` lo
    usan para separar identidad-de-portal de las capacidades del backoffice.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    cache = getattr(user, "_es_ciudadano_portal", None)
    if cache is None:
        cache = GRUPO_CIUDADANO_PORTAL in nombres_de_grupos(user)
        user._es_ciudadano_portal = cache
    return cache


#: Las capacidades que solo se ejercen desde la app de campo (D-26/SEC-26): el territorial de
#: Becas, el agente del relevamiento edilicio de Dispositivos (MVP v2, task 38) y el agente
#: territorial de Emergencia (Formulario 1). Quien tiene alguna de estas **y nada más** nunca
#: pisa el backoffice: el login web lo rechaza, el alta le exige correo y la clave le llega
#: como link de reseteo. Las tres son de módulos «de programa», pero el `CATALOGO` solo las
#: deja otorgar en su programa (SEC-06), así que acá se preguntan sin alcance, como siempre
#: se preguntó ``becas.campo``.
CAPACIDADES_DE_CAMPO = frozenset({"becas.campo", "inspeccion.relevar", "emergencia.relevar"})


def es_solo_campo(user):
    """¿El usuario solo existe para la app de campo? (:data:`CAPACIDADES_DE_CAMPO` y nada más).

    Es la misma pregunta que el login web responde para rechazarlo
    (``territorial_mobile_only``) y la que decide, en el alta, si las credenciales
    viajan como clave provisoria o como **link de reseteo** (D-26 de la auditoría
    oct-2026): a esta persona el backoffice nunca le va a pedir que cambie la
    clave, porque nunca va a pisar una pantalla del backoffice. Estaba escrita en
    un solo lugar y ahora la consultan dos.
    """
    if not puede_alguna(user, sorted(CAPACIDADES_DE_CAMPO)):
        return False
    return not puede_alguna(user, [c for c in codigos_de_capacidad() if c not in CAPACIDADES_DE_CAMPO])


def roles_solo_campo(grupos):
    """La misma pregunta que :func:`es_solo_campo`, pero sobre roles sueltos.

    En el **alta** el usuario todavía no existe —ni tiene grupos— y el formulario
    necesita saber si lo que está por crear es un usuario de campo: de eso depende
    que le exija el correo, porque a él la clave se le entrega por el link de
    reseteo y por ninguna otra vía (D-26 (b)).

    No hay bypass de superusuario acá: un rol no vuelve superusuario a nadie.
    """
    from django.contrib.auth.models import Permission

    grupos = [g for g in grupos if getattr(g, "pk", None)]
    if not grupos:
        return False
    codenames = set(Permission.objects.filter(group__in=grupos).values_list("codename", flat=True))
    if not codenames & {codename_de(c) for c in CAPACIDADES_DE_CAMPO}:
        return False
    otras = {codename_de(c) for c in codigos_de_capacidad() if c not in CAPACIDADES_DE_CAMPO}
    return not (codenames & otras)


# ---------------------------------------------------------------------------
# Enforcement: decorador (FBV) y mixin (CBV)
# ---------------------------------------------------------------------------
MENSAJE_SIN_PERMISOS = "No tiene permisos para realizar esta acción."


def _respuesta_sin_permiso(request, redirect_to):
    """Respuesta para un usuario autenticado sin la capacidad requerida.

    En una petición AJAX (modales con fetch) el redirect tradicional termina
    devolviendo el HTML del inicio y el front lo muestra como "Ocurrió un
    error": acá se responde JSON 403 con el motivo real para que el toast
    distinga un problema de permisos de un error del sistema. En navegación
    normal se mantiene el redirect con mensaje.
    """
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        from django.http import JsonResponse

        return JsonResponse({"ok": False, "message": MENSAJE_SIN_PERMISOS}, status=403)
    from django.contrib import messages
    from django.shortcuts import redirect

    messages.error(request, "No tiene permisos para acceder a esta sección.")
    return redirect(redirect_to)


#: Nombre público: una vista que resuelve el alcance **adentro** (porque necesita el
#: objeto para saber contra qué evaluar) tiene que poder contestar lo mismo que el
#: decorador, o el 403 de una pantalla no se parece al de la de al lado (SEC-07).
respuesta_sin_permiso = _respuesta_sin_permiso


def requiere(*codigos, redirect_to="core:inicio"):
    """Decorador para FBV: exige al menos una de las capacidades indicadas.

    No autenticado -> login. Autenticado sin capacidad -> redirect con mensaje
    (o JSON 403 si la petición es AJAX).
    Reemplaza a ``core.decorators.group_required`` (por nombre de grupo).
    """

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if puede_alguna(user, codigos):
                return view_func(request, *args, **kwargs)
            return _respuesta_sin_permiso(request, redirect_to)

        return _wrapped

    return decorator


def requiere_sin_programa(codigo, redirect_to="core:inicio"):
    """Como :func:`requiere`, pero la capacidad tiene que venir de un rol **global**.

    Es la puerta de las acciones que no son de ningún programa en particular: el alta
    del wizard crea un programa que todavía no existe, así que no hay alcance contra
    el cual evaluar y **D-07** lo deja para los roles sin programa. Las pantallas que
    sí tienen un ``pk`` resuelven el programa y evalúan con alcance (ver
    ``configuracion/views/programas.py``).
    """

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if puede_sin_programa(user, codigo):
                return view_func(request, *args, **kwargs)
            return _respuesta_sin_permiso(request, redirect_to)

        return _wrapped

    return decorator


class CapacidadRequeridaMixin:
    """Mixin para CBV: exige al menos una capacidad de ``capacidades_requeridas``.

    Reemplaza a ``core.mixins.GroupRequiredMixin`` y a ``AdminRequiredMixin``.
    Uso: ``capacidades_requeridas = "rol.administrar"`` (o lista de códigos).
    """

    capacidades_requeridas = []
    redirect_sin_permiso = "core:inicio"

    def get_capacidades_requeridas(self):
        caps = self.capacidades_requeridas
        return [caps] if isinstance(caps, str) else list(caps)

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login

            return redirect_to_login(request.get_full_path())
        if puede_alguna(user, self.get_capacidades_requeridas()):
            return super().dispatch(request, *args, **kwargs)
        return _respuesta_sin_permiso(request, self.redirect_sin_permiso)


# ---------------------------------------------------------------------------
# Auto-protección: no dejar el sistema sin administradores
# ---------------------------------------------------------------------------
def usuarios_que_administran(excluir_ids=()):
    """Usuarios **activos** que pueden administrar usuarios o roles.

    Cuenta a quien tiene alguna capacidad de administración por rol (grupo) o
    por permiso directo, más los superusuarios (acceso de emergencia).
    """
    codenames = [codename_de(c) for c in CAPS_ADMINISTRACION]
    return (
        User.objects.filter(is_active=True)
        .exclude(id__in=list(excluir_ids))
        .filter(Q(is_superuser=True) | Q(groups__meta__activo=True, groups__permissions__codename__in=codenames))
        .distinct()
    )


def usuarios_que_administran_programa(programa, excluir_ids=()):
    """Usuarios **activos** que administran un programa concreto.

    Cuenta a quien tiene un rol **activo** con ``RolMeta.programa = programa`` y
    alguna capacidad de :data:`CAPS_ADMIN_PROGRAMA`, más los **superusuarios**
    activos (acceso de emergencia, igual que el check global).
    """
    programa_pk = getattr(programa, "pk", programa)
    codenames = [codename_de(c) for c in CAPS_ADMIN_PROGRAMA]
    return (
        User.objects.filter(is_active=True)
        .exclude(id__in=list(excluir_ids))
        .filter(
            Q(is_superuser=True)
            | Q(
                groups__meta__activo=True,
                groups__meta__programa=programa_pk,
                groups__permissions__codename__in=codenames,
            )
        )
        .distinct()
    )


def programas_que_administra(user):
    """IDs de los programas que ``user`` administra hoy (rol **activo** con
    ``RolMeta.programa`` y alguna capacidad de :data:`CAPS_ADMIN_PROGRAMA`).

    Es la contracara de :func:`usuarios_que_administran_programa` y tiene que usar su
    mismo criterio: lo que se lee **antes** de un cambio para saber contra qué
    programas correr después :func:`asegurar_admin_restante`. Si los dos divergieran,
    el check se dispararía contra un conjunto vacío y bloquearía la edición.
    """
    if not getattr(user, "pk", None):
        return set()
    return set(
        user.groups.filter(
            meta__activo=True,
            meta__categoria=CATEGORIA_PROGRAMA,
            meta__programa__isnull=False,
            permissions__codename__in=[codename_de(c) for c in CAPS_ADMIN_PROGRAMA],
        ).values_list("meta__programa_id", flat=True)
    )


def _content_type_de_capacidad():
    """El ``ContentType`` del modelo ancla, cacheado por el manager de contenttypes.

    Se resuelve por *natural key* y no con ``get_for_model(Capacidad)`` para no importar
    ``users.models``, que importa este módulo: sería un ciclo, y
    ``programas.tests.test_arquitectura`` cuida que no aparezcan nuevos. Que la clave
    siga siendo la del modelo lo fija ``users.tests.test_ola7_pr3``.
    """
    from django.contrib.contenttypes.models import ContentType

    return ContentType.objects.get_by_natural_key(APP_LABEL, MODELO_ANCLA)


def _marca_del_candado():
    """No hace nada: lo que importa es que esté anotada (ver :func:`_tiene_el_candado`)."""


def _tiene_el_candado():
    """¿La transacción en curso ya tomó el candado de administración?

    La marca es el callback que :func:`tomar_candado_de_administracion` anota con
    ``transaction.on_commit``. Sirve de testigo porque Django guarda esos callbacks
    **por transacción** y los descarta en los tres finales posibles: al ``COMMIT`` (los
    corre y vacía la lista), al ``ROLLBACK`` (la vacía) y al ``ROLLBACK TO SAVEPOINT``
    (saca los anotados dentro de ese savepoint) —que es justo cuando InnoDB suelta las
    filas bloqueadas ahí adentro—. Así la marca no puede sobrevivir al candado.

    Peor caso si alguna vez dejara de valer: se vuelve a tomar el candado, que es lo que
    hacía antes y hoy cuesta una búsqueda por índice sobre las mismas 4 filas.
    """
    anotados = transaction.get_connection().run_on_commit
    return any(callback is _marca_del_candado for _sids, callback, _robusto in anotados)


def tomar_candado_de_administracion():
    """Candado que serializa las operaciones que pueden dejar sin administrador (G1b-09).

    **Va como primera sentencia de la transacción, antes de cualquier escritura.** No es
    un detalle de estilo: es lo que hace que funcione y lo que evita el deadlock.

    *Por qué sirve.* Sin candado, dos operaciones simultáneas —cada una desactivando a
    uno de los dos últimos administradores— leen cada una la foto de **su** transacción,
    ven al otro todavía activo, pasan el check y commitean: el sistema queda sin
    administradores y sin forma de recuperarse desde la UI. Con el candado la segunda
    espera al COMMIT de la primera; y como un ``SELECT … FOR UPDATE`` **no** establece la
    foto de lectura consistente de REPEATABLE READ —la establece la primera lectura
    *sin* candado—, la primera lectura que haga después ya ve lo que la otra commiteó, y
    :func:`asegurar_admin_restante` revierte.

    *Por qué el ancla son las filas de ``auth_permission``.* Las de
    :data:`CAPS_ADMINISTRACION` y :data:`CAPS_ADMIN_PROGRAMA` existen siempre (las siembra
    el catálogo), son las mismas para cualquier operación y no cambian al desactivar a
    nadie. Las ``RolMeta`` que confieren administración —lo que proponía la ficha— no
    sirven: una base cuyo último administrador es superusuario, o un programa sin roles,
    no tiene ninguna fila que bloquear, y el ancla desaparece justo en el caso que
    importa. Los usuarios candidatos tampoco: cada transacción deja de ver al que ella
    misma acaba de desactivar, así que los dos conjuntos pueden no solaparse.

    *Por qué el filtro lleva el ``content_type``.* Es lo que hace que el candado entre
    **por un índice** y no por un escaneo. ``auth_permission`` no tiene ningún índice que
    empiece por ``codename``; filtrando solo por ahí, el motor resuelve el ``IN`` con un
    *index scan* de la tabla entera (``EXPLAIN`` de MySQL 8: ``type: index``,
    ``key: PRIMARY``, 391 filas) y, con ``FOR UPDATE``, **bloquea las 391**. Ahí adentro
    cae la fila que otra transacción tiene tomada por la FK de ``auth_group_permissions``
    —guardar las capacidades de un rol—, y el ciclo se cierra: ``ERROR 1213 Deadlock``,
    que ninguna vista atrapa, o sea 500. Medido en los dos motores (``CandadoSinDeadlockTests``).
    Con ``content_type=ct`` el plan pasa a ``type: range`` sobre el índice único
    ``(content_type_id, codename)``: se bloquean solo las 4 filas del ancla, siempre las
    mismas y en el mismo orden. Mismo criterio que
    :func:`users.services.roles._set_capacidades`.

    *Por qué el check no lee con ``FOR UPDATE``.* Se probó y **deadlockea** contra
    MariaDB 10.11: cada transacción ya tiene tomada por su ``UPDATE`` la fila del usuario
    que está desactivando y pide las del resto, que tiene la otra (``ERROR 1213``). Sería
    además un candado sobre buena parte de ``auth_user``, que cualquier login mueve con
    ``update_last_login``. Tomando el ancla antes de escribir no hace falta: la segunda
    transacción queda esperando **antes** de tomar ninguna fila de usuario.

    *Quiénes no lo toman, a propósito* (ronda 3). Los seeds que reescriben capacidades
    —``users.seed_rbac``, ``users.seed_datos_base``, ``programas.seed_becas``— y las
    migraciones que tildan permisos corren en el arranque del contenedor bajo el
    ``GET_LOCK`` del bootstrap (``docker-entrypoint.sh`` → ``manage.py bootstrap_lock``),
    que ya serializa el arranque entero contra los demás pods. Y
    ``portal.desactivar_usuarios_portal`` desactiva únicamente cuentas del grupo
    ``Ciudadanos`` —excluye superusuarios y a cualquiera que tenga otro grupo— y no
    escribe ``auth_group_permissions``: no puede dejar sin administrador ni cerrar el
    ciclo de locks. Cualquier camino nuevo que escriba capacidades o desactive usuarios
    o roles desde la aplicación sí lo necesita como primera sentencia.

    En SQLite (la suite) ``select_for_update()`` es un no-op, así que este contrato se
    prueba por su **presencia**, su **orden** y la **forma del SQL**
    (``core.tests.candados``, y un espía que mira el estado de la fila en el momento de
    tomarlo) y por su efecto contra el motor real (``@tag("mysql")``).
    """
    codenames = {codename_de(c) for c in CAPS_ADMINISTRACION} | {codename_de(c) for c in CAPS_ADMIN_PROGRAMA}
    list(
        Permission.objects.select_for_update()
        .filter(content_type=_content_type_de_capacidad(), codename__in=sorted(codenames))
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    transaction.on_commit(_marca_del_candado)


def asegurar_admin_restante(programa=None):
    """Lanza si una operación dejaría al sistema —o a un programa— sin administrador.

    Pensado para llamarse **dentro** de ``transaction.atomic`` tras aplicar un
    cambio (quitar rol, desactivar usuario, quitar capacidad de un rol, borrar
    rol): si dejaría sin admins, la excepción revierte la transacción.

    Quien llama tiene que haber tomado :func:`tomar_candado_de_administracion` al abrir
    la transacción (G1b-09). Si no lo hizo, se toma acá para que el check nunca corra del
    todo sin candado; pero tomarlo recién acá solo serializa, no refresca la lectura, así
    que **no reemplaza** al del llamador. Si la transacción ya lo tiene no se vuelve a
    pedir: el caso normal es una vista que llama a este check una vez por el sistema y
    otra por cada programa del usuario, y repetir el ``SELECT … FOR UPDATE`` es un viaje
    a la base por llamada que no agrega ninguna garantía.

    **Retrocompatible:** sin ``programa`` realiza el check **global** histórico.
    Con ``programa`` realiza el check acotado a ese programa (RN-8).
    """
    if not _tiene_el_candado():
        tomar_candado_de_administracion()
    if programa is None:
        if not usuarios_que_administran().exists():
            raise SinAdministradorError(
                "La operación dejaría al sistema sin ningún usuario con permisos de "
                "administración. Asigná las capacidades a otro usuario antes de continuar."
            )
        return
    if not usuarios_que_administran_programa(programa).exists():
        raise SinAdministradorProgramaError(
            f"La operación dejaría al programa «{programa}» sin ningún administrador. "
            "Asigná un rol de administración de ese programa a otro usuario antes de continuar."
        )
