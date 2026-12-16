"""El buscador de personas de las listas de estadías (app de campo, Cambio 637).

Solo arma el filtro; quien llama decide si la búsqueda corresponde (sin ``ciudadano.ver`` no: ver
``programas.services.plazas_app.estadias_de_la_app``).
"""

from django.db.models import Q

from core.dni import dni_bien_escrito, normalizar_dni

#: Menos que esto no es una búsqueda: «a» trae a medio padrón.
MINIMO_BUSQUEDA = 2
#: Tope de lo que se mira del texto: palabras y largo (el resto no cambia el resultado).
MAXIMO_PALABRAS = 5
MAXIMO_LARGO = 80


def q_buscar_estadias(texto):
    """El ``Q`` sobre la persona de la estadía, o ``None`` si el texto no alcanza para buscar.

    Un texto que, sin puntos, espacios ni guiones, son solo dígitos busca por DNI (contiene). Si no, **cada**
    palabra tiene que estar en el nombre o en el apellido (sin importar mayúsculas ni el orden), así «ramirez
    lucas» encuentra a «Ramirez, Lucas».
    """
    texto = (texto or "").strip()[:MAXIMO_LARGO]
    if len(texto) < MINIMO_BUSQUEDA:
        return None
    dni = normalizar_dni(texto)
    if dni and dni_bien_escrito(texto):
        return Q(ciudadano__dni__icontains=dni) if len(dni) >= MINIMO_BUSQUEDA else None
    condicion = Q()
    for palabra in texto.replace(",", " ").split()[:MAXIMO_PALABRAS]:
        condicion &= Q(ciudadano__nombre__icontains=palabra) | Q(ciudadano__apellido__icontains=palabra)
    return condicion or None
