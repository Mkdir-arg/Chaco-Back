"""Respuestas por ítem del diseño y foto de la definición (Cambio 58, fase 4:
tasks #345, #346 y #347).

Un caso guarda **lo que respondió por clave de ítem** (``pg-<pk>``, ``rn-<pk>``,
``cp-…``) y la **foto** de la definición que tenía delante (``{version, canal,
items}``, la misma estructura anidada de ``definicion_formulario``). La revisión
lee la foto, así un caso viejo nunca se reinterpreta con un diseño posterior
(D3).

Puente con lo anterior: la app de campo sigue mandando ``data`` (por pk, bajo
``globales`` / ``requisitos``) y las columnas fijas (celular, correo,
apoderado). ``respuestas_desde_legacy`` las traduce a respuestas por clave al
ingresar, y ``legacy_desde_respuestas`` hace el camino inverso para seguir
escribiendo ``data`` y las columnas fijas mientras haya lectores que las usen.
"""

from __future__ import annotations

import hashlib
import json

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from core.utils_fechas import fecha_local
from programas.models import OrigenRequisito, TipoCampo
from programas.services import condiciones
from programas.services.foto_campos import (  # noqa: F401  (campos_de se reexporta)
    ETIQUETA_FILA_DEFECTO,
    _es_campo,
    campos_de,
    es_repetible,
    etiqueta_de_fila,
    recorrer,
)

# Columna fija del caso ↔ (origen, vínculo) del campo protegido del catálogo.
COLUMNAS_FIJAS = {
    "celular": (OrigenRequisito.LEGAJO, "telefono"),
    "email_contacto": (OrigenRequisito.LEGAJO, "email"),
    "apoderado_nombre": (OrigenRequisito.PERSONA_VINCULADA, "nombre"),
    "apoderado_apellido": (OrigenRequisito.PERSONA_VINCULADA, "apellido"),
    "apoderado_dni": (OrigenRequisito.PERSONA_VINCULADA, "dni"),
    "apoderado_genero": (OrigenRequisito.PERSONA_VINCULADA, "genero"),
    "apoderado_fecha_nacimiento": (OrigenRequisito.PERSONA_VINCULADA, "fecha_nacimiento"),
}
# Identidad del titular ↔ clave en ``datos_identificacion`` / campo del legajo.
IDENTIDAD = {
    "nombre": "nombre",
    "apellido": "apellido",
    "dni": "dni",
    "fecha_nacimiento": "fecha_nacimiento",
    "genero": "sexo",
}


# ── Foto ─────────────────────────────────────────────────────────────────────


def foto_definicion(relevamiento, definicion=None):
    """La foto que guarda el caso: versión, canal, ítems anidados y destinos SIIS.

    **Nunca** lleva ``catalogos`` (Cambio 418): el catálogo geográfico son ~150 KB
    y la foto se paga por cada caso. Se arma con las cuatro claves de abajo, así
    que aunque ``definicion`` lo traiga no pasa; y cuando la definición se pide
    acá, se pide sin él."""
    from programas.services.becas import definicion_formulario

    definicion = definicion or definicion_formulario(relevamiento, con_catalogos=False)
    items = definicion.get("items") or []
    return {
        "version": definicion.get("version", 1),
        "canal": definicion.get("canal"),
        "items": items,
        "destinos_siis": destinos_siis_de({"items": items}),
    }


def destinos_siis_de(definicion):
    """Qué campo de la foto alimenta cada destino del alta en SIIS (G1-08).

    Una lista de ``{clave, id, destino, alcance, orden}``, una entrada por campo
    marcado. **La clave existe aunque la lista esté vacía**: su presencia es lo
    que distingue una foto nueva —que dice por sí sola cómo se mapea el caso— de
    una vieja, que hay que interpretar con el catálogo de hoy.

    Se guardan los hechos (de qué nivel es el campo y en qué orden está), no la
    precedencia ya resuelta: así una corrección de la regla —G1-10 fue una—
    alcanza también a los casos viejos, que es lo que no pasaría si la foto
    guardara el resultado.
    """
    destinos = []
    for campo in campos_de(definicion):
        destino = campo.get("destino_siis") or ""
        if not destino:
            continue
        destinos.append(
            {
                "clave": campo.get("clave"),
                "id": campo.get("id"),
                "destino": destino,
                "alcance": campo.get("alcance") or "",
                "orden": campo.get("orden") or 0,
            }
        )
    return destinos


