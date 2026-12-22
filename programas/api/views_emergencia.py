"""API de campo del módulo Emergencia: la base, los permisos y M1 (el Formulario 1 del agente).

Lo que usa la app (`Chaco-mobile`) para saber qué accesos mostrar y para mandar una familia
relevada en el barrio, con o sin señal. Mismo molde que las otras dos superficies de la app
(`programas/api/views.py`, `views_inspecciones.py`): token de DRF —el mismo login,
``/api/becas/auth/token/``—, un permiso por recurso y la regla en el servicio.

El namespace está partido por superficie, y este módulo es la base que importan los otros
(nunca al revés):

* ``views_emergencia_kits`` — M3, recepción de kits, y «mis dispositivos».
* ``views_emergencia_llegadas`` — M2-1 a M2-5 y el mapa de camas.
* ``views_emergencia_sin_derivacion`` — el ingreso directo y el aviso a la mesa (M2-6), aparte
  por la decisión 4 del PM: se tienen que poder sacar sin tocar el resto.

Lo común vive acá:

* **Los permisos.** `EmergenciaModuloPermission` es «abre el módulo de campo»
  (``emergencia_programa.modulo_de_campo_habilitado``): agente territorial o guardia de un dispositivo, **sin**
  sumar a quien solo lleva stock. Es la base de todo el namespace; solo el perfil y las vistas de stock usan
  `EmergenciaModuloConStockPermission` (``modulo_habilitado``, la función que consulta el login). `EmergenciaRelevarPermission` es
  ``emergencia.relevar`` en el programa EMERGENCIA: solo el agente crea casos.
  `EmergenciaRecibirKitPermission` (``emergencia_programa.recibe_kits``) y `EmergenciaAdmitirPermission`
  (``emergencia_programa.admite_familias``) son «recibe kits» y «admite familias» en **algún**
  dispositivo: sin eso, 403 ``SIN_MODULO``; con eso pero sin alcance sobre **ese**
  dispositivo, entrega, derivación o caso, **404**, igual que un id inexistente (plan §2, C2).
  Ninguna capacidad de otro módulo de la app (``becas.campo``, ``inspeccion.relevar``) abre
  esto, y ninguna de estas abre ``/api/becas/`` ni ``/api/dispositivos/`` (RU §6 n.° 3).
* **La vista no decide reglas** (RU-2): llama a la función del servicio —la misma que usa la
  pantalla web— y traduce lo que rechace con :meth:`_VistaDeCampo._ejecutar`:
  ``PermissionDenied`` → 404, :class:`EstadoCambio` → 409 ``{detail, estado_actual}``,
  :class:`UuidEnUso` → 409 ``UUID_EN_USO``, :class:`DniRegistrado` → 400 con ``persona_registrada``
  y ``ValidationError`` → 400 por campo.
* **M1.** `crear_caso` es la única función que crea casos y es la que usa la mesa: valida el
  Formulario 1, calcula el total y la prioridad, resuelve al responsable y es idempotente
  por ``uuid_cliente`` (RU-2, RU-16).
* **La consulta de identidad** es la de Becas (``identidad.responder_consulta_de_persona``) con
  permiso propio y **la misma cubeta** de throttle: un usuario con los dos módulos no
  duplica su cuota cambiando de ruta (hallazgo H2 del plan).
"""

from django.core.exceptions import PermissionDenied, ValidationError
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import NotFound, Throttled
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.routers import APIRootView
from rest_framework.views import APIView

from core.dni import normalizar_dni
from programas.api.serializers import (
    ConsultaPersonaEmergenciaSerializer,
    ConsultaPersonaRespuestaSerializer,
    SugerenciasPersonasSerializer,
)
from programas.api.serializers_emergencia import (
    CasoAbiertoSerializer,
    CasoEmergenciaCreadoSerializer,
    CasoEmergenciaEnvioSerializer,
    LocalidadEmergenciaSerializer,
    MiCasoEmergenciaSerializer,
    PerfilEmergenciaSerializer,
)
from programas.api.throttles import ConsultaPersonasThrottle, descontar_consulta_de_identidad
from programas.api.views_inspecciones import _respuesta_400
from programas.models import CasoEmergencia
from programas.selectors.emergencia_campo import casos_relevados_por, localidades_para_relevar
from programas.selectors.personas_sugeridas import sugerir_personas
from programas.services.emergencia import EstadoCambio, UuidEnUso, crear_caso
from programas.services.emergencia_alta import CasoAbiertoDeLaFamilia, DniRegistrado
from programas.services.emergencia_programa import (
    CAP_EMERGENCIA_RELEVAR,
    admite_familias,
    modulo_de_campo_habilitado,
    modulo_habilitado,
    puede_en_programa_emergencia,
    recibe_kits,
    roles_en_app,
)
from programas.services.formulario_app import FormularioCambio, FormularioConArchivo, requiere_archivo_de_la_app
from programas.services.identidad import responder_consulta_de_persona
from programas.services.respuestas_dispositivo import formulario_vigente, foto_vigente
from programas.services.validacion_relevamiento import RespuestasInvalidas

