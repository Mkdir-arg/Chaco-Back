"""El alta del caso de Emergencia: el Formulario 1 y :func:`crear_caso`.

Es la etapa 1 del módulo, separada de ``programas.services.emergencia`` para que ninguno
de los dos pase las mil líneas. Acá vive todo lo que corre **antes** de que el caso
exista: quién puede crear por cada origen, la idempotencia del envío (``uuid_cliente``),
la validación del Formulario 1 con los errores por campo, la prioridad sugerida, el
responsable por DNI (o su alta mínima) y las fotos. Lo que le pasa al caso después
—tomar, derivar, cerrar, vencer— sigue en ``emergencia.py``.

Las reglas de aquel módulo valen igual acá: la vista web, la API de la app y el ingreso
directo llaman a esta misma función (RU-2), y el orden de los candados es el que documenta
``programas.services.emergencia``. ``crear_caso`` no bloquea ningún caso —todavía no
hay—: su único candado es el del numerador, que es una hoja.

La dependencia va en un solo sentido: las piezas que comparte con la mesa (``_trazar``,
``_exigir_mesa``, ``siguiente_numero``) las toma de ``programas.services.emergencia_comun``,
nunca de ``emergencia``, y ``emergencia`` reexporta lo de acá: los imports de siempre
(``from programas.services.emergencia import crear_caso``) siguen andando.
"""

import logging
import uuid as _uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import File
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.archivos import anotar_archivo_escrito, archivos_atomicos
from core.db import q_uuid_en_texto
from core.dni import MENSAJE_DNI_INVALIDO, dni_bien_escrito, dni_valido, normalizar_dni
from core.models import Localidad
from core.selectors.geografia import localidades_operativas
from core.validators import validar_foto
from legajos.models import Ciudadano
from programas.models import (
    AdjuntoCaso,
    CasoEmergencia,
    GrupoFamiliar,
    NumeradorEmergencia,
    TrazaCaso,
)
from programas.services.dispositivos import puede_en_programa_dispositivos
from programas.services.emergencia_comun import _exigir_mesa, _trazar, siguiente_numero
from programas.services.emergencia_familia import (
    anotar_envio_sumado,
    caso_abierto_de_la_familia,
    envio_ya_sumado,
    resumen_del_caso_abierto,
    serializar_altas,
    ultimo_caso_de_la_familia,
)
from programas.services.emergencia_programa import CAP_EMERGENCIA_RELEVAR, puede_en_programa_emergencia
from programas.services.identidad import texto_comparable
from programas.services.ingreso import alta_minima_de_persona, buscar_ciudadano_por_dni
from programas.validacion_contacto import normalizar_telefono

logger = logging.getLogger(__name__)

Estado = CasoEmergencia.Estado
Origen = CasoEmergencia.Origen
Prioridad = CasoEmergencia.Prioridad
Accion = TrazaCaso.Accion

#: El ingreso directo lo hace la guardia del dispositivo, con la capacidad de su programa.
CAP_ADMITIR = "dispositivo.admitir"

#: Los cuatro avisos del paso 3 del Formulario 1, en el orden de la pantalla.
NECESIDADES = ("embarazo", "electrodependiente", "medicacion_critica", "mascotas")
#: De esos, los que por sí solos hacen ALTA la prioridad sugerida (RN-1.4). Mascotas no.
NECESIDADES_CRITICAS = ("embarazo", "electrodependiente", "medicacion_critica")

PRIMERA_TRAZA = {
    Origen.TERRITORIO: "Relevado en territorio",
    Origen.MESA: "Cargado por la mesa",
    Origen.DISPOSITIVO: "Ingreso directo en el dispositivo",
}

SIN_PERMISO_DE_RELEVAR = "No tenés permiso para relevar familias en Emergencia."
SIN_PERMISO_DE_INGRESO_DIRECTO = "No tenés permiso para registrar un ingreso directo."
UUID_EN_USO = "Ese identificador de envío ya se usó en otro caso."
FOTO_NO_ES_UN_ARCHIVO = "Mandá la foto como archivo: no se aceptan rutas ni archivos ya guardados."


class UuidEnUso(ValidationError):
    """El ``uuid_cliente`` ya creó un caso de otro usuario: no es un reenvío.

    Es un ``ValidationError`` con la clave ``uuid_cliente`` —la mesa y quien ya lo atrapa como
    tal lo ven igual que antes—, pero con tipo propio para que la API lo convierta en 409 sin
    comparar el texto del mensaje.
    """

    def __init__(self, mensaje=None):
        super().__init__({"uuid_cliente": mensaje or UUID_EN_USO})


