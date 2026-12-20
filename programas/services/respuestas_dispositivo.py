"""Respuestas a los formularios de un tipo de dispositivo (P17, carril 2).

El formulario «Crear dispositivo» del tipo se completa en el alta y la edición de la
institución (P3) y se lee en el detalle (P4). Mismo intérprete que el link público de
Becas: la definición sale de ``programas.services.diseno`` (``items_vigentes`` →
``serializar``), las condiciones de ``programas.services.condiciones`` y lo respondido
se guarda con la **foto** de la definición y su versión (``respuestas.foto_definicion``),
así una respuesta vieja nunca se reinterpreta con un diseño posterior.

Las reglas:

- El tipo de cada valor se valida siempre; los **obligatorios** se exigen al enviar a
  validación (:func:`faltantes_formulario_alta`), no al guardar el borrador. Un
  obligatorio oculto por sus condiciones no se exige.
- Una fila por (dispositivo, formulario). Cambiar el tipo deja la fila del tipo
  anterior intacta y abre otra.
- Guardar con un diseño nuevo pasa la foto a la versión vigente y **no borra** las
  claves que el diseño ya no tiene: quedan en ``respuestas`` y su definición en
  ``anteriores``.
"""

from __future__ import annotations

from pathlib import Path

from django.db.models import Exists, OuterRef, Prefetch
from django.utils import timezone

from core.archivos import anotar_archivo_escrito
from core.utils_fechas import fecha_local
from programas.models import (
    AdjuntoRespuestaAlta,
    AdjuntoRespuestaAltaEdificio,
    AdjuntoRespuestaEgreso,
    AdjuntoRespuestaIngreso,
    AdjuntoRespuestaRelevamiento,
    DisenoFormulario,
    InspeccionEdificio,
    MomentoFormulario,
    RespuestasAltaDispositivo,
    RespuestasAltaEdificio,
    RespuestasEgresoEstadia,
    RespuestasIngresoEstadia,
    RespuestasRelevamiento,
    TipoCampo,
)
from programas.services.condiciones import esta_vacio
from programas.services.diseno import items_vigentes, serializar
from programas.services.filas import celdas
from programas.services.firma import texto_del_firmante
from programas.services.foto_campos import ETIQUETA_FILA_DEFECTO, campos_de_loops, claves_de_respuesta
from programas.services.respuestas import (
    EXTENSIONES_IMAGEN,
    aplicar,
    campos_de,
    foto_definicion,
    id_de_fila,
    legible,
)

#: Un modelo de respuestas por momento. El que sume un momento lo agrega acá y la baja
#: lógica del formulario (``tiene_respuestas``) lo empieza a contar sola. Se suma también
#: ``InspeccionEdificio``: un relevamiento ya asignado fija su formulario (``diseno``, PROTECT)
#: antes de que haya una sola respuesta, y ese formulario tampoco se borra.
MODELOS_DE_RESPUESTAS = (
    RespuestasAltaDispositivo,
    RespuestasAltaEdificio,
    RespuestasIngresoEstadia,
    RespuestasEgresoEstadia,
    RespuestasRelevamiento,
    InspeccionEdificio,
)


# ── El formulario vigente ────────────────────────────────────────────────────


def formulario_vigente(tipo_id, momento=MomentoFormulario.CREAR_DISPOSITIVO, tipos=None):
    """El formulario del ``momento`` que hoy pide el tipo, o ``None``: si no lo
    tiene o está dado de baja. ``tipos`` acota a los tipos elegibles (en la misma
    consulta): un tipo fuera de ellos no pide nada."""
    if tipo_id is None:
        return None
    disenos = DisenoFormulario.objects.select_related("tipo_dispositivo").filter(
        tipo_dispositivo_id=tipo_id, momento=momento, dado_de_baja_en__isnull=True
    )
    if tipos is not None:
        disenos = disenos.filter(tipo_dispositivo__in=tipos)
    return disenos.first()


