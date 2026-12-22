"""Autorización del Programa Becas: integra el RBAC (alcance de programa) con el
alcance fino por segmento del Coordinador (``AsignacionCoordinador``).

Regla (#79):
- **Admin del programa** (capacidad ``becas.programa.administrar``): acceso
  total → todos los segmentos.
- **Coordinador** (alguna capacidad fina de Becas sin ``becas.programa.administrar``):
  solo los segmentos donde tiene una asignación activa.
- **Territorial** (solo ``becas.campo``) y cualquier otro: sin acceso de gestión.

El RBAC tiene alcance de *programa*, no de *segmento*; el alcance por segmento lo
aporta este módulo combinando la capacidad con ``AsignacionCoordinador``.
"""

import logging

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied

from core import rbac
from programas.services.becas import coordinador_gestiona_segmento, get_segmentos_coordinador
from programas.services.programa_cache import clave_de, invalidar_programa, programa_por_codigo

logger = logging.getLogger(__name__)

CAP_ADMINISTRAR = "becas.programa.administrar"
CAP_CAMPO = "becas.campo"
CAP_REFERENTE = "becas.referente"
CAP_COORD_REGIONAL = "becas.coordinador_regional"
# Gateo del formulario público (RN-P13, análisis #289): sin esta capacidad los
# relevamientos públicos —y sus casos— no existen para el usuario, ni en los
# listados, ni en los reportes, ni por URL directa. Vivía en
# ``programas/views/relevamientos.py`` y la importaban otras dos vistas (RED-79).
CAP_RELEVAMIENTO_PUBLICO = "becas.relevamiento.publico"
#: Importar personas por Excel a un relevamiento, y bajar el archivo importado (análisis #1470, RN-10 y G-5).
CAP_RELEVAMIENTO_IMPORTAR = "becas.relevamiento.importar"
#: Cambio 334: revalidar RENAPER, forzar identidad, validar padrón y corregir género.
#: Hasta entonces era solo de ``CAP_ADMINISTRAR``; ver :func:`puede_validar_identidad`.
CAP_IDENTIDAD = "becas.revision.identidad"


def _caps_gestion():
    """Capacidades finas de Becas que habilitan operar segmentos scoped.

    Es dinámica (no una lista fija): cualquier capacidad del catálogo cuyo
    código empiece con ``"becas."`` cuenta como "de gestión", salvo la
    capacidad paraguas (``CAP_ADMINISTRAR``, que da bypass total) y la de
    campo (``CAP_CAMPO``, que no opera segmentos desde el backoffice).
    """
    return [c for c in rbac.codigos_de_capacidad() if c.startswith("becas.") and c not in (CAP_ADMINISTRAR, CAP_CAMPO)]


CAPS_GESTION = _caps_gestion()

# Programa genérico que ancla el alcance del RBAC de Becas (sembrado por seed_becas).
PROGRAMA_BECAS_CODIGO = "BECAS"
#: Se conserva como nombre público: lo importan los tests que miden la invalidación.
#: La clave la deriva ``programa_cache.clave_de`` a partir del código (RED-80).
_PROGRAMA_BECAS_CACHE_KEY = clave_de(PROGRAMA_BECAS_CODIGO)


def programa_becas(user=None):
    """Instancia genérica del Programa Becas, o None si no está sembrada.

    Fachada sobre :func:`programas.services.programa_cache.programa_por_codigo`, que es
    la pieza única desde RED-80 (antes había una copia acá y otra en ``dispositivos``,
    con distinta invalidación).
    """
    return programa_por_codigo(PROGRAMA_BECAS_CODIGO, user=user)


def invalidar_programa_becas():
    """Borra la clave cacheada del Programa Becas (la llama ``seed_becas``)."""
    invalidar_programa(PROGRAMA_BECAS_CODIGO)


def _programa_o_denegar(user, programa=None):
    """El Programa Becas con el que se evalúa el alcance, o 403 (RED-56).

    Sin esta guarda, un ``programa_becas()`` en ``None`` —fila ``BECAS`` ausente
    o renombrada por un restore, un ``crear_programas`` que la recrea con otro
    pk, un pod que arranca antes del bootstrap, o la clave ``programas:becas``
    envenenada en el Redis compartido con TTL 300— hace que el RBAC caiga al
    chequeo **global**: cualquier rol de **cualquier** programa con una capacidad
    ``becas.*`` tildada entra a Becas durante 300 s y se cura solo, sin rastro.
    Se falla cerrado, igual que Dispositivos (``dispositivos.py:56, 63, 77``).
    """
    programa = programa or programa_becas(user)
    if programa is None:
        raise PermissionDenied("El Programa Becas no está configurado.")
    return programa