class DniRegistrado(ValidationError):
    """El DNI ya es de una persona registrada con otro nombre y no se pidió revisar (Cambio 486).

    Es un ``ValidationError`` con la clave ``dni`` —la mesa lo muestra bajo el DNI—, con tipo
    propio para que la API sume ``persona_registrada`` sin parsear el texto. ``persona`` lleva
    **solo** apellido y nombre: lo mismo que la consulta de identidad ya le da a ese usuario.
    """

    def __init__(self, ciudadano):
        self.persona = {"apellido": ciudadano.apellido or "", "nombre": ciudadano.nombre or ""}
        super().__init__({"dni": mensaje_dni_registrado(ciudadano)})


#: El rechazo cuando la cubeta de consultas de identidad del usuario está agotada: sin el nombre.
MENSAJE_DNI_REGISTRADO_SIN_CUPO = (
    "Ese DNI ya está registrado como otra persona, y llegaste al tope de consultas de identidad de la hora. "
    "Probá de nuevo más tarde."
)


def mensaje_dni_registrado(ciudadano):
    """El mensaje único del rechazo (RN-8 del análisis)."""

    quien = ", ".join(parte for parte in (ciudadano.apellido, ciudadano.nombre) if parte) or "otra persona"
    return (
        f"Ese DNI ya está registrado como {quien}. Si es esa persona, enviá sin nombre ni apellido; "
        "si el DNI está mal, corregilo; si el DNI es correcto y es otra persona, envialo con identidad a revisar."
    )


def nombre_en_conflicto(ciudadano, nombre, apellido):
    """¿Lo declarado contradice al legajo? Un campo vacío, de un lado o del otro, no se compara."""

    for declarado, registrado in ((nombre, ciudadano.nombre), (apellido, ciudadano.apellido)):
        if declarado and registrado and texto_comparable(declarado) != texto_comparable(registrado):
            return True
    return False


class CasoAbiertoDeLaFamilia(ValidationError):
    """La familia ya tiene un caso abierto y no se pidió sumarse a él ni abrir uno nuevo con motivo (Cambio 579).

    Es un ``ValidationError`` con la clave ``dni`` —la mesa lo muestra bajo el DNI—, con tipo propio para que
    la pantalla ofrezca «Cargar como caso nuevo» y la API sume ``caso_abierto`` sin parsear el texto.
    ``caso`` es el caso abierto y ``resumen`` lo único que se cuenta de él (:func:`resumen_del_caso_abierto`).
    """

    def __init__(self, caso, dispositivo=None, mensaje=None):
        self.caso = caso
        self.resumen = resumen_del_caso_abierto(caso, dispositivo)
        super().__init__({"dni": mensaje or mensaje_caso_abierto(caso)})


_NECESIDAD_TEXTO = {
    "embarazo": "embarazo",
    "electrodependiente": "electrodependencia",
    "medicacion_critica": "medicación crítica",
    "mascotas": "mascotas",
}


def _sumar_relevamiento_repetido(caso, usuario, limpio):
    """El territorio relevó de nuevo a una familia que ya tenía caso abierto: lo declarado queda en el historial.

    No se abre otro caso ni se pisan los datos del que está (necesidades, ubicación, teléfono, fotos): lo nuevo
    va en el detalle de la traza ``RELEVAMIENTO_REPETIDO`` —necesidades críticas, observaciones, teléfono y
    ubicación declarada— y las fotos se agregan al caso **solo** si no tenía la de ese tipo. Corre dentro de la
    transacción de ``crear_caso``.
    """

    personas = limpio["total_declarado"]
    partes = [f"Relevada de nuevo en territorio ({personas} persona{'s' if personas != 1 else ''}): sin caso nuevo"]
    necesidades = [_NECESIDAD_TEXTO[clave] for clave in NECESIDADES if limpio["necesidades"].get(clave)]
    if necesidades:
        partes.append("Necesidades declaradas: " + ", ".join(necesidades))
    ubicacion = limpio["direccion"]
    if limpio["latitud"] is not None:
        ubicacion += f" (GPS {limpio['latitud']}, {limpio['longitud']})"
    partes.append(f"Ubicación declarada: {ubicacion}")
    if limpio["situacion"].get("telefono"):
        partes.append(f"Teléfono: {limpio['situacion']['telefono']}")
    if limpio["situacion"].get("observaciones"):
        partes.append(f"Observaciones: {limpio['situacion']['observaciones']}")
    agregadas = []
    for tipo, archivo in limpio["fotos"].items():
        if AdjuntoCaso.objects.filter(caso=caso, tipo=tipo).exists():
            continue
        adjunto = AdjuntoCaso(caso=caso, archivo=archivo, tipo=tipo, cargado_por=usuario)
        adjunto.full_clean()
        adjunto.save()
        anotar_archivo_escrito(adjunto.archivo, asignado=archivo)
        agregadas.append(adjunto.get_tipo_display().lower())
    if agregadas:
        partes.append("Fotos agregadas: " + ", ".join(agregadas))
    _trazar(caso, usuario, Accion.RELEVAMIENTO_REPETIDO, estado_anterior=caso.estado, detalle=" · ".join(partes))