def huella_definicion(foto):
    """Resumen corto y estable de una foto (versión, canal e ítems). El paso 2
    del link lo guarda en la sesión al mostrar el formulario y lo compara al
    recibir el envío: si el diseño o el catálogo cambiaron en el medio, lo que
    la persona tiene delante ya no es lo que se le va a validar."""
    plano = json.dumps(foto or {}, sort_keys=True, default=str, ensure_ascii=True)
    return hashlib.sha256(plano.encode("utf-8")).hexdigest()[:16]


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


def aplicar(definicion, respuestas, hoy=None):
    """``(visibles, ocultos, efectivas)`` sobre la foto: qué se muestra y qué se
    guarda dadas las respuestas (RN-6). El servidor es la autoridad."""
    return condiciones.aplicar(planos_de(definicion), respuestas or {}, hoy)


def fecha_de_referencia(formulario):
    """La fecha con la que se vuelven a evaluar las condiciones de un caso (BEC-03).

    No es «hoy»: es **el día en que la persona respondió**, en hora local. El
    Cambio 58 (D3) guardó la foto de la definición justamente para que un caso
    viejo no se reinterprete con el diseño de después; la fecha de referencia es
    la otra mitad de esa misma idea. Sin ella, un grupo condicionado a «edad
    menor a 18» se evaluaba con la fecha de **hoy**: quien se inscribió con 17 y
    cumplió 18 al mes siguiente aparecía en la revisión con «No se pidió» y «—»
    en todo el bloque, escondiendo respuestas que sí había dado.

    ``capturado_en`` es el momento de la captura en campo (la app lo manda al
    sincronizar); si no está —link público, casos anteriores— vale ``creado``.
    """
    return fecha_local(formulario.capturado_en or formulario.creado) or timezone.localdate()


def clave_por_vinculo(definicion):
    """``{(origen, vinculo): clave}`` de los campos vinculados de la foto."""
    mapa = {}
    for campo in campos_de(definicion):
        origen = campo.get("origen") or OrigenRequisito.PREGUNTA
        if origen != OrigenRequisito.PREGUNTA and campo.get("vinculo"):
            mapa[(origen, campo["vinculo"])] = campo["clave"]
    return mapa


# ── Puente con el contrato anterior ──────────────────────────────────────────


def respuestas_desde_legacy(data, fijos, identidad, definicion):
    """Traduce el contrato anterior a respuestas por clave.

    ``data``: ``{"globales": {pk: v}, "requisitos": {pk: v}}``; ``fijos``: dict
    con las columnas fijas del caso (celular, apoderado_*…); ``identidad``:
    dni, sexo, nombre, apellido, fecha_nacimiento del titular. Solo entran las
    claves que existen en la foto: lo que la app mande de más se ignora.
    """
    data = data or {}
    respuestas = {}
    por_pk = {}
    for campo in campos_de(definicion):
        if campo.get("id") is not None and campo.get("origen", OrigenRequisito.PREGUNTA) == OrigenRequisito.PREGUNTA:
            por_pk[(campo["clave"][:2], str(campo["id"]))] = campo["clave"]
    for prefijo, bolsa in (("pg", data.get("globales") or {}), ("rn", data.get("requisitos") or {})):
        for pk, valor in bolsa.items():
            clave = por_pk.get((prefijo, str(pk)))
            if clave is not None and valor not in (None, "", []):
                respuestas[clave] = valor

    vinculos = clave_por_vinculo(definicion)
    for columna, vinculo in COLUMNAS_FIJAS.items():
        clave = vinculos.get(vinculo)
        valor = (fijos or {}).get(columna)
        if clave is not None and valor not in (None, ""):
            respuestas[clave] = valor.isoformat() if hasattr(valor, "isoformat") else valor
    for vinculo, clave_identidad in IDENTIDAD.items():
        clave = vinculos.get((OrigenRequisito.LEGAJO, vinculo))
        valor = (identidad or {}).get(clave_identidad)
        if clave is not None and valor not in (None, ""):
            respuestas[clave] = valor.isoformat() if hasattr(valor, "isoformat") else valor
    return respuestas


