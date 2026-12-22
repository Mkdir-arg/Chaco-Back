"""Crea los casos de una importación confirmada, de a diez y en segundo plano (#1474).

Una sola transacción con 1.000 altas tendría tomada la convocatoria mientras dure, y el link y
la app esperarían hasta el ``read_timeout`` de 10 s (E-1). Por eso cada lote va en la suya.

El «todo o nada» se garantiza **reanudando** (RF-9): cada ``FilaImportacion`` guarda el caso que
se creó con ella en la misma transacción, así que una corrida cortada sigue por las que no lo
tienen. Una vez confirmada no se cancela (G-6): lo que cambie en el medio no deja filas afuera.
"""

from __future__ import annotations

import logging
import time
import uuid
from functools import partial

from django.core.exceptions import ValidationError
from django.db import OperationalError, close_old_connections, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from core.hilos import en_un_hilo
from programas.models import Convocatoria, FilaImportacion, Formulario, ImportacionRelevamiento, Relevamiento
from programas.services.becas import resolver_ciudadano_offline
from programas.services.campo import PREFIJO_DEL_EXCEL, aplicar_revision, revisar_carga
from programas.services.inscripcion_publica import (
    caso_en_convocatoria,
    dnis_en_convocatoria,
    enviar_confirmacion_inscripcion,
)
from programas.services.lectura_importacion import FilaLeida, Lectura
from programas.services.marca_importacion import marcar
from programas.services.personas import fecha_iso
from programas.services.respuestas import (
    COLUMNAS_FIJAS,
    clave_por_vinculo,
    foto_definicion,
    legacy_desde_respuestas,
    respuestas_desde_legacy,
)
from programas.services.validacion_importacion import (
    SIN_SENAL,
    acotar,
    borrar_tras_commit,
    motivo_no_importable,
    revisar_contra_la_base,
)

logger = logging.getLogger(__name__)

Estado = ImportacionRelevamiento.Estado

LOTE = 10
#: Un lote puede perder la espera de un candado contra el link o la app. Se reintenta entero.
INTENTOS = 3
ESPERA_ENTRE_INTENTOS = 2
#: Espacio de nombres fijo de los ``client_uuid``. No cambiarlo: es lo que hace única a cada fila.
NAMESPACE_IMPORTACION = uuid.UUID("0c4f3f0e-6f0b-4c1e-8a53-6d1b7f3a9e42")


# ── Confirmar y reanudar ─────────────────────────────────────────────────────


def confirmar(importacion, usuario, *, ejecutor=None):
    """Vuelve a revisar todo contra la base y arranca el alta (RF-8).

    Devuelve la importación: ``EN_CURSO`` si arrancó, o ``CON_ERRORES`` si algo cambió desde la
    validación. Levanta ``ValidationError`` si no se puede confirmar ahora."""
    with transaction.atomic():
        relevamiento = Relevamiento.objects.select_for_update().get(pk=importacion.relevamiento_id)
        importacion = ImportacionRelevamiento.objects.select_for_update().get(pk=importacion.pk)
        importacion.relevamiento = relevamiento
        if importacion.estado != Estado.LISTA:
            raise ValidationError("Esta importación no está lista para confirmar.")
        motivo = motivo_no_importable(relevamiento)
        if motivo:
            raise ValidationError(motivo)
        errores = _revisar_de_nuevo(importacion)
        ahora = timezone.now()
        if errores:
            borrar_tras_commit(importacion.archivo)
            importacion.filas.all().delete()
            importacion.estado = Estado.CON_ERRORES
            importacion.errores = acotar(errores)
            importacion.archivo = ""
            importacion.terminada_en = ahora
        else:
            # Quien confirma es quien responde por los casos (G-3).
            importacion.usuario = usuario
            importacion.estado = Estado.EN_CURSO
            importacion.latido = ahora
            transaction.on_commit(partial(ejecutor or en_un_hilo, partial(correr, importacion.pk)))
        importacion.save()
    return importacion


def _revisar_de_nuevo(importacion):
    lectura = Lectura(
        filas=[
            FilaLeida(numero, persona=datos["persona"])
            for numero, datos in importacion.filas.order_by("numero").values_list("numero", "datos")
        ]
    )
    revisar_contra_la_base(importacion.relevamiento, lectura)
    return lectura.errores