def mensaje_caso_abierto(caso):
    return (
        f"Esta familia ya tiene el caso {caso.numero} abierto. Sumá lo que llegó a ese caso: "
        "no se abre otro por la misma familia."
    )


MOTIVO_NUEVO_OBLIGATORIO = "Indicá por qué se abre un caso nuevo si la familia ya tiene uno abierto."
FORZAR_SOLO_LA_MESA = "Solo la mesa puede abrir un caso nuevo para una familia que ya tiene uno abierto."


#: El tope de ``CasoEmergencia.precision_m`` (``PositiveIntegerField``) en MySQL y MariaDB.
PRECISION_MAXIMA_M = 2147483647


def prioridad_sugerida(*, menores, mayores, dependientes, mayores_dependientes, lactantes, necesidades):
    """La prioridad con la que nace el caso (RN-1.4). La mesa la puede cambiar después.

    * **ALTA** — algún lactante, algún mayor dependiente, o embarazo, electrodependencia o
      medicación crítica.
    * **MEDIA** — alguna persona con dependencia, algún menor o algún mayor.
    * **BAJA** — el resto.
    """

    if lactantes > 0 or mayores_dependientes > 0 or any(necesidades.get(clave) for clave in NECESIDADES_CRITICAS):
        return Prioridad.ALTA
    if dependientes > 0 or menores > 0 or mayores > 0:
        return Prioridad.MEDIA
    return Prioridad.BAJA


def _entero(datos, campo, errores):
    valor = datos.get(campo)
    if valor in (None, ""):
        return 0
    try:
        if isinstance(valor, bool) or int(valor) != float(valor):
            raise ValueError
        numero = int(valor)
    except (TypeError, ValueError):
        errores[campo] = "Tiene que ser un número entero."
        return 0
    if numero < 0:
        errores[campo] = "No puede ser negativo."
        return 0
    return numero


def _texto(datos, campo):
    return str(datos.get(campo) or "").strip()


def _problemas_de_las_fotos(fotos):
    """Los errores de las fotos, antes de numerar y de escribir nada.

    Solo entra un archivo **sin guardar**, el que llega en la subida: una ruta (``str``) o
    un archivo ya guardado (``_committed``) colgaría del caso un archivo que ya está en el
    disco y que ``validar_foto`` no mira. El ``full_clean`` del adjunto vuelve a validar
    al guardar.
    """

    problemas = []
    for tipo, archivo in fotos.items():
        rotulo = AdjuntoCaso.Tipo(tipo).label
        if not isinstance(archivo, File) or getattr(archivo, "_committed", False):
            problemas.append(f"{rotulo}: {FOTO_NO_ES_UN_ARCHIVO}")
            continue
        try:
            validar_foto(archivo)
        except ValidationError as error:
            problemas.extend(f"{rotulo}: {mensaje}" for mensaje in error.messages)
    return problemas


def _par_de_coordenadas(datos, campo_latitud, campo_longitud):
    """``(latitud, longitud)`` con 6 decimales, ``None`` si no vino ninguna, o ``ValueError`` si no sirve."""

    latitud, longitud = datos.get(campo_latitud), datos.get(campo_longitud)
    if latitud in (None, "") and longitud in (None, ""):
        return None
    try:
        latitud, longitud = round(float(latitud), 6), round(float(longitud), 6)
    except (TypeError, ValueError) as error:
        raise ValueError(campo_latitud) from error
    if not (-90 <= latitud <= 90 and -180 <= longitud <= 180):
        raise ValueError(campo_latitud)
    return latitud, longitud


