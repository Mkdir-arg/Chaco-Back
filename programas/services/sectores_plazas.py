"""Datos de la pantalla «Sectores y plazas» de un dispositivo (MVP v2, etapas 1 y 5 · P5).

La vista no cuenta ni decide estados: delega acá, y acá tampoco se deciden. El estado de
cada plaza (disponible, ocupada, reservada, prestada, fuera de servicio) y su tono los
deriva `programas.services.ocupacion.estado_de_plazas`, **el mismo** que usa el mapa del
asistente de ingreso: la misma plaza no puede verse distinta en las dos pantallas.

Los contadores del encabezado y de cada sector salen de `ocupacion.ocupacion_de_plazas`
(el `Conteo` del servicio), no de una cuenta propia de la pantalla.

Lo que se puede hacer con cada plaza
------------------------------------

P5 es donde se resuelven dos de las alertas de P4 —«préstamo o reserva vencida» y «plazas
fuera de servicio»—, así que cada plaza llega con las acciones que su situación admite
(`acciones`; casi siempre una) y el mapa la ofrece al modal de la pantalla: como botón sin
recarga (`plaza.click`) o, con `plaza.url` (`?plaza=<id>`), como enlace directo:

=====================================  ===================  ==========================
Situación de la plaza                  Acción               Capacidad
=====================================  ===================  ==========================
Fuera de servicio                      volver a servicio    ``dispositivo.editar``
Con una reserva o préstamo sin liberar liberar              ``dispositivo.admitir``
Ocupada (en este orden)                registrar el egreso  ``dispositivo.egresar``
                                       cambiar de plaza     ``dispositivo.admitir``
                                       sacar de servicio,   ``dispositivo.editar``
                                       **bloqueada**
                                       ver la estadía       ``ciudadano.ver``
                                       ver el legajo        ``ciudadano.ver``
Disponible                             reservar, prestar    ``dispositivo.admitir``
                                       y sacar de servicio  ``dispositivo.editar``
=====================================  ===================  ==========================

De la plaza disponible se ofrece cada opción a quien puede ejercerla: reservar y prestar
(revierten lo que dejaron fuera los Cambios 287, 291 y 325) piden `admitir`, y sacar de
servicio pide `editar`. Reservar y prestar exigen además `estados_que_reservan()` y reubicar `estados_que_cambian_de_plaza()`
    (Cambio 536); `estado_dispositivo` es el `Dispositivo.estado` de la institución. Reservar y prestar buscan a la persona por DNI en el padrón, así que
piden además `ciudadano.ver`, como el asistente de ingreso. La plaza ocupada se reubica con el
formulario del cambio de plaza, que necesita la estadía y el mapa de plazas libres: cargarlos
por plaza pasaría el presupuesto del mapa, así que ese modal se pide **al tocar la celda**
(`?plaza=<id>&fragmento=reubicar`) y la celda lleva `abrirReubicar(<id>)`.

«Con una reserva sin liberar» no es «reservada en el mapa»: la reserva vencida que nadie
liberó deja la plaza **Disponible** y sigue abierta (`ReservaPlaza.objects.abiertas()`). Es
exactamente la que enciende la alerta de P4, y si la acción se decidiera por el estado del
mapa, esa alerta no se podría resolver desde acá. El estado dibujado sigue saliendo de
`estado_de_plazas` y de ningún otro lado; lo que se suma es un segundo hecho, no un
segundo estado.

La plaza ocupada ofrece **reubicar** a quien puede admitir (Cambio 377, que revierte en
parte el 287): el modal mueve a la persona a otra plaza libre con `estadias.cambiar_plaza`.
Desde el Cambio 437 ofrece además, cada una con la capacidad que exige su vista destino,
**ver la estadía**, **ver el legajo** y **registrar el egreso** (enlaces: la estadía y la
persona salen de la misma consulta que el estado, `EstadoPlaza.estadia_id` y `ciudadano_id`) y
«sacar de servicio» **deshabilitada** con su motivo, a quien puede editar: `sacar_plaza_de_servicio`
la rechaza y tiene que saber por qué. Con una sola acción posible no hay menú: la celda va directo.
Las capacidades las resuelve la vista y llegan acá como booleanos: el servicio recibe hechos, no usuarios.

Costo
-----

**Consultas fijas, no una por sector** (lo que arrastraba el Cambio 272): las plazas de
todos los sectores salen en una sola consulta y el tope por sector se aplica en Python,
`estado_de_plazas` se llama **una vez** con todas las plazas dibujadas, y las reservas sin
resolver son otra consulta sola, la misma para cualquiera que mire. Antes eran tres
por sector, así que un dispositivo con ocho pabellones costaba veinticuatro consultas
nada más que para dibujarse.
"""

