"""API de campo de Emergencia, M2-6: la familia llegó sin derivación.

«Ingresar igual» (`IngresoDirectoView`) y «Avisar a la mesa» (`AvisarALaMesaView`) van en su
propio módulo a propósito (decisión 4 del PM): se tienen que poder sacar sin tocar el resto.
Para eso alcanza con borrar este archivo y sus dos rutas de ``api_emergencia_urls``: ni la
base (``views_emergencia``) ni las llegadas (``views_emergencia_llegadas``) importan de acá.

Las dos son **idempotentes** por ``uuid_cliente``: es lo único de M2 que la app encola sin señal.

«Ingresar con este caso» (`IngresarConCasoView`) y «Avisar a la mesa» sobre el caso que la familia ya tenía
(`AvisarConCasoView`, Cambio 658) son las dos salidas del modal «Esta familia ya tiene un caso abierto» de la
web: reciben solo el DNI, sin Formulario 1, y no se encolan.
"""

from django.core.exceptions import PermissionDenied
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from programas.api.serializers_emergencia import (
    AvisoALaMesaSerializer,
    ConCasoAbiertoEnvioSerializer,
    IngresoDirectoEnvioSerializer,
    IngresoDirectoSerializer,
)
from programas.api.views_emergencia import (
    _DNI_REGISTRADO,
    _DNI_REGISTRADO_SIN_CUPO,
    _SIN_TOKEN,
    _400,
    _creado_o_reenvio,
    _respuesta_de_validacion,
)
from programas.api.views_emergencia_llegadas import (
    _AJENO,
    _CAMBIO,
    _SIN_ADMITIR,
    BuscarFamiliaThrottle,
    _filas,
    _VistaDeLlegadas,
)
from programas.models import CasoEmergencia
from programas.services import emergencia_alojar as servicio_alojar

_CASO_ABIERTO = (
    " Si la familia ya tiene un caso abierto en otra institución, o ya alojado o ingresado donde no se puede "
    "sumar, trae además `caso_abierto` (`{id, numero, familia, personas, estado, estado_texto, derivada_a, "
    "derivada_en, derivada_a_otra, en_este_dispositivo}`) y no se crea nada (Cambio 579)."
)


_SIN_CUPO = OpenApiResponse(
    description="Se superó el tope de búsquedas por DNI del usuario (`emergencia_buscar`). Trae `Retry-After`."
)


def _opera_el_ingreso(request, caso_pk):
    """¿Hoy el usuario tiene alcance sobre la última derivación del caso? (la guarda de un GET del caso)."""
    try:
        servicio_alojar.ingreso_sin_candado(caso_pk, request.user)
    except PermissionDenied:
        return False
    return True


def _cuerpo_del_ingreso(request, caso):
    """Lo que contestan los dos ingresos sin derivación, con las filas recién leídas."""
    caso_leido, datos = _filas(caso.pk)
    return IngresoDirectoSerializer(
        {
            "caso": caso_leido,
            "reservadas": caso.reservadas,
            "faltantes": caso.faltantes,
            # No se devuelven personas de un ingreso al que el usuario no tiene alcance (RU-9).
            "integrantes": datos["integrantes"] if _opera_el_ingreso(request, caso.pk) else [],
            "ya_tenia_caso": caso.familia_ya_tenia_caso,
        }
    ).data


def _cuerpo_del_aviso(caso):
    caso_leido = CasoEmergencia.objects.select_related("grupo").get(pk=caso.pk)
    return AvisoALaMesaSerializer({"caso": caso_leido, "ya_tenia_caso": caso.familia_ya_tenia_caso}).data