def _validar_formulario1(datos):
    """Las reglas del Formulario 1 que valen para cualquier origen. Devuelve los datos limpios.

    Levanta un ``ValidationError`` con los errores **por campo**, todos juntos: quien
    corrige un envío rechazado desde el teléfono no puede ir de a uno.
    """

    errores = {}
    limpio = {}

    limpio["traslado"] = _texto(datos, "traslado")
    limpio["traslado_otro"] = _texto(datos, "traslado_otro")
    if limpio["traslado"] not in GrupoFamiliar.Traslado.values:
        errores["traslado"] = "Elegí la fuerza que traslada."
    elif limpio["traslado"] == GrupoFamiliar.Traslado.OTRA and not limpio["traslado_otro"]:
        errores["traslado_otro"] = "Indicá qué fuerza traslada."
    elif limpio["traslado"] != GrupoFamiliar.Traslado.OTRA:
        limpio["traslado_otro"] = ""

    limpio["dni"] = normalizar_dni(datos.get("dni"))
    # Solo el formato: el largo lo decide `_responsable`. Se mira el valor crudo, porque en el
    # normalizado la letra ya se borró (#1441).
    if not limpio["dni"] or not dni_bien_escrito(datos.get("dni")):
        errores["dni"] = MENSAJE_DNI_INVALIDO

    for campo in (*GrupoFamiliar.CANTIDADES, "dependientes", "mayores_dependientes", "lactantes"):
        limpio[campo] = _entero(datos, campo, errores)
    menores = limpio["menores_f"] + limpio["menores_m"]
    mayores = limpio["mayores_f"] + limpio["mayores_m"]
    # Sin la marca, el envío es de una app anterior (o quedó en su cola): el responsable ya
    # viene contado en las cantidades y sumarlo de nuevo inflaría la familia.
    limpio["responsable_aparte"] = datos.get("responsable_aparte") is True
    # RN-1.2: el total es del servidor. Lo que mande el cliente como total ni se mira.
    total = GrupoFamiliar.personas_declaradas(limpio, limpio["responsable_aparte"])
    limpio["total_declarado"] = total
    if not any(campo in errores for campo in GrupoFamiliar.CANTIDADES):
        if total < 1:
            errores["total"] = "Cargá al menos una persona."
        else:
            # RN-1.3
            if limpio["dependientes"] > total:
                errores.setdefault("dependientes", "No puede haber más personas con dependencia que personas.")
            # El responsable que va aparte puede ser ese mayor: no tiene franja en las cantidades.
            if limpio["mayores_dependientes"] > mayores + int(limpio["responsable_aparte"]):
                errores.setdefault("mayores_dependientes", "No puede haber más mayores dependientes que mayores.")
            if limpio["lactantes"] > menores:
                errores.setdefault("lactantes", "No puede haber más lactantes que menores.")

    limpio["necesidades"] = {clave: bool(datos.get(clave)) for clave in NECESIDADES}

    # RN-1.12: sin GPS se puede enviar; sin dirección, no.
    limpio["direccion"] = _texto(datos, "direccion")
    if not limpio["direccion"]:
        errores["direccion"] = "Escribí la dirección o una referencia: es el mínimo para ubicar a la familia."
    elif len(limpio["direccion"]) > 240:
        errores["direccion"] = "La dirección no puede tener más de 240 caracteres."

    limpio["latitud"] = limpio["longitud"] = limpio["precision_m"] = None
    try:
        punto = _par_de_coordenadas(datos, "latitud", "longitud")
    except ValueError:
        errores["latitud"] = "La posición del GPS no es válida."
    else:
        if punto is not None:
            limpio["latitud"], limpio["longitud"] = punto
            precision = datos.get("precision_m")
            if precision not in (None, ""):
                try:
                    limpio["precision_m"] = max(int(round(float(precision))), 0)
                    if limpio["precision_m"] > PRECISION_MAXIMA_M:
                        raise ValueError
                except (TypeError, ValueError, OverflowError):
                    limpio["precision_m"] = None
                    errores["precision_m"] = "La precisión del GPS no es válida."

    # Cambio 520: el punto del domicilio, que el backoffice ubica con Google (no es el GPS del teléfono).
    limpio["domicilio_latitud"] = limpio["domicilio_longitud"] = None
    try:
        punto = _par_de_coordenadas(datos, "domicilio_latitud", "domicilio_longitud")
    except ValueError:
        errores["domicilio_latitud"] = "La ubicación del domicilio no es válida."
    else:
        if punto is not None:
            limpio["domicilio_latitud"], limpio["domicilio_longitud"] = punto

    localidad = datos.get("localidad")
    limpio["localidad"] = None
    if localidad not in (None, ""):
        # Cambio 533: lo que llega como id (formulario de la mesa, API de la app) se acota a las localidades
        # de la provincia que opera el sistema, igual que el selector. Una ``Localidad`` ya resuelta es de
        # código del servidor (el ingreso directo toma la del dispositivo): no se vuelve a acotar.
        if isinstance(localidad, Localidad):
            limpio["localidad"] = localidad
        else:
            try:
                limpio["localidad"] = localidades_operativas().filter(pk=int(localidad)).first()
            except (TypeError, ValueError):
                limpio["localidad"] = None
        if limpio["localidad"] is None:
            errores["localidad"] = "Elegí una localidad de la lista."

    fotos = datos.get("fotos") or {}
    desconocidas = set(fotos) - set(AdjuntoCaso.Tipo.values)
    if desconocidas:
        errores["fotos"] = "Las fotos del caso son la de la vivienda y la del acceso."
    limpio["fotos"] = {tipo: archivo for tipo, archivo in fotos.items() if archivo}
    if "fotos" not in errores:
        problemas = _problemas_de_las_fotos(limpio["fotos"])
        if problemas:
            errores["fotos"] = problemas

    limpio["situacion"] = {}
    for clave in ("telefono", "observaciones"):
        if _texto(datos, clave):
            limpio["situacion"][clave] = _texto(datos, clave)
    if "telefono" in limpio["situacion"]:
        # El mismo criterio que el legajo del dispositivo: 8 a 15 dígitos. Termina en `Ciudadano.telefono`.
        try:
            limpio["situacion"]["telefono"] = normalizar_telefono(limpio["situacion"]["telefono"])
        except ValidationError as error:
            errores["telefono"] = error.messages[0]
    if datos.get("documento_extraviado"):
        limpio["situacion"]["documento_extraviado"] = True

    if errores:
        raise ValidationError(errores)
    return limpio


