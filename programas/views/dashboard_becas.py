"""Solapa «Dashboard» del programa Becas (análisis #366, Cambio 64).

Dos vistas de solo lectura: los datos en JSON para la solapa y la exportación.
Ninguna calcula nada por su cuenta: todo sale de ``programas.services.dashboard_becas``.

Permisos (RN-1, RN-2): ``becas.reportes.ver`` para ver y ``becas.reportes.exportar`` para
descargar, evaluados sobre el programa Becas igual que en el módulo de reportes, más el
programa SIIS visible para el usuario (mismo criterio que la pantalla del programa).
"""

import logging

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseBadRequest, HttpResponseServerError, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_GET

from core.rbac import puede
from programas.forms_reportes import DashboardBecasFiltroForm
from programas.models import ProgramaSiis
from programas.services import dashboard_becas
from programas.services.autorizacion import (
    convocatorias_visibles,
    programa_becas,
    programas_siis_visibles,
    puede_relevamiento_publico,
)
from programas.services.exportacion_reportes import (
    respuesta_csv_en_streaming,
    respuesta_libro,
    respuesta_reporte,
)
from programas.services.reportes import ReportePerezoso

logger = logging.getLogger(__name__)

CAP_VER = "becas.reportes.ver"
CAP_EXPORTAR = "becas.reportes.exportar"
FORMATOS = ("xlsx", "csv")


def puede_ver_dashboard(user):
    return puede(user, CAP_VER, programa=programa_becas(user))


def puede_exportar_dashboard(user):
    return puede(user, CAP_EXPORTAR, programa=programa_becas(user))


def _programa_o_403(request, pk, capacidad):
    """El programa pedido, si el usuario tiene la capacidad y además lo ve."""
    if not puede(request.user, capacidad, programa=programa_becas(request.user)):
        raise PermissionDenied("No tiene acceso al dashboard de Becas.")
    programa = get_object_or_404(ProgramaSiis, pk=pk)
    if not programas_siis_visibles(request.user).filter(pk=programa.pk).exists():
        raise PermissionDenied("No tiene acceso a este programa.")
    return programa


def _errores(form):
    errores = list(form.non_field_errors())
    for campo, lista in form.errors.items():
        if campo != "__all__":
            errores.extend(f"{form.fields[campo].label or campo}: {e}" for e in lista)
    return errores or ["Revisá los filtros ingresados."]


def _mensaje_error(etapa, exc):
    """Texto para la pantalla: qué etapa falló y el tipo de error, sin detalles internos.
    El traceback completo va al log del servidor con ``logger.exception``."""
    return f"No se pudieron calcular {etapa} ({type(exc).__name__}). El error quedó registrado en el servidor."


@login_required
@require_GET
def programa_dashboard_datos(request, pk):
    """JSON con todos los bloques para el recorte pedido (CA-2). ``?recalcular=1``
    saltea la caché (RN-17)."""
    programa = _programa_o_403(request, pk, CAP_VER)
    form = DashboardBecasFiltroForm(request.GET, user=request.user, programa=programa)
    if not form.is_valid():
        return JsonResponse({"errores": _errores(form)}, status=400)
    filtros = form.filtros()
    # Por etapas: si fallan las métricas no hay tablero (500 con la etapa); si falla
    # solo la pregunta elegida, el tablero se muestra igual y la tarjeta avisa. En los
    # dos casos el traceback queda en el log del servidor.
    recalcular = request.GET.get("recalcular") == "1"
    try:
        # El alcance (ids de segmentos, convocatorias y relevamientos) se resuelve una
        # sola vez y lo comparten la clave de caché, las métricas y las respuestas.
        alcance = dashboard_becas.resolver_alcance(request.user, programa, filtros)
        # G1b-12: «Actualizar» recalcula el tablero entero; se atiende como mucho uno
        # cada RECALCULO_MINIMO segundos por recorte y el resto sale de la caché, que
        # por RN-17 nunca tiene más de 5 minutos.
        if recalcular and not dashboard_becas.recalculo_permitido(programa, filtros, alcance.huella):
            recalcular = False
        datos, desde_cache = dashboard_becas.metricas_cacheadas(
            request.user, programa, filtros, recalcular=recalcular, alcance=alcance
        )
    except Exception as exc:  # noqa: BLE001 — se registra y se informa la etapa
        logger.exception("dashboard becas: fallo al calcular las métricas (programa=%s, filtros=%s)", pk, filtros)
        return JsonResponse({"errores": [_mensaje_error("las métricas", exc)]}, status=500)
    clave = form.clave_pregunta()
    respuestas, avisos = None, []
    if clave:
        try:
            distribucion, _ = dashboard_becas.distribucion_cacheada(
                request.user, programa, filtros, clave, recalcular=recalcular, alcance=alcance, catalogo=form.preguntas
            )
            respuestas = distribucion.to_dict()
        except Exception as exc:  # noqa: BLE001
            logger.exception("dashboard becas: fallo al calcular las respuestas (programa=%s, pregunta=%s)", pk, clave)
            avisos.append(_mensaje_error("las respuestas de la pregunta elegida", exc))
    convocatoria = form.cleaned_data.get("convocatoria")
    return JsonResponse(
        {
            "datos": datos.to_dict(),
            "desde_cache": desde_cache,
            "respuestas": respuestas,
            "avisos": avisos,
            "opciones": {"relevamientos": form.relevamientos_de(convocatoria)},
            # Lo que quedó aplicado después de limpiar selecciones inválidas (RN-5, RN-6).
            "filtros_aplicados": {
                "periodo": form.cleaned_data.get("periodo"),
                "segmento": getattr(form.cleaned_data.get("segmento"), "pk", None),
                "convocatoria": getattr(convocatoria, "pk", None),
                "relevamiento": getattr(form.cleaned_data.get("relevamiento"), "pk", None),
                "canal": form.cleaned_data.get("canal") or "",
                "pregunta": clave,
            },
        }
    )


