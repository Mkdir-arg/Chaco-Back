"""Serializers de la API de campo de Becas (#82)."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.dateparse import parse_date
from rest_framework import serializers
from rest_framework.settings import api_settings

from core.dni import dni_bien_escrito, validar_dni_ingresado
from core.utils_fechas import fecha_local
from core.validators import (
    ADJUNTO_EXTENSIONES,
    ADJUNTO_MAX_BYTES,
    MENSAJE_ADJUNTO_FORMATO,
    MENSAJE_ADJUNTO_TAMANIO,
)
from legajos.models import Ciudadano
from programas.models import AdjuntoFormulario, Formulario, OrigenRequisito, Relevamiento, TipoCampo
from programas.services import campo as servicio_campo
from programas.services import respuestas as respuestas_servicio
from programas.services.becas import CAPACIDAD_CATALOGOS, definicion_formulario, definicion_para_cliente
from programas.services.foto_campos import campos_de_loops
from programas.services.padron import normalizar_dni
from programas.services.personas import fecha_iso

MENSAJE_FECHA_INVALIDA = "La fecha de nacimiento no es una fecha válida."


def capacidades_del_cliente(request):
    """Lo que el cliente declara que sabe hacer (Cambio 418): una lista separada
    por comas en el header ``X-Capacidades`` o, si no hay header, en el parámetro
    ``capacidades``. Un cliente que no manda nada es la app instalada."""
    if request is None:
        return frozenset()
    bruto = request.headers.get("X-Capacidades") or request.query_params.get("capacidades") or ""
    return frozenset(parte.strip().lower() for parte in bruto.split(",") if parte.strip())


def rechazo_legible(detalle, mensaje):
    """Un 400 que el territorial puede leer, sin sacarle el detalle por campo.

    La app (``becasApi.js``, ``buildResponseError``) arma el texto que ve la
    persona mirando ``detail`` y ``non_field_errors``; un diccionario anidado por
    campo —que es lo que devuelve un ``ValidationError`` con la forma de DRF— no
    cae en ninguna de las dos y el territorial, parado delante de la persona,
    lee «Error HTTP 400» y no sabe qué corregir.

    Se agrega ``non_field_errors`` **además** de lo que ya viajaba: quien lea el
    error por campo —el navegador del backoffice, un test— sigue encontrándolo
    donde estaba.
    """
    return serializers.ValidationError({**detalle, api_settings.NON_FIELD_ERRORS_KEY: [mensaje]})


class CoordenadaField(serializers.DecimalField):
    """Latitud/longitud con 6 decimales: lo de más se **redondea**, no da 400 (K5).

    Un GPS de teléfono trae 7 o más decimales y el ``DecimalField`` de DRF rechaza
    lo que excede ``decimal_places`` sin redondear: el alta entera moría con 400 por
    una precisión que sobra. Se redondea (ROUND_HALF_UP) antes de validar.
    """

    UNIDAD = Decimal("0.000001")

    def to_internal_value(self, data):
        if isinstance(data, (str, int, float)) and not isinstance(data, bool):
            try:
                valor = Decimal(str(data).strip())
                if valor.is_finite():
                    data = valor.quantize(self.UNIDAD, rounding=ROUND_HALF_UP)
            except InvalidOperation:
                pass  # lo que no se puede leer lo rechaza la validación de siempre
        return super().to_internal_value(data)


class RelevamientoListSerializer(serializers.ModelSerializer):
    segmento = serializers.CharField(source="convocatoria.segmento.nombre", read_only=True)
    localidad = serializers.CharField(source="convocatoria.subsegmento.nombre", read_only=True, default="")
    convocatoria_nombre = serializers.CharField(source="convocatoria.nombre", read_only=True)
    # Anotado en el queryset del viewset (evita un COUNT por ítem).
    formularios_count = serializers.IntegerField(read_only=True)
    # Propiedades del modelo. Declaradas con su tipo porque `ModelSerializer` las
    # resolvía como `ReadOnlyField` y el esquema las publicaba como `string`
    # (RED-37): quien generara un cliente desde el esquema comparaba el cupo
    # contra un texto. El valor que viaja es el mismo.
    # RED-49: la property pasó a llamarse `cupos_libres_del_relevamiento` (había tres
    # cosas distintas llamadas `cupo_disponible`). El **campo de la API no cambia**: lo
    # lee la app de campo que ya está instalada, y el contrato lo congela
    # `programas/tests/test_becas_api_contrato.py`.
    cupo_disponible = serializers.IntegerField(source="cupos_libres_del_relevamiento", read_only=True)
    cupo_completo = serializers.BooleanField(read_only=True)
    pausado = serializers.SerializerMethodField()
    pausa_motivo = serializers.SerializerMethodField()
    # Análisis #1509: false = convocatoria informativa (solo recaba información).
    ocupa_cupo = serializers.BooleanField(source="convocatoria.ocupa_cupo", read_only=True)

    class Meta:
        model = Relevamiento
        fields = [
            "id",
            "numero",
            "nombre",
            "zona",
            "fecha_asignada",
            "fecha_hasta",
            "estado",
            "segmento",
            "localidad",
            "convocatoria_nombre",
            "fecha_finalizado",
            "formularios_count",
            "cupo_maximo",
            "cupo_disponible",
            "cupo_completo",
            "pausado",
            "pausa_motivo",
            "ocupa_cupo",
        ]

    # El hint de retorno no es decorativo: drf-spectacular lo lee para tipar el
    # campo en el esquema (RED-37) y es el paso 3 de RED-76.
    def get_pausado(self, obj) -> bool:
        return obj.pausa_efectiva is not None

    def get_pausa_motivo(self, obj) -> str:
        pausa = obj.pausa_efectiva
        return pausa.pausa_motivo if pausa else ""


class RelevamientoDetailSerializer(RelevamientoListSerializer):
    definicion_formulario = serializers.SerializerMethodField()

    class Meta(RelevamientoListSerializer.Meta):
        fields = RelevamientoListSerializer.Meta.fields + ["definicion_formulario"]

    def get_definicion_formulario(self, obj) -> dict:
        # Cambio 418: el cliente declara que sabe dibujar los catálogos geográficos
        # con `X-Capacidades: catalogos` (o `?capacidades=catalogos`). Sin eso, Provincia
        # y Localidad van como texto y sin `catalogos`: la app instalada no los virtualiza.
        capacidades = capacidades_del_cliente(self.context.get("request"))
        definicion = definicion_formulario(obj, con_catalogos=CAPACIDAD_CATALOGOS in capacidades)
        return definicion_para_cliente(definicion, capacidades)


class FormularioSerializer(serializers.ModelSerializer):
    ciudadano_dni = serializers.CharField(source="ciudadano.dni", read_only=True)
    ciudadano_nombre = serializers.CharField(source="ciudadano.nombre", read_only=True)
    ciudadano_apellido = serializers.CharField(source="ciudadano.apellido", read_only=True)
    client_uuid = serializers.UUIDField(required=False, allow_null=True)
    capturado_en = serializers.DateTimeField(required=False, allow_null=True)
    # G1-16: con qué versión del diseño capturó el teléfono. **Opcional**: la app
    # instalada (`Chaco-mobile@a66c2d3`) no la manda y el alta funciona igual.
    # Si viene, se guarda y se compara contra la versión de la foto que el caso
    # terminó guardando (`services.campo`). El tope es el del `INT` con signo de
    # la columna: sin él, un `2**40` pasa el serializer y MariaDB en modo estricto
    # lo contesta con un `DataError`, o sea un 500 para la app.
    version_capturada = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=2_147_483_647)

    respuestas = serializers.DictField(required=False)
    gps_lat = CoordenadaField(max_digits=9, decimal_places=6, required=False, allow_null=True)
    gps_lng = CoordenadaField(max_digits=9, decimal_places=6, required=False, allow_null=True)

    class Meta:
        model = Formulario
        fields = [
            "id",
            "numero",
            "client_uuid",
            "capturado_en",
            "relevamiento",
            "estado",
            "motivo_rechazo",
            "validado_renaper",
            "ciudadano",
            "ciudadano_dni",
            "ciudadano_nombre",
            "ciudadano_apellido",
            "datos_identificacion",
            "celular",
            "email_contacto",
            "apoderado_nombre",
            "apoderado_apellido",
            "apoderado_dni",
            "apoderado_genero",
            "apoderado_fecha_nacimiento",
            "apoderado_ciudadano",
            "gps_lat",
            "gps_lng",
            # G1-04: la captura entró después de que el relevamiento cerró,
            # dentro de la gracia. Clave **nueva**: la app vieja la ignora.
            "sincronizado_tarde",
            # G1-16: la versión del diseño con la que se capturó. Clave **nueva**
            # y opcional en los dos sentidos: la app vieja ni la manda ni la lee.
            "version_capturada",
            "data",
            "respuestas",
            "creado",
            "modificado",
        ]
        read_only_fields = [
            "id",
            "numero",
            "relevamiento",
            "estado",
            "motivo_rechazo",
            # SEC-23 · lo escribe **solo** el servidor
            # (`_actualizar_validacion_identidad`). Entraba por el cuerpo del
            # request y lo pisaba `_completar_alta` un instante después, así que
            # no servía para nada y sí daba un camino para marcar validada una
            # identidad que nadie acreditó. La app en producción
            # (`Chaco-mobile@a66c2d3`) lo manda en el alta: un campo de solo
            # lectura **se ignora**, no da 400, así que el teléfono instalado no
            # cambia de comportamiento. La clave sigue viajando en la respuesta.
            "validado_renaper",
            "ciudadano",
            "ciudadano_dni",
            "ciudadano_nombre",
            "ciudadano_apellido",
            "apoderado_ciudadano",
            "sincronizado_tarde",
            "creado",
            "modificado",
        ]

    def to_internal_value(self, data):
        if isinstance(data, dict) and "respuestas" in data:
            data = {
                clave: valor
                for clave, valor in data.items()
                if clave not in {"data", *respuestas_servicio.COLUMNAS_FIJAS}
            }
        return super().to_internal_value(data)

    def validate(self, attrs):
        relevamiento = self.context.get("relevamiento") or (self.instance.relevamiento if self.instance else None)
        foto = None
        # K2 · un `capturado_en` del futuro (reloj del teléfono adelantado) se
        # recorta a «ahora». El valor recibido y el adelanto viajan por el contexto
        # para que la vista deje la observación al guardar el caso.
        capturado, adelanto = servicio_campo.acotar_capturado_en(attrs.get("capturado_en"))
        if adelanto is not None:
            self.context["reloj_adelantado"] = (attrs["capturado_en"], adelanto)
            attrs["capturado_en"] = capturado
        hoy = fecha_local(attrs.get("capturado_en"))
        if relevamiento is not None:
            foto = respuestas_servicio.foto_definicion(relevamiento)
            self.context["foto_definicion"] = foto
        if "respuestas" in attrs and foto is not None:
            # El nuevo contrato gana incluso si es un diccionario vacío.
            nuevas = attrs["respuestas"]
            _, ocultos, _ = respuestas_servicio.aplicar(foto, nuevas, hoy=hoy)
            efectivas = {clave: valor for clave, valor in nuevas.items() if clave not in ocultos}
            identidad = respuestas_servicio.identidad_desde_respuestas(efectivas, foto)
            attrs["datos_identificacion"] = {**(attrs.get("datos_identificacion") or {}), **identidad}
            data, fijos = respuestas_servicio.legacy_desde_respuestas(efectivas, foto)
            attrs["data"] = data
            for columna in respuestas_servicio.COLUMNAS_FIJAS:
                valor = fijos.get(columna, None if columna.endswith("fecha_nacimiento") else "")
                try:
                    attrs[columna] = self.fields[columna].run_validation(valor)
                except serializers.ValidationError as error:
                    raise serializers.ValidationError({columna: error.detail})
            attrs["definicion"] = foto
        # Debe poder identificarse: ciudadano (en update) o datos_identificacion.
        if not self.instance:
            datos = attrs.get("datos_identificacion")
            if not datos or not datos.get("dni"):
                raise serializers.ValidationError(
                    {"datos_identificacion": "Se requiere al menos el DNI en datos_identificacion."}
                )

        datos = attrs.get("datos_identificacion")
        if datos is None and self.instance:
            datos = self.instance.datos_identificacion
        # G1-05: el DNI del titular es lo único que se rechaza, porque un caso
        # con un DNI imposible no se puede arreglar después —no se lo puede
        # cruzar con el padrón, ni consultar en SIIS, ni unir a un legajo—.
        # El resto de lo que venga mal se acepta y se observa (`services.campo`).
        if isinstance(datos, dict) and datos.get("dni") is not None:
            try:
                datos["dni"] = validar_dni_ingresado(datos.get("dni"))
            except DjangoValidationError as error:
                raise rechazo_legible({"datos_identificacion": {"dni": error.message}}, error.message) from None
        # G1-06: la fecha llega como la tipeó el territorial. `parse_date`
        # devuelve None para `15/03/2010` y traga el ValueError de `2000-02-30`,
        # así que el texto crudo seguía viaje hasta el ORM y el alta del legajo
        # explotaba **después** del commit del caso: 500, la app reintenta ocho
        # veces por ser 5xx, y el caso queda sin legajo y sin RN-22 evaluada.
        if isinstance(datos, dict) and datos.get("fecha_nacimiento"):
            normalizada = fecha_iso(datos["fecha_nacimiento"])
            if not normalizada:
                raise rechazo_legible(
                    {"datos_identificacion": {"fecha_nacimiento": MENSAJE_FECHA_INVALIDA}},
                    MENSAJE_FECHA_INVALIDA,
                )
            datos["fecha_nacimiento"] = normalizada
        fecha_nacimiento = datos.get("fecha_nacimiento") if isinstance(datos, dict) else None
        if isinstance(fecha_nacimiento, str):
            try:
                fecha_nacimiento = parse_date(fecha_nacimiento)
            except ValueError:
                fecha_nacimiento = None
        if fecha_nacimiento is None and isinstance(datos, dict) and datos.get("dni"):
            fecha_nacimiento = (
                Ciudadano.objects.filter(dni=datos["dni"]).values_list("fecha_nacimiento", flat=True).first()
            )
        if fecha_nacimiento is None and self.instance and self.instance.ciudadano_id:
            fecha_nacimiento = self.instance.ciudadano.fecha_nacimiento

        requeridos = set()
        apoderado_visible = set(respuestas_servicio.COLUMNAS_FIJAS)
        if foto is not None:
            entradas = attrs.get("respuestas")
            if entradas is None:
                fijos = {
                    columna: attrs.get(columna, getattr(self.instance, columna, None))
                    for columna in respuestas_servicio.COLUMNAS_FIJAS
                }
                identidad = {**(datos or {})}
                if fecha_nacimiento:
                    identidad["fecha_nacimiento"] = fecha_nacimiento.isoformat()
                entradas = respuestas_servicio.respuestas_desde_legacy(attrs.get("data"), fijos, identidad, foto)
            visibles, _, _ = respuestas_servicio.aplicar(foto, entradas, hoy=hoy)
            vinculos = respuestas_servicio.clave_por_vinculo(foto)
            apoderado_visible = {
                columna
                for columna, vinculo in respuestas_servicio.COLUMNAS_FIJAS.items()
                if vinculos.get(vinculo) in visibles
            }
            obligatorios = {
                campo["clave"]
                for campo in respuestas_servicio.campos_de(foto)
                if campo.get("obligatorio") and campo["clave"] in visibles
            }
            requeridos = {
                columna
                for columna, vinculo in respuestas_servicio.COLUMNAS_FIJAS.items()
                if vinculo[0] == OrigenRequisito.PERSONA_VINCULADA and vinculos.get(vinculo) in obligatorios
            }
        faltantes = [
            columna for columna in sorted(requeridos) if not attrs.get(columna, getattr(self.instance, columna, None))
        ]
        if faltantes:
            raise serializers.ValidationError(
                {columna: "Este dato es obligatorio según la condición del grupo Apoderado." for columna in faltantes}
            )
        if "apoderado_dni" in apoderado_visible and attrs.get("apoderado_dni"):
            try:
                attrs["apoderado_dni"] = validar_dni_ingresado(attrs["apoderado_dni"])
            except DjangoValidationError as error:
                raise serializers.ValidationError({"apoderado_dni": error.message}) from None
        if (
            "apoderado_genero" in apoderado_visible
            and attrs.get("apoderado_genero")
            and attrs["apoderado_genero"] not in (Ciudadano.Genero.MASCULINO, Ciudadano.Genero.FEMENINO)
        ):
            raise serializers.ValidationError({"apoderado_genero": "Seleccioná sexo F o M."})
        return attrs


class FormularioListSerializer(FormularioSerializer):
    """El caso en el **listado** de un relevamiento (G1-03).

    Es ``FormularioSerializer`` sin ``data``: el JSON de respuestas del contrato
    anterior pesa ~7 KB por caso y de esta lista la app solo lee el nombre, el
    DNI, el estado y el ``client_uuid`` (para no duplicar lo que ya subió). Con
    el listado sin paginar —el otro medio arreglo de G1-03— traerlo por fila es
    justo lo que no se puede hacer: 40 casos × 7 KB en una sola respuesta, con
    el ``read_timeout`` de 10 s de por medio.

    El resto de las claves se conserva **tal cual**: la app en producción lee
    ``datos_identificacion`` cuando el caso todavía no tiene legajo, que es el
    caso normal de una carga offline recién sincronizada.
    """

    class Meta(FormularioSerializer.Meta):
        fields = [clave for clave in FormularioSerializer.Meta.fields if clave not in {"data", "respuestas"}]


class DniConsultaField(serializers.CharField):
    """El DNI de la consulta de identidad: a dígitos, y vacío (``blank``) si lo tipeado no es un DNI.

    Solo el formato (#1441): con letras es el 400 «requerido» de siempre —mismo error ``blank`` que un
    DNI vacío—. Se mide el valor **crudo**: la letra ya no está en el normalizado. El largo sigue
    decidiéndose río abajo, como antes.
    """

    def to_internal_value(self, data):
        digitos = normalizar_dni(data) if dni_bien_escrito(data) else ""
        if not digitos:
            self.fail("blank")
        return digitos


class ConsultaPersonaSerializer(serializers.Serializer):
    """Cuerpo de ``POST /api/becas/personas/consultar/`` (y su alias RENAPER).

    La vista validaba a mano y el esquema publicaba el POST sin ``requestBody``:
    un cliente generado desde la documentación mandaba el cuerpo vacío (RED-37).

    Las normalizaciones son las mismas que hacía la vista —DNI a dígitos, sexo
    sin espacios y en mayúscula— para que no cambie qué entradas acepta la app
    en producción.
    """

    SEXOS = (("F", "Femenino"), ("M", "Masculino"))

    dni = DniConsultaField(help_text="DNI: solo números; admite puntos, guiones o espacios. Con letras, 400.")
    sexo = serializers.ChoiceField(choices=SEXOS)
    relevamiento = serializers.IntegerField(
        required=False,
        help_text="Relevamiento contra cuyo padrón identificar. Si no viene, se usan todos los vigentes.",
    )

    def to_internal_value(self, data):
        crudo = data.dict() if hasattr(data, "dict") else dict(data)
        # Ausente o `null` es «vacío» (el `blank` de siempre, no `required`): lo resuelve `DniConsultaField`.
        crudo["dni"] = crudo.get("dni") or ""
        crudo["sexo"] = str(crudo.get("sexo") or "").strip().upper()
        # La app vieja no manda el relevamiento, y manda `""` o `null` cuando
        # todavía no eligió uno: eso siempre significó "todos los vigentes".
        if not crudo.get("relevamiento"):
            crudo.pop("relevamiento", None)
        return super().to_internal_value(crudo)


class ConsultaPersonaEmergenciaSerializer(ConsultaPersonaSerializer):
    """Cuerpo de ``POST /api/emergencia/personas/consultar/``: el de Becas con ``sexo`` opcional.

    Sin sexo (ausente o vacío) la consulta mira solo los legajos —la puerta del dispositivo
    sabe el DNI y no el sexo—; con sexo F/M es la consulta de siempre. Un sexo presente e
    inválido sigue siendo 400. Becas conserva ``ConsultaPersonaSerializer`` y exige el sexo.
    """

    sexo = serializers.ChoiceField(
        choices=ConsultaPersonaSerializer.SEXOS,
        required=False,
        allow_blank=True,
        help_text="F o M. Si falta, se busca solo en los legajos (sin Base de Personas).",
    )


class ConsultaPersonaRespuestaSerializer(serializers.Serializer):
    """La respuesta 200 de la consulta de identidad (Cambio 57)."""

    success = serializers.BooleanField()
    origen = serializers.CharField(help_text="`padron`, `personas`, `legajo` (solo Emergencia) o `manual`.")
    data = serializers.DictField()
    datos_api = serializers.DictField()


class SugerenciaPersonaSerializer(serializers.Serializer):
    apellido = serializers.CharField()
    nombre = serializers.CharField()
    dni = serializers.CharField()


class SugerenciasPersonasSerializer(serializers.Serializer):
    """La respuesta de ``GET /api/emergencia/personas/sugerir/`` (#1299)."""

    resultados = SugerenciaPersonaSerializer(many=True)
    hay_mas = serializers.BooleanField()


# Adjuntos de la app de campo. El portal publico tiene su propia lista, mas
# corta (`portal/forms/inscripcion.py`): alla el upload es anonimo y ahi el
# criterio es el mas duro posible. Aca sube un territorial autenticado desde un
# telefono, asi que se suman los formatos que producen las camaras -- rechazar
# una captura legitima le rompe el trabajo de campo.
#
# Lo que importa que quede AFUERA es el contenido ejecutable o interpretable
# (.html, .svg, .js): `media/` se sirve same-origin, asi que un archivo asi se
# ejecutaria en el origen del sitio.
#
# La lista nacio aca (Cambio 46) y desde SEC-15 vive en `core/validators.py`
# (`ADJUNTO_EXTENSIONES`, `ADJUNTO_MAX_BYTES`, importadas arriba): la comparten el
# F-00 de Dispositivos y otros adjuntos, que no la tenian. Los nombres
# siguen existiendo en este modulo porque son contrato de la app de campo.
#
# ANGOSTARLA ES UN BLOCKER: ante un 4xx la app instalada marca la operacion
# `FAILED_PERMANENT` y no la reintenta nunca, asi que rechazar algo que hoy manda
# se lleva puesta la captura del territorial.


class AdjuntoFormularioSerializer(serializers.ModelSerializer):
    # Grupo repetible (#1496): el ``_fila`` de la celda; vacío para un campo suelto.
    fila = serializers.UUIDField(required=False, allow_null=True, format="hex_verbose")

    class Meta:
        model = AdjuntoFormulario
        fields = ["id", "formulario", "pregunta_global", "requisito_nativo", "clave", "fila", "archivo", "creado"]
        read_only_fields = ["id", "formulario", "creado"]

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        datos["fila"] = instance.fila or None
        return datos

    def validate(self, attrs):
        """Tipo y tamaño del archivo, y a qué campo del formulario pertenece.

        Las dos reglas del archivo estaban en un ``validate_archivo``, que
        devuelve el error **solo** bajo la clave ``archivo``: la app lo arma
        mirando ``detail``/``non_field_errors``, así que el territorial veía
        «Error HTTP 400» en vez de «el archivo no puede superar los 5 MB» —el
        único mensaje que le dice qué hacer—. Se conserva la clave ``archivo``
        (quien lea por campo la sigue encontrando) y se suma la legible.
        """
        archivo = attrs.get("archivo")
        nombre = (getattr(archivo, "name", "") or "").lower()
        if not nombre.endswith(ADJUNTO_EXTENSIONES):
            raise rechazo_legible({"archivo": [MENSAJE_ADJUNTO_FORMATO]}, MENSAJE_ADJUNTO_FORMATO)
        if archivo.size > ADJUNTO_MAX_BYTES:
            raise rechazo_legible({"archivo": [MENSAJE_ADJUNTO_TAMANIO]}, MENSAJE_ADJUNTO_TAMANIO)

        pregunta = attrs.get("pregunta_global")
        requisito = attrs.get("requisito_nativo")
        clave = attrs.get("clave") or ""
        fila = str(attrs["fila"]) if attrs.get("fila") else ""
        attrs["fila"] = fila
        if sum(bool(valor) for valor in (pregunta, requisito, clave)) != 1:
            raise serializers.ValidationError("Se requiere exactamente uno: pregunta_global, requisito_nativo o clave.")
        formulario = self.context.get("formulario")
        if fila and not clave:
            # La celda de un loop se sube por su clave (#1496): por pk no se sabe de qué loop es.
            raise serializers.ValidationError("El archivo de una fila se sube con la clave del campo.")
        if clave:
            if formulario is None:
                raise serializers.ValidationError("Se requiere el formulario para validar la clave.")
            definicion = servicio_campo.definicion_del_caso(formulario)
            # Con ``fila`` el campo tiene que estar en un loop; sin ``fila``, suelto.
            lista = campos_de_loops(definicion) if fila else respuestas_servicio.campos_de(definicion)
            campos = {campo["clave"]: campo for campo in lista}
            campo = campos.get(clave)
            if campo is None or campo.get("tipo") not in TipoCampo.con_adjunto():
                raise serializers.ValidationError(servicio_campo.MENSAJE_ADJUNTO_AJENO)
            if clave.startswith("pg-"):
                from programas.models import PreguntaGlobal

                pregunta = PreguntaGlobal.objects.filter(pk=campo["id"]).first()
                if pregunta is None:
                    raise serializers.ValidationError(servicio_campo.MENSAJE_ADJUNTO_AJENO)
                attrs["pregunta_global"] = pregunta
                attrs["clave"] = ""
            elif clave.startswith("rn-"):
                from programas.models import RequisitoNativo

                requisito = RequisitoNativo.objects.filter(pk=campo["id"]).first()
                if requisito is None:
                    raise serializers.ValidationError(servicio_campo.MENSAJE_ADJUNTO_AJENO)
                attrs["requisito_nativo"] = requisito
                attrs["clave"] = ""
            elif not clave.startswith("cp-"):
                raise serializers.ValidationError(servicio_campo.MENSAJE_ADJUNTO_AJENO)
            return attrs
        # G1-07: se rechaza **solo** la referencia que nunca pudo ser de esta
        # convocatoria (otro segmento, o un campo que no pide ningún archivo). La
        # que quedó vieja entre la captura y la sincronización entra y se observa
        # (`servicio_campo.guardar_adjunto`): un 400 corta la cola de subidas de
        # la app y se lleva puestos los documentos que venían después. El
        # ``formulario`` lo pone la vista en el contexto, que es la única que sabe
        # de qué caso se trata (el campo es de solo lectura justamente para que el
        # cliente no lo elija).
        formulario = self.context.get("formulario")
        if formulario is not None and (
            servicio_campo.pertenencia_del_adjunto(formulario, pregunta_global=pregunta, requisito_nativo=requisito)
            == servicio_campo.ADJUNTO_AJENO
        ):
            raise serializers.ValidationError(servicio_campo.MENSAJE_ADJUNTO_AJENO)
        return attrs
