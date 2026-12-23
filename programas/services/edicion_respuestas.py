"""Editar un caso mientras está en revisión (análisis #1470, RN-9 y RF-12; #1476).

Las respuestas se editan contra la foto del caso y con las reglas de la carga de campo. El
contacto y el apoderado tienen su propia sección en el detalle; de acá sale lo que esa edición
le hace a la ficha de cada persona.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from programas.models import Formulario, TipoCampo
from programas.services.becas import carga_anonima_sin_aprobar, registrar_traza
from programas.services.campo import OBSERVACION_SIN_GPS, PREFIJO_DESCARTE, PREFIJO_SEXO_DESCONOCIDO, revisar_carga
from programas.services.filas import celdas, id_de_fila
from programas.services.firma import es_firmante, texto_del_firmante
from programas.services.foto_campos import claves_de_respuesta, repetibles_de
from programas.services.identidad import casos_validados_de
from programas.services.respuestas import (
    aplicar,
    campos_de,
    fecha_de_referencia,
    legacy_desde_respuestas,
    legible,
)

#: Largo de ``TracaFormulario.campo``.
MAXIMO_CAMPO_TRAZA = 200

#: Columna del caso → campo de la ficha.
FICHA_TITULAR = {"celular": "telefono", "email_contacto": "email"}
FICHA_APODERADO = {
    "apoderado_nombre": "nombre",
    "apoderado_apellido": "apellido",
    "apoderado_genero": "genero",
    "apoderado_fecha_nacimiento": "fecha_nacimiento",
}


def motivo_no_editable(formulario):
    """Por qué no se pueden editar las respuestas del caso, o ``""``. En lista de espera sí se puede."""
    if formulario.estado != Formulario.Estado.ENVIADO:
        return "Las respuestas solo se editan mientras el caso está pendiente de revisión."
    if not formulario.definicion:
        return "Este caso es anterior al formulario actual y sus respuestas no se pueden editar."
    return ""


@transaction.atomic
def editar_respuestas(formulario, respuestas, usuario):
    """Guarda ``respuestas`` y una traza por cada una que cambió. Devuelve cuántas fueron.

    ``formulario`` llega tomado con ``select_for_update``. Las columnas de contacto y apoderado no
    se tocan: por eso no pasa por ``campo.aplicar_revision``, que las reescribe desde las respuestas."""
    if motivo := motivo_no_editable(formulario):
        raise ValidationError(motivo)
    definicion = formulario.definicion
    anteriores = formulario.respuestas or {}
    conocidas = claves_de_respuesta(definicion)
    formulario.respuestas = {
        **{clave: valor for clave, valor in anteriores.items() if clave not in conocidas},
        **{clave: valor for clave, valor in respuestas.items() if valor not in (None, "", [])},
    }
    revision = revisar_carga(formulario)
    _conservar_firmas(definicion, anteriores, revision.respuestas)
    _exigir_filas_con_archivo(formulario, anteriores, revision.respuestas)
    cambios = _cambios(formulario, anteriores, revision.respuestas)
    if not cambios:
        formulario.respuestas = anteriores
        return 0
    formulario.respuestas = revision.respuestas
    formulario.data, _ = legacy_desde_respuestas(revision.respuestas, definicion)
    formulario.observaciones_carga = _observaciones(formulario, revision)
    formulario.save(update_fields=["respuestas", "data", "observaciones_carga", "modificado"])
    return registrar_traza(formulario, usuario, cambios)


def _conservar_firmas(definicion, anteriores, respuestas):
    """Acá no se firma: la revisión de una carga le pondría a cada firma la fecha de esta edición."""
    for campo in campos_de(definicion):
        clave = campo["clave"]
        if campo.get("tipo") == TipoCampo.FIRMA and clave in respuestas and clave in anteriores:
            respuestas[clave] = anteriores[clave]


def _exigir_filas_con_archivo(formulario, anteriores, respuestas):
    """Quitar una fila con un archivo, u ocultar su grupo, lo dejaría guardado y sin mostrarse."""
    definicion = formulario.definicion
    quitadas = _filas(definicion, anteriores) - _filas(definicion, respuestas)
    if not quitadas:
        return
    con_archivo = {id_de_fila(fila) for fila in formulario.adjuntos.values_list("fila", flat=True)}
    loops = {clave for clave, fila in quitadas if fila in con_archivo}
    if not loops:
        return
    _, ocultos, _ = aplicar(definicion, formulario.respuestas, fecha_de_referencia(formulario))
    for grupo, _campos in repetibles_de(definicion):
        if grupo["clave"] in loops & ocultos:
            titulo = grupo.get("titulo") or grupo["clave"]
            raise ValidationError(
                f"Con ese cambio se oculta «{titulo}», que tiene archivos adjuntos. No se guardó nada."
            )
    raise ValidationError("Una de las filas que quitaste tiene un archivo adjunto y no se puede quitar.")


def _filas(definicion, respuestas):
    """``{(clave del loop, _fila)}`` de las filas guardadas."""
    return {(celda.grupo["clave"], id_de_fila(celda.fila)) for celda in celdas(definicion, respuestas) if celda.fila}


def _observaciones(formulario, revision):
    """Las del caso como quedó, sin perder las de la carga original que acá no se pueden volver a calcular.

    La falta de GPS no sale de las respuestas: si el caso entró sin esa observación (el link la
    acepta), editarlo no se la agrega."""
    previas = (formulario.observaciones_carga or "").splitlines()
    de_la_carga = [PREFIJO_DESCARTE]
    if not (formulario.ciudadano and formulario.ciudadano.genero):
        de_la_carga.append(PREFIJO_SEXO_DESCONOCIDO)
    lineas = [linea for linea in previas if linea.startswith(tuple(de_la_carga))]
    lineas += [
        linea
        for linea in revision.texto.splitlines()
        if linea not in lineas and (linea != OBSERVACION_SIN_GPS or linea in previas)
    ]
    return "\n".join(lineas) or None


def _cambios(formulario, anteriores, nuevas):
    antes, despues = _por_pregunta(formulario, anteriores), _por_pregunta(formulario, nuevas)
    cambios = []
    for clave in {**antes, **despues}:
        etiqueta, anterior = antes.get(clave, ("", ""))
        etiqueta_nueva, nuevo = despues.get(clave, (etiqueta, ""))
        if anterior != nuevo:
            cambios.append(((etiqueta or etiqueta_nueva)[:MAXIMO_CAMPO_TRAZA], anterior, nuevo))
    return cambios


def _por_pregunta(formulario, respuestas):
    """``{(clave, fila): (etiqueta, valor legible)}`` de lo respondido, en el orden del formulario."""
    definicion, hoy = formulario.definicion, fecha_de_referencia(formulario)
    salida = {
        (campo["clave"], ""): (campo.get("texto") or campo["clave"], _texto(campo, respuestas.get(campo["clave"])))
        for campo in campos_de(definicion)
    }
    _, _, efectivas = aplicar(definicion, respuestas, hoy)
    for celda in celdas(definicion, efectivas, hoy):
        salida[(celda.campo["clave"], celda.fila)] = (celda.texto, _texto(celda.campo, celda.valor))
    return salida


def _texto(campo, valor):
    if es_firmante(valor):
        return texto_del_firmante(valor)
    texto = legible(campo, valor)
    if isinstance(texto, list):
        return ", ".join(map(str, texto))
    return str(texto).replace("\r\n", "\n").strip()


# ── Contacto y apoderado ─────────────────────────────────────────────────────


def llevar_contacto_a_la_ficha(formulario, columnas):
    """RF-12: lo que el revisor corrigió del contacto y del apoderado cambia también en sus fichas.

    ``columnas`` son las que cambiaron. Un dato vaciado no borra el de la ficha. No aplica:

    - a un caso ya resuelto, donde rige completar solo lo vacío;
    - a un caso del link sin aprobar (B-SEG-04): el DNI lo tipeó alguien sin sesión y la ficha puede
      ser de otra persona;
    - al apoderado con la identidad validada, ni si cambió su DNI: ahí la ficha es de otra persona.
    """
    if formulario.estado != Formulario.Estado.ENVIADO or carga_anonima_sin_aprobar(formulario):
        return
    _corregir(formulario.ciudadano, formulario, columnas, FICHA_TITULAR)
    apoderado = formulario.apoderado_ciudadano
    if apoderado and "apoderado_dni" not in columnas and not casos_validados_de(apoderado.pk).exists():
        _corregir(apoderado, formulario, columnas, FICHA_APODERADO)


def _corregir(ficha, formulario, columnas, mapa):
    if ficha is None:
        return
    corregidos = []
    for columna, campo in mapa.items():
        valor = getattr(formulario, columna)
        if columna in columnas and valor and getattr(ficha, campo) != valor:
            setattr(ficha, campo, valor)
            corregidos.append(campo)
    if corregidos:
        ficha.save(update_fields=[*corregidos, "modificado"])


def recalcular_observaciones(formulario):
    """Vuelve a mirar qué le falta al caso después de corregir el contacto o el apoderado.

    Solo si ya tenía observaciones: un caso del link entra validado y no se le agregan."""
    if formulario.estado != Formulario.Estado.ENVIADO or not formulario.observaciones_carga:
        return
    texto = _observaciones(formulario, revisar_carga(formulario))
    if texto != formulario.observaciones_carga:
        formulario.observaciones_carga = texto
        formulario.save(update_fields=["observaciones_carga", "modificado"])
