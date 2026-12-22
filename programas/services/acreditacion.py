"""Crear el legajo de un caso del link público cuando se valida su identidad (B-SEG-04).

Módulo propio porque necesita ``becas`` e ``identidad``, y el primero ya importa al segundo.
"""

from django.db.models import prefetch_related_objects

from core.performance.cache_utils import invalidar_ciudadanos_tras_commit
from legajos.models import Ciudadano
from programas.models import Formulario
from programas.services.becas import (
    carga_anonima_sin_aprobar,
    datos_del_legajo,
    registrar_traza,
    resolver_ciudadano_offline,
)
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


def crear_legajos_del_cruce(casos, lote=500):
    """El legajo de los casos del link que acaba de validar el cruce del padrón, en lotes.

    Sin esto el caso queda validado y sin legajo: el proceso masivo, Cupo y
    ``validar_casos_siis`` lo excluyen. Los que ya tienen legajo con ese DNI —se creó
    después del envío— van de a uno por :func:`resolver_ciudadano_offline`, que compara
    las dos identidades.
    """
    prefetch_related_objects(casos, "relevamiento")
    sin_legajo = [
        caso
        for caso in casos
        if not caso.ciudadano_id and caso.datos_identificacion.get("dni") and carga_anonima_sin_aprobar(caso)
    ]
    creados = []
    for inicio in range(0, len(sin_legajo), lote):
        por_dni = {}
        for caso in sin_legajo[inicio : inicio + lote]:
            por_dni.setdefault(str(caso.datos_identificacion["dni"]), []).append(caso)
        ya_estaban = set(Ciudadano.objects.filter(dni__in=por_dni).values_list("dni", flat=True))
        nuevos = {
            dni: Ciudadano(dni=dni, **datos_del_legajo(repetidos[0].datos_identificacion))
            for dni, repetidos in por_dni.items()
            if dni not in ya_estaban
        }
        # ``ignore_conflicts``: otro request pudo crear el mismo DNI. MySQL no devuelve
        # los ids de un alta en lote, así que se releen.
        Ciudadano.objects.bulk_create(nuevos.values(), ignore_conflicts=True)
        legajos = Ciudadano.objects.in_bulk(list(nuevos), field_name="dni")
        vinculados = []
        for dni, repetidos in por_dni.items():
            for caso in repetidos:
                if dni in legajos:
                    caso.ciudadano = legajos[dni]
                    caso.datos_identificacion = None
                    vinculados.append(caso)
                else:
                    resolver_ciudadano_offline(caso)
        Formulario.objects.bulk_update(vinculados, ["ciudadano", "datos_identificacion"], batch_size=200)
        creados.extend(legajo.pk for legajo in legajos.values())
    if creados:
        from dashboard.cache import claves_de

        invalidar_ciudadanos_tras_commit(creados, claves_extra=claves_de(Ciudadano))
