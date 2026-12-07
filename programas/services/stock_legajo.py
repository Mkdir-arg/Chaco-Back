"""«Entregas de insumos» en el legajo del ciudadano (Cambio 629, issue #1440): qué ve cada usuario de lo que una persona
recibió del stock, ya resuelto en texto para el template.

Privacidad (RNF-010-07, RN-010-10 y las decisiones del PM del 07/12/2026):

* Quien mira nombra la institución, el edificio y la observación de las entregas hechas en un par (institución,
  edificio) dentro de su alcance de ``stock.ver`` (:func:`pares_en_alcance`: Equipo, o ``dispositivo.ver_todos``).
* Las de fuera de su alcance dicen «Otra institución», sin lugar ni observación.
* Una entrega en una institución de **ubicación reservada** se muestra (fecha, insumos, cantidades) pero el lugar dice
  «Ubicación reservada» aunque el usuario tenga alcance, y no lleva observación (es texto libre y podría nombrar el
  lugar). Fuera de alcance dice «Otra institución»: el rótulo de reservada tampoco se le regala a quien no la ve.

El selector (``selectors.stock``) lee sin decidir; la decisión vive acá y el template solo imprime.
"""

from django.core.paginator import Page, Paginator

from programas.selectors import stock as selectores
from programas.selectors.kits import fecha_hora
from programas.services.dispositivos import (
    CAP_STOCK_AJUSTAR,
    CAP_STOCK_ENTREGAR,
    CAP_STOCK_INGRESAR,
    CAP_STOCK_VER,
    pares_en_alcance,
    puede_en_programa_dispositivos,
)

OTRA_INSTITUCION = selectores.OTRA_INSTITUCION
UBICACION_RESERVADA = "Ubicación reservada"

#: Quien tiene alguna de estas capacidades en Dispositivos ve la solapa (además de poder abrir el legajo).
CAPACIDADES_DE_STOCK = (CAP_STOCK_VER, CAP_STOCK_ENTREGAR, CAP_STOCK_INGRESAR, CAP_STOCK_AJUSTAR)


def ve_entregas_de_insumos(user):
    """¿La solapa «Entregas de insumos» es para ``user``? Tiene alguna capacidad de stock (el legajo ya exige
    ``ciudadano.ver``). Qué nombra adentro lo decide el alcance, fila por fila (:func:`entregas_del_legajo`)."""

    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return any(puede_en_programa_dispositivos(user, capacidad) for capacidad in CAPACIDADES_DE_STOCK)


def _linea(linea):
    unidad = f" ({linea['unidad']})" if linea["unidad"] else ""
    return f"{linea['cantidad']} {linea['nombre']}{unidad}"


def entregas_del_legajo(user, ciudadano, numero_de_pagina=None):
    """Una página de las entregas de insumos de ``ciudadano``, de la más nueva a la más vieja.

    Devuelve un ``Page`` de Django (para el pie de paginación) cuyos elementos son
    ``{"fecha", "lugar", "observacion", "reservada", "lineas": ["2 Frazada (unidad)"]}``. Cantidad de consultas fija:
    el conteo, la página, los insumos de las operaciones de la página y los pares en alcance (estas dos últimas solo si
    la página trae algo), sin importar cuántas entregas ni cuántos insumos haya. Quien llama exige antes
    :func:`ve_entregas_de_insumos`.
    """

    paginador = Paginator(selectores.entregas_de_persona(ciudadano), selectores.ENTREGAS_DEL_LEGAJO_POR_PAGINA)
    pagina = paginador.get_page(numero_de_pagina)
    operaciones = list(pagina.object_list)
    if not operaciones:
        return Page([], pagina.number, paginador)
    lineas = selectores.lineas_de_entregas([operacion["id"] for operacion in operaciones])
    en_alcance = set(
        pares_en_alcance(user, CAP_STOCK_VER)
        .filter(
            dispositivo_id__in={operacion["dispositivo_id"] for operacion in operaciones},
            edificio_id__in={operacion["edificio_id"] for operacion in operaciones},
        )
        .values_list("dispositivo_id", "edificio_id")
    )
    filas = []
    for operacion in operaciones:
        visible = (operacion["dispositivo_id"], operacion["edificio_id"]) in en_alcance
        reservada = visible and bool(operacion["dispositivo__tipo__ubicacion_reservada"])
        if reservada:
            lugar, observacion = UBICACION_RESERVADA, ""
        elif visible:
            lugar = f"{operacion['dispositivo__nombre']} · {operacion['edificio__nombre']}"
            observacion = operacion["observacion"]
        else:
            lugar, observacion = OTRA_INSTITUCION, ""
        filas.append(
            {
                "fecha": fecha_hora(operacion["creado_en"]),
                "lugar": lugar,
                "observacion": observacion,
                "reservada": reservada,
                "lineas": [_linea(linea) for linea in lineas[operacion["id"]]],
            }
        )
    return Page(filas, pagina.number, paginador)
