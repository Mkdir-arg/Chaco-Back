"""`/media/`: quién puede bajar **qué** archivo (SEC-09 etapa 2).

La etapa 1 (#538) sacó `/media/` de nginx y lo dejó detrás de `login_required`.
Eso cerró lo que podía mirar cualquiera desde internet, pero adentro quedaba
todo abierto: con una sesión de backoffice —la de un territorial de Becas, la de
un operador de Dispositivos, la de una cuenta recién creada sin un solo rol— se
bajaba el Excel del padrón de cualquier convocatoria, el F-00 de cualquier
dispositivo y la foto de DNI de cualquier ciudadano. `login_required` era todo
el control.

Acá se resuelve el **dueño** del archivo por el prefijo de su ruta y se evalúa
la misma capacidad, con el mismo alcance, que pide la pantalla por la que ese
archivo se ve. Las reglas están en :data:`REGLAS`, una por prefijo; un prefijo
que no está en la tabla no se sirve (404 y un aviso en el log, que es la forma
de enterarse de que un modelo nuevo se olvidó de registrarse).

Decisiones que vale la pena tener escritas:

- **Por nombre de archivo, no por id.** El dueño se busca con el `name` que tiene
  la fila (`Adjunto.objects.filter(archivo=ruta)`), así que los blobs guardados
  antes del `upload_to` con UUID se siguen bajando sin renombrar nada.
- **Sin fila, 404.** Un blob huérfano en el disco no tiene quién lo autorice.
- **Siempre `attachment` + `nosniff`,** igual que el bloque `/protected-media/`
  de nginx: es lo que evita que un archivo subido se interprete como HTML en el
  origen del sitio (la mitigación de fondo de SEC-15). Los `<img>` del detalle
  del ciudadano y de las respuestas de Becas no se ven afectados: la carga de
  subrecursos ignora `Content-Disposition`.
- **`MEDIA_X_ACCEL` cambia quién entrega los bytes, nunca quién puede.** Apagado
  —el default, que es el comportamiento de hoy— los entrega Django con
  `FileResponse`. Prendido, la respuesta sale vacía con
  `X-Accel-Redirect: /protected-media/<ruta>` y los entrega el servidor de
  adelante sin pasar por Python. Lo segundo necesita que el ingress tenga ese
  `location internal` (nginx ya lo tiene; en ECOM es D-09/H-05), por eso viene
  apagado.
"""

import logging
import posixpath
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation
from django.http import FileResponse, Http404, HttpResponse
from django.utils._os import safe_join
from django.views.decorators.http import require_safe

from core import rbac
from core import rutas_media as rutas

logger = logging.getLogger(__name__)

#: Lo que nginx expone como `location internal` para `X-Accel-Redirect`.
PREFIJO_INTERNO = "/protected-media/"


def _ruta_segura(path):
    """Ruta relativa normalizada, o ``None`` si no puede ser un archivo de `media/`.

    Corta tres cosas: salir de `MEDIA_ROOT` (`../`), los separadores de Windows
    —que `safe_join` no mira en POSIX— y los caracteres de control. Los dos
    últimos importan sobre todo con `X-Accel-Redirect`: la ruta termina adentro
    de un header, y un `\\r\\n` ahí parte la respuesta en dos.
    """
    if not path:
        return None
    if any(c in path for c in "\r\n\x00"):
        return None
    normal = posixpath.normpath(path.replace("\\", "/"))
    if normal in (".", "/") or normal.startswith("/") or normal == ".." or normal.startswith("../"):
        return None
    try:
        safe_join(settings.MEDIA_ROOT, normal)
    except (SuspiciousFileOperation, ValueError):
        return None
    return normal


# --------------------------------------------------------------------------- #
# Resolución del dueño, un prefijo por superficie.
#
# Cada resolver devuelve True (puede), False (403) o None (no hay dueño → 404).
# Los imports son diferidos a propósito: `core` lo carga medio repo y no puede
# depender de `legajos` ni de `programas` al importarse.
# --------------------------------------------------------------------------- #


def _adjunto_de_legajo(user, ruta):
    from legajos.models import Adjunto

    if not Adjunto.objects.filter(archivo=ruta).exists():
        return None
    return rbac.puede(user, "ciudadano.ver")


def _foto_de_ciudadano(user, ruta):
    from legajos.models import Ciudadano

    if not Ciudadano.objects.filter(foto=ruta).exists():
        return None
    # La foto se ve en el detalle (``ciudadano.ver``) **y** se sube desde el formulario
    # de edición (``ciudadano_edit_form.html``, que se sirve bajo ``ciudadano.editar``),
    # donde el widget rinde el «Actualmente: <a href="/media/…">» del archivo ya
    # guardado. Ver la regla de :data:`REGLAS` sobre por qué van las dos.
    return rbac.puede_alguna(user, ("ciudadano.ver", "ciudadano.editar"))