@login_required
@require_GET
def programa_dashboard_exportar(request, pk, formato):
    """``xlsx`` → libro con una hoja por bloque · ``csv?bloque=<codigo>`` → un bloque.
    Siempre con los filtros aplicados y el alcance en el encabezado (RN-16)."""
    if formato not in FORMATOS:
        return HttpResponseBadRequest("Formato de exportación no válido.")
    programa = _programa_o_403(request, pk, CAP_EXPORTAR)
    form = DashboardBecasFiltroForm(request.GET, user=request.user, programa=programa)
    if not form.is_valid():
        # text/plain: el mensaje de un ChoiceField inválido repite el valor crudo del GET,
        # y como text/html (el default) se ejecutaría en el navegador (XSS reflejado).
        return HttpResponseBadRequest(" ".join(_errores(form)), content_type="text/plain; charset=utf-8")
    filtros = form.filtros()
    codigo = request.GET.get("bloque", "resumen")
    try:
        alcance = dashboard_becas.resolver_alcance(request.user, programa, filtros)
        datos, _ = dashboard_becas.metricas_cacheadas(request.user, programa, filtros, alcance=alcance)
        # Las distribuciones cuestan una consulta por pregunta sobre todo el recorte y
        # alimentan **un solo** bloque (G1b-11): el CSV de cualquier otro no las pide.
        distribuciones = ()
        if formato == "xlsx" or codigo == "respuestas":
            distribuciones = dashboard_becas.distribuciones_cacheadas(
                request.user, programa, filtros, alcance=alcance, catalogo=form.preguntas
            )
        bloques = dashboard_becas.bloques_exportacion(datos, distribuciones)
        nombre = f"becas_dashboard_{slugify(programa.nombre) or programa.pk}_{timezone.localdate():%Y-%m-%d}"
        if formato == "xlsx":
            return respuesta_libro(list(bloques.values()), nombre, alcance=datos.alcance)
        if codigo not in bloques:
            return HttpResponseBadRequest("Bloque de exportación no válido.")
        _, reporte = bloques[codigo]
        return respuesta_reporte(reporte, "csv", f"{nombre}_{codigo}", alcance=datos.alcance)
    except Exception as exc:  # noqa: BLE001 — incluye armar el archivo: un texto raro no puede dar un 500 mudo
        logger.exception("dashboard becas: fallo al exportar (programa=%s, formato=%s, bloque=%s)", pk, formato, codigo)
        return HttpResponseServerError(_mensaje_error("los datos para exportar", exc))


