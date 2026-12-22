"""Crear el legajo de un caso del link público cuando se valida su identidad (B-SEG-04).

Módulo propio porque necesita ``becas`` e ``identidad``, y el primero ya importa al segundo.
"""

from django.db.models import prefetch_related_objects
from django.utils import timezone

from core.performance.cache_utils import invalidar_ciudadanos_tras_commit
from dashboard.cache import claves_de
from legajos.models import Ciudadano
from programas.models import Formulario, TracaFormulario
from programas.services.becas import (
    carga_anonima_sin_aprobar,
    completar_identidad,
    datos_del_legajo,
    marca_de_identidad_acreditada,
    registrar_traza,
    resolver_ciudadano_offline,
    sumar_a_datos_siis,
    trazas_de,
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


def vincular_legajos_del_cruce(casos, lote=500):
    """El legajo de los casos del link que acaba de validar el cruce del padrón, en lotes.

    Sin esto el caso queda validado y sin legajo: el proceso masivo, Cupo y
    ``validar_casos_siis`` lo excluyen. Hace lo mismo que
    :func:`resolver_ciudadano_offline` caso por caso, con una cantidad de consultas que
    no depende de cuántos casos haya en el lote (PERF-04).

    El vínculo queda **en memoria**: lo guarda quien llama, junto con lo demás que cambió
    en el caso. Devuelve los casos vinculados.
    """
    prefetch_related_objects(casos, "relevamiento")
    sin_legajo = [
        caso
        for caso in casos
        if not caso.ciudadano_id
        and isinstance(caso.datos_identificacion, dict)
        and caso.datos_identificacion.get("dni")
        and carga_anonima_sin_aprobar(caso)
    ]
    vinculados = []
    for inicio in range(0, len(sin_legajo), lote):
        vinculados.extend(_vincular_lote(sin_legajo[inicio : inicio + lote]))
    return vinculados


def _vincular_lote(casos):
    por_dni = {}
    for caso in casos:
        por_dni.setdefault(str(caso.datos_identificacion["dni"]), []).append(caso)
    legajos = Ciudadano.objects.in_bulk(list(por_dni), field_name="dni")
    ya_estaban = set(legajos)
    faltan = [dni for dni in por_dni if dni not in ya_estaban]
    if faltan:
        # ``ignore_conflicts``: otro request pudo crear el mismo DNI. MySQL no devuelve
        # los ids de un alta en lote, así que se releen.
        Ciudadano.objects.bulk_create(
            [Ciudadano(dni=dni, **datos_del_legajo(por_dni[dni][0].datos_identificacion)) for dni in faltan],
            ignore_conflicts=True,
        )
        nacidos = Ciudadano.objects.in_bulk(faltan, field_name="dni")
        legajos.update(nacidos)
        invalidar_ciudadanos_tras_commit([c.pk for c in nacidos.values()], claves_extra=claves_de(Ciudadano))

    vinculados = []
    completados = {}
    marcas = {}
    ahora = timezone.now()
    for dni, del_dni in por_dni.items():
        ciudadano = legajos.get(dni)
        if ciudadano is None:
            continue
        for caso in del_dni:
            datos = caso.datos_identificacion
            if dni in ya_estaban:
                for campo in completar_identidad(ciudadano, datos_del_legajo(datos)):
                    completados.setdefault(campo, []).append(ciudadano)
                    ciudadano.modificado = ahora
                marca, cambios = marca_de_identidad_acreditada(ciudadano, datos)
                if marca:
                    marcas[caso.pk] = (caso, marca, cambios)
            caso.ciudadano = ciudadano
            caso.datos_identificacion = None
            vinculados.append(caso)
    for campo, ciudadanos in completados.items():
        Ciudadano.objects.bulk_update(ciudadanos, [campo.removesuffix("_id"), "modificado"])
        invalidar_ciudadanos_tras_commit([c.pk for c in ciudadanos])
    if marcas:
        _guardar_marcas(marcas)
    return vinculados


def _guardar_marcas(marcas):
    # El cruce difiere ``datos_siis``: se lee en una consulta, no una por caso.
    actuales = dict(Formulario.objects.filter(pk__in=marcas).values_list("pk", "datos_siis"))
    trazas = []
    for pk, (caso, marca, cambios) in marcas.items():
        caso.datos_siis = actuales.get(pk)
        sumar_a_datos_siis(caso, marca)
        trazas.extend(trazas_de(caso, None, cambios))
    Formulario.objects.bulk_update([caso for caso, _, _ in marcas.values()], ["datos_siis"], batch_size=200)
    TracaFormulario.objects.bulk_create(trazas, batch_size=1000)