from urllib.parse import urlencode

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from programas.models import Dispositivo, Plaza, ReservaPlaza, Sector
from programas.selectors.capacidad_dispositivo import edificios_del_dispositivo, nombre_de_edificio
from programas.services.dispositivos import (
    CAP_VER,
    alcance_de_edificios,
    estados_que_cambian_de_plaza,
    estados_que_reservan,
    q_edificios_en_alcance,
)
from programas.services.estadias import reserva_abierta_de
from programas.services.nombre_plaza import clave_natural
from programas.services.ocupacion import (
    ESTADO_FUERA_SERVICIO,
    ESTADO_OCUPADA,
    ESTADO_PRESTADA,
    LEYENDA_PLAZAS,
    estado_de_plazas,
    ocupacion_de_plazas,
    tension_de_ocupacion,
)
from programas.services.plazas import motivo_para_no_dar_de_baja
from programas.urls_seguras import destino_seguro, entero_de_parametro

# Tope por sector: el componente dibuja hasta 200 y avisa «Mostrando 200 de N»; la vista
# acota cada sector para no mandar un dispositivo entero en una sola grilla.
TOPE_PLAZAS_POR_SECTOR = 200

#: Las acciones de P5. Cada una tiene su servicio en `programas.services.estadias`.
ACCION_LIBERAR = "liberar"
ACCION_FUERA_SERVICIO = "fuera_servicio"
ACCION_VOLVER = "volver"
ACCION_REUBICAR = "reubicar"
ACCION_RESERVAR = "reservar"
ACCION_PRESTAR = "prestar"
ACCION_VER_ESTADIA = "ver_estadia"
ACCION_VER_LEGAJO = "ver_legajo"
ACCION_EGRESAR = "egresar"
#: Abre el asistente de ingreso con la plaza ya marcada: es un enlace, no un formulario del modal.
ACCION_INGRESAR = "ingresar"
#: Dar de baja la plaza (Cambio 479). No entra en `acciones`: es configuración, como «Editar plaza»,
#: y el modal la ofrece al pie a quien puede configurar las plazas, con su bloqueo propio.
ACCION_BAJA = "baja"

# Las acciones cuyo formulario arma el navegador: con una sola, el modal abre directo en él.
ACCIONES_CON_FORMULARIO = (ACCION_RESERVAR, ACCION_PRESTAR, ACCION_FUERA_SERVICIO, ACCION_LIBERAR, ACCION_VOLVER)

#: El aviso del modal de una plaza ocupada cuando no hay a dónde mover a la persona.
MOTIVO_SIN_PLAZAS_LIBRES = "No hay plazas libres en el dispositivo para moverla."

#: Por qué una plaza ocupada no se saca de servicio. Lo mismo que rechaza
#: `estadias.sacar_plaza_de_servicio`, dicho antes de intentarlo.
MOTIVO_PLAZA_OCUPADA = "La plaza está ocupada: primero registrá el egreso o cambiala de plaza."


def se_puede_cambiar_plaza(estadia, dispositivo, *, con_plazas):
    """La regla única de «Cambiar plaza» (con plaza) y «Asignar plaza» (sin plaza), Cambio 536.

    Sin plaza se asigna una solo si el tipo maneja plazas (`con_plazas`); con plaza se cambia salvo que la
    institución esté cerrada. La solapa de estadías, el modal por URL y la pantalla de la estadía la comparten.
    """
    if estadia.plaza_id is None:
        return con_plazas
    return dispositivo.estado in estados_que_cambian_de_plaza()