def es_admin_becas(user, programa=None):
    """¿El usuario administra el programa Becas (capacidad ``becas.programa.administrar``)?"""
    programa = _programa_o_denegar(user, programa)
    return rbac.puede(user, CAP_ADMINISTRAR, programa=programa)


def puede_validar_identidad(user, programa=None):
    """¿Puede validar la identidad de un caso? (Cambio 334).

    Es la puerta única de las cuatro acciones de identidad del caso —corregir el
    sexo, revalidar contra la Base de Personas, validar contra el padrón y forzar
    a mano—, de la bandeja «Pendientes de validación» y de sus botones. Pasa quien
    administra el programa **o** tiene ``becas.revision.identidad``, las dos
    evaluadas con el alcance del Programa Becas: así ningún rol a medida que hoy
    administra pierde la acción y ningún rol de otro programa la gana.

    Es solo la capacidad: el alcance por fila lo sigue poniendo cada vista
    (``assert_alcance_formulario`` en las acciones, ``convocatorias_visibles`` en la
    bandeja). Sin Programa Becas sembrado falla cerrado, como el resto del RBAC.
    """
    programa = programa or programa_becas(user)
    if programa is None:
        return False
    return rbac.puede_alguna(user, (CAP_ADMINISTRAR, CAP_IDENTIDAD), programa=programa)


#: Cambio 335: las dos capacidades que, juntas, abren los CSV de convocatoria a quien no
#: administra Becas. Ver :func:`puede_exportar_convocatoria`.
CAPS_EXPORTAR_CONVOCATORIA = ("becas.beneficiario.ver", "becas.reportes.exportar")


def puede_exportar_convocatoria(user, programa=None):
    """¿Puede bajar los CSV de una convocatoria? (Cambio 335).

    Es la regla única de los tres exports de convocatoria —beneficiarios aprobados,
    relevamientos y lista de espera— y del flag ``puede_reportes`` que dibuja sus
    botones, así que no queda un botón que conteste 403 ni un export sin botón.

    Pasa:

    - quien administra el programa Becas (``becas.programa.administrar``);
    - o quien tiene **las dos** ``becas.beneficiario.ver`` **y** ``becas.reportes.exportar``.

    La segunda rama es la decisión literal del PM del 17/10/2026 («el CSV de
    convocatoria también lo baja el Coordinador»): el Coordinador sembrado tiene las
    dos; el Coordinador Regional y el Referente exportan reportes pero no tienen
    ``beneficiario.ver``, así que quedan afuera. Se piden las dos y no solo
    ``reportes.exportar`` porque el CSV de beneficiarios y el de lista de espera
    llevan nombre y DNI: es ver beneficiarios, pero en un archivo.

    Todo se evalúa con ``programa=`` el Programa Becas: un rol de otro programa con
    las dos tildadas no pasa (SEC-06). Es solo la capacidad: el alcance por fila lo
    sigue poniendo la vista (``convocatorias_visibles`` y el filtro RN-P13 de los
    públicos), y eso acota al Coordinador a las convocatorias de sus segmentos. Sin
    Programa Becas sembrado falla cerrado (403), como :func:`es_admin_becas`.
    """
    programa = _programa_o_denegar(user, programa)
    if rbac.puede(user, CAP_ADMINISTRAR, programa=programa):
        return True
    return all(rbac.puede(user, codigo, programa=programa) for codigo in CAPS_EXPORTAR_CONVOCATORIA)


def es_coordinador_becas(user, programa=None):
    """¿El usuario puede gestionar/revisar Becas sin ser admin del programa?"""
    programa = _programa_o_denegar(user, programa)
    if es_admin_becas(user, programa=programa):
        return False
    return rbac.puede_alguna(user, CAPS_GESTION, programa=programa)


def es_referente_becas(user, programa=None):
    programa = _programa_o_denegar(user, programa)
    return not es_admin_becas(user, programa=programa) and rbac.puede(user, CAP_REFERENTE, programa=programa)


