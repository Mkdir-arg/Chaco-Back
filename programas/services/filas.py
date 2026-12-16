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
from programas.services.foto_campos import MAXIMO_FILAS, _es_campo, repetibles_de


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
        nombre = (self.grupo.get("repetible") or {}).get("etiqueta_fila") or "Fila"
        return f"{nombre} {self.numero}"

    @property
    def texto(self):
        """«Edad (Integrante 2)»: cómo se nombra la celda en una observación o un error."""
        return f"{self.campo.get('texto') or self.campo.get('clave')} ({self.etiqueta_fila})"


def _planos_del_loop(grupo):
    return [
        {
            "clave": item["clave"],
            "tipo": "campo" if _es_campo(item) else "texto",
            "padre": grupo["clave"],
            "condicion": item.get("condicion"),
        }
        for item in grupo.get("items") or []
    ]


def celdas(definicion, efectivas, hoy=None):
    """Cada celda (fila × campo) de cada loop de ``definicion``, en orden.

    ``visible`` dice si el campo se le mostraba a esa fila. La condición de adentro solo
    puede mirar ítems **anteriores** de afuera (RN-L6, lo valida el constructor), así que
    evaluarla contra todas las efectivas da lo mismo que evaluarla en su momento.
    """
    from programas.services.respuestas import planos_de

    efectivas = efectivas or {}
    loops = condiciones.loops_de(planos_de(definicion))
    for grupo, campos in repetibles_de(definicion):
        clave_grupo = grupo["clave"]
        hijos = _planos_del_loop(grupo)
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
        filas = [fila for fila in valor if isinstance(fila, dict)]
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
