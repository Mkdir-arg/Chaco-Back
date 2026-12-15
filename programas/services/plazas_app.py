"""«Plazas y estadías» para la app de campo (Cambio 596): los edificios que el usuario ve, el mapa de camas de uno y sus estadías.

Es la lectura de lo que la web muestra en la página operativa del edificio (``EdificioOperativoView``) con el mismo alcance
y las mismas reglas: nada de reglas nuevas, solo otra forma de entregarlas. Quién ve qué sale de
``CAPACIDADES_QUE_VEN_PLAZAS`` (Cambio 630: ``dispositivo.ver`` y también las de campo ``dispositivo.admitir`` y
``emergencia.recibir_kit``, cada una con su alcance), y qué puede hacer con cada cama, de ``acciones_de_plaza`` con las
capacidades ``dispositivo.admitir|egresar|editar`` y ``ciudadano.ver`` **sobre este edificio**: abrir la lectura no
habilita escribir. La web sigue pidiendo ``dispositivo.ver``.

``mapa_del_edificio`` es la pieza reutilizable: la leen el endpoint ``.../mapa/`` y, para devolver el mapa ya
actualizado, las acciones de la app (egreso, cambio de plaza, reservar, liberar…).

Costo
-----

Constante respecto de la cantidad de camas: el censo (3 consultas), las plazas (1), sus estados (2), las reservas
abiertas (1) y las estadías de las camas ocupadas (1), más lo que cuestan las capacidades. Nada por cama ni por sector.
"""

from django.db.models import Q
from django.utils import timezone

from core.rbac import puede
from programas.models import Dispositivo, Edificio, Estadia, ReservaPlaza
from programas.selectors.estadia_origen_emergencia import marcas_de_emergencia
from programas.services.detalle_dispositivo import FILTRO_ALOJADAS, FILTRO_EGRESADAS
from programas.services.dispositivos import (
    CAP_EDITAR,
    CAP_RECIBIR_KIT,
    CAP_VER,
    alcance_de_edificios,
    dispositivos_en_alcance,
    puede_operar_edificio,
    q_edificios_en_alcance,
)
from programas.services.edificio_operativo import _domicilio, estadias_del_edificio
from programas.services.estadias import CAP_ADMITIR, CAP_EGRESAR, CAP_VER_CIUDADANO
from programas.services.ingreso import maneja_plazas
from programas.services.ocupacion import (
    ESTADO_DISPONIBLE,
    ESTADO_FUERA_SERVICIO,
    ESTADO_OCUPADA,
    ESTADO_PRESTADA,
    ESTADO_RESERVADA,
    estado_de_plazas,
    nombre_completo_en_plaza,
    ocupacion_de_plazas,
)
from programas.services.plazas import puede_configurar_plazas
from programas.services.sectores_plazas import (
    ACCION_EGRESAR,
    ACCION_FUERA_SERVICIO,
    ACCION_INGRESAR,
    ACCION_LIBERAR,
    ACCION_PRESTAR,
    ACCION_RESERVAR,
    ACCION_REUBICAR,
    ACCION_VOLVER,
    acciones_de_plaza,
    bloqueo_de_plaza,
    plazas_por_sector,
    se_puede_cambiar_plaza,
)

#: El estado de la plaza en la API: un código estable, no el texto que dibuja la web.
ESTADO_DE_LA_APP = {
    ESTADO_DISPONIBLE: "disponible",
    ESTADO_OCUPADA: "ocupada",
    ESTADO_RESERVADA: "reservada",
    ESTADO_PRESTADA: "prestada",
    ESTADO_FUERA_SERVICIO: "fuera_servicio",
}

#: Las acciones sobre una cama que la app ofrece. Quedan afuera ``ver_estadia``, ``ver_legajo`` y ``baja``.
ACCIONES_DE_LA_APP = (
    ACCION_INGRESAR,
    ACCION_EGRESAR,
    ACCION_REUBICAR,
    ACCION_LIBERAR,
    ACCION_RESERVAR,
    ACCION_PRESTAR,
    ACCION_FUERA_SERVICIO,
    ACCION_VOLVER,
)

ESTADO_ESTADIA_ACTIVA = "activa"
ESTADO_ESTADIA_EGRESADA = "egresada"
#: De dónde viene la estadía que lista la app: de un caso de emergencia o de un ingreso directo al dispositivo.
ORIGEN_EMERGENCIA = "emergencia"
ORIGEN_DISPOSITIVO = "dispositivo"


def _iso(momento):
    return timezone.localtime(momento).isoformat() if momento else None