def _archivo_de_contacto(user, ruta):
    from legajos.models import HistorialContacto

    if not HistorialContacto.objects.filter(archivo_adjunto=ruta).exists():
        return None
    return rbac.puede(user, "ciudadano.ver")


def _archivo_de_f00(user, ruta):
    """El F-00 ya no tiene dueño: 404 para todo `admisiones/f00/`.

    El circuito de la versión 1 y sus tablas se dieron de baja. Se conserva la
    denegación para los blobs históricos: no hay dueño que autorice su descarga.
    El prefijo y su función ``upload_to`` siguen disponibles porque una migración
    aplicada importa esa función al reconstruir el esquema desde cero.
    """
    return None


def _foto_de_inspeccion(user, ruta):
    """La foto de un relevamiento edilicio: la ve quien ve el relevamiento.

    Una sola regla con la pantalla (`programas.services.inspecciones.inspecciones_visibles`):
    el coordinador en su alcance, el agente **solo en lo que tiene asignado** y quien opera
    alguna institución que ocupa el edificio.

    Quien no lo ve recibe ``None`` (404), el mismo cuerpo que un archivo inexistente: un 403
    le confirmaría a otra institución que esa foto existe (aislamiento entre instituciones).
    """
    from programas.models import FotoInspeccion
    from programas.services.inspecciones import inspecciones_visibles

    foto = FotoInspeccion.objects.filter(archivo=ruta).only("pk", "inspeccion_id").first()
    if foto is None:
        return None
    return True if inspecciones_visibles(user).filter(pk=foto.inspeccion_id).exists() else None


def _adjunto_de_becas(user, ruta):
    from programas.models import AdjuntoFormulario
    from programas.services.autorizacion import assert_alcance_formulario

    adjunto = (
        AdjuntoFormulario.objects.select_related("formulario__relevamiento__convocatoria__segmento")
        .filter(archivo=ruta)
        .first()
    )
    if adjunto is None:
        return None
    try:
        assert_alcance_formulario(user, adjunto.formulario)
    except PermissionDenied:
        return False
    return True


def _padron_de_becas(user, ruta):
    """El padrón es la lista de habilitados completa: mismo alcance que su carga.

    La ficha proponía `es_admin_becas`, pero el que lo **sube** es quien edita la
    convocatoria o el relevamiento (`convocatorias_visibles` /
    `assert_alcance_relevamiento`), que incluye al Coordinador: pedir admin para
    bajarlo dejaba afuera a quien lo cargó. Se usa el guard de la carga.
    """
    from programas.models import Convocatoria, Relevamiento
    from programas.services.autorizacion import assert_alcance_relevamiento, convocatorias_visibles

    convocatoria = Convocatoria.objects.filter(padron_archivo=ruta).first()
    if convocatoria is not None:
        try:
            return convocatorias_visibles(user).filter(pk=convocatoria.pk).exists()
        except PermissionDenied:
            return False
    relevamiento = Relevamiento.objects.select_related("convocatoria__segmento").filter(padron_archivo=ruta).first()
    if relevamiento is None:
        return None
    try:
        assert_alcance_relevamiento(user, relevamiento)
    except PermissionDenied:
        return False
    return True


def _importacion_de_becas(user, ruta):
    """El Excel de una importación: solo quien puede importar en **ese** relevamiento (#1470, G-5).

    Trae los datos personales de todas las personas importadas, así que ver el relevamiento no
    alcanza: pide la capacidad de importar, evaluada en Becas, más el alcance del relevamiento.
    """
    from programas.models import ImportacionRelevamiento
    from programas.services.autorizacion import CAP_RELEVAMIENTO_IMPORTAR, assert_alcance_relevamiento, programa_becas

    importacion = (
        ImportacionRelevamiento.objects.select_related("relevamiento__convocatoria__segmento")
        .filter(archivo=ruta, relevamiento__eliminado_en__isnull=True)
        .first()
    )
    if importacion is None:
        return None
    try:
        assert_alcance_relevamiento(user, importacion.relevamiento)
    except PermissionDenied:
        return False
    return rbac.puede(user, CAP_RELEVAMIENTO_IMPORTAR, programa=programa_becas(user))


