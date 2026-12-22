"""Ingesta del formulario público de Becas (#295, análisis #289).

El envío del paso 2 del link crea exactamente lo mismo que un sync de la app
de campo: un ``Formulario`` ENVIADO dentro del relevamiento, que entra a la misma
bandeja de revisión. El legajo ciudadano, en cambio, se crea en el acto **solo con la
identidad validada**, y el contacto y el apoderado esperan a que el caso se apruebe
(B-SEG-04, ``becas.carga_anonima_sin_aprobar``).

Garantías dentro de la transacción (mismo patrón que la API de campo):
- cupo bajo ``select_for_update`` (dos envíos al último lugar → entra uno);
- idempotencia por ``client_uuid`` (doble submit devuelve el mismo formulario);
- re-chequeo del duplicado por convocatoria (RN-P5) — entre el paso 1 y el
  envío pudo inscribirse otro con el mismo DNI.

Fuera de la transacción, y por eso idempotentes (Cambio 91): los adjuntos y la
resolución del legajo. Un reintento tras un corte los completa.
"""

from __future__ import annotations

import logging
import uuid

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.dateparse import parse_date

from programas.models import AdjuntoFormulario, Convocatoria, Formulario, Relevamiento
from programas.services.becas import (
    formulario_por_client_uuid,
    resolver_ciudadano_offline,
)
from programas.services.padron import esta_habilitado
from programas.services.personas import fecha_iso
from programas.services.respuestas import identidad_desde_respuestas, legacy_desde_respuestas
from users.services.correo import contexto_pie


class InscripcionNoDisponible(Exception):
    """El relevamiento dejó de aceptar envíos (vencido, pausado, cupo, cerrado)."""


class InscripcionDuplicada(Exception):
    """El DNI ya está inscripto en la convocatoria (RN-P5)."""


class InscripcionNoHabilitada(Exception):
    """El DNI+sexo dejó de figurar en el padrón del relevamiento (RN-P14)."""


def _formularios_que_ocupan_el_dni(convocatoria):
    """Queryset base de RN-P5 (con la excepción de SIIS-13), compartido por
    :func:`dni_en_convocatoria` y :func:`caso_en_convocatoria`."""
    return Formulario.objects.filter(relevamiento__convocatoria=convocatoria).exclude(
        estado=Formulario.Estado.RECHAZADO, validado_renaper=False
    )


def caso_en_convocatoria(convocatoria, dni):
    """El caso que ocupa el DNI en la convocatoria (misma regla RN-P5 que
    :func:`dni_en_convocatoria`) o ``None``. Trae el caso, así que ordena por
    ``pk``: no es para el camino del link público, que solo necesita el booleano."""
    if not dni:
        return None
    en_convocatoria = _formularios_que_ocupan_el_dni(convocatoria)
    return en_convocatoria.filter(dni_titular=dni).first() or en_convocatoria.filter(ciudadano__dni=dni).first()


def dni_en_convocatoria(convocatoria, dni):
    """RN-P5, única definición: cualquier relevamiento de la convocatoria (de
    campo o público), por ciudadano resuelto o identificación offline. La usan
    el paso 1 del portal y el re-chequeo transaccional del envío.

    Cuenta también los formularios RECHAZADO/BAJA (mismo criterio que la app
    de campo): una persona rechazada no puede reinscribirse por link.

    **SIIS-13 (D-S13, default aplicado).** La excepción es el RECHAZADO cuya
    identidad nunca se validó. En un link abierto —sin padrón— cualquiera puede
    tipear el documento de un tercero: queda un formulario ``manual`` que ocupa
    ese DNI en **toda** la convocatoria y que rechazarlo no libera, así que el
    titular real no se podía inscribir nunca. Un RECHAZADO validado sigue
    bloqueando (esa persona se presentó y ya tiene resolución) y un BAJA
    también, porque llegó a estar aprobado.

    Dos consultas chicas, cada una por su índice (Cambio 91): ``dni_titular``
    cubre al caso con o sin legajo, y ``ciudadano__dni`` al legajo cuyo DNI se
    corrigió después. Antes era una sola con ``OR`` sobre la clave del JSON,
    que recorría todos los formularios de la convocatoria.
    """
    if not dni:
        return False
    en_convocatoria = _formularios_que_ocupan_el_dni(convocatoria)
    return en_convocatoria.filter(dni_titular=dni).exists() or en_convocatoria.filter(ciudadano__dni=dni).exists()