def foto_vigente(diseno):
    """La foto del diseño como se sirve hoy: ``{version, canal, items, destinos_siis}``,
    la misma forma que guarda un caso de Becas. Un formulario de tipo no se divide por
    canal ni hereda catálogo."""
    definicion = {"version": diseno.version, "canal": None, "items": serializar(items_vigentes(diseno))}
    return foto_definicion(None, definicion)


def diseno_vigente_de(inspeccion):
    """El formulario «Relevamiento» que hoy pide el relevamiento, o ``None`` (sin formulario o dado de
    baja). Es la única definición de «diseño vigente»; conviene traer ``diseno`` con ``select_related``."""
    diseno = inspeccion.diseno if inspeccion.diseno_id is not None else None
    return diseno if diseno is not None and diseno.dado_de_baja_en is None else None


def tiene_respuestas(diseno):
    """¿Alguien respondió ya este formulario? Con respuestas no se borra: se da de baja."""
    return any(modelo.objects.filter(diseno=diseno).exists() for modelo in MODELOS_DE_RESPUESTAS)


def anotar_tiene_respuestas(queryset):
    """El mismo dato que :func:`tiene_respuestas`, como anotación del queryset de diseños."""
    for posicion, modelo in enumerate(MODELOS_DE_RESPUESTAS):
        queryset = queryset.annotate(
            **{f"_respondido_{posicion}": Exists(modelo.objects.filter(diseno=OuterRef("pk")))}
        )
    return queryset


def respondido(diseno):
    """Lee la anotación de :func:`anotar_tiene_respuestas`."""
    return any(getattr(diseno, f"_respondido_{posicion}", False) for posicion in range(len(MODELOS_DE_RESPUESTAS)))


def faltantes_de(foto, respuestas, hoy=None):
    """Los campos **obligatorios** de la foto que quedaron visibles y sin responder,
    en orden. Un obligatorio oculto por sus condiciones no falta (RN-6)."""
    respuestas = respuestas or {}
    _, ocultos, efectivas = aplicar(foto, respuestas, hoy)
    faltantes = [
        campo
        for campo in campos_de(foto)
        if campo.get("obligatorio") and campo["clave"] not in ocultos and esta_vacio(respuestas.get(campo["clave"]))
    ]
    # Grupo repetible (#1493): el obligatorio falta en cada fila donde estaba a la vista y
    # quedó vacío. Va con el nombre de la fila en el texto, y el loop (``loop``) y su ``_fila`` aparte.
    # No ``grupo``: esa clave ya es del contrato del campo (el grupo del catálogo, ``becas._campo_dict``).
    faltantes.extend(
        {**celda.campo, "texto": celda.texto, "loop": celda.grupo["clave"], "fila": celda.fila}
        for celda in celdas(foto, efectivas, hoy)
        if celda.visible and celda.campo.get("obligatorio") and esta_vacio(celda.valor)
    )
    return faltantes


# ── Lectura y guardado del alta ──────────────────────────────────────────────


def _guardadas_y_urls(modelo, dueno, diseno):
    """``({clave: valor}, {clave: URL})`` de la fila de ``modelo`` del ``dueno`` (``{campo_fk: instancia}``) en
    ``diseno``: lo respondido y el archivo más nuevo de cada campo, para «Ya cargado». La fila se lee una vez, y
    los adjuntos solo si hay algo respondido (sin respuestas no hay archivo que enlazar)."""
    if diseno is None or any(instancia is None or instancia.pk is None for instancia in dueno.values()):
        return {}, {}
    fila = modelo.objects.filter(diseno=diseno, **dueno).only("respuestas").first()
    if fila is None or not fila.respuestas:
        return {}, {}
    sueltos, de_filas = _adjuntos_de(fila)
    urls = {clave: adjunto.archivo.url for clave, adjunto in sueltos.items()}
    # La celda de un loop (#1497) se busca por «<clave>__<fila>», el nombre de su field.
    urls.update({f"{clave}__{id_fila}": adjunto.archivo.url for (clave, id_fila), adjunto in de_filas.items()})
    return dict(fila.respuestas), urls