def legacy_desde_respuestas(respuestas, definicion):
    """``(data, fijos)`` para seguir escribiendo el contrato anterior: ``data``
    por pk bajo globales/requisitos (solo campos del catálogo; los propios no
    tienen lugar ahí) y las columnas fijas que la foto pida."""
    data = {"globales": {}, "requisitos": {}}
    fijos = {}
    respuestas = respuestas or {}
    for campo in campos_de(definicion):
        valor = respuestas.get(campo["clave"])
        if valor in (None, "", []):
            continue
        origen = campo.get("origen") or OrigenRequisito.PREGUNTA
        if origen == OrigenRequisito.PREGUNTA and campo.get("id") is not None:
            destino = "globales" if campo["clave"].startswith("pg-") else "requisitos"
            data[destino][str(campo["id"])] = valor
    vinculos = clave_por_vinculo(definicion)
    for columna, vinculo in COLUMNAS_FIJAS.items():
        clave = vinculos.get(vinculo)
        if clave is not None and respuestas.get(clave) not in (None, ""):
            fijos[columna] = respuestas[clave]
    return data, fijos


def identidad_desde_respuestas(respuestas, definicion):
    """Los datos del titular respondidos en los campos vinculados al legajo
    (nombre, apellido, dni, fecha_nacimiento, sexo), para ``datos_identificacion``."""
    vinculos = clave_por_vinculo(definicion)
    identidad = {}
    for vinculo, clave_identidad in IDENTIDAD.items():
        clave = vinculos.get((OrigenRequisito.LEGAJO, vinculo))
        if clave is not None and (respuestas or {}).get(clave) not in (None, ""):
            identidad[clave_identidad] = respuestas[clave]
    return identidad


# ── Puente para casos que entran por el contrato anterior ────────────────────


def _identidad_de(formulario):
    """dni, sexo, nombre, apellido y fecha de nacimiento del titular, del legajo
    si ya está vinculado o de ``datos_identificacion`` si todavía no."""
    identidad = dict(formulario.datos_identificacion or {})
    ciudadano = formulario.ciudadano if formulario.ciudadano_id else None
    if ciudadano is not None:
        identidad.update(
            {
                "dni": ciudadano.dni,
                "nombre": ciudadano.nombre,
                "apellido": ciudadano.apellido,
                "fecha_nacimiento": ciudadano.fecha_nacimiento.isoformat() if ciudadano.fecha_nacimiento else "",
                "sexo": ciudadano.genero or identidad.get("sexo", ""),
            }
        )
    return identidad


@transaction.atomic
def sincronizar_desde_legacy(formulario, relevamiento=None, definicion=None):
    """Un caso que entró (o se editó) por el contrato anterior —la app de campo,
    la edición de contacto/apoderado en revisión— actualiza sus respuestas por
    clave y, si no la tenía, guarda la foto de la definición vigente.

    Solo se reescriben las claves que el contrato anterior puede expresar (las
    del catálogo y las columnas fijas); lo demás (campos propios) se conserva.
    """
    if not formulario.definicion:
        formulario.definicion = definicion or foto_definicion(relevamiento or formulario.relevamiento)
    definicion = formulario.definicion
    fijos = {columna: getattr(formulario, columna) for columna in COLUMNAS_FIJAS}
    nuevas = respuestas_desde_legacy(formulario.data, fijos, _identidad_de(formulario), definicion)
    expresables = {campo["clave"] for campo in campos_de(definicion) if not campo["clave"].startswith("cp-")}
    respuestas = {clave: valor for clave, valor in (formulario.respuestas or {}).items() if clave not in expresables}
    respuestas.update(nuevas)
    formulario.respuestas = respuestas
    formulario.save(update_fields=["respuestas", "definicion", "modificado"])
    return respuestas


