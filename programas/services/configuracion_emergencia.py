"""Configuración de la mesa de Emergencia: plazos de atención (SLA) e insumos (catálogo de kits).

Todo lo que escribe pasa por acá —la vista web hoy, la API el día que la haya (RU-2)— y
cada función vuelve a exigir ``emergencia.supervisar`` **con alcance sobre el programa
EMERGENCIA**: el decorador de la vista no es la única puerta.

Reglas que viven en este módulo:

* **RN-5.5** — cada campo del SLA que cambia deja una fila de ``TrazaConfiguracion``
  (quién, cuándo, campo, antes, después). Un guardado que no cambia nada no deja traza.
* **RN-4.7** — un ``TipoKit`` se crea, se edita y se activa o desactiva. No se borra.
* **RN-009-15** — la regla de consumo de un ítem (dotación o reposición, cantidad, por
  persona/familia/lactante, cada cuántos días) va completa o vacía; cada campo que cambia
  deja traza, y el alta traza también la regla con la que nació. ``inicio_evento`` del SLA
  es desde cuándo cuenta la solapa «Abastecimiento» de E8 y no puede ser futuro.
* **Un insumo ya usado no cambia de nombre ni de unidad** (Cambio 578): si alguna línea de
  entrega lo referencia, ``editar_tipo_kit`` rechaza el cambio de esos dos campos; desactivarlo
  y la regla de consumo sí se pueden. Las líneas además copian el nombre al crearse.
* Con dos supervisores guardando el SLA a la vez gana el último y la traza tiene los dos
  cambios (la fila se toma con ``select_for_update``, así que cada uno compara contra lo que
  dejó el anterior y no contra lo que tenía en pantalla).
"""

from datetime import datetime
from decimal import Decimal

from django.core.exceptions import FieldDoesNotExist, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from programas.models import SLAEmergencia, TipoKit, TrazaConfiguracion
from programas.services.emergencia_programa import CAP_SUPERVISAR, programa_emergencia, puede_en_programa_emergencia

#: Los campos del SLA que «Plazos de atención» deja editar, en el orden de la pantalla.
CAMPOS_SLA = (
    "nombre_evento",
    "objetivo_tomar_min",
    "objetivo_derivar_min",
    "objetivo_aceptar_min",
    "objetivo_alojar_min",
    "vigencia_derivacion_min",
    "sin_avance_min",
    "ingreso_sin_movimiento_h",
    "umbral_por_vencer_pct",
    "inicio_evento",
)

#: Los campos de la regla de consumo (RN-009-15), en el orden en que se trazan en el alta.
CAMPOS_REGLA = ("regla_modo", "regla_cantidad", "regla_por", "regla_cada_dias")

#: Los campos de un tipo de kit que «Insumos» deja editar.
CAMPOS_TIPO_KIT = ("nombre", "unidad", "orden", "activo", *CAMPOS_REGLA)

#: «Campo» de la traza del alta de un tipo de kit: no es una columna, es el hecho.
CAMPO_ALTA = "alta"

MENSAJE_SIN_PERMISO = "Solo quien supervisa la mesa de Emergencia puede cambiar su configuración."
MENSAJE_NOMBRE_DUPLICADO = "Ya existe un tipo de kit con ese nombre."
MENSAJE_INSUMO_USADO = (
    "Este insumo ya salió en entregas: no se puede cambiar. Desactivalo y cargá uno nuevo con el dato corregido."
)

MENSAJE_UNIDAD_SIN_LETRAS = "La unidad tiene que tener letras (por ejemplo: unidad, kg, bidón)."

#: Lo que identifica a un insumo en las entregas que ya salieron: no cambia una vez usado.
CAMPOS_DE_IDENTIDAD = ("nombre", "unidad")


class ProgramaEmergenciaInexistente(RuntimeError):
    """El programa EMERGENCIA no está sembrado: no hay configuración que leer ni escribir."""