def acciones_de_plaza(
    estado,
    con_reserva_abierta,
    *,
    puede_admitir=False,
    puede_editar=False,
    puede_buscar_personas=False,
    puede_egresar=False,
    estado_dispositivo,
):
    """Las acciones que admite una plaza y que quien mira puede ejercer, en el orden del modal.

    Fuera de servicio gana: es la misma precedencia que dibuja `estado_de_plazas`, y una
    plaza fuera de servicio con una reserva abierta —que el servicio de estadías no deja
    escribir— se repone antes de nada. Una reserva abierta se libera (`admitir`). La ocupada
    ofrece, en este orden y cada una con su capacidad (Cambio 582): registrar el egreso
    (`egresar`), cambiar de plaza (`admitir`), «sacar de servicio» (`editar`), siempre bloqueada con su motivo, y ver la
    estadía y el legajo (`ciudadano.ver`, `puede_buscar_personas`). La disponible ofrece reservar y prestar (`admitir`) y sacar de
    servicio (`editar`), y además ingresar a una persona en ella, que abre el asistente de ingreso con la
    plaza marcada: pide lo mismo que el asistente (`admitir` + `ciudadano.ver`) y un dispositivo activo
    (`estado_dispositivo`), porque el asistente rechaza los demás. Reservar y prestar buscan a la persona por DNI en el padrón, así que
    piden además `ciudadano.ver` (`puede_buscar_personas`), como el asistente de ingreso. Lista vacía: la plaza no es accionable para este usuario.
    """

    puede_reubicar = estado_dispositivo in estados_que_cambian_de_plaza()
    if estado.estado == ESTADO_FUERA_SERVICIO:
        return [ACCION_VOLVER] if puede_editar else []
    if con_reserva_abierta:
        return [ACCION_LIBERAR] if puede_admitir else []
    if estado.estado == ESTADO_OCUPADA:
        acciones = [ACCION_EGRESAR] if puede_egresar else []
        if puede_admitir and puede_reubicar:
            acciones.append(ACCION_REUBICAR)
        if puede_editar:
            acciones.append(ACCION_FUERA_SERVICIO)
        if puede_buscar_personas:
            acciones += [ACCION_VER_ESTADIA, ACCION_VER_LEGAJO]
        return acciones
    acciones = []
    if puede_admitir and puede_buscar_personas:
        if estado_dispositivo == Dispositivo.Estado.ACTIVO:
            acciones.append(ACCION_INGRESAR)
        if estado_dispositivo in estados_que_reservan():
            acciones += [ACCION_RESERVAR, ACCION_PRESTAR]
    if puede_editar:
        acciones.append(ACCION_FUERA_SERVICIO)
    return acciones


def bloqueo_de_plaza(estado, accion, hay_plazas_libres=True):
    """El motivo por el que la acción no va a proceder, o cadena vacía.

    `hay_plazas_libres` solo lo mira la reubicación y lo trae quien armó el formulario del
    cambio de plaza: saberlo cuesta el mapa de ingreso, que no se arma si la acción es otra.
    """

    if accion == ACCION_FUERA_SERVICIO and estado.estado == ESTADO_OCUPADA:
        return MOTIVO_PLAZA_OCUPADA
    if accion == ACCION_REUBICAR and not hay_plazas_libres:
        return MOTIVO_SIN_PLAZAS_LIBRES
    return ""


_FRASES_DE_LA_ACCION = {
    ACCION_RESERVAR: "reservarse",
    ACCION_PRESTAR: "prestarse",
    ACCION_LIBERAR: "liberarse",
    ACCION_FUERA_SERVICIO: "sacarse de servicio",
    ACCION_VOLVER: "volver a servicio",
}


def motivo_de_rechazo_de_estado(plaza, accion):
    """El motivo por el que el estado de la plaza no admite la acción, o ``None`` si la admite.

    La capacidad ya se exigió: acá se pregunta solo qué admite la plaza (estado, reserva abierta y
    estado de la institución), con las capacidades en alto.

    Solo conoce cinco acciones (``_FRASES_DE_LA_ACCION``: reservar, prestar, liberar, fuera de servicio y
    volver). Con otra, devuelve ``None`` si la plaza la ofrece y, si no la ofrece, falla con ``KeyError`` al
    armar la frase en vez de devolver un motivo: quien la llama ya filtró la acción antes.
    """
    estado = estado_de_plazas([plaza], puede_ver_personas=False)[plaza.pk]
    ofrecidas = acciones_de_plaza(
        estado,
        reserva_abierta_de(plaza) is not None,
        puede_admitir=True,
        puede_editar=True,
        puede_buscar_personas=True,
        puede_egresar=False,
        estado_dispositivo=plaza.sector.dispositivo.estado,
    )
    # «Sacar de servicio» una plaza ocupada sí se ofrece (deshabilitada, con su motivo): acá se rechaza.
    motivo = bloqueo_de_plaza(estado, accion)
    if not motivo and accion in ofrecidas:
        return None
    return motivo or f"Esta plaza no puede {_FRASES_DE_LA_ACCION[accion]} ahora."


