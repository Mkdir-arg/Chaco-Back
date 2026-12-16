"""Validación de lo que la app manda en ``respuestas`` del resultado de un relevamiento (A4).

Vive aparte de ``respuestas_dispositivo`` porque reusa el field del alta de la institución
(``forms_dinamicos``), que a su vez importa ese módulo: así no hay ciclo.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.utils.dateparse import parse_date

from programas.forms_dinamicos import _field_para_campo
from programas.models import TipoCampo
from programas.services.condiciones import esta_vacio
from programas.services.filas import celdas, problemas_de_forma
from programas.services.firma import errores_del_firmante, normalizar_firmante
from programas.services.foto_campos import repetibles_de
from programas.services.respuestas import aplicar, campos_de
from programas.services.respuestas_dispositivo import faltantes_de


class RespuestasInvalidas(ValidationError):
    """Las respuestas de un formulario no pasan el motor: tipo inválido u obligatorio sin responder.
    ``por_clave`` es ``{clave: texto}``; la API lo devuelve aparte."""

    def __init__(self, por_clave):
        super().__init__({"respuestas": list(por_clave.values())})
        self.por_clave = dict(por_clave)


def _es_fecha_iso(valor):
    try:
        return isinstance(valor, str) and parse_date(valor.strip()) is not None
    except ValueError:
        return False


def _valor_de_campo(campo, valor):
    """``(valor_a_guardar, problema)`` de un valor de la app contra su campo, con el **mismo** field
    que el alta de la institución (``forms_dinamicos._field_para_campo``), sin exigirlo. El valor se
    guarda como llegó, salvo la fecha, que queda en ISO. Una fecha solo se acepta ``AAAA-MM-DD``: es
    el formato del contrato."""
    etiqueta = campo.get("texto") or campo["clave"]
    if campo.get("tipo") == TipoCampo.FIRMA:
        # De la firma llega quién firmó; la imagen viaja como un archivo. La fecha la pone el servidor.
        errores = errores_del_firmante(valor)
        if errores:
            return valor, f"«{etiqueta}»: {errores[0]}"
        return normalizar_firmante(valor), None
    if campo.get("tipo") == "DATE" and not _es_fecha_iso(valor):
        return valor, f"«{etiqueta}» tiene que ser una fecha válida (AAAA-MM-DD)."
    campo_django = _field_para_campo({**campo, "obligatorio": False, "opciones": campo.get("opciones") or []})
    try:
        limpio = campo_django.clean(valor)
    except ValidationError as error:
        return valor, f"«{etiqueta}»: {error.messages[0]}"
    return (limpio.isoformat() if campo.get("tipo") == "DATE" else valor), None


def clave_de_adjunto(clave, fila=""):
    """Cómo se cuenta un archivo recibido: por su clave, y la celda de un loop además por su
    ``_fila`` (#1496). Un archivo de la fila 1 no tapa el que falta en la fila 2."""
    return f"{clave}#{fila}" if fila else clave


def _avisos_de_archivos(archivos_faltantes, adjuntadas):
    return [
        f"Falta adjuntar «{campo.get('texto') or campo['clave']}», que es obligatorio."
        for campo in archivos_faltantes
        if clave_de_adjunto(campo["clave"], campo.get("fila") or "") not in adjuntadas
    ]


def avisos_de_archivos_obligatorios(foto, respuestas, adjuntadas=(), hoy=None):
    """Un texto por cada campo ARCHIVO obligatorio y visible que ni el envío ni un adjunto ya recibido traen.

    Es un **aviso, no un error**: el archivo llega después por el endpoint de adjuntos, así que
    la validación no lo exige y el resultado se cierra igual. Pero quien lo manda tiene que
    enterarse de lo que falta (lo ve la app en la respuesta del resultado; el informe del
    relevamiento lo marca después). Mira el mismo marcador que las condiciones ``adjuntado`` /
    ``no_adjuntado`` (un valor no vacío en la clave) y descuenta las claves de ``adjuntadas``,
    las que ya tienen un archivo recibido. Es la misma lectura que usa el reenvío idempotente,
    sobre las respuestas guardadas.
    """

    archivos = [campo for campo in faltantes_de(foto, respuestas, hoy) if campo.get("tipo") == "ARCHIVO"]
    return _avisos_de_archivos(archivos, set(adjuntadas))


def validar_respuestas_de_campo(foto, respuestas, hoy=None):
    """``(efectivas, errores)``: ver :func:`validar_respuestas_con_avisos`, que además trae los avisos."""

    efectivas, errores, _ = validar_respuestas_con_avisos(foto, respuestas, hoy)
    return efectivas, errores


def _sumar_error_de_loop(errores, clave_loop, texto):
    """Todos los errores de un loop van juntos bajo su clave, uno por celda: la app los
    muestra en el bloque del loop y cada uno nombra su fila."""
    errores[clave_loop] = f"{errores[clave_loop]} {texto}" if clave_loop in errores else texto


def _validar_filas(foto, decididas, hoy, errores):
    """Las filas efectivas de cada loop con sus valores ya normalizados; los problemas
    de tipo van a ``errores`` con el nombre de la fila. Los ARCHIVO no se validan acá."""
    filas = {
        grupo["clave"]: [dict(fila) for fila in decididas.get(grupo["clave"]) or []] for grupo, _ in repetibles_de(foto)
    }
    for celda in celdas(foto, decididas, hoy):
        if not celda.visible or esta_vacio(celda.valor) or celda.campo.get("tipo") == "ARCHIVO":
            continue
        guardado, problema = _valor_de_campo(celda.campo, celda.valor)
        clave_loop = celda.grupo["clave"]
        if problema:
            _sumar_error_de_loop(errores, clave_loop, f"{celda.texto}: {problema}")
        else:
            filas[clave_loop][celda.numero - 1][celda.campo["clave"]] = guardado
    return filas


def validar_respuestas_con_avisos(foto, respuestas, hoy=None, adjuntadas=()):
    """Valida lo que mandó la app contra la foto vigente, con el mismo motor que el alta.

    Devuelve ``(efectivas, errores, avisos)``: ``avisos`` son los ARCHIVO obligatorios sin enviar
    (:func:`avisos_de_archivos_obligatorios`, del mismo recorrido de los obligatorios, sin las
    claves de ``adjuntadas``). ``efectivas`` son las respuestas visibles según las
    condiciones (RN-6: lo oculto se descarta y no se exige) y ``errores``, ``{clave: texto}``
    de los valores de tipo inválido y de los **obligatorios** que quedaron sin responder.

    Los campos ARCHIVO **no se exigen ni se validan** (el archivo llega después, por el endpoint de
    adjuntos), pero **su presencia cuenta** para las condiciones ``adjuntado`` / ``no_adjuntado``:
    cualquier valor no vacío —la app manda ``{"archivo_adjunto": true, "nombre": ...}``, como en
    Becas— significa «lo adjunté» y se conserva tal cual. Una clave que la foto no conoce no es un
    error: el diseño pudo cambiar entre la sincronización y el envío; se conserva (ver
    :func:`guardar_respuestas_relevamiento`).
    """
    respuestas = dict(respuestas or {})
    campos = {campo["clave"]: campo for campo in campos_de(foto)}
    archivos = {clave for clave, campo in campos.items() if campo.get("tipo") == "ARCHIVO"}
    errores = {}
    _, ocultos, decididas = aplicar(foto, respuestas, hoy)
    # Grupo repetible (#1493): la forma se exige (filas con su `_fila`); el exceso de filas
    # no, se guarda igual (RN-L5). Cada celda visible se valida como un campo suelto.
    for clave_loop, problema in problemas_de_forma(foto, respuestas, tope=False):
        _sumar_error_de_loop(errores, clave_loop, problema)
    filas_validadas = _validar_filas(foto, decididas, hoy, errores)
    valores = {}
    for clave, valor in respuestas.items():
        campo = campos.get(clave)
        if campo is None or clave in ocultos or esta_vacio(valor):
            continue
        if clave in archivos:
            valores[clave] = valor
            continue
        guardado, problema = _valor_de_campo(campo, valor)
        if problema:
            errores[clave] = problema
        else:
            valores[clave] = guardado
    archivos_faltantes = []
    for campo in faltantes_de(foto, respuestas, hoy):
        if campo.get("tipo") == "ARCHIVO":
            archivos_faltantes.append(campo)
        elif campo.get("loop"):
            # Una celda de un loop: bajo la clave del loop, con la fila en el texto (#1493).
            _sumar_error_de_loop(errores, campo["loop"], f"«{campo.get('texto')}» es obligatorio.")
        elif campo["clave"] not in errores:
            errores[campo["clave"]] = f"«{campo.get('texto') or campo['clave']}» es obligatorio."
    efectivas = {
        clave: valor
        for clave, valor in respuestas.items()
        if clave not in ocultos and not esta_vacio(valor) and clave not in errores
    }
    efectivas.update(valores)
    for clave_loop, filas in filas_validadas.items():
        if clave_loop in efectivas and clave_loop not in errores:
            efectivas[clave_loop] = filas
    return (
        {clave: efectivas[clave] for clave in respuestas if clave in efectivas},
        errores,
        _avisos_de_archivos(archivos_faltantes, set(adjuntadas)),
    )
