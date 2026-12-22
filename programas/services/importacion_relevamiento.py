"""Importación de personas por Excel a un relevamiento (análisis #1470).

La plantilla (#1472): un ``.xlsx`` armado con el formulario que hoy se pide en el
relevamiento, según su canal.

La hoja «Personas» lleva **la clave de cada columna en una fila oculta**
(:data:`FILA_CLAVES`). Es el contrato con quien la lea: los encabezados son para la persona
que completa y pueden cambiar; la clave no (G-4). La lee ``lectura_importacion``. Las claves son las columnas fijas del caso
(``dni``, ``celular``, ``apoderado_dni``…) o la clave del campo en el diseño (``pg-…``,
``rn-…``, ``cp-…``).
"""

from __future__ import annotations

from io import BytesIO
from typing import NamedTuple

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from programas.models import OrigenRequisito, PreguntaGlobal, TipoCampo
from programas.services.becas import definicion_formulario
from programas.services.foto_campos import campos_de, repetibles_de
from programas.services.respuestas import COLUMNAS_FIJAS, clave_por_vinculo

HOJA_PERSONAS = "Personas"
HOJA_INSTRUCCIONES = "Instrucciones"
HOJA_LOCALIDADES = "Localidades"

FILA_CLAVES = 1
FILA_ENCABEZADOS = 2
PRIMERA_FILA_DATOS = 3

#: Separa las opciones elegidas de un selector múltiple en una celda (E-5).
SEPARADOR_MULTIPLE = ";"

AYUDA_FECHA = "Fecha dd/mm/aaaa"
AYUDA_SEXO = "F o M"
AYUDA_DNI = "Solo números, sin puntos"

_AYUDA_POR_TIPO = {
    TipoCampo.STRING: "Texto",
    TipoCampo.INT: "Número entero",
    TipoCampo.DATE: AYUDA_FECHA,
    TipoCampo.SELECTOR: "Una de las opciones válidas",
    TipoCampo.SELECTOR_MULTIPLE: f"Una o más opciones válidas, separadas por «{SEPARADOR_MULTIPLE}»",
}

#: Texto para toda la columna: Excel no le saca ceros al celular ni da vuelta el día y el mes.
_FORMATO_TEXTO = "@"
_RELLENO_OBLIGATORIA = PatternFill("solid", fgColor="FFF2CC")


class Columna(NamedTuple):
    clave: str
    titulo: str
    ayuda: str
    obligatoria: bool = False
    opciones: tuple = ()
    tipo: str = ""
    #: Las opciones salen del catálogo geográfico y no del campo, así que ``revisar_carga`` no las controla.
    del_catalogo: bool = False


COLUMNAS_PERSONA = (
    Columna("dni", "DNI", AYUDA_DNI, obligatoria=True),
    Columna("sexo", "Sexo", AYUDA_SEXO, obligatoria=True),
    Columna("nombre", "Nombre", "Texto", obligatoria=True),
    Columna("apellido", "Apellido", "Texto", obligatoria=True),
    Columna("fecha_nacimiento", "Fecha de nacimiento", AYUDA_FECHA, obligatoria=True),
    Columna("celular", "Celular", "Texto"),
    Columna("email_contacto", "Correo electrónico", "Texto"),
)

COLUMNAS_APODERADO = (
    Columna("apoderado_dni", "DNI del apoderado", AYUDA_DNI),
    Columna("apoderado_nombre", "Nombre del apoderado", "Texto"),
    Columna("apoderado_apellido", "Apellido del apoderado", "Texto"),
    Columna("apoderado_genero", "Sexo del apoderado", AYUDA_SEXO),
    Columna("apoderado_fecha_nacimiento", "Fecha de nacimiento del apoderado", AYUDA_FECHA),
)


def columnas_de(definicion):
    """Las columnas de la plantilla para esa definición, en orden.

    Un campo vinculado al legajo o al apoderado no se repite: su dato entra por la columna
    fija (E-4). Quedan afuera los adjuntos y la firma (RN-3) y las preguntas de un grupo
    repetible, que tienen varias respuestas por persona y no entran en una celda.
    """
    campos = campos_de(definicion)
    columnas = list(COLUMNAS_PERSONA)
    # Solo los que el formulario pide: los demás se perderían al crear el caso.
    pedidos = clave_por_vinculo(definicion)
    columnas.extend(columna for columna in COLUMNAS_APODERADO if COLUMNAS_FIJAS[columna.clave] in pedidos)
    columnas.extend(
        _columna_de(campo, definicion)
        for campo in campos
        if (campo.get("origen") or OrigenRequisito.PREGUNTA) == OrigenRequisito.PREGUNTA
        and campo["tipo"] not in TipoCampo.con_adjunto()
    )
    return columnas