def bloqueo_del_modal(estado, acciones):
    """El `bloqueo` que viaja con los datos del modal de una plaza: el de «sacar de servicio» si es
    una de sus opciones (queda deshabilitada con ese motivo) y, si no, el de su primera acción."""

    if ACCION_FUERA_SERVICIO in acciones:
        return bloqueo_de_plaza(estado, ACCION_FUERA_SERVICIO)
    return bloqueo_de_plaza(estado, acciones[0]) if acciones else ""


def url_solapa_estadias(dispositivo_pk):
    """El detalle del dispositivo abierto en la solapa Estadías."""

    return f"{reverse('dispositivos:detalle', args=[dispositivo_pk])}?tab=estadias"


#: Parámetro GET del filtro «Edificio» de la solapa. No se llama `edificio`: ese ya abre los modales del edificio.
PARAM_EDIFICIO_SECTORES = "sectores_edificio"

#: Parámetros GET de «Plazas dadas de baja» (Cambio 582). El filtro por sector no se llama `sector`: ese ya abre el
#: modal «Editar sector» de la pantalla suelta. `baja_abierto` abre un grupo sin filtrar: es la vuelta de «Reactivar».
PARAM_BAJA_SECTOR = "baja_sector"
PARAM_BAJA_ABIERTO = "baja_abierto"
#: Cuántos dígitos puede tener el id que viaja en esos dos parámetros: más no cabe en la columna, y ``int()`` de un número
#: de miles de dígitos levanta ``ValueError`` (500) con una URL armada a mano.
DIGITOS_DE_ID_EN_LA_URL = 10


def url_solapa_sectores(dispositivo_pk, edificio_id=None):
    """La pantalla «Sectores y plazas» de la institución (con el filtro «Edificio», si lo hay).

    Desde el Cambio 570 la ficha ya no tiene la solapa: el cuerpo vive en esta pantalla (todos los edificios) y en la
    solapa de la página de cada edificio. El nombre se conserva porque lo importan las vistas de acción.
    """

    url = reverse("dispositivos:sectores", args=[dispositivo_pk])
    return f"{url}?{PARAM_EDIFICIO_SECTORES}={edificio_id}" if edificio_id else url


def edificios_para_filtrar(usuario, dispositivo):
    """`[(id, nombre)]` de los edificios del dispositivo que ``usuario`` alcanza leyendo: las opciones del filtro «Edificio».

    El mismo alcance que acota los sectores (`alcance_de_edificios`): con alcance Edificios, solo los suyos.
    """

    alcance = alcance_de_edificios(usuario, dispositivo, CAP_VER)
    return list(alcance.filtrar(edificios_del_dispositivo(dispositivo), "pk").values_list("pk", "nombre"))


def filtro_de_edificio(usuario, dispositivo, pedido):
    """`(edificio_id, pildoras)` del filtro «Edificio» de la solapa, validado contra el alcance de ``usuario``.

    ``pedido`` es lo que llegó (querystring o campo oculto de un POST): solo vale si es uno de los edificios
    que ``usuario`` alcanza (`edificios_para_filtrar`); uno ajeno, inexistente o inválido se ignora y queda
    «Todos» (`None`). Con un solo edificio en alcance no hay filtro: ni valor ni píldora. Es el único lugar
    que decide esto: lo usan el armado de la solapa, el fragmento del modal y las vistas de acción que
    vuelven a ella.
    """

    edificios = edificios_para_filtrar(usuario, dispositivo)
    if len(edificios) < 2:
        return None, []
    pedido = str(pedido or "")
    edificio_id = next((pk for pk, _nombre in edificios if str(pk) == pedido), None)
    pildoras = [
        {
            "nombre": PARAM_EDIFICIO_SECTORES,
            "etiqueta": "Edificio",
            "opciones": [(str(pk), nombre) for pk, nombre in edificios],
            "valor": str(edificio_id or ""),
            "todos": "Todos",
        }
    ]
    return edificio_id, pildoras