MENSAJE_SIN_MODULO = "El usuario no tiene acceso al módulo Emergencia."
MENSAJE_SIN_RELEVAR = (
    "El usuario no tiene permiso para relevar familias en Emergencia. "
    "Pedile a quien administra los usuarios que te sume el rol de agente territorial."
)
MENSAJE_SIN_RECIBIR_KIT = (
    "El usuario no recibe kits en ningún dispositivo. "
    "Pedile a quien arma el equipo del dispositivo que te sume con un rol que reciba kits."
)
MENSAJE_SIN_ADMITIR = (
    "El usuario no admite familias en ningún dispositivo. "
    "Pedile a quien arma el equipo del dispositivo que te sume con un rol que admita familias."
)
CODIGO_SIN_MODULO = "SIN_MODULO"
CODIGO_VALIDACION = "VALIDACION"
CODIGO_UUID_EN_USO = "UUID_EN_USO"
CODIGO_FORMULARIO_CAMBIO = "FORMULARIO_CAMBIO"

_AUTENTICACION = [TokenAuthentication, SessionAuthentication]

_SIN_TOKEN = OpenApiResponse(description="Sin token o token inválido.")
#: El 400 del DNI ya registrado y el 429 de su tope: los publican los tres extremos que crean casos (Cambio 486).
_DNI_REGISTRADO = (
    "DNI ya registrado como otra persona: el mensaje en `dni` y `persona_registrada: {apellido, nombre}`; "
    "se reenvía sin nombre ni apellido, con el DNI corregido o con `identidad_en_conflicto`."
)
_DNI_REGISTRADO_SIN_CUPO = OpenApiResponse(
    description=(
        "El DNI ya es de otra persona y el usuario agotó el tope de consultas de identidad (`personas_campo`, "
        "compartido con `personas/consultar/`). Sin el nombre; trae `Retry-After`. No se creó nada."
    )
)
_SIN_MODULO = OpenApiResponse(description="El usuario no abre el módulo Emergencia: `code: SIN_MODULO`.")
_SIN_RELEVAR = OpenApiResponse(
    description="El usuario no tiene `emergencia.relevar` en el programa Emergencia: `code: SIN_MODULO`."
)


def _400(descripcion):
    return OpenApiResponse(
        description=f"`code: VALIDACION`, `detail` legible y el detalle por campo. {descripcion}".strip()
    )


# ---------------------------------------------------------------------------
# Permisos
# ---------------------------------------------------------------------------


class EmergenciaModuloPermission(BasePermission):
    """Abre el módulo de campo: agente territorial o guardia de un dispositivo (H10 del plan).

    **No** suma a quien solo lleva stock (``stock.ver``): ese usuario recibe el 403 ``SIN_MODULO`` de siempre en toda
    la API de campo (consulta de identidades, localidades, plazas, llegadas, kits) y solo abre el perfil y el stock
    con :class:`EmergenciaModuloConStockPermission`.
    """

    # `code` además de `detail`: la app distingue «este usuario no tiene el módulo» de
    # cualquier otro 403, igual que en Becas y en el relevamiento edilicio.
    message = {"detail": MENSAJE_SIN_MODULO, "code": CODIGO_SIN_MODULO}

    def has_permission(self, request, view):
        return modulo_de_campo_habilitado(request.user)


class EmergenciaModuloConStockPermission(EmergenciaModuloPermission):
    """Abre el módulo también para quien solo lleva stock: el perfil y las vistas de stock (``modulo_habilitado``)."""

    def has_permission(self, request, view):
        return modulo_habilitado(request.user)


class EmergenciaRelevarPermission(BasePermission):
    """Exige ``emergencia.relevar`` con alcance al programa EMERGENCIA (el agente territorial)."""

    message = {"detail": MENSAJE_SIN_RELEVAR, "code": CODIGO_SIN_MODULO}

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and puede_en_programa_emergencia(user, CAP_EMERGENCIA_RELEVAR))