def dnis_en_convocatoria(convocatoria, dnis):
    """Cuáles de esos DNI ya tienen caso: :func:`dni_en_convocatoria` para muchas personas.

    También en dos consultas, para que cada una use su índice. ``dnis`` va en lotes: lo parte
    quien llama."""
    en_convocatoria = _formularios_que_ocupan_el_dni(convocatoria)
    return set(en_convocatoria.filter(dni_titular__in=dnis).values_list("dni_titular", flat=True)) | set(
        en_convocatoria.filter(ciudadano__dni__in=dnis).values_list("ciudadano__dni", flat=True)
    )


def crear_formulario_publico(relevamiento, *, identificacion, form, client_uuid):
    """Crea el formulario de una inscripción pública validada.

    ``identificacion`` es el dict del paso 1 (dni, sexo, datos básicos, origen)
    y ``form`` un ``InscripcionPaso2Form`` válido. Devuelve ``(formulario,
    creado)``: con ``creado=False`` el ``client_uuid`` ya había ingresado
    (doble submit) y se devuelve el formulario original.
    """
    # Con el lock del relevamiento tomado (hay un solo link público, así que
    # todos los envíos pasan de a uno por acá) queda solo lo que el lock
    # protege: idempotencia, cupo, duplicado, padrón y el insert. Los adjuntos y
    # el legajo salen después de liberar (Cambio 91): cada milisegundo de más
    # acá adentro lo pagan en cola los que vienen atrás, y el que espera más de
    # 10 s se lleva un 500 por el read_timeout de MySQL.
    with transaction.atomic():
        rel = Relevamiento.objects.select_for_update().get(pk=relevamiento.pk)
        existente = None
        if client_uuid:
            try:
                client_uuid_obj = uuid.UUID(str(client_uuid))
            except (TypeError, ValueError):
                client_uuid_obj = None
            if client_uuid_obj:
                existente = formulario_por_client_uuid(rel, client_uuid_obj)
        if existente is not None:
            formulario, creado = existente, False
        else:
            formulario, creado = _insertar_formulario(rel, identificacion, form, client_uuid), True
    # Fuera del lock. Es idempotente a propósito: si el envío anterior se cortó
    # después del commit (adjuntos a medio guardar, legajo sin resolver), el
    # reintento de la persona —que la idempotencia devuelve como «existente»—
    # completa lo que faltó en vez de dejarlo así.
    _completar_envio(formulario, form)
    return formulario, creado


