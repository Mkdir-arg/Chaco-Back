"""API de campo: egreso por persona y cambio de plaza de una estadía (Cambio 597).

Vale para cualquier dispositivo y edificio, con el alcance de siempre (Cambio 523): una estadía de un
edificio que el usuario no ve, o inexistente, es un **404**; verla pero no tener la capacidad de la acción
(``dispositivo.egresar`` / ``dispositivo.admitir``) es un **403**. Las vistas solo orquestan:
``estadias.egresar_persona`` y ``estadias.cambiar_plaza`` son las de la web, con sus mismas reglas.

Si el tipo del dispositivo pide un formulario de egreso, la app lo pide (``GET .../egreso/formulario/``) y lo manda
junto al egreso (``formulario: {version, respuestas}``), igual que el ingreso (Cambio 614): se valida antes de escribir
y el egreso y las respuestas entran en una transacción. Sin ``formulario`` el egreso sigue siendo un 409
``EGRESO_CON_FORMULARIO`` (la app vieja), y un archivo obligatorio se hace desde el backoffice. Las firmas viajan en la respuesta (imagen PNG en base64).
"""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.response import Response

from core.archivos import archivos_atomicos
from programas.api.serializers_emergencia_estadias import (
    AccionDeEstadiaSerializer,
    CambiarPlazaEnvioSerializer,
    EgresarEnvioSerializer,
    MotivoEgresoSerializer,
    PlazasParaCambioSerializer,
)
from programas.api.serializers_emergencia_ingreso import FormularioDeIngresoRespuestaSerializer
from programas.api.serializers_emergencia_plazas import MapaDelEdificioSerializer
from programas.api.views_emergencia import _SIN_MODULO, _SIN_TOKEN, _respuesta_de_validacion, _VistaDeCampo
from programas.models import Estadia, MomentoFormulario, MotivoEgreso, Plaza
from programas.services.dispositivos import puede_operar_plaza
from programas.services.estadias import CAP_ADMITIR, CAP_EGRESAR, asignar_plaza, cambiar_plaza, egresar_con_formulario
from programas.services.ingreso import (
    FormularioCambio,
    IngresoConArchivo,
    formulario_de_egreso_de_la_app,
    plazas_para_ingresar,
)
from programas.services.plazas_app import edificio_de_plazas, mapa_del_edificio, q_plazas_en_alcance
from programas.services.respuestas_dispositivo import formulario_vigente, foto_vigente
from programas.services.validacion_relevamiento import RespuestasInvalidas, requiere_archivo

CODIGO_EGRESO_CON_FORMULARIO = "EGRESO_CON_FORMULARIO"
MENSAJE_EGRESO_CON_FORMULARIO = "Este egreso se registra desde el backoffice."
CODIGO_FORMULARIO_CAMBIO = "FORMULARIO_CAMBIO"
MENSAJE_FORMULARIO_CAMBIO = "El formulario de egreso cambió. Volvé a cargarlo."
MENSAJE_SIN_EGRESAR = "No tenés permiso para registrar egresos en este dispositivo."
MENSAJE_SIN_CAMBIAR = "No tenés permiso para cambiar de plaza a personas de este dispositivo."

_AJENA = OpenApiResponse(description="La estadía no existe o es de un edificio que el usuario no ve.")
_SIN_CAPACIDAD = OpenApiResponse(description="Ve la estadía pero no tiene la capacidad de la acción.")


def _mapa_actualizado(request, dispositivo, edificio_id):
    """El mapa del edificio indicado, para que la app repinte sin otro pedido (``None`` si no hay edificio)."""
    if edificio_id is None:
        return None
    edificio = edificio_de_plazas(request.user, dispositivo, edificio_id)
    if edificio is None:
        return None
    return MapaDelEdificioSerializer(mapa_del_edificio(request.user, dispositivo, edificio)).data


class _VistaDeEstadia(_VistaDeCampo):
    def _estadia(self, request, pk):
        """La estadía de un edificio que el usuario ve, o 404 (el mismo cuerpo exista o no)."""
        consulta = Estadia.objects.select_related("ciudadano", "dispositivo__tipo", "plaza__sector").filter(
            q_plazas_en_alcance(request.user, "dispositivo_id", "plaza__sector__edificio_id")
        )
        return self._o_404(consulta, pk)

    @staticmethod
    def _sin_capacidad(mensaje):
        return Response({"detail": mensaje, "code": "SIN_PERMISO"}, status=status.HTTP_403_FORBIDDEN)