def _archivo_de_campana(user, ruta):
    """El Excel y el HTML de una campaña: los mira quien ve las campañas.

    Ninguna pantalla los enlaza —la lista sale de la base y la vista previa del HTML
    saneado tiene su propia vista—, pero el campo existe y el contrato de esta tabla es
    que todo `FileField` tenga dueño.
    """
    from django.db.models import Q

    from notificaciones.models import Campana

    if not Campana.objects.filter(Q(archivo_excel=ruta) | Q(archivo_html=ruta)).exists():
        return None
    return rbac.puede(user, "notificacion.ver")


def _imagen_de_campana(user, ruta):
    """Una imagen del .zip de una campaña, por `/media/`: la mira quien ve las campañas.

    El destinatario del correo no pasa por acá: la recibe incrustada en el correo (Cambio 292).
    Esta regla existe porque el contrato de la tabla es que todo `FileField` tenga dueño.
    """
    from notificaciones.models import ImagenCampana

    if not ImagenCampana.objects.filter(archivo=ruta).exists():
        return None
    return rbac.puede(user, "notificacion.ver")


def _adjunto_de_bitacora(user, ruta):
    """El acta de una novedad del turno: la ve quien ve **ese** dispositivo.

    Mismo alcance que la bitácora en pantalla: `dispositivo.ver` evaluada con la
    asignación al dispositivo concreto, no con la capacidad suelta. Un operador de otra
    institución tiene `dispositivo.ver` y no tiene por qué leer las actas de esta.

    Siempre ``True`` o ``None``, nunca ``False``: el archivo ajeno responde 404, igual que el
    inexistente, para que un 403 no confirme que existe.
    """
    from programas.models import AdjuntoBitacora, EntradaBitacora
    from programas.services.dispositivos import (
        alcance_de_edificios,
        puede_operar_dispositivo,
        q_edificios_en_alcance,
    )

    adjunto = AdjuntoBitacora.objects.select_related("dispositivo").filter(archivo=ruta).first()
    if adjunto is None:
        return None
    # Sin alcance sobre ese dispositivo, el mismo 404 que un archivo inexistente.
    if not puede_operar_dispositivo(user, adjunto.dispositivo, "dispositivo.ver"):
        return None
    if alcance_de_edificios(user, adjunto.dispositivo, "dispositivo.ver").todo:
        return True
    # El archivo sigue a su novedad (Cambio 523): se ve si alguna de las novedades que lo comparten es visible.
    visible = EntradaBitacora.objects.filter(
        q_edificios_en_alcance(user, "dispositivo.ver", "dispositivo_id", "edificio_id"), adjuntos=adjunto
    ).exists()
    return True if visible else None


def _adjunto_de_emergencia(user, ruta):
    """La foto de la vivienda o del acceso de un caso de Emergencia: la mesa y la guardia que recibe a la familia.

    Es un dato personal de la familia (RU-17). La ven dos y nadie más:

    * **La mesa**, que ve todos los casos del programa (RU-10): alcanza con operar o
      supervisar en el programa EMERGENCIA.
    * **La guardia del dispositivo de la derivación vigente** del caso —pendiente o aceptada:
      la que está por recibir a la familia o ya la tiene alojada—, con `dispositivo.admitir`
      y alcance sobre **ese** dispositivo (RU-8, RU-9). La de otro dispositivo, o la de uno
      al que el caso estuvo derivado y ya no (rechazada, vencida, cancelada), no. Con el caso
      cerrado deja de verlas: ya no hay nadie a quien recibir ni alojar.

    Son las dos pantallas que las muestran: la ficha del caso (E3) y «Llegadas» (E6).
    """
    from programas.models import AdjuntoCaso, CasoEmergencia, Derivacion
    from programas.services.dispositivos import puede_operar_edificio
    from programas.services.emergencia_programa import puede_operar_la_mesa

    adjunto = AdjuntoCaso.objects.filter(archivo=ruta).values_list("caso_id", flat=True).first()
    if adjunto is None:
        return None
    if puede_operar_la_mesa(user):
        return True
    vigente = (
        Derivacion.objects.filter(clave_vigente=adjunto)
        .exclude(caso__estado=CasoEmergencia.Estado.CERRADO)
        .select_related("dispositivo")
        .first()
    )
    return vigente is not None and puede_operar_edificio(
        user, vigente.dispositivo, vigente.edificio_id, "dispositivo.admitir"
    )