def _programa():
    programa = programa_emergencia()
    if programa is None:
        raise ProgramaEmergenciaInexistente(
            "El programa EMERGENCIA no existe en la base: corré las migraciones o `seed_emergencia`."
        )
    return programa


def _exigir_supervisar(usuario):
    if not puede_en_programa_emergencia(usuario, CAP_SUPERVISAR):
        raise PermissionDenied(MENSAJE_SIN_PERMISO)


def _texto(valor):
    """Cómo se guarda un valor en la traza: lo que leería una persona."""
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    if isinstance(valor, datetime):
        return timezone.localtime(valor).strftime("%d/%m/%Y %H:%M")
    if isinstance(valor, Decimal):
        return format(valor.normalize(), "f").replace(".", ",")
    return "" if valor is None else str(valor)


#: El modelo de cada objeto trazado: de ahí salen las etiquetas de los campos con opciones.
_MODELO_DE = {TrazaConfiguracion.Objeto.SLA: SLAEmergencia, TrazaConfiguracion.Objeto.TIPO_KIT: TipoKit}


def _opciones(modelo, campo):
    """``{valor: etiqueta}`` de un campo con opciones; vacío si no las tiene o no es una columna (el alta)."""
    try:
        return dict(modelo._meta.get_field(campo).flatchoices)
    except FieldDoesNotExist:
        return {}


def _trazar(programa, usuario, objeto, objeto_id, cambios):
    """Una fila de traza por cada ``(campo, anterior, nuevo)``.

    Un campo con opciones se traza con su etiqueta («Reposición (cada N días)», no «REPOSICION»),
    resuelta acá según el modelo del objeto: quien traza pasa los valores tal como están.
    """
    modelo = _MODELO_DE[objeto]
    for campo, anterior, nuevo in cambios:
        opciones = _opciones(modelo, campo)
        TrazaConfiguracion.objects.create(
            programa=programa,
            usuario=usuario,
            objeto=objeto,
            objeto_id=objeto_id,
            campo=campo,
            valor_anterior=_texto(opciones.get(anterior, anterior)),
            valor_nuevo=_texto(opciones.get(nuevo, nuevo)),
        )


def _aplicar(instancia, campos, permitidos):
    """Asigna ``campos`` y devuelve ``[(campo, anterior, nuevo)]`` solo de lo que cambió."""
    desconocidos = set(campos) - set(permitidos)
    if desconocidos:
        raise TypeError(f"Campos que no son de la configuración: {', '.join(sorted(desconocidos))}.")
    cambios = []
    for campo in permitidos:
        if campo not in campos:
            continue
        anterior, nuevo = getattr(instancia, campo), campos[campo]
        if anterior != nuevo:
            setattr(instancia, campo, nuevo)
            cambios.append((campo, anterior, nuevo))
    return cambios


# ---------------------------------------------------------------------------
# SLA
# ---------------------------------------------------------------------------


def sla_vigente():
    """La fila de ``SLAEmergencia`` del programa. Si falta, nace con los valores de fábrica.

    Es de **lectura**: no exige capacidad. La leen el tablero, la bandeja y el detalle del
    caso para calcular el semáforo, y ahí quien mira no tiene por qué supervisar.
    """
    sla, _creada = SLAEmergencia.objects.get_or_create(programa=_programa())
    return sla


@transaction.atomic
def guardar_sla(usuario, **campos):
    """Guarda los campos del SLA que cambiaron y deja una traza por cada uno.

    Valida con los validadores del modelo (objetivos ≥ 1, vigencia ≥ 30, umbral entre 50 y
    95): un valor fuera de rango levanta ``ValidationError`` y no se guarda nada.
    """
    _exigir_supervisar(usuario)
    programa = _programa()
    SLAEmergencia.objects.get_or_create(programa=programa)
    sla = SLAEmergencia.objects.select_for_update().get(programa=programa)
    cambios = _aplicar(sla, campos, CAMPOS_SLA)
    if not cambios:
        return sla
    sla.full_clean()
    sla.save(update_fields=[campo for campo, _anterior, _nuevo in cambios] + ["modificado"])
    _trazar(programa, usuario, TrazaConfiguracion.Objeto.SLA, sla.pk, cambios)
    return sla