class IngresoDirectoView(_VistaDeLlegadas):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @extend_schema(
        request={"multipart/form-data": IngresoDirectoEnvioSerializer},
        responses={
            201: IngresoDirectoSerializer,
            200: OpenApiResponse(
                response=IngresoDirectoSerializer,
                description="Reenvío: ese `uuid_cliente` ya había creado el caso y se devuelve el mismo.",
            ),
            400: _400(
                "Lo mismo que el envío de M1 (§6) salvo la dirección, que es opcional; `plazas`: no hay camas "
                "libres; `dispositivo`: no recibe familias. " + _DNI_REGISTRADO + _CASO_ABIERTO
            ),
            401: _SIN_TOKEN,
            403: _SIN_ADMITIR,
            404: _AJENO,
            409: OpenApiResponse(
                description="`code: UUID_EN_USO`: ese `uuid_cliente` ya creó un caso de otro usuario."
            ),
            429: _DNI_REGISTRADO_SIN_CUPO,
        },
        description=(
            "M2-6 «Ingresar igual»: la familia llegó sin derivación. Crea el caso de origen dispositivo con el "
            "ingreso en curso, reserva las camas que alcancen y deja las N filas. **Idempotente** por "
            "`uuid_cliente`: es lo único de M2 que la app encola sin señal. **Una familia, un caso abierto** "
            "(Cambio 579): si la familia ya tiene uno, el ingreso se suma a ese caso (y, si estaba derivada a otra "
            "institución, la derivación se cancela y se avisa a la mesa) y la respuesta trae `ya_tenia_caso: true`."
        ),
    )
    def post(self, request, dispositivo_id):
        dispositivo = self._dispositivo(request, dispositivo_id)
        entrada = IngresoDirectoEnvioSerializer(data=request.data)
        if not entrada.is_valid():
            return _respuesta_de_validacion(entrada.errors)
        caso, respuesta = self._ejecutar(
            lambda: servicio_alojar.ingreso_directo(
                dispositivo=dispositivo,
                usuario=request.user,
                datos_formulario1=entrada.datos_formulario1(),
                uuid_cliente=entrada.validated_data["uuid_cliente"],
            )
        )
        if respuesta is not None:
            return respuesta
        cuerpo = _cuerpo_del_ingreso(request, caso)
        return Response(cuerpo, status=_creado_o_reenvio(caso.ya_existia))


class AvisarALaMesaView(_VistaDeLlegadas):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @extend_schema(
        request={"multipart/form-data": IngresoDirectoEnvioSerializer},
        responses={
            201: AvisoALaMesaSerializer,
            200: OpenApiResponse(
                response=AvisoALaMesaSerializer,
                description="Reenvío: ese `uuid_cliente` ya había creado el caso y se devuelve el mismo.",
            ),
            400: _400(
                "Lo mismo que el envío de M1 (§6) salvo la dirección, que es opcional. "
                + _DNI_REGISTRADO
                + " También si la familia ya tiene una derivación `PENDIENTE` o `ACEPTADA` hacia este mismo "
                "dispositivo (de cualquier edificio): `detail` dice a cuál y no se crea el caso (Cambio 553)."
                + _CASO_ABIERTO
            ),
            401: _SIN_TOKEN,
            403: _SIN_ADMITIR,
            404: _AJENO,
            409: OpenApiResponse(
                description="`code: UUID_EN_USO`: ese `uuid_cliente` ya creó un caso de otro usuario."
            ),
            429: _DNI_REGISTRADO_SIN_CUPO,
        },
        description=(
            "M2-6 «Avisar a la mesa»: la familia está en la puerta y no hay derivación. Crea el caso `NUEVO` con la "
            "marca «En la puerta de …»; la mesa lo deriva y la guardia busca de nuevo. No exige camas libres. "
            "Idempotente por `uuid_cliente`. **Una familia, un caso abierto** (Cambio 579): si ya tiene uno, el aviso "
            "se suma a ese caso y la respuesta trae `ya_tenia_caso: true`."
        ),
    )
    def post(self, request, dispositivo_id):
        dispositivo = self._dispositivo(request, dispositivo_id)
        entrada = IngresoDirectoEnvioSerializer(data=request.data)
        if not entrada.is_valid():
            return _respuesta_de_validacion(entrada.errors)
        caso, respuesta = self._ejecutar(
            lambda: servicio_alojar.avisar_a_la_mesa(
                dispositivo=dispositivo,
                usuario=request.user,
                datos_formulario1=entrada.datos_formulario1(),
                uuid_cliente=entrada.validated_data["uuid_cliente"],
            )
        )
        if respuesta is not None:
            return respuesta
        return Response(_cuerpo_del_aviso(caso), status=_creado_o_reenvio(caso.ya_existia))


