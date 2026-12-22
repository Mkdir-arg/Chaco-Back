"""Importación de personas por Excel desde el detalle del relevamiento (#1475, RN-13).

No hay pantalla propia: cada vista devuelve los dos fragmentos del detalle (el paso del modal y
la sección «Importaciones»), por AJAX. Sin JavaScript, vuelve al detalle con el aviso."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core.rbac import requiere
from programas.models import ImportacionRelevamiento, Relevamiento
from programas.selectors.importaciones import contexto_importaciones, puede_importar
from programas.services import alta_importacion, validacion_importacion
from programas.services.autorizacion import assert_alcance_relevamiento
from programas.services.importacion_relevamiento import plantilla
from programas.views.ajax_utils import is_ajax, rechazar

CAP_RELEVAMIENTO_VER = "becas.relevamiento.ver"
SIN_CAPACIDAD = "No puede importar personas a un relevamiento."


def _relevamiento(request, pk, *, importar=True):
    relevamiento = get_object_or_404(
        Relevamiento.objects.select_related("convocatoria__segmento__programa", "convocatoria__subsegmento"), pk=pk
    )
    assert_alcance_relevamiento(request.user, relevamiento)
    if importar and not puede_importar(request.user):
        raise PermissionDenied(SIN_CAPACIDAD)
    return relevamiento


@login_required
def relevamiento_importacion_plantilla(request, pk):
    """El .xlsx para completar, armado con el formulario de este relevamiento (#1472)."""
    relevamiento = _relevamiento(request, pk)
    nombre = f"plantilla-personas-relevamiento-{relevamiento.pk}.xlsx"
    return HttpResponse(
        plantilla(relevamiento),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


def _importacion(relevamiento, pk):
    return get_object_or_404(
        ImportacionRelevamiento.objects.defer("errores", "advertencias"), pk=pk, relevamiento=relevamiento
    )


def _fragmentos(request, relevamiento):
    ctx = contexto_importaciones(relevamiento, request.user)
    actual = ctx["importacion"]
    carpeta = "programas/becas/relevamientos/"
    return {
        "ok": True,
        "version": ctx["importacion_version"],
        "estado": actual.estado if actual else "",
        "corriendo": bool(actual and actual.corriendo),
        "paso": render_to_string(f"{carpeta}_importacion_paso.html", ctx, request=request)
        if ctx["puede_importar"]
        else "",
        "seccion": render_to_string(f"{carpeta}_importaciones.html", ctx, request=request),
    }


def _responder(request, relevamiento, mensaje, *, nivel="success", avisar=True):
    """``avisar=False``: el paso del modal ya lo dice, y el aviso flotante taparía sus botones."""
    if not is_ajax(request):
        messages.add_message(request, messages.WARNING if nivel == "warning" else messages.SUCCESS, mensaje)
        return redirect("becas:relevamiento_detalle", pk=relevamiento.pk)
    return JsonResponse({**_fragmentos(request, relevamiento), "message": mensaje if avisar else "", "nivel": nivel})


def _volver(relevamiento):
    return reverse("becas:relevamiento_detalle", args=[relevamiento.pk])


@login_required
@require_POST
def relevamiento_importar(request, pk):
    relevamiento = _relevamiento(request, pk)
    archivo = request.FILES.get("archivo")
    try:
        if archivo is None:
            raise ValidationError("Elegí el archivo Excel con las personas.")
        validacion_importacion.iniciar(relevamiento, archivo, request.user)
    except ValidationError as error:
        return rechazar(request, {"archivo": error.messages}, _volver(relevamiento))
    return _responder(request, relevamiento, "Recibimos el archivo. Lo estamos revisando.", avisar=False)


@login_required
@require_POST
def relevamiento_importacion_confirmar(request, pk, importacion_pk):
    relevamiento = _relevamiento(request, pk)
    try:
        importacion = alta_importacion.confirmar(_importacion(relevamiento, importacion_pk), request.user)
    except ValidationError as error:
        return rechazar(request, {"__all__": error.messages}, _volver(relevamiento))
    if importacion.estado == ImportacionRelevamiento.Estado.CON_ERRORES:
        return _responder(
            request, relevamiento, "Algo cambió desde la revisión y no se importó a nadie.", nivel="warning"
        )
    return _responder(request, relevamiento, "Empezó la importación.", avisar=False)


@login_required
@require_POST
def relevamiento_importacion_reanudar(request, pk, importacion_pk):
    relevamiento = _relevamiento(request, pk)
    if alta_importacion.reanudar(_importacion(relevamiento, importacion_pk)):
        return _responder(request, relevamiento, "La importación sigue desde donde se cortó.")
    return _responder(request, relevamiento, "La importación no necesita retomarse.", nivel="warning")


@login_required
@requiere(CAP_RELEVAMIENTO_VER)
@require_GET
@never_cache
def relevamiento_importacion_estado(request, pk):
    """Lo que el detalle consulta mientras hay algo corriendo."""
    return JsonResponse(_fragmentos(request, _relevamiento(request, pk, importar=False)))