def _remito_de_entrega(user, ruta):
    """La foto del remito de una entrega de kits: la mesa y el Equipo del dispositivo destino.

    La mesa ve todas las entregas; la guardia, solo las de su dispositivo (RN-4.8), con la
    misma regla que la deja recibirlas: ``emergencia.recibir_kit`` evaluada con el Equipo de
    **ese** dispositivo. A cualquier otro se le contesta como si el archivo no existiera
    (404): ni la ruta confirma que esa institución recibió una entrega.
    """
    from programas.models import EntregaKit
    from programas.services.dispositivos import puede_operar_edificio
    from programas.services.emergencia_programa import CAP_RECIBIR_KIT, puede_operar_la_mesa

    entrega = EntregaKit.objects.select_related("dispositivo").filter(remito=ruta).first()
    if entrega is None:
        return None
    if puede_operar_la_mesa(user):
        return True
    return True if puede_operar_edificio(user, entrega.dispositivo, entrega.edificio_id, CAP_RECIBIR_KIT) else None


def _archivo_de_formulario_dispositivo(user, ruta):
    """Un archivo respondido en el formulario «Crear dispositivo» o «Crear edificio» del tipo (P17, Cambio 625).

    Lo enlaza la solapa Datos del detalle (P4) y los modales de edición, así que alcanza con
    `dispositivo.ver` **o** `dispositivo.editar` sobre **esa** institución, con su alcance. En
    «Crear edificio» la institución es la que respondió, no cualquiera del predio. Al de otra
    institución se le contesta como si el archivo no existiera (404): ni la ruta confirma que
    hay un dispositivo con ese archivo.
    """
    from programas.models import AdjuntoRespuestaAlta, AdjuntoRespuestaAltaEdificio, AdjuntoRespuestaRelevamiento
    from programas.services.dispositivos import puede_operar_dispositivo, puede_operar_edificio
    from programas.services.inspecciones import inspecciones_visibles

    def en_alcance_de_la_institucion(adjunto):
        dispositivo = adjunto.respuestas.dispositivo
        return puede_operar_dispositivo(user, dispositivo, "dispositivo.ver") or puede_operar_dispositivo(
            user, dispositivo, "dispositivo.editar"
        )

    def en_alcance_del_edificio(adjunto):
        dispositivo, edificio_id = adjunto.respuestas.dispositivo, adjunto.respuestas.edificio_id
        return puede_operar_edificio(user, dispositivo, edificio_id, "dispositivo.ver") or puede_operar_edificio(
            user, dispositivo, edificio_id, "dispositivo.editar"
        )

    # Cambio 625: el archivo de «Crear edificio» es de la institución que lo respondió, no del
    # edificio: en un predio compartido la otra institución no lo ve (mismo 404). Además se acota
    # por el edificio (alcance «Edificios» del Equipo); el de «Crear dispositivo», por la institución.
    for modelo, en_alcance in (
        (AdjuntoRespuestaAlta, en_alcance_de_la_institucion),
        (AdjuntoRespuestaAltaEdificio, en_alcance_del_edificio),
    ):
        adjunto = modelo.objects.select_related("respuestas__dispositivo").filter(archivo=ruta).first()
        if adjunto is not None:
            return True if en_alcance(adjunto) else None
    # El archivo de un campo del formulario «Relevamiento»: lo ve quien ve el relevamiento
    # (`inspecciones_visibles`, la misma regla que las fotos).
    del_relevamiento = AdjuntoRespuestaRelevamiento.objects.filter(archivo=ruta).only("pk", "inspeccion_id").first()
    if del_relevamiento is None:
        return None
    return True if inspecciones_visibles(user).filter(pk=del_relevamiento.inspeccion_id).exists() else None


def _archivo_de_formulario_estadia(user, ruta):
    """Un archivo respondido en el formulario de ingreso o de egreso de una estadía.

    Lo enlaza P7 (detalle de la estadía), que exige `dispositivo.ver` con alcance sobre el
    dispositivo **y** `ciudadano.ver` (muestra la historia de una persona). Esta regla pide
    lo mismo; con cualquiera de las dos faltando, el mismo 404 que un archivo inexistente.
    """
    from programas.models import AdjuntoRespuestaEgreso, AdjuntoRespuestaIngreso
    from programas.services.dispositivos import puede_operar_plaza

    adjunto = None
    for modelo in (AdjuntoRespuestaIngreso, AdjuntoRespuestaEgreso):
        adjunto = modelo.objects.select_related("respuestas__estadia__dispositivo").filter(archivo=ruta).first()
        if adjunto is not None:
            break
    if adjunto is None:
        return None
    if not rbac.puede(user, "ciudadano.ver"):
        return None
    estadia = adjunto.respuestas.estadia
    # La misma regla que P7: la estadía es del edificio de su plaza.
    return True if puede_operar_plaza(user, estadia.dispositivo, estadia.plaza_id, "dispositivo.ver") else None


