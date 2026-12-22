"""La marca de un caso dado de alta de oficio (``inscribir_de_oficio``).

Esas personas ya figuran en SIIS y la API de alta no deduplica, así que **ningún
camino** puede volver a informarlas: ni el botón, ni los procesos masivos, ni
``enviar_casos_siis``. La marca es una traza ``alta_de_oficio`` escrita al
**crear** el caso (también el que queda ENVIADO sin validar), no al aprobarlo.

Sin dependencias de servicios para que ``siis_envio``, ``proceso_masivo`` y ``cupo`` lo
importen sin ciclos. En los querysets de candidatos se usa negada (``~marcada()``).
"""

from programas.services.marca_de_caso import MarcaDeCaso

CAMPO_TRAZA = "alta_de_oficio"
CODIGO_ERROR = "ALTA_DE_OFICIO"
DETALLE_MARCA = "Alta de oficio sin validación ni alta en SIIS (beneficiaria vigente, ya figura en SIIS)"

_MARCA = MarcaDeCaso(CAMPO_TRAZA, DETALLE_MARCA)
es_alta_de_oficio = _MARCA.tiene
marcada = _MARCA.marcada
marcar = _MARCA.marcar