# ---------------------------------------------------------------------------
# Catálogo de kits
# ---------------------------------------------------------------------------


def catalogo_kits(solo_activos=False):
    """Los tipos de kit en el orden del catálogo. ``solo_activos`` es lo que ve una entrega nueva."""
    tipos = TipoKit.objects.order_by("orden", "nombre")
    return tipos.filter(activo=True) if solo_activos else tipos


def normalizar_nombre(nombre):
    """Sin espacios de más: «Agua  6 l » y «Agua 6 l» son el mismo ítem."""
    return " ".join((nombre or "").split())


def nombre_de_kit_en_uso(nombre, excluir_pk=None):
    """¿Ya hay un tipo de kit con ese nombre? Sin distinguir mayúsculas, en cualquier motor."""
    repetidos = TipoKit.objects.filter(nombre__iexact=normalizar_nombre(nombre))
    if excluir_pk is not None:
        repetidos = repetidos.exclude(pk=excluir_pk)
    return repetidos.exists()


def unidad_tiene_letras(unidad):
    """Una unidad con al menos una letra (Unicode: «bidón», «kg», «m²»; no «10», «12,5», «-»).

    La unidad **vacía devuelve ``True`` a propósito**: que falte la frena el campo obligatorio del modelo, con su propio
    mensaje; esta regla solo juzga lo que está escrito.
    """
    unidad = (unidad or "").strip()
    return not unidad or any(caracter.isalpha() for caracter in unidad)


def validar_unidad_de_insumo(unidad):
    """Regla de la unidad en el **servicio** (alta y edición). El formulario (``InsumoForm.clean_unidad``) aplica la
    misma :func:`unidad_tiene_letras` por su cuenta, para marcar el error en el campo antes de llegar acá."""
    if not unidad_tiene_letras(unidad):
        raise ValidationError({"unidad": MENSAJE_UNIDAD_SIN_LETRAS})


def texto_cantidad(cantidad, unidad):
    """Cómo se lee una cantidad con su unidad: «12 · bidón». Sin unidad, solo el número: «12».

    El «·» separa el número de la unidad: una unidad numérica vieja («10») no se pega a la cantidad («12 · 10», no
    «12 10»). Es el mismo formato que arma la app (``textoCantidad`` de Chaco-mobile): hay un solo texto para las dos.
    """
    unidad = (unidad or "").strip()
    return f"{cantidad} · {unidad}" if unidad else f"{cantidad}"


def texto_insumo_cantidad(nombre, cantidad, unidad):
    """«Colchón: 18 · unidad»: el insumo, dos puntos y su :func:`texto_cantidad` (la app: ``textoInsumoCantidad``)."""
    return f"{nombre}: {texto_cantidad(cantidad, unidad)}"


def _validar_tipo_kit(tipo):
    if nombre_de_kit_en_uso(tipo.nombre, excluir_pk=tipo.pk):
        raise ValidationError({"nombre": MENSAJE_NOMBRE_DUPLICADO})
    tipo.full_clean()