def url_vuelta_a_sectores(request, dispositivo):
    """La solapa «Sectores y plazas» a la que vuelve una acción, con el filtro «Edificio» que traía el pedido.

    El formulario lleva el filtro en el oculto `sectores_edificio`; las confirmaciones por `data-confirm-url`
    («Reactivar») no tienen campos y lo llevan en la querystring de su URL. Se valida con `filtro_de_edificio`,
    así que un valor ajeno o inválido vuelve a «Todos». La URL sigue saliendo de `url_solapa_sectores`.

    La página operativa del edificio (Cambio 565) manda un ``next``: se vuelve a ella si es una URL de este sitio
    (mismo host y esquema, como `destino_de_vuelta` del Equipo); una de otro sitio se ignora.
    """

    siguiente = destino_seguro(request, "", desde=("POST", "GET"))
    if siguiente:
        return _con_bajas(siguiente, request)
    pedido = request.POST.get(PARAM_EDIFICIO_SECTORES) or request.GET.get(PARAM_EDIFICIO_SECTORES, "")
    edificio_id, _pildoras = filtro_de_edificio(request.user, dispositivo, pedido)
    return _con_bajas(url_solapa_sectores(dispositivo.pk, edificio_id), request)


def _con_bajas(url, request):
    """Suma a la vuelta «Ver inactivos» con el filtro por sector y el grupo abierto de «Plazas dadas de baja».

    Solo si el pedido los trae (los manda «Reactivar» de una plaza): son números, nada que venga de afuera se copia a
    la URL. Si el sector ya no existe, no tiene bajas o es ajeno, la pantalla los ignora al armar la lista.
    """

    pedidos = {}
    for nombre in (PARAM_BAJA_SECTOR, PARAM_BAJA_ABIERTO):
        numero = entero_de_parametro(
            request.POST.get(nombre) or request.GET.get(nombre, ""), max_digitos=DIGITOS_DE_ID_EN_LA_URL
        )
        if numero is not None:
            pedidos[nombre] = numero
    if not pedidos:
        return url
    separador = "&" if "?" in url else "?"
    return f"{url}{separador}inactivos=1&{urlencode(pedidos)}"


def url_modal_egreso(dispositivo_pk, estadia_pk, edificio_origen=None):
    """El detalle del dispositivo con el modal de egreso de esa estadía abierto (`?tab=estadias&egreso=`).

    Lo comparten la solapa Estadías y el menú de la plaza ocupada del mapa: un solo armado del enlace. Con
    ``edificio_origen`` es la solapa Estadías de la página de ese edificio.
    """

    if edificio_origen:
        pagina = reverse("dispositivos:edificio_operativo", args=[dispositivo_pk, edificio_origen])
        return f"{pagina}?tab=estadias&egreso={estadia_pk}"
    return f"{url_solapa_estadias(dispositivo_pk)}&egreso={estadia_pk}"


def enlaces_de_plaza(dispositivo, estado, acciones, plaza_pk, edificio_origen=None):
    """`{accion: url}` de las acciones de la plaza que son enlaces, no formularios.

    Cada destino es la vista que ya existe y la que decide si deja pasar: la estadía y el legajo
    piden `ciudadano.ver`, el egreso abre el modal de la solapa Estadías (`?tab=estadias&egreso=`) y
    el ingreso abre el asistente con la plaza marcada (`?plaza=`, `plaza_pk`). No consulta nada: la estadía y la persona vienen en el estado.

    Con ``edificio_origen`` (el mapa se está viendo en la página de ese edificio, Cambio 678), el ingreso lleva
    ``?edificio=`` para volver ahí y el egreso abre su modal en la solapa Estadías de esa misma página.
    """

    enlaces = {}
    if ACCION_INGRESAR in acciones:
        url = reverse("dispositivos:ingreso_persona", args=[dispositivo.pk])
        origen = f"&edificio={edificio_origen}" if edificio_origen else ""
        enlaces[ACCION_INGRESAR] = f"{url}?plaza={plaza_pk}{origen}"
    if estado.estadia_id is None:
        return enlaces
    if ACCION_VER_ESTADIA in acciones:
        enlaces[ACCION_VER_ESTADIA] = reverse("dispositivos:estadia_detalle", args=[dispositivo.pk, estado.estadia_id])
    if ACCION_VER_LEGAJO in acciones:
        enlaces[ACCION_VER_LEGAJO] = reverse("legajos:ciudadano_detalle", args=[estado.ciudadano_id])
    if ACCION_EGRESAR in acciones:
        enlaces[ACCION_EGRESAR] = url_modal_egreso(dispositivo.pk, estado.estadia_id, edificio_origen)
    return enlaces