def _columna_de(campo, definicion):
    ayuda = _AYUDA_POR_TIPO.get(campo["tipo"], "Texto")
    opciones = tuple(str(opcion) for opcion in campo.get("opciones") or [])
    fuente = campo.get("fuente_opciones")
    if fuente == PreguntaGlobal.FuenteOpciones.PROVINCIA:
        opciones = tuple(definicion["catalogos"]["provincias"])
    elif fuente == PreguntaGlobal.FuenteOpciones.LOCALIDAD:
        ayuda = f"Una localidad de la provincia elegida, escrita como en la hoja «{HOJA_LOCALIDADES}»"
    return Columna(
        campo["clave"],
        campo.get("texto") or campo["clave"],
        ayuda,
        opciones=opciones,
        tipo=campo["tipo"],
        del_catalogo=fuente == PreguntaGlobal.FuenteOpciones.PROVINCIA,
    )


def plantilla(relevamiento):
    """El contenido del ``.xlsx`` para completar, con el formulario vigente del relevamiento."""
    definicion = definicion_formulario(relevamiento)
    columnas = columnas_de(definicion)
    libro = Workbook()
    _hoja_personas(libro.active, columnas)
    _hoja_instrucciones(libro.create_sheet(HOJA_INSTRUCCIONES), columnas, definicion)
    if any(campo.get("fuente_opciones") == PreguntaGlobal.FuenteOpciones.LOCALIDAD for campo in campos_de(definicion)):
        _hoja_localidades(libro.create_sheet(HOJA_LOCALIDADES), definicion["catalogos"]["localidades"])
    buffer = BytesIO()
    libro.save(buffer)
    return buffer.getvalue()


def _escribir(hoja, fila, valores, negrita=False):
    """Escribe textos literales a partir de la columna A.

    Los carga un operador, así que nunca pueden quedar como fórmula (SEC-20). No se usa
    ``celda_segura``: antepone una comilla, y una opción copiada con esa comilla ya no sería
    válida. Una celda de tipo texto tampoco se evalúa, y conserva el valor exacto.
    """
    for numero, valor in enumerate(valores, start=1):
        celda = hoja.cell(row=fila, column=numero, value=ILLEGAL_CHARACTERS_RE.sub("", valor))
        celda.data_type = "s"
        if negrita:
            celda.font = Font(bold=True)


def _hoja_personas(hoja, columnas):
    hoja.title = HOJA_PERSONAS
    _escribir(hoja, FILA_CLAVES, [columna.clave for columna in columnas])
    hoja.row_dimensions[FILA_CLAVES].hidden = True
    _escribir(hoja, FILA_ENCABEZADOS, [columna.titulo for columna in columnas], negrita=True)
    for numero, columna in enumerate(columnas, start=1):
        letra = get_column_letter(numero)
        hoja.column_dimensions[letra].width = min(max(len(columna.titulo) + 2, 14), 40)
        hoja.column_dimensions[letra].number_format = _FORMATO_TEXTO
        encabezado = hoja.cell(row=FILA_ENCABEZADOS, column=numero)
        encabezado.alignment = Alignment(wrap_text=True, vertical="top")
        if columna.obligatoria:
            encabezado.fill = _RELLENO_OBLIGATORIA
    hoja.freeze_panes = hoja.cell(row=PRIMERA_FILA_DATOS, column=1)


def _hoja_instrucciones(hoja, columnas, definicion):
    lineas = [
        f"Completá una fila por persona en la hoja «{HOJA_PERSONAS}», debajo de los encabezados.",
        "Las columnas con fondo de color son obligatorias. Las demás se pueden dejar vacías.",
        "No borres ni cambies la fila oculta de arriba: identifica cada columna.",
        "Los archivos adjuntos y la firma no se importan.",
    ]
    loops = [grupo.get("titulo") or grupo["clave"] for grupo, _ in repetibles_de(definicion)]
    if loops:
        lineas.append(f"Tampoco se importan los grupos que se repiten: {', '.join(loops)}.")
    fila = 1
    for linea in lineas:
        _escribir(hoja, fila, [linea])
        fila += 1

    fila += 1
    _escribir(hoja, fila, ["Columna", "¿Obligatoria?", "Qué se escribe"], negrita=True)
    for columna in columnas:
        fila += 1
        _escribir(hoja, fila, [columna.titulo, "Sí" if columna.obligatoria else "No", columna.ayuda])

    con_opciones = [columna for columna in columnas if columna.opciones]
    if con_opciones:
        fila += 2
        _escribir(hoja, fila, ["Columna", "Opción válida"], negrita=True)
        for columna in con_opciones:
            for opcion in columna.opciones:
                fila += 1
                _escribir(hoja, fila, [columna.titulo, opcion])
    for letra, ancho in (("A", 44), ("B", 36), ("C", 60)):
        hoja.column_dimensions[letra].width = ancho


def _hoja_localidades(hoja, localidades):
    _escribir(hoja, 1, ["Provincia", "Localidad"], negrita=True)
    pares = [(provincia, nombre) for provincia, nombres in localidades.items() for nombre in nombres]
    for fila, par in enumerate(pares, start=2):
        _escribir(hoja, fila, par)
    for letra in "AB":
        hoja.column_dimensions[letra].width = 36