class MotivosEgresoView(_VistaDeCampo):
    @extend_schema(
        responses={200: MotivoEgresoSerializer(many=True), 401: _SIN_TOKEN, 403: _SIN_MODULO},
        description="El catálogo de motivos de egreso vigentes (`activo`), en el orden del backoffice.",
    )
    def get(self, request):
        motivos = MotivoEgreso.objects.filter(activo=True).values("id", "nombre")
        return Response(MotivoEgresoSerializer(motivos, many=True).data)


class EgresoFormularioView(_VistaDeEstadia):
    @extend_schema(
        responses={200: FormularioDeIngresoRespuestaSerializer, 401: _SIN_TOKEN, 403: _SIN_CAPACIDAD, 404: _AJENA},
        description=(
            "El formulario de **Egreso** vigente del tipo del dispositivo, en el formato de los relevamientos "
            "(`{definicion, version}`), o `formulario: null` si el tipo no pide ninguno. `requiere_archivo` avisa que "
            "tiene un campo de **archivo** obligatorio: ese egreso se registra desde el backoffice (409 "
            "`EGRESO_CON_FORMULARIO` al confirmar). Las firmas no bloquean: viajan en la respuesta como "
            '`{firma: "data:image/png;base64,…", firmante: {nombre, dni}}`. Lo ve quien puede egresar a esa persona.'
        ),
    )
    def get(self, request, pk):
        estadia = self._estadia(request, pk)
        if not puede_operar_plaza(request.user, estadia.dispositivo, estadia.plaza_id, CAP_EGRESAR):
            return self._sin_capacidad(MENSAJE_SIN_EGRESAR)
        diseno = formulario_vigente(estadia.dispositivo.tipo_id, MomentoFormulario.EGRESO)
        if diseno is None:
            return Response({"formulario": None})
        foto = foto_vigente(diseno)
        return Response(
            {
                "formulario": {
                    "definicion": foto,
                    "version": diseno.version,
                    "requiere_archivo": requiere_archivo(foto, firma_bloquea=False),
                }
            }
        )


class EgresarEstadiaView(_VistaDeEstadia):
    @extend_schema(
        request=EgresarEnvioSerializer,
        responses={
            200: AccionDeEstadiaSerializer,
            400: OpenApiResponse(
                description=(
                    "Motivo, destino, fecha o estado inválidos, o respuestas del formulario "
                    "(`code: VALIDACION`, `claves: {clave: texto}`)."
                )
            ),
            401: _SIN_TOKEN,
            403: _SIN_CAPACIDAD,
            404: _AJENA,
            409: OpenApiResponse(
                description=(
                    "`code: EGRESO_CON_FORMULARIO` (el tipo pide formulario y no vino, o pide un archivo "
                    "obligatorio: se registra en el backoffice) o `code: FORMULARIO_CAMBIO` (la versión ya no es la "
                    "vigente: recargarlo)."
                )
            ),
        },
        description=(
            "Registra el egreso de **una** persona (`egresar_persona`). `fecha_egreso` vacía = ahora. Si el tipo "
            "pide formulario de egreso, `formulario: {version, respuestas}` (de `egreso/formulario/`): se valida "
            "antes de escribir y el egreso y las respuestas entran en una transacción."
        ),
    )
    def post(self, request, pk):
        estadia = self._estadia(request, pk)
        if not puede_operar_plaza(request.user, estadia.dispositivo, estadia.plaza_id, CAP_EGRESAR):
            return self._sin_capacidad(MENSAJE_SIN_EGRESAR)
        enviado = request.data.get("formulario") if hasattr(request.data, "get") else None
        if not enviado and formulario_vigente(estadia.dispositivo.tipo_id, MomentoFormulario.EGRESO) is not None:
            return self._con_formulario()
        datos, error = self._entrada(EgresarEnvioSerializer, request)
        if error is not None:
            return error
        formulario, rechazo = self._formulario(estadia, datos["formulario"])
        if rechazo is not None:
            return rechazo
        edificio_id = estadia.plaza.sector.edificio_id if estadia.plaza_id else None
        motivo = (
            MotivoEgreso.objects.filter(pk=datos["motivo_egreso_id"]).first() if datos["motivo_egreso_id"] else None
        )

        # Una firma ya escrita se borra si algo falla después (`archivos_atomicos`, como la web).
        egresar = archivos_atomicos(
            lambda: egresar_con_formulario(
                estadia=estadia,
                usuario=request.user,
                fecha_egreso=datos["fecha_egreso"],
                motivo=datos["observaciones"],
                motivo_egreso=motivo,
                destino=datos["destino"],
                pertenencias_devueltas=datos["pertenencias_devueltas"],
                formulario=formulario,
            )
        )
        _, respuesta = self._ejecutar(egresar, sin_permiso=self._sin_capacidad(MENSAJE_SIN_EGRESAR))
        if respuesta is not None:
            return respuesta
        return Response({"ok": True, "mapa": _mapa_actualizado(request, estadia.dispositivo, edificio_id)})

    @staticmethod
    def _con_formulario():
        return Response(
            {"detail": MENSAJE_EGRESO_CON_FORMULARIO, "code": CODIGO_EGRESO_CON_FORMULARIO},
            status=status.HTTP_409_CONFLICT,
        )

    def _formulario(self, estadia, envio):
        """``(FormularioDeIngreso | None, None)`` o ``(None, respuesta)``. Valida antes de escribir."""
        try:
            return formulario_de_egreso_de_la_app(estadia.dispositivo.tipo_id, envio), None
        except FormularioCambio:
            return None, Response(
                {"detail": MENSAJE_FORMULARIO_CAMBIO, "code": CODIGO_FORMULARIO_CAMBIO},
                status=status.HTTP_409_CONFLICT,
            )
        except IngresoConArchivo:
            return None, self._con_formulario()
        except RespuestasInvalidas as error:
            respuesta = _respuesta_de_validacion({"respuestas": list(error.por_clave.values())})
            respuesta.data["claves"] = error.por_clave
            return None, respuesta