def _q_plazas_en_alcance(usuario):
    """Sin ``usuario`` no acota (lo usan los cálculos sin persona); con él, los edificios que alcanza leyendo."""

    if usuario is None:
        return Q()
    return q_edificios_en_alcance(usuario, CAP_VER, "sector__dispositivo_id", "sector__edificio_id")


def _q_sectores_en_alcance(usuario):
    if usuario is None:
        return Q()
    return q_edificios_en_alcance(usuario, CAP_VER, "dispositivo_id", "edificio_id")


def plaza_para_accion(
    dispositivo,
    plaza_pk,
    *,
    puede_liberar=False,
    puede_configurar_plazas=False,
    puede_ver_personas=False,
    puede_egresar=False,
    usuario=None,
    edificio_id=None,
):
    """La plaza que pide `?plaza=<id>`, con su acción resuelta, o ``None``.

    Con ``usuario``, la plaza de un edificio fuera de su alcance es ``None`` como la ajena (RN4). Con
    ``edificio_id`` (la página operativa de un edificio), también lo es la plaza de otro edificio.

    ``None`` para la plaza inexistente, la de otra institución, la de un sector dado de
    baja —ninguna de las tres se dibuja en el mapa— y la que el usuario no puede
    gestionar: **el mismo resultado para las cuatro**, porque un mensaje distinto para la
    ajena sería un oráculo para enumerar los ids de las plazas de otras instituciones.

    El estado y la acción se vuelven a derivar acá con las mismas funciones que el mapa:
    el id viaja por la URL y entre el dibujo y el clic la plaza pudo cambiar de manos.
    """

    plaza = (
        Plaza.objects.filter(pk=plaza_pk, sector__dispositivo=dispositivo, sector__activo=True)
        .filter(_q_plazas_en_alcance(usuario))
        .filter(Q(sector__edificio_id=edificio_id) if edificio_id is not None else Q())
        .select_related("sector")
        .first()
    )
    if plaza is None:
        return None
    estado = estado_de_plazas([plaza], puede_ver_personas=puede_ver_personas)[plaza.pk]
    reserva = reserva_abierta_de(plaza)
    # `puede_liberar` es `dispositivo.admitir`: liberar, reubicar, reservar y prestar.
    acciones = acciones_de_plaza(
        estado,
        reserva is not None,
        puede_admitir=puede_liberar,
        puede_editar=puede_configurar_plazas,
        puede_buscar_personas=puede_ver_personas,
        puede_egresar=puede_egresar,
        estado_dispositivo=dispositivo.estado,
    )
    if not acciones:
        return None
    return {
        "plaza": plaza,
        "estado": estado,
        # `accion` es la primera: la única salvo en la plaza disponible, que ofrece varias.
        "accion": acciones[0],
        "acciones": acciones,
        "bloqueo": bloqueo_del_modal(estado, acciones),
        "reserva": reserva,
        "enlaces": enlaces_de_plaza(dispositivo, estado, acciones, plaza.pk, edificio_id),
    }


def datos_para_el_modal(plaza, estado, acciones, bloqueo="", enlaces=None, con_reserva_abierta=False, sector_nombre=""):
    """Lo que el modal Alpine necesita de una plaza, serializable con `json_script`.

    Sale de lo que el mapa ya calculó: ni una consulta más por plaza. `detalle` es el de
    `estado_de_plazas`, así que respeta `ciudadano.ver` igual que la celda. `bloqueo_baja` es por
    qué «Dar de baja» no va a proceder (plaza ocupada o con una reserva sin liberar), o vacío.
    `sector` y `ocupante` arman la línea de contexto de la plaza ocupada («A3 · Pabellón A · Ocupada por Pérez,
    Ana»); `ocupante` es el de `estado_de_plazas` y llega vacío a quien no tiene `ciudadano.ver`.
    """

    return {
        "codigo": plaza.codigo,
        "sector": sector_nombre,
        "ocupada": estado.estado == ESTADO_OCUPADA,
        "ocupante": estado.ocupante,
        "estado": estado.estado,
        # El aviso de «Liberar» distingue préstamo de reserva: lo dice el dato, no el texto de la etiqueta.
        "es_prestamo": estado.estado == ESTADO_PRESTADA,
        "detalle": estado.detalle,
        "acciones": list(acciones),
        # La acción cuyo formulario abre sin menú: la única de la plaza, si es de las que arma el navegador.
        "directa": acciones[0] if len(acciones) == 1 and acciones[0] in ACCIONES_CON_FORMULARIO else "",
        "bloqueo": bloqueo,
        # Los destinos de las acciones que son enlaces (plaza ocupada), por nombre de acción.
        "enlaces": enlaces or {},
        "bloqueo_baja": motivo_para_no_dar_de_baja(estado, con_reserva_abierta),
    }


