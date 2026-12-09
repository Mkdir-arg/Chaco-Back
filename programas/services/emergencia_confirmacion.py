"""Etapa 3 de Emergencia, paso 2: confirmar a cada persona con su ficha y su cama (M2-3, M2-4).

``confirmar_integrante``, ``completar_ficha``, ``agregar_integrante`` y ``quitar_integrante``. Se importan desde
``programas.services.emergencia_alojar``, que tiene el contrato de la etapa (alcance, orden
de candados, traza). La ficha (Formulario 2) es de ``emergencia_ficha``.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.dni import MENSAJE_DNI_INVALIDO, dni_bien_escrito, dni_valido, normalizar_dni
from core.edad import fecha_o_none
from legajos.models import Ciudadano
from legajos.models.contactos import TipoVinculo, VinculoFamiliar
from programas.models import (
    Estadia,
    IntegranteGrupo,
    Plaza,
    ReservaPlaza,
    TrazaCaso,
)
from programas.selectors.emergencia_alojar import camas_libres, es_adulto_confirmado
from programas.services.dispositivos import bloquear_institucion, bloquear_instituciones
from programas.services.emergencia import EstadoCambio
from programas.services.emergencia_alta import _como_uuid, nombre_en_conflicto
from programas.services.emergencia_comun import _trazar
from programas.services.emergencia_ficha import (
    SECCION_DATOS,
    SECCION_OBSERVACIONES,
    SECCION_PARENTESCO,
    SECCIONES_OPCIONALES,
    SIN_NUMERO_DE_DOCUMENTO,
    Parentesco,
    _claves_de_envio,
    ficha_esta_completa,
    ficha_minima_valida,
    normalizar_ficha,
)
from programas.services.emergencia_ingreso_comun import (
    Accion,
    Estado,
    _abrir_ingreso,
    _confirmadas,
    _dia_y_mes,
    _filas_de,
)
from programas.services.estadias import AlojamientoEnLaRed, ingresar_persona, liberar_reserva
from programas.services.identidad import texto_comparable
from programas.services.ingreso import (
    MOTIVO_RESERVA_CERRADA_POR_INGRESO,
    RESERVA_NUEVA_DURANTE_EL_INGRESO,
    _bloquear_persona,
    _reservas_abiertas_de,
    alta_minima_de_persona,
    buscar_ciudadano_por_dni,
)
from programas.services.nombre_plaza import plaza_con_sector
from programas.services.reservas_derivacion import consumir_reserva_de_derivacion
from programas.validacion_contacto import normalizar_telefono

SIN_CAMA_LIBRE = "Sin cama libre · liberá una o cerrá con diferencia."

ELEGI_UNA_CAMA = "Elegí una cama del mapa de este dispositivo."

MOTIVO_RESERVA_SOBRANTE = "Emergencia: la persona ingresó en otra cama."


class PersonaYaAlojada(ValidationError):
    """La persona que se quiso confirmar ya tiene una estadía abierta en la red (HU-3.3).

    Es un ``ValidationError`` (400) sobre el campo ``dni``. El mensaje nombra el otro
    dispositivo **solo si quien confirma lo puede ver** (``verificacion.dentro_del_alcance``):
    si no, dice que está alojada en otro dispositivo y a quién pedirle el egreso (RU-9).
    ``verificacion`` es la ``VerificacionAlojamiento`` de ``estadias``.
    """

    def __init__(self, ciudadano, verificacion):
        self.ciudadano = ciudadano
        self.verificacion = verificacion
        nombre = ciudadano.nombre_completo
        if verificacion.dentro_del_alcance:
            cuando = f" desde el {_dia_y_mes(verificacion.desde)}" if verificacion.desde else ""
            mensaje = (
                f"{nombre} figura alojado en {verificacion.dispositivo}{cuando}. "
                f"Pedí que lo egresen de {verificacion.dispositivo} o cerrá el ingreso con diferencia."
            )
        else:
            mensaje = (
                f"{nombre} figura alojado en otro dispositivo de la red. Pedí a la coordinación del "
                f"Programa Dispositivos que registre el egreso (clave {verificacion.clave}) "
                "o cerrá el ingreso con diferencia."
            )
        super().__init__({"dni": mensaje})


# ---------------------------------------------------------------------------
# Piezas internas
# ---------------------------------------------------------------------------

#: Parentesco de la ficha → tipo de vínculo del legajo, visto **desde el responsable**.
#: Quien figura como jefe/a de hogar y no es el responsable del caso queda como «Otro».
VINCULO_DE_PARENTESCO = {
    Parentesco.CONYUGE: TipoVinculo.PAREJA,
    Parentesco.HIJO: TipoVinculo.HIJO,
    Parentesco.OTRO: TipoVinculo.OTRO,
    Parentesco.JEFE: TipoVinculo.OTRO,
}


def _es_el_responsable_con_identidad_a_revisar(caso, grupo, ciudadano, datos):
    """El responsable que el alta dejó con identidad a revisar (Cambio 486) y se confirma con lo mismo.

    ``crear_caso`` dejó pasar ese nombre contra el legajo; la confirmación no lo vuelve a bloquear
    mientras lo declarado sea **exactamente** lo que guardó el caso. El legajo no se toca.
    """

    if ciudadano.pk != grupo.responsable_id:
        return False
    guardado = caso.identidad_a_revisar
    if not guardado:
        return False
    return all(
        texto_comparable(datos.get(campo) or "") == texto_comparable(guardado.get(campo) or "")
        for campo in ("nombre", "apellido")
    )


MENSAJE_DNI_DE_OTRA_PERSONA = (
    "Ese DNI ya está registrado a nombre de otra persona. Revisá el número y el nombre: si alguno está mal, "
    "corregilo; si no cargás nombre ni apellido, se toman del legajo."
)


def _con_lo_del_legajo(ficha, ciudadano):
    """La ficha completada con lo que el legajo ya sabe: nombre, apellido, sexo y nacimiento.

    Solo llena lo que la guardia **no** cargó. Con la persona en el legajo, el DNI alcanza
    para identificarla: el mínimo no obliga a retipear lo que ya está.
    """

    if ciudadano is None:
        return ficha
    datos = ficha[SECCION_DATOS]
    del_legajo = {
        "nombre": ciudadano.nombre,
        "apellido": ciudadano.apellido,
        "sexo": ciudadano.genero,
        "fecha_nacimiento": ciudadano.fecha_nacimiento.isoformat() if ciudadano.fecha_nacimiento else "",
    }
    for campo, valor in del_legajo.items():
        if valor and not datos.get(campo):
            datos[campo] = valor
    return ficha


def _fecha_firme(datos):
    """La fecha de nacimiento que puede entrar al legajo: ninguna si la ficha la marca aproximada.

    El legajo es compartido (Becas, el padrón y los reportes por edad lo leen como dato firme) y
    ``Ciudadano`` no tiene dónde marcar «aproximada»: una fecha estimada queda solo en la ficha.
    """

    if datos.get("fecha_nacimiento_aproximada"):
        return ""
    return datos["fecha_nacimiento"]


def _normalizar_telefono(ficha):
    """El teléfono de la ficha con la regla del legajo del dispositivo (8 a 15 dígitos).

    Solo al confirmar: ahí entra el dato y de ahí pasa a ``Ciudadano.telefono``. ``completar_ficha``
    no lo toca (la identidad no se cambia después), y no se revalida lo ya guardado.
    """

    datos = ficha[SECCION_DATOS]
    if not datos.get("telefono"):
        return
    try:
        datos["telefono"] = normalizar_telefono(datos["telefono"])
    except ValidationError as error:
        raise ValidationError({"telefono": error.messages[0]}) from error


def adultos_del_grupo(filas, *, excluir_orden=None, hoy=None):
    """Los adultos **confirmados** de la familia que pueden ser adulto responsable de otro.

    ``filas`` son las del grupo (``_filas_de``). Adulto = 18 años cumplidos
    (``core.edad.MAYORIA_DE_EDAD``), por la fecha de la ficha o la del legajo; una fila sin
    confirmar no cuenta (no se sabe quién es) y una persona no es su propio adulto responsable
    (``excluir_orden``). Devuelve ``[{"orden", "nombre"}]`` por orden.
    """

    adultos = []
    for fila in filas:
        if fila.orden == excluir_orden:
            continue
        if es_adulto_confirmado(fila, hoy):
            adultos.append({"orden": fila.orden, "nombre": fila.ciudadano.apellido_nombre})
    return adultos


def adultos_de_la_familia(grupo, *, excluir_orden=None, hoy=None):
    """:func:`adultos_del_grupo` leyendo las filas del grupo (``_filas_de``): lo que ofrece el selector."""

    return adultos_del_grupo(_filas_de(grupo), excluir_orden=excluir_orden, hoy=hoy)


def _resolver_adulto_responsable(ficha, filas, orden):
    """Si la ficha trae ``adulto_responsable_orden``: tiene que ser un adulto del grupo; copia su nombre.

    Sin ese campo no hace nada: ``adulto_responsable`` sigue siendo el texto de siempre (la app
    vieja y las fichas guardadas antes). Va **antes** de ``ficha_minima_valida``, que exige el
    nombre para los menores.
    """

    observaciones = ficha[SECCION_OBSERVACIONES]
    elegido = observaciones.get("adulto_responsable_orden")
    if not elegido:
        return
    adultos = {adulto["orden"]: adulto["nombre"] for adulto in adultos_del_grupo(filas, excluir_orden=orden)}
    if not elegido.isdecimal() or int(elegido) not in adultos:
        raise ValidationError(
            {
                "adulto_responsable_orden": (
                    "Elegí un adulto de esta familia que ya esté confirmado. "
                    "Si el adulto todavía no se confirmó, confirmalo primero."
                )
            }
        )
    observaciones["adulto_responsable_orden"] = str(int(elegido))
    observaciones["adulto_responsable"] = adultos[int(elegido)][:200]


def _dar_de_alta(ficha):
    """El alta mínima del legajo, la misma del asistente de ingreso (``ingreso.alta_minima_de_persona``).

    «Perdió el documento pero sabe el número» queda como ``dni_fisico = NO_TIENE`` **solo en
    quien se da de alta acá** (hallazgo H5): a quien ya tenía legajo no se le toca.
    """

    datos = ficha[SECCION_DATOS]
    try:
        ciudadano = alta_minima_de_persona(
            {
                "dni": datos["dni"],
                "nombre": datos["nombre"],
                "apellido": datos["apellido"],
                "fecha_nacimiento": _fecha_firme(datos),
                "genero": datos["sexo"],
                "telefono": datos.get("telefono", ""),
            }
        )
    except ValidationError as error:
        raise ValidationError({"nombre": error.messages}) from error
    if datos.get("documento_extraviado") and not ciudadano.dni_fisico:
        ciudadano.dni_fisico = Ciudadano.DniFisico.NO_TIENE
        ciudadano.save(update_fields=["dni_fisico", "modificado"])
    return ciudadano


def _completar_legajo(ciudadano, ficha):
    """Llena en el legajo el sexo, el nacimiento y el teléfono **que estaban vacíos**. Nunca pisa.

    El responsable se dio de alta en la etapa 1 sin sexo («lo completa la ficha de la etapa
    3»): acá se completa. Se llama con la persona ya bloqueada por el ingreso.
    """

    datos = ficha[SECCION_DATOS]
    campos = []
    if not ciudadano.genero and datos.get("sexo"):
        ciudadano.genero = datos["sexo"]
        campos.append("genero")
    if ciudadano.fecha_nacimiento is None and datos.get("fecha_nacimiento") and _fecha_firme(datos):
        ciudadano.fecha_nacimiento = fecha_o_none(datos["fecha_nacimiento"])
        campos.append("fecha_nacimiento")
    if not ciudadano.telefono and datos.get("telefono"):
        ciudadano.telefono = datos["telefono"]
        campos.append("telefono")
    if campos:
        ciudadano.save(update_fields=[*campos, "modificado"])


def _cama_del_dispositivo(plaza, dispositivo, derivacion, usuario):
    """La cama elegida, **de este dispositivo**, con su sector. Sin candado.

    El mismo error para la que no existe y para la de otra institución, como
    ``estadias._bloquear_plaza``. Y los dos rechazos que se pueden dar sin esperar a nadie:
    fuera de servicio (03 §10) y ocupada. El de «ocupada» es además lo que impide el ciclo
    con un egreso en curso (ver el docstring del módulo): se mira **antes** de pedir el
    candado de la plaza.
    """

    pk = plaza.pk if isinstance(plaza, Plaza) else plaza
    cama = None
    if pk not in (None, ""):
        try:
            cama = (
                Plaza.objects.filter(pk=int(pk), sector__dispositivo_id=dispositivo.pk, tipo=Plaza.Tipo.CAMA)
                .select_related("sector")
                .first()
            )
        except (TypeError, ValueError):
            cama = None
    if cama is None:
        if pk in (None, "") and not _hay_cama_para_elegir(dispositivo, derivacion, usuario):
            # HU-3.5: la fila existe, pero no hay dónde alojar a la persona.
            raise ValidationError({"plaza": SIN_CAMA_LIBRE})
        raise ValidationError({"plaza": ELEGI_UNA_CAMA})
    nombre = plaza_con_sector(cama, cama.sector.nombre)
    if cama.estado == Plaza.Estado.FUERA_SERVICIO:
        raise ValidationError({"plaza": f"La cama {nombre} está fuera de servicio · elegí otra."})
    if not cama.sector.activo:
        raise ValidationError({"plaza": f"El sector de la cama {nombre} está dado de baja · elegí otra."})
    if Estadia.objects.activas().filter(plaza_id=cama.pk).exists():
        raise ValidationError({"plaza": f"La cama {nombre} ya está ocupada · elegí otra."})
    return cama


def _hay_cama_para_elegir(dispositivo, derivacion, usuario):
    """¿Queda alguna cama guardada para la familia, o alguna libre **que quien confirma pueda elegir**?

    Con alcance Edificios, una cama libre de otro edificio no cuenta: no la puede elegir.
    """

    return ReservaPlaza.objects.abiertas().filter(derivacion_id=derivacion.pk).exists() or bool(
        camas_libres(dispositivo, usuario=usuario)
    )


def _vincular_con_el_responsable(grupo, ciudadano, parentesco, caso):
    """El ``VinculoFamiliar`` entre el responsable y quien se confirma, según el parentesco (RN-3.7).

    Visto desde el responsable («su hijo/a es…»), marcado como conviviente. Si el vínculo ya
    existía en el legajo no se duplica ni se modifica.
    """

    VinculoFamiliar.objects.get_or_create(
        ciudadano_principal_id=grupo.responsable_id,
        ciudadano_vinculado=ciudadano,
        tipo_vinculo=VINCULO_DE_PARENTESCO[parentesco],
        defaults={"convive": True, "observaciones": f"Declarado al alojar · Emergencia caso N.° {caso.numero}"},
    )


def _ya_confirmada_en(filas, integrante, dni):
    """Si otra fila de la familia ya tiene a esa persona, el error que lo dice (03 §10)."""

    for otra in filas:
        if otra.pk == integrante.pk or not otra.ciudadano_id or normalizar_dni(otra.ciudadano.dni) != dni:
            continue
        nombre = otra.ciudadano.nombre_completo
        if otra.estadia_id and otra.estadia.plaza_id and otra.egresado_en is None:
            cama = plaza_con_sector(otra.estadia.plaza, otra.estadia.plaza.sector.nombre)
            return ValidationError({"dni": f"Ya confirmaste a {nombre} en la cama {cama}."})
        return ValidationError({"dni": f"Ya confirmaste a {nombre} en esta familia (persona {otra.orden})."})
    return None


def _error_de_cama(error, cama):
    """El rechazo de ``estadias`` sobre la plaza, dicho con el nombre de la cama y qué hacer."""

    detalle = getattr(error, "error_dict", {})
    if not ({"plaza", "reserva"} & set(detalle)):
        return error
    nombre = plaza_con_sector(cama, cama.sector.nombre)
    mensajes = " ".join(error.messages)
    return ValidationError({"plaza": f"Cama {nombre}: {mensajes} Recargá el mapa y elegí otra."})


def _prefijo_de_persona_quitada(orden):
    """Cómo empieza el detalle de la traza ``INTEGRANTE_QUITADO``: lo escribe quien traza y lo busca el reenvío."""

    return f"Quitada la persona {orden},"


def _reserva_sobrante(derivacion, por_confirmar_despues):
    """La reserva que la derivación retiene de más, o ``None``: la regla que comparten confirmar y quitar.

    La derivación nunca retiene más camas que personas faltan confirmar: si las reservas abiertas superan
    ``por_confirmar_despues``, sobra la de la plaza con id más alto. **1 consulta.**
    """

    vigentes = list(ReservaPlaza.objects.abiertas().filter(derivacion_id=derivacion.pk).order_by("plaza_id"))
    return vigentes[-1] if len(vigentes) > por_confirmar_despues else None


def _liberar_la_sobrante(*, derivacion, por_confirmar_despues, usuario):
    """Libera la reserva sobrante tras quitar a una persona. Mismo orden de candados (`dispositivos.bloquear_instituciones`): institución, plaza por pk, después la reserva.

    Sin el alcance de quien opera, como en :func:`_ingresar_en_cama_libre`: es de la derivación cuyo alcance ya se
    exigió y puede estar en otro edificio si se reservó antes del Cambio 532.
    """

    sobrante = _reserva_sobrante(derivacion, por_confirmar_despues)
    if sobrante is None:
        return
    # Las reservas de la derivación son de su dispositivo: la institución, en compartido, antes que la plaza.
    bloquear_institucion(derivacion.dispositivo_id)
    list(Plaza.objects.select_for_update().filter(pk=sobrante.plaza_id).order_by("pk").values_list("pk", flat=True))
    try:
        liberar_reserva(reserva=sobrante, usuario=usuario, motivo=MOTIVO_RESERVA_SOBRANTE, verificar_alcance=False)
    except ValidationError:
        pass  # ya la resolvió otro (la liberaron desde el mapa): no retiene nada


def _ingresar_en_cama_libre(*, ciudadano, cama, propia, derivacion, por_confirmar_despues, usuario):
    """El ingreso en una cama que no es de la familia. Devuelve ``(estadia, reserva_liberada)``.

    Dos cosas se cierran antes de ingresar, en esta transacción:

    * la **reserva sobrante** de la familia: la derivación nunca retiene más camas que personas
      faltan confirmar, así que si quedarían de más se libera la de la plaza con id más alto;
    * las **reservas comunes** de la persona, en cualquier dispositivo (D2 del Cambio 409), salvo
      ``propia`` —la suya en esta misma cama—, que el ingreso consume.

    Candados: todas las plazas de una vez y por pk (la cama, la sobrante y las de las comunes),
    después las reservas, y la persona al final; con ella bloqueada se vuelve a mirar que no le
    hayan guardado otra plaza en el medio (``RESERVA_NUEVA_DURANTE_EL_INGRESO``).
    """

    comunes = [comun for comun in _reservas_abiertas_de(ciudadano.pk) if propia is None or comun.pk != propia.pk]
    sobrante = _reserva_sobrante(derivacion, por_confirmar_despues)
    # Ninguna de las dos se libera con el alcance de quien confirma: la sobrante es de la familia
    # cuya derivación ya se le exigió (puede estar en otro edificio si se reservó antes del Cambio
    # 532), y las comunes pueden ser de otro dispositivo donde no opera. No es una decisión suya: es
    # que la persona ya entró.
    a_liberar = ([(sobrante, MOTIVO_RESERVA_SOBRANTE)] if sobrante is not None else []) + [
        (comun, MOTIVO_RESERVA_CERRADA_POR_INGRESO) for comun in comunes
    ]
    # Solo el candado: `liberar_reserva` e `ingresar_persona` vuelven a tomar cada plaza. Va
    # siempre, aunque no haya nada que liberar: la cama tiene que quedar tomada antes que la
    # persona, como en `ingresar_persona` y `reservar_plaza` (plaza → persona). Antes que las plazas,
    # las instituciones en compartido y por pk: la de la derivación (cama y sobrante) y las de las
    # comunes, que pueden ser de otros dispositivos (`dispositivos.bloquear_institucion`).
    bloquear_instituciones({derivacion.dispositivo_id} | {comun.plaza.sector.dispositivo_id for comun in comunes})
    list(
        Plaza.objects.select_for_update()
        .filter(pk__in={cama.pk} | {reserva.plaza_id for reserva, _motivo in a_liberar})
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    reserva_liberada = False
    for reserva, motivo in a_liberar:
        try:
            liberar_reserva(reserva=reserva, usuario=usuario, motivo=motivo, verificar_alcance=False)
        except ValidationError:
            continue  # ya la resolvió otro (la liberaron desde el mapa): no retiene nada
        reserva_liberada = reserva_liberada or reserva is sobrante
    _bloquear_persona(ciudadano)
    if any(propia is None or otra.pk != propia.pk for otra in _reservas_abiertas_de(ciudadano.pk)):
        raise ValidationError(RESERVA_NUEVA_DURANTE_EL_INGRESO)
    estadia = ingresar_persona(
        ciudadano=ciudadano, dispositivo=derivacion.dispositivo, usuario=usuario, plaza=cama, reserva=propia
    )
    return estadia, reserva_liberada


# ---------------------------------------------------------------------------
# Confirmar, completar y agregar
# ---------------------------------------------------------------------------


@transaction.atomic
def confirmar_integrante(*, caso, orden, usuario, ficha, plaza, uuid_cliente=None):
    """Confirma a la persona ``orden`` de la familia con su ficha mínima y su cama (HU-3.3, RN-3.5 a 3.7).

    **Una sola transacción**: si cualquier paso falla —en particular el ingreso— no queda ni
    el legajo recién dado de alta, ni el vínculo familiar, ni la fila confirmada.

    1. Bloquea caso → derivación; el caso tiene que estar en ``INGRESO_EN_CURSO``.
    2. Valida el **mínimo** (:func:`ficha_minima_valida`), completando antes con lo que el
       legajo sabe si la persona ya existe. Sin número de DNI no se confirma (D-10): se
       cierra con diferencia.
    3. La misma persona dos veces en la familia es un error que dice dónde está.
    4. Resuelve el ``Ciudadano`` por DNI, o le da el alta mínima.
    5. La cama (``plaza``: instancia o id, del dispositivo de la derivación):

       * **reservada para esta familia** → ``reservas_derivacion.consumir_reserva_de_derivacion``: la
         reserva pasa a nombre de quien entra y queda ``CONSUMIDA``;
       * **libre, sin reserva** (la familia creció o la guardia cambió la cama) →
         ``estadias.ingresar_persona`` directo. Regla de la reserva sobrante: **la
         derivación nunca retiene más camas que personas faltan confirmar**. Si después de
         esta confirmación quedarían más reservas vigentes que personas sin confirmar, se
         libera **una** —la de la plaza con id más alto— en esta misma transacción, antes
         del ingreso. Si todavía hacen falta todas (reservó 5 de 7), no se libera ninguna.
         Las **reservas comunes** de la persona, en cualquier dispositivo, se cierran (D2
         del Cambio 409), como en ``ingreso.confirmar_ingreso``;
       * con una reserva común **de la misma persona** → el ingreso la consume;
       * reservada para otra persona, ocupada o fuera de servicio → ``ValidationError``
         sobre ``plaza`` diciendo cuál y que elija otra.

    6. Una persona con estadía abierta en la red → :class:`PersonaYaAlojada`.
    7. Crea el ``VinculoFamiliar`` con el responsable según el parentesco (si quien se
       confirma **es** el responsable, no), completa en el legajo lo que estaba vacío y
       guarda en la fila ``ciudadano``, ``estadia``, ``ficha``, ``ficha_completa`` y
       ``confirmada_en``. El ``INGRESO`` de la bitácora lo deja ``ingresar_persona``.

    ``uuid_cliente`` (opcional, RU-16) queda en la ficha: reenviar la misma confirmación
    devuelve la fila tal cual, con ``integrante.ya_estaba = True``. Una fila ya confirmada
    por otro envío es :class:`EstadoCambio` (otra guardia se adelantó: recargar).

    Devuelve el ``IntegranteGrupo`` con ``ya_estaba``, ``confirmadas``, ``total_declarado`` y
    ``reserva_liberada`` (si devolvió una cama sobrante) como atributos.
    """

    caso, derivacion = _abrir_ingreso(caso, usuario, Estado.INGRESO_EN_CURSO)
    dispositivo = derivacion.dispositivo
    grupo = caso.grupo
    filas = _filas_de(grupo)
    integrante = next((fila for fila in filas if fila.orden == orden), None)
    if integrante is None:
        raise ValidationError({"orden": "Esa persona no es de esta familia. Recargá la lista."})
    uuid_cliente = _como_uuid(uuid_cliente)

    if integrante.confirmada:
        if uuid_cliente is not None and integrante.ficha.get("uuid_cliente") == str(uuid_cliente):
            integrante.ya_estaba = True
            integrante.confirmadas, integrante.total_declarado = _confirmadas(filas), grupo.total_declarado
            integrante.reserva_liberada = False
            return integrante
        raise EstadoCambio(
            f"La persona {orden} ya fue confirmada. Recargá la lista.", estado_actual=caso.estado, caso=caso
        )

    # El formato se mira sobre el DNI crudo: `normalizar_ficha` borra las letras (#1441).
    datos_crudos = ficha.get(SECCION_DATOS) if isinstance(ficha, dict) else None
    crudo = datos_crudos.get("dni") if isinstance(datos_crudos, dict) else None
    if crudo not in (None, "") and not dni_bien_escrito(crudo):
        # Lo precargado del responsable (`datos_del_responsable`) no se re-juzga si vuelve intacto.
        guardado = grupo.responsable.dni if grupo.responsable_id else None
        if not (guardado and str(crudo).strip() == str(guardado).strip()):
            raise ValidationError({"dni": MENSAJE_DNI_INVALIDO})
    ficha = normalizar_ficha(ficha)
    _normalizar_telefono(ficha)
    dni = ficha[SECCION_DATOS].get("dni")
    if not dni_valido(dni):
        raise ValidationError({"dni": SIN_NUMERO_DE_DOCUMENTO})
    repetida = _ya_confirmada_en(filas, integrante, dni)
    if repetida is not None:
        raise repetida
    existente = buscar_ciudadano_por_dni(dni)
    # El DNI identifica, no autoriza a escribir: si la guardia declaró otro nombre, el legajo es de
    # otra persona (E-ERR-01). Mismo criterio que `crear_caso` para `DniRegistrado` (Cambio 486).
    datos = ficha[SECCION_DATOS]
    if (
        existente is not None
        and nombre_en_conflicto(existente, datos.get("nombre"), datos.get("apellido"))
        and not _es_el_responsable_con_identidad_a_revisar(caso, grupo, existente, datos)
    ):
        raise ValidationError({"dni": MENSAJE_DNI_DE_OTRA_PERSONA})
    _resolver_adulto_responsable(ficha, filas, orden)
    ficha = ficha_minima_valida(_con_lo_del_legajo(ficha, existente))
    cama = _cama_del_dispositivo(plaza, dispositivo, derivacion, usuario)

    # La reserva que toma esa cama, leída sin candado: decide el camino. `reservas_derivacion` la
    # vuelve a leer bloqueada, y si cambió en el medio falla con su propio error. Que sea de
    # **esta** derivación se mira acá: `consumir_reserva_de_derivacion` no recibe la derivación y
    # acepta la de cualquiera (`derivacion_id` no cambia nunca, así que leerlo sin candado alcanza).
    # Una reserva **común de la misma persona** en esa cama es suya: el ingreso la consume
    # (`propia`), como en `ingreso.confirmar_ingreso`.
    reserva = ReservaPlaza.objects.que_toman().filter(plaza_id=cama.pk).order_by("id").first()
    propia = None
    if reserva is not None and reserva.derivacion_id != derivacion.pk:
        if reserva.derivacion_id is None and existente is not None and reserva.ciudadano_id == existente.pk:
            propia, reserva = reserva, None
        else:
            raise ValidationError(
                {
                    "plaza": f"La cama {plaza_con_sector(cama, cama.sector.nombre)} "
                    "está reservada para otra persona · elegí otra."
                }
            )

    # El alta, antes de las plazas (ver el orden de candados del módulo).
    ciudadano = existente if existente is not None else _dar_de_alta(ficha)

    reserva_liberada = False
    try:
        if reserva is not None:
            estadia = consumir_reserva_de_derivacion(reserva=reserva, ciudadano=ciudadano, usuario=usuario)
        else:
            estadia, reserva_liberada = _ingresar_en_cama_libre(
                ciudadano=ciudadano,
                cama=cama,
                propia=propia,
                derivacion=derivacion,
                por_confirmar_despues=max(grupo.total_declarado - _confirmadas(filas) - 1, 0),
                usuario=usuario,
            )
    except AlojamientoEnLaRed as error:
        raise PersonaYaAlojada(ciudadano, error.verificacion) from error
    except ValidationError as error:
        raise _error_de_cama(error, cama) from error

    parentesco = ficha[SECCION_PARENTESCO]["parentesco"]
    if ciudadano.pk != grupo.responsable_id:
        _vincular_con_el_responsable(grupo, ciudadano, parentesco, caso)
    _completar_legajo(ciudadano, ficha)

    ficha.update(_claves_de_envio(integrante.ficha))
    if uuid_cliente is not None:
        ficha["uuid_cliente"] = str(uuid_cliente)
    ahora = timezone.now()
    integrante.ciudadano = ciudadano
    integrante.parentesco = parentesco
    integrante.parentesco_otro = ficha[SECCION_PARENTESCO].get("parentesco_otro", "")
    integrante.estadia = estadia
    integrante.ficha = ficha
    integrante.ficha_completa = ficha_esta_completa(ficha)
    integrante.confirmada_en = ahora
    integrante.save(
        update_fields=[
            "ciudadano",
            "parentesco",
            "parentesco_otro",
            "estadia",
            "ficha",
            "ficha_completa",
            "confirmada_en",
            "modificado",
        ]
    )

    confirmadas = _confirmadas(filas)  # la fila es la misma instancia que está en `filas`
    _trazar(
        caso,
        usuario,
        Accion.INTEGRANTE_CONFIRMADO,
        estado_anterior=caso.estado,
        detalle=(
            f"Persona {orden} confirmada · cama {plaza_con_sector(cama, cama.sector.nombre)} · "
            f"{confirmadas} de {grupo.total_declarado}"
        ),
    )
    integrante.ya_estaba = False
    integrante.confirmadas, integrante.total_declarado = confirmadas, grupo.total_declarado
    integrante.reserva_liberada = reserva_liberada
    return integrante


@transaction.atomic
def completar_ficha(*, caso, orden, usuario, ficha):
    """Completa las secciones 4 a 8 de una persona **ya confirmada** (M2-3, E6-integrantes).

    Vale con el ingreso en curso y con la familia ya alojada. ``ficha`` trae las secciones
    que se cargan (anidadas, como en :data:`ESQUEMA_FICHA`): cada sección **que viene**
    reemplaza a la guardada; las que no vienen, y las tres del mínimo —la identidad no se
    cambia después de confirmar—, quedan como estaban. Recalcula ``ficha_completa``.

    Un menor de 16 no puede quedar sin adulto responsable: se revalida el mínimo. El adulto elegido
    (``adulto_responsable_orden``) se valida solo si la sección «Observaciones» llega con uno; sin él se
    conserva el que había (orden y texto).

    Devuelve el ``IntegranteGrupo``.
    """

    caso, _derivacion = _abrir_ingreso(caso, usuario, Estado.INGRESO_EN_CURSO, Estado.ALOJADO)
    integrante = IntegranteGrupo.objects.filter(grupo_id=caso.grupo_id, orden=orden).first()
    if integrante is None:
        raise ValidationError({"orden": "Esa persona no es de esta familia. Recargá la lista."})
    if not integrante.confirmada:
        raise ValidationError({"orden": f"Primero confirmá a la persona {orden} con su cama."})

    ficha = ficha if isinstance(ficha, dict) else {}
    nueva = dict(integrante.ficha)
    for seccion in SECCIONES_OPCIONALES:
        if seccion in ficha:
            nueva[seccion] = ficha[seccion]
    nueva = normalizar_ficha(nueva)
    if SECCION_OBSERVACIONES in ficha:
        # Solo si la sección llega: guardar otra sección no revalida (ni pierde) al adulto de antes. Si llega
        # sin adulto —ni orden ni texto—, se conserva lo guardado: «sin tocar» no es «borralo».
        enviada = nueva[SECCION_OBSERVACIONES]
        if enviada.get("adulto_responsable_orden") or enviada.get("adulto_responsable"):
            _resolver_adulto_responsable(nueva, _filas_de(caso.grupo), orden)
        else:
            guardado = integrante.ficha.get(SECCION_OBSERVACIONES) or {}
            for clave in ("adulto_responsable", "adulto_responsable_orden"):
                if guardado.get(clave):
                    nueva[SECCION_OBSERVACIONES][clave] = guardado[clave]
    nueva = ficha_minima_valida(nueva)
    nueva.update(_claves_de_envio(integrante.ficha))
    integrante.ficha = nueva
    integrante.ficha_completa = ficha_esta_completa(nueva)
    integrante.save(update_fields=["ficha", "ficha_completa", "modificado"])
    _trazar(
        caso,
        usuario,
        Accion.FICHA_ACTUALIZADA,
        estado_anterior=caso.estado,
        detalle=f"Ficha de la persona {orden} · {'completa' if integrante.ficha_completa else 'incompleta'}",
    )
    return integrante


@transaction.atomic
def agregar_integrante(*, caso, usuario, uuid_cliente=None):
    """Suma una persona que no estaba declarada (HU-3.5, RN-3.8).

    ``total_declarado`` crece en uno y aparece una fila nueva, sin confirmar. No reserva
    cama: al confirmarla se elige entre las libres, y si no hay ninguna la confirmación lo
    dice («Sin cama libre · liberá una o cerrá con diferencia»). La traza cuenta «N sobre M
    declaradas», con M lo que dijo el Formulario 1.

    ``uuid_cliente`` (opcional, RU-16) queda en la ficha de la fila nueva: reenviarlo
    devuelve esa misma fila, con ``integrante.ya_estaba = True``, sin sumar otra.

    Devuelve el ``IntegranteGrupo`` nuevo, con ``ya_estaba`` y ``total_declarado``.
    """

    caso, _derivacion = _abrir_ingreso(caso, usuario, Estado.INGRESO_EN_CURSO)
    grupo = caso.grupo
    uuid_cliente = _como_uuid(uuid_cliente)
    filas = _filas_de(grupo)
    if uuid_cliente is not None:
        for fila in filas:
            if fila.ficha.get("uuid_cliente_alta") == str(uuid_cliente):
                fila.ya_estaba, fila.total_declarado = True, grupo.total_declarado
                return fila

    grupo.total_declarado += 1
    grupo.save(update_fields=["total_declarado", "modificado"])
    integrante = IntegranteGrupo.objects.create(
        grupo=grupo,
        orden=max((fila.orden for fila in filas), default=0) + 1,
        ficha={"uuid_cliente_alta": str(uuid_cliente)} if uuid_cliente is not None else {},
    )
    _trazar(
        caso,
        usuario,
        Accion.INTEGRANTE_AGREGADO,
        estado_anterior=caso.estado,
        detalle=(
            f"Agregada persona por el dispositivo · {grupo.total_declarado} sobre "
            f"{grupo.suma_de_cantidades()} declaradas"
        ),
    )
    integrante.ya_estaba, integrante.total_declarado = False, grupo.total_declarado
    return integrante


SOLO_SE_QUITA_LA_DE_LA_PUERTA = (
    "Solo se puede quitar a quien se agregó en la puerta y todavía no ingresó. "
    "Las personas del Formulario 1 y las ya confirmadas no se quitan."
)


@dataclass(frozen=True)
class PersonaQuitada:
    """Lo que devuelve :func:`quitar_integrante`: la persona quitada y cuántas quedan declaradas."""

    orden: int
    total_declarado: int
    ya_estaba: bool


@transaction.atomic
def quitar_integrante(*, caso, orden, usuario, fila_id=None):
    """Deshace «Agregar persona»: quita a quien la guardia sumó por error en la puerta (hallazgo 12).

    Solo se quita una fila que cumple ``IntegranteGrupo.se_puede_quitar``: la sumó la guardia (``orden`` mayor a lo
    declarado en el Formulario 1, sin columna nueva) y sigue sin confirmar. Nunca el responsable ni un integrante
    original. Exige el ingreso en curso y el alcance sobre el edificio de la derivación (:func:`_abrir_ingreso`).

    ``total_declarado`` baja en uno y queda ``INTEGRANTE_QUITADO`` en la traza. Además, si la derivación retiene más
    camas reservadas que personas sin confirmar (la fila sin confirmar que se va ya no pide la suya), se libera la
    sobrante con la regla de :func:`_ingresar_en_cama_libre`. La fila no tiene cama; la reserva sobrante es de la
    derivación.

    **El pedido identifica a la fila**, no solo su número: la numeración se reusa (se quita la 4, se agrega otra y
    es la 4). ``fila_id`` (opcional) es el ``id`` que la pantalla mostró; si ya no es el de la fila que hoy tiene ese
    ``orden``, es un reenvío tardío y se contesta ``ya_estaba = True`` sin tocar nada. Sin ``fila_id`` (la app o la
    pestaña vieja) actúa sobre el número.

    **Idempotente**: si esa fila ya no está y la traza dice que se quitó, devuelve ``ya_estaba = True``. Si nunca
    existió, ``ValidationError``; también si no se puede quitar (:data:`SOLO_SE_QUITA_LA_DE_LA_PUERTA`).
    """

    caso, derivacion = _abrir_ingreso(caso, usuario, Estado.INGRESO_EN_CURSO)
    grupo = caso.grupo
    declaradas = grupo.suma_de_cantidades()
    fila = IntegranteGrupo.objects.select_for_update().filter(grupo_id=grupo.pk, orden=orden).first()
    if fila is None:
        se_quito = TrazaCaso.objects.filter(
            caso_id=caso.pk, accion=Accion.INTEGRANTE_QUITADO, detalle__startswith=_prefijo_de_persona_quitada(orden)
        ).exists()
        if se_quito:
            return PersonaQuitada(orden, grupo.total_declarado, ya_estaba=True)
        raise ValidationError({"orden": "Esa persona no es de esta familia. Recargá la lista."})
    if fila_id is not None and fila.pk != fila_id:
        return PersonaQuitada(orden, grupo.total_declarado, ya_estaba=True)
    fila.grupo = grupo
    if not fila.se_puede_quitar:
        raise ValidationError({"orden": SOLO_SE_QUITA_LA_DE_LA_PUERTA})

    fila.delete()
    grupo.total_declarado -= 1
    grupo.save(update_fields=["total_declarado", "modificado"])
    sin_confirmar = IntegranteGrupo.objects.filter(grupo_id=grupo.pk, confirmada_en__isnull=True).count()
    _liberar_la_sobrante(derivacion=derivacion, por_confirmar_despues=sin_confirmar, usuario=usuario)
    _trazar(
        caso,
        usuario,
        Accion.INTEGRANTE_QUITADO,
        estado_anterior=caso.estado,
        detalle=(
            f"{_prefijo_de_persona_quitada(orden)} agregada por error en la puerta · {grupo.total_declarado} sobre "
            f"{declaradas} declaradas"
        ),
    )
    return PersonaQuitada(orden, grupo.total_declarado, ya_estaba=False)