class PlazasParaCambioView(_VistaDeEstadia):
    @extend_schema(
        responses={200: PlazasParaCambioSerializer, 401: _SIN_TOKEN, 403: _SIN_CAPACIDAD, 404: _AJENA},
        description="Las plazas libres del dispositivo a las que se puede mover la persona, por sector.",
    )
    def get(self, request, pk):
        estadia = self._estadia(request, pk)
        if not puede_operar_plaza(request.user, estadia.dispositivo, estadia.plaza_id, CAP_ADMITIR):
            return self._sin_capacidad(MENSAJE_SIN_CAMBIAR)
        sectores, _ = plazas_para_ingresar(estadia.dispositivo, usuario=request.user)
        libres_por_sector = [
            (item, [p for p in item["plazas"] if p["disponible"] and p["pk"] != estadia.plaza_id]) for item in sectores
        ]
        tipos = dict(
            Plaza.objects.filter(pk__in=[p["pk"] for _item, libres in libres_por_sector for p in libres]).values_list(
                "pk", "tipo"
            )
        )
        cuerpo = []
        for item, plazas in libres_por_sector:
            libres = [{"id": p["pk"], "codigo": p["codigo"], "tipo": tipos[p["pk"]]} for p in plazas]
            if libres:
                cuerpo.append({"id": item["sector"].pk, "nombre": item["sector"].nombre, "plazas": libres})
        return Response({"sectores": cuerpo})


class CambiarPlazaEstadiaView(_VistaDeEstadia):
    @extend_schema(
        request=CambiarPlazaEnvioSerializer,
        responses={
            200: AccionDeEstadiaSerializer,
            400: OpenApiResponse(description="Plaza ocupada o inexistente, motivo vacío (`code: VALIDACION`)."),
            401: _SIN_TOKEN,
            403: _SIN_CAPACIDAD,
            404: _AJENA,
        },
        description=(
            "Mueve a la persona a otra plaza **del mismo dispositivo** (`cambiar_plaza`). Si la estadía no "
            "tenía plaza, se la asigna (`asignar_plaza`, motivo opcional), como la web."
        ),
    )
    def post(self, request, pk):
        estadia = self._estadia(request, pk)
        if not puede_operar_plaza(request.user, estadia.dispositivo, estadia.plaza_id, CAP_ADMITIR):
            return self._sin_capacidad(MENSAJE_SIN_CAMBIAR)
        datos, error = self._entrada(CambiarPlazaEnvioSerializer, request)
        if error is not None:
            return error
        plaza = None
        if datos["plaza_id"]:
            _, elegibles = plazas_para_ingresar(estadia.dispositivo, usuario=request.user)
            if datos["plaza_id"] in elegibles:
                plaza = (
                    Plaza.objects.select_related("sector")
                    .filter(pk=datos["plaza_id"], sector__dispositivo=estadia.dispositivo)
                    .first()
                )
        if plaza is None:
            return _respuesta_de_validacion({"plaza_id": ["Elegí la plaza a la que se mueve la persona."]})
        mover = asignar_plaza if estadia.plaza_id is None else cambiar_plaza
        _, respuesta = self._ejecutar(
            lambda: mover(estadia=estadia, plaza=plaza, usuario=request.user, motivo=datos["motivo"]),
            sin_permiso=self._sin_capacidad(MENSAJE_SIN_CAMBIAR),
        )
        if respuesta is not None:
            return respuesta
        return Response({"ok": True, "mapa": _mapa_actualizado(request, estadia.dispositivo, plaza.sector.edificio_id)})
