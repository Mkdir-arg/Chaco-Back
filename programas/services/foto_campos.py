"""Recorrido de la foto de un formulario (grupos, campos y textos), sin dependencias.

Vive aparte de ``respuestas`` para que ``becas`` lo use sin importar a ``respuestas``,
que ya importa de ``becas`` (ciclo medido por ``test_arquitectura``).

**Grupo repetible** (#1493, épica #1491). Un grupo con ``repetible`` es un loop: sus
preguntas se responden una vez por fila y su respuesta es **una sola clave** —la del
grupo— con la lista de filas. Por eso :func:`campos_de`, que es lo que leen unos treinta
lugares (SIIS, el contrato anterior ``data``, la identidad, el dashboard, la validación
de la app…), **no** devuelve los campos de un loop: todos esos lectores esperan una
respuesta por campo y un campo de loop tiene N. Quien sí necesita mirar adentro usa
:func:`repetibles_de` o :func:`todos_los_campos`, y la lista de claves que puede tener
una respuesta es :func:`claves_de_respuesta`.
"""

#: Tope técnico de filas de un loop (RN-L5). No se configura: protege, no limita.
MAXIMO_FILAS = 50
#: El nombre de cada fila de un loop si quien diseñó no puso otro («Fila 2»).
ETIQUETA_FILA_DEFECTO = "Fila"


def nombre_de_fila(grupo):
    """«Integrante»: cómo llamó quien diseñó a cada fila del loop, o «Fila»."""
    return ((grupo or {}).get("repetible") or {}).get("etiqueta_fila") or ETIQUETA_FILA_DEFECTO


def etiqueta_de_fila(grupo, numero):
    """«Integrante 2»: el nombre de la fila del loop de la foto y su número (1, 2…)."""
    return f"{nombre_de_fila(grupo)} {numero}"


def recorrer(items):
    """Recorre la foto en orden de pantalla: ``(item, grupo)`` para cada grupo
    (``grupo=None``), campo y texto."""
    for grupo in items or []:
        yield grupo, None
        for hijo in grupo.get("items") or []:
            yield hijo, grupo


def es_repetible(grupo):
    """¿El grupo de la foto es un loop?"""
    return isinstance((grupo or {}).get("repetible"), dict)


def campos_de(definicion):
    """Los campos de la foto que tienen **una** respuesta, en orden: todos menos los de
    un grupo repetible (ver el docstring del módulo)."""
    return [
        item
        for item, grupo in recorrer((definicion or {}).get("items"))
        if grupo is not None and not es_repetible(grupo) and _es_campo(item)
    ]


def repetibles_de(definicion):
    """Los loops de la foto, en orden: ``[(grupo, [campos])]``."""
    return [
        (grupo, [item for item in grupo.get("items") or [] if _es_campo(item)])
        for grupo in (definicion or {}).get("items") or []
        if es_repetible(grupo)
    ]


def campos_de_loops(definicion):
    """Los campos que están dentro de un loop, en orden."""
    return [campo for _, campos in repetibles_de(definicion) for campo in campos]


def todos_los_campos(definicion):
    """Todos los campos de la foto, también los de los loops, en orden. Para lo que
    transforma la definición campo por campo (el tipo de un catálogo, una Localidad
    sin Provincia), no para leer respuestas."""
    return [item for item, grupo in recorrer((definicion or {}).get("items")) if grupo is not None and _es_campo(item)]


def claves_de_respuesta(definicion):
    """Las claves que puede tener una respuesta a esta foto: la de cada campo suelto y
    la de cada loop (que guarda la lista de filas)."""
    return {campo["clave"] for campo in campos_de(definicion)} | {
        grupo["clave"] for grupo, _ in repetibles_de(definicion)
    }


def _es_campo(item):
    return item.get("tipo_item") == "campo" or (
        item.get("tipo") not in ("grupo", "texto") and "clave" in item and "tipo" in item
    )


def planos_de(definicion):
    """Lo que necesita el motor de condiciones: ``clave, tipo, padre, condicion``
    en orden."""
    planos = []
    for item, grupo in recorrer((definicion or {}).get("items")):
        if grupo is None:
            plano = {"clave": item["clave"], "tipo": "grupo", "padre": None, "condicion": item.get("condicion")}
            if es_repetible(item):
                plano["repetible"] = True
            planos.append(plano)
        elif item.get("tipo") == "texto" and not _es_campo(item):
            planos.append(
                {"clave": item["clave"], "tipo": "texto", "padre": grupo["clave"], "condicion": item.get("condicion")}
            )
        else:
            planos.append(
                {"clave": item["clave"], "tipo": "campo", "padre": grupo["clave"], "condicion": item.get("condicion")}
            )
    return planos