def _insertar_formulario(rel, identificacion, form, client_uuid):
    """Los chequeos que necesitan el lock y el insert. Se llama con el
    relevamiento ya bloqueado; no guarda adjuntos ni resuelve el legajo."""
    dni = identificacion["dni"]
    datos_basicos = identificacion.get("datos") or {}
    # "personas" (Base de Personas) y "padron" (Cambio 57) acreditan identidad.
    origen = identificacion.get("origen") or "manual"
    es_validado = origen in ("personas", "padron")
    cleaned = form.cleaned_data
    pide_gps = bool(form.definicion.get("requiere_gps"))
    # Cambio 58 (D3): respuestas por clave de ítem + foto de la definición; el
    # contrato anterior (``data`` por pk y columnas fijas) se sigue escribiendo
    # como puente para los lectores que todavía no migraron.
    respuestas = form.respuestas()
    foto = form.foto
    data, fijos = legacy_desde_respuestas(respuestas, foto)
    identidad_respondida = identidad_desde_respuestas(respuestas, foto)

    if rel.estado != Relevamiento.Estado.EN_CURSO or not rel.habilitado_en(timezone.now()):
        raise InscripcionNoDisponible()
    if rel.cupo_completo:
        raise InscripcionNoDisponible()
    # El duplicado es por convocatoria completa: se lockea la convocatoria
    # para que dos envíos simultáneos por relevamientos distintos no pasen.
    convocatoria = Convocatoria.objects.select_for_update().get(pk=rel.convocatoria_id)
    if dni_en_convocatoria(convocatoria, dni):
        raise InscripcionDuplicada()
    if not esta_habilitado(rel, dni, identificacion.get("sexo", "")):
        raise InscripcionNoHabilitada()

    if es_validado:
        nombre = datos_basicos.get("nombre", "")
        apellido = datos_basicos.get("apellido", "")
        fecha_nacimiento = fecha_iso(datos_basicos.get("fecha_nacimiento")) or identidad_respondida.get(
            "fecha_nacimiento", ""
        )
    else:
        nombre = identidad_respondida.get("nombre", "")
        apellido = identidad_respondida.get("apellido", "")
        fecha_nacimiento = identidad_respondida.get("fecha_nacimiento", "")

    return Formulario.objects.create(
        relevamiento=rel,
        celular=fijos.get("celular", ""),
        email_contacto=fijos.get("email_contacto", ""),
        apoderado_nombre=fijos.get("apoderado_nombre", ""),
        apoderado_apellido=fijos.get("apoderado_apellido", ""),
        apoderado_dni=fijos.get("apoderado_dni", ""),
        apoderado_genero=fijos.get("apoderado_genero", ""),
        apoderado_fecha_nacimiento=parse_date(str(fijos.get("apoderado_fecha_nacimiento") or "")) or None,
        # Solo si el segmento pide ubicación: el navegador la manda igual y
        # es el domicilio del ciudadano con precisión de metros.
        gps_lat=cleaned.get("gps_lat") if pide_gps else None,
        gps_lng=cleaned.get("gps_lng") if pide_gps else None,
        data=data,
        respuestas=respuestas,
        definicion=foto,
        # Mismo contrato que el sync offline de la app: el origen
        # "personas" acredita identidad (validado_renaper); "manual" no.
        datos_identificacion={
            "dni": dni,
            "sexo": identificacion.get("sexo", ""),
            "nombre": nombre,
            "apellido": apellido,
            "fecha_nacimiento": fecha_nacimiento,
            "origen": origen if es_validado else "manual",
            # Localidad del padrón: solo para completar el legajo.
            "localidad_id": datos_basicos.get("localidad_id") if es_validado else None,
        },
        client_uuid=client_uuid,
        capturado_en=timezone.now(),
        created_by=None,
        validado_renaper=bool(es_validado and nombre and apellido),
        origen_validacion=(origen if es_validado and nombre and apellido else ""),
    )


def _completar_envio(formulario, form):
    """Lo que no necesita el lock: los adjuntos (van al volumen de media) y el
    legajo. Idempotente: guarda solo los adjuntos que el formulario todavía no
    tiene, y ``resolver_ciudadano_offline`` ya no hace nada si hay ciudadano.

    Los adjuntos entran en **un** ``INSERT`` (RED-10, ronda 2). El catálogo de
    Becas pide cinco archivos obligatorios, así que el ``create()`` por archivo
    eran cinco idas y vueltas idénticas a la base en el camino público más
    pesado —el mismo que el Cambio 91 vio romper contra el ``read_timeout`` de
    10 s— y lo que la sonda de CI marcaba como N+1. ``bulk_create`` guarda igual
    cada archivo en el storage: ``FileField.pre_save`` corre por fila también en
    el insert por lotes.
    """
    guardados = set(
        AdjuntoFormulario.objects.filter(formulario=formulario).values_list(
            "pregunta_global_id", "requisito_nativo_id", "fila"
        )
    )
    nuevos = []
    for clave, item, archivo, *resto in form.archivos():
        if not (clave.startswith("pg-") or clave.startswith("rn-")):
            continue  # un campo propio no puede ser archivo (lo veta el constructor)
        # Grupo repetible (#1495): el archivo de una celda queda atado a su ``_fila``.
        fila = resto[0] if resto else ""
        referencia = (
            item["id"] if clave.startswith("pg-") else None,
            item["id"] if clave.startswith("rn-") else None,
            fila,
        )
        if referencia in guardados:
            continue
        nuevos.append(
            AdjuntoFormulario(
                formulario=formulario,
                pregunta_global_id=referencia[0],
                requisito_nativo_id=referencia[1],
                fila=fila,
                archivo=archivo,
            )
        )
    if nuevos:
        AdjuntoFormulario.objects.bulk_create(nuevos)
    resolver_ciudadano_offline(formulario)
    formulario.refresh_from_db()