def es_coordinador_regional_becas(user, programa=None):
    """¿El usuario opera acotado a los subsegmentos que tiene a cargo?

    A diferencia del Coordinador (que gestiona segmentos enteros), el alcance
    del Coordinador Regional es el subsegmento: ve el segmento que lo contiene
    solo como contexto y no puede configurarlo.
    """
    programa = _programa_o_denegar(user, programa)
    return not es_admin_becas(user, programa=programa) and rbac.puede(user, CAP_COORD_REGIONAL, programa=programa)


def subsegmentos_a_cargo(user):
    """Subsegmentos donde ``user`` es el referente asignado."""
    from programas.models import Subsegmento

    if user is None or not getattr(user, "is_authenticated", False):
        return Subsegmento.objects.none()
    return Subsegmento.objects.filter(referente=user)


def _segmentos_coordinador_regional(user):
    """Segmentos que contienen algún subsegmento a cargo de ``user``."""
    from programas.models import Segmento

    return Segmento.objects.filter(subsegmentos__referente=user).distinct()


def _segmentos_referente(user):
    from programas.models import Segmento

    try:
        asignacion = user.asignacion_referente
    except ObjectDoesNotExist:
        return Segmento.objects.none()
    return get_segmentos_coordinador(asignacion.coordinador)


def puede_gestionar_segmento(user, segmento, programa=None):
    """¿``user`` puede gestionar/revisar el ``segmento``?

    Admin del programa → siempre. Coordinador → solo si tiene asignación activa
    sobre ese segmento. Resto → no.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    programa = _programa_o_denegar(user, programa)
    if es_admin_becas(user, programa=programa):
        return True
    if es_referente_becas(user, programa=programa):
        return _segmentos_referente(user).filter(pk=segmento.pk).exists()
    # Antes de la rama de Coordinador: el Regional no tiene AsignacionCoordinador,
    # su alcance sale del subsegmento. Acá "gestionar" es el permiso de entrada al
    # segmento; lo que puede hacer adentro lo acotan sus capacidades y los
    # querysets de subsegmentos/convocatorias.
    if es_coordinador_regional_becas(user, programa=programa):
        return _segmentos_coordinador_regional(user).filter(pk=segmento.pk).exists()
    if rbac.puede_alguna(user, CAPS_GESTION, programa=programa):
        return coordinador_gestiona_segmento(user, segmento)
    return False


def puede_operar_subsegmento(user, subsegmento, programa=None):
    """¿``user`` puede operar **este** subsegmento?

    Para casi todos los roles alcanza con poder gestionar el segmento padre.
    El Coordinador Regional es la excepción: su alcance es el subsegmento, así
    que sin este chequeo podría abrir el de un par del mismo segmento.
    """
    programa = programa or programa_becas(user)
    if not puede_gestionar_segmento(user, subsegmento.segmento, programa=programa):
        return False
    if es_coordinador_regional_becas(user, programa=programa):
        return subsegmento.referente_id == getattr(user, "pk", None)
    return True


def puede_configurar_segmento(user, segmento, programa=None):
    """¿``user`` puede **configurar** el segmento (no solo operar dentro de él)?

    SEC-30: el Coordinador Regional ve el segmento como contexto y su alcance es el
    subsegmento, así que no toca lo que es del segmento entero —requisitos, altas de
    subsegmento, coordinadores, activar/desactivar—, ni siquiera sobre el segmento que
    contiene el suyo: eso incluye lo de sus pares. Lo que es de **su** subsegmento pasa
    por :func:`puede_operar_subsegmento`.
    """
    programa = programa or programa_becas(user)
    if not puede_gestionar_segmento(user, segmento, programa=programa):
        return False
    return not es_coordinador_regional_becas(user, programa=programa)


def segmentos_visibles(user, programa=None):
    """Queryset de ``Segmento`` que el usuario puede gestionar/revisar.

    Admin → todos; Coordinador → solo asignados; resto → ninguno. Pensado para
    aplicar el scoping **en la query** de las vistas (no en el template).
    """
    from programas.models import Segmento

    if user is None or not getattr(user, "is_authenticated", False):
        return Segmento.objects.none()
    programa = _programa_o_denegar(user, programa)
    if es_admin_becas(user, programa=programa):
        return Segmento.objects.all()
    if es_referente_becas(user, programa=programa):
        return _segmentos_referente(user)
    if es_coordinador_regional_becas(user, programa=programa):
        return _segmentos_coordinador_regional(user)
    if rbac.puede_alguna(user, CAPS_GESTION, programa=programa):
        return get_segmentos_coordinador(user)
    return Segmento.objects.none()


def aviso_sin_segmentos_becas(user, programa=None):
    """Por qué un usuario con rol acotado de Becas no ve datos, o ``""`` si no aplica.

    Coordinador, referente y coordinador regional ven Becas a través de
    :func:`segmentos_visibles`. Con el rol pero sin asignación vigente esa lista es vacía y
    todos los listados salen en blanco, sin explicar por qué. Devuelve el texto para el estado
    vacío (motivo + qué hacer); ``""`` para el admin, el superusuario, quien no tiene rol de
    gestión de Becas y quien sí tiene segmentos. Solo avisa: no cambia ningún alcance.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return ""
    programa = programa or programa_becas(user)
    if programa is None or es_admin_becas(user, programa=programa):
        return ""
    if es_referente_becas(user, programa=programa):
        try:
            user.asignacion_referente
        except ObjectDoesNotExist:
            motivo = "sos referente y no tenés un coordinador asignado"
            accion = "que te asigne un coordinador (Usuarios → tu usuario → Coordinador del Referente)"
        else:
            motivo = "sos referente y el coordinador al que respondés no tiene segmentos asignados"
            accion = (
                "que asigne segmentos a tu coordinador (Segmentos y subsegmentos → el segmento → Asignar coordinador)"
            )
    elif es_coordinador_regional_becas(user, programa=programa):
        motivo = "sos coordinador regional y no tenés ningún subsegmento a tu cargo"
        accion = (
            "que te designe referente de un subsegmento "
            "(Segmentos y subsegmentos → el segmento → editar el subsegmento → Referente asignado)"
        )
    elif rbac.puede_alguna(user, CAPS_GESTION, programa=programa):
        motivo = "sos coordinador y no tenés ningún segmento asignado"
        accion = (
            "que te asigne como coordinador de un segmento "
            "(Segmentos y subsegmentos → el segmento → Asignar coordinador)"
        )
    else:
        return ""
    if segmentos_visibles(user, programa=programa).exists():
        return ""
    return f"No ves datos porque {motivo}. Pedile al administrador {accion}."