def _resumen(conteo):
    """Las cifras de un ``Conteo`` con las claves de la app."""

    return {
        "total": conteo.totales,
        "libres": conteo.disponibles,
        "ocupadas": conteo.ocupadas,
        "reservadas": conteo.reservadas_sin_prestamo,
        "prestadas": conteo.prestadas,
        "fuera_servicio": conteo.fuera_de_servicio,
    }


# ---------------------------------------------------------------------------------------
# Qué edificios ve el usuario
# ---------------------------------------------------------------------------------------


#: Quién ve «Plazas y estadías» en la app (Cambio 630, decisión del PM del 07/12/2026): quien tiene **alguna** de estas
#: sobre el edificio, con el alcance de esa capacidad. Es la definición única: la usan el perfil, las pantallas de
#: Plazas, las acciones sobre una cama, las estadías y el ingreso. El backoffice sigue pidiendo ``dispositivo.ver``.
CAPACIDADES_QUE_VEN_PLAZAS = (CAP_VER, CAP_ADMITIR, CAP_RECIBIR_KIT)


def dispositivos_de_plazas(user):
    """Las instituciones que ``user`` alcanza con alguna de :data:`CAPACIDADES_QUE_VEN_PLAZAS`."""

    en_alcance = Q(pk__in=[])
    for capacidad in CAPACIDADES_QUE_VEN_PLAZAS:
        en_alcance |= Q(pk__in=dispositivos_en_alcance(user, capacidad).values("pk"))
    return Dispositivo.objects.filter(en_alcance)


def q_plazas_en_alcance(user, campo_dispositivo, campo_edificio):
    """La forma ``Q`` de «institución **y** edificio en alcance» con cualquiera de las capacidades de Plazas.

    Cada capacidad lleva su institución junto a su acote de edificio (el alcance Edificios de una no se amplía con la
    institución de otra), y se unen. Solo para ``filter``, como ``q_edificios_en_alcance``.
    """

    en_alcance = Q(pk__in=[])
    for capacidad in CAPACIDADES_QUE_VEN_PLAZAS:
        en_alcance |= Q(**{f"{campo_dispositivo}__in": dispositivos_en_alcance(user, capacidad).values("pk")}) & (
            q_edificios_en_alcance(user, capacidad, campo_dispositivo, campo_edificio)
        )
    return en_alcance


def pares_de_plazas(user):
    """Los vínculos institución-edificio que ``user`` ve en Plazas, como filas del vínculo."""

    return Edificio.dispositivos.through.objects.filter(q_plazas_en_alcance(user, "dispositivo_id", "edificio_id"))


def edificio_de_plazas(user, dispositivo, edificio_pk):
    """El edificio, o ``None``: vinculado a ``dispositivo`` y en el alcance de alguna capacidad de Plazas de ``user``.

    ``None`` es el 404 de la vista (el mismo para un edificio inexistente, ajeno o fuera de alcance). Es
    ``edificio_de_la_institucion`` con la unión de capacidades.
    """

    edificio = Edificio.objects.filter(pk=edificio_pk, dispositivos=dispositivo).first()
    if edificio is None:
        return None
    for capacidad in CAPACIDADES_QUE_VEN_PLAZAS:
        if alcance_de_edificios(user, dispositivo, capacidad).permite(edificio.pk):
            return edificio
    return None


def ve_plazas(user):
    """¿``user`` ve al menos un edificio en Plazas? Es la clave ``plazas`` del perfil de la app."""

    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return pares_de_plazas(user).exists()


def edificios_de_la_app(user):
    """Un ítem por par institución-edificio en alcance de Plazas, por nombre de edificio, con las cifras de sus camas.

    Cuatro consultas fijas: los pares, y el censo de plazas de todas las instituciones juntas (3).
    """

    pares = list(
        pares_de_plazas(user)
        .select_related("edificio", "dispositivo")
        .only(
            "dispositivo_id",
            "edificio_id",
            "dispositivo__nombre",
            "edificio__nombre",
            "edificio__calle",
            "edificio__numero",
            "edificio__piso_departamento",
            "edificio__localidad",
            "edificio__provincia",
        )
        .order_by("edificio__nombre", "edificio_id", "dispositivo__nombre", "dispositivo_id")
    )
    if not pares:
        return []
    censo = ocupacion_de_plazas(
        sorted({par.dispositivo_id for par in pares}),
        q_sectores=q_plazas_en_alcance(user, "dispositivo_id", "edificio_id"),
    )
    return [
        {
            "dispositivo": {"id": par.dispositivo_id, "nombre": par.dispositivo.nombre},
            "edificio": {
                "id": par.edificio_id,
                "nombre": par.edificio.nombre,
                "direccion": ", ".join(_domicilio(par.edificio)),
            },
            "resumen": _resumen(censo.por_dispositivo[par.dispositivo_id].conteo_del_edificio(par.edificio_id)),
        }
        for par in pares
    ]