class EmergenciaRecibirKitPermission(BasePermission):
    """Recibe kits en **algún** dispositivo: ``emergencia.recibir_kit`` con el Equipo (RU-8, H3).

    Va después de ``EmergenciaModuloPermission``. Qué dispositivo y qué entrega son suyos lo
    decide cada vista por alcance, con 404.
    """

    message = {"detail": MENSAJE_SIN_RECIBIR_KIT, "code": CODIGO_SIN_MODULO}

    def has_permission(self, request, view):
        return recibe_kits(request.user)


class EmergenciaAdmitirPermission(BasePermission):
    """Admite familias en **algún** dispositivo: ``dispositivo.admitir`` con alcance (RU-8).

    Va después de ``EmergenciaModuloPermission``. Qué dispositivo, derivación o caso son suyos
    lo decide cada vista por alcance, con 404.
    """

    message = {"detail": MENSAJE_SIN_ADMITIR, "code": CODIGO_SIN_MODULO}

    def has_permission(self, request, view):
        return admite_familias(request.user)


# ---------------------------------------------------------------------------
# Traductores de lo que rechaza el servicio
# ---------------------------------------------------------------------------


def _errores(error):
    """Los mensajes de un ``ValidationError`` de Django: por campo si los trae, si no la lista."""
    return error.message_dict if hasattr(error, "error_dict") else error.messages


def _respuesta_de_validacion(errores):
    """El 400 de la app de campo (``detail`` legible + detalle por campo) con su ``code``."""

    respuesta = _respuesta_400(errores)
    respuesta.data["code"] = CODIGO_VALIDACION
    return respuesta


def _formulario_vigente_de_la_app(tipo_id, momento):
    """``GET .../formulario/`` del ingreso y del egreso: ``{"formulario": {definicion, version, requiere_archivo}}``
    con la versión vigente del ``momento``, o ``{"formulario": None}`` si el tipo no pide ninguno."""
    diseno = formulario_vigente(tipo_id, momento)
    if diseno is None:
        return Response({"formulario": None})
    foto = foto_vigente(diseno)
    return Response(
        {
            "formulario": {
                "definicion": foto,
                "version": diseno.version,
                "requiere_archivo": requiere_archivo_de_la_app(foto, momento),
            }
        }
    )


def _formulario_o_rechazo(validar, *, mensaje_cambio, con_archivo):
    """``(FormularioDeLaApp | None, None)`` o ``(None, respuesta)``: valida antes de escribir.

    ``validar`` es una función sin argumentos (``formulario_de_*_de_la_app`` ya armada). Traduce los rechazos:
    versión vieja → 409 ``FORMULARIO_CAMBIO``; archivo obligatorio → lo que arme ``con_archivo()``; respuestas
    que no pasan el motor → 400 ``VALIDACION`` con ``claves``."""
    try:
        return validar(), None
    except FormularioCambio:
        return None, Response(
            {"detail": mensaje_cambio, "code": CODIGO_FORMULARIO_CAMBIO}, status=status.HTTP_409_CONFLICT
        )
    except FormularioConArchivo:
        return None, con_archivo()
    except RespuestasInvalidas as error:
        respuesta = _respuesta_de_validacion({"respuestas": list(error.por_clave.values())})
        respuesta.data["claves"] = error.por_clave
        return None, respuesta


def _respuesta_409(cambio):
    """:class:`EstadoCambio` → 409 ``{detail, estado_actual}``: alguien se adelantó y la app recarga."""
    return Response({"detail": cambio.mensaje, "estado_actual": cambio.estado_actual}, status=status.HTTP_409_CONFLICT)


def _respuesta_uuid_en_uso(error):
    """:class:`UuidEnUso` → 409 ``UUID_EN_USO``: ese identificador ya es de otro envío."""
    return Response(
        {"detail": error.message_dict["uuid_cliente"][0], "code": CODIGO_UUID_EN_USO},
        status=status.HTTP_409_CONFLICT,
    )


def _respuesta_dni_registrado(error):
    """:class:`DniRegistrado` → el 400 ``VALIDACION`` de siempre, más ``persona_registrada``.

    La app en producción lo muestra como cualquier error de campo; la nueva lee
    ``persona_registrada`` para preguntar «¿Es esa persona?» sin parsear el texto (Cambio 486).
    """

    respuesta = _respuesta_de_validacion(_errores(error))
    respuesta.data["persona_registrada"] = error.persona
    return respuesta