def subsegmentos_visibles(user, programa=None):
    """Queryset de ``Subsegmento`` cuyo segmento el usuario puede gestionar/revisar.

    El Coordinador Regional es la excepción: ve el segmento como contexto pero
    solo sus subsegmentos, así que si un segmento tiene tres a cargo de tres
    personas distintas, cada una ve únicamente el suyo.
    """
    from programas.models import Subsegmento

    if es_coordinador_regional_becas(user, programa=programa):
        return subsegmentos_a_cargo(user)
    return Subsegmento.objects.filter(segmento__in=segmentos_visibles(user, programa=programa))


def convocatorias_visibles(user, programa=None):
    from programas.models import Convocatoria

    if es_coordinador_regional_becas(user, programa=programa):
        # Solo las de sus subsegmentos: una convocatoria a nivel segmento
        # (``subsegmento`` nulo) queda fuera de su alcance.
        return Convocatoria.objects.filter(subsegmento__in=subsegmentos_a_cargo(user))
    return Convocatoria.objects.filter(segmento__in=segmentos_visibles(user, programa=programa))


# ---------------------------------------------------------------------------
# RN-P13: el formulario público y sus casos (SEC-22, RED-79)
#
# Las tres copias de este filtro vivían en ``views/relevamientos.py`` y
# ``views/revision.py``, y la constante la importaban otras dos vistas. Acá hay
# una sola, y la usan también los reportes, el dashboard, el cupo y la solapa
# del legajo, que antes no la aplicaban.
# ---------------------------------------------------------------------------
def puede_relevamiento_publico(user, programa=None):
    """¿El usuario ve los relevamientos de link público? (RN-P13).

    ``programa`` acota la capacidad al Programa Becas. Se pide explícito —y no se
    resuelve acá con ``programa_becas(user)``— porque esta función también la llama
    la solapa del legajo, que es transversal y tiene presupuesto de consultas propio:
    quien ya tiene el programa a mano (todo Becas) lo pasa y no cuesta nada.
    """
    return rbac.puede(user, CAP_RELEVAMIENTO_PUBLICO, programa=programa)


def sin_relevamientos_publicos_si_no_puede(qs, user, programa=None):
    """Excluye de un queryset de ``Relevamiento`` los de link público (RN-P13)."""
    if puede_relevamiento_publico(user, programa=programa):
        return qs
    from programas.models import Relevamiento

    return qs.exclude(tipo=Relevamiento.Tipo.PUBLICO)