def respuestas_guardadas(dispositivo, diseno):
    """``{clave: valor}`` que el dispositivo ya respondió en ``diseno`` (vacío si nada)."""
    return _guardadas_y_urls(RespuestasAltaDispositivo, {"dispositivo": dispositivo}, diseno)[0]


def guardadas_y_urls(dispositivo, diseno):
    """Lo que el dispositivo respondió en «Crear dispositivo» y sus archivos: ``({clave: valor}, {clave: URL})``."""
    return _guardadas_y_urls(RespuestasAltaDispositivo, {"dispositivo": dispositivo}, diseno)


def guardadas_y_urls_edificio(edificio, dispositivo, diseno):
    """Lo que ``dispositivo`` respondió sobre ``edificio`` en «Crear edificio» y sus archivos:
    ``({clave: valor}, {clave: URL})``."""
    return _guardadas_y_urls(RespuestasAltaEdificio, {"edificio": edificio, "dispositivo": dispositivo}, diseno)


def _guardar_respuestas(modelo, modelo_adjunto, dueno, diseno, foto, respuestas, archivos, usuario):
    """El guardado común de todos los momentos: ``modelo`` es el de respuestas del momento,
    ``dueno`` ``{campo_fk: instancia}`` (el dispositivo del alta, la estadía del ingreso y el egreso)."""
    fila = modelo.objects.select_for_update().filter(diseno=diseno, **dueno).first()
    if fila is None:
        fila = modelo(diseno=diseno, respuestas={}, anteriores={}, **dueno)
    # Un loop es una sola clave de respuesta (#1493): sus filas no son «anteriores».
    claves_vigentes = claves_de_respuesta(foto)
    campos_anteriores = {campo["clave"]: campo for campo in campos_de(fila.definicion)}
    anteriores = dict(fila.anteriores or {})
    conservadas = {}
    for clave, valor in (fila.respuestas or {}).items():
        if clave in claves_vigentes:
            continue
        conservadas[clave] = valor
        if clave not in anteriores and clave in campos_anteriores:
            anteriores[clave] = {"campo": campos_anteriores[clave], "version": fila.version}
    nuevas = {**conservadas, **{clave: valor for clave, valor in respuestas.items() if clave in claves_vigentes}}
    if fila.pk is None and not nuevas and not archivos:
        return None  # nada respondido: sin fila, el formulario se sigue pudiendo borrar
    if fila.pk is not None and nuevas == fila.respuestas and fila.version == foto["version"] and not archivos:
        return fila
    fila.definicion = foto
    fila.version = foto["version"]
    fila.respuestas = nuevas
    fila.anteriores = anteriores
    fila.actualizado_por = usuario
    fila.save()
    for clave, archivo, *resto in archivos:
        # Una celda de un loop trae su ``_fila`` (#1495): el archivo queda atado a esa fila.
        adjunto = modelo_adjunto(respuestas=fila, clave=clave, archivo=archivo, fila=resto[0] if resto else "")
        adjunto.save()
        anotar_archivo_escrito(adjunto.archivo, asignado=archivo)
    return fila


def guardar_respuestas_alta(dispositivo, diseno, foto, respuestas, archivos=(), usuario=None):
    """Guarda lo respondido en «Crear dispositivo», con la foto y la versión vigentes.

    Va **dentro** de la transacción del alta o la edición del legajo, decorada por
    afuera con ``core.archivos.archivos_atomicos``: un archivo escrito se borra si
    después algo falla. ``respuestas`` son las visibles y respondidas
    (``RespuestasDisenoForm.respuestas``); ``archivos``, ``[(clave, archivo)]`` nuevos.

    Las claves del diseño que quedaron sin responder (u ocultas) se quitan; las que el
    diseño ya no tiene se conservan, con su definición en ``anteriores``.
    """
    return _guardar_respuestas(
        RespuestasAltaDispositivo,
        AdjuntoRespuestaAlta,
        {"dispositivo": dispositivo},
        diseno,
        foto,
        respuestas,
        archivos,
        usuario,
    )


