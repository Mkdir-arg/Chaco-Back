"""La pantalla para editar las respuestas de un caso en revisión (#1476)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from core.rbac import requiere
from programas.forms_respuestas import RespuestasCasoForm
from programas.models import Formulario
from programas.selectors.revision import CAP_REVISION_EDITAR
from programas.services.autorizacion import assert_alcance_formulario
from programas.services.catalogo_geografico import catalogos_geograficos
from programas.services.edicion_respuestas import editar_respuestas, motivo_no_editable
from programas.services.foto_campos import todos_los_campos
from programas.services.respuestas import fecha_de_referencia
from programas.urls_seguras import url_del_caso


@login_required
@requiere(CAP_REVISION_EDITAR)
@require_http_methods(["GET", "POST"])
def formulario_respuestas(request, pk):
    caso = get_object_or_404(
        Formulario.objects.select_related("relevamiento__convocatoria__segmento__programa", "ciudadano"), pk=pk
    )
    assert_alcance_formulario(request.user, caso)
    url_caso = url_del_caso(request, caso)
    with transaction.atomic():
        if request.method == "POST":
            # Tomado hasta guardar: una aprobación en paralelo espera, o ya cambió el estado que se mira acá.
            tomado = Formulario.objects.select_for_update().get(pk=pk)
            tomado.relevamiento = caso.relevamiento
            caso = tomado
        if motivo := motivo_no_editable(caso):
            messages.error(request, motivo)
            return redirect(url_caso)
        usa_catalogo = any(campo.get("fuente_opciones") for campo in todos_los_campos(caso.definicion))
        catalogos = catalogos_geograficos() if usa_catalogo else None
        form = RespuestasCasoForm(request.POST or None, caso=caso, catalogos=catalogos)
        if request.method == "POST" and form.is_valid():
            try:
                cantidad = editar_respuestas(caso, form.respuestas(), request.user)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                if cantidad:
                    messages.success(request, f"Respuestas actualizadas ({cantidad} cambio(s) registrado(s)).")
                else:
                    messages.info(request, "No hubo cambios para guardar.")
                return redirect(url_caso)
    return render(
        request,
        "programas/becas/revision/formulario_respuestas.html",
        {
            "formulario": caso,
            "form": form,
            "url_caso": url_caso,
            "catalogos": catalogos,
            "respondido_el": fecha_de_referencia(caso),
        },
    )