def _resumen(conteo):
    """Las cifras de un `Conteo` del servicio de ocupación, con las claves que lee la pantalla.

    P5 separa las reservas de los préstamos; P4 conserva el agregado del servicio.
    """

    return {
        "total": conteo.totales,
        "operativas": conteo.operativas,
        "fuera_servicio": conteo.fuera_de_servicio,
        "ocupadas": conteo.ocupadas,
        "reservadas": conteo.reservadas_sin_prestamo,
        "prestadas": conteo.prestadas,
        "disponibles": conteo.disponibles,
        "porcentaje": tension_de_ocupacion(conteo).porcentaje,
    }


def _plaza_para_el_mapa(plaza, estado, url, click=""):
    """Un dict del mapa: estado y tono vienen del servicio, nunca del template ni de acá."""

    return {
        "codigo": plaza.codigo,
        "estado": estado.estado,
        "tono": estado.tono,
        "detalle": estado.detalle,
        "detalle_completo": estado.detalle_completo,
        "url": url,
        "click": click,
    }


def plazas_por_sector(sector_ids):
    """`{sector_id: [plazas]}` acotado al tope, en **una** consulta para todos los sectores.

    El recorte por sector va en Python y no en el SQL: un `LIMIT` por sector es una
    consulta por sector, que es el N+1 que esta pantalla arrastraba. Lo que se trae son
    las plazas cargadas del dispositivo, acotadas por la capacidad instalada real.
    """

    por_sector = {pk: [] for pk in sector_ids}
    plazas = (
        Plaza.objects.filter(sector_id__in=sector_ids)
        .only("id", "sector_id", "codigo", "tipo", "estado", "motivo_fuera_servicio")
        .order_by("sector_id", "codigo")
    )
    for plaza in plazas:
        por_sector[plaza.sector_id].append(plaza)
    # El orden natural y después el recorte: «99» antes que «100», también al pasar el tope.
    return {
        pk: sorted(fila, key=lambda p: clave_natural(p.codigo))[:TOPE_PLAZAS_POR_SECTOR]
        for pk, fila in por_sector.items()
    }


def _reservas_abiertas_por_plaza(plazas):
    """`{plaza_id: reserva_id}` de las reservas sin resolver. Una consulta.

    Se pregunta **siempre**, también para quien no puede liberar: la reserva no decide
    quién ve qué, decide qué acción admite la plaza. Si se saltara, una plaza reservada le
    ofrecería «sacar de servicio» a quien tiene `dispositivo.editar`, que es una acción
    que el servicio rechaza porque la plaza está tomada.

    El orden descendente hace que, si una plaza tuviera dos —que el bloqueo de la plaza
    impide—, quede la más vieja, la misma que `estadias.reserva_abierta_de` va a liberar.
    """

    if not plazas:
        return {}
    filas = (
        ReservaPlaza.objects.abiertas()
        .filter(plaza_id__in=[plaza.pk for plaza in plazas])
        .order_by("-id")
        .values_list("plaza_id", "id")
    )
    return dict(filas)