def guardar_respuestas_edificio(edificio, dispositivo, diseno, foto, respuestas, archivos=(), usuario=None):
    """Guarda lo que ``dispositivo`` respondió sobre ``edificio`` en «Crear edificio» (Cambio 625).

    Mismo contrato que :func:`guardar_respuestas_alta`: va dentro de la transacción del servicio
    de edificios, con ``archivos_atomicos`` por afuera. Los obligatorios los exige quien llama.
    """
    return _guardar_respuestas(
        RespuestasAltaEdificio,
        AdjuntoRespuestaAltaEdificio,
        {"edificio": edificio, "dispositivo": dispositivo},
        diseno,
        foto,
        respuestas,
        archivos,
        usuario,
    )


def guardar_respuestas_ingreso(estadia, diseno, foto, respuestas, archivos=(), usuario=None):
    """Guarda lo respondido en el formulario de ingreso de la ``estadia`` recién creada.

    Mismo contrato que :func:`guardar_respuestas_alta`: va dentro de la transacción del
    ingreso (:func:`programas.services.ingreso.ingresar_con_formulario`), con ``archivos_atomicos``
    por afuera. Los obligatorios no se exigen acá: quien llama los valida **antes** de ingresar
    (:func:`faltantes_de`).
    """
    return _guardar_respuestas(
        RespuestasIngresoEstadia,
        AdjuntoRespuestaIngreso,
        {"estadia": estadia},
        diseno,
        foto,
        respuestas,
        archivos,
        usuario,
    )


def guardar_respuestas_egreso(estadia, diseno, foto, respuestas, archivos=(), usuario=None):
    """Lo mismo que :func:`guardar_respuestas_ingreso`, para el formulario de egreso."""
    return _guardar_respuestas(
        RespuestasEgresoEstadia,
        AdjuntoRespuestaEgreso,
        {"estadia": estadia},
        diseno,
        foto,
        respuestas,
        archivos,
        usuario,
    )


def faltantes_formulario_alta(dispositivo):
    """Los textos de los obligatorios de «Crear dispositivo» que el dispositivo todavía
    no respondió, contra el formulario **vigente** de su tipo. Vacío si el tipo no lo
    pide. Es lo que exige ``enviar_a_validacion``."""
    diseno = formulario_vigente(dispositivo.tipo_id)
    if diseno is None:
        return []
    return [
        campo.get("texto", "")
        for campo in faltantes_de(foto_vigente(diseno), respuestas_guardadas(dispositivo, diseno))
    ]


# ── Lectura para el detalle (P4) ─────────────────────────────────────────────


def _adjuntos_de(fila):
    """``({clave: adjunto}, {(clave, fila): adjunto})``: el más nuevo de cada campo suelto y
    de cada celda de un loop (#1497). Sobre el prefetch, que viene ordenado del más nuevo:
    no suma consultas."""
    sueltos, de_filas = {}, {}
    for adjunto in fila.adjuntos.all():
        if adjunto.fila:
            de_filas.setdefault((adjunto.clave, id_de_fila(adjunto.fila)), adjunto)
        else:
            sueltos.setdefault(adjunto.clave, adjunto)
    return sueltos, de_filas


def _campo_respondido(item, valor, adjunto):
    """Un campo resuelto para la ficha: lo comparten el campo suelto y la celda de un loop."""
    es_archivo = item.get("tipo") in TipoCampo.con_adjunto()
    es_firma = item.get("tipo") == TipoCampo.FIRMA
    adjunto = adjunto if es_archivo else None
    return {
        "label": item.get("texto", ""),
        "valor": "" if isinstance(valor, dict) else legible(item, valor),
        "es_multiple": isinstance(valor, list),
        "adjunto": adjunto,
        "es_imagen": bool(adjunto and Path(adjunto.archivo.name or "").suffix.lower() in EXTENSIONES_IMAGEN),
        "es_archivo": es_archivo,
        "es_firma": es_firma,
        "firmante": texto_del_firmante(valor) if es_firma else "",
        "obligatorio": bool(item.get("obligatorio")),
        "falta": bool(es_archivo and item.get("obligatorio") and adjunto is None),
    }