def _respuesta_caso_abierto(error):
    """:class:`CasoAbiertoDeLaFamilia` → el 400 ``VALIDACION`` de siempre, más ``caso_abierto`` (Cambio 579).

    La app en producción lo muestra como cualquier error de campo (``detail`` y ``dni`` dicen qué hacer); la
    nueva lee ``caso_abierto`` para ofrecer «Ingresar con este caso» sin parsear el texto. Solo lleva lo que
    el modal de la guardia muestra: número, familia, personas, estado y dónde está derivada.
    """

    respuesta = _respuesta_de_validacion(_errores(error))
    respuesta.data["caso_abierto"] = CasoAbiertoSerializer(error.resumen).data
    return respuesta


def _creado_o_reenvio(repetido):
    return status.HTTP_200_OK if repetido else status.HTTP_201_CREATED


# ---------------------------------------------------------------------------
# Las bases de las vistas
# ---------------------------------------------------------------------------


class RaizApiEmergencia(APIRootView):
    """La raíz ``/api/emergencia/``: autentica igual que el resto del namespace (R0-04)."""

    authentication_classes = _AUTENTICACION
    permission_classes = [IsAuthenticated, EmergenciaModuloPermission]


class _VistaDeCampo(APIView):
    """Base de las vistas del namespace: token (o sesión) y el módulo abierto.

    Cada superficie suma su permiso (relevar, recibir kits, admitir familias) y usa los
    helpers de acá para el alcance (:meth:`_o_404`), la forma del cuerpo (:meth:`_entrada`)
    y la traducción de lo que rechaza el servicio (:meth:`_ejecutar`).
    """

    authentication_classes = _AUTENTICACION
    permission_classes = [IsAuthenticated, EmergenciaModuloPermission]

    def _o_404(self, queryset, pk):
        """El objeto de ``queryset``, o el 404 de siempre: el mismo cuerpo exista o no en otro alcance."""
        objeto = queryset.filter(pk=pk).first()
        if objeto is None:
            raise NotFound
        return objeto

    def _entrada(self, serializer_class, request):
        """El cuerpo validado en su forma, o ``(None, 400)``."""
        entrada = serializer_class(data=request.data)
        if not entrada.is_valid():
            return None, _respuesta_de_validacion(entrada.errors)
        return entrada.validated_data, None

    def _ejecutar(self, accion, sin_permiso=None):
        """Corre la función del servicio y traduce lo que rechace. Devuelve ``(resultado, respuesta)``.

        ``PermissionDenied`` es un 404: no debería llegar —el alcance ya se resolvió en la
        vista— y si llega (lo sacaron del Equipo entre una línea y la otra), lo mismo que un
        id ajeno. Quien no resuelve alcance por id (M1) pasa en ``sin_permiso`` su 403.
        """
        try:
            return accion(), None
        except PermissionDenied:
            if sin_permiso is not None:
                return None, sin_permiso
            raise NotFound from None
        except EstadoCambio as cambio:
            return None, _respuesta_409(cambio)
        except UuidEnUso as error:
            return None, _respuesta_uuid_en_uso(error)
        except CasoAbiertoDeLaFamilia as error:
            return None, _respuesta_caso_abierto(error)
        except DniRegistrado as error:
            # El nombre de la persona sale de la cubeta de la consulta de identidad (SEC-25).
            espera = descontar_consulta_de_identidad(self.request)
            if espera is not None:
                raise Throttled(wait=espera) from None
            return None, _respuesta_dni_registrado(error)
        except ValidationError as error:
            return None, _respuesta_de_validacion(_errores(error))


# ---------------------------------------------------------------------------
# Perfil, identidad y localidades
# ---------------------------------------------------------------------------


class PerfilEmergenciaView(_VistaDeCampo):
    # El login le ofrece «emergencia» a quien solo lleva stock: el perfil le dice qué abre (`stock: true`).
    permission_classes = [IsAuthenticated, EmergenciaModuloConStockPermission]

    @extend_schema(
        responses={200: PerfilEmergenciaSerializer, 401: _SIN_TOKEN, 403: _SIN_MODULO},
        description=(
            "Qué accesos del módulo abre el usuario, para armar la pantalla inicial (RU-5): M1 con `relevar`, M2 "
            "con `llegadas` (admite familias en algún dispositivo) y M3 con `kits` (recibe kits en alguno). "
            "`dispositivo` es `llegadas` o `kits`, y se mantiene por compatibilidad. Vienen todos en `false` solo "
            "para el administrador del programa Dispositivos sin esas capacidades: abre el módulo pero no tiene "
            "nada que hacer en la app."
        ),
    )
    def get(self, request):
        return Response(roles_en_app(request.user))


