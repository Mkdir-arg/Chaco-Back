"""Rutas de `media/`: un prefijo por superficie y un nombre no adivinable.

Dos cosas viven acá porque son la misma decisión vista de los dos lados:

1. **El prefijo** con el que se guarda cada tipo de archivo. Es lo que
   :mod:`core.views.media` usa para saber **de quién** es un archivo y qué
   capacidad pedir (SEC-09 etapa 2): `/media/adjuntos/…` se resuelve contra
   ``legajos.Adjunto``, `/media/becas/padrones/…` contra la convocatoria, etc.
   Si un modelo cambia su prefijo sin tocar esta tabla, su archivo pasa a ser un
   prefijo desconocido y deja de poder bajarse.
2. **El nombre**, que desde el Cambio 188 es un UUID en todos los campos de
   archivo. Django conservaba el nombre original (`dni.jpg`, `acta.pdf`), así que
   la ruta se adivinaba con un diccionario de cien entradas y el nombre que
   eligió quien sube llegaba al disco. El UUID corta las dos cosas; la
   trazabilidad la da la fila, no el nombre.

Los archivos **ya guardados no se renombran**: la migración de estos ``upload_to``
es solo de estado y la resolución del dueño es por el nombre que tiene la fila,
así que un `adjuntos/dni.pdf` de 2025 se sigue bajando igual.

No confundir con :mod:`core.archivos`, que es otra cosa: el borrado de los
archivos que escribió una operación que después falló (RED-35).
"""

import uuid
from pathlib import Path

from django.utils import timezone

#: Adjuntos genéricos del ciudadano y del legajo (``legajos.Adjunto``).
PREFIJO_ADJUNTO_LEGAJO = "adjuntos/"
#: Foto de perfil del ciudadano (``legajos.Ciudadano.foto``).
PREFIJO_FOTO_CIUDADANO = "ciudadanos/fotos/"
#: Grabación/foto/documento de un contacto (``legajos.HistorialContacto``).
PREFIJO_CONTACTO = "contactos/"
#: Prefijo histórico del F-00 de Dispositivos; solo lo usa el historial de migraciones.
PREFIJO_F00 = "admisiones/f00/"
#: Fotos de un relevamiento edilicio (``programas.FotoInspeccion``, MVP v2 · etapa 4).
PREFIJO_FOTO_INSPECCION = "dispositivos/inspecciones/"
#: Adjuntos de un caso de Becas (``programas.AdjuntoFormulario``).
PREFIJO_ADJUNTO_BECAS = "becas/adjuntos/"
#: Excel del padrón de habilitados (convocatoria y relevamiento).
PREFIJO_PADRON_BECAS = "becas/padrones/"
#: Excel de personas importado a un relevamiento (``programas.ImportacionRelevamiento``, #1471).
PREFIJO_IMPORTACION_BECAS = "becas/importaciones/"
#: Imágenes del .zip del cuerpo de una campaña (``notificaciones.ImagenCampana``, Cambio 285).
#: Va **antes** que el prefijo general de notificaciones en ``REGLAS``: es más largo. Por
#: ``/media/`` las baja quien ve las campañas; al destinatario le llegan incrustadas en el correo
#: (Cambio 292), así que no hay ninguna ruta pública.
PREFIJO_NOTIFICACIONES_IMAGENES = "notificaciones/imagenes/"
#: Excel de destinatarios y HTML del cuerpo de una campaña (``notificaciones.Campana``).
PREFIJO_NOTIFICACIONES = "notificaciones/"
#: Adjuntos de una entrada de la bitácora de turno (``programas.AdjuntoBitacora``).
PREFIJO_ADJUNTO_BITACORA = "dispositivos/bitacora/"
#: Archivos respondidos en el formulario de un tipo de dispositivo (``programas.AdjuntoRespuestaAlta``, P17).
PREFIJO_FORMULARIO_DISPOSITIVO = "dispositivos/formularios/"
#: Archivos respondidos en los formularios de ingreso y egreso de una estadía
#: (``programas.AdjuntoRespuestaIngreso`` y ``AdjuntoRespuestaEgreso``).
PREFIJO_FORMULARIO_ESTADIA = "dispositivos/estadias/formularios/"
#: Fotos de la vivienda y del acceso de un caso de Emergencia (``programas.AdjuntoCaso``).
PREFIJO_ADJUNTO_EMERGENCIA = "emergencia/casos/"
#: Foto del remito de una entrega de kits de Emergencia (``programas.EntregaKit.remito``).
PREFIJO_REMITO_ENTREGA = "emergencia/entregas/"


def nombre_opaco(filename):
    """`dni.JPG` -> `3f2a….jpg`: sin el nombre que eligió quien subió el archivo."""
    return f"{uuid.uuid4().hex}{Path(filename or '').suffix.lower()}"