def _secciones(foto, respuestas, adjuntos, hoy, de_filas=None):
    """Lo respondido en una foto, listo para pintar: ``[{titulo, campos}]`` con solo lo visible
    según las condiciones (evaluadas al día ``hoy``, el de la respuesta). Lo comparten el detalle
    de la institución y el informe del relevamiento.

    Un grupo repetible (#1497) trae ``loop``: ``{columnas, filas}``, una fila por fila
    respondida con ``etiqueta`` y ``celdas`` (cada una con ``oculto`` si en esa fila no se
    pedía). ``de_filas`` son los adjuntos de las celdas por ``(clave, fila)``."""
    _, ocultos, efectivas = aplicar(foto, respuestas, hoy=hoy)
    de_filas = de_filas or {}
    por_loop = {}
    for celda in celdas(foto, efectivas, hoy):
        por_loop.setdefault(celda.grupo["clave"], []).append(celda)
    secciones = []
    for grupo in foto.get("items") or []:
        if grupo["clave"] in ocultos:
            continue
        if grupo.get("repetible"):
            secciones.append(
                {
                    "titulo": grupo.get("titulo", ""),
                    "campos": [],
                    "loop": _loop_respondido(grupo, por_loop.get(grupo["clave"], []), de_filas),
                }
            )
            continue
        campos = [
            _campo_respondido(item, respuestas.get(item["clave"]), adjuntos.get(item["clave"]))
            for item in grupo.get("items") or []
            if item.get("tipo_item") == "campo" and item["clave"] not in ocultos
        ]
        if campos:
            secciones.append({"titulo": grupo.get("titulo", ""), "campos": campos})
    return secciones


def _loop_respondido(grupo, celdas_del_loop, de_filas):
    """``{columnas, filas}`` de un loop para la ficha (#1497)."""
    columnas = [item.get("texto", "") for item in grupo.get("items") or [] if item.get("tipo_item") == "campo"]
    filas = {}
    for celda in celdas_del_loop:
        fila = filas.setdefault(celda.numero, {"numero": celda.numero, "etiqueta": celda.etiqueta_fila, "celdas": []})
        adjunto = de_filas.get((celda.campo["clave"], id_de_fila(celda.fila)))
        fila["celdas"].append({"oculto": not celda.visible} | _campo_respondido(celda.campo, celda.valor, adjunto))
    etiqueta = (grupo.get("repetible") or {}).get("etiqueta_fila") or ETIQUETA_FILA_DEFECTO
    return {"etiqueta": etiqueta, "columnas": columnas, "filas": list(filas.values())}


def respuestas_de_versiones_anteriores(foto, respuestas, anteriores):
    """Lo respondido en campos que la foto vigente de la fila ya no tiene, para el bloque plegado
    «De versiones anteriores» de P4: ``[{etiqueta, valor}]``, en el orden de ``anteriores`` (el JSON de MySQL no
    conserva el orden de claves, así que no es el de baja).

    Solo cuenta una clave que está en ``anteriores`` (con su definición, de ahí sale la etiqueta
    y el tipo), que la foto **ya no** tiene y cuyo valor no está vacío. Una lista se une con comas.
    Un archivo se muestra por su nombre original (``legible``), nunca por el nombre opaco del adjunto
    guardado, y **sin enlace**: la sección plegable compartida (``_ficha_seccion``) no lleva enlaces y en P4
    no hay descarga de ese adjunto.
    """
    vigentes = claves_de_respuesta(foto)
    campos = []
    for clave, entrada in (anteriores or {}).items():
        if clave in vigentes or clave not in respuestas:
            continue
        campo = (entrada or {}).get("campo") or {}
        valor = legible(campo, respuestas[clave])
        if isinstance(valor, list):
            valor = ", ".join(str(parte) for parte in valor)
        if esta_vacio(valor):
            continue
        campos.append({"etiqueta": campo.get("texto") or clave, "valor": valor})
    return campos