# ---------------------------------------------------------------------------------------
# El mapa de un edificio
# ---------------------------------------------------------------------------------------


def _reservas_abiertas(plaza_ids, momento):
    """``{plaza_id: (reserva_id, vigente)}`` de las reservas sin resolver. Una consulta.

    ``reserva_id`` es el de la más vieja sin resolver, la misma que ``estadias.reserva_abierta_de`` libera.
    ``vigente`` es ``(desde, hasta, nombre, dni)`` de la reserva que hace «reservada» o «prestada» a la plaza en
    ``momento`` (la que cuenta ``estado_de_plazas``; con varias, la más nueva), o ``None`` si todas vencieron.
    """

    if not plaza_ids:
        return {}
    filas = (
        ReservaPlaza.objects.abiertas()
        .filter(plaza_id__in=plaza_ids)
        .order_by("-id")
        .values_list("plaza_id", "id", "desde", "hasta", "ciudadano__apellido", "ciudadano__nombre", "ciudadano__dni")
    )
    abiertas = {}
    for plaza_id, pk, desde, hasta, apellido, nombre, dni in filas:
        _viejo, vigente = abiertas.get(plaza_id, (None, None))
        if vigente is None and desde <= momento and (hasta is None or hasta >= momento):
            vigente = (desde, hasta, nombre_completo_en_plaza(apellido, nombre), dni)
        abiertas[plaza_id] = (pk, vigente)
    return abiertas


def _estadias_de_las_camas(estadia_ids):
    """``{estadia_id: (fecha_ingreso, dni)}`` de las estadías de las camas ocupadas. Una consulta."""

    if not estadia_ids:
        return {}
    filas = Estadia.objects.filter(pk__in=estadia_ids).values_list("pk", "fecha_ingreso", "ciudadano__dni")
    return {pk: (ingreso, dni) for pk, ingreso, dni in filas}


def mapa_del_edificio(user, dispositivo, edificio):
    """El mapa de camas de ``edificio`` en ``dispositivo`` para ``user``: la respuesta de ``.../mapa/``.

    Quien llama ya resolvió el alcance (``edificio_de_plazas``: ajeno o fuera de alcance es 404). Acá se
    deciden las capacidades **sobre este edificio** y, con ellas, las acciones de cada cama
    (:func:`~programas.services.sectores_plazas.acciones_de_plaza`, filtradas a las de la app). Sin ``ciudadano.ver``
    la cama no dice quién la ocupa: ``persona`` es ``None``, igual que el mapa de la web.
    """

    momento = timezone.now()
    puede_admitir = puede_operar_edificio(user, dispositivo, edificio.pk, CAP_ADMITIR)
    puede_egresar = puede_operar_edificio(user, dispositivo, edificio.pk, CAP_EGRESAR)
    puede_editar = puede_configurar_plazas(
        user, dispositivo, puede_editar=puede_operar_edificio(user, dispositivo, edificio.pk, CAP_EDITAR)
    )
    ver_personas = puede(user, CAP_VER_CIUDADANO)

    ocupacion = ocupacion_de_plazas(dispositivo, momento, q_sectores=Q(edificio_id=edificio.pk)).de(dispositivo)
    por_sector = plazas_por_sector([sector.sector_id for sector in ocupacion.sectores])
    dibujadas = [plaza for sector in ocupacion.sectores for plaza in por_sector.get(sector.sector_id, ())]
    estados = estado_de_plazas(dibujadas, momento, puede_ver_personas=ver_personas)
    reservas = _reservas_abiertas([plaza.pk for plaza in dibujadas], momento)
    estadias = _estadias_de_las_camas([e.estadia_id for e in estados.values() if e.estadia_id])

    sectores = []
    for sector in ocupacion.sectores:
        plazas = []
        for plaza in por_sector.get(sector.sector_id, ()):
            estado = estados[plaza.pk]
            reserva = reservas.get(plaza.pk)
            acciones = [
                accion
                for accion in acciones_de_plaza(
                    estado,
                    reserva is not None,
                    puede_admitir=puede_admitir,
                    puede_editar=puede_editar,
                    puede_buscar_personas=ver_personas,
                    puede_egresar=puede_egresar,
                    estado_dispositivo=dispositivo.estado,
                )
                if accion in ACCIONES_DE_LA_APP
            ]
            persona = desde = hasta = None
            if estado.estadia_id:
                ingreso, dni = estadias[estado.estadia_id]
                desde = _iso(ingreso)
                persona = {"nombre": estado.ocupante, "dni": dni} if ver_personas else None
            elif (
                reserva is not None and reserva[1] is not None and estado.estado in (ESTADO_RESERVADA, ESTADO_PRESTADA)
            ):
                reservada_desde, reservada_hasta, nombre, dni = reserva[1]
                desde, hasta = _iso(reservada_desde), _iso(reservada_hasta)
                persona = {"nombre": nombre, "dni": dni} if ver_personas else None
            plazas.append(
                {
                    "id": plaza.pk,
                    "codigo": plaza.codigo,
                    "tipo": plaza.tipo,
                    "estado": ESTADO_DE_LA_APP[estado.estado],
                    "persona": persona,
                    "estadia_id": estado.estadia_id,
                    "reserva_id": reserva[0] if reserva is not None else None,
                    "desde": desde,
                    "hasta": hasta,
                    "acciones": acciones,
                    "bloqueo": bloqueo_de_plaza(estado, ACCION_FUERA_SERVICIO)
                    if ACCION_FUERA_SERVICIO in acciones
                    else "",
                }
            )
        sectores.append(
            {
                "id": sector.sector_id,
                "nombre": sector.nombre,
                "tipo": sector.tipo,
                "resumen": _resumen(sector.conteo),
                "plazas": plazas,
            }
        )
    return {
        "dispositivo": {"id": dispositivo.pk, "nombre": dispositivo.nombre, "estado": dispositivo.estado},
        "edificio": {"id": edificio.pk, "nombre": edificio.nombre},
        "resumen": _resumen(ocupacion.conteo),
        "puede": {
            "egresar": puede_egresar,
            "admitir": puede_admitir,
            "editar": puede_editar,
            "ver_personas": ver_personas,
        },
        "sectores": sectores,
    }