class _ConCasoAbiertoView(_VistaDeLlegadas):
    """Las salidas de «Esta familia ya tiene un caso abierto» (Cambio 658). Reciben el DNI, **nunca** el caso.

    El caso lo resuelve el servicio: un id armado a mano no puede sumar a la guardia a un caso ajeno. Como la
    respuesta dice si un DNI tiene un caso abierto, gasta la misma cubeta que la búsqueda por DNI.
    """

    throttle_classes = [BuscarFamiliaThrottle]

    def _con_caso(self, request, dispositivo_id, accion):
        dispositivo = self._dispositivo(request, dispositivo_id)
        entrada = ConCasoAbiertoEnvioSerializer(data=request.data)
        if not entrada.is_valid():
            return None, _respuesta_de_validacion(entrada.errors)
        return self._ejecutar(
            lambda: accion(dispositivo=dispositivo, usuario=request.user, dni=entrada.validated_data["dni"])
        )


class IngresarConCasoView(_ConCasoAbiertoView):
    @extend_schema(
        request=ConCasoAbiertoEnvioSerializer,
        responses={
            200: IngresoDirectoSerializer,
            400: _400(
                "`dni`: falta, la familia no tiene un caso abierto, o tiene una derivación pendiente a este "
                "dispositivo (se acepta); `plazas`: no hay camas libres; `dispositivo`: no recibe familias."
                + _CASO_ABIERTO
            ),
            401: _SIN_TOKEN,
            403: _SIN_ADMITIR,
            404: _AJENO,
            409: _CAMBIO,
            429: _SIN_CUPO,
        },
        description=(
            "«Ingresar con este caso» (Cambio 658): ingresa a la familia sobre el `caso_abierto` que devolvió "
            "`buscar`, sin cargar el Formulario 1. Ofrecerlo solo si `puede_ingresar_con_caso` es `true`. Una "
            "derivación pendiente a otra institución se cancela; con el caso alojado acá, el ingreso se reabre para "
            "sumar a quienes llegaron. No se encola: repetirlo con el ingreso ya en curso devuelve el mismo ingreso."
        ),
    )
    def post(self, request, dispositivo_id):
        caso, respuesta = self._con_caso(request, dispositivo_id, servicio_alojar.ingresar_con_caso_abierto)
        if respuesta is not None:
            return respuesta
        return Response(_cuerpo_del_ingreso(request, caso))


class AvisarConCasoView(_ConCasoAbiertoView):
    @extend_schema(
        request=ConCasoAbiertoEnvioSerializer,
        responses={
            200: AvisoALaMesaSerializer,
            400: _400(
                "`dni`: falta o la familia no tiene un caso abierto. También si ya está derivada, ingresando o "
                "alojada en este dispositivo: no hay nada que avisar." + _CASO_ABIERTO
            ),
            401: _SIN_TOKEN,
            403: _SIN_ADMITIR,
            404: _AJENO,
            409: _CAMBIO,
            429: _SIN_CUPO,
        },
        description=(
            "«Avisar a la mesa» sobre el `caso_abierto` que devolvió `buscar` (Cambio 658), sin cargar el "
            "Formulario 1. Ofrecerlo solo si `puede_avisar_a_la_mesa` es `true`. No exige camas libres. Una "
            "derivación pendiente a otra institución se cancela. No se encola."
        ),
    )
    def post(self, request, dispositivo_id):
        caso, respuesta = self._con_caso(request, dispositivo_id, servicio_alojar.avisar_con_caso_abierto)
        if respuesta is not None:
            return respuesta
        return Response(_cuerpo_del_aviso(caso))