def _respondido(fila, *, del_tipo_actual, id_anteriores):
    """Una fila de respuestas de un diseño, leída **con su foto**, en la forma de ``_formulario_respondido.html``:
    ``{titulo, tipo, version, del_tipo_actual, secciones, anteriores, id_anteriores}``. La fila trae
    ``diseno__tipo_dispositivo`` y sus adjuntos por prefetch."""
    tipo = fila.diseno.tipo_dispositivo
    respuestas = fila.respuestas or {}
    sueltos, de_filas = _adjuntos_de(fila)
    return {
        "titulo": fila.diseno.get_momento_display(),
        "tipo": tipo.nombre if tipo is not None else "",
        "version": fila.version,
        "del_tipo_actual": del_tipo_actual,
        "secciones": _secciones(
            fila.definicion or {},
            respuestas,
            sueltos,
            fecha_local(fila.modificado) or timezone.localdate(),
            de_filas,
        ),
        "anteriores": respuestas_de_versiones_anteriores(fila.definicion or {}, respuestas, fila.anteriores),
        "id_anteriores": id_anteriores,
    }


def formularios_respondidos(dispositivo):
    """Lo respondido en «Crear dispositivo», para la solapa Datos de P4.

    Una entrada por fila —la del tipo actual primero, después las de tipos anteriores—
    leída **con su foto**: ``{titulo, tipo, version, del_tipo_actual, secciones}``, y
    cada sección ``{titulo, campos}`` con solo lo visible según sus condiciones
    (evaluadas al día en que se respondió), más ``anteriores`` (ver
    :func:`respuestas_de_versiones_anteriores`) y ``id_anteriores`` (id único del bloque
    plegado). Dos consultas, sin importar cuántos campos.
    """
    filas = (
        RespuestasAltaDispositivo.objects.filter(dispositivo=dispositivo)
        .select_related("diseno__tipo_dispositivo")
        .prefetch_related(Prefetch("adjuntos", queryset=AdjuntoRespuestaAlta.objects.order_by("-creado", "-id")))
        .order_by("-modificado", "-id")
    )
    salida = []
    for fila in filas:
        salida.append(
            _respondido(
                fila,
                del_tipo_actual=fila.diseno.tipo_dispositivo_id == dispositivo.tipo_id,
                id_anteriores=f"anteriores-{fila.pk}",
            )
        )
    salida.sort(key=lambda entrada: not entrada["del_tipo_actual"])
    return salida


def formularios_de_edificio(edificio, instituciones, en_alcance):
    """Lo que cada institución respondió en «Crear edificio» sobre ``edificio``, para la ficha del edificio
    (Cambio 625, decisión 8).

    ``instituciones`` son las que quien mira alcanza (``selectors.edificios._instituciones_por_edificio``): solo
    de esas se lee, así que lo que respondió otra institución del predio no llega ni a la consulta. Devuelve
    ``[{institucion, formularios}]``, una entrada por institución **con** respuestas, en el orden de
    ``instituciones``; cada formulario con la forma de :func:`formularios_respondidos`. Dos consultas fijas (las
    filas con su formulario y los adjuntos por prefetch), sin importar cuántas instituciones ni campos; ninguna
    si no hay instituciones.

    ``en_alcance`` es un ``Q`` sobre ``RespuestasAltaEdificio`` que arma quien llama
    (``selectors.edificios.q_formularios_de_edificio_en_alcance``): además de la institución acota por el edificio,
    con la misma regla que ``/media/`` (``puede_operar_edificio`` sobre ``dispositivo.ver`` o ``dispositivo.editar``).
    Quien tiene alcance «Edificios» sobre otro edificio no lee lo que la institución respondió sobre este, aunque
    llegue a la ficha por otra institución del predio. Va en el mismo filtro, en subconsultas: no suma consultas.
    Este módulo no importa ``services.dispositivos`` (que ya lo importa a él): el ``Q`` llega armado.
    """
    if not instituciones:
        return []
    por_institucion = {}
    filas = (
        RespuestasAltaEdificio.objects.filter(edificio=edificio, dispositivo_id__in=[i["pk"] for i in instituciones])
        .filter(en_alcance)
        .select_related("diseno__tipo_dispositivo")
        .prefetch_related(
            Prefetch("adjuntos", queryset=AdjuntoRespuestaAltaEdificio.objects.order_by("-creado", "-id"))
        )
        .order_by("-modificado", "-id")
    )
    for fila in filas:
        por_institucion.setdefault(fila.dispositivo_id, []).append(fila)
    salida = []
    for institucion in instituciones:
        formularios = [
            _respondido(
                fila,
                del_tipo_actual=fila.diseno.tipo_dispositivo_id == institucion.get("tipo_id"),
                id_anteriores=f"anteriores-edificio-{fila.pk}",
            )
            | {"ancla": f"formulario-edificio-{fila.pk}"}
            for fila in por_institucion.get(institucion["pk"], [])
        ]
        # La del tipo actual primero, como en la solapa Datos de la institución.
        formularios.sort(key=lambda entrada: not entrada["del_tipo_actual"])
        if formularios:
            salida.append({"institucion": institucion, "formularios": formularios})
    return salida