# ---------------------------------------------------------------------------------------
# Las estadías de un edificio
# ---------------------------------------------------------------------------------------


def estadias_de_la_app(user, dispositivo, edificio, estado, sector, pagina, buscar=""):
    """La página de estadías del edificio (``?estado=activa|egresada&sector=<id>``) y sus filas para la app.

    Reusa :func:`~programas.services.edificio_operativo.estadias_del_edificio`, la misma de la solapa de la web:
    ``estado`` desconocido es «activa» y un sector ajeno se ignora. Devuelve ``(página, filas)``; las filas ya
    traen la marca de Emergencia (una consulta fija) y las acciones que el usuario puede ejercer sobre cada una.

    ``buscar`` (``?q=``, Cambio 637) filtra por DNI o por nombre y apellido, y **solo** con ``ciudadano.ver``: sin
    esa capacidad la fila no muestra a la persona y buscar por DNI permitiría enumerar quién está alojado, así que
    el texto se ignora.
    """

    datos = estadias_del_edificio(
        user,
        dispositivo,
        edificio,
        FILTRO_EGRESADAS if estado == ESTADO_ESTADIA_EGRESADA else FILTRO_ALOJADAS,
        sector,
        pagina,
        buscar=buscar if puede(user, CAP_VER_CIUDADANO) else "",
    )
    pagina_de_estadias = datos["estadias"]
    ver_personas = datos["puede_ver_ciudadano"]
    con_plazas = maneja_plazas(dispositivo)
    marcas = marcas_de_emergencia([e.pk for e in pagina_de_estadias], con_familia=False)
    filas = []
    for estadia in pagina_de_estadias:
        activa = estadia.estado == Estadia.Estado.ACTIVA
        acciones = []
        if activa and datos["puede_egresar"]:
            acciones.append(ACCION_EGRESAR)
        if activa and datos["puede_cambiar"] and se_puede_cambiar_plaza(estadia, dispositivo, con_plazas=con_plazas):
            acciones.append(ACCION_REUBICAR)
        marca = marcas.get(estadia.pk)
        plaza = estadia.plaza
        filas.append(
            {
                "id": estadia.pk,
                "persona": (
                    {"nombre": estadia.ciudadano.apellido_nombre, "dni": estadia.ciudadano.dni}
                    if ver_personas
                    else None
                ),
                "sector": {"id": plaza.sector.pk, "nombre": plaza.sector.nombre} if plaza else None,
                "plaza": {"id": plaza.pk, "codigo": plaza.codigo} if plaza else None,
                "fecha_ingreso": _iso(estadia.fecha_ingreso),
                "fecha_egreso": _iso(estadia.fecha_egreso),
                "estado": ESTADO_ESTADIA_ACTIVA if activa else ESTADO_ESTADIA_EGRESADA,
                "origen": ORIGEN_EMERGENCIA if marca else ORIGEN_DISPOSITIVO,
                "emergencia": {"caso_numero": marca["numero"]} if marca else None,
                "acciones": acciones,
            }
        )
    return pagina_de_estadias, filas
