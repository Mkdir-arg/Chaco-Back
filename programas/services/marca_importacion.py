"""La marca de un caso creado por la importación de un Excel (análisis #1470, RF-11).

Un caso importado sigue la misma revisión que cualquier otro, pero no es trabajo de campo del territorial:
la marca es lo que deja separarlo en los reportes. Es una traza ``importacion`` escrita al **crear** el caso,
sin columna nueva en ``Formulario``. Quién lo importó y cuándo salen de la misma traza (``editado_por`` y
``created_at``).

Módulo aparte y sin dependencias de servicios, igual que ``marca_de_oficio``, para importarlo sin ciclos.
"""

from django.db.models import Exists, OuterRef

from programas.models import TracaFormulario

CAMPO_TRAZA = "importacion"
DETALLE_MARCA = "Importado por Excel"


def es_importado(formulario_pk):
    """Consulta puntual por el índice de ``formulario_id``."""
    return TracaFormulario.objects.filter(formulario_id=formulario_pk, campo=CAMPO_TRAZA).exists()


def marcada():
    """``Exists`` correlacionado por ``formulario_id`` (indexado), para filtrar o excluir
    los importados en un queryset de ``Formulario``: nunca un ``IN`` con ids."""
    return Exists(TracaFormulario.objects.filter(formulario_id=OuterRef("pk"), campo=CAMPO_TRAZA))


def marcar(formulario, usuario):
    """Escribe la marca si el caso no la tiene. Idempotente."""
    if es_importado(formulario.pk):
        return False
    from programas.services.becas import registrar_traza

    registrar_traza(formulario, usuario, [(CAMPO_TRAZA, "", DETALLE_MARCA)])
    return True