@transaction.atomic
def crear_tipo_kit(
    usuario,
    *,
    nombre,
    unidad,
    orden=None,
    activo=True,
    regla_modo="",
    regla_cantidad=None,
    regla_por="",
    regla_cada_dias=None,
):
    """Agrega un ítem al catálogo. Deja la traza del alta y, si nace con regla, la de cada dato de la regla.

    Sin ``orden`` el insumo nuevo va al final del catálogo: el máximo actual más uno, dentro de la transacción.
    """
    _exigir_supervisar(usuario)
    if orden is None:
        ultimo = TipoKit.objects.aggregate(ultimo=Max("orden"))["ultimo"]
        orden = 0 if ultimo is None else ultimo + 1
    unidad = (unidad or "").strip()
    validar_unidad_de_insumo(unidad)
    tipo = TipoKit(
        nombre=normalizar_nombre(nombre),
        unidad=unidad,
        orden=orden,
        activo=activo,
        regla_modo=regla_modo or "",
        regla_cantidad=regla_cantidad,
        regla_por=regla_por or "",
        regla_cada_dias=regla_cada_dias,
    )
    _validar_tipo_kit(tipo)
    tipo.save()
    regla = [(campo, "", getattr(tipo, campo)) for campo in CAMPOS_REGLA if getattr(tipo, campo) not in (None, "")]
    _trazar(
        _programa(),
        usuario,
        TrazaConfiguracion.Objeto.TIPO_KIT,
        tipo.pk,
        [(CAMPO_ALTA, "", str(tipo)), *regla],
    )
    return tipo


def insumo_usado_en_entregas(tipo):
    """¿Alguna línea de entrega referencia a este insumo? Una consulta (``EXISTS``)."""
    return tipo.pk is not None and tipo.lineas_de_entrega.exists()


def unidad_corregible(tipo):
    """¿La unidad de ``tipo`` se puede corregir aunque el insumo ya se haya usado? Solo si la actual no tiene letras.

    Excepción acotada a la regla del Cambio 578 (Cambio 631): pasar de «10» a «bidón» no cambia el sentido de lo que se
    entregó, lo arregla; las líneas viejas conservan la unidad que tenían. Una unidad con letras sigue bloqueada.
    """
    return not unidad_tiene_letras(tipo.unidad)


def _exigir_identidad_intacta(tipo, campos):
    """Regla 1 (Cambio 578): un insumo usado no cambia de nombre ni de unidad (salvo :func:`unidad_corregible`).

    Compara contra lo que hay en la fila ya bloqueada, no contra lo que la pantalla mostraba:
    un insumo que se usó entre el GET y el POST también se rechaza.
    """
    cambian = [campo for campo in CAMPOS_DE_IDENTIDAD if campo in campos and campos[campo] != getattr(tipo, campo)]
    if cambian and insumo_usado_en_entregas(tipo):
        if unidad_corregible(tipo):
            # Única excepción (Cambio 631): una unidad actual sin letras («10») se corrige; el nombre sigue bloqueado.
            cambian = [campo for campo in cambian if campo != "unidad"]
        if cambian:
            raise ValidationError({campo: MENSAJE_INSUMO_USADO for campo in cambian})


@transaction.atomic
def editar_tipo_kit(usuario, tipo, **campos):
    """Cambia nombre, unidad, orden, estado o regla de un ítem. Una traza por campo que cambió."""
    _exigir_supervisar(usuario)
    tipo = TipoKit.objects.select_for_update().get(pk=tipo.pk)
    campos = dict(campos)

    if "nombre" in campos:
        campos["nombre"] = normalizar_nombre(campos["nombre"])
    if "unidad" in campos:
        campos["unidad"] = (campos["unidad"] or "").strip()
        if campos["unidad"] != tipo.unidad:
            # Solo hacia adelante: un insumo viejo con unidad numérica se edita si la unidad no cambia.
            validar_unidad_de_insumo(campos["unidad"])
    _exigir_identidad_intacta(tipo, campos)
    cambios = _aplicar(tipo, campos, CAMPOS_TIPO_KIT)
    if not cambios:
        return tipo
    _validar_tipo_kit(tipo)
    tipo.save(update_fields=[campo for campo, _anterior, _nuevo in cambios] + ["modificado"])
    _trazar(_programa(), usuario, TrazaConfiguracion.Objeto.TIPO_KIT, tipo.pk, cambios)
    return tipo


def cambiar_estado_tipo_kit(usuario, tipo, activo):
    """Activa o desactiva un ítem (RN-4.7): desactivado deja de ofrecerse, no desaparece."""
    return editar_tipo_kit(usuario, tipo, activo=bool(activo))
