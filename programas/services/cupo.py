"""Lógica de dominio para gestión de cupo y lista de espera (RN-04/05, issue #78).

El cupo ocupado se calcula dinámicamente (COUNT de formularios APROBADO) para
evitar desincronización con la integración SIIS futura (#72). CupoSegmento queda
como estructura base pero no se muta aquí.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone

from programas.models import Formulario, ListaEspera, Segmento, ValidacionSIS
from programas.services.becas import carga_anonima_sin_aprobar, registrar_traza, volcar_carga_aprobada
from programas.services.marca_de_oficio import marcar as marcar_alta_de_oficio

#: El mensaje de todas las carreras perdidas: alguien ya resolvió el caso.
CASO_YA_RESUELTO = "El caso ya fue resuelto por otra operación: recargá la pantalla."
#: Análisis #1509 (RN-I2): un caso de una convocatoria informativa no se resuelve.
CONVOCATORIA_INFORMATIVA = (
    "La convocatoria es informativa: solo recaba información, así que sus casos no se aprueban "
    "ni entran en lista de espera."
)


def es_caso_informativo(formulario):
    """El caso es de una convocatoria que no otorga beneficio (análisis #1509)."""
    return formulario.relevamiento.convocatoria.es_informativa


def validar_no_informativo(formulario):
    """RN-I2: la barrera real. Todo camino a ``APROBADO`` o a la lista de espera pasa
    por acá —revisión, proceso masivo, alta de oficio, promoción—, no por la UI."""
    if es_caso_informativo(formulario):
        raise ValidationError(CONVOCATORIA_INFORMATIVA)


# El candado de la fila del caso (BEC-01) se pide con esta consulta, escrita a
# mano en cada una de las cuatro operaciones y no detrás de un helper: lo que el
# contrato de RED-67 afirma es que lo pide **la función que tiene que pedirlo**,
# y con un helper en el medio el registro diría siempre el nombre del helper.
#
#     Formulario.objects.select_for_update().filter(pk=…).values_list("estado", flat=True).get()
#
# El orden de candados de este módulo es **segmento → caso**, y nadie lo toma al
# revés: rechazar, el descarte por duplicado y la reserva del alta en SIIS toman
# solo el caso. Sin ciclo posible, no hay deadlock.
#
# En SQLite ``select_for_update()`` es un no-op, así que la relectura sola no
# alcanza para afirmar nada: por eso cada escritura va además condicionada al
# estado (:func:`_escribir_estado`), que es un compare-and-set que vale en los
# tres motores.


def _escribir_estado(formulario, nuevo, desde):
    """``UPDATE … WHERE estado = desde``. ``False`` si otro ya lo movió.

    Un ``save()`` a secas escribe lo que tenga el objeto en memoria sin mirar lo
    que hay en la base: ahí es donde una aprobación pisaba un rechazo que había
    commiteado mientras se contaba el cupo.
    """
    campos = {"estado": nuevo, "modificado": timezone.now()}
    volcar = False
    if nuevo == Formulario.Estado.APROBADO:
        campos["motivo_rechazo"] = ""
        # B-SEG-04: el contacto y el apoderado que cargó el link público recién pasan al
        # legajo al aprobar. Se mira antes de cambiar el estado; en los demás casos ya pasaron.
        volcar = carga_anonima_sin_aprobar(formulario)
    if not Formulario.objects.filter(pk=formulario.pk, estado=desde).update(**campos):
        return False
    for campo, valor in campos.items():
        setattr(formulario, campo, valor)
    if volcar:
        volcar_carga_aprobada(formulario)
    return True


def get_cupo_stats(segmento):
    """Retorna dict con cupo_maximo, cupo_ocupado (dinámico) y cupo_disponible.

    **El cupo se mide siempre por segmento** (BEC-05, decisión D-B05): el
    `cupo_maximo` de un subsegmento es una referencia de distribución y no frena
    ninguna aprobación. Un subsegmento puede quedar con más aprobados que su cupo
    mientras al segmento le sobre lugar.
    """
    cupo_ocupado = Formulario.objects.filter(
        estado=Formulario.Estado.APROBADO,
        relevamiento__convocatoria__segmento=segmento,
    ).count()
    cupo_maximo = segmento.cupo_maximo
    return {
        "cupo_maximo": cupo_maximo,
        "cupo_ocupado": cupo_ocupado,
        "cupo_disponible": max(cupo_maximo - cupo_ocupado, 0),
    }


def ocupados_por_subsegmento(segmento):
    """Aprobados del segmento agrupados por subsegmento, en una sola consulta.

    Es el mismo conteo que ``get_cupo_stats`` (formularios ``APROBADO`` de las convocatorias
    del segmento) abierto por ``convocatoria.subsegmento``; la clave ``None`` agrupa las
    convocatorias del segmento sin subsegmento. La suma de los valores es siempre
    ``get_cupo_stats(segmento)["cupo_ocupado"]``. Una convocatoria informativa no aprueba
    casos (RN-I2), así que no aporta nada.
    """
    filas = (
        Formulario.objects.filter(
            estado=Formulario.Estado.APROBADO,
            relevamiento__convocatoria__segmento=segmento,
        )
        .order_by()
        .values("relevamiento__convocatoria__subsegmento")
        .annotate(n=Count("pk"))
    )
    return {fila["relevamiento__convocatoria__subsegmento"]: fila["n"] for fila in filas}


def resumen_subsegmentos(segmento, subsegmentos, con_sin_subsegmento=True):
    """Contexto de la solapa «Subsegmentos» de la ficha del segmento (#1466).

    Marca cada subsegmento con ``ocupado``, ``disponible`` y ``excedido``. El cupo del
    subsegmento es una referencia de distribución (D-B05): con más aprobados que su cupo,
    ``disponible`` queda en 0 y ``excedido`` dice por cuánto. Los totales suman lo mostrado.
    ``sin_subsegmento`` son los aprobados de convocatorias del segmento sin subsegmento
    (``None`` si no hay o si ``con_sin_subsegmento`` es falso).
    """
    ocupados = ocupados_por_subsegmento(segmento)
    for sub in subsegmentos:
        sub.ocupado = ocupados.get(sub.pk, 0)
        sub.disponible = max(sub.cupo_maximo - sub.ocupado, 0)
        sub.excedido = max(sub.ocupado - sub.cupo_maximo, 0)
    return {
        "subsegmentos": subsegmentos,
        "subsegmentos_cupo_total": sum(s.cupo_maximo for s in subsegmentos),
        "subsegmentos_ocupado_total": sum(s.ocupado for s in subsegmentos),
        "subsegmentos_disponible_total": sum(s.disponible for s in subsegmentos),
        "subsegmentos_sin_subsegmento": (ocupados.get(None) or None) if con_sin_subsegmento else None,
    }


#: CMP-N1 (decisión del usuario): quien está en lista de espera se aprueba
#: promoviéndolo desde Cupo, nunca con «Aprobar». Lo comparten el servicio y el
#: pre-chequeo de la vista, que corta antes de consultar a SIIS.
MENSAJE_CASO_EN_ESPERA = "El caso está en la lista de espera: se aprueba al promoverlo desde Cupo y beneficiarios."


class CasoEnListaEspera(ValidationError):
    """El caso tiene una entrada activa en la lista de espera (CMP-N1).

    Subclase para que el proceso masivo lo cuente aparte y no como «no aprobable».
    """

    def __init__(self):
        super().__init__(MENSAJE_CASO_EN_ESPERA)


def espera_activa(formulario):
    """Entradas de lista de espera todavía activas (ni promovidas ni cerradas) del caso."""
    return ListaEspera.objects.filter(formulario=formulario, promovido=False)


def cerrar_espera_activa(formulario, user, motivo):
    """Saca al caso de toda lista de espera en la que siga activo.

    Se llama en cada camino que resuelve el caso sin promoverlo (rechazo,
    descarte por duplicado, baja): la fila activa de un caso que ya no está
    pendiente ocupa un lugar en la lista y se podía «promover» a APROBADO.

    La fila se cierra con ``promovido=True``: es la única salida que el modelo
    conoce sin migración y la que ya excluyen todos los conteos de «en espera»
    (cupo, dashboard, reportes, exportación, solapa). Lo que distingue un cierre
    de una promoción es la traza, que deja el motivo. Va dentro de la
    transacción del cambio de estado. Devuelve cuántas filas cerró.
    """
    filas = list(espera_activa(formulario).select_related("segmento"))
    for fila in filas:
        fila.promovido = True
        fila.save(update_fields=["promovido", "modificado"])
    registrar_traza(
        formulario,
        user,
        [("lista_espera", f"Posición {f.posicion} en {f.segmento.nombre}", f"Cerrada: {motivo}") for f in filas],
    )
    return len(filas)


#: Centinela: distingue "no me pasaron la validacion" de "ya la busque y no hay".
_VALIDACION_SIN_BUSCAR = object()


def _motivo_bloqueo_identidad(formulario):
    """Las dos primeras reglas de la aprobación, que comparten la aprobación común
    y la de oficio: identidad validada y ciudadano con DNI. ``None`` si pasa."""
    if not formulario.validado_renaper:
        return "La identidad debe estar validada antes de aprobar."
    if not formulario.ciudadano_id or not formulario.ciudadano.dni:
        return "El formulario debe tener un ciudadano con DNI vinculado."
    return None


def motivo_bloqueo_aprobacion(formulario, validacion=_VALIDACION_SIN_BUSCAR):
    """Explica por qué un formulario todavía no puede aprobarse.

    La aprobación exige identidad validada y que la consulta a SIIS **se haya
    hecho** para el DNI y el programa actuales. Devuelve ``None`` cuando supera
    el gate.

    **El veredicto de SIIS no bloquea** (Cambio 81, decisión del PM del
    21/09/2026): la aprobación es técnica y la resuelve el revisor. Un rechazo
    de compatibilidad o un error del servicio se **advierten**
    (:func:`advertencia_aprobacion`) pero no impiden aprobar, porque la persona
    no puede quedar retenida por cómo responda un sistema externo. Lo que sí es
    obligatorio es haber consultado: sin ese registro auditable no hay
    aprobación.
    """
    if es_caso_informativo(formulario):
        return CONVOCATORIA_INFORMATIVA
    bloqueo = _motivo_bloqueo_identidad(formulario)
    if bloqueo:
        return bloqueo

    segmento = formulario.relevamiento.convocatoria.segmento
    programa = segmento.programa
    if programa is None:
        return "El segmento no tiene un programa SIIS configurado."
    # Un programa que no valida con SIIS no consulta ni exige consulta.
    if not programa.valida_siis:
        return None

    if validacion is _VALIDACION_SIN_BUSCAR:
        validacion = formulario.validaciones_sis.order_by("-creado").first()
    if validacion is None:
        return "Debe realizarse la validación SIIS antes de aprobar."
    if str(validacion.documento).strip() != str(formulario.ciudadano.dni).strip():
        return "La validación SIIS no corresponde al DNI actual del formulario."
    if validacion.id_programa != programa.siis_id_plan_soc_efectivo:
        return "La validación SIIS no corresponde al programa actual del formulario."
    return None


def advertencia_aprobacion(formulario, validacion=_VALIDACION_SIN_BUSCAR):
    """Qué conviene que el revisor sepa antes de aprobar, sin impedírselo.

    Devuelve ``None`` cuando la última validación SIIS dio compatible o cuando
    hay un motivo de bloqueo, que ya se informa por su cuenta.
    """
    if motivo_bloqueo_aprobacion(formulario, validacion) is not None:
        return None
    programa = formulario.relevamiento.convocatoria.segmento.programa
    if programa is not None and not programa.valida_siis:
        return None
    if validacion is _VALIDACION_SIN_BUSCAR:
        validacion = formulario.validaciones_sis.order_by("-creado").first()
    if validacion is None or validacion.estado == ValidacionSIS.Estado.OK:
        return None
    if validacion.estado == ValidacionSIS.Estado.RECHAZADO:
        motivo = (validacion.motivo or "").strip()
        detalle = f" Motivo informado: {motivo}" if motivo else ""
        return (
            "SIIS informó que la persona no es compatible con el programa."
            f"{detalle} Podés aprobar igual: la decisión es tuya y queda registrada."
        )
    return (
        "La última consulta a SIIS terminó con un error técnico, así que no hay veredicto. "
        "Podés reintentarla o aprobar igual: la decisión es tuya y queda registrada."
    )


def validar_aprobacion(formulario):
    motivo = motivo_bloqueo_aprobacion(formulario)
    if motivo:
        raise ValidationError(motivo)


def estado_relevante_becas(estados, en_espera, respondio_informativa=False):
    """Determina ``(texto, color)`` del estado más relevante de un ciudadano en
    Becas a partir de sus estados de formulario y si tiene lista de espera activa.

    ``estados`` son los de las convocatorias que otorgan beneficio: los casos de una
    informativa (análisis #1509) no se resuelven, así que no cuentan. Si la persona
    solo tiene casos informativos, ``respondio_informativa`` da «Respondió formulario».

    ``color`` es el sufijo semántico (success/warning/danger/gray) usado tanto
    por las clases ``badge-*`` como por los tokens de color del punto de la
    solapa; cada consumidor lo adapta a su propio contrato de renderizado.
    """
    estados = set(estados)
    if Formulario.Estado.APROBADO in estados:
        return "Beneficiario", "success"
    if en_espera:
        return "Lista de espera", "warning"
    if Formulario.Estado.RECHAZADO in estados:
        return "Rechazado", "danger"
    if Formulario.Estado.BAJA in estados:
        return "Dado de baja", "gray"
    if not estados and respondio_informativa:
        return "Respondió formulario", "gray"
    return "Pendiente", "gray"


@transaction.atomic
def dar_baja_beneficiario(formulario, user):
    """Da de baja a un beneficiario (RN-05): cambia estado a BAJA.

    Raises ValidationError si el formulario no está en estado APROBADO. El
    estado se relee bajo el candado de la fila (BEC-01): el objeto que trae la
    vista puede ser de hace un rato, y dos clics dejaban dos trazas de baja
    sobre el mismo caso.
    """
    if formulario.estado != Formulario.Estado.APROBADO:
        raise ValidationError("Solo se puede dar de baja a un beneficiario con estado APROBADO.")

    estado_anterior = (
        Formulario.objects.select_for_update().filter(pk=formulario.pk).values_list("estado", flat=True).get()
    )
    if estado_anterior != Formulario.Estado.APROBADO:
        raise ValidationError(CASO_YA_RESUELTO)
    if not _escribir_estado(formulario, Formulario.Estado.BAJA, Formulario.Estado.APROBADO):
        raise ValidationError(CASO_YA_RESUELTO)
    registrar_traza(formulario, user, [("estado", estado_anterior, Formulario.Estado.BAJA)])
    # Un APROBADO ya no debería tener espera activa, pero los datos anteriores
    # a esta regla pueden traerla colgando: la baja no la deja viva.
    cerrar_espera_activa(formulario, user, "caso dado de baja")


def promover_lista_espera(lista_espera, user):
    """Promueve una entrada de lista de espera como beneficiario (RN-04).

    Solo se promueve un caso ``ENVIADO`` (pendiente de resolución) y con cupo
    disponible. Si el caso ya se resolvió por otro camino —rechazado, aprobado,
    dado de baja—, la fila no tenía que seguir activa: se cierra y se informa
    con ``ValidationError``. El cierre se confirma aunque se lance el error; por
    eso la transacción va adentro y ese ``raise`` afuera.

    Raises ValidationError si ya fue promovido, si el caso no está pendiente o
    si no hay cupo.
    """
    if lista_espera.promovido:
        raise ValidationError("Esta entrada ya fue promovida.")

    with transaction.atomic():
        segmento = lista_espera.segmento
        # Mismo lock que agregar_a_lista_espera: sin él, dos promociones (o una
        # promoción y una aprobación) concurrentes pueden leer el mismo
        # cupo_disponible y exceder el cupo_maximo del segmento.
        Segmento.objects.select_for_update().get(pk=segmento.pk)

        # Releídos bajo los dos candados: la fila y el estado del caso pueden
        # haber cambiado desde que la vista los cargó (otra promoción, un
        # rechazo). El del caso es el de BEC-01: sin él, el rechazo que entraba
        # mientras se contaba el cupo quedaba pisado por la promoción.
        formulario = lista_espera.formulario
        estado_actual = (
            Formulario.objects.select_for_update().filter(pk=formulario.pk).values_list("estado", flat=True).get()
        )
        promovido = ListaEspera.objects.filter(pk=lista_espera.pk).values_list("promovido", flat=True).get()
        if promovido:
            raise ValidationError("Esta entrada ya fue promovida.")

        if estado_actual != Formulario.Estado.ENVIADO:
            estado = Formulario.Estado(estado_actual).label.lower()
            cerrar_espera_activa(formulario, user, f"el caso ya estaba {estado}")
            lista_espera.promovido = True
            error = ValidationError(
                f"El caso ya no está pendiente de resolución ({estado}): se lo sacó de la lista de espera sin aprobarlo."
            )
        else:
            validar_no_informativo(formulario)
            stats = get_cupo_stats(segmento)
            if stats["cupo_disponible"] <= 0:
                raise ValidationError(f"No hay cupo disponible en el segmento '{segmento.nombre}'.")

            validar_aprobacion(formulario)
            estado_anterior = estado_actual
            if not _escribir_estado(formulario, Formulario.Estado.APROBADO, Formulario.Estado.ENVIADO):
                raise ValidationError(CASO_YA_RESUELTO)

            lista_espera.promovido = True
            lista_espera.save(update_fields=["promovido", "modificado"])

            registrar_traza(
                formulario,
                user,
                [
                    ("estado", estado_anterior, Formulario.Estado.APROBADO),
                    ("lista_espera.promovido", "False", "True"),
                ],
            )
            return
    raise error


def _tomar_caso_enviado(formulario):
    """Toma los dos candados de una aprobación y devuelve ``(segmento, estado)``.

    Releídos bajo los dos candados —segmento y caso, en ese orden—: una
    promoción o un alta concurrentes no se cuelan entre el chequeo y la
    aprobación, y un rechazo tampoco (BEC-01). El estado va en su propia
    consulta porque ``select_for_update`` con un ``Exists`` correlacionado
    llevaría el candado a las filas de la lista de espera, que no es lo que se
    quiere bloquear acá.

    Lanza ``ValidationError`` si el caso ya no está ENVIADO y ``CasoEnListaEspera``
    si está en una lista de espera (CMP-N1: ese caso se aprueba promoviéndolo
    desde Cupo). Debe llamarse dentro de una transacción.
    """
    segmento = formulario.relevamiento.convocatoria.segmento
    Segmento.objects.select_for_update().get(pk=segmento.pk)
    estado_actual = (
        Formulario.objects.select_for_update().filter(pk=formulario.pk).values_list("estado", flat=True).get()
    )
    if estado_actual != Formulario.Estado.ENVIADO:
        raise ValidationError(CASO_YA_RESUELTO)
    if ListaEspera.objects.filter(formulario_id=formulario.pk, promovido=False).exists():
        raise CasoEnListaEspera()
    return segmento, estado_actual


@transaction.atomic
def aprobar_o_poner_en_espera(formulario, user):
    """Aprueba un formulario ENVIADO si hay cupo; si no, lo agrega a lista de
    espera (RN-02/03: el cupo se consume solo si hay disponibilidad).

    Bloquea el segmento antes de leer el cupo para evitar que dos aprobaciones
    concurrentes exceedan el cupo_maximo (mismo lock que agregar_a_lista_espera).
    Raises ValidationError si el formulario no está en estado ENVIADO, y
    ``CasoEnListaEspera`` si ya está en una lista de espera (CMP-N1: ese caso se
    aprueba promoviéndolo desde Cupo, no acá).

    Retorna "aprobado" o "lista_espera" según el resultado.
    """
    if formulario.estado != Formulario.Estado.ENVIADO:
        raise ValidationError("Solo se pueden aprobar formularios en estado ENVIADO.")
    validar_no_informativo(formulario)

    validar_aprobacion(formulario)

    segmento, estado_actual = _tomar_caso_enviado(formulario)

    if get_cupo_stats(segmento)["cupo_disponible"] > 0:
        estado_anterior = estado_actual
        if not _escribir_estado(formulario, Formulario.Estado.APROBADO, Formulario.Estado.ENVIADO):
            raise ValidationError(CASO_YA_RESUELTO)
        registrar_traza(formulario, user, [("estado", estado_anterior, Formulario.Estado.APROBADO)])
        return "aprobado"

    agregar_a_lista_espera(formulario, segmento, user)
    return "lista_espera"


@transaction.atomic
def aprobar_de_oficio(formulario, user):
    """Aprueba de oficio a quien ya es beneficiaria y ya figura en SIIS.

    Es el camino de ``inscribir_de_oficio``: alta administrativa de personas que
    el PM da de alta directamente. Exige identidad validada y ciudadano con DNI
    (las dos primeras reglas de :func:`motivo_bloqueo_aprobacion`) y **no** exige
    la validación SIIS: la persona ya está allá, consultarla no suma. Toma el
    candado del segmento como :func:`aprobar_o_poner_en_espera`, pero sin cupo
    **no** manda a lista de espera: levanta ``ValidationError``, porque un alta
    de oficio que no entra es un error de planificación, no una cola.

    Deja la traza del estado y una marca explícita de que fue de oficio y sin SIIS.
    """
    if formulario.estado != Formulario.Estado.ENVIADO:
        raise ValidationError("Solo se pueden aprobar formularios en estado ENVIADO.")
    validar_no_informativo(formulario)
    bloqueo = _motivo_bloqueo_identidad(formulario)
    if bloqueo:
        raise ValidationError(bloqueo)

    segmento, estado_actual = _tomar_caso_enviado(formulario)
    if get_cupo_stats(segmento)["cupo_disponible"] <= 0:
        raise ValidationError(f"No hay cupo disponible en el segmento '{segmento.nombre}'.")
    if not _escribir_estado(formulario, Formulario.Estado.APROBADO, Formulario.Estado.ENVIADO):
        raise ValidationError(CASO_YA_RESUELTO)
    registrar_traza(formulario, user, [("estado", estado_actual, Formulario.Estado.APROBADO)])
    # La marca nace con el caso (alta_de_oficio.py); acá solo se asegura.
    marcar_alta_de_oficio(formulario, user)
    return "aprobado"


@transaction.atomic
def agregar_a_lista_espera(formulario, segmento, user):
    """Agrega manualmente un formulario ENVIADO a la lista de espera del segmento.

    Asigna la siguiente posición disponible. Raises ValidationError si el
    formulario ya tiene una entrada activa en la lista de espera.

    Los dos chequeos van **adentro** del candado (BEC-02). Antes se hacían con
    lo que había en memoria y con una consulta previa al ``select_for_update``,
    así que un doble clic dejaba dos filas activas —posiciones consecutivas para
    la misma persona y dos correos—, y un caso aprobado por otro entre la carga
    de la pantalla y el POST entraba igual a la espera estando APROBADO.
    """
    # Guarda temprana: con el objeto en memoria ya resuelto no hace falta
    # molestar al candado. La que decide es la relectura de abajo.
    if formulario.estado != Formulario.Estado.ENVIADO:
        raise ValidationError("Solo se pueden agregar formularios en estado ENVIADO a la lista de espera.")
    validar_no_informativo(formulario)

    # Serializa altas concurrentes en el mismo segmento: sin este lock, dos
    # requests simultáneos pueden leer el mismo Max("posicion") y crear
    # entradas con la misma posición.
    Segmento.objects.select_for_update().get(pk=segmento.pk)

    estado_bajo_candado = (
        Formulario.objects.select_for_update().filter(pk=formulario.pk).values_list("estado", flat=True).get()
    )
    if estado_bajo_candado != Formulario.Estado.ENVIADO:
        raise ValidationError(CASO_YA_RESUELTO)
    if ListaEspera.objects.filter(formulario=formulario, segmento=segmento, promovido=False).exists():
        raise ValidationError("Este formulario ya está en la lista de espera de este segmento.")

    max_pos = ListaEspera.objects.filter(segmento=segmento, promovido=False).aggregate(m=Max("posicion"))["m"] or 0
    posicion = max_pos + 1

    ListaEspera.objects.create(
        formulario=formulario,
        segmento=segmento,
        posicion=posicion,
    )
    registrar_traza(
        formulario,
        user,
        [("lista_espera", "", f"Posición {posicion} en {segmento.nombre}")],
    )