# ── Valores legibles ─────────────────────────────────────────────────────────

SEXO_LEGIBLE = {"F": "Femenino", "M": "Masculino"}


def legible(item, valor):
    """El valor como lo lee una persona: fechas en dd/mm/aaaa y el sexo con su
    nombre; lo demás tal cual. Una lista se devuelve como lista."""
    if valor in (None, "", []):
        return ""
    if isinstance(valor, dict):
        # Placeholder de la app vieja para un archivo aún no subido
        # ({"pendiente_upload": true}): no es un valor para mostrar.
        return ""
    if isinstance(valor, (list, tuple)):
        return list(valor)
    texto = str(valor)
    if item.get("tipo") == "DATE":
        try:
            fecha = parse_date(texto[:10])
        except ValueError:
            # ISO bien formada pero imposible («2000-02-30», guardada antes de G1-06 /
            # #624): no puede tumbar la planilla ni la revisión, queda tal cual.
            return texto
        return fecha.strftime("%d/%m/%Y") if fecha else texto
    if (item.get("vinculo") or "") == "genero" or item.get("opciones") == ["F", "M"]:
        return SEXO_LEGIBLE.get(texto.upper(), texto)
    return texto


# ── Lectura para la revisión ─────────────────────────────────────────────────

EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def respuestas_legibles(formulario, definicion=None, adjuntos=None):
    """La foto del caso con cada campo resuelto, en orden de pantalla:
    ``[{grupo, oculto, items: [fila]}]``. Cada fila de campo trae ``label``,
    ``valor``, ``es_multiple``, ``es_archivo``, ``adjunto``, ``es_imagen`` y
    ``oculto`` (por sus condiciones: no se muestra como vacío, se marca). Sin
    foto (caso anterior al Cambio 58) devuelve ``None`` y el lector cae al
    camino viejo por pk.

    Un grupo repetible (#1497) trae además ``loop``: ``{columnas, filas}``, una fila por
    fila respondida con ``etiqueta`` («Integrante 2») y ``celdas`` con la misma forma que
    un campo suelto, ``oculto`` incluido (lo oculto **en esa fila**). Los adjuntos de las
    celdas salen por ``(clave, fila)`` de la misma consulta que los del campo suelto."""
    from programas.services.filas import celdas

    definicion = definicion or formulario.definicion
    if not definicion:
        return None
    respuestas = formulario.respuestas or {}
    # BEC-03: a la fecha de carga, no a la de hoy. Ver `fecha_de_referencia`.
    hoy = fecha_de_referencia(formulario)
    _, ocultos, efectivas = aplicar(definicion, respuestas, hoy=hoy)
    if adjuntos is None:
        adjuntos, de_filas = _adjuntos_del_caso(formulario)
    else:
        de_filas = {}
    por_loop = {}
    for celda in celdas(definicion, efectivas, hoy):
        por_loop.setdefault(celda.grupo["clave"], []).append(celda)
    bloques = []
    for grupo in definicion.get("items") or []:
        bloque = {"grupo": grupo, "oculto": grupo["clave"] in ocultos, "items": []}
        for item in grupo.get("items") or []:
            fila = {"clave": item["clave"], "oculto": item["clave"] in ocultos or bloque["oculto"]}
            if _es_campo(item):
                fila.update(_campo_legible(item, respuestas.get(item["clave"]), adjuntos.get(item["clave"])))
            else:
                fila.update({"tipo": "texto", "texto": item.get("texto", "")})
            bloque["items"].append(fila)
        if grupo.get("repetible"):
            bloque["loop"] = _loop_legible(grupo, por_loop.get(grupo["clave"], []), de_filas)
        bloques.append(bloque)
    return bloques