def reanudar(importacion, *, ejecutor=None):
    """Retoma una importación que se cortó. ``False`` si no hacía falta.

    El ``UPDATE`` condicionado al latido es lo que evita que dos pedidos la retomen a la vez."""
    retomada = ImportacionRelevamiento.objects.filter(
        pk=importacion.pk, estado=Estado.EN_CURSO, latido__lte=timezone.now() - SIN_SENAL
    ).update(latido=timezone.now())
    if not retomada:
        return False
    (ejecutor or en_un_hilo)(partial(correr, importacion.pk))
    return True


# ── Alta ─────────────────────────────────────────────────────────────────────


def correr(importacion_pk):
    """Crea los casos que falten, manda los comprobantes y cierra la importación.

    Los correos van antes de cerrar: si se corta mientras salen, también se reanuda."""
    try:
        foto = foto_definicion(ImportacionRelevamiento.objects.get(pk=importacion_pk).relevamiento)
        while _lote_con_reintentos(importacion_pk, foto):
            pass
        _avisar(importacion_pk)
        _cerrar(importacion_pk)
    except Exception:  # noqa: BLE001 - corre en un hilo. Queda EN_CURSO y sin latido: se reanuda
        logger.exception("importación %s: el alta se interrumpió", importacion_pk)


def _lote_con_reintentos(importacion_pk, foto):
    for intento in range(1, INTENTOS + 1):
        try:
            return _crear_lote(importacion_pk, foto)
        except OperationalError:
            if intento == INTENTOS:
                raise
            logger.warning("importación %s: se reintenta un lote", importacion_pk, exc_info=True)
            close_old_connections()
            time.sleep(ESPERA_ENTRE_INTENTOS)


@transaction.atomic
def _crear_lote(importacion_pk, foto):
    """Los próximos diez casos. Devuelve cuántos creó; 0 cuando no queda ninguno.

    Candados en el orden de siempre: relevamiento → convocatoria. El del relevamiento, además,
    ordena a dos corridas de la misma importación: la segunda lee las filas que dejó la primera."""
    relevamiento_id = ImportacionRelevamiento.objects.values_list("relevamiento_id", flat=True).get(pk=importacion_pk)
    relevamiento = Relevamiento.objects.select_for_update().get(pk=relevamiento_id)
    importacion = ImportacionRelevamiento.objects.select_for_update().get(pk=importacion_pk)
    if importacion.estado != Estado.EN_CURSO:
        return 0
    filas = list(importacion.filas.filter(formulario__isnull=True).order_by("numero")[:LOTE])
    if not filas:
        return 0
    relevamiento.convocatoria = Convocatoria.objects.select_for_update().get(pk=relevamiento.convocatoria_id)

    faltan = relevamiento.lugares_ocupados + len(filas) - relevamiento.cupo_maximo
    if faltan > 0:
        # RN-14: el tope del segmento ya se controló al confirmar.
        relevamiento.cupo_maximo += faltan
        relevamiento.save(update_fields=["cupo_maximo", "modificado"])
        importacion.cupo_ampliado += faltan

    # A3b: el que entró por otro canal durante la corrida no deja la fila afuera. Se marca, como en la app,
    # con el caso previo: sin él la revisión no puede resolver el conflicto.
    repetidos = dnis_en_convocatoria(relevamiento.convocatoria, [fila.datos["persona"]["dni"] for fila in filas])
    previos = {dni: caso_en_convocatoria(relevamiento.convocatoria, dni) for dni in repetidos}
    for fila in filas:
        fila.formulario = _crear_caso(relevamiento, importacion, fila, foto, previos)
    FilaImportacion.objects.bulk_update(filas, ["formulario"])

    importacion.procesadas += len(filas)
    importacion.latido = timezone.now()
    importacion.save(update_fields=["procesadas", "cupo_ampliado", "latido", "modificado"])
    return len(filas)