# --- Correo de confirmación (#296, RN-P10) ---------------------------------

logger = logging.getLogger(__name__)


def enmascarar_email(email):
    """``maria.gomez@correo.com`` → ``ma•••@correo.com`` para el comprobante."""
    usuario, _, dominio = (email or "").partition("@")
    if not dominio:
        return email or ""
    visible = usuario[:2] if len(usuario) > 2 else usuario[:1]
    return f"{visible}•••@{dominio}"


def enviar_confirmacion_inscripcion(formulario, *, protocol="https", domain=""):
    """Manda el comprobante a ``email_contacto`` si el relevamiento tiene el
    toggle activo. Exclusivo del flujo público: la API de campo no lo llama.

    Va en dos versiones, como el resto de los correos del sistema: texto plano y
    HTML de marca (``confirmacion_body.txt`` / ``.html``). ``protocol`` y
    ``domain`` arman la URL absoluta del logo —los clientes de correo no
    resuelven rutas relativas—; sin ellos se cae a ``settings.DOMINIO``.

    Nunca rompe la inscripción: cualquier falla **del comprobante** se loguea y
    devuelve ``False`` (el formulario ya quedó creado y la persona ve su
    comprobante en pantalla).

    SIIS-15: el armado —los dos ``render_to_string`` y el ``EmailMultiAlternatives``—
    va adentro del ``try`` junto con el envío. Afuera, un error de plantilla daba
    500 **después** de commiteada la inscripción; la persona reintentaba, la
    idempotencia por ``client_uuid`` devolvía ``creado=False`` y el correo no
    llegaba nunca. ``avisos_resolucion.enviar_aviso`` ya lo hacía así.
    """
    relevamiento = formulario.relevamiento
    if not relevamiento.confirmar_por_email or not formulario.email_contacto:
        return False
    convocatoria = relevamiento.convocatoria
    identificacion = formulario.datos_identificacion or {}
    contexto = {
        "numero": formulario.numero,
        "convocatoria": convocatoria.nombre,
        "segmento": convocatoria.segmento.nombre,
        # Nombre de pila para el saludo, solo con la identidad validada: lo que se tipeó
        # sin validar no sale en un correo oficial, y el saludo es siempre el mismo.
        "nombre": (identificacion.get("nombre") or "").split(" ")[0] if formulario.validado_renaper else "",
        "documento": identificacion.get("dni") or getattr(formulario.ciudadano, "dni", "") or "",
        "enviado_el": timezone.localtime(formulario.creado).strftime("%d/%m/%Y %H:%M"),
        "protocol": protocol,
        "domain": domain or settings.DOMINIO,
        "encabezado_seccion": "Portal Ciudadano",
        **contexto_pie(),
    }
    try:
        cuerpo = render_to_string("portal/inscripcion/email/confirmacion_body.txt", contexto)
        html = render_to_string("portal/inscripcion/email/confirmacion_body.html", contexto)
        mensaje = EmailMultiAlternatives(
            subject=f"Comprobante de inscripción — {convocatoria.nombre}",
            body=cuerpo,
            from_email=None,
            to=[formulario.email_contacto],
        )
        mensaje.attach_alternative(html, "text/html")
        mensaje.send(fail_silently=False)
    except Exception:  # plantilla rota, SMTP caído, rechazo del servidor…
        logger.exception(
            "No se pudo enviar el correo de confirmación del formulario %s (relevamiento %s)",
            formulario.pk,
            relevamiento.pk,
        )
        return False
    return True