def sectores_con_plazas(
    dispositivo,
    *,
    puede_liberar=False,
    puede_configurar_plazas=False,
    puede_ver_personas=False,
    puede_egresar=False,
    usuario=None,
    edificio_id=None,
    edificio_origen=None,
    qs_url="",
):
    """Todo lo que la pantalla dibuja: sectores activos con su mapa acotado y los totales.

    ``edificio_id`` acota además a un edificio (el filtro «Edificio»; la vista ya lo validó contra el alcance, y
    el alcance se aplica igual). ``edificio_origen`` es el edificio en cuya página se dibuja el mapa, adonde vuelven
    el ingreso y el egreso (`enlaces_de_plaza`). ``qs_url`` antecede a `plaza=` y `editar_plaza=` en los enlaces de las celdas
    (`"tab=sectores&"` cuando el mapa vive en la solapa de la ficha).

    Las cifras del encabezado y de cada sector salen de `ocupacion.ocupacion_de_plazas` y
    los estados de las celdas de `ocupacion.estado_de_plazas`: las dos son el mismo
    servicio, así que el encabezado y el mapa no pueden decir cosas distintas.

    Con ``usuario``, solo los sectores de los edificios que alcanza (RN4); sin él, todos.

    `puede_liberar` (`dispositivo.admitir`; también habilita reubicar) y `puede_configurar_plazas`
    (`dispositivo.editar`) los resuelve la vista con alcance al dispositivo. Una plaza
    cuya acción el usuario no puede ejercer llega sin `url`, salvo que pueda editar su
    identidad: en ese caso enlaza al modal de edición, sin liberar ni cambiar el estado.

    La que sí tiene acción trae `url` (`?plaza=<id>`, el enlace directo) y, si su modal se
    arma en el cliente, `click` (`abrirPlaza(<id>)`): el mapa dibuja un botón y no recarga.
    `plazas_modal` es `{id: datos}` de esas plazas, para el `json_script` de la página. La
    reubicación es un botón también (`abrirReubicar(<id>)`), pero su modal no viaja en la
    página: lo pide la pantalla al tocar, porque depende de la estadía.
    """

    # Un solo instante para las dos: la vigencia de una reserva es por tiempo, y con dos
    # `now()` distintos el encabezado y una celda podrían discrepar justo en su borde.
    momento = timezone.now()
    q_sectores = _q_sectores_en_alcance(usuario)
    if edificio_id is not None:
        q_sectores &= Q(edificio_id=edificio_id)
    ocupacion = ocupacion_de_plazas(dispositivo, momento, q_sectores=q_sectores).de(dispositivo)
    sectores = {
        sector.pk: sector
        for sector in Sector.objects.filter(dispositivo=dispositivo, activo=True)
        .filter(q_sectores)
        .select_related("edificio")
    }
    por_sector = plazas_por_sector(list(sectores))

    dibujadas = [plaza for item in ocupacion.sectores for plaza in por_sector.get(item.sector_id, ())]
    # Una sola vez para todo el dispositivo, no una por sector: son dos consultas fijas.
    estados = estado_de_plazas(dibujadas, momento, puede_ver_personas=puede_ver_personas)
    reservas = _reservas_abiertas_por_plaza(dibujadas)

    armados = []
    plazas_modal = {}
    for item in ocupacion.sectores:
        sector = sectores[item.sector_id]
        plazas = por_sector.get(item.sector_id, [])
        celdas = []
        for plaza in plazas:
            estado = estados[plaza.pk]
            acciones = acciones_de_plaza(
                estado,
                plaza.pk in reservas,
                puede_admitir=puede_liberar,
                puede_editar=puede_configurar_plazas,
                puede_buscar_personas=puede_ver_personas,
                puede_egresar=puede_egresar,
                estado_dispositivo=dispositivo.estado,
            )
            url = f"?{qs_url}plaza={plaza.pk}" if acciones else ""
            click = ""
            if acciones == [ACCION_REUBICAR]:
                # Nada más que ofrecer: la celda va directo al formulario, sin menú.
                click = f"abrirReubicar({plaza.pk})"
            elif acciones:
                click = f"abrirPlaza({plaza.pk})"
                plazas_modal[plaza.pk] = datos_para_el_modal(
                    plaza,
                    estado,
                    acciones,
                    bloqueo_del_modal(estado, acciones),
                    enlaces_de_plaza(dispositivo, estado, acciones, plaza.pk, edificio_origen),
                    con_reserva_abierta=plaza.pk in reservas,
                    sector_nombre=sector.nombre,
                )
            if not url and puede_configurar_plazas:
                # Editar la identidad no libera la reserva ni exige dispositivo.admitir.
                url = f"?{qs_url}editar_plaza={plaza.pk}"
            celdas.append(_plaza_para_el_mapa(plaza, estado, url, click))
        armados.append(
            {
                "sector": sector,
                "edificio_nombre": nombre_de_edificio(sector),
                "resumen": _resumen(item.conteo),
                "difiere_de_lo_declarado": sector.capacidad != item.conteo.totales,
                "plazas": celdas,
            }
        )
    return {
        "sectores": armados,
        "totales": _resumen(ocupacion.conteo),
        "leyenda": LEYENDA_PLAZAS,
        "plazas_modal": plazas_modal,
    }