def _campo_legible(item, valor, adjunto):
    """Un campo resuelto para leer: lo comparten el campo suelto y la celda de un loop."""
    from pathlib import Path

    from programas.services.firma import texto_del_firmante

    es_firma = item.get("tipo") == TipoCampo.FIRMA
    return {
        "tipo": "campo",
        "label": item.get("texto", ""),
        "valor": "" if es_firma else legible(item, valor),
        "es_multiple": isinstance(valor, list),
        "es_archivo": item.get("tipo") in TipoCampo.con_adjunto(),
        "es_firma": es_firma,
        "firmante": texto_del_firmante(valor) if es_firma else "",
        "adjunto": adjunto,
        "es_imagen": bool(adjunto and Path(adjunto.archivo.name or "").suffix.lower() in EXTENSIONES_IMAGEN),
        "origen": item.get("origen"),
        "vinculo": item.get("vinculo", ""),
    }


def _loop_legible(grupo, celdas_del_loop, de_filas):
    """``{columnas, filas}`` de un loop: una columna por pregunta y una fila por fila
    respondida, con sus celdas en el orden de las columnas (#1497)."""
    columnas = [item.get("texto", "") for item in grupo.get("items") or [] if _es_campo(item)]
    filas = {}
    for celda in celdas_del_loop:
        fila = filas.setdefault(
            celda.numero, {"numero": celda.numero, "etiqueta": etiqueta_de_fila(grupo, celda.numero), "celdas": []}
        )
        adjunto = de_filas.get((celda.campo["clave"], id_de_fila(celda.fila)))
        fila["celdas"].append(
            {"clave": celda.campo["clave"], "oculto": not celda.visible}
            | _campo_legible(celda.campo, celda.valor, adjunto)
        )
    etiqueta = (grupo.get("repetible") or {}).get("etiqueta_fila") or ETIQUETA_FILA_DEFECTO
    return {"etiqueta": etiqueta, "columnas": columnas, "filas": list(filas.values())}


def id_de_fila(valor):
    """El ``_fila`` en su forma canónica (uuid con guiones), para cruzar la fila de una
    respuesta con la ``fila`` de su adjunto aunque uno haya llegado sin guiones."""
    import uuid

    try:
        return str(uuid.UUID(str(valor)))
    except (TypeError, ValueError, AttributeError):
        return str(valor or "")


def _adjuntos_del_caso(formulario):
    """``({clave: adjunto}, {(clave, fila): adjunto})`` en una sola consulta: el más nuevo
    de cada campo suelto y de cada celda (G1-07, ver :func:`_adjuntos_por_clave`)."""
    sueltos, de_filas = {}, {}
    for adjunto in formulario.adjuntos.order_by("-creado", "-pk"):
        if adjunto.clave:
            clave = adjunto.clave
        elif adjunto.pregunta_global_id:
            clave = f"pg-{adjunto.pregunta_global_id}"
        elif adjunto.requisito_nativo_id:
            clave = f"rn-{adjunto.requisito_nativo_id}"
        else:
            continue
        if adjunto.fila:
            de_filas.setdefault((clave, id_de_fila(adjunto.fila)), adjunto)
        else:
            sueltos.setdefault(clave, adjunto)
    return sueltos, de_filas


def _adjuntos_por_clave(formulario):
    """Los adjuntos por clave de ítem (``pg-<pk>``, ``rn-<pk>`` o ``cp-…``).

    Con varias filas para el mismo campo gana la **más nueva** (G1-07). Antes
    ganaba la más vieja —el ``ordering`` del modelo es ``-creado`` y el bucle
    pisaba, así que la última iterada era la primera subida—: el territorial que
    volvía a sacar la foto porque la primera había salido movida seguía viendo la
    movida en la revisión, y no había forma de corregirla desde el teléfono.
    Desde esta misma ficha no se crean filas nuevas por campo, pero producción ya
    tiene las que se crearon antes. Los de las celdas de un loop (#1496) no entran:
    se leen por ``(clave, fila)`` en :func:`_adjuntos_del_caso`.
    """
    return _adjuntos_del_caso(formulario)[0]