@login_required
@require_GET
def programa_dashboard_respuestas(request, pk, convocatoria_pk, formato):
    """**Un registro por caso** de la convocatoria y una columna por pregunta (Cambio
    65), en ``xlsx`` o en ``csv``. Exige la capacidad de exportar y que la convocatoria
    sea del programa y esté dentro del alcance del usuario; si no, 404 como el resto
    del backoffice.

    Los dos formatos salen del **mismo** reporte: mismas columnas, mismo orden y mismos
    valores. El CSV existe porque armar el xlsx de 20.000 casos son ~7 s de CPU con el
    GIL tomado y el mismo contenido en CSV son ~0,7 s (PERF-03, banco `mariadb:10.11`);
    quien necesite la planilla la sigue bajando igual.

    Las filas se arman **por lotes mientras se escribe el archivo** (PERF-03 punto 3), y
    el CSV además se transmite con `StreamingHttpResponse`: una convocatoria de 40.000
    casos no tiene que estar entera en memoria ni esperar al último caso para que empiece
    a bajar algo."""
    if formato not in FORMATOS:
        return HttpResponseBadRequest("Formato de exportación no válido.")
    programa = _programa_o_403(request, pk, CAP_EXPORTAR)
    convocatoria = get_object_or_404(
        convocatorias_visibles(request.user).filter(segmento__programa=programa).select_related("segmento"),
        pk=convocatoria_pk,
    )
    loop = request.GET.get("loop", "")
    try:
        # SEC-22: el XLSX traía DNI, celular, email, GPS y respuestas de los casos del
        # link público aunque el usuario no tuviera RN-P13 y no los viera en pantalla.
        incluir_publicos = puede_relevamiento_publico(request.user, programa=programa_becas(request.user))
        nombre = f"becas_respuestas_{slugify(convocatoria.nombre) or convocatoria.pk}_{timezone.localdate():%Y-%m-%d}"
        if loop and formato == "csv":
            # RN-L14 (#1498): el CSV de un loop es un archivo aparte, con el mismo alcance.
            return _csv_de_un_loop(request, convocatoria, loop, nombre, incluir_publicos)
        reporte, alcance = dashboard_becas.respuestas_por_persona_en_lotes(
            convocatoria, incluir_publicos=incluir_publicos
        )
        if formato == "csv":
            # Lo que falle de acá en adelante pasa con la respuesta ya empezada: no hay
            # 500 que mandar, así que lo único que se puede hacer es dejarlo en el log y
            # cortar la descarga (el archivo queda incompleto, no silenciosamente corto).
            vigilado = ReportePerezoso(reporte.encabezados, _vigilar(reporte.filas, convocatoria_pk))
            return respuesta_csv_en_streaming(request, vigilado, nombre, alcance=alcance)
        # RN-L14 (#1498): una hoja más por loop; sin loops el libro es el de siempre.
        loops = dashboard_becas.respuestas_de_loops_en_lotes(convocatoria, incluir_publicos=incluir_publicos)
        hojas = [("Respuestas", reporte)] + [(de_loop.titulo, de_loop.reporte) for de_loop in loops]
        return respuesta_libro(hojas, nombre, alcance=alcance)
    except Http404:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("dashboard becas: fallo al exportar respuestas por persona (convocatoria=%s)", convocatoria_pk)
        return HttpResponseServerError(_mensaje_error("las respuestas por persona", exc))


def _csv_de_un_loop(request, convocatoria, loop, nombre, incluir_publicos):
    """El CSV de las filas de un loop de la convocatoria (``?loop=<clave>``). Un loop que el
    formulario vigente no tiene es 404, como una convocatoria ajena."""
    loops = dashboard_becas.respuestas_de_loops_en_lotes(convocatoria, incluir_publicos=incluir_publicos)
    de_loop = next((r for r in loops if r.clave == loop), None)
    if de_loop is None:
        raise Http404("La convocatoria no tiene ese grupo repetible.")
    vigilado = ReportePerezoso(de_loop.reporte.encabezados, _vigilar(de_loop.reporte.filas, convocatoria.pk))
    alcance = (
        f"Convocatoria {convocatoria.nombre} · {de_loop.titulo}: una fila por fila respondida, todos los "
        f"estados, sin filtro de período · generado el {timezone.localtime():%d/%m/%Y %H:%M}"
    )
    return respuesta_csv_en_streaming(
        request, vigilado, f"{nombre}_{slugify(de_loop.titulo) or 'loop'}", alcance=alcance
    )


def _vigilar(filas, convocatoria_pk):
    """Las mismas filas, pero si una revienta queda en el log con la convocatoria."""
    try:
        yield from filas
    except Exception:
        logger.exception(
            "dashboard becas: fallo al transmitir las respuestas por persona (convocatoria=%s)", convocatoria_pk
        )
        raise
