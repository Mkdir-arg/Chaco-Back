"""El formulario de Ingreso / Egreso que manda la app de campo: validación compartida (Cambios 614 y 637).

Se valida **antes** de escribir nada, contra la versión vigente. Los ARCHIVO no viajan por la app; las FIRMA sí
en los momentos que lo dicen en :func:`firma_viaja_por_la_app` (hoy el egreso), que decide si la FIRMA viaja
según el momento. Qué campo obligatorio bloquea en la app lo decide un solo helper, ``_bloquea_en_la_app``, que
usan la validación y el aviso ``requiere_archivo`` del formulario que ve la app.
"""

from collections.abc import Sequence
from typing import NamedTuple

from django.core.exceptions import ValidationError

from programas.forms_dinamicos import es_adjunto, imagen_desde_trazo, sin_archivos, valor_de_firma
from programas.models import MomentoFormulario, TipoCampo
from programas.services.condiciones import esta_vacio
from programas.services.firma import MENSAJE_FIRMA_FORMATO, errores_del_firmante
from programas.services.foto_campos import todos_los_campos
from programas.services.respuestas import aplicar, campos_de
from programas.services.respuestas_dispositivo import faltantes_de, formulario_vigente, foto_vigente
from programas.services.validacion_relevamiento import (
    RespuestasInvalidas,
    validar_respuestas_con_avisos,
)

#: Los momentos en que la firma viaja por la app (imagen en la respuesta). En el resto bloquea, como un ARCHIVO.
MOMENTOS_CON_FIRMA_EN_LA_APP = frozenset({MomentoFormulario.EGRESO})


def firma_viaja_por_la_app(momento):
    """¿En este ``momento`` la app puede mandar las FIRMA? (el egreso sí; el ingreso no)."""
    return momento in MOMENTOS_CON_FIRMA_EN_LA_APP


def _bloquea_en_la_app(campo, momento):
    """¿Este ``campo`` frena el formulario del ``momento`` en la app? **Único** lugar que lo decide.

    Un ARCHIVO siempre bloquea (no viaja por la app); una FIRMA solo si en ese momento no viaja
    (:func:`firma_viaja_por_la_app`). Lo usan :func:`requiere_archivo_de_la_app` (el GET) y la validación
    ``faltan_archivos`` (el POST).
    """
    if campo.get("tipo") == TipoCampo.ARCHIVO:
        return True
    return es_adjunto(campo) and not firma_viaja_por_la_app(momento)


def requiere_archivo_de_la_app(foto, momento):
    """El aviso ``requiere_archivo`` del formulario del ``momento``: ese momento se hace en el backoffice."""
    # También los de un loop (#1493, RN-L11): un ARCHIVO obligatorio en una fila tampoco viaja.
    return any(campo.get("obligatorio") and _bloquea_en_la_app(campo, momento) for campo in todos_los_campos(foto))


class FormularioCambio(Exception):
    """La versión del formulario (de ingreso o de egreso) que mandó la app ya no es la vigente (o el tipo ya no lo pide)."""


class FormularioConArchivo(Exception):
    """El formulario (de ingreso o de egreso) pide un archivo o una firma obligatorios y la app no los puede mandar."""


class FormularioDeLaApp(NamedTuple):
    """El formulario ya validado: lo que ``ingresar_con_formulario`` / ``egresar_con_formulario`` guardan junto a la estadía."""

    diseno: object
    foto: object
    respuestas: dict
    archivos: Sequence[tuple[str, object]]


