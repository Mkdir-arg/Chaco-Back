"""Valida el Excel de una importación sin crear ningún caso (#1473, análisis #1470).

``iniciar`` guarda el archivo y lanza :func:`validar` en un hilo, como ``proceso_masivo``: con
1.000 filas, consultar Base de Personas tarda minutos. El resultado queda en la
``ImportacionRelevamiento``:

- ``LISTA``: sin errores graves. Las personas quedan en ``FilaImportacion`` con su identidad
  resuelta, para que el alta no salga a la red con los locks tomados (E-2).
- ``CON_ERRORES``: el Excel subido se descarta (G-5). Si se lo pudo leer, ``archivo`` pasa a ser
  una copia con las celdas resaltadas y la columna «Errores» (RF-4).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from functools import cache, partial
from io import BytesIO
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from core.hilos import en_un_hilo
from legajos.models import Ciudadano
from programas.models import FilaImportacion, Formulario, ImportacionRelevamiento, Relevamiento
from programas.services.becas import definicion_formulario
from programas.services.campo import mensaje_pausa, revisar_carga
from programas.services.catalogo_geografico import par_coherente_en_catalogo
from programas.services.cupo import get_cupo_stats
from programas.services.identidad import ORIGEN_PADRON, diferencias_con_el_legajo, identificar
from programas.services.importacion_relevamiento import (
    COLUMNAS_PERSONA,
    FILA_CLAVES,
    FILA_ENCABEZADOS,
    HOJA_PERSONAS,
    PRIMERA_FILA_DATOS,
)
from programas.services.inscripcion_publica import dnis_en_convocatoria
from programas.services.lectura_importacion import CLAVE_ERRORES, leer, problema, texto_de
from programas.services.padron import abrir_excel, filas_del_padron
from programas.services.respuestas import foto_definicion, respuestas_desde_legacy

logger = logging.getLogger(__name__)

Estado = ImportacionRelevamiento.Estado

ESTADOS_IMPORTABLES = (Relevamiento.Estado.ASIGNADO, Relevamiento.Estado.EN_CURSO)
#: Sin latido durante este tiempo, quien validaba se cayó. Entre dos latidos entra, de sobra,
#: una consulta a Base de Personas que agota sus reintentos.
SIN_SENAL = timedelta(minutes=5)
LATIDO_CADA = timedelta(seconds=5)
#: Lo que se guarda para mostrar. La copia marcada los lleva todos.
MAX_PROBLEMAS = 1000
LOTE = 500

DNI_REPETIDO = "Está repetido en el archivo (fila {fila})."
DNI_CON_CASO = "Ya tiene un caso en esta convocatoria."
FUERA_DEL_PADRON = "No figura en el padrón con ese DNI y sexo."
FALLECIDA = "Base de Personas la informa como fallecida."
ERROR_NO_PREVISTO = "No se pudo terminar la validación. Volvé a subir el archivo."
INTERRUMPIDA = "La validación se interrumpió. Volvé a subir el archivo."
REEMPLAZADA = "Se subió otro archivo antes de confirmar este."

_ETIQUETAS = {"nombre": "el nombre", "apellido": "el apellido", "fecha_nacimiento": "la fecha de nacimiento"}
_DNI = next(columna for columna in COLUMNAS_PERSONA if columna.clave == "dni")
_RELLENO_ERROR = PatternFill("solid", fgColor="FFC7CE")


# ── Subida ───────────────────────────────────────────────────────────────────


def motivo_no_importable(relevamiento):
    """Por qué no se le puede importar ahora, o ``""`` (RN-1). Se mira al validar y al confirmar."""
    if relevamiento.estado not in ESTADOS_IMPORTABLES:
        return "Solo se puede importar a un relevamiento asignado o en curso."
    pausa = mensaje_pausa(relevamiento)
    if pausa:
        return pausa
    if not relevamiento.habilitado_en(timezone.now()):
        return "El relevamiento está fuera de su período."
    return ""


def iniciar(relevamiento, archivo, usuario, *, ejecutor=None):
    """Guarda el Excel y lanza la validación. ``ValidationError`` si no corresponde o no es un Excel.

    ``ejecutor`` se inyecta para correrla sincrónica en los tests."""
    if not (getattr(archivo, "name", "") or "").lower().endswith(".xlsx"):
        raise ValidationError("El archivo debe ser un Excel (.xlsx).")
    abrir_excel(archivo, sujeto="El archivo").close()
    archivo.seek(0)
    with transaction.atomic():
        # El candado ordena dos subidas a la vez: la segunda ve la importación de la primera.
        rel = Relevamiento.objects.select_for_update().get(pk=relevamiento.pk)
        motivo = motivo_no_importable(rel)
        if motivo:
            raise ValidationError(motivo)
        _cerrar_anteriores(rel)
        importacion = ImportacionRelevamiento.objects.create(
            relevamiento=rel, usuario=usuario, archivo=archivo, latido=timezone.now()
        )
        transaction.on_commit(partial(ejecutor or en_un_hilo, partial(_trabajo, importacion.pk)))
    return importacion


def _cerrar_anteriores(relevamiento):
    """Una a la vez (RF-10), y sin dejar guardados datos personales de los intentos que ya no sirven."""
    anteriores = relevamiento.importaciones.select_for_update().exclude(estado=Estado.TERMINADA)
    for anterior in anteriores.exclude(estado=Estado.CON_ERRORES, archivo="").defer("errores", "advertencias"):
        if anterior.estado == Estado.EN_CURSO:
            raise ValidationError("Ya hay una importación en curso en este relevamiento.")
        cambios = {"archivo": "", "modificado": timezone.now()}
        if anterior.estado == Estado.VALIDANDO:
            if anterior.latido and anterior.latido > timezone.now() - SIN_SENAL:
                raise ValidationError("Ya se está validando otro archivo en este relevamiento.")
            cambios.update(estado=Estado.CON_ERRORES, errores=[problema(INTERRUMPIDA)], terminada_en=timezone.now())
        elif anterior.estado == Estado.LISTA:
            cambios.update(estado=Estado.CON_ERRORES, errores=[problema(REEMPLAZADA)], terminada_en=timezone.now())
        ImportacionRelevamiento.objects.filter(pk=anterior.pk).update(**cambios)
        anterior.filas.all().delete()
        borrar_tras_commit(anterior.archivo)


def borrar_tras_commit(archivo):
    if archivo:
        transaction.on_commit(partial(archivo.storage.delete, archivo.name))


# ── Validación ───────────────────────────────────────────────────────────────


def _trabajo(importacion_pk):
    importacion = ImportacionRelevamiento.objects.select_related(
        "relevamiento__convocatoria__segmento", "relevamiento__convocatoria__subsegmento"
    ).get(pk=importacion_pk)
    try:
        validar(importacion)
    except Exception:  # noqa: BLE001 - corre en un hilo: la importación es el único lugar donde se puede informar
        logger.exception("importación %s: la validación falló", importacion_pk)
        _terminar(importacion, errores=[problema(ERROR_NO_PREVISTO)])


def validar(importacion):
    """Revisa el archivo entero y deja la importación ``LISTA`` o ``CON_ERRORES``."""
    relevamiento = importacion.relevamiento
    motivo = motivo_no_importable(relevamiento)
    if motivo:
        return _terminar(importacion, errores=[problema(motivo)])
    definicion = definicion_formulario(relevamiento)
    try:
        with importacion.archivo.open("rb") as archivo:
            lectura = leer(archivo, definicion)
    except ValidationError as exc:
        return _terminar(importacion, errores=[problema(exc.messages[0])])

    latir = _Latido(importacion, len(lectura.filas))
    padron = revisar_contra_la_base(relevamiento, lectura)
    identidades = {}
    if not any(error["fila"] is None for error in lectura.errores):
        # Con el archivo rechazado entero —más filas que lugares— no se sale a consultar por todas.
        identidades = _identificar(relevamiento, lectura, padron, latir)
    if lectura.errores:
        lectura.errores.sort(key=_por_fila)
        return _terminar(importacion, lectura=lectura, errores=lectura.errores)

    _advertir_diferencias(lectura, identidades)
    _advertir_respuestas(relevamiento, lectura, definicion, latir)
    lectura.advertencias.sort(key=_por_fila)
    return _dejar_lista(importacion, lectura, identidades)


def revisar_contra_la_base(relevamiento, lectura):
    """Repetidos, duplicados, padrón y cupo del segmento (RN-4). Devuelve las filas del padrón."""
    convocatoria = relevamiento.convocatoria
    errores = lectura.errores
    vistos = {}
    for fila in lectura.filas:
        dni = fila.persona["dni"]
        if not dni:
            continue
        if dni in vistos:
            errores.append(problema(DNI_REPETIDO.format(fila=vistos[dni]), fila.numero, _DNI))
        else:
            vistos[dni] = fila.numero

    dnis = list(vistos)
    con_caso = set()
    for inicio in range(0, len(dnis), LOTE):
        con_caso |= dnis_en_convocatoria(convocatoria, dnis[inicio : inicio + LOTE])
    padron = filas_del_padron(relevamiento, dnis)
    for fila in lectura.filas:
        dni, sexo = fila.persona["dni"], fila.persona["sexo"]
        if dni in con_caso:
            errores.append(problema(DNI_CON_CASO, fila.numero, _DNI))
        if padron is not None and dni and sexo and (dni, sexo) not in padron:
            errores.append(problema(FUERA_DEL_PADRON, fila.numero, _DNI))

    # Una convocatoria informativa no aprueba a nadie, así que no ocupa lugares del segmento.
    if not convocatoria.es_informativa:
        libres = get_cupo_stats(convocatoria.segmento)["cupo_disponible"]
        if len(lectura.filas) > libres:
            errores.append(
                problema(f"El archivo tiene {len(lectura.filas)} personas y al segmento le quedan {libres} lugares.")
            )
    return padron


def _identificar(relevamiento, lectura, padron, latir):
    """``{número de fila: identidad}`` de las filas sin errores. Sale a la red: nunca dentro de un lock."""
    con_error = {error["fila"] for error in lectura.errores}
    identidades = {}
    sin_respuesta = 0
    for avance, fila in enumerate(lectura.filas, start=1):
        latir(avance)
        if fila.numero in con_error:
            continue
        dni, sexo = fila.persona["dni"], fila.persona["sexo"]
        identidad = identificar(relevamiento, dni, sexo, fila=(padron or {}).get((dni, sexo)))
        if identidad["fallecido"]:
            lectura.errores.append(problema(FALLECIDA, fila.numero, _DNI))
        sin_respuesta += bool(identidad["error"] and not identidad["no_encontrado"] and not identidad["validado"])
        identidades[fila.numero] = identidad
    if sin_respuesta:
        lectura.advertencias.append(
            problema(
                f"Base de Personas no respondió por {sin_respuesta} personas. Entran con la identidad sin validar."
            )
        )
    return identidades


def _advertir_diferencias(lectura, identidades):
    """G-2: manda la fuente acreditada o el legajo; el revisor tiene que ver que el Excel decía otra cosa."""
    dnis = [fila.persona["dni"] for fila in lectura.filas]
    legajos = {
        ciudadano.dni: ciudadano
        for inicio in range(0, len(dnis), LOTE)
        for ciudadano in Ciudadano.objects.filter(dni__in=dnis[inicio : inicio + LOTE]).only(
            "dni", "nombre", "apellido", "fecha_nacimiento"
        )
    }
    for fila in lectura.filas:
        identidad = identidades[fila.numero]
        fuentes = []
        if identidad["validado"]:
            nombre = "el padrón" if identidad["origen"] == ORIGEN_PADRON else "Base de Personas"
            fuentes.append((nombre, SimpleNamespace(**identidad["datos"])))
        if fila.persona["dni"] in legajos:
            fuentes.append(("el legajo", legajos[fila.persona["dni"]]))
        for nombre, fuente in fuentes:
            for campo, (oficial, _) in diferencias_con_el_legajo(fuente, fila.persona).items():
                aviso = f"{_ETIQUETAS[campo]} del Excel es «{fila.persona[campo]}» y en {nombre} figura «{oficial}»."
                aviso = aviso[0].upper() + aviso[1:]
                fila.observaciones.append(aviso)
                lectura.advertencias.append(problema(aviso, fila.numero))


def _advertir_respuestas(relevamiento, lectura, definicion, latir):
    """Anticipa las observaciones con las que va a nacer cada caso, con la misma regla que la app (RN-5)."""
    foto = foto_definicion(relevamiento, definicion)
    par_coherente = cache(par_coherente_en_catalogo)
    ahora = timezone.now()
    for fila in lectura.filas:
        latir(len(lectura.filas))
        respuestas = respuestas_desde_legacy({}, fila.fijos, fila.persona, foto) | fila.respuestas
        caso = Formulario(relevamiento=relevamiento, definicion=foto, respuestas=respuestas, capturado_en=ahora)
        lectura.advertencias.extend(
            problema(aviso, fila.numero) for aviso in revisar_carga(caso, par_coherente=par_coherente).observaciones
        )


class _Latido:
    """Avance y señal de vida, sin escribir en cada fila."""

    def __init__(self, importacion, total):
        self.importacion = importacion
        self.ultimo = None
        self.total = total
        self(0)

    def __call__(self, avance):
        ahora = timezone.now()
        if self.ultimo and ahora - self.ultimo < LATIDO_CADA:
            return
        self.ultimo = ahora
        ImportacionRelevamiento.objects.filter(pk=self.importacion.pk, estado=Estado.VALIDANDO).update(
            latido=ahora, total_filas=self.total, procesadas=avance
        )


# ── Resultado ────────────────────────────────────────────────────────────────


def _por_fila(uno):
    """Los que no dependen de la fila van primero: explican todo lo demás."""
    return uno["fila"] or 0


def acotar(problemas):
    if len(problemas) <= MAX_PROBLEMAS:
        return problemas
    resto = total(problemas[MAX_PROBLEMAS:])
    return [*problemas[:MAX_PROBLEMAS], {**problema(f"Y {resto} más."), "cantidad": resto}]


def total(problemas):
    return sum(uno.get("cantidad", 1) for uno in problemas)


def agrupar(advertencias):
    """Una por mensaje, con la cantidad: que a 500 personas les falte lo mismo es un solo aviso."""
    grupos = {}
    for advertencia in advertencias:
        clave = (advertencia["columna"], advertencia["mensaje"])
        grupos.setdefault(clave, {**advertencia, "cantidad": 0})["cantidad"] += 1
    return list(grupos.values())


def _tomar(importacion):
    """La fila bloqueada si todavía se está validando. Si otra subida la dio por caída, su resultado no vale."""
    vigentes = ImportacionRelevamiento.objects.select_for_update().filter(pk=importacion.pk, estado=Estado.VALIDANDO)
    return vigentes.values_list("pk", flat=True).first() is not None


def _dejar_lista(importacion, lectura, identidades):
    with transaction.atomic():
        if not _tomar(importacion):
            return
        FilaImportacion.objects.bulk_create(
            [
                FilaImportacion(
                    importacion=importacion,
                    numero=fila.numero,
                    datos={"persona": fila.persona, "fijos": fila.fijos, "respuestas": fila.respuestas},
                    identidad=identidades[fila.numero],
                    observaciones=fila.observaciones,
                )
                for fila in lectura.filas
            ],
            batch_size=LOTE,
        )
        ImportacionRelevamiento.objects.filter(pk=importacion.pk).update(
            estado=Estado.LISTA,
            total_filas=len(lectura.filas),
            procesadas=0,
            errores=[],
            advertencias=acotar(agrupar(lectura.advertencias)),
            latido=timezone.now(),
            modificado=timezone.now(),
        )


def _terminar(importacion, *, errores, lectura=None):
    """La deja ``CON_ERRORES`` y descarta el Excel subido; si se pudo leer, queda la copia marcada."""
    marcado = _excel_marcado(importacion, lectura) if lectura else None
    subido = importacion.archivo.name
    campo = ImportacionRelevamiento._meta.get_field("archivo")
    nuevo = ""
    if marcado:
        nuevo = campo.storage.save(campo.generate_filename(importacion, "errores.xlsx"), ContentFile(marcado))
    with transaction.atomic():
        vigente = _tomar(importacion)
        if vigente:
            ahora = timezone.now()
            ImportacionRelevamiento.objects.filter(pk=importacion.pk).update(
                estado=Estado.CON_ERRORES,
                archivo=nuevo,
                errores=acotar(errores),
                advertencias=acotar(agrupar(lectura.advertencias)) if lectura else [],
                total_filas=len(lectura.filas) if lectura else 0,
                procesadas=0,
                latido=ahora,
                terminada_en=ahora,
                modificado=ahora,
            )
    sobra = subido if vigente else nuevo
    if sobra:
        campo.storage.delete(sobra)


def _excel_marcado(importacion, lectura):
    """La hoja «Personas» tal como se subió, con los errores resaltados y la columna «Errores» (RF-4).

    Se escribe en modo secuencial: abrir el original para editarlo lo carga entero en memoria."""
    por_fila = {}
    for error in lectura.errores:
        por_fila.setdefault(error["fila"], []).append(error)
    del_archivo = "\n".join(texto_de(error) for error in por_fila.get(None, []))
    ultima = lectura.filas[-1].numero
    ancho = max(posicion for clave, posicion in lectura.posiciones.items() if clave != CLAVE_ERRORES) + 1

    libro = Workbook(write_only=True)
    hoja = libro.create_sheet(HOJA_PERSONAS)
    hoja.row_dimensions[FILA_CLAVES].hidden = True
    hoja.freeze_panes = f"A{PRIMERA_FILA_DATOS}"
    for numero in range(1, ancho + 2):
        hoja.column_dimensions[get_column_letter(numero)].width = 20 if numero <= ancho else 80

    with importacion.archivo.open("rb") as archivo:
        original = abrir_excel(archivo, sujeto="El archivo")
        try:
            renglones = original[HOJA_PERSONAS].iter_rows(max_row=ultima, max_col=ancho, values_only=True)
            for numero, valores in enumerate(renglones, start=1):
                errores = por_fila.get(numero, [])
                marcadas = {lectura.posiciones.get(error["clave"]) for error in errores}
                valores = [*valores, *[None] * (ancho - len(valores))]
                if lectura.posiciones.get(CLAVE_ERRORES, ancho) < ancho:
                    valores[lectura.posiciones[CLAVE_ERRORES]] = None
                if numero == FILA_CLAVES:
                    ultimo = CLAVE_ERRORES
                elif numero == FILA_ENCABEZADOS:
                    ultimo = f"Errores\n{del_archivo}" if del_archivo else "Errores"
                else:
                    ultimo = "\n".join(
                        f"{error['columna']}: {error['mensaje']}" if error["columna"] else error["mensaje"]
                        for error in errores
                    )
                hoja.append(
                    [
                        _celda(hoja, valor, resaltar=i in marcadas, negrita=numero == FILA_ENCABEZADOS)
                        for i, valor in enumerate(valores)
                    ]
                    + [_celda(hoja, ultimo, resaltar=bool(errores), negrita=numero == FILA_ENCABEZADOS)]
                )
        finally:
            original.close()
    buffer = BytesIO()
    libro.save(buffer)
    return buffer.getvalue()


def _celda(hoja, valor, resaltar, negrita=False):
    """Los textos quedan como texto, nunca como fórmula (SEC-20): ver ``importacion_relevamiento._escribir``."""
    if isinstance(valor, str):
        valor = ILLEGAL_CHARACTERS_RE.sub("", valor)
    celda = WriteOnlyCell(hoja, value=valor)
    if isinstance(valor, str):
        celda.data_type = "s"
        celda.number_format = "@"
    if resaltar:
        celda.fill = _RELLENO_ERROR
    if negrita:
        celda.font = Font(bold=True)
    return celda
