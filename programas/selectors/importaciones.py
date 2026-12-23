"""Lo que el detalle del relevamiento muestra de sus importaciones por Excel (#1475)."""

from django.utils import timezone

from core.rbac import puede
from programas.models import ImportacionRelevamiento
from programas.services.autorizacion import CAP_RELEVAMIENTO_IMPORTAR, programa_becas
from programas.services.cupo import get_cupo_stats
from programas.services.validacion_importacion import SIN_SENAL, motivo_no_importable, total

Estado = ImportacionRelevamiento.Estado

HISTORIAL = 10
#: Los que se listan en el modal. Los errores están todos en el Excel marcado; las advertencias de cada
#: persona quedan en las observaciones de su caso.
PROBLEMAS_A_LA_VISTA = 50

PASOS = [{"etiqueta": "Archivo"}, {"etiqueta": "Revisión"}, {"etiqueta": "Importación"}]
_PASO = {Estado.VALIDANDO: 2, Estado.LISTA: 2, Estado.EN_CURSO: 3}


def puede_importar(user):
    """La capacidad se evalúa en el Programa Becas: la de un rol de otro programa no alcanza (SEC-06)."""
    return puede(user, CAP_RELEVAMIENTO_IMPORTAR, programa=programa_becas(user))


def contexto_importaciones(relevamiento, user):
    """Historial, avance y el paso en que está el modal.

    Una sola consulta cuando no hay nada para revisar: la usa el detalle en cada visita."""
    historial = list(
        relevamiento.importaciones.select_related("usuario")
        .defer("errores", "advertencias")
        .order_by("-pk")[:HISTORIAL]
    )
    # Mientras una corre no se puede subir otra, así que la vigente siempre es la última.
    actual = historial[0] if historial else None
    if actual:
        en_marcha = actual.estado in (Estado.VALIDANDO, Estado.EN_CURSO)
        actual.interrumpida = en_marcha and (not actual.latido or actual.latido <= timezone.now() - SIN_SENAL)
        actual.corriendo = en_marcha and not actual.interrumpida
    importa = puede_importar(user)
    motivo = motivo_no_importable(relevamiento)
    ctx = {
        "relevamiento": relevamiento,
        "importaciones": historial,
        "importacion": actual,
        "puede_importar": importa,
        "importacion_disponible": importa and not motivo,
        "importacion_motivo": motivo,
        "importacion_pasos": PASOS,
        "importacion_paso": _PASO.get(actual.estado, 1) if actual else 1,
        "importacion_version": version(actual),
    }
    if importa and actual and actual.estado == Estado.LISTA:
        ctx["importacion_resumen"] = _resumen(relevamiento, actual)
    if importa and actual and actual.estado in (Estado.LISTA, Estado.CON_ERRORES):
        problemas = actual.advertencias if actual.estado == Estado.LISTA else actual.errores
        ctx["importacion_problemas"] = problemas[:PROBLEMAS_A_LA_VISTA]
        ctx["importacion_problemas_sin_mostrar"] = total(problemas[PROBLEMAS_A_LA_VISTA:])
    return ctx


def version(importacion):
    """Cambia cuando hay algo nuevo para dibujar. El HTML no sirve para comparar: cada render trae otro token CSRF."""
    if importacion is None:
        return ""
    return f"{importacion.pk}-{importacion.estado}-{importacion.procesadas}-{int(importacion.interrumpida)}"


def _resumen(relevamiento, importacion):
    """RF-5. Los lugares del segmento no aplican a una convocatoria informativa, que no aprueba a nadie."""
    convocatoria = relevamiento.convocatoria
    return {
        "personas": importacion.total_filas,
        "amplia_cupo": max(relevamiento.lugares_ocupados + importacion.total_filas - relevamiento.cupo_maximo, 0),
        "cupo": relevamiento.cupo_maximo,
        "libres_segmento": (
            None if convocatoria.es_informativa else get_cupo_stats(convocatoria.segmento)["cupo_disponible"]
        ),
        "advertencias": total(importacion.advertencias),
    }