def _responsable(datos, limpio):
    """El ``Ciudadano`` del responsable y, si quedó con identidad a revisar, lo declarado.

    Devuelve ``(ciudadano, declarado)``. ``declarado`` es ``{"nombre", "apellido"}`` tal como
    vino, o ``None``.

    * La persona registrada con ese DNI es la de :func:`buscar_ciudadano_por_dni`, la misma
      regla que usa la consulta de identidad de la app (Cambio 486). Si no hay, se le da el alta
      mínima del asistente de ingreso de Dispositivos (RN-1.5).
    * Si el envío trae nombre o apellido que contradicen al legajo, sin
      ``identidad_en_conflicto`` es un :class:`DniRegistrado`; con él, el caso se cuelga del
      legajo igual y queda marcado para que la mesa lo revise. **El legajo nunca se toca.**
    * La carrera —otro dio de alta ese DNI mientras tanto y ``alta_minima_de_persona``
      devuelve ese legajo— pasa por la misma comparación.

    El sexo se infiere **solo** si la familia es de una persona; si no, queda sin dato y lo
    completa la ficha de la etapa 3. «Perdió el documento pero sabe el número» se guarda como
    ``dni_fisico = NO_TIENE`` en la persona que se da de alta acá (hallazgo H5); a quien ya
    tenía legajo no se le toca nada.
    """

    nombre, apellido = _texto(datos, "nombre"), _texto(datos, "apellido")
    ciudadano = buscar_ciudadano_por_dni(limpio["dni"])
    if ciudadano is None:
        if not dni_valido(limpio["dni"]):
            raise ValidationError({"dni": MENSAJE_DNI_INVALIDO})
        if not nombre or not apellido:
            raise ValidationError(
                {"nombre": "La persona no está en el legajo: cargá su nombre y su apellido para darla de alta."}
            )
        genero = ""
        # Solo con el responsable dentro de las cantidades una familia de uno dice su sexo.
        if limpio["total_declarado"] == 1 and not limpio["responsable_aparte"]:
            femenino = limpio["menores_f"] + limpio["adultos_f"] + limpio["mayores_f"]
            genero = Ciudadano.Genero.FEMENINO if femenino == 1 else Ciudadano.Genero.MASCULINO
        fecha = datos.get("fecha_nacimiento")
        try:
            ciudadano = alta_minima_de_persona(
                {
                    "dni": limpio["dni"],
                    "nombre": nombre,
                    "apellido": apellido,
                    "fecha_nacimiento": fecha.isoformat() if hasattr(fecha, "isoformat") else (fecha or None),
                    "genero": genero,
                }
            )
        except ValidationError as error:
            raise ValidationError({"nombre": error.messages}) from error
        if datos.get("documento_extraviado") and not ciudadano.dni_fisico:
            ciudadano.dni_fisico = Ciudadano.DniFisico.NO_TIENE
            ciudadano.save(update_fields=["dni_fisico", "modificado"])

    if not nombre_en_conflicto(ciudadano, nombre, apellido):
        return ciudadano, None
    if not datos.get("identidad_en_conflicto"):
        raise DniRegistrado(ciudadano)
    return ciudadano, {"nombre": nombre, "apellido": apellido}


def _caso_de_ese_envio(uuid_cliente, usuario):
    """El caso que ya creó ese ``uuid_cliente``, o ``None``. De otro usuario, :class:`UuidEnUso`."""

    existente = CasoEmergencia.objects.filter(q_uuid_en_texto("uuid_cliente", uuid_cliente)).first()
    if existente is None:
        return None
    if existente.relevado_por_id != usuario.pk:
        # El mismo identificador en manos de otro no es un reenvío: no se le devuelve un caso ajeno.
        raise UuidEnUso()
    existente.ya_existia = True
    existente.familia_ya_tenia_caso = False
    return existente