def formularios_de_estadia(estadia):
    """Lo respondido en los formularios de ingreso y de egreso de la ``estadia``, para P7.

    ``[{titulo, version, secciones, anteriores, id_anteriores}]``: el de ingreso primero y
    solo los que tienen respuestas. Cada fila se lee **con su foto**, igual que
    :func:`formularios_respondidos`. Cuatro consultas fijas (por momento, las filas y sus
    adjuntos por prefetch), sin importar cuántos campos.
    """
    salida = []
    for titulo, modelo, modelo_adjunto, prefijo in (
        ("Formulario de ingreso", RespuestasIngresoEstadia, AdjuntoRespuestaIngreso, "ingreso"),
        ("Formulario de egreso", RespuestasEgresoEstadia, AdjuntoRespuestaEgreso, "egreso"),
    ):
        filas = (
            modelo.objects.filter(estadia=estadia)
            .prefetch_related(Prefetch("adjuntos", queryset=modelo_adjunto.objects.order_by("-creado", "-id")))
            .order_by("-modificado", "-id")
        )
        for fila in filas:
            sueltos, de_filas = _adjuntos_de(fila)
            salida.append(
                {
                    "titulo": titulo,
                    "version": fila.version,
                    "secciones": _secciones(
                        fila.definicion or {},
                        fila.respuestas or {},
                        sueltos,
                        fecha_local(fila.modificado) or timezone.localdate(),
                        de_filas,
                    ),
                    "anteriores": respuestas_de_versiones_anteriores(
                        fila.definicion or {}, fila.respuestas or {}, fila.anteriores
                    ),
                    "id_anteriores": f"anteriores-{prefijo}-{fila.pk}",
                }
            )
    return salida


# ── El formulario «Relevamiento» (app de campo, Cambio 385) ──────────────────


def _observacion_de_version(version_capturada, version):
    """G1-16: la app capturó con otra versión que la que se guardó (``version_capturada`` es
    opcional; sin ella no hay nada que comparar)."""
    if version_capturada is None or version_capturada == version:
        return []
    return [
        f"La carga se hizo con la versión {version_capturada} del formulario y se guardó con la versión "
        f"{version}: el diseño cambió entre la captura y el envío."
    ]


def guardar_respuestas_relevamiento(inspeccion, diseno, foto, respuestas, usuario=None, version_capturada=None):
    """Crea las respuestas del relevamiento con la foto de la definición **vigente** y su versión
    (D4). Va dentro de la transacción de ``registrar_resultado``; ``respuestas`` ya pasó por
    ``validacion_relevamiento.validar_respuestas_de_campo``.

    Las claves que la foto vigente ya no tiene **no se descartan**: se guardan y su entrada en
    ``anteriores`` dice que dejaron de estar (como ``RespuestasDeFormulario``), y la observación
    las nombra. Devuelve la fila.
    """
    claves_vigentes = claves_de_respuesta(foto)
    observaciones = _observacion_de_version(version_capturada, foto["version"])
    anteriores = {}
    for clave in sorted(set(respuestas) - claves_vigentes):
        anteriores[clave] = {"campo": {"clave": clave, "texto": clave}, "version": version_capturada or foto["version"]}
        observaciones.append(f"La respuesta «{clave}» ya no pertenece al formulario vigente: se conservó aparte.")
    return RespuestasRelevamiento.objects.create(
        inspeccion=inspeccion,
        diseno=diseno,
        definicion=foto,
        version=foto["version"],
        respuestas=dict(respuestas),
        anteriores=anteriores,
        version_capturada=version_capturada,
        observaciones_carga="\n".join(observaciones),
        actualizado_por=usuario,
    )


