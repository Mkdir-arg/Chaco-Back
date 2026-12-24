"""Motor de condiciones del formulario (Cambio 58, RN-6 y RN-7).

Una condición se cuelga de un campo o de un grupo del diseño y decide si **se
muestra**. Es el único efecto (D11): oculto ⇒ no se exige aunque sea
obligatorio y lo respondido se descarta al enviar. Se evalúa en el navegador
mientras la persona completa y **otra vez acá, en el servidor**, que es la
autoridad. ``static/custom/js/nodo-condiciones.js`` es el espejo en JS: misma
semántica, mismos nombres de operador.

Forma de una condición::

    {"modo": "todas" | "alguna",
     "reglas": [{"fuente": "<clave del ítem>", "op": "<operador>", "valor": ...}, ...]}

La fuente es siempre otro ítem **anterior** del mismo formulario (RN-6); una
fuente vacía no cumple ningún operador salvo ``vacio`` / ``no_adjuntado``; un
ítem que quedó oculto por su propia condición cuenta como vacío para lo que
depende de él. Sin anidamiento.

**Grupo repetible** (#1493, épica #1491). Un grupo con ``repetible`` es un loop: su
respuesta es una lista de filas (``[{"_fila": uuid, <clave>: valor, …}]``) y sus hijos
se evalúan **fila por fila** (RN-L6): la fuente de una condición de adentro es un campo
anterior de la misma fila o un ítem anterior de afuera; una fila nunca mira a otra.
Desde afuera (RN-L7) un ítem posterior mira el loop de dos formas:

* una regla sobre un campo del loop con el cuantificador ``"filas": "alguna" |
  "ninguna" | "todas"`` —con 0 filas: falso, verdadero, falso—;
* una regla cuya fuente es el loop mismo, con un operador numérico sobre la
  **cantidad de filas** (``{"fuente": "g-familia", "op": "ge", "valor": 3}``).

Siempre cuentan las filas efectivas: las de un loop visible, sin lo oculto por fila.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import Any

from core.edad import edad_en_anios
from core.edad import fecha_o_none as _fecha
from programas.models import TipoCampo

#: Lo que respondió una persona en un ítem: llega de un JSON, así que es cualquier cosa.
Respuesta = Any
#: Un ítem del diseño, un dict con ``clave``, ``tipo``, ``padre`` y ``condicion``.
Item = Mapping[str, Any]

MODO_TODAS = "todas"
MODO_ALGUNA = "alguna"
MODOS = (MODO_TODAS, MODO_ALGUNA)

# Operadores por tipo de campo fuente (RN-7). ``vacio``/``completo`` valen para
# todo lo que recolecta un valor; los archivos tienen los suyos.
_COMUNES = {"vacio", "completo"}
OPERADORES_POR_TIPO = {
    TipoCampo.STRING: _COMUNES,
    TipoCampo.INT: _COMUNES | {"eq", "ne", "lt", "gt", "le", "ge"},
    TipoCampo.SELECTOR: _COMUNES | {"es", "no_es", "es_alguno"},
    TipoCampo.SELECTOR_MULTIPLE: _COMUNES | {"incluye", "no_incluye", "incluye_alguno"},
    TipoCampo.DATE: _COMUNES | {"edad_menor", "edad_mayor", "edad_igual", "edad_entre", "anterior", "posterior"},
    TipoCampo.ARCHIVO: {"adjuntado", "no_adjuntado"},
    # La firma se evalúa como un archivo: está o no está (Cambio 480).
    TipoCampo.FIRMA: {"adjuntado", "no_adjuntado"},
}

# Lo que el editor **no ofrece** aunque el motor lo acepte (#341: para una fecha,
# edad y antes/después). No se saca de ``OPERADORES_POR_TIPO``: los diseños y los
# grupos del catálogo que ya usan «vacío/completo» sobre una fecha quedarían
# incoherentes y `validar_coherencia` les rechazaría cualquier edición. El editor
# los vuelve a mostrar solo en la regla guardada que ya los usa.
OPERADORES_NO_OFRECIDOS = {
    TipoCampo.DATE: _COMUNES,
}

# Etiquetas para el editor de condiciones (misma clave que el operador).
ETIQUETAS_OPERADOR = {
    "vacio": "está vacío",
    "completo": "está completo",
    "eq": "es igual a",
    "ne": "es distinto de",
    "lt": "es menor a",
    "gt": "es mayor a",
    "le": "es menor o igual a",
    "ge": "es mayor o igual a",
    "es": "es",
    "no_es": "no es",
    "es_alguno": "es alguno de",
    "incluye": "incluye",
    "no_incluye": "no incluye",
    "incluye_alguno": "incluye alguno de",
    "edad_menor": "edad en años · menor a",
    "edad_mayor": "edad en años · mayor a",
    "edad_igual": "edad en años · igual a",
    "edad_entre": "edad en años · entre",
    "anterior": "es anterior a",
    "posterior": "es posterior a",
    "adjuntado": "fue adjuntado",
    "no_adjuntado": "no fue adjuntado",
}

# Los que no necesitan valor.
SIN_VALOR = {"vacio", "completo", "adjuntado", "no_adjuntado"}
# Los que esperan una lista de valores.
CON_LISTA = {"es_alguno", "incluye_alguno", "edad_entre"}

# Grupo repetible (RN-L7): cómo una regla de afuera mira un campo que está en un loop.
CUANTIFICADORES = ("alguna", "ninguna", "todas")
ETIQUETAS_CUANTIFICADOR = {
    "alguna": "en alguna fila",
    "ninguna": "en ninguna fila",
    "todas": "en todas las filas",
}
# Los operadores que valen con el loop como fuente: comparan la cantidad de filas.
OPERADORES_CANTIDAD_FILAS = {"eq", "ne", "lt", "gt", "le", "ge"}

#: Cómo se sale de un rechazo: el motivo aparece también al tocar el grupo, no solo al editar la condición.
CAMBIAR_CONDICION = "Cambiá o quitá primero esa condición."


class Loops:
    """Dónde están los loops de un diseño: qué grupos son repetibles y de qué loop es
    cada campo. Lo arma :func:`loops_de` desde la lista plana; sin loops es vacío y
    el motor se comporta exactamente como antes."""

    __slots__ = ("grupos", "grupo_de")

    def __init__(self, grupos: set[str] | None = None, grupo_de: dict[str, str] | None = None):
        self.grupos = grupos or set()
        self.grupo_de = grupo_de or {}

    def __bool__(self) -> bool:
        return bool(self.grupos)


def loops_de(items: Iterable[Item]) -> Loops:
    """Los loops de una lista plana (``clave, tipo, padre, repetible``)."""
    grupos = {item["clave"] for item in items if item.get("tipo") == "grupo" and item.get("repetible")}
    grupo_de = {item["clave"]: item["padre"] for item in items if item.get("padre") in grupos}
    return Loops(grupos, grupo_de)


def filas_de(valor: Respuesta) -> list[dict[str, Respuesta]]:
    """Las filas de la respuesta de un loop: solo los objetos, en orden. Cualquier otra
    cosa (un valor suelto, ``None``) es «sin filas»."""
    if not isinstance(valor, list):
        return []
    return [fila for fila in valor if isinstance(fila, dict)]


# ── Utilidades de valor ──────────────────────────────────────────────────────


def esta_vacio(valor: Respuesta) -> bool:
    if valor is None:
        return True
    if isinstance(valor, str):
        return not valor.strip()
    if isinstance(valor, (list, tuple, set, dict)):
        return len(valor) == 0
    return False


def _numero(valor: Respuesta) -> int | float | None:
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return valor
    try:
        texto = str(valor).strip().replace(",", ".")
        return float(texto) if "." in texto else int(texto)
    except (TypeError, ValueError):
        return None


def _lista(valor: Respuesta) -> list[str]:
    if valor is None:
        return []
    if isinstance(valor, (list, tuple, set)):
        return [str(v) for v in valor]
    return [str(valor)]


# ── Evaluación ───────────────────────────────────────────────────────────────


def evaluar_regla(regla: Mapping[str, Any], valor: Respuesta, hoy: date | None = None) -> bool:
    """¿Se cumple ``regla`` para ``valor`` (lo respondido en la fuente)?"""
    op = regla.get("op")
    esperado = regla.get("valor")
    vacio = esta_vacio(valor)

    if op == "vacio":
        return vacio
    if op == "no_adjuntado":
        return vacio
    if vacio:
        # Fuente vacía: no cumple nada más (RN-6).
        return False
    if op in ("completo", "adjuntado"):
        return True

    if op == "es":
        return str(valor) == str(esperado)
    if op == "no_es":
        return str(valor) != str(esperado)
    if op == "es_alguno":
        return str(valor) in _lista(esperado)
    if op == "incluye":
        return str(esperado) in _lista(valor)
    if op == "no_incluye":
        return str(esperado) not in _lista(valor)
    if op == "incluye_alguno":
        return bool(set(_lista(valor)) & set(_lista(esperado)))

    if op in ("eq", "ne", "lt", "gt", "le", "ge"):
        a, b = _numero(valor), _numero(esperado)
        if a is None or b is None:
            return False
        return {"eq": a == b, "ne": a != b, "lt": a < b, "gt": a > b, "le": a <= b, "ge": a >= b}[op]

    if op in ("edad_menor", "edad_mayor", "edad_igual"):
        edad, limite = edad_en_anios(valor, hoy), _numero(esperado)
        if edad is None or limite is None:
            return False
        return {"edad_menor": edad < limite, "edad_mayor": edad > limite, "edad_igual": edad == limite}[op]
    if op == "edad_entre":
        edad = edad_en_anios(valor, hoy)
        rango = [_numero(v) for v in _lista(esperado)]
        if edad is None or len(rango) != 2 or None in rango:
            return False
        desde, hasta = sorted(limite_del_rango for limite_del_rango in rango if limite_del_rango is not None)
        return desde <= edad <= hasta
    if op in ("anterior", "posterior"):
        fecha, tope = _fecha(valor), _fecha(esperado)
        if fecha is None or tope is None:
            return False
        return fecha < tope if op == "anterior" else fecha > tope

    return False


def _evaluar_regla_en(
    regla: Mapping[str, Any], respuestas: Mapping[str, Respuesta], hoy: date | None, loops: Loops | None
) -> bool:
    """Una regla contra las respuestas, resolviendo si su fuente es un loop o un campo
    de un loop mirado desde afuera (RN-L7). Sin ``loops`` es ``evaluar_regla`` de siempre."""
    fuente = str(regla.get("fuente") or "")
    if loops:
        if fuente in loops.grupos:
            if regla.get("op") not in OPERADORES_CANTIDAD_FILAS:
                return False
            return evaluar_regla(regla, len(filas_de(respuestas.get(fuente))), hoy)
        cuantificador = regla.get("filas")
        grupo = loops.grupo_de.get(fuente)
        if grupo is not None and cuantificador in CUANTIFICADORES:
            resultados = [evaluar_regla(regla, fila.get(fuente), hoy) for fila in filas_de(respuestas.get(grupo))]
            if cuantificador == "alguna":
                return any(resultados)
            if cuantificador == "ninguna":
                return not any(resultados)
            return bool(resultados) and all(resultados)
    return evaluar_regla(regla, respuestas.get(fuente), hoy)


def evaluar(
    condicion: Mapping[str, Any] | None,
    respuestas: Mapping[str, Respuesta],
    hoy: date | None = None,
    loops: Loops | None = None,
) -> bool:
    """¿El ítem con ``condicion`` se muestra, dadas las ``respuestas`` visibles?
    Sin condición (o sin reglas) siempre se muestra."""
    if not condicion:
        return True
    reglas = condicion.get("reglas") or []
    if not reglas:
        return True
    modo = condicion.get("modo") or MODO_TODAS
    resultados = (_evaluar_regla_en(regla, respuestas, hoy, loops) for regla in reglas)
    return all(resultados) if modo == MODO_TODAS else any(resultados)


def aplicar_filas(
    hijos: Sequence[Item],
    filas: Respuesta,
    contexto: Mapping[str, Respuesta],
    hoy: date | None = None,
    loops: Loops | None = None,
) -> list[dict[str, Respuesta]]:
    """Las filas efectivas de un loop visible (RN-L6): cada fila se evalúa sola, con
    ``contexto`` (lo efectivo de afuera, anterior al loop) más lo ya decidido en esa
    misma fila. Lo oculto en una fila sale de esa fila y cuenta como vacío para lo que
    depende de él adentro de la fila. ``_fila`` se conserva siempre."""
    return [evaluar_fila(hijos, fila, contexto, hoy, loops)[0] for fila in filas_de(filas)]


def evaluar_fila(
    hijos: Sequence[Item],
    fila: Mapping[str, Respuesta],
    contexto: Mapping[str, Respuesta],
    hoy: date | None = None,
    loops: Loops | None = None,
) -> tuple[dict[str, Respuesta], set[str]]:
    """``(efectiva, visibles)`` de **una** fila: lo que se guarda de ella y qué ítems del
    loop se le muestran. Quien valida necesita las dos cosas: un obligatorio vacío falta
    solo si estaba visible en esa fila."""
    efectiva: dict[str, Respuesta] = {}
    visibles: set[str] = set()
    if "_fila" in fila:
        efectiva["_fila"] = fila["_fila"]
    for hijo in hijos:
        clave = hijo["clave"]
        if evaluar(hijo.get("condicion"), {**contexto, **efectiva}, hoy, loops):
            visibles.add(clave)
            if clave in fila and hijo.get("tipo") != "texto":
                efectiva[clave] = fila[clave]
    return efectiva, visibles


def aplicar(
    items: Iterable[Item], respuestas: Mapping[str, Respuesta], hoy: date | None = None
) -> tuple[set[str], set[str], dict[str, Respuesta]]:
    """Recorre los ítems del diseño en orden y decide qué se muestra.

    ``items``: lista ordenada de dicts con ``clave``, ``tipo`` (``grupo`` |
    ``campo`` | ``texto``), ``padre`` (clave del grupo o ``None``) y
    ``condicion``. ``respuestas``: ``{clave: valor}`` tal como llegaron.

    Devuelve ``(visibles, ocultos, respuestas_efectivas)``: los conjuntos de
    claves y las respuestas **sin** las de los ítems ocultos (lo que se guarda).
    Un ítem oculto cuenta como vacío para los que dependen de él; un hijo de
    un grupo oculto está oculto.
    """
    items = list(items)
    loops = loops_de(items)
    visibles: set[str] = set()
    ocultos: set[str] = set()
    efectivas: dict[str, Respuesta] = {}
    for item in items:
        clave = item["clave"]
        padre = item.get("padre")
        if padre is not None and padre in ocultos:
            ocultos.add(clave)
            continue
        if padre in loops.grupos:
            # Hijo de un loop visible: la columna existe; qué se muestra en cada fila lo
            # decidió `aplicar_filas` al pasar por el grupo.
            visibles.add(clave)
            continue
        if evaluar(item.get("condicion"), efectivas, hoy, loops):
            visibles.add(clave)
            if clave in loops.grupos:
                if clave in respuestas:
                    hijos = [hijo for hijo in items if hijo.get("padre") == clave]
                    efectivas[clave] = aplicar_filas(hijos, respuestas[clave], efectivas, hoy, loops)
            elif clave in respuestas and item.get("tipo") != "grupo":
                efectivas[clave] = respuestas[clave]
        else:
            ocultos.add(clave)
    return visibles, ocultos, efectivas


# ── Coherencia del diseño ────────────────────────────────────────────────────


def validar_condicion(condicion: Mapping[str, Any] | None, item: Item, anteriores: Mapping[str, Item]) -> list[str]:
    """Errores (lista de strings) de la condición de ``item`` dado el mapa de
    ítems ``anteriores`` (``clave → dict`` con ``tipo`` y ``tipo_campo``) que
    están antes en el orden. Vacío = coherente."""
    errores: list[str] = []
    if not condicion:
        return errores
    modo = condicion.get("modo") or MODO_TODAS
    if modo not in MODOS:
        errores.append(f"Modo desconocido: {modo!r}.")
    reglas = condicion.get("reglas")
    if not isinstance(reglas, list):
        return errores + ["La condición no tiene reglas."]
    for numero, regla in enumerate(reglas, start=1):
        if not isinstance(regla, dict):
            errores.append(f"Regla {numero}: tiene un formato inválido.")
            continue
        fuente = regla.get("fuente")
        if not isinstance(fuente, str) or not isinstance(regla.get("op"), str):
            errores.append(f"Regla {numero}: la fuente y el operador tienen que ser textos.")
            continue
        if fuente == item.get("clave"):
            errores.append(f"Regla {numero}: un ítem no puede depender de sí mismo.")
            continue
        origen = anteriores.get(fuente)
        if origen is None:
            errores.append(f"Regla {numero}: la fuente «{fuente}» no existe o está después de este ítem.")
            continue
        problema_loop = _problema_de_loop(regla, item, fuente, origen, anteriores)
        if problema_loop is not None:
            errores.append(f"Regla {numero}: {problema_loop}")
            continue
        if _es_loop(origen):
            continue  # cantidad de filas: ya validada por `_problema_de_loop`
        if origen.get("tipo") == "grupo":
            errores.append(
                f"Regla {numero}: depende de cuántas filas tiene «{fuente}», que no es un grupo repetible. {CAMBIAR_CONDICION}"
            )
            continue
        if origen.get("tipo") != "campo":
            errores.append(f"Regla {numero}: la fuente «{fuente}» no es un campo.")
            continue
        op = regla.get("op")
        tipo_campo = origen.get("tipo_campo")
        permitidos = OPERADORES_POR_TIPO.get(tipo_campo, set()) if tipo_campo else set()
        if op not in permitidos:
            errores.append(f"Regla {numero}: el operador «{op}» no aplica a un campo {origen.get('tipo_campo')}.")
            continue
        if op not in SIN_VALOR and esta_vacio(regla.get("valor")):
            errores.append(f"Regla {numero}: el operador «{ETIQUETAS_OPERADOR.get(op, op)}» necesita un valor.")
        if op in CON_LISTA and not isinstance(regla.get("valor"), (list, tuple)):
            errores.append(f"Regla {numero}: «{ETIQUETAS_OPERADOR.get(op, op)}» espera una lista de valores.")
    return errores


def validar_coherencia(items: Iterable[Item]) -> dict[str, list[str]]:
    """Valida todas las condiciones de un diseño en orden. Devuelve
    ``{clave: [errores]}`` solo para los ítems con problemas. Como la fuente
    tiene que estar antes, un ciclo es imposible por construcción."""
    errores: dict[str, list[str]] = {}
    anteriores: dict[str, Item] = {}
    for item in items:
        problemas = validar_condicion(item.get("condicion"), item, anteriores)
        if problemas:
            errores[item["clave"]] = problemas
        anteriores[item["clave"]] = {
            "tipo": item.get("tipo"),
            "tipo_campo": item.get("tipo_campo"),
            "padre": item.get("padre"),
            "repetible": bool(item.get("repetible")),
        }
    return errores


def _es_loop(item: Item) -> bool:
    return item.get("tipo") == "grupo" and bool(item.get("repetible"))


def _loop_de(padre: Any, anteriores: Mapping[str, Item]) -> str | None:
    """La clave del loop ``padre``, o ``None`` si no es un loop (o no hay padre)."""
    if isinstance(padre, str) and _es_loop(anteriores.get(padre) or {}):
        return padre
    return None


def _problema_de_loop(
    regla: Mapping[str, Any], item: Item, fuente: str, origen: Item, anteriores: Mapping[str, Item]
) -> str | None:
    """Lo que está mal en cómo la regla cruza un loop (RN-L6, RN-L7), o ``None``."""
    cuantificador = regla.get("filas")
    if cuantificador is not None and cuantificador not in CUANTIFICADORES:
        return f"«{cuantificador}» no es alguna, ninguna ni todas las filas."
    loop_del_item = _loop_de(item.get("padre"), anteriores)
    loop_de_la_fuente = _loop_de(origen.get("padre"), anteriores)
    if _es_loop(origen):
        # Cantidad de filas del loop (RN-L7): un número contra un número.
        if fuente == loop_del_item:
            return "una fila no puede depender de la cantidad de filas de su propio grupo."
        if cuantificador is not None:
            return "la cantidad de filas no lleva «alguna / ninguna / todas»."
        if regla.get("op") not in OPERADORES_CANTIDAD_FILAS:
            return "sobre la cantidad de filas solo se compara con un número."
        if _numero(regla.get("valor")) is None:
            return "la cantidad de filas se compara con un número."
        return None
    if loop_de_la_fuente is None:
        if cuantificador is not None:
            return (
                f"mira las filas de «{fuente}» ({ETIQUETAS_CUANTIFICADOR[cuantificador]}), "
                f"que no está en un grupo repetible. {CAMBIAR_CONDICION}"
            )
        return None
    if loop_de_la_fuente == loop_del_item:
        if cuantificador is not None:
            return f"adentro de la fila se mira el valor de «{fuente}» en esa misma fila, no en varias. {CAMBIAR_CONDICION}"
        return None
    if cuantificador is None:
        return (
            f"depende de «{fuente}», que está en un grupo repetible: "
            "elegí si se cumple en alguna, en ninguna o en todas las filas."
        )
    return None


def fuentes_fuera_del_canal(items_del_canal: Sequence[Item], etiqueta_canal: str) -> dict[str, list[str]]:
    """``{clave: [errores]}`` de las condiciones cuya fuente no se pide en el canal (BEC-04).

    ``items_del_canal`` es la lista plana **ya filtrada** por ese canal: lo que la
    persona va a ver ahí. Tiene que venir de ``diseno.items_planos(items, canal)``,
    que además de mirar el canal de cada ítem arrastra la exclusión del padre —un
    campo de canal «ambos» colgado de un grupo que solo se pide en la app no se
    sirve en el link, porque el grupo no viaja—. Filtrar solo por el canal propio
    del ítem dejaría en pie justo la condición imposible que esto busca.

    Una regla que apunta a un campo que no entra en el canal
    no se cumple nunca —la fuente llega vacía y ``evaluar_regla`` devuelve ``False``—,
    así que el ítem queda oculto para siempre y el servidor tampoco lo exige: un
    grupo obligatorio de canal «ambos» desaparecía del link público sin un solo
    error, y nadie se enteraba de que faltaba responderlo.

    Es un chequeo aparte de :func:`validar_coherencia` porque la incoherencia no
    está en el diseño mirado entero —ahí la fuente existe y está antes—, sino en
    cada canal servido por separado.
    """
    presentes = {item["clave"] for item in items_del_canal}
    errores: dict[str, list[str]] = {}
    for item in items_del_canal:
        reglas = (item.get("condicion") or {}).get("reglas") or []
        for numero, regla in enumerate(reglas, start=1):
            if not isinstance(regla, dict):
                continue
            fuente = regla.get("fuente")
            if fuente not in presentes:
                errores.setdefault(item["clave"], []).append(
                    f"Regla {numero}: la fuente «{fuente}» no se pide en {etiqueta_canal}, "
                    f"así que este ítem nunca se mostraría ahí."
                )
    return errores


def fuentes_disponibles(items: Iterable[Item], clave_item: str) -> list[Item]:
    """Los campos que pueden ser fuente de una condición de ``clave_item``: los
    campos anteriores en el orden (RN-6). Para el editor."""
    fuentes: list[Item] = []
    for item in items:
        if item["clave"] == clave_item:
            break
        if item.get("tipo") == "campo":
            fuentes.append(item)
    return fuentes