def _firmas_de_la_app(foto, crudas):
    """Las firmas del envío: ``({clave: firmante}, {clave: archivo}, {clave: error})`` de las FIRMA visibles.

    Cada una llega como ``{"firma": "data:image/png;base64,…", "firmante": {"nombre", "dni"}}``: la imagen se
    decodifica con las mismas reglas que la web (``imagen_desde_trazo``: formato, tamaño y contenido) y el
    firmante con ``errores_del_firmante``. El nombre del archivo lo genera el sistema.
    """
    campos = {campo["clave"]: campo for campo in campos_de(foto) if campo.get("tipo") == TipoCampo.FIRMA}
    enviadas = {clave: valor for clave, valor in crudas.items() if clave in campos and not esta_vacio(valor)}
    if not enviadas:
        return {}, {}, {}
    _, ocultos, _ = aplicar(foto, {**sin_archivos(foto, crudas), **enviadas})
    firmantes, archivos, errores = {}, {}, {}
    for clave, valor in enviadas.items():
        if clave in ocultos:
            continue
        etiqueta = campos[clave].get("texto") or clave
        problema = None
        if not isinstance(valor, dict) or not isinstance(valor.get("firma"), str) or not valor["firma"]:
            problema = MENSAJE_FIRMA_FORMATO
        else:
            problema = (errores_del_firmante(valor.get("firmante")) or [None])[0]
            if problema is None:
                try:
                    archivos[clave] = imagen_desde_trazo(valor["firma"], nombre=f"firma-{clave}.png")
                except ValidationError as error:
                    problema = error.messages[0]
        if problema is None:
            firmantes[clave] = valor["firmante"]
        else:
            errores[clave] = f"«{etiqueta}»: {problema}"
    return firmantes, archivos, errores


def formulario_de_la_app(tipo_id, envio, momento):
    """El formulario del ``momento`` (ingreso o egreso) que manda la app, validado **antes** de escribir nada.

    ``envio`` es ``{version, respuestas}`` o ``None``. Devuelve un :class:`FormularioDeLaApp` (la misma forma
    sirve para los dos momentos) o ``None`` si el tipo no pide formulario. Los ARCHIVO no viajan: se descartan.
    Las FIRMA tampoco, salvo en los momentos donde :func:`firma_viaja_por_la_app` (el egreso): entonces llegan
    como imagen en la respuesta y salen en ``archivos`` junto con el valor ya armado (firmante, fecha del
    servidor y nombre del archivo).

    Levanta :class:`FormularioCambio` (la versión ya no es la vigente), :class:`FormularioConArchivo` (un archivo
    obligatorio visible —si la firma viaja por la app, una firma obligatoria no cuenta: falta y es un 400—: el momento se
    hace en el backoffice) o :class:`RespuestasInvalidas` (``por_clave`` con lo que no pasa el motor).
    """
    diseno = formulario_vigente(tipo_id, momento)
    if envio is not None and (diseno is None or envio["version"] != diseno.version):
        raise FormularioCambio
    if diseno is None:
        return None
    foto = foto_vigente(diseno)
    con_firma = firma_viaja_por_la_app(momento)
    crudas = (envio or {}).get("respuestas") or {}
    respuestas = sin_archivos(foto, crudas)
    firmantes, archivos_de_firma, errores_de_firma = {}, {}, {}
    if con_firma:
        firmantes, archivos_de_firma, errores_de_firma = _firmas_de_la_app(foto, crudas)
        respuestas.update(firmantes)
        # Una firma inválida no cuenta como respondida: el error ya lo trae `errores_de_firma`.
    faltan_archivos = [c for c in faltantes_de(foto, respuestas) if _bloquea_en_la_app(c, momento)]
    if faltan_archivos:
        raise FormularioConArchivo
    efectivas, errores, _avisos = validar_respuestas_con_avisos(foto, respuestas)
    errores = {**errores, **errores_de_firma}
    if errores:
        raise RespuestasInvalidas(errores)
    archivos = []
    for clave in firmantes:
        if clave in efectivas:
            efectivas[clave] = valor_de_firma({**firmantes[clave], "archivo": archivos_de_firma[clave]}, clave=clave)
            archivos.append((clave, archivos_de_firma[clave]))
    return FormularioDeLaApp(diseno, foto, efectivas, archivos)


def formulario_de_ingreso_de_la_app(tipo_id, envio):
    """El formulario de **ingreso** que manda la app (:func:`formulario_de_la_app` con ``INGRESO``)."""
    return formulario_de_la_app(tipo_id, envio, MomentoFormulario.INGRESO)


def formulario_de_egreso_de_la_app(tipo_id, envio):
    """El formulario de **egreso** que manda la app (:func:`formulario_de_la_app` con ``EGRESO``)."""
    return formulario_de_la_app(tipo_id, envio, MomentoFormulario.EGRESO)
