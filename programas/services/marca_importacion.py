"""La marca de un caso creado por la importación de un Excel (análisis #1470, RF-11).

Un caso importado sigue la misma revisión que cualquier otro, pero no es trabajo de campo del territorial:
la marca es lo que deja separarlo en los reportes. Quién lo importó y cuándo salen de la misma traza
(``editado_por`` y ``created_at``).
"""

from programas.services.marca_de_caso import MarcaDeCaso

CAMPO_TRAZA = "importacion"
DETALLE_MARCA = "Importado por Excel"

_MARCA = MarcaDeCaso(CAMPO_TRAZA, DETALLE_MARCA)
es_importado = _MARCA.tiene
marcada = _MARCA.marcada
marcar = _MARCA.marcar
traza_de_importacion = _MARCA.traza
