"""Las filas de los grupos repetibles de una respuesta (#1493, épica #1491).

Un loop guarda ``{clave_del_grupo: [{"_fila": uuid, <clave>: valor, …}, …]}``. Lo que
hacen con eso quienes validan —el alta de la app de Becas (``campo.revisar_carga``), el
relevamiento edilicio (``validacion_relevamiento``) y los formularios de Dispositivos
(``respuestas_dispositivo``)— es siempre lo mismo: recorrer cada celda (fila × campo)
sabiendo si en esa fila el campo estaba a la vista. Eso vive acá una sola vez; cada
lector decide qué hace con una celda vacía o con un valor que no cierra, porque el alta
de la app observa (G1-05) y el formulario web rechaza.

Las ``efectivas`` que recibe son las que ya devolvió el motor (``condiciones.aplicar``):
de un loop oculto no hay filas, y de cada fila ya se fue lo que estaba oculto en ella.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from programas.services import condiciones
from programas.services.foto_campos import MAXIMO_FILAS, etiqueta_de_fila, nombre_de_fila, planos_de, repetibles_de


@dataclass(frozen=True)
class Celda:
    """Una pregunta de un loop en una fila."""

    grupo: dict
    numero: int  # 1, 2, 3… en el orden en que llegaron las filas
    fila: str  # el ``_fila`` (vacío si no vino)
    campo: dict
    valor: Any
    visible: bool

    @property
    def etiqueta_fila(self):
        """«Integrante 2»: el nombre de la fila que configuró quien diseñó, y su número."""
        return etiqueta_de_fila(self.grupo, self.numero)

    @property
    def texto(self):
        """«Edad (Integrante 2)»: cómo se nombra la celda en una observación o un error."""
        return f"{self.campo.get('texto') or self.campo.get('clave')} ({self.etiqueta_fila})"


def celdas(definicion, efectivas, hoy=None, *, planos=None, solo=None):
    """Cada celda (fila × campo) de cada loop de ``definicion``, en orden.

    ``visible`` dice si el campo se le mostraba a esa fila. La condición de adentro solo
    puede mirar ítems **anteriores** de afuera (RN-L6, lo valida el constructor), así que
    evaluarla contra todas las efectivas da lo mismo que evaluarla en su momento.

    Quien recorre muchos casos con el mismo diseño (la exportación) pasa ``planos`` ya
    calculados, y ``solo`` con la clave de un loop para no armar las celdas de los demás.
    """
    efectivas = efectivas or {}
    planos = planos if planos is not None else planos_de(definicion)
    loops = condiciones.loops_de(planos)
    for grupo, campos in repetibles_de(definicion):
        clave_grupo = grupo["clave"]
        if solo is not None and clave_grupo != solo:
            continue
        hijos = [plano for plano in planos if plano.get("padre") == clave_grupo]
        contexto = {clave: valor for clave, valor in efectivas.items() if clave != clave_grupo}
        for numero, fila in enumerate(condiciones.filas_de(efectivas.get(clave_grupo)), start=1):
            _, visibles = condiciones.evaluar_fila(hijos, fila, contexto, hoy, loops)
            for campo in campos:
                yield Celda(
                    grupo=grupo,
                    numero=numero,
                    fila=str(fila.get("_fila") or ""),
                    campo=campo,
                    valor=fila.get(campo["clave"]),
                    visible=campo["clave"] in visibles,
                )


def id_de_fila(valor):
    """El ``_fila`` en su forma canónica (uuid con guiones), para cruzar la fila de una
    respuesta con la ``fila`` de su adjunto aunque uno haya llegado sin guiones."""
    try:
        return str(uuid.UUID(str(valor)))
    except (TypeError, ValueError, AttributeError):
        return str(valor or "")


def separar_por_fila(adjuntos, clave_de):
    """``({clave: adjunto}, {(clave, fila): adjunto})``: el primero de cada campo suelto y
    de cada celda de un loop. ``adjuntos`` llega del más nuevo al más viejo (G1-07: gana
    el más nuevo) y ``clave_de(adjunto)`` dice a qué ítem pertenece (``None`` = a ninguno).
    Lo comparten la revisión de Becas y las fichas y el informe de Dispositivos."""
    sueltos, de_filas = {}, {}
    for adjunto in adjuntos:
        clave = clave_de(adjunto)
        if not clave:
            continue
        if adjunto.fila:
            de_filas.setdefault((clave, id_de_fila(adjunto.fila)), adjunto)
        else:
            sueltos.setdefault(clave, adjunto)
    return sueltos, de_filas


def tabla_del_loop(grupo, campos, celdas_del_loop, de_filas, resolver):
    """``{etiqueta, columnas, filas}`` de un loop para leerlo (#1497): una columna por
    pregunta y una fila por fila respondida, con sus celdas en el orden de las columnas.
    ``resolver(celda, adjunto)`` arma cada celda: la revisión de Becas y la ficha de
    Dispositivos la muestran distinto, la tabla es la misma."""
    filas = {}
    for celda in celdas_del_loop:
        fila = filas.setdefault(celda.numero, {"numero": celda.numero, "etiqueta": celda.etiqueta_fila, "celdas": []})
        adjunto = de_filas.get((celda.campo["clave"], id_de_fila(celda.fila))) if de_filas else None
        fila["celdas"].append(resolver(celda, adjunto))
    return {
        "etiqueta": nombre_de_fila(grupo),
        "columnas": [campo.get("texto", "") for campo in campos],
        "filas": list(filas.values()),
    }


def es_id_de_fila(valor):
    """¿``valor`` sirve como ``_fila``? Un uuid en texto, con o sin guiones."""
    try:
        uuid.UUID(str(valor))
    except (TypeError, ValueError, AttributeError):
        return False
    return True


def problemas_de_forma(definicion, respuestas, tope=True):
    """Lo que está mal en la **forma** de los loops de ``respuestas`` (no en sus valores):
    ``[(clave_del_grupo, mensaje)]``. Un loop que no es una lista, filas que no son
    objetos, un ``_fila`` que falta, no es un uuid o se repite, y más filas que el tope.

    El formulario web lo rechaza; el alta de la app lo observa y guarda igual (RN-L5).
    ``tope=False`` no cuenta el exceso de filas: para quien lo observa aparte.
    """
    respuestas = respuestas or {}
    problemas = []
    for grupo, _ in repetibles_de(definicion):
        clave = grupo["clave"]
        if clave not in respuestas:
            continue
        titulo = grupo.get("titulo") or clave
        valor = respuestas[clave]
        if not isinstance(valor, list):
            problemas.append((clave, f"«{titulo}» tiene que ser una lista de filas."))
            continue
        filas = condiciones.filas_de(valor)
        if len(filas) != len(valor):
            problemas.append((clave, f"«{titulo}» trae filas que no son filas."))
        vistos = set()
        for fila in filas:
            identificador = fila.get("_fila")
            if not es_id_de_fila(identificador):
                problemas.append((clave, f"«{titulo}» trae una fila sin identificador válido."))
                break
            if str(identificador) in vistos:
                problemas.append((clave, f"«{titulo}» trae dos filas con el mismo identificador."))
                break
            vistos.add(str(identificador))
        if tope and len(filas) > MAXIMO_FILAS:
            problemas.append((clave, f"«{titulo}» llegó con {len(filas)} filas y el máximo es {MAXIMO_FILAS}."))
    return problemas