#: Prefijo -> resolver, uno por cada prefijo de :mod:`core.rutas_media`. El orden
#: importa: gana el primero que matchea, así que los más largos van primero. Un
#: `FileField` nuevo entra acá o su archivo no se puede bajar (lo fija
#: `test_media_protegida.CoberturaDePrefijosTests`).
#:
#: **La capacidad de una regla es la de las pantallas que muestran ese archivo, no solo
#: la de «ver»** (seguimiento de #643). Un archivo se ve desde la pantalla que lo lista,
#: pero también desde la que lo **sube** —el widget de un `FileField` con valor rinde
#: «Actualmente: <a href="/media/…">»— y desde la que lo tiene que leer para **decidir**.
#: Pedir solo el `*.ver` dejaba a un rol de alta de un módulo mirando un link que le
#: contestaba 403, y a un admisor con 403 sobre el F-00 que él mismo cargó. Que los roles
#: reales tuvieran igual el `*.ver` era una coincidencia, no una garantía.
REGLAS = (
    (rutas.PREFIJO_ADJUNTO_BECAS, _adjunto_de_becas),
    (rutas.PREFIJO_PADRON_BECAS, _padron_de_becas),
    (rutas.PREFIJO_IMPORTACION_BECAS, _importacion_de_becas),
    (rutas.PREFIJO_ADJUNTO_LEGAJO, _adjunto_de_legajo),
    (rutas.PREFIJO_FOTO_CIUDADANO, _foto_de_ciudadano),
    (rutas.PREFIJO_CONTACTO, _archivo_de_contacto),
    (rutas.PREFIJO_F00, _archivo_de_f00),
    (rutas.PREFIJO_FOTO_INSPECCION, _foto_de_inspeccion),
    (rutas.PREFIJO_NOTIFICACIONES_IMAGENES, _imagen_de_campana),
    (rutas.PREFIJO_NOTIFICACIONES, _archivo_de_campana),
    (rutas.PREFIJO_ADJUNTO_BITACORA, _adjunto_de_bitacora),
    (rutas.PREFIJO_FORMULARIO_DISPOSITIVO, _archivo_de_formulario_dispositivo),
    (rutas.PREFIJO_FORMULARIO_ESTADIA, _archivo_de_formulario_estadia),
    (rutas.PREFIJO_ADJUNTO_EMERGENCIA, _adjunto_de_emergencia),
    (rutas.PREFIJO_REMITO_ENTREGA, _remito_de_entrega),
)


def _autorizar(user, ruta):
    for prefijo, resolver in REGLAS:
        if ruta.startswith(prefijo):
            return resolver(user, ruta)
    logger.warning("media: prefijo sin regla de pertenencia (%s)", ruta.split("/", 1)[0])
    return None


@require_safe
@login_required
def media_protegida(request, path):
    """Sirve `media/<path>` si el usuario puede ver **ese** archivo."""
    ruta = _ruta_segura(path)
    if ruta is None:
        raise Http404("Archivo inexistente.")

    try:
        permitido = _autorizar(request.user, ruta)
    except PermissionDenied:
        # `programa_becas()` y compañía levantan esto cuando el programa no está
        # configurado: eso es una denegación, no un 500.
        permitido = False
    if permitido is None:
        raise Http404("Archivo inexistente.")
    if not permitido:
        raise PermissionDenied("No tiene acceso a este archivo.")

    if settings.MEDIA_X_ACCEL:
        respuesta = HttpResponse()
        # `Content-Type` vacío: lo pone el servidor de adelante al servir el
        # archivo. Si lo mandáramos nosotros, nginx lo respeta y volvemos a
        # adivinar el tipo desde la extensión.
        del respuesta["Content-Type"]
        # `quote`: el header es una **URI**, no un nombre de archivo. Los nombres
        # nuevos son UUID en hex, pero los legacy conservan el original —con
        # espacios y acentos—, y ahí sin escapar nginx recorta en el primer
        # espacio y Django ni siquiera puede armar el header (los headers son
        # latin-1). nginx lo decodifica antes de buscar el `location`.
        respuesta["X-Accel-Redirect"] = f"{PREFIJO_INTERNO}{quote(ruta)}"
    else:
        try:
            completa = safe_join(settings.MEDIA_ROOT, ruta)
            respuesta = FileResponse(open(completa, "rb"), as_attachment=True)
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError, SuspiciousFileOperation, OSError) as exc:
            raise Http404("Archivo inexistente.") from exc
    respuesta["X-Content-Type-Options"] = "nosniff"
    return respuesta
