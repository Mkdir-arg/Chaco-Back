"""Las respuestas HTTP sobre personas que comparten varias pantallas del backoffice: las sugerencias del legajo
mientras se escribe y la consulta de identidad de «Buscar persona».

Viven fuera de `programas/views/` porque las usan varias vistas (Dispositivos y la mesa de Emergencia) y una vista que le
pide un helper a otra vista es lo que mide el ratchet de `programas/tests/test_arquitectura.py`.
"""

from django.http import JsonResponse

from core.http_cache import sin_cache
from core.rbac import puede
from programas.api.serializers import ConsultaPersonaEmergenciaSerializer
from programas.api.throttles import descontar_consulta_de_identidad
from programas.selectors.personas_sugeridas import sugerir_personas
from programas.services.estadias import CAP_VER_CIUDADANO
from programas.services.identidad import responder_consulta_de_persona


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
#: Lo mismo para el primer nivel, además de ``data``: lo que lee ``nodo-consulta-persona.js``. Una clave que la
#: consulta de la app sume mañana no llega a la web hasta que se la agregue acá.
CLAVES_DE_LA_CONSULTA_EN_LA_WEB = ("success", "origen", "error", "no_en_legajo", "fallecido")


def _solo_lo_que_completa_el_formulario(cuerpo):
    """``cuerpo`` con solo ``CLAVES_DE_LA_CONSULTA_EN_LA_WEB`` y ``data`` reducido a ``CAMPOS_DE_LA_PERSONA_EN_LA_WEB``."""

    reducido = {clave: cuerpo[clave] for clave in CLAVES_DE_LA_CONSULTA_EN_LA_WEB if clave in cuerpo}
    if isinstance(cuerpo.get("data"), dict):
        reducido["data"] = {c: cuerpo["data"][c] for c in CAMPOS_DE_LA_PERSONA_EN_LA_WEB if c in cuerpo["data"]}
    return reducido


def responder_consulta_de_identidad(request):
    """La consulta de identidad de la app, para una pantalla del backoffice (issue 1386): JSON, sin caché.

    No tiene lógica de identidad: llama a ``responder_consulta_de_persona(..., buscar_en_legajos=True)``, la función
    de ``POST /api/emergencia/personas/consultar/``, y arma el JSON con su ``(cuerpo, status)``. Expone identidad, así que descuenta de la
    cubeta ``personas_campo`` (SEC-25) —la de la app y la del rechazo «DNI ya registrado»— y, agotada, responde 429 sin
    datos y con ``Retry-After``. Solo viaja lo que la pantalla lee (listas blancas). El llamador ya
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
        cuerpo, estado = responder_consulta_de_persona(
            ConsultaPersonaEmergenciaSerializer(data=request.POST), buscar_en_legajos=True
        )
        respuesta = JsonResponse(_solo_lo_que_completa_el_formulario(cuerpo), status=estado)
    return sin_cache(respuesta)