def ruta_adjunto_legajo(instance, filename):
    return f"{PREFIJO_ADJUNTO_LEGAJO}{nombre_opaco(filename)}"


def ruta_foto_ciudadano(instance, filename):
    return f"{PREFIJO_FOTO_CIUDADANO}{nombre_opaco(filename)}"


def ruta_contacto(instance, filename):
    return f"{PREFIJO_CONTACTO}{nombre_opaco(filename)}"


def ruta_archivo_admision(instance, filename):
    return f"{PREFIJO_F00}{nombre_opaco(filename)}"


def ruta_foto_inspeccion(instance, filename):
    """Con `%Y/%m`: cada relevamiento agrega su tanda de fotos y ninguna pisa a otra."""
    return f"{PREFIJO_FOTO_INSPECCION}{timezone.now():%Y/%m}/{nombre_opaco(filename)}"


def ruta_solicitud_merendero(instance, filename):
    """Solo para el historial: `programas.0083` la nombra como `upload_to`.

    El programa Merenderos se borró (Cambio 452) y ya nada sube por acá.
    """
    return f"merenderos/solicitudes/{timezone.now():%Y/%m}/{nombre_opaco(filename)}"


def ruta_importacion_becas(instance, filename):
    """El Excel de personas de una importación: datos personales, nombre opaco."""
    return f"{PREFIJO_IMPORTACION_BECAS}{timezone.now():%Y/%m}/{nombre_opaco(filename)}"


def ruta_adjunto_bitacora(instance, filename):
    """El acta o la foto de una novedad del turno: `%Y/%m` porque cada turno suma archivos."""
    return f"{PREFIJO_ADJUNTO_BITACORA}{timezone.now():%Y/%m}/{nombre_opaco(filename)}"


def ruta_formulario_dispositivo(instance, filename):
    """Un archivo respondido en el formulario de un tipo: `%Y/%m`, como la bitácora."""
    return f"{PREFIJO_FORMULARIO_DISPOSITIVO}{timezone.now():%Y/%m}/{nombre_opaco(filename)}"


def ruta_formulario_estadia(instance, filename):
    """Un archivo respondido en el formulario de ingreso o egreso: `%Y/%m`, nombre opaco."""
    return f"{PREFIJO_FORMULARIO_ESTADIA}{timezone.now():%Y/%m}/{nombre_opaco(filename)}"


def ruta_adjunto_emergencia(instance, filename):
    """La foto de un caso de Emergencia: una carpeta opaca por caso y nombre opaco.

    La carpeta la da el adjunto (``AdjuntoCaso.carpeta_media``, derivada del caso). Sin
    instancia (``generate_filename(None, …)`` del test de cobertura de prefijos) queda en
    la raíz del prefijo: el prefijo es lo que decide la regla de ``/media/``.
    """
    carpeta = getattr(instance, "carpeta_media", "") or ""
    return f"{PREFIJO_ADJUNTO_EMERGENCIA}{carpeta + '/' if carpeta else ''}{nombre_opaco(filename)}"


def ruta_remito_entrega(instance, filename):
    """La foto del remito de una entrega de kits: carpeta opaca por entrega y nombre opaco.

    La carpeta la da la entrega (``EntregaKit.carpeta_media``). Sin instancia
    (``generate_filename(None, …)`` del test de cobertura de prefijos) queda en la raíz del
    prefijo: el prefijo es lo que decide la regla de ``/media/``.
    """
    carpeta = getattr(instance, "carpeta_media", "") or ""
    return f"{PREFIJO_REMITO_ENTREGA}{carpeta + '/' if carpeta else ''}{nombre_opaco(filename)}"


def ruta_notificacion_excel(instance, filename):
    """La lista de destinatarios de una campaña: correos de personas, nombre opaco."""
    return f"{PREFIJO_NOTIFICACIONES}excel/{nombre_opaco(filename)}"


def ruta_notificacion_html(instance, filename):
    """El HTML **original** que subió el operador; lo que se envía es la copia saneada."""
    return f"{PREFIJO_NOTIFICACIONES}html/{nombre_opaco(filename)}"


def ruta_notificacion_imagen(instance, filename):
    """Una imagen publicada de una campaña: carpeta por token del paquete, nombre opaco.

    Sin token (``generate_filename(None, …)`` del test de cobertura de prefijos) queda en la
    raíz del prefijo: el prefijo es lo que decide la regla de ``/media/``.
    """
    carpeta = f"{instance.token}/" if getattr(instance, "token", None) else ""
    return f"{PREFIJO_NOTIFICACIONES_IMAGENES}{carpeta}{nombre_opaco(filename)}"
