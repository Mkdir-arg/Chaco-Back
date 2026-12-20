"""La respuesta HTTP de las sugerencias de personas del legajo, compartida por las pantallas que la usan.

Vive fuera de `programas/views/` porque la usan varias vistas (Dispositivos y la mesa de Emergencia) y una vista que le
pide un helper a otra vista es lo que mide el ratchet de `programas/tests/test_arquitectura.py`.
"""

from django.http import JsonResponse

from core.http_cache import sin_cache
from core.rbac import puede
from programas.api.throttles import descontar_consulta_de_identidad
from programas.api.views import responder_consulta_de_persona
from programas.selectors.personas_sugeridas import sugerir_personas
from programas.services.estadias import CAP_VER_CIUDADANO


def responder_personas_sugeridas(request):
    """JSON de ``sugerir_personas`` para ``?q=``, o 403 sin ``ciudadano.ver``. Sin caché ni registro de lo tecleado.

    El llamador ya validó **su** capacidad (la de la acción que el campo completa); acá solo se pide ver personas.
    """

    if not puede(request.user, CAP_VER_CIUDADANO):
        return JsonResponse({"ok": False, "message": "No tenés permiso para realizar esta acción."}, status=403)
    # Sin registrar lo tecleado: es un DNI o un apellido, dato personal.
    return sin_cache(JsonResponse(sugerir_personas(request.GET.get("q", ""))))


#: Lo único de la persona que la web recibe: lo que completa el formulario. Lista blanca: la consulta de la app
#: también trae fecha de nacimiento y localidad, y una pantalla sin ``ciudadano.ver`` no tiene por qué verlas.
CAMPOS_DE_LA_PERSONA_EN_LA_WEB = ("nombre", "apellido", "sexo")


def _solo_lo_que_completa_el_formulario(cuerpo):
    """``cuerpo`` con ``data`` reducido a ``CAMPOS_DE_LA_PERSONA_EN_LA_WEB`` (y sin ``datos_api``). Lo demás sigue igual."""

    if not isinstance(cuerpo, dict):
        return cuerpo
    reducido = {clave: valor for clave, valor in cuerpo.items() if clave not in ("data", "datos_api")}
    if isinstance(cuerpo.get("data"), dict):
        reducido["data"] = {c: cuerpo["data"][c] for c in CAMPOS_DE_LA_PERSONA_EN_LA_WEB if c in cuerpo["data"]}
    return reducido


def responder_consulta_de_identidad(request):
    """La consulta de identidad de la app, para una pantalla del backoffice (issue 1386): JSON, sin caché.

    No tiene lógica de identidad: llama a ``responder_consulta_de_persona(..., buscar_en_legajos=True)``, la función
    de ``POST /api/emergencia/personas/consultar/``, y traduce su respuesta. Expone identidad, así que descuenta de la
    cubeta ``personas_campo`` (SEC-25) —la de la app y la del rechazo «DNI ya registrado»— y, agotada, responde 429 sin
    datos y con ``Retry-After``. En ``data`` solo viajan nombre, apellido y sexo (lista blanca). El llamador ya
    validó **su** capacidad y alcance; acá no se decide quién puede preguntar.
    """

    espera = descontar_consulta_de_identidad(request)
    if espera is not None:
        respuesta = JsonResponse(
            {"success": False, "error": "Superaste el tope de consultas de identidad. Probá de nuevo más tarde."},
            status=429,
        )
        respuesta["Retry-After"] = str(int(espera))
    else:
        consulta = responder_consulta_de_persona(request.POST, buscar_en_legajos=True)
        respuesta = JsonResponse(_solo_lo_que_completa_el_formulario(consulta.data), status=consulta.status_code)
    return sin_cache(respuesta)