class ConsultarPersonaEmergenciaView(_VistaDeCampo):
    throttle_classes = [ConsultaPersonasThrottle]

    @extend_schema(
        request=ConsultaPersonaEmergenciaSerializer,
        responses={
            200: ConsultaPersonaRespuestaSerializer,
            400: OpenApiResponse(description="Falta el DNI, o el sexo viene y no es F ni M."),
            401: _SIN_TOKEN,
            403: _SIN_MODULO,
            404: OpenApiResponse(
                description=(
                    "No se la pudo identificar, o Base de Personas la informa fallecida. Sin `sexo`: "
                    "`no_en_legajo: true`, no figura en los legajos."
                )
            ),
            429: OpenApiResponse(
                description="Se superó el tope de consultas de identidad del usuario (compartido con Becas)."
            ),
            502: OpenApiResponse(description="Base de Personas falló."),
        },
        description=(
            "La misma consulta de identidad que `POST /api/becas/personas/consultar/`, con el mismo cuerpo y la "
            "misma respuesta, para quien abre Emergencia y no Becas. Si hay un legajo con ese DNI (activo o no, de "
            "cualquier género) responde el legajo (`origen: legajo`), aunque Base de Personas la encuentre con "
            "otros datos: es la persona de la que se va a colgar el caso. Sin legajo, lo de Base de Personas. "
            "Una persona que Base de Personas informa fallecida es 404. `relevamiento` se ignora. `sexo` es opcional: "
            "sin él se busca **solo en los legajos** (no se llama a Base de Personas) y responde el legajo "
            '(`origen: legajo`, con `data.sexo` en `F`/`M` si el legajo lo tiene y `""` si no) o 404 con '
            "`no_en_legajo: true`; es lo que usa la puerta del dispositivo, que sabe el DNI y no el sexo."
        ),
    )
    def post(self, request):
        cuerpo, estado = responder_consulta_de_persona(
            ConsultaPersonaEmergenciaSerializer(data=request.data), buscar_en_legajos=True
        )
        return Response(cuerpo, status=estado)


class SugerirPersonasEmergenciaView(_VistaDeCampo):
    """Sugerencias de personas del legajo mientras se escribe el DNI (#1299, punto 4).

    Es lo mismo que el paso 1 de Dispositivos (Cambio 416): ``sugerir_personas`` por prefijo,
    con apellido, nombre y DNI y nada más. Pide ``emergencia.relevar``, a diferencia de la consulta
    de persona, que alcanza con abrir el módulo (la guardia la usa en la puerta), y descuenta de
    la misma cubeta ``personas_campo`` (SEC-25): enumerar nombres por prefijo de DNI
    es una consulta de identidad por otra puerta, y una unidad de cubeta revela hasta 10 personas,
    así que acá se exigen 5 dígitos (el backoffice sigue con 3). Con menos no busca ni descuenta.
    """

    permission_classes = [IsAuthenticated, EmergenciaModuloPermission, EmergenciaRelevarPermission]
    throttle_classes = [ConsultaPersonasThrottle]
    MINIMO_DIGITOS_APP = 5

    def _digitos(self):
        return normalizar_dni(self.request.query_params.get("q", ""))

    def get_throttles(self):
        # Sin texto suficiente no se recorre el padrón: tampoco se gasta la cubeta del usuario.
        if len(self._digitos()) < self.MINIMO_DIGITOS_APP:
            return []
        return super().get_throttles()

    @extend_schema(
        parameters=[OpenApiParameter("q", str, description="Lo tecleado del DNI (5 dígitos o más).")],
        responses={
            200: SugerenciasPersonasSerializer,
            401: _SIN_TOKEN,
            403: _SIN_RELEVAR,
            429: OpenApiResponse(
                description="Se superó el tope de consultas de identidad del usuario (compartido con la consulta)."
            ),
        },
        description=(
            "Personas del legajo cuyo DNI empieza con lo tecleado, para sugerir mientras se escribe. Cada una "
            "lleva `apellido`, `nombre` y `dni`; `hay_mas` avisa que hay más de las que se devuelven (10). Con "
            "menos de 5 dígitos responde la lista vacía. Solo lectura; no registra lo tecleado."
        ),
    )
    def get(self, request):
        digitos = self._digitos()
        if len(digitos) < self.MINIMO_DIGITOS_APP:
            cuerpo = {"resultados": [], "hay_mas": False}
        else:
            cuerpo = sugerir_personas(digitos)
        respuesta = Response(cuerpo)
        respuesta["Cache-Control"] = "no-store"
        return respuesta