def _crear_caso(relevamiento, importacion, fila, foto, previos):
    """Un caso ``ENVIADO`` con las reglas del link y de la app (RN-7, RN-11)."""
    leida = fila.datos["persona"]
    identidad = fila.identidad
    datos = identidad.get("datos") or {}
    validado = bool(identidad["validado"] and datos.get("nombre") and datos.get("apellido"))
    persona = dict(leida)
    if validado:
        # Manda la fuente acreditada; la diferencia con el Excel ya está entre las observaciones (G-2).
        persona.update(
            nombre=datos["nombre"],
            apellido=datos["apellido"],
            fecha_nacimiento=fecha_iso(datos.get("fecha_nacimiento")) or leida["fecha_nacimiento"],
        )
    fijos = fila.datos["fijos"]
    respuestas = respuestas_desde_legacy({}, fijos, persona, foto) | fila.datos["respuestas"]
    data, _ = legacy_desde_respuestas(respuestas, foto)
    origen = identidad["origen"] if validado else "manual"
    formulario = Formulario.objects.create(
        relevamiento=relevamiento,
        **_columnas(fijos),
        data=data,
        respuestas=respuestas,
        definicion=foto,
        datos_identificacion={
            **persona,
            "origen": origen,
            "localidad_id": datos.get("localidad_id") if validado else None,
        },
        client_uuid=uuid.uuid5(NAMESPACE_IMPORTACION, f"{importacion.pk}:{fila.numero}"),
        capturado_en=timezone.now(),
        created_by=importacion.usuario,
        validado_renaper=validado,
        origen_validacion=origen if validado else "",
        conflicto_duplicado=leida["dni"] in previos,
        duplicado_de=previos.get(leida["dni"]),
        observaciones_carga="\n".join(PREFIJO_DEL_EXCEL + linea for linea in fila.observaciones) or None,
    )
    marcar(formulario, importacion.usuario)
    aplicar_revision(formulario, revisar_carga(formulario, relevamiento, identidad=persona))
    _conservar_contacto(formulario, fijos, foto)
    resolver_ciudadano_offline(formulario)
    return formulario


def _columnas(fijos):
    columnas = dict(fijos)
    if "apoderado_fecha_nacimiento" in columnas:
        columnas["apoderado_fecha_nacimiento"] = parse_date(columnas["apoderado_fecha_nacimiento"])
    return columnas


def _conservar_contacto(formulario, fijos, foto):
    """El celular y el correo son columnas de la plantilla aunque el formulario no los pregunte.

    ``aplicar_revision`` deja en las columnas fijas solo lo que el formulario pide."""
    preguntados = clave_por_vinculo(foto)
    perdidos = [
        columna
        for columna in ("celular", "email_contacto")
        if fijos.get(columna) and COLUMNAS_FIJAS[columna] not in preguntados
    ]
    if perdidos:
        for columna in perdidos:
            setattr(formulario, columna, fijos[columna])
        formulario.save(update_fields=[*perdidos, "modificado"])


# ── Cierre ───────────────────────────────────────────────────────────────────


def _avisar(importacion_pk):
    """El comprobante de cada persona con correo (RN-12), y el borrado de los datos leídos.

    Va fuera de toda transacción: una falla de envío no deshace nada. Cada fila se borra después
    de su correo, así que al reanudar no se repite. ``enviar_confirmacion_inscripcion`` controla
    si el relevamiento avisa por correo."""
    filas = FilaImportacion.objects.filter(importacion_id=importacion_pk, formulario__isnull=False)
    con_correo = filas.filter(importacion__relevamiento__confirmar_por_email=True).exclude(
        formulario__email_contacto=""
    )
    for pk in list(con_correo.values_list("pk", flat=True)):
        fila = (
            filas.filter(pk=pk)
            .select_related("formulario__ciudadano", "formulario__relevamiento__convocatoria__segmento")
            .first()
        )
        if fila is None:
            continue
        enviar_confirmacion_inscripcion(fila.formulario)
        fila.delete()
        ImportacionRelevamiento.objects.filter(pk=importacion_pk).update(latido=timezone.now())
    filas.delete()


@transaction.atomic
def _cerrar(importacion_pk):
    importacion = ImportacionRelevamiento.objects.select_for_update().get(pk=importacion_pk)
    if importacion.estado != Estado.EN_CURSO or importacion.filas.exists():
        return
    importacion.estado = Estado.TERMINADA
    importacion.terminada_en = importacion.latido = timezone.now()
    importacion.save(update_fields=["estado", "terminada_en", "latido", "modificado"])