def _como_uuid(valor):
    if valor in (None, ""):
        return None
    if isinstance(valor, _uuid.UUID):
        return valor
    try:
        return _uuid.UUID(str(valor))
    except (AttributeError, TypeError, ValueError):
        raise ValidationError({"uuid_cliente": "El identificador del envío no es válido."}) from None


def _exigir_puede_crear(usuario, origen):
    """Quién crea por cada origen (tabla de RU §4)."""

    if origen == Origen.TERRITORIO:
        if not puede_en_programa_emergencia(usuario, CAP_EMERGENCIA_RELEVAR):
            raise PermissionDenied(SIN_PERMISO_DE_RELEVAR)
    elif origen == Origen.MESA:
        _exigir_mesa(usuario)
    elif origen == Origen.DISPOSITIVO:
        # Acá solo se puede exigir la capacidad en el programa Dispositivos: esta función no
        # sabe en qué institución es el ingreso. El alcance sobre **ese** dispositivo lo
        # exige quien la llama (el ingreso directo de la etapa 3).
        if not puede_en_programa_dispositivos(usuario, CAP_ADMITIR):
            raise PermissionDenied(SIN_PERMISO_DE_INGRESO_DIRECTO)
    else:
        raise ValueError(f"«{origen}» no es un origen de caso.")