def sin_formularios_publicos_si_no_puede(qs, user, programa=None, prefijo=""):
    """Excluye los casos cargados por el link público (RN-P13).

    ``prefijo`` es el camino hasta el ``Formulario`` cuando el queryset es de otro
    modelo (``"formulario__"`` para ``ListaEspera``).
    """
    if puede_relevamiento_publico(user, programa=programa):
        return qs
    from programas.models import Relevamiento

    return qs.exclude(**{f"{prefijo}relevamiento__tipo": Relevamiento.Tipo.PUBLICO})


def _assert_alcance(user, relevamiento, programa, objeto):
    programa = programa or programa_becas(user)
    # RN-P13: sin la capacidad, un relevamiento público no existe para el usuario
    # (tampoco para mutarlo por URL).
    if relevamiento.es_publico and not puede_relevamiento_publico(user, programa=programa):
        raise PermissionDenied(f"No tiene acceso a este {objeto}.")
    if (
        not puede_gestionar_segmento(user, relevamiento.segmento, programa=programa)
        or not convocatorias_visibles(user, programa=programa).filter(pk=relevamiento.convocatoria_id).exists()
    ):
        raise PermissionDenied(f"No tiene acceso a este {objeto}.")


def assert_alcance_relevamiento(user, relevamiento, programa=None):
    """403 si el relevamiento queda fuera del alcance del usuario.

    Alcance = segmento gestionable **y** convocatoria visible (que para el
    Coordinador Regional es la de sus subsegmentos, no la del segmento entero)
    **y** RN-P13.
    """
    _assert_alcance(user, relevamiento, programa, "relevamiento")


def assert_alcance_formulario(user, formulario, programa=None):
    """403 si el caso queda fuera del alcance del usuario (mismo invariante)."""
    _assert_alcance(user, formulario.relevamiento, programa, "formulario")


def programas_siis_visibles(user, programa=None):
    """Programas SIIS que el usuario puede ver: todos para el admin de Becas; para
    el resto, los que contienen alguno de sus segmentos visibles.

    Vivía en ``views/configuracion.py`` y lo usaba el dashboard por un import
    diferido entre vistas (RED-79). ``programas/`` no tiene paquete ``selectors/``
    —el resto de los querysets de alcance de Becas vive acá—, así que queda acá.
    """
    from django.db.models import Count, Q

    from programas.models import ProgramaSiis

    if es_admin_becas(user, programa=programa):
        base = ProgramaSiis.objects.all()
    else:
        base = ProgramaSiis.objects.filter(segmentos__in=segmentos_visibles(user, programa=programa)).distinct()
    # El filtro del manager no viaja en el join: los segmentos eliminados se excluyen acá.
    return base.annotate(
        n_segmentos=Count("segmentos", filter=Q(segmentos__eliminado_en__isnull=True), distinct=True)
    ).order_by("nombre")


def segmentos_para_gestion_territoriales(user):
    if es_referente_becas(user):
        return _segmentos_referente(user)
    if es_coordinador_regional_becas(user):
        return _segmentos_coordinador_regional(user)
    return get_segmentos_coordinador(user)


def segmentos_asignables_territorial(operador):
    """Segmentos activos que ``operador`` puede ofrecer a un territorial.

    Es el queryset exacto del selector del ABM de Usuarios: un gestor acotado
    (Coordinador, Referente, Coord. Regional con ``becas.usuario.territorial``)
    elige entre los segmentos que gestiona; el admin global o de programa, entre
    todos los activos. El escritor del ABM, el alta rápida y el form usan este mismo
    alcance para que no diverjan. Sin operador, todos los activos.
    """
    from programas.models import Segmento
    from users.selectors.roles import es_gestor_territorial

    if operador is not None and es_gestor_territorial(operador):
        return segmentos_para_gestion_territoriales(operador).filter(activo=True).order_by("nombre")
    return Segmento.objects.filter(activo=True).order_by("nombre")


def segmento_dueno_id(territorial):
    """pk del segmento dueño del territorial (asignación de menor pk), o ``None``."""
    from programas.models import AsignacionTerritorial

    return (
        # Un segmento eliminado (baja lógica, Cambio 489) deja de ser dueño: manda la
        # asignación viva más antigua.
        AsignacionTerritorial.objects.filter(territorial=territorial, segmento__eliminado_en__isnull=True)
        .order_by("pk")
        .values_list("segmento_id", flat=True)
        .first()
    )


