"""Lee el Excel de una importación de personas y dice qué está mal en cada celda (#1473).

Solo mira el archivo: no consulta la base ni la red. Lo que depende del relevamiento
(duplicados, padrón, cupo, identidad) está en ``validacion_importacion``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from core.dni import MENSAJE_DNI_INVALIDO, dni_ingresado_valido, normalizar_dni
from legajos.models import Ciudadano
from programas.models import Formulario, TipoCampo
from programas.services.importacion_relevamiento import (
    COLUMNAS_APODERADO,
    COLUMNAS_PERSONA,
    FILA_CLAVES,
    HOJA_PERSONAS,
    PRIMERA_FILA_DATOS,
    SEPARADOR_MULTIPLE,
    columnas_de,
)
from programas.services.padron import PADRON_MAX_FILAS, abrir_excel, normalizar_fecha, normalizar_sexo, normalizar_texto

#: La columna que agrega el Excel devuelto con errores. Al volver a subirlo se ignora.
CLAVE_ERRORES = "errores"

NO_ES_LA_PLANTILLA = "El archivo no respeta la plantilla. Descargala de nuevo y completá la hoja «Personas»."
SIN_PERSONAS = "El archivo no tiene personas."
DEMASIADAS_FILAS = "El archivo tiene demasiadas filas."
SEXO_INVALIDO = "Tiene que ser F o M."
FECHA_INVALIDA = "No es una fecha válida. Se escribe dd/mm/aaaa."

_PERSONA = tuple(columna.clave for columna in COLUMNAS_PERSONA if columna.obligatoria)
_FIJAS = {columna.clave: columna for columna in (*COLUMNAS_PERSONA, *COLUMNAS_APODERADO)}


def problema(mensaje, fila=None, columna=None):
    """Un error o una advertencia, como se guarda en ``ImportacionRelevamiento``.

    Sin ``fila`` es de todo el archivo; sin ``columna``, de toda la fila."""
    return {
        "fila": fila,
        "clave": columna.clave if columna else "",
        "columna": columna.titulo if columna else "",
        "mensaje": mensaje,
    }


def texto_de(item):
    """«Fila 4 · DNI: Ingresá un DNI…»."""
    lugar = " · ".join(parte for parte in (f"Fila {item['fila']}" if item["fila"] else "", item["columna"]) if parte)
    return f"{lugar}: {item['mensaje']}" if lugar else item["mensaje"]


@dataclass
class FilaLeida:
    numero: int
    persona: dict = field(default_factory=dict)
    fijos: dict = field(default_factory=dict)
    respuestas: dict = field(default_factory=dict)
    #: Lo que se descartó de la fila sin frenarla. Tiene que quedar en el caso: el dato no viaja.
    observaciones: list = field(default_factory=list)


@dataclass
class Lectura:
    filas: list = field(default_factory=list)
    errores: list = field(default_factory=list)
    advertencias: list = field(default_factory=list)
    #: ``{clave: posición}`` de las columnas del archivo, para volver a escribirlo.
    posiciones: dict = field(default_factory=dict)


def leer(archivo, definicion):
    """La :class:`Lectura` del Excel. Levanta ``ValidationError`` si no es un archivo legible."""
    libro = abrir_excel(archivo, sujeto="El archivo")
    try:
        if HOJA_PERSONAS not in libro.sheetnames:
            raise ValidationError(NO_ES_LA_PLANTILLA)
        return _leer_hoja(libro[HOJA_PERSONAS], {columna.clave: columna for columna in columnas_de(definicion)})
    finally:
        libro.close()


def _leer_hoja(hoja, columnas):
    renglones = hoja.iter_rows(max_row=PADRON_MAX_FILAS + 1, values_only=True)
    claves = [normalizar_texto(valor) for valor in next(renglones, ())]
    lectura = Lectura(posiciones={clave: i for i, clave in enumerate(claves) if clave})
    faltan = [_FIJAS[clave].titulo for clave in _PERSONA if clave not in lectura.posiciones]
    if len(faltan) == len(_PERSONA):
        raise ValidationError(NO_ES_LA_PLANTILLA)
    if faltan:
        raise ValidationError(f"Al archivo le faltan columnas obligatorias: {', '.join(faltan)}.")

    presentes = [(i, clave) for clave, i in lectura.posiciones.items() if clave != CLAVE_ERRORES]
    ajenas = {i: clave for i, clave in presentes if clave not in columnas}
    encabezados = ()
    for numero, valores in enumerate(renglones, start=FILA_CLAVES + 1):
        if numero > PADRON_MAX_FILAS:
            raise ValidationError(DEMASIADAS_FILAS)
        if numero < PRIMERA_FILA_DATOS:
            encabezados = valores
            continue
        celdas = {clave: valores[i] for i, clave in presentes if i < len(valores) and not _vacia(valores[i])}
        if celdas:
            _leer_fila(lectura, numero, celdas, columnas)
    for i, clave in ajenas.items():
        titulo = normalizar_texto(encabezados[i]) if i < len(encabezados) else ""
        lectura.advertencias.append(
            problema(f"La columna «{titulo or clave}» ya no está en el formulario. No se importa.")
        )
    if not lectura.filas:
        raise ValidationError(SIN_PERSONAS)
    return lectura


def _vacia(valor):
    return valor is None or not str(valor).strip()


def _leer_fila(lectura, numero, celdas, columnas):
    fila = FilaLeida(numero)
    lectura.filas.append(fila)
    for clave in _PERSONA:
        valor, error = _dato_de_persona(clave, celdas.get(clave))
        fila.persona[clave] = valor
        if error:
            lectura.errores.append(problema(error, numero, _FIJAS[clave]))
    for clave, crudo in celdas.items():
        if clave in _PERSONA or clave not in columnas:
            continue
        columna = columnas[clave]
        if clave in _FIJAS:
            valor, aviso = _dato_fijo(clave, crudo)
            destino = fila.fijos
        else:
            valor, aviso = _respuesta(columna, crudo)
            destino = fila.respuestas
        if aviso:
            fila.observaciones.append(f"«{columna.titulo}»: {aviso}")
            lectura.advertencias.append(problema(aviso, numero, columna))
        else:
            destino[clave] = valor


def _texto(valor):
    """Una celda como la ve quien la escribió: sin el «.0» que agrega Excel."""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    if isinstance(valor, (datetime, date)):
        return valor.strftime("%d/%m/%Y")
    return normalizar_texto(valor)


def _descartado(crudo, motivo):
    return "", f"Se descartó «{_texto(crudo)}». {motivo}"


def _dato_de_persona(clave, crudo):
    """``(valor, error)`` de un dato obligatorio."""
    if _vacia(crudo):
        return "", "Falta el dato."
    if clave == "dni":
        return (normalizar_dni(crudo), "") if dni_ingresado_valido(crudo) else ("", MENSAJE_DNI_INVALIDO)
    if clave == "sexo":
        sexo = normalizar_sexo(crudo)
        return sexo, "" if sexo in ("F", "M") else SEXO_INVALIDO
    if clave == "fecha_nacimiento":
        fecha, invalida = normalizar_fecha(crudo)
        return ("", FECHA_INVALIDA) if invalida else (fecha.isoformat(), "")
    texto = _texto(crudo)
    return texto, _muy_largo(texto, Ciudadano, clave)


def _dato_fijo(clave, crudo):
    """``(valor, aviso)`` de un dato opcional del contacto o del apoderado: si no sirve, se descarta."""
    if clave == "apoderado_dni":
        return (normalizar_dni(crudo), "") if dni_ingresado_valido(crudo) else _descartado(crudo, MENSAJE_DNI_INVALIDO)
    if clave == "apoderado_genero":
        sexo = normalizar_sexo(crudo)
        return (sexo, "") if sexo in ("F", "M") else _descartado(crudo, SEXO_INVALIDO)
    if clave == "apoderado_fecha_nacimiento":
        fecha, invalida = normalizar_fecha(crudo)
        return _descartado(crudo, FECHA_INVALIDA) if invalida else (fecha.isoformat(), "")
    texto = _texto(crudo)
    if clave == "email_contacto":
        try:
            validate_email(texto)
        except ValidationError:
            return _descartado(crudo, "No es un correo válido.")
    largo = _muy_largo(texto, Formulario, clave)
    return _descartado(crudo, largo) if largo else (texto, "")


def _muy_largo(texto, modelo, campo):
    """MySQL y MariaDB rechazan un texto que no entra en la columna, y frenaría el alta a mitad de camino."""
    maximo = modelo._meta.get_field(campo).max_length
    return f"No puede tener más de {maximo} caracteres." if len(texto) > maximo else ""


def _respuesta(columna, crudo):
    """``(valor, aviso)`` de un campo del formulario.

    Un número o una opción que no cierran viajan igual: los observa ``revisar_carga`` con la
    regla de la app, y el revisor ve lo que se escribió (RN-5). Las fechas y las provincias se
    resuelven acá porque esa regla no las mira."""
    if columna.tipo == TipoCampo.DATE:
        # ``hoy`` al máximo: la respuesta puede ser una fecha futura, a diferencia de un nacimiento.
        fecha, invalida = normalizar_fecha(crudo, hoy=date.max)
        return _descartado(crudo, FECHA_INVALIDA) if invalida else (fecha.isoformat(), "")
    texto = _texto(crudo)
    if columna.tipo == TipoCampo.INT:
        return (int(texto) if re.fullmatch(r"-?[0-9]{1,18}", texto) else texto), ""
    if columna.tipo == TipoCampo.SELECTOR:
        elegida = {_comparable(opcion): opcion for opcion in columna.opciones}.get(_comparable(texto), texto)
        if columna.del_catalogo and elegida not in columna.opciones:
            return _descartado(crudo, "No está entre las opciones válidas.")
        return elegida, ""
    if columna.tipo == TipoCampo.SELECTOR_MULTIPLE:
        return _elegidas(texto, columna.opciones), ""
    return texto, ""


def _comparable(texto):
    """Sin distinguir mayúsculas ni los espacios alrededor del separador."""
    return re.sub(rf"\s*{SEPARADOR_MULTIPLE}\s*", SEPARADOR_MULTIPLE, normalizar_texto(texto)).casefold()


def _elegidas(texto, opciones):
    """Las opciones de una celda múltiple, sin repetir y con el texto exacto del formulario.

    Una opción puede tener el separador adentro («Sí; a veces»): de cada punto se toma el
    tramo más largo que sea una opción."""
    validas = {_comparable(opcion): opcion for opcion in opciones}
    partes = [parte.strip() for parte in texto.split(SEPARADOR_MULTIPLE) if parte.strip()]
    elegidas = []
    inicio = 0
    while inicio < len(partes):
        for fin in range(len(partes), inicio, -1):
            tramo = _comparable(SEPARADOR_MULTIPLE.join(partes[inicio:fin]))
            if tramo in validas:
                elegidas.append(validas[tramo])
                break
        else:
            fin = inicio + 1
            elegidas.append(partes[inicio])
        inicio = fin
    return list(dict.fromkeys(elegidas))