@archivos_atomicos
@transaction.atomic
def crear_caso(
    *,
    usuario,
    origen,
    datos_formulario1,
    uuid_cliente=None,
    relevado_en=None,
    forzar_nuevo_motivo=None,
    devolver_existente=False,
):
    """Crea un caso con su grupo familiar. **La única función que crea casos.**

    La usan la mesa («Nuevo caso»), la API de la app (M1) y el ingreso directo del
    dispositivo. Qué hace, en este orden:

    1. Exige la capacidad del origen: ``emergencia.relevar`` para ``TERRITORIO``,
       ``emergencia.operar`` (o ``supervisar``) para ``MESA`` y ``dispositivo.admitir`` en el
       programa Dispositivos para ``DISPOSITIVO``.
    2. **Idempotencia** (RU-16): si ``uuid_cliente`` ya creó un caso de este usuario, lo
       devuelve tal cual, con ``caso.ya_existia = True``, sin validar ni escribir nada. El
       mismo identificador usado por otro usuario es un :class:`UuidEnUso` (``ValidationError``).
    3. Valida el Formulario 1 (``ValidationError`` con los errores por campo): total ≥ 1,
       RN-1.3, dirección obligatoria (RN-1.12) y fotos: solo archivos subidos, sin guardar, que
       sean fotos de verdad.
    4. Calcula **en el servidor** ``total_declarado`` (RN-1.2) y la prioridad (RN-1.4).
    5. Resuelve el ``Ciudadano`` del responsable por DNI, o le da el alta mínima (RN-1.5).
    6. Numera con el contador de la serie ``C`` y da de alta grupo, caso, fotos y la
       primera traza.

    Cómo nace según el origen:

    * ``TERRITORIO`` — ``NUEVO``, sin tomar (RN-1.10).
    * ``MESA`` — ``EN_GESTION``, tomado por quien lo carga, con ``tomado_en`` (HU-1.4).
    * ``DISPOSITIVO`` — ``NUEVO`` y sin tomar: **esta función no crea la derivación
      implícita** del ingreso directo. La completa el servicio de la etapa 3 en la misma
      transacción (RN-3.10).

    ``datos_formulario1`` es un dict con:

    * ``traslado`` (código de ``GrupoFamiliar.Traslado``) y ``traslado_otro`` si es «Otra».
    * ``dni`` del responsable; ``nombre`` y ``apellido`` si no está en el legajo;
      opcionales ``fecha_nacimiento``, ``telefono`` y ``documento_extraviado``. Si el DNI ya
      está registrado y el nombre o el apellido no coinciden, :class:`DniRegistrado`, salvo
      que venga ``identidad_en_conflicto``: entonces el caso nace marcado con identidad a
      revisar y el legajo no se toca (Cambio 486).
    * las seis cantidades (``menores_f``, ``menores_m``, ``adultos_f``, ``adultos_m``,
      ``mayores_f``, ``mayores_m``), ``dependientes``, ``mayores_dependientes``, ``lactantes``.
    * ``responsable_aparte``: ``True`` si las cantidades son los acompañantes y el total
      suma al responsable. Sin él (envíos de una app anterior), el responsable va adentro.
    * los avisos ``embarazo``, ``electrodependiente``, ``medicacion_critica``, ``mascotas``.
    * ``direccion`` (obligatoria); opcionales ``localidad`` (id o instancia de
      ``core.Localidad``), ``latitud``, ``longitud``, ``precision_m`` (el GPS del teléfono),
      ``domicilio_latitud``, ``domicilio_longitud`` (el domicilio ubicado en el backoffice) y ``observaciones``.
    * ``fotos``: opcional, ``{"VIVIENDA": archivo, "ACCESO": archivo}``.

    Cualquier otra clave se ignora, incluido un ``total`` o una ``prioridad`` que mande el
    cliente.

    ``relevado_en`` es la hora del teléfono al tocar «Enviar» (la única hora del cliente
    que se guarda, RU-18); sin ella, la del servidor.

    **Una familia, un caso abierto** (Cambio 579, decisión 5). Con el candado del numerador puesto
    (antes de dar de alta al responsable) y el responsable resuelto, busca el caso no cerrado de la familia
    (:func:`~programas.services.emergencia_familia.caso_abierto_de_la_familia`). Si existe:

    * por defecto, :class:`CasoAbiertoDeLaFamilia` (nada se crea);
    * con ``devolver_existente=True`` devuelve **ese** caso, con ``caso.familia_ya_tenia_caso = True``: quien
      llama lo suma (el aviso, el ingreso). Si el envío es del territorio, el relevamiento repetido queda
      en su historial (:func:`_sumar_relevamiento_repetido`). El ``uuid_cliente`` queda anotado en el caso:
      su reenvío devuelve el mismo caso con ``ya_existia = True`` sin ejecutar nada;
    * con ``forzar_nuevo_motivo`` —solo la mesa, motivo obligatorio— abre uno nuevo igual y deja el motivo
      y el caso anterior en la primera traza.
    """

    if origen not in Origen.values:
        raise ValueError(f"«{origen}» no es un origen de caso.")
    _exigir_puede_crear(usuario, origen)
    if forzar_nuevo_motivo is not None and origen != Origen.MESA:
        raise PermissionDenied(FORZAR_SOLO_LA_MESA)

    uuid_cliente = _como_uuid(uuid_cliente)
    if uuid_cliente is not None:
        existente = _caso_de_ese_envio(uuid_cliente, usuario)
        if existente is not None:
            return existente

    limpio = _validar_formulario1(datos_formulario1)
    ahora = timezone.now()
    # Una familia, un caso abierto. El candado del numerador serializa toda alta y va ANTES de dar de alta al
    # responsable: quien llega segundo espera al commit del primero y lo ve (READ COMMITTED). Sin él, dos ingresos
    # a la vez abrirían dos casos. Y antes del alta de la persona, porque el INSERT del legajo deja un candado S
    # sobre el final del índice de ``dni`` que, medido en MariaDB, frena el INSERT de otra familia: dos familias
    # distintas se esperaban ahí, no en el numerador.
    numerador = serializar_altas(ahora)
    if uuid_cliente is not None:
        # El mismo envío llegó dos veces a la vez: la búsqueda de arriba no vio nada porque el otro no había
        # commiteado. Con el candado puesto sí lo ve, y no se suma al caso que ese envío acaba de crear.
        existente = _caso_de_ese_envio(uuid_cliente, usuario)
        if existente is not None:
            return existente
    try:
        responsable, identidad_declarada = _responsable(datos_formulario1, limpio)
    except DniRegistrado:
        logger.info(
            "Emergencia: DNI registrado con otro nombre, envío rechazado (usuario=%s, origen=%s)", usuario.pk, origen
        )
        raise
    if identidad_declarada is not None:
        limpio["situacion"][CasoEmergencia.SITUACION_IDENTIDAD_A_REVISAR] = identidad_declarada
    prioridad = prioridad_sugerida(
        menores=limpio["menores_f"] + limpio["menores_m"],
        mayores=limpio["mayores_f"] + limpio["mayores_m"],
        dependientes=limpio["dependientes"],
        mayores_dependientes=limpio["mayores_dependientes"],
        lactantes=limpio["lactantes"],
        necesidades=limpio["necesidades"],
    )
    nace_tomado = origen == Origen.MESA

    abierto = caso_abierto_de_la_familia(responsable)
    if abierto is None and uuid_cliente is not None and devolver_existente:
        # El envío se sumó a un caso que después se cerró: su reenvío no abre otro caso.
        cerrado = ultimo_caso_de_la_familia(responsable)
        if cerrado is not None and envio_ya_sumado(cerrado, uuid_cliente, usuario):
            cerrado.personas_declaradas_ahora = limpio["total_declarado"]
            cerrado.familia_ya_tenia_caso = True
            cerrado.ya_existia = True
            return cerrado
    anterior_forzado = None
    if abierto is not None:
        if forzar_nuevo_motivo is not None:
            forzar_nuevo_motivo = forzar_nuevo_motivo.strip()
            if not forzar_nuevo_motivo:
                raise ValidationError({"forzar_nuevo_motivo": MOTIVO_NUEVO_OBLIGATORIO})
            anterior_forzado = abierto
        elif devolver_existente:
            # Lo que declaró quien llegó ahora: el ingreso sobre un caso alojado suma las personas que faltan.
            abierto.personas_declaradas_ahora = limpio["total_declarado"]
            abierto.familia_ya_tenia_caso = True
            # Un envío que se sumó no deja caso con su ``uuid_cliente``: se reconoce por la anotación del caso, y
            # el reenvío no vuelve a ejecutar nada aunque el caso haya cambiado de estado o de institución.
            abierto.ya_existia = uuid_cliente is not None and envio_ya_sumado(abierto, uuid_cliente, usuario)
            if not abierto.ya_existia:
                if origen == Origen.TERRITORIO:
                    _sumar_relevamiento_repetido(abierto, usuario, limpio)
                anotar_envio_sumado(abierto, uuid_cliente, usuario)
            return abierto
        else:
            raise CasoAbiertoDeLaFamilia(abierto)

    try:
        # Anidada: si el UNIQUE de `uuid_cliente` salta —el mismo envío llegó dos veces a la
        # vez—, se deshacen el grupo y el número y la transacción de afuera sigue sana.
        with transaction.atomic():
            grupo = GrupoFamiliar(
                responsable=responsable,
                traslado=limpio["traslado"],
                traslado_otro=limpio["traslado_otro"],
                dependientes=limpio["dependientes"],
                mayores_dependientes=limpio["mayores_dependientes"],
                lactantes=limpio["lactantes"],
                total_declarado=limpio["total_declarado"],
                responsable_aparte=limpio["responsable_aparte"],
                **{campo: limpio[campo] for campo in GrupoFamiliar.CANTIDADES},
            )
            grupo.full_clean()
            grupo.save()
            caso = CasoEmergencia(
                numero=siguiente_numero(NumeradorEmergencia.Serie.CASOS, ahora, numerador),
                grupo=grupo,
                origen=origen,
                estado=Estado.EN_GESTION if nace_tomado else Estado.NUEVO,
                prioridad=prioridad,
                localidad=limpio["localidad"],
                latitud=limpio["latitud"],
                longitud=limpio["longitud"],
                precision_m=limpio["precision_m"],
                direccion=limpio["direccion"],
                domicilio_latitud=limpio["domicilio_latitud"],
                domicilio_longitud=limpio["domicilio_longitud"],
                necesidades=limpio["necesidades"],
                situacion=limpio["situacion"],
                tomado_por=usuario if nace_tomado else None,
                tomado_en=ahora if nace_tomado else None,
                relevado_por=usuario,
                relevado_en=relevado_en or ahora,
                uuid_cliente=uuid_cliente,
            )
            caso.save()
    except IntegrityError:
        existente = _caso_de_ese_envio(uuid_cliente, usuario) if uuid_cliente is not None else None
        if existente is None:
            raise
        return existente  # ya trae ``ya_existia`` y ``familia_ya_tenia_caso`` (``_caso_de_ese_envio``)

    for tipo, archivo in limpio["fotos"].items():
        adjunto = AdjuntoCaso(caso=caso, archivo=archivo, tipo=tipo, cargado_por=usuario)
        adjunto.full_clean()
        adjunto.save()
        anotar_archivo_escrito(adjunto.archivo, asignado=archivo)

    detalle = PRIMERA_TRAZA[origen]
    if anterior_forzado is not None:
        # El motivo es de la mesa, no de la familia: va en el historial del caso nuevo y del anterior.
        detalle += f" · caso nuevo aunque la familia tenía el {anterior_forzado.numero}: {forzar_nuevo_motivo}"
    if identidad_declarada is not None:
        # Sin nombres: el detalle de la traza nunca nombra a la familia.
        detalle += " · Identidad a revisar"
        logger.info(
            "Emergencia: caso %s creado con identidad a revisar (usuario=%s, origen=%s)",
            caso.numero,
            usuario.pk,
            origen,
        )
    _trazar(caso, usuario, Accion.CREADO, estado_anterior="", detalle=detalle)
    if anterior_forzado is not None:
        _trazar(
            anterior_forzado,
            usuario,
            Accion.CASO_NUEVO_DE_LA_FAMILIA,
            estado_anterior=anterior_forzado.estado,
            detalle=f"La mesa abrió el caso {caso.numero} para la misma familia: {forzar_nuevo_motivo}",
        )
    caso.ya_existia = False
    caso.familia_ya_tenia_caso = False
    return caso