def segmentos_duenos_en_lote(territoriales_ids):
    """``{territorial_id: segmento_id dueño}`` en una consulta, para el listado."""
    from programas.models import AsignacionTerritorial

    duenos = {}
    filas = (
        AsignacionTerritorial.objects.filter(
            territorial_id__in=list(territoriales_ids), segmento__eliminado_en__isnull=True
        )
        .order_by("pk")
        .values_list("territorial_id", "segmento_id")
    )
    for territorial_id, segmento_id in filas:
        duenos.setdefault(territorial_id, segmento_id)
    return duenos


def segmentos_de_territoriales_en_lote(territoriales_ids):
    """``{territorial_id: [segmento_id, ...]}`` (por antigüedad) en una consulta."""
    from programas.models import AsignacionTerritorial

    por_territorial = {}
    filas = (
        AsignacionTerritorial.objects.filter(
            territorial_id__in=list(territoriales_ids), segmento__eliminado_en__isnull=True
        )
        .order_by("pk")
        .values_list("territorial_id", "segmento_id")
    )
    for territorial_id, segmento_id in filas:
        por_territorial.setdefault(territorial_id, []).append(segmento_id)
    return por_territorial


def requisitos_visibles(user, programa=None):
    """Queryset de ``RequisitoNativo`` que el usuario puede gestionar/revisar.

    Los anclados a un segmento (o subsegmento, que siempre lleva segmento) se
    filtran por los segmentos visibles; los anclados a un programa SIIS se ven
    si el usuario ve algún segmento de ese programa.
    """
    from django.db.models import Q

    from programas.models import RequisitoNativo

    visibles = segmentos_visibles(user, programa=programa)
    return RequisitoNativo.objects.filter(
        Q(segmento__in=visibles) | Q(segmento__isnull=True, programa__segmentos__in=visibles)
    ).distinct()


def _usuarios_con_capacidad_en_programa(codigos, programa=None):
    """Usuarios activos con alguna de ``codigos`` vía un rol activo del Programa Becas.

    Por capacidad RBAC (rol activo con ``RolMeta.programa`` = Becas y algún
    permiso de ``codigos``), no por nombre de grupo — así cualquier rol que
    otorgue esas capacidades habilita al usuario, no solo el grupo sembrado
    puntual ("Becas — Coordinador", "Becas — Territorial"). Mismo patrón que
    ``core.rbac.usuarios_que_administran_programa``.
    """
    from django.contrib.auth import get_user_model

    programa = programa or programa_becas()  # sin ``user`` a mano: no hay memo por request
    programa_pk = getattr(programa, "pk", programa)
    codenames = [rbac.codename_de(c) for c in codigos]
    User = get_user_model()
    return (
        User.objects.filter(is_active=True)
        .filter(
            groups__meta__activo=True,
            groups__meta__programa=programa_pk,
            groups__permissions__codename__in=codenames,
        )
        .distinct()
        .order_by("first_name", "last_name", "username")
    )


def usuarios_coordinadores_becas(programa=None):
    """Usuarios activos con capacidad de gestión de Becas (``CAPS_GESTION``),
    candidatos a ser asignados como coordinador de un segmento.
    """
    return (
        _usuarios_con_capacidad_en_programa(CAPS_GESTION, programa=programa)
        .exclude(
            groups__permissions__codename__in=[
                rbac.codename_de(CAP_ADMINISTRAR),
                rbac.codename_de(CAP_REFERENTE),
                rbac.codename_de(CAP_COORD_REGIONAL),
            ]
        )
        .distinct()
    )


def usuarios_coordinadores_regionales_becas(programa=None):
    """Usuarios activos con ``becas.coordinador_regional``, candidatos a ser
    referentes de un subsegmento.
    """
    return _usuarios_con_capacidad_en_programa([CAP_COORD_REGIONAL], programa=programa).exclude(
        groups__permissions__codename=rbac.codename_de(CAP_ADMINISTRAR)
    )


def usuarios_territoriales_becas(programa=None, segmento=None):
    """Usuarios activos con capacidad de campo (``CAP_CAMPO``), candidatos a
    ser asignados como territorial de un relevamiento.

    Con ``segmento`` se acota a los territoriales que tienen ese segmento entre
    los suyos (``AsignacionTerritorial``: un territorial puede tener varios).
    """
    qs = _usuarios_con_capacidad_en_programa([CAP_CAMPO], programa=programa)
    if segmento is not None:
        qs = qs.filter(segmentos_territoriales__segmento=segmento).distinct()
    return qs