class LocalidadesEmergenciaView(_VistaDeCampo):
    @extend_schema(
        responses={200: LocalidadEmergenciaSerializer(many=True), 401: _SIN_TOKEN, 403: _SIN_MODULO},
        description=(
            "Las localidades que ofrece el Formulario 1, por nombre y sin paginar: la app guarda la lista entera "
            "y la refresca una vez por día. Sin coordenadas."
        ),
    )
    def get(self, request):
        return Response(localidades_para_relevar())


# ---------------------------------------------------------------------------
# M1 · El Formulario 1 del agente
# ---------------------------------------------------------------------------


class CasosEmergenciaView(_VistaDeCampo):
    """El envío del Formulario 1: una familia relevada en territorio."""

    permission_classes = [IsAuthenticated, EmergenciaRelevarPermission]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @extend_schema(
        request={"multipart/form-data": CasoEmergenciaEnvioSerializer},
        responses={
            201: CasoEmergenciaCreadoSerializer,
            200: OpenApiResponse(
                response=CasoEmergenciaCreadoSerializer,
                description=(
                    "Reenvío: ese `uuid_cliente` ya había creado un caso y se devuelve el mismo. También cuando la "
                    "familia ya tenía un caso abierto (Cambio 579): no se crea otro, vuelve el que estaba con "
                    "`ya_tenia_caso: true` y el relevamiento queda en su historial."
                ),
            ),
            400: OpenApiResponse(
                description=(
                    "El envío no es válido. Trae `code: VALIDACION`, `detail` legible y el detalle por campo: "
                    "falta `uuid_cliente`, total en cero (`total`), RN-1.3, sin dirección, foto que no es JPEG "
                    "o que pasa de 5 MB, `relevado_en` adelantada más de un día. " + _DNI_REGISTRADO
                )
            ),
            401: _SIN_TOKEN,
            403: _SIN_RELEVAR,
            409: OpenApiResponse(
                description=(
                    "`code: UUID_EN_USO`: ese `uuid_cliente` ya creó un caso de otro usuario. No se reintenta "
                    "con el mismo identificador."
                )
            ),
            429: _DNI_REGISTRADO_SIN_CUPO,
        },
        description=(
            "Crea un caso de origen territorio con su grupo familiar y hasta dos fotos. Idempotente por "
            "`uuid_cliente`: el reenvío del mismo devuelve 200 con el caso que ya existía, sin validar ni "
            "escribir nada. El total de personas y la prioridad los calcula el servidor."
        ),
    )
    def post(self, request):
        entrada = CasoEmergenciaEnvioSerializer(data=request.data)
        if not entrada.is_valid():
            return _respuesta_de_validacion(entrada.errors)
        caso, respuesta = self._ejecutar(
            lambda: crear_caso(
                usuario=request.user,
                origen=CasoEmergencia.Origen.TERRITORIO,
                datos_formulario1=entrada.datos_formulario1(),
                uuid_cliente=entrada.validated_data["uuid_cliente"],
                relevado_en=entrada.validated_data["relevado_en"],
                devolver_existente=True,
            ),
            # No debería llegar: el permiso de la vista pregunta lo mismo. Si llega, el
            # mismo cuerpo que da el permiso.
            sin_permiso=Response(EmergenciaRelevarPermission.message, status=status.HTTP_403_FORBIDDEN),
        )
        if respuesta is not None:
            return respuesta
        # La familia que ya tenía caso abierto se contesta como un reenvío: 200 con el caso que ya estaba.
        return Response(
            CasoEmergenciaCreadoSerializer(caso).data,
            status=_creado_o_reenvio(caso.ya_existia or caso.familia_ya_tenia_caso),
        )


class MisCasosEmergenciaView(_VistaDeCampo):
    permission_classes = [IsAuthenticated, EmergenciaRelevarPermission]

    @extend_schema(
        responses={200: MiCasoEmergenciaSerializer(many=True), 401: _SIN_TOKEN, 403: _SIN_RELEVAR},
        description=(
            "«Mis envíos»: los últimos 50 casos que el agente relevó en territorio, del más nuevo al más viejo, "
            "con el estado en que está cada uno. Sin paginar."
        ),
    )
    def get(self, request):
        return Response(MiCasoEmergenciaSerializer(casos_relevados_por(request.user), many=True).data)
