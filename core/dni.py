"""La regla de DNI del sistema, escrita una sola vez (RED-48).

«DNI válido» estaba implementado **ocho** veces con **cuatro** reglas de largo: 7 u 8
en el padrón, los dos formularios del portal público, el serializer de la app, el
buscador de Dispositivos y la consulta a RENAPER de Legajos; exactamente 8 en
`extract_dni_from_cuit`; hasta 10 en el armado del alta a SIIS; y de 6 a 9 en el
registro del portal ciudadano. La diferencia no la veía nadie, porque las dos puntas
callan: el padrón **descarta la fila en silencio** (la suma a `rechazadas`) y
`siis_envio` mandaba a SIIS —que no tiene baja— lo que los formularios rechazaban.

Vive en `core/` y no en `programas/services/padron.py`, que es donde nació, porque
`legajos` y `portal` también tienen puertas de DNI y `legajos.models` no puede
importar `programas` sin cerrar un ciclo. `padron` la reexporta: todo el código que
ya importaba `normalizar_dni` de ahí sigue andando.

`core/tests/test_regla_dni.py` es el ratchet: recorre el código productivo y falla si
aparece una novena regla escrita a mano.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

#: Largos que el sistema acepta como DNI.
LARGOS_DNI_VALIDOS = (7, 8)

#: Los únicos caracteres que cuentan como dígito de un DNI.
DIGITOS_ASCII = "0123456789"

#: El texto exacto que ve la persona cuando el DNI no pasa. Lo comparten las puertas
#: para que el mismo rechazo no se explique de ocho maneras distintas.
MENSAJE_DNI_INVALIDO = "Ingresá un DNI de 7 u 8 números (podés escribirlo con o sin puntos)."

#: Lo que puede separar los dígitos de un DNI escrito a mano (además de los espacios, que cubre `isspace`).
SEPARADORES_DNI = frozenset(".-")


def normalizar_dni(valor):
    """El DNI reducido a sus dígitos, venga como venga."""
    # openpyxl entrega floats (30123456.0) en Excels exportados desde CSV,
    # pandas o LibreOffice, y el driver de MySQL entrega Decimal cuando la
    # columna es DECIMAL (es el caso de ``ciudadanos_renaper``, que crea un
    # script externo); sin este cast el DNI queda con un 0 de más y no cruza
    # con nada (RED-47). Un NaN o un decimal con parte fraccionaria siguen
    # yendo por texto en vez de reventar.
    if isinstance(valor, (float, Decimal)):
        try:
            entero = int(valor)
        except (ValueError, ArithmeticError):
            entero = None
        if entero is not None and valor == entero:
            valor = entero
    # Solo 0-9 ASCII: `str.isdigit()` acepta también dígitos árabes, superíndices y otros
    # alfabetos, que ni el padrón ni SIIS reconocen como un DNI.
    return "".join(ch for ch in str(valor or "") if ch in DIGITOS_ASCII)


def dni_valido(valor):
    """¿``valor`` es un DNI que el sistema acepta? Normaliza antes de medir.

    La **única** regla de largo del repo. Recibe lo que haya —texto con puntos,
    ``float`` de openpyxl, ``Decimal`` del driver de MySQL, ``None``— porque
    `normalizar_dni` ya sabe lidiar con todo eso.
    """
    return len(normalizar_dni(valor)) in LARGOS_DNI_VALIDOS


def dni_bien_escrito(valor):
    """¿Lo que se tipeó es un DNI «bien escrito»? Solo dígitos y separadores; no mide el largo.

    `normalizar_dni` borra cualquier carácter (`9000141A` → `9000141`), que sirve para
    padrones y datos guardados pero, en lo que escribe una persona, convierte un error
    de tipeo en **otro DNI válido**. Esto mira el valor **crudo**: aplicado al ya
    normalizado la letra ya no está. ``int`` y ``Decimal`` no son texto tipeado: pasan.
    """
    if isinstance(valor, bool) or valor is None:
        return False
    if isinstance(valor, (int, Decimal)):
        return True
    texto = str(valor).strip()
    if not texto:
        return False
    return all(ch in DIGITOS_ASCII or ch in SEPARADORES_DNI or ch.isspace() for ch in texto)


def dni_ingresado_valido(valor):
    """La regla de las entradas de personas: bien escrito **y** de un largo que se acepta."""
    return dni_bien_escrito(valor) and dni_valido(valor)


def validar_dni_ingresado(valor, *, anterior=None, mensaje=MENSAJE_DNI_INVALIDO):
    """Los dígitos del DNI tipeado, o `ValidationError`.

    Al editar, lo guardado que no cambia se tolera aunque sea raro (``anterior``): no se
    re-juzga lo que ya estaba. «No cambia» es una de dos cosas: el texto crudo es el mismo
    que el guardado (incluso «S/D» o un DNI con letras, que un campo `disabled` reenvía tal
    cual), o está bien escrito y tiene los mismos dígitos (``30.111.222`` sobre
    ``30111222``). Un valor con letras distinto de lo guardado se juzga con la regla nueva.
    """
    if anterior is not None and str(anterior).strip():
        if str(valor).strip() == str(anterior).strip():
            return normalizar_dni(anterior) or str(anterior).strip()
        digitos = normalizar_dni(anterior)
        if digitos and dni_bien_escrito(valor) and normalizar_dni(valor) == digitos:
            return digitos
    if not dni_ingresado_valido(valor):
        raise ValidationError(mensaje)
    return normalizar_dni(valor)
