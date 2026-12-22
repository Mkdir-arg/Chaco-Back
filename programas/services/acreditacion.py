"""Acreditar la identidad de un caso que todavía no tiene legajo (B-SEG-04).

Módulo propio porque necesita ``becas`` e ``identidad``, y el primero ya importa al segundo.
"""

from programas.services.becas import registrar_traza, resolver_ciudadano_offline
from programas.services.identidad import CAMPOS_COMPARADOS


def acreditar_caso_sin_legajo(formulario, usuario, origen, datos, cambio):
    """Valida la identidad de un caso que todavía no tiene legajo y lo crea o lo vincula.

    ``datos`` es lo que respondió la fuente y le gana a lo que se declaró; ``cambio`` es
    la línea de la traza que dice cómo se validó. Va dentro de una transacción.
    """
    declarada = formulario.datos_identificacion
    acreditada = {campo: str(valor) for campo, valor in datos.items() if valor}
    formulario.datos_identificacion = {**declarada, **acreditada, "origen": origen}
    formulario.validado_renaper = True
    formulario.origen_validacion = origen
    formulario.save(update_fields=["datos_identificacion", "validado_renaper", "origen_validacion", "modificado"])
    resolver_ciudadano_offline(formulario)
    registrar_traza(
        formulario,
        usuario,
        [
            cambio,
            *(
                (f"Identidad declarada · {campo}", declarada.get(campo), valor)
                for campo, valor in acreditada.items()
                if campo in CAMPOS_COMPARADOS and str(declarada.get(campo) or "") != valor
            ),
        ],
    )