def clave_de_archivo_valida(inspeccion, clave, fila=""):
    """¿``clave`` es un campo ARCHIVO del formulario de este relevamiento? Mira la foto
    vigente y, si ya se respondió, la que quedó guardada: el archivo de un campo que existía
    cuando el territorial capturó entra aunque el diseño haya cambiado después."""
    fotos = []
    diseno = diseno_vigente_de(inspeccion)
    if diseno is not None:
        fotos.append(foto_vigente(diseno))
    guardadas = RespuestasRelevamiento.objects.filter(inspeccion=inspeccion).only("definicion").first()
    if guardadas is not None:
        fotos.append(guardadas.definicion or {})
    # Con ``fila`` es la celda de un loop (#1496): el campo tiene que estar en un loop; sin
    # ``fila``, suelto. Un archivo sin fila para un campo de loop no tiene dónde colgarse.
    return any(
        campo["clave"] == clave and campo.get("tipo") in TipoCampo.con_adjunto()
        for foto in fotos
        for campo in (campos_de_loops(foto) if fila else campos_de(foto))
    )


def adjuntos_del_relevamiento(inspeccion):
    """El adjunto más nuevo por clave (los de las celdas de un loop no entran)."""
    return _adjuntos_del_relevamiento(inspeccion)[0]


def _adjuntos_del_relevamiento(inspeccion):
    """``({clave: adjunto}, {(clave, fila): adjunto})``, el más nuevo de cada uno, en una consulta (#1497)."""
    sueltos, de_filas = {}, {}
    for adjunto in AdjuntoRespuestaRelevamiento.objects.filter(inspeccion=inspeccion).order_by("-creado", "-id"):
        if adjunto.fila:
            de_filas.setdefault((adjunto.clave, id_de_fila(adjunto.fila)), adjunto)
        else:
            sueltos.setdefault(adjunto.clave, adjunto)
    return sueltos, de_filas


def formulario_del_relevamiento(inspeccion):
    """Lo respondido en el formulario del relevamiento, para su informe (A5), o ``None`` si
    no hay respuestas: ``{titulo, version, version_capturada, observaciones, secciones, faltantes}``.
    ``faltantes`` son los ARCHIVO obligatorios que todavía no llegaron."""
    fila = RespuestasRelevamiento.objects.filter(inspeccion=inspeccion).select_related("diseno").first()
    if fila is None:
        return None
    adjuntos, de_filas = _adjuntos_del_relevamiento(inspeccion)
    # Un archivo recibido cuenta como «adjuntado» para las condiciones, aunque la app no haya mandado el marcador.
    respuestas = {**{clave: {"archivo_adjunto": True} for clave in adjuntos}, **(fila.respuestas or {})}
    secciones = _secciones(
        fila.definicion or {},
        respuestas,
        adjuntos,
        fecha_local(fila.creado) or timezone.localdate(),
        de_filas,
    )
    return {
        "titulo": fila.diseno.get_momento_display(),
        "version": fila.version,
        "version_capturada": fila.version_capturada,
        "observaciones": [linea for linea in (fila.observaciones_carga or "").splitlines() if linea],
        "secciones": secciones,
        "faltantes": [campo["label"] for seccion in secciones for campo in seccion["campos"] if campo["falta"]]
        + [
            f"{celda['label']} ({fila_del_loop['etiqueta']})"
            for seccion in secciones
            for fila_del_loop in (seccion.get("loop") or {}).get("filas", [])
            for celda in fila_del_loop["celdas"]
            if celda["falta"] and not celda["oculto"]
        ],
    }