def grupos_territoriales_becas(programa=None):
    """Roles (grupos) activos del Programa Becas que otorgan ``becas.campo``.

    Los usa el ABM de Usuarios para exigir el segmento asignado cuando se
    tilda un rol territorial (por capacidad, no por nombre del grupo).
    """
    from django.contrib.auth.models import Group

    programa = programa or programa_becas()  # sin ``user`` a mano: no hay memo por request
    programa_pk = getattr(programa, "pk", programa)
    return Group.objects.filter(
        meta__activo=True,
        meta__programa=programa_pk,
        permissions__codename=rbac.codename_de(CAP_CAMPO),
    ).distinct()


def _grupos_con_capacidad(codigo, programa=None):
    from django.contrib.auth.models import Group

    programa = programa or programa_becas()  # sin ``user`` a mano: no hay memo por request
    return (
        Group.objects.filter(
            meta__activo=True,
            meta__programa=getattr(programa, "pk", programa),
            permissions__codename=rbac.codename_de(codigo),
        )
        .exclude(permissions__codename=rbac.codename_de(CAP_ADMINISTRAR))
        .distinct()
    )


def grupos_referentes_becas(programa=None):
    return _grupos_con_capacidad(CAP_REFERENTE, programa=programa)


# ---------------------------------------------------------------------------
# Roles de Becas que no se pisan (Cambio 333)
#
# Un usuario puede tener varios roles, pero de los cuatro que fijan un alcance en
# Becas —Administrador, Referente, Coordinador Regional, Coordinador— a lo sumo uno:
# las funciones de arriba los evalúan en órdenes distintos (``segmentos_visibles``
# mira primero al Referente y ``convocatorias_visibles`` al Regional), así que dos a
# la vez dejan a la persona con convocatorias que abre y relevamientos que le dan 403.
# La clasificación es **por capacidad**, nunca por nombre de grupo, y con la misma
# precedencia que esas funciones.
# ---------------------------------------------------------------------------
ALCANCE_ADMINISTRADOR = "administrador"
ALCANCE_REFERENTE = "referente"
ALCANCE_COORDINADOR_REGIONAL = "coordinador_regional"
ALCANCE_COORDINADOR = "coordinador"

MENSAJE_ROLES_SE_PISAN = (
    "Los roles «{a}» y «{b}» no se pueden combinar: sus alcances en Becas se pisan. "
    "Un usuario puede sumar Territorial o roles de otros programas, pero solo uno entre "
    "Administrador, Coordinador, Coordinador Regional y Referente de Becas."
)
#: Variante para el operador no global cuando el otro rol queda fuera de su alcance:
#: no lo ve en el selector, así que tampoco se le nombra.
MENSAJE_ROL_SE_PISA_CON_OCULTO = (
    "El rol «{a}» no se puede combinar con un rol que el usuario ya tiene fuera de tu alcance: "
    "sus alcances en Becas se pisan. Un usuario puede sumar Territorial o roles de otros programas, "
    "pero solo uno entre Administrador, Coordinador, Coordinador Regional y Referente de Becas."
)


def _alcance_de_capacidades(codigos):
    """Tipo de alcance en Becas que fijan ``codigos``, o ``None``.

    El orden es la precedencia de las funciones de alcance de este módulo, y no es
    decorativo: el Administrador sembrado también tiene ``becas.referente`` y
    ``becas.coordinador_regional``, y el Referente y el Regional también cuentan como
    ``CAPS_GESTION``.
    """
    if CAP_ADMINISTRAR in codigos:
        return ALCANCE_ADMINISTRADOR
    if CAP_REFERENTE in codigos:
        return ALCANCE_REFERENTE
    if CAP_COORD_REGIONAL in codigos:
        return ALCANCE_COORDINADOR_REGIONAL
    if not codigos.isdisjoint(CAPS_GESTION):
        return ALCANCE_COORDINADOR
    return None


def alcances_becas_de_roles(grupos, programa=None):
    """``{pk del rol: tipo de alcance}`` de los roles que fijan un alcance en Becas.

    Cuentan solo los roles **activos** del Programa Becas (``RolMeta.programa``): un
    rol inactivo no otorga nada (``rbac.puede`` no lo mira) y un rol de otro programa
    o global no evalúa alcance de Becas. Territorial (solo ``becas.campo``) no
    aparece. Una sola consulta para todos los roles, sobre la tabla intermedia.
    """
    from django.contrib.auth.models import Group

    ids = {getattr(g, "pk", g) for g in grupos} - {None}
    if not ids:
        return {}
    programa = programa or programa_becas()  # sin ``user`` a mano: no hay memo por request
    if programa is None:
        return {}
    por_codename = {rbac.codename_de(c): c for c in (CAP_ADMINISTRAR, *CAPS_GESTION)}
    filas = Group.permissions.through.objects.filter(
        group_id__in=ids,
        group__meta__activo=True,
        group__meta__programa=getattr(programa, "pk", programa),
        permission__codename__in=list(por_codename),
    ).values_list("group_id", "permission__codename")
    capacidades = {}
    for grupo_id, codename in filas:
        capacidades.setdefault(grupo_id, set()).add(por_codename[codename])
    alcances = {grupo_id: _alcance_de_capacidades(codigos) for grupo_id, codigos in capacidades.items()}
    return {grupo_id: tipo for grupo_id, tipo in alcances.items() if tipo}


def alcance_becas_de_rol(grupo, programa=None):
    """Tipo de alcance en Becas de un rol (``administrador``, ``referente``,
    ``coordinador_regional``, ``coordinador``) o ``None``."""
    return alcances_becas_de_roles([grupo], programa=programa).get(grupo.pk)


def roles_becas_que_se_pisan(grupos, programa=None):
    """Pares ``(rol, rol)`` de ``grupos`` cuyos alcances en Becas se pisan.

    Dos roles chocan si fijan tipos de alcance **distintos**; dos del mismo tipo se
    suman sin problema, y los que no fijan ninguno (Territorial, otros programas,
    globales) se combinan con cualquiera. Devuelve un par por cada combinación de
    tipos, con los nombres en orden alfabético, para que el mensaje sea estable.
    """
    grupos = [g for g in grupos if getattr(g, "pk", None)]
    alcances = alcances_becas_de_roles(grupos, programa=programa)
    representante = {}
    for grupo in sorted(grupos, key=lambda g: (g.name.casefold(), g.pk)):
        tipo = alcances.get(grupo.pk)
        if tipo and tipo not in representante:
            representante[tipo] = grupo
    elegidos = list(representante.values())
    pares = []
    for i, primero in enumerate(elegidos):
        for segundo in elegidos[i + 1 :]:
            pares.append(tuple(sorted((primero, segundo), key=lambda g: (g.name.casefold(), g.pk))))
    return pares


def errores_roles_becas_que_se_pisan(grupos, visibles=None, programa=None):
    """Mensajes de error, uno por par de roles que se pisan (vacío si no hay).

    ``visibles`` son los ids de rol que ve quien opera (``None`` = todos). Un par en
    el que no ve ninguno de los dos no se le reporta: no lo puede resolver, y
    bloquearle la edición entera por eso lo dejaría sin poder tocar ni el teléfono.
    Si ve uno solo, el otro no se nombra.
    """
    errores = []
    for primero, segundo in roles_becas_que_se_pisan(grupos, programa=programa):
        if visibles is None or (primero.pk in visibles and segundo.pk in visibles):
            errores.append(MENSAJE_ROLES_SE_PISAN.format(a=primero.name, b=segundo.name))
        elif primero.pk in visibles or segundo.pk in visibles:
            visible = primero if primero.pk in visibles else segundo
            errores.append(MENSAJE_ROL_SE_PISA_CON_OCULTO.format(a=visible.name))
    return errores


class SegmentoScopedMixin:
    """Mixin para CBV de Becas: scoping por segmento.

    Expone :meth:`segmentos_visibles` (para filtrar querysets) y
    :meth:`assert_puede_gestionar_segmento` (para validar el acceso a un objeto
    concreto, levantando ``PermissionDenied`` → 403).
    """

    def segmentos_visibles(self):
        return segmentos_visibles(self.request.user)

    def assert_puede_gestionar_segmento(self, segmento):
        if not puede_gestionar_segmento(self.request.user, segmento):
            raise PermissionDenied("No tiene acceso a este segmento.")

    def assert_puede_operar_subsegmento(self, subsegmento):
        if not puede_operar_subsegmento(self.request.user, subsegmento):
            raise PermissionDenied("No tiene acceso a este subsegmento.")
