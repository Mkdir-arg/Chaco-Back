"""Métricas del dashboard del Programa Becas (análisis #366, Cambio 64).

Una sola fuente para la solapa, el endpoint JSON y las exportaciones: todo lo que
se muestra sale de :func:`metricas` (o de :func:`metricas_cacheadas`) y de
:func:`distribucion_respuestas`. El módulo no inventa reglas de dominio: lee lo que
el sistema ya guarda, con el mismo alcance por rol que el resto de Becas
(`programas/services/autorizacion.py`), y nunca parte de ``Formulario.objects.all()``.

Reglas del análisis que gobiernan cada bloque (RN-N) están citadas en su función.

Ojo con la palabra ``programa``: acá es siempre el **ProgramaSiis** de la pantalla
(``/becas/config/programas/<pk>/``). Las funciones de ``autorizacion`` reciben otro
``programa`` —el ``Programa`` del RBAC que ancla los roles de Becas— y resuelven el
suyo solas; pasarles el ProgramaSiis vacía el alcance. Por eso se las llama sin ese
argumento y el recorte por ProgramaSiis se hace después, con ``filter``.

Estrategia de consultas (Cambio 64, corrección de performance): el alcance se
resuelve **una sola vez** a listas de ids (segmentos, convocatorias, relevamientos)
y todo lo demás filtra por ``relevamiento_id IN (...)`` plano, sin subconsultas
anidadas. Una única consulta agrupada por (relevamiento, estado) alimenta los
estados, los canales, la tabla de convocatorias y la producción territorial. Las
respuestas se extraen en SQL por clave del JSON (``JSON_EXTRACT``) en vez de
decodificar cada documento en Python, y también se cachean. En producción el driver
corta cualquier consulta que pase los 10 s (``read_timeout``): cada consulta de acá
tiene que ser trivial para el motor.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, time, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db.models import Count, Exists, F, Func, JSONField, OuterRef, Q, Sum, Value
from django.utils import timezone

from programas.models import (
    AdjuntoFormulario,
    Convocatoria,
    Formulario,
    ItemDiseno,
    ListaEspera,
    OrigenRequisito,
    PreguntaGlobal,
    Relevamiento,
    RequisitoNativo,
    Segmento,
    TipoCampo,
    ValidacionSIS,
)
from programas.services import condiciones
from programas.services.autorizacion import (
    convocatorias_visibles,
    es_coordinador_regional_becas,
    programa_becas,
    puede_relevamiento_publico,
    segmentos_visibles,
    subsegmentos_a_cargo,
    subsegmentos_visibles,
)
from programas.services.becas import get_campos_formulario
from programas.services.filas import celdas
from programas.services.foto_campos import repetibles_de
from programas.services.reportes import Reporte, ReportePerezoso
from programas.services.respuestas import campos_de, id_de_fila, legible, planos_de

logger = logging.getLogger(__name__)

CACHE_TIMEOUT = 300  # RN-17: hasta 5 minutos de antigüedad
CACHE_PREFIX = "becas:dashboard"
#: Segundos entre dos ``?recalcular=1`` atendidos para el mismo recorte (G1b-12).
RECALCULO_MINIMO = 30
TOP_TERRITORIALES = 8
TOP_LOCALIDADES = 7
SIN_LOCALIDAD = "Sin localidad"
OTRAS_LOCALIDADES = "Otras"

RELEVAMIENTOS_EN_CURSO = (Relevamiento.Estado.EN_CURSO, Relevamiento.Estado.FINALIZANDO)

#: Clave de un campo propio del constructor (``nueva_clave("cp")`` = ``cp-`` + hex).
#: Se valida antes de armar la ruta JSON y antes de decidir de qué columna se lee.
_CLAVE_PROPIA = re.compile(r"^cp-[0-9A-Za-z_-]{1,48}$")
#: El resto del espacio de claves del diseño: catálogo (``pg-``/``rn-``), grupos y textos.
_CLAVE_DISENO = re.compile(r"^(?:pg|rn|g|t)-[0-9A-Za-z_-]{1,48}$")
#: Tamaño del lote de la segunda pasada del Excel por persona. El mismo ``chunk_size``
#: que usa la pasada principal: lo que viaja es ``respuestas`` (~0,8 KB por caso), así
#: que un lote son ~1,6 MB y la consulta sigue lejos del ``read_timeout`` de 10 s de
#: ECOM. Los lotes de 500 de la primera versión protegían de la **foto**, que ya no se
#: lee por fila; con 20.000 casos eran 40 consultas en vez de 10, al mismo tiempo.
LOTE_RESPUESTAS = 2000
#: Consultas que cuesta cada lote del export por persona: una de la pasada que resuelve
#: las columnas y dos de la que arma las filas (el caso con sus respuestas, y sus
#: adjuntos). El presupuesto de `scripts/perf_budgets.json` lo expresa como una consulta
#: cada `LOTE_RESPUESTAS // CONSULTAS_POR_LOTE` casos.
CONSULTAS_POR_LOTE = 3


# ---------------------------------------------------------------------------
# Filtros y resultado
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Filtros:
    """Recorte único que gobierna toda la solapa (RN-4).

    ``desde``/``hasta`` acotan por ``Formulario.creado`` (RN-7); los demás campos
    son estructurales. ``canal`` es un valor de ``Relevamiento.Tipo`` o ``None``.
    """

    desde: date | None = None
    hasta: date | None = None
    segmento_id: int | None = None
    convocatoria_id: int | None = None
    relevamiento_id: int | None = None
    canal: str | None = None

    @property
    def con_ventana(self):
        return self.desde is not None and self.hasta is not None

    def clave(self):
        return json.dumps(asdict(self), default=str, sort_keys=True)


@dataclass
class Indicadores:
    convocatorias_total: int = 0
    convocatorias_activas: int = 0
    convocatorias_cerradas_vencimiento: int = 0
    relevamientos_total: int = 0
    relevamientos_en_curso: int = 0
    relevamientos_publicos: int = 0
    formularios_recibidos: int = 0
    variacion_periodo_anterior: int | None = None  # RN-8: porcentaje entero o None
    aprobados: int = 0
    tasa_aprobacion: float = 0.0
    pendientes: int = 0
    cupo_total: int = 0  # RN-9: del segmento, sin ventana
    cupo_ocupado: int = 0
    lista_espera: int = 0  # RN-11: no promovidos


@dataclass
class Datos:
    programa_id: int
    programa_nombre: str
    filtros: dict
    alcance: str
    calculado_en: str
    indicadores: Indicadores = field(default_factory=Indicadores)
    serie_semanal: list = field(default_factory=list)
    estados: list = field(default_factory=list)
    canales: list = field(default_factory=list)
    convocatorias: list = field(default_factory=list)
    relevamientos_por_estado: list = field(default_factory=list)
    embudo: list = field(default_factory=list)
    territoriales: list = field(default_factory=list)
    localidades: dict = field(default_factory=lambda: {"top": [], "detalle": []})

    def to_dict(self):
        return asdict(self)


@dataclass
class Pregunta:
    clave: str
    texto: str
    tipo: str
    origen: str
    opciones: list
    multiple: bool
    #: Solo para un campo propio cuya visibilidad depende de una condición: los
    #: ítems del diseño donde vive (``{clave, tipo, padre, condicion}``), para
    #: descartar las respuestas que el motor de condiciones oculta. Vacío = la
    #: pregunta se ve siempre y la cuenta agrupada en SQL ya es la correcta.
    plan: tuple = ()
    #: RN-L13 (#1498): la clave del loop si la pregunta se grafica **por fila** (clave
    #: ``fila:<convocatoria>:<campo>``); vacío = cuenta casos, como siempre.
    loop: str = ""
    convocatoria_id: int | None = None
    #: La clave del campo dentro del loop (``pg-12``, ``cp-…``): lo que se lee de cada fila.
    campo: str = ""
    #: Lo que la tarjeta avisa debajo del título (la pregunta general que también se hace por fila).
    aviso: str = ""


@dataclass
class Distribucion:
    clave: str
    texto: str
    tipo: str
    origen: str
    multiple: bool
    base: int
    opciones: list  # [{"opcion", "total", "pct"}]
    #: Qué cuenta la base: casos («formularios») o filas de un loop (RN-L13). Con valor
    #: por defecto a nivel de clase: una entrada vieja de la caché se sigue leyendo.
    unidad: str = "formularios"
    aviso: str = ""

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class Alcance:
    """El recorte ya resuelto a ids: se calcula una vez por petición y lo comparten
    la clave de caché, las métricas y las respuestas.

    ``relevamientos`` es una tupla de dicts ``{id, convocatoria_id, tipo,
    territorial_id, estado}``: la estructura es chica (decenas o cientos de filas) y
    con ella se derivan en Python los cortes por convocatoria, canal y territorial
    sin volver a consultar.
    """

    segmento_ids: tuple
    convocatoria_ids: tuple
    relevamientos: tuple
    regional: bool
    huella: str

    @property
    def relevamiento_ids(self):
        return tuple(r["id"] for r in self.relevamientos)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _aware_start(fecha):
    return timezone.make_aware(datetime.combine(fecha, time.min), timezone.get_current_timezone())


def _pct(parte, total, decimales=1):
    if not total:
        return 0.0
    return round(parte * 100 / total, decimales)


def _fecha_local(valor):
    if isinstance(valor, datetime):
        return timezone.localtime(valor).date()
    return valor


def _lunes(fecha):
    return fecha - timedelta(days=fecha.weekday())


def _iso(fecha):
    """Una fecha cero de MySQL (``0000-00-00``, admitida por el sql_mode de prod)
    llega como None: no puede tirar el tablero."""
    return fecha.isoformat() if fecha else ""


# ---------------------------------------------------------------------------
# Alcance (RN-3): una vez por petición
# ---------------------------------------------------------------------------
def resolver_alcance(user, programa, filtros):
    """Segmentos, convocatorias y relevamientos del recorte, como ids.

    Reusa las funciones de ``autorizacion`` (nunca se redefine quién ve qué) pero
    materializa el resultado: de acá en adelante todas las consultas filtran por
    listas planas de ids en vez de subconsultas anidadas.
    """
    visibles = tuple(segmentos_visibles(user).filter(programa=programa).order_by("pk").values_list("pk", flat=True))
    regional = es_coordinador_regional_becas(user)
    subsegmentos = tuple(subsegmentos_a_cargo(user).order_by("pk").values_list("pk", flat=True)) if regional else ()
    publicos = puede_relevamiento_publico(user, programa=programa_becas(user))
    huella = _huella(visibles, subsegmentos, publicos)

    convs = convocatorias_visibles(user).filter(segmento__programa=programa)
    if filtros.segmento_id:
        convs = convs.filter(segmento_id=filtros.segmento_id)
    if filtros.convocatoria_id:
        convs = convs.filter(pk=filtros.convocatoria_id)
    conv_rows = list(convs.order_by().values_list("pk", "segmento_id"))
    conv_ids = [pk for pk, _ in conv_rows]

    rels = Relevamiento.objects.filter(convocatoria_id__in=conv_ids)
    if not publicos:
        # SEC-22: sin RN-P13 los relevamientos de link público no entran al recorte, y
        # con ellos se van sus casos de **todo** el dashboard: indicadores, series,
        # distribuciones y los bloques que se exportan a CSV/XLSX.
        rels = rels.exclude(tipo=Relevamiento.Tipo.PUBLICO)
    if filtros.relevamiento_id:
        rels = rels.filter(pk=filtros.relevamiento_id)
    if filtros.canal:
        rels = rels.filter(tipo=filtros.canal)
    rel_rows = tuple(rels.order_by().values("id", "convocatoria_id", "tipo", "territorial_id", "estado"))

    # Con filtro de relevamiento, la convocatoria en alcance es solo la de ese relevamiento.
    if filtros.relevamiento_id:
        conv_ids = sorted({r["convocatoria_id"] for r in rel_rows})
    segmento_ids = tuple(sorted({seg for pk, seg in conv_rows if pk in set(conv_ids)} & set(visibles)))
    if filtros.segmento_id and not filtros.convocatoria_id and not filtros.relevamiento_id:
        # Un segmento sin convocatorias todavía sigue estando en el alcance (cupo, tabla vacía).
        segmento_ids = tuple(s for s in visibles if s == filtros.segmento_id)
    elif not filtros.segmento_id and not filtros.convocatoria_id and not filtros.relevamiento_id:
        segmento_ids = visibles
    return Alcance(
        segmento_ids=segmento_ids,
        convocatoria_ids=tuple(conv_ids),
        relevamientos=rel_rows,
        regional=regional,
        huella=huella,
    )


def _formularios(alcance, desde=None, hasta=None):
    """Queryset base de formularios del recorte: un IN plano de relevamientos."""
    ids = alcance.relevamiento_ids
    if not ids:
        return Formulario.objects.none()
    qs = Formulario.objects.filter(relevamiento_id__in=ids)
    if desde:
        qs = qs.filter(creado__gte=_aware_start(desde))
    if hasta:
        qs = qs.filter(creado__lt=_aware_start(hasta + timedelta(days=1)))
    return qs.order_by()  # sin el ORDER BY -creado del Meta.ordering: acá solo se agrega


# ---------------------------------------------------------------------------
# Bloques
# ---------------------------------------------------------------------------
def _serie_semanal(formularios, filtros):
    """Formularios por semana (lunes a domingo). Rellena las semanas vacías para que
    el gráfico no salte fechas (RN-7).

    Se agrupa en Python y no con ``TruncWeek``: sobre un ``DateTimeField`` con
    ``USE_TZ`` Django traduce el truncado a ``CONVERT_TZ`` en MySQL, y si el servidor
    no tiene cargadas las tablas de zona horaria devuelve NULL y Django corta con
    «Database returned an invalid datetime value» solo en producción. Traer las
    fechas del recorte (ya acotado por filtros) y contar acá no depende de nada.
    """
    por_semana = Counter()
    for creado in formularios.values_list("creado", flat=True).iterator(chunk_size=5000):
        if creado is not None:
            por_semana[_lunes(_fecha_local(creado))] += 1
    if filtros.con_ventana:
        inicio, fin = _lunes(filtros.desde), _lunes(filtros.hasta)
    elif por_semana:
        inicio, fin = min(por_semana), max(por_semana)
    else:
        return []
    serie = []
    lunes = inicio
    while lunes <= fin:
        serie.append(
            {
                "semana": lunes.isoformat(),
                "hasta": (lunes + timedelta(days=6)).isoformat(),
                "total": por_semana.get(lunes, 0),
            }
        )
        lunes += timedelta(days=7)
    return serie


def _con_choices(conteo, choices):
    """Lista ordenada según los choices del modelo, con todos los valores presentes (aunque valgan 0)."""
    return [{"clave": valor, "etiqueta": str(etiqueta), "total": conteo.get(valor, 0)} for valor, etiqueta in choices]


def _variacion(alcance, filtros, total_actual):
    """RN-8: contra el período inmediatamente anterior de la misma longitud."""
    if not filtros.con_ventana:
        return None
    longitud = (filtros.hasta - filtros.desde).days + 1
    anterior_hasta = filtros.desde - timedelta(days=1)
    anterior_desde = anterior_hasta - timedelta(days=longitud - 1)
    total_anterior = _formularios(alcance, anterior_desde, anterior_hasta).count()
    if not total_anterior:
        return None
    return round((total_actual - total_anterior) * 100 / total_anterior)


def _cupo(user, alcance):
    """RN-9: cupo del segmento contra aprobados históricos, sin ventana. El
    coordinador regional mide contra lo distribuido en sus subsegmentos, como
    ``reporte_cupos``. Devuelve ``{segmento_id: (cupo, ocupado)}``."""
    ids = list(alcance.segmento_ids)
    if not ids:
        return {}
    if alcance.regional:
        cupos = dict(
            subsegmentos_a_cargo(user)
            .filter(segmento_id__in=ids)
            .values("segmento_id")
            .annotate(total=Sum("cupo_maximo"))
            .order_by()
            .values_list("segmento_id", "total")
        )
    else:
        cupos = dict(Segmento.objects.filter(pk__in=ids).order_by().values_list("pk", "cupo_maximo"))
    # Todas las convocatorias visibles de esos segmentos, sin filtro de convocatoria ni de período: el cupo es del segmento.
    conv_ids = list(convocatorias_visibles(user).filter(segmento_id__in=ids).order_by().values_list("pk", flat=True))
    ocupados = {}
    if conv_ids:
        ocupados = dict(
            Formulario.objects.filter(relevamiento__convocatoria_id__in=conv_ids, estado=Formulario.Estado.APROBADO)
            .order_by()
            .values("relevamiento__convocatoria__segmento_id")
            .annotate(total=Count("pk"))
            .values_list("relevamiento__convocatoria__segmento_id", "total")
        )
    return {pk: (cupos.get(pk) or 0, ocupados.get(pk, 0)) for pk in ids}


def _estado_convocatoria(conv):
    if conv.activo:
        return "Activa"
    return "Cerrada por vencimiento" if conv.cerrada_automaticamente else "Cerrada"


def _convocatorias(alcance):
    """Las convocatorias del alcance con su segmento y subsegmento, en el orden de la
    tabla: una sola lectura que comparten los indicadores y :func:`_tabla_convocatorias`."""
    return list(
        Convocatoria.objects.filter(pk__in=alcance.convocatoria_ids)
        .select_related("segmento", "subsegmento")
        .order_by("-fecha_inicio", "nombre")
    )


def _pendientes(forms_por_conv, convocatorias):
    """Casos ``ENVIADO`` sin contar los de convocatorias informativas (análisis #1509):
    esos no se resuelven, así que no son cola de revisión."""
    informativas = {conv.pk for conv in convocatorias if not conv.ocupa_cupo}
    return sum(
        conteo.get(Formulario.Estado.ENVIADO, 0)
        for conv_id, conteo in forms_por_conv.items()
        if conv_id not in informativas
    )


#: Clave de la barra «Recibido» del gráfico de estados: no es un estado guardado.
ESTADO_RECIBIDO = "RECIBIDO"
#: Cómo se nombra un ``ENVIADO`` de una convocatoria informativa.
ETIQUETA_RECIBIDO = "Recibido"


def _estados_del_grafico(por_estado, forms_por_conv, convocatorias):
    """Estados del gráfico y la exportación. Los ``ENVIADO`` de convocatorias informativas
    se rotulan «Recibido» (#1513, RF-8 del análisis #1509): salen de «Enviado» y van a su
    propia barra, así que el total no cambia y coincide con el indicador de formularios."""
    informativas = {conv.pk for conv in convocatorias if not conv.ocupa_cupo}
    recibidos = sum(
        conteo.get(Formulario.Estado.ENVIADO, 0)
        for conv_id, conteo in forms_por_conv.items()
        if conv_id in informativas
    )
    conteo = Counter(por_estado)
    conteo[Formulario.Estado.ENVIADO] -= recibidos
    conteo[ESTADO_RECIBIDO] = recibidos
    choices = []
    for valor, etiqueta in Formulario.Estado.choices:
        choices.append((valor, etiqueta))
        if valor == Formulario.Estado.ENVIADO:
            choices.append((ESTADO_RECIBIDO, ETIQUETA_RECIBIDO))
    return _con_choices(conteo, choices)


def _tabla_convocatorias(alcance, forms_por_conv, cupos, convocatorias):
    rels_por_conv = defaultdict(Counter)
    for r in alcance.relevamientos:
        rels_por_conv[r["convocatoria_id"]][r["estado"]] += 1
    filas = []
    for conv in convocatorias:
        rels = rels_por_conv.get(conv.pk, Counter())
        forms = forms_por_conv.get(conv.pk, Counter())
        recibidos = sum(forms.values())
        aprobados = forms.get(Formulario.Estado.APROBADO, 0)
        rechazados = forms.get(Formulario.Estado.RECHAZADO, 0)
        bajas = forms.get(Formulario.Estado.BAJA, 0)
        revisados = aprobados + rechazados + bajas
        cupo, ocupado = cupos.get(conv.segmento_id, (0, 0))
        filas.append(
            {
                "id": conv.pk,
                "nombre": conv.nombre,
                "segmento": getattr(conv.segmento, "nombre", ""),
                "subsegmento": getattr(conv.subsegmento, "nombre", "") if conv.subsegmento_id else "",
                "estado": _estado_convocatoria(conv),
                "activa": conv.activo,
                "fecha_inicio": _iso(conv.fecha_inicio),
                "fecha_fin": _iso(conv.fecha_fin),
                "relevamientos": sum(rels.values()),
                "en_curso": sum(rels.get(e, 0) for e in RELEVAMIENTOS_EN_CURSO),
                "recibidos": recibidos,
                "aprobados": aprobados,
                "rechazados": rechazados,
                "bajas": bajas,
                # Análisis #1509: los casos de una informativa no se resuelven.
                "pendientes": forms.get(Formulario.Estado.ENVIADO, 0) if conv.ocupa_cupo else 0,
                "ocupa_cupo": conv.ocupa_cupo,
                "revisado_pct": _pct(revisados, recibidos),
                "cupo_segmento": cupo,
                "cupo_ocupado": ocupado,
            }
        )
    return filas


def _siis_ok(formularios):
    """Formularios cuya **última** validación SIIS es OK. Un anti-join sobre
    ValidacionSIS (no hay otra validación posterior del mismo formulario) en vez de
    una subconsulta correlacionada por cada formulario del recorte."""
    posterior = ValidacionSIS.objects.filter(formulario_id=OuterRef("formulario_id")).filter(
        Q(creado__gt=OuterRef("creado")) | Q(creado=OuterRef("creado"), pk__gt=OuterRef("pk"))
    )
    return (
        ValidacionSIS.objects.filter(formulario__in=formularios.values("pk"), estado=ValidacionSIS.Estado.OK)
        .annotate(hay_posterior=Exists(posterior))
        .filter(hay_posterior=False)
        .count()
    )


def _embudo(formularios, total, aprobados, rechazados, lista_espera, identidad, con_siis=True):
    """Etapas ordenadas del circuito; «Beneficiarios» no se repite porque es el mismo
    número que «Aprobados» (inconsistencia 2 del análisis). Con ``con_siis=False``
    —el programa mirado no valida con SIIS— la etapa de SIIS no existe."""
    etapas = [
        ("Formularios recibidos", total),
        ("Identidad validada", identidad),
        ("Aprobados", aprobados),
    ]
    if con_siis:
        etapas.append(("Validación SIIS OK", _siis_ok(formularios) if total else 0))
    etapas += [("En lista de espera", lista_espera), ("Rechazados", rechazados)]
    return [{"etapa": etapa, "total": cantidad, "pct": _pct(cantidad, total)} for etapa, cantidad in etapas]


def _territoriales(alcance, forms_por_rel):
    """RN-12: solo canal territorial; un público no tiene territorial. Se deriva del
    agrupado por relevamiento: una sola consulta extra, la de los nombres."""
    por_terr = defaultdict(lambda: {"formularios": 0, "aprobados": 0, "relevamientos": 0})
    for r in alcance.relevamientos:
        if r["tipo"] != Relevamiento.Tipo.TERRITORIAL or not r["territorial_id"]:
            continue
        acumulado = por_terr[r["territorial_id"]]
        acumulado["relevamientos"] += 1
        conteo = forms_por_rel.get(r["id"], Counter())
        acumulado["formularios"] += sum(conteo.values())
        acumulado["aprobados"] += conteo.get(Formulario.Estado.APROBADO, 0)
    if not por_terr:
        return []
    nombres = {
        u.pk: (u.get_full_name().strip() or u.username)
        for u in User.objects.filter(pk__in=list(por_terr)).only("first_name", "last_name", "username")
    }
    resultado = [{"nombre": nombres.get(pk, f"Usuario {pk}"), **v} for pk, v in por_terr.items()]
    resultado.sort(key=lambda fila: (-fila["formularios"], fila["nombre"]))
    return resultado[:TOP_TERRITORIALES]


def _localidades(formularios, total):
    filas = formularios.values("ciudadano__localidad__nombre").annotate(total=Count("pk"))
    detalle = [
        {
            "localidad": fila["ciudadano__localidad__nombre"] or SIN_LOCALIDAD,
            "total": fila["total"],
            "pct": _pct(fila["total"], total),
        }
        for fila in filas
    ]
    detalle.sort(key=lambda fila: (-fila["total"], fila["localidad"]))
    top = detalle[:TOP_LOCALIDADES]
    resto = sum(fila["total"] for fila in detalle[TOP_LOCALIDADES:])
    if resto:
        top = top + [{"localidad": OTRAS_LOCALIDADES, "total": resto, "pct": _pct(resto, total)}]
    return {"top": top, "detalle": detalle}


def _texto_alcance(filtros, alcance):
    """Enunciado legible del recorte: encabeza la pantalla y las exportaciones (RN-16)."""
    if filtros.con_ventana:
        periodo = f"Del {filtros.desde:%d/%m/%Y} al {filtros.hasta:%d/%m/%Y}"
    else:
        periodo = "Todo el período"
    segmento = "Todos los segmentos"
    if filtros.segmento_id:
        nombre = Segmento.objects.filter(pk=filtros.segmento_id).values_list("nombre", flat=True).first()
        segmento = (
            f"Segmento {nombre}" if nombre and filtros.segmento_id in alcance.segmento_ids else "Segmento sin acceso"
        )
    convocatoria = "Todas las convocatorias"
    if filtros.convocatoria_id:
        nombre = Convocatoria.objects.filter(pk=filtros.convocatoria_id).values_list("nombre", flat=True).first()
        convocatoria = (
            nombre if nombre and filtros.convocatoria_id in alcance.convocatoria_ids else "Convocatoria sin acceso"
        )
    relevamiento = "Todos los relevamientos"
    if filtros.relevamiento_id:
        nombre = Relevamiento.objects.filter(pk=filtros.relevamiento_id).values_list("nombre", flat=True).first()
        relevamiento = (
            nombre if nombre and filtros.relevamiento_id in alcance.relevamiento_ids else "Relevamiento sin acceso"
        )
    canal = "Ambos canales"
    if filtros.canal:
        canal = "Link público" if filtros.canal == Relevamiento.Tipo.PUBLICO else "Territorial"
    return " · ".join((periodo, segmento, convocatoria, relevamiento, canal))


# ---------------------------------------------------------------------------
# Entrada principal
# ---------------------------------------------------------------------------
def metricas(user, programa, filtros, alcance=None):
    """Todos los bloques del tablero para un programa, un usuario y un recorte.

    Los totales cierran entre sí por construcción: la serie semanal, los estados,
    los canales, la tabla de convocatorias y los territoriales salen del mismo
    agrupado (relevamiento, estado) del mismo queryset de formularios (CA-3).
    """
    alcance = alcance or resolver_alcance(user, programa, filtros)
    formularios = _formularios(alcance, filtros.desde, filtros.hasta)
    rel_info = {r["id"]: r for r in alcance.relevamientos}

    # Una sola consulta agrupada alimenta estados, canales, convocatorias, territoriales
    # y la identidad validada: el conteo condicional viaja en el mismo agrupado en vez
    # de recorrer el recorte entero otra vez.
    forms_por_rel = defaultdict(Counter)
    identidad = 0
    con_identidad = Q(validado_renaper=True) | Q(identidad_forzada=True)
    for fila in formularios.values("relevamiento_id", "estado").annotate(
        total=Count("pk"), identidad=Count("pk", filter=con_identidad)
    ):
        forms_por_rel[fila["relevamiento_id"]][fila["estado"]] += fila["total"]
        identidad += fila["identidad"]
    por_estado, por_canal, forms_por_conv = Counter(), Counter(), defaultdict(Counter)
    for rel_id, conteo in forms_por_rel.items():
        info = rel_info.get(rel_id) or {}
        for estado, n in conteo.items():
            por_estado[estado] += n
            por_canal[info.get("tipo")] += n
            forms_por_conv[info.get("convocatoria_id")][estado] += n
    total = sum(por_estado.values())
    aprobados = por_estado.get(Formulario.Estado.APROBADO, 0)
    rechazados = por_estado.get(Formulario.Estado.RECHAZADO, 0)

    lista_espera = 0
    if total:
        lista_espera = ListaEspera.objects.filter(formulario__in=formularios.values("pk"), promovido=False).count()

    rel_por_estado = Counter(r["estado"] for r in alcance.relevamientos)
    cupos = _cupo(user, alcance)
    convocatorias = _convocatorias(alcance)

    indicadores = Indicadores(
        convocatorias_total=len(convocatorias),
        convocatorias_activas=sum(1 for c in convocatorias if c.activo),
        convocatorias_cerradas_vencimiento=sum(1 for c in convocatorias if not c.activo and c.cerrada_automaticamente),
        relevamientos_total=len(alcance.relevamientos),
        relevamientos_en_curso=sum(rel_por_estado.get(e, 0) for e in RELEVAMIENTOS_EN_CURSO),
        relevamientos_publicos=sum(1 for r in alcance.relevamientos if r["tipo"] == Relevamiento.Tipo.PUBLICO),
        formularios_recibidos=total,
        variacion_periodo_anterior=_variacion(alcance, filtros, total),
        aprobados=aprobados,
        tasa_aprobacion=_pct(aprobados, total),
        pendientes=_pendientes(forms_por_conv, convocatorias),
        cupo_total=sum(cupo for cupo, _ in cupos.values()),
        cupo_ocupado=sum(ocupado for _, ocupado in cupos.values()),
        lista_espera=lista_espera,
    )

    return Datos(
        programa_id=programa.pk,
        programa_nombre=programa.nombre,
        filtros=json.loads(filtros.clave()),
        alcance=_texto_alcance(filtros, alcance),
        calculado_en=timezone.localtime().isoformat(timespec="seconds"),
        indicadores=indicadores,
        serie_semanal=_serie_semanal(formularios, filtros) if total else [],
        estados=_estados_del_grafico(por_estado, forms_por_conv, convocatorias),
        canales=_con_choices(por_canal, Relevamiento.Tipo.choices),
        convocatorias=_tabla_convocatorias(alcance, forms_por_conv, cupos, convocatorias),
        relevamientos_por_estado=_con_choices(rel_por_estado, Relevamiento.Estado.choices),
        embudo=_embudo(
            formularios,
            total,
            aprobados,
            rechazados,
            lista_espera,
            identidad,
            con_siis=getattr(programa, "valida_siis", True),
        ),
        territoriales=_territoriales(alcance, forms_por_rel),
        localidades=_localidades(formularios, total) if total else {"top": [], "detalle": []},
    )


# ---------------------------------------------------------------------------
# Caché (RN-17, RN-18)
# ---------------------------------------------------------------------------
def _cache_get(clave):
    """Redis puede fallar solo en producción (timeout, OOM, réplica de solo lectura):
    el tablero se calcula igual, sin caché, y queda un aviso en el log."""
    try:
        return cache.get(clave)
    except Exception:  # noqa: BLE001 — degradar a sin caché, nunca romper el tablero
        logger.warning("dashboard becas: la caché no respondió al leer %s; se calcula sin caché", clave, exc_info=True)
        return None


def _cache_set(clave, valor):
    try:
        cache.set(clave, valor, CACHE_TIMEOUT)
    except Exception:  # noqa: BLE001
        logger.warning("dashboard becas: la caché no aceptó la escritura de %s", clave, exc_info=True)


def _cache_delete(clave):
    try:
        cache.delete(clave)
    except Exception:  # noqa: BLE001
        logger.warning("dashboard becas: la caché no aceptó borrar %s", clave, exc_info=True)


def _huella(segmentos, subsegmentos, publicos):
    """La huella del alcance, en un solo lugar: ``resolver_alcance`` y
    :func:`_huella_alcance` **tienen** que producir el mismo texto o dos usuarios con
    alcances distintos comparten la entrada de caché."""
    return f"s{list(segmentos)}|ss{list(subsegmentos)}|p{int(bool(publicos))}"


def _huella_alcance(user, programa):
    """Lo que hace distinto el alcance de dos usuarios: sus segmentos visibles, para
    el regional sus subsegmentos a cargo, y RN-P13 (SEC-22: sin la capacidad el recorte
    no tiene los casos del link público, y el dashboard se cachea por clave)."""
    segmentos = list(segmentos_visibles(user).filter(programa=programa).order_by("pk").values_list("pk", flat=True))
    subsegmentos = []
    if es_coordinador_regional_becas(user):
        subsegmentos = list(subsegmentos_a_cargo(user).order_by("pk").values_list("pk", flat=True))
    return _huella(segmentos, subsegmentos, puede_relevamiento_publico(user, programa=programa_becas(user)))


def _clave(programa, filtros, huella, sufijo=""):
    # sha256 y no sha1: no es criptografía (es una clave de caché), pero Bandit B324 marca sha1 igual.
    resumen = hashlib.sha256(f"{filtros.clave()}|{huella}|{sufijo}".encode("utf-8")).hexdigest()[:40]
    return f"{CACHE_PREFIX}:{programa.pk}:{resumen}"


def clave_cache(user, programa, filtros, alcance=None):
    huella = alcance.huella if alcance is not None else _huella_alcance(user, programa)
    return _clave(programa, filtros, huella)


def recalculo_permitido(programa, filtros, huella):
    """¿Se puede atender un ``?recalcular=1`` para este recorte? (G1b-12)

    ``recalcular`` borra la entrada y recalcula todo el tablero: con 20.000 casos eso
    es más de un segundo de SQL, y el botón «Actualizar» no tiene freno —ni contra el
    doble clic ni contra varias personas mirando el mismo programa—. Se permite **uno
    cada** :data:`RECALCULO_MINIMO` **segundos por recorte**; el resto se sirve de la
    caché, que por RN-17 nunca tiene más de 5 minutos.

    ``cache.add`` es atómico en Redis y en LocMem: devuelve ``True`` solo para el
    primero. Si la caché no responde se recalcula, que es lo que pasaba antes.
    """
    try:
        return bool(cache.add(_clave(programa, filtros, huella, sufijo="freno"), 1, RECALCULO_MINIMO))
    except Exception:  # noqa: BLE001 — degradar al comportamiento anterior, nunca romper el tablero
        logger.warning("dashboard becas: la caché no respondió al frenar el recálculo", exc_info=True)
        return True


def metricas_cacheadas(user, programa, filtros, recalcular=False, alcance=None):
    """``(datos, desde_cache)``. Con ``recalcular`` borra la entrada y recomputa."""
    alcance = alcance or resolver_alcance(user, programa, filtros)
    clave = clave_cache(user, programa, filtros, alcance)
    if recalcular:
        _cache_delete(clave)
    else:
        datos = _cache_get(clave)
        if datos is not None:
            return datos, True
    datos = metricas(user, programa, filtros, alcance)
    _cache_set(clave, datos)
    return datos, False


# ---------------------------------------------------------------------------
# Respuestas de los formularios (RN-13 a RN-15)
# ---------------------------------------------------------------------------
def _origen_requisito(requisito):
    if requisito.subsegmento_id:
        return f"Requisito del subsegmento {getattr(requisito.subsegmento, 'nombre', '')}".strip()
    if requisito.segmento_id:
        return f"Requisito del segmento {getattr(requisito.segmento, 'nombre', '')}".strip()
    return "Requisito del programa"


def preguntas_graficables(user, programa):
    """Catálogo de preguntas de opciones cerradas del programa (RN-13): generales
    activas y requisitos del programa, de sus segmentos y subsegmentos en alcance.
    El sistema no tiene tipo sí/no: es un selector de dos opciones.

    Solo entran las preguntas de origen *pregunta*: desde el Cambio 58 el
    catálogo también tiene campos vinculados al legajo y al apoderado (Sexo,
    por ejemplo), que son selectores pero cuya respuesta va a la ficha de la
    persona y no a las respuestas del caso. Graficarlos daría series vacías.
    """
    selectores = TipoCampo.selectores()
    segmentos = segmentos_visibles(user).filter(programa=programa)
    subsegmentos = subsegmentos_visibles(user).filter(segmento__in=segmentos)
    preguntas = [
        Pregunta(
            clave=f"global:{p.pk}",
            texto=p.texto,
            tipo=p.get_tipo_display(),
            origen="Pregunta general",
            opciones=_opciones_texto(p.opciones),
            multiple=p.tipo == TipoCampo.SELECTOR_MULTIPLE,
        )
        for p in PreguntaGlobal.objects.filter(
            activo=True, tipo__in=selectores, origen=OrigenRequisito.PREGUNTA
        ).order_by("orden", "id")
    ]
    requisitos = (
        RequisitoNativo.objects.filter(tipo__in=selectores)
        .filter(
            Q(programa=programa) | Q(segmento__in=segmentos, subsegmento__isnull=True) | Q(subsegmento__in=subsegmentos)
        )
        .select_related("segmento", "subsegmento")
        .order_by("programa_id", "segmento_id", "subsegmento_id", "orden", "id")
    )
    preguntas.extend(
        Pregunta(
            clave=f"requisito:{r.pk}",
            texto=r.texto,
            tipo=r.get_tipo_display(),
            origen=_origen_requisito(r),
            opciones=_opciones_texto(r.opciones),
            multiple=r.tipo == TipoCampo.SELECTOR_MULTIPLE,
        )
        for r in requisitos
    )
    propias, por_fila = _preguntas_propias(user, programa)
    preguntas.extend(propias)
    # RN-L13 (#1498): la pregunta del catálogo que algún formulario hace dentro de un loop
    # sigue contando casos (las respuestas de afuera del loop) y avisa; las filas tienen
    # su propio gráfico.
    loops_de_general = defaultdict(list)
    for pregunta in por_fila:
        general = _CLAVE_GENERAL.get(pregunta.campo[:3])
        if general:
            loops_de_general[f"{general}:{pregunta.campo[3:]}"].append(pregunta.origen)
    for i, pregunta in enumerate(preguntas):
        if pregunta.clave in loops_de_general:
            preguntas[i] = replace(
                pregunta,
                aviso="También se pregunta por fila en un grupo repetible: este gráfico cuenta casos y las "
                "filas tienen su propio gráfico.",
            )
    preguntas.extend(por_fila)
    return preguntas


#: El prefijo de la clave de un ítem del diseño → el de su pregunta general del dashboard.
_CLAVE_GENERAL = {"pg-": "global", "rn-": "requisito"}


def _planos_del_diseno(items):
    """``[{clave, tipo, padre, condicion}]`` en orden de pantalla, desde las filas
    planas de ``ItemDiseno``: es lo que come el motor de condiciones.

    Mismo contrato que :func:`programas.services.respuestas.planos_de`, que arma lo
    mismo desde la **foto** de un caso. Acá la fuente es el diseño vigente porque el
    catálogo del dashboard no mira caso por caso.
    """
    hijos = defaultdict(list)
    for item in items:
        if item.padre_id:
            hijos[item.padre_id].append(item)

    def orden(item):
        return (item.orden, item.pk)

    planos = []
    for grupo in sorted((i for i in items if i.tipo == ItemDiseno.Tipo.GRUPO), key=orden):
        plano = {"clave": grupo.clave, "tipo": "grupo", "padre": None, "condicion": grupo.condicion}
        if grupo.es_repetible:
            plano["repetible"] = True
        planos.append(plano)
        for hijo in sorted(hijos[grupo.pk], key=orden):
            tipo = "texto" if hijo.tipo == ItemDiseno.Tipo.TEXTO else "campo"
            planos.append({"clave": hijo.clave, "tipo": tipo, "padre": grupo.clave, "condicion": hijo.condicion})
    return planos


def _fuentes_de(condicion):
    """Las claves que lee una condición (``{modo, reglas: [{fuente, op, valor}]}``)."""
    reglas = (condicion or {}).get("reglas")
    if not isinstance(reglas, list):
        return []
    return [r["fuente"] for r in reglas if isinstance(r, dict) and isinstance(r.get("fuente"), str) and r["fuente"]]


def _claves_que_condicionan(plan, clave):
    """Cierre transitivo de las claves de las que depende que ``clave`` se vea.

    Son las fuentes de su propia condición y las del grupo que la contiene, más —
    recursivamente— las de los ítems que esas fuentes necesitan: una fuente oculta
    cuenta como vacía, así que su visibilidad también entra en la cuenta. Devuelve
    las claves en el orden del plan, sin la propia.
    """
    por_clave = {p["clave"]: p for p in plan}
    pendientes, vistas, necesarias = [clave], set(), set()
    while pendientes:
        actual = pendientes.pop()
        if actual in vistas:
            continue
        vistas.add(actual)
        item = por_clave.get(actual)
        if item is None:
            continue
        if item.get("padre"):
            pendientes.append(item["padre"])
        for fuente in _fuentes_de(item.get("condicion")):
            necesarias.add(fuente)
            pendientes.append(fuente)
    necesarias.discard(clave)
    return tuple(p["clave"] for p in plan if p["clave"] in necesarias)


def _preguntas_propias(user, programa):
    """Campos propios del constructor (``cp-…``) de opciones cerradas, de los diseños
    de las convocatorias en alcance (G2-01), y las preguntas **por fila** de sus grupos
    repetibles (RN-L13, #1498). Devuelve ``(propias, por_fila)``.

    No están en el catálogo (`PreguntaGlobal` / `RequisitoNativo`): viven en el
    diseño de **una** convocatoria y su respuesta no tiene lugar en ``data``, solo en
    ``Formulario.respuestas``. Por eso el dashboard los ignoraba enteros desde el
    Cambio 58 y una convocatoria con preguntas propias no tenía ninguna graficable.

    La clave (``cp-`` + hex de ``uuid4``) es única en todo el repo, así que dos
    convocatorias con la misma pregunta son dos entradas distintas; el origen lleva el
    nombre de la convocatoria para poder distinguirlas en el selector.

    Un selector dentro de un loop (propio o del catálogo) no entra como pregunta de casos:
    sale como ``fila:<convocatoria>:<clave>``, con el plan del diseño para que cada fila
    respete sus condiciones, y se cuenta fila por fila (:func:`_distribuciones_por_fila`).
    """
    convocatorias = convocatorias_visibles(user).filter(segmento__programa=programa)
    items = list(
        ItemDiseno.objects.filter(diseno__convocatoria__in=convocatorias)
        .select_related("diseno__convocatoria", "pregunta", "requisito")
        .order_by("diseno_id", "orden", "id")
    )
    por_diseno = defaultdict(list)
    for item in items:
        por_diseno[item.diseno_id].append(item)

    selectores = set(TipoCampo.selectores())
    preguntas, por_fila = [], []
    for del_diseno in por_diseno.values():
        con_condicion = {i.pk for i in del_diseno if i.condicion}
        loops = {i.pk: i for i in del_diseno if i.tipo == ItemDiseno.Tipo.GRUPO and i.es_repetible}
        planos = None
        for item in del_diseno:
            if item.tipo != ItemDiseno.Tipo.CAMPO:
                continue
            loop = loops.get(item.padre_id)
            if loop is not None:
                pregunta = _pregunta_por_fila(item, loop, selectores)
                if pregunta is None:
                    continue
                # Sin condición en el loop ni en sus campos, el motor no oculta nada
                # de la fila: la cuenta directa ya es la correcta y no hace falta
                # correrlo caso por caso (era el 75 % del tiempo de la pregunta). El
                # loop es siempre raíz, así que no hay ancestros que mirar.
                condicionado = loop.pk in con_condicion or any(
                    i.padre_id == loop.pk and i.pk in con_condicion for i in del_diseno
                )
                if condicionado and planos is None:
                    planos = tuple(_planos_del_diseno(del_diseno))
                por_fila.append(replace(pregunta, plan=planos) if condicionado else pregunta)
                continue
            propio = item.propio if isinstance(item.propio, dict) else None
            if propio is None or not _CLAVE_PROPIA.match(item.clave):
                continue
            if propio.get("tipo") not in selectores:
                continue
            # Oculto solo puede estar si algo lo condiciona: su propia regla o la del
            # grupo que lo contiene (un hijo de un grupo oculto está oculto).
            condicionado = item.pk in con_condicion or item.padre_id in con_condicion
            if condicionado and planos is None:
                planos = tuple(_planos_del_diseno(del_diseno))
            preguntas.append(
                Pregunta(
                    clave=item.clave,
                    texto=item.titulo,
                    tipo=TipoCampo(propio["tipo"]).label,
                    origen=f"Campo propio · {item.diseno.convocatoria.nombre}",
                    opciones=_opciones_texto(propio.get("opciones")),
                    multiple=propio["tipo"] == TipoCampo.SELECTOR_MULTIPLE,
                    plan=planos if condicionado else (),
                )
            )
    return preguntas, por_fila


def _pregunta_por_fila(item, loop, selectores):
    """La :class:`Pregunta` por fila de un selector dentro de un loop, o ``None``."""
    propio = item.propio if isinstance(item.propio, dict) else None
    objeto = item.pregunta or item.requisito
    if propio is not None:
        tipo, opciones = propio.get("tipo"), propio.get("opciones")
    elif objeto is not None:
        tipo, opciones = objeto.tipo, objeto.opciones
    else:
        return None
    if tipo not in selectores:
        return None
    convocatoria = item.diseno.convocatoria
    return Pregunta(
        clave=f"fila:{convocatoria.pk}:{item.clave}",
        texto=item.titulo,
        tipo=TipoCampo(tipo).label,
        origen=f"Por fila en «{loop.titulo}» · {convocatoria.nombre}",
        opciones=_opciones_texto(opciones),
        multiple=tipo == TipoCampo.SELECTOR_MULTIPLE,
        loop=loop.clave,
        convocatoria_id=convocatoria.pk,
        campo=item.clave,
    )


def _como_dict(valor):
    """Un JSON que debería ser dict pero puede venir como string (doble codificado) o
    con otra forma en filas viejas: nunca hay que romper por eso."""
    if isinstance(valor, (str, bytes)):
        try:
            valor = json.loads(valor)
        except (TypeError, ValueError):
            return {}
    return valor if isinstance(valor, dict) else {}


def _opciones_texto(opciones):
    """Las opciones de una pregunta como lista de strings, sea cual sea la forma
    guardada: lista de strings (la actual), string JSON o con saltos de línea,
    dict, o lista de objetos ``{valor, etiqueta}`` de versiones anteriores."""
    if isinstance(opciones, (str, bytes)):
        try:
            opciones = json.loads(opciones)
        except (TypeError, ValueError):
            opciones = [linea.strip() for linea in str(opciones).splitlines() if linea.strip()]
    if isinstance(opciones, dict):
        opciones = list(opciones.values())
    if not isinstance(opciones, (list, tuple)):
        return []
    salida = []
    for opcion in opciones:
        if isinstance(opcion, dict):
            opcion = next((opcion[k] for k in ("etiqueta", "label", "texto", "valor", "value") if opcion.get(k)), "")
        texto = str(opcion).strip()
        if texto and texto not in salida:
            salida.append(texto)
    return salida


def _valores_de(valor):
    """Normaliza el valor de una respuesta ya extraído del JSON: lista de strings,
    vacía si no respondió. Tolera ``{valor, etiqueta}``, listas con objetos y
    escalares de cualquier tipo."""
    valores = valor if isinstance(valor, (list, tuple)) else [valor]
    salida = []
    for v in valores:
        if isinstance(v, dict):
            v = next((v[k] for k in ("valor", "value", "etiqueta", "label") if v.get(k)), "")
        if v in (None, "", [], {}):
            continue
        salida.append(str(v))
    return salida


def _ambito_y_pk(clave):
    ambito, _, pk = clave.partition(":")
    return ("globales" if ambito == "global" else "requisitos"), str(pk)


def respuesta_de(documento, clave):
    """**Única** lectura de la respuesta de un formulario a una pregunta a partir del
    documento completo. La pasada masiva usa :func:`_expresion_respuesta`, que extrae
    la misma clave en SQL; las dos deben coincidir.

    Dos espacios de claves conviven (G2-01): una del catálogo (``global:<pk>`` /
    ``requisito:<pk>``) se lee de ``Formulario.data``, bajo ``globales`` o
    ``requisitos``; un campo propio del constructor (``cp-…``) no tiene lugar ahí y se
    lee de ``Formulario.respuestas``, donde la clave está en la raíz.
    """
    if _CLAVE_PROPIA.match(clave):
        return _valores_de(_como_dict(documento).get(clave))
    bolsa, pk = _ambito_y_pk(clave)
    return _valores_de(_como_dict(_como_dict(documento).get(bolsa)).get(pk))


class _ValorJson(Func):
    """``JSON_EXTRACT(data, '$."globales"."13"')``: existe con ese nombre en MySQL y en
    SQLite. No se usa ``KeyTransform`` porque Django interpreta una clave numérica
    como índice de arreglo (``$."globales"[13]``) y devolvería NULL; entre comillas
    es un miembro del objeto. ``output_field=JSONField`` hace que Django decodifique
    el valor (MySQL devuelve JSON textual; SQLite, el escalar o el JSON del arreglo)."""

    function = "JSON_EXTRACT"
    arity = 2
    output_field = JSONField()


def _expresion_respuesta(clave):
    """La respuesta a ``clave`` como expresión SQL: el motor devuelve solo ese valor en
    vez del documento entero.

    - Catálogo (``global:<pk>`` / ``requisito:<pk>``): ``data -> globales|requisitos -> <pk>``.
    - Clave del constructor (``cp-…``, ``pg-<pk>``, ``rn-<pk>``): ``respuestas -> <clave>``,
      en la raíz del documento.

    La ruta va siempre **entre comillas**: ``KeyTransform`` trata una clave numérica
    como índice de arreglo y en MariaDB devolvería NULL (§0.2 de la auditoría). La ruta
    viaja como parámetro (``Value``), no concatenada al SQL, y la clave está validada
    contra un patrón antes de llegar acá.
    """
    if _CLAVE_PROPIA.match(clave) or _CLAVE_DISENO.match(clave):
        return _ValorJson(F("respuestas"), Value(f'$."{clave}"'))
    bolsa, pk = _ambito_y_pk(clave)
    return _ValorJson(F("data"), Value(f'$."{bolsa}"."{int(pk)}"'))


def _armar_distribucion(pregunta, conteo, base):
    orden_catalogo = {opcion: i for i, opcion in enumerate(pregunta.opciones)}
    etiquetas = list(pregunta.opciones) + [opcion for opcion in conteo if opcion not in orden_catalogo]
    opciones = [
        {"opcion": opcion, "total": conteo.get(opcion, 0), "pct": _pct(conteo.get(opcion, 0), base)}
        for opcion in etiquetas
    ]
    opciones.sort(
        key=lambda fila: (-fila["total"], orden_catalogo.get(fila["opcion"], len(orden_catalogo)), fila["opcion"])
    )
    return Distribucion(
        clave=pregunta.clave,
        texto=pregunta.texto,
        tipo=pregunta.tipo,
        origen=pregunta.origen,
        multiple=pregunta.multiple,
        base=base,
        opciones=opciones,
        aviso=pregunta.aviso,
    )


def distribuciones_respuestas(user, programa, filtros, claves=None, alcance=None, catalogo=None):
    """Distribución de una o varias preguntas, **agrupada en SQL** pregunta por pregunta.

    - La base de cada pregunta son los formularios que **tienen** esa pregunta
      respondida (RN-15); un formulario anterior al alta no cuenta como «sin respuesta».
    - En múltiple cada opción marcada suma una vez y los porcentajes pueden superar
      el 100 % (RN-14).
    - Una opción respondida que ya no está en el catálogo se lista igual, con el
      texto guardado (caso límite del análisis).

    La extracción se hace en SQL por clave del JSON y el motor agrupa por el valor
    extraído: por pregunta vuelve una fila por respuesta distinta (cada opción del
    selector, o cada combinación marcada en múltiple) con su cantidad, no un valor por
    formulario. Traer y decodificar en Python 20.000 valores por pregunta costaba diez
    veces más que la consulta (banco MySQL, 25/09/2026). Una fila con ``data`` guardado
    como texto (doble codificado) no tiene claves para el motor y cuenta como sin
    respuesta: no rompe.

    ``claves=None`` calcula todas las del catálogo (exportación). Devuelve la lista en
    el orden del catálogo; las claves fuera del alcance se ignoran.
    """
    catalogo = list(catalogo) if catalogo is not None else preguntas_graficables(user, programa)
    if claves is not None:
        pedidas = set(claves)
        catalogo = [p for p in catalogo if p.clave in pedidas]
    if not catalogo:
        return []
    alcance = alcance or resolver_alcance(user, programa, filtros)
    formularios = _formularios(alcance, filtros.desde, filtros.hasta)

    por_fila = _distribuciones_por_fila([p for p in catalogo if p.loop], formularios)
    resultado = []
    for pregunta in catalogo:
        if pregunta.loop:
            resultado.append(por_fila[pregunta.clave])
            continue
        conteo, base = Counter(), 0
        # Una pregunta que una condición puede ocultar se agrupa **también** por las
        # claves de las que depende, así el motor sigue devolviendo una fila por
        # combinación distinta (no una por caso) y la condición se evalúa en Python
        # una vez por combinación. Evaluarla caso por caso obligaría a traer la foto
        # de los 20.000 casos y se pasa del read_timeout.
        fuentes = _claves_que_condicionan(pregunta.plan, pregunta.clave) if pregunta.plan else ()
        anotaciones = {f"fuente_{i}": _expresion_respuesta(clave) for i, clave in enumerate(fuentes)}
        grupos = (
            formularios.annotate(valor=_expresion_respuesta(pregunta.clave), **anotaciones)
            .values("valor", *anotaciones)
            .annotate(total=Count("pk"))
            .values_list("valor", *anotaciones, "total")
        )
        for fila in grupos:
            valor, total = fila[0], fila[-1]
            valores = _valores_de(valor)
            if not valores:
                continue
            if fuentes and _la_condicion_la_oculta(pregunta, fuentes, valor, fila[1:-1]):
                continue
            base += total
            for v in valores if pregunta.multiple else valores[:1]:
                conteo[v] += total
        resultado.append(_armar_distribucion(pregunta, conteo, base))
    return resultado


def _distribuciones_por_fila(preguntas, formularios):
    """RN-L13 (#1498): la distribución de cada selector dentro de un loop, **contando filas**.

    No hay forma portable de abrir las filas en SQL (``JSON_TABLE`` no existe en SQLite ni
    se comporta igual en MariaDB), así que se agrega en Python: de a ``LOTE_RESPUESTAS``
    casos de la convocatoria del loop, leyendo solo ``respuestas``. Cada fila respeta las
    condiciones del diseño (lo oculto en esa fila no es una respuesta) y la base son las
    filas que respondieron la pregunta.

    Las preguntas del **mismo loop** se cuentan en una sola pasada: una lectura y, si hace
    falta, una corrida del motor por caso, no una por pregunta. Devuelve ``{clave: distribución}``.
    """
    por_loop = defaultdict(list)
    for pregunta in preguntas:
        # Todas las preguntas de un loop comparten el plan: sale del mismo diseño y la
        # regla de si hace falta mira el loop entero (`_preguntas_propias`).
        por_loop[(pregunta.convocatoria_id, pregunta.loop)].append(pregunta)
    resultado = {}
    for (convocatoria_id, loop), del_loop in por_loop.items():
        plan = del_loop[0].plan
        campos = [p.campo for p in del_loop]
        conteos = [Counter() for _ in del_loop]
        bases = [0] * len(del_loop)
        pks = list(formularios.filter(relevamiento__convocatoria_id=convocatoria_id).values_list("pk", flat=True))
        for lote in _lotes(pks):
            for respuestas in Formulario.objects.filter(pk__in=lote).order_by().values_list("respuestas", flat=True):
                respuestas = _como_dict(respuestas)
                if not condiciones.filas_de(respuestas.get(loop)):
                    continue
                efectivas = condiciones.aplicar(list(plan), respuestas)[2] if plan else respuestas
                for fila in condiciones.filas_de(efectivas.get(loop)):
                    for i, (pregunta, campo) in enumerate(zip(del_loop, campos)):
                        valores = _valores_de(fila.get(campo))
                        if not valores:
                            continue
                        bases[i] += 1
                        for valor in valores if pregunta.multiple else valores[:1]:
                            conteos[i][valor] += 1
        for pregunta, conteo, base in zip(del_loop, conteos, bases):
            resultado[pregunta.clave] = replace(_armar_distribucion(pregunta, conteo, base), unidad="filas")
    return resultado


def _la_condicion_la_oculta(pregunta, fuentes, valor, valores_fuente):
    """¿El motor de condiciones esconde esta pregunta con estas respuestas? (RN-6)

    Se corre el motor completo sobre el plan del diseño con las respuestas de las
    claves que importan: las que están fuera del cierre no cambian si la pregunta se
    ve o no. Una respuesta a un campo que la persona nunca vio no es una respuesta y
    no entra en la distribución.
    """
    respuestas = {clave: v for clave, v in zip(fuentes, valores_fuente) if v not in (None, "", [], {})}
    respuestas[pregunta.clave] = valor
    _, ocultos, _ = condiciones.aplicar(list(pregunta.plan), respuestas)
    return pregunta.clave in ocultos


def distribucion_respuestas(user, programa, filtros, clave, alcance=None, catalogo=None):
    """Una sola pregunta. Levanta ``ValueError`` si no existe o está fuera del alcance."""
    resultado = distribuciones_respuestas(user, programa, filtros, claves=[clave], alcance=alcance, catalogo=catalogo)
    if not resultado:
        raise ValueError("La pregunta no existe o no está en el alcance del usuario.")
    return resultado[0]


def _clave_distribucion(programa, filtros, huella, clave):
    """La entrada de caché de **una** pregunta. La comparten el tablero (que pide una)
    y la exportación (que pide todas): escrita en un solo lugar para que no puedan
    divergir y dejar al export recalculando lo que la pantalla acaba de calcular."""
    return _clave(programa, filtros, huella, sufijo=f"resp:{clave}")


def distribucion_cacheada(user, programa, filtros, clave, recalcular=False, alcance=None, catalogo=None):
    """``(distribucion, desde_cache)`` con la misma política que las métricas: 5
    minutos por (programa, filtros, alcance, pregunta)."""
    alcance = alcance or resolver_alcance(user, programa, filtros)
    clave_c = _clave_distribucion(programa, filtros, alcance.huella, clave)
    if recalcular:
        _cache_delete(clave_c)
    else:
        valor = _cache_get(clave_c)
        if valor is not None:
            return valor, True
    valor = distribucion_respuestas(user, programa, filtros, clave, alcance=alcance, catalogo=catalogo)
    _cache_set(clave_c, valor)
    return valor, False


def distribuciones_cacheadas(user, programa, filtros, alcance=None, catalogo=None):
    """Todas las distribuciones del catálogo, reusando la caché por pregunta (G1b-11).

    La exportación pedía :func:`distribuciones_respuestas` sin caché: **una consulta
    con ``JSON_EXTRACT`` y ``GROUP BY`` por pregunta sobre todo el recorte**, cada vez,
    aunque el tablero acabara de calcular las mismas. Con 12 preguntas y 20.000 casos
    de filas anchas eso medía 12 consultas y 2,5 s de SQL en el banco ``mariadb:10.11``.

    Acá se leen primero las entradas que ya existen —las mismas que escribe
    :func:`distribucion_cacheada` desde la pantalla— y solo **las que faltan** van a la
    base, en una sola llamada. El resultado se devuelve en el orden del catálogo, igual
    que antes, y cada pregunta nueva queda cacheada para la pantalla.
    """
    catalogo = list(catalogo) if catalogo is not None else preguntas_graficables(user, programa)
    if not catalogo:
        return []
    alcance = alcance or resolver_alcance(user, programa, filtros)
    por_clave, faltantes = {}, []
    for pregunta in catalogo:
        valor = _cache_get(_clave_distribucion(programa, filtros, alcance.huella, pregunta.clave))
        if valor is None:
            faltantes.append(pregunta.clave)
        else:
            por_clave[pregunta.clave] = valor
    if faltantes:
        calculadas = distribuciones_respuestas(
            user, programa, filtros, claves=faltantes, alcance=alcance, catalogo=catalogo
        )
        for distribucion in calculadas:
            _cache_set(_clave_distribucion(programa, filtros, alcance.huella, distribucion.clave), distribucion)
            por_clave[distribucion.clave] = distribucion
    return [por_clave[p.clave] for p in catalogo if p.clave in por_clave]


# ---------------------------------------------------------------------------
# Exportación (RN-16): un Reporte por bloque
# ---------------------------------------------------------------------------
def _reporte_resumen(datos):
    i = datos.indicadores
    filas = (
        ("Programa", datos.programa_nombre),
        ("Alcance", datos.alcance),
        ("Calculado", datos.calculado_en),
        ("Convocatorias activas", i.convocatorias_activas),
        ("Convocatorias en el alcance", i.convocatorias_total),
        ("Convocatorias cerradas por vencimiento", i.convocatorias_cerradas_vencimiento),
        ("Relevamientos en curso", i.relevamientos_en_curso),
        ("Relevamientos en el alcance", i.relevamientos_total),
        ("Relevamientos con link público", i.relevamientos_publicos),
        ("Formularios recibidos", i.formularios_recibidos),
        (
            "Variación vs. período anterior (%)",
            i.variacion_periodo_anterior if i.variacion_periodo_anterior is not None else "—",
        ),
        ("Aprobados", i.aprobados),
        ("Tasa de aprobación (%)", i.tasa_aprobacion),
        ("Pendientes de revisión", i.pendientes),
        ("Cupo total", i.cupo_total),
        ("Cupo ocupado", i.cupo_ocupado),
        ("Lista de espera", i.lista_espera),
    )
    return Reporte(("Indicador", "Valor"), tuple(filas))


def bloques_exportacion(datos, distribuciones=()):
    """``{codigo: (nombre_hoja, Reporte)}``; el mismo diccionario sirve para las hojas
    del XLSX y para el CSV de un bloque."""
    estados = tuple(
        (fila["etiqueta"], fila["total"], _pct(fila["total"], datos.indicadores.formularios_recibidos))
        for fila in datos.estados
    )
    canales = tuple(
        (fila["etiqueta"], fila["total"], _pct(fila["total"], datos.indicadores.formularios_recibidos))
        for fila in datos.canales
    )
    bloques = {
        "resumen": ("Resumen", _reporte_resumen(datos)),
        "semanas": (
            "Semanas",
            Reporte(
                ("Semana desde", "Semana hasta", "Formularios"),
                tuple((f["semana"], f["hasta"], f["total"]) for f in datos.serie_semanal),
            ),
        ),
        "estados": ("Estados", Reporte(("Estado", "Formularios", "%"), estados)),
        "canales": ("Canales", Reporte(("Canal", "Formularios", "%"), canales)),
        "convocatorias": (
            "Convocatorias",
            Reporte(
                (
                    "Convocatoria",
                    "Segmento",
                    "Subsegmento",
                    "Estado",
                    "Tipo",
                    "Inicio",
                    "Fin",
                    "Relevamientos",
                    "En curso",
                    "Formularios",
                    "Aprobados",
                    "Rechazados",
                    "Bajas",
                    "Pendientes",
                    "% revisado",
                    "Cupo del segmento",
                    "Cupo ocupado",
                ),
                tuple(
                    (
                        c["nombre"],
                        c["segmento"],
                        c["subsegmento"],
                        c["estado"],
                        # Un tablero cacheado por la release anterior no trae la clave.
                        "Con beneficio" if c.get("ocupa_cupo", True) else "Informativa",
                        c["fecha_inicio"],
                        c["fecha_fin"],
                        c["relevamientos"],
                        c["en_curso"],
                        c["recibidos"],
                        c["aprobados"],
                        c["rechazados"],
                        c["bajas"],
                        c["pendientes"],
                        c["revisado_pct"],
                        c["cupo_segmento"],
                        c["cupo_ocupado"],
                    )
                    for c in datos.convocatorias
                ),
            ),
        ),
        "relevamientos": (
            "Relevamientos",
            Reporte(
                ("Estado", "Relevamientos"), tuple((f["etiqueta"], f["total"]) for f in datos.relevamientos_por_estado)
            ),
        ),
        "embudo": (
            "Embudo",
            Reporte(
                ("Etapa", "Cantidad", "% sobre recibidos"),
                tuple((f["etapa"], f["total"], f["pct"]) for f in datos.embudo),
            ),
        ),
        "territoriales": (
            "Territoriales",
            Reporte(
                ("Territorial", "Relevamientos", "Formularios", "Aprobados"),
                tuple((f["nombre"], f["relevamientos"], f["formularios"], f["aprobados"]) for f in datos.territoriales),
            ),
        ),
        "localidades": (
            "Localidades",
            Reporte(
                ("Localidad", "Formularios", "%"),
                tuple((f["localidad"], f["total"], f["pct"]) for f in datos.localidades["detalle"]),
            ),
        ),
    }
    if distribuciones:
        filas = tuple(
            (d.texto, d.origen, d.tipo, o["opcion"], o["total"], o["pct"], d.base)
            for d in distribuciones
            for o in d.opciones
        )
        # RN-L13 (#1498): una pregunta por fila cuenta filas; solo entonces la última columna
        # lo dice, así el archivo de un programa sin grupos repetibles no cambia.
        por_fila = any(getattr(d, "unidad", "formularios") == "filas" for d in distribuciones)
        base = "Base (formularios o filas con respuesta)" if por_fila else "Formularios con respuesta"
        bloques["respuestas"] = (
            "Respuestas",
            Reporte(("Pregunta", "Origen", "Tipo", "Opción", "Respuestas", "% de la base", base), filas),
        )
    return bloques


# ---------------------------------------------------------------------------
# Respuestas por persona (Cambio 65): un registro por caso, una columna por pregunta
# ---------------------------------------------------------------------------
COLUMNAS_FIJAS = (
    "ID relevamiento",
    "Relevamiento",
    "Canal",
    "Territorial",
    "ID caso",
    "N.º en el relevamiento",
    "Estado del caso",
    "Fecha de envío",
    "ID ciudadano",
    "DNI",
    "Apellido y nombre",
    "Fecha de nacimiento",
    "Identidad validada",
    "Celular",
    "Correo electrónico",
    "Apoderado",
    "GPS",
)


def _nombre_archivo(ruta):
    return str(ruta).rsplit("/", 1)[-1] if ruta else ""


def _texto_columna(campo, prefijo):
    return f"{campo.texto}".strip() or f"{prefijo} #{campo.pk}"


def _identificacion(f):
    """(dni, «Apellido, Nombre») desde el legajo si existe; si no, de los datos de
    identificación offline. ``f`` es la fila del caso (ver ``_COLUMNAS_CASO``)."""
    if f["ciudadano_id"]:
        return f["ciudadano__dni"], f"{f['ciudadano__apellido']}, {f['ciudadano__nombre']}".strip(", ")
    ident = f["datos_identificacion"] if isinstance(f["datos_identificacion"], dict) else {}
    return str(ident.get("dni") or ""), f"{ident.get('apellido') or ''}, {ident.get('nombre') or ''}".strip(", ")


def _fecha_nacimiento(f):
    """Fecha de nacimiento del titular del caso (no del apoderado) en dd/mm/aaaa: la del
    legajo si hay ciudadano (vacía si no la tiene); sin legajo, la de los datos de
    identificación offline. Mismo criterio que :func:`_identificacion`."""
    if f["ciudadano_id"]:
        fecha = f["ciudadano__fecha_nacimiento"]
    else:
        ident = f["datos_identificacion"] if isinstance(f["datos_identificacion"], dict) else {}
        fecha = ident.get("fecha_nacimiento")
    if not fecha:
        return ""
    return _texto_legible({"tipo": "DATE"}, fecha)


def _apoderado(f):
    if f["apoderado_ciudadano_id"]:
        return f"{f['apoderado_ciudadano__apellido']}, {f['apoderado_ciudadano__nombre']} ({f['apoderado_ciudadano__dni']})"
    if f["apoderado_dni"] or f["apoderado_apellido"] or f["apoderado_nombre"]:
        return f"{f['apoderado_apellido']}, {f['apoderado_nombre']} ({f['apoderado_dni']})".strip(", ")
    return ""


def _relevamientos_de(convocatoria, *, incluir_publicos=True):
    """``{id: (id, nombre, canal, territorial)}``: las columnas fijas del relevamiento se
    resuelven una vez por relevamiento y no por cada caso.

    Sin ``incluir_publicos`` los de link público no entran, y como el export recorre los
    casos **por estos ids**, sus casos tampoco (RN-P13, SEC-22).
    """
    base = Relevamiento.objects.filter(convocatoria=convocatoria)
    if not incluir_publicos:
        base = base.exclude(tipo=Relevamiento.Tipo.PUBLICO)
    columnas = base.order_by().values_list(
        "pk",
        "nombre",
        "tipo",
        "territorial_id",
        "territorial__first_name",
        "territorial__last_name",
        "territorial__username",
    )
    filas = {}
    for pk, nombre, tipo, territorial_id, first_name, last_name, username in columnas:
        territorial = (f"{first_name} {last_name}".strip() or username) if territorial_id else ""
        canal = "Link público" if tipo == Relevamiento.Tipo.PUBLICO else "Territorial"
        filas[pk] = (pk, nombre, canal, territorial)
    return filas


# Lo único del caso que lee la planilla. Se pide con ``values`` y no como instancias:
# con 20.000 casos, armar el modelo con sus tres relaciones —y convertir nueve
# datetimes por fila que nadie mira— era la mitad del tiempo de Python del export
# (banco MySQL, 25/09/2026). ``definicion`` y ``datos_siis`` quedan afuera: eran lo más
# pesado de cada fila y pasaban el read_timeout (500, 24/09/2026); ``definicion`` no se
# lee **nunca** por fila (ver el porqué en :func:`_celdas_de_las_respuestas`).
# ``respuestas`` —lo que trae los campos propios (G2-01)— sí se pide junto con estas
# columnas desde PERF-03: la consulta del lote ya está acotada a ``LOTE_RESPUESTAS``
# casos, así que leer la fila una sola vez cuesta menos que leerla dos.
_COLUMNAS_CASO = (
    "pk",
    "relevamiento_id",
    "numero",
    "estado",
    "creado",
    "ciudadano_id",
    "ciudadano__dni",
    "ciudadano__apellido",
    "ciudadano__nombre",
    "ciudadano__fecha_nacimiento",
    "datos_identificacion",
    "validado_renaper",
    "identidad_forzada",
    "celular",
    "email_contacto",
    "apoderado_ciudadano_id",
    "apoderado_ciudadano__apellido",
    "apoderado_ciudadano__nombre",
    "apoderado_ciudadano__dni",
    "apoderado_apellido",
    "apoderado_nombre",
    "apoderado_dni",
    "gps_lat",
    "gps_lng",
    "data",
)


def _texto_legible(item, valor):
    """El valor de una respuesta como celda de la planilla: fechas en dd/mm/aaaa, el
    sexo con su nombre y la selección múltiple unida con « | » (misma lectura que la
    pantalla de revisión, :func:`programas.services.respuestas.legible`)."""
    texto = legible(item, valor)
    if isinstance(texto, list):
        return " | ".join(str(v) for v in texto if v not in (None, "", [], {}))
    return str(texto)


def formulario_vigente(convocatoria):
    """``(campos_por_clave, planos)`` del formulario que la convocatoria sirve hoy, en
    orden de pantalla y **sin filtrar por canal**: la misma estructura anidada que ve la
    app de campo y el link público, reconciliada en memoria con el catálogo de hoy
    (RN-1) o, si nadie abrió el constructor, el plan por defecto.

    Es lo que resuelve el texto, el tipo y las condiciones de cada clave en el Excel por
    persona. **No escribe nada** (BEC-16: reconciliar en un GET no puede guardar) y
    cuesta tres consultas fijas, no una por caso.
    """
    return _campos_y_planos(_definicion_vigente(convocatoria))


def _definicion_vigente(convocatoria):
    """La foto (anidada) del formulario que la convocatoria sirve hoy: ver
    :func:`formulario_vigente`. Tres consultas fijas, sin escribir nada."""
    from programas.services.diseno import catalogo_convocatoria, items_vigentes, plan_por_defecto, serializar

    catalogo = catalogo_convocatoria(convocatoria)
    diseno = getattr(convocatoria, "diseno", None)
    items = (
        items_vigentes(diseno, catalogo) if diseno is not None else plan_por_defecto(convocatoria, catalogo=catalogo)
    )
    return {"items": serializar(items, None)}


def _campos_y_planos(definicion):
    return {campo["clave"]: campo for campo in campos_de(definicion)}, planos_de(definicion)


def _claves_de_loops(definicion):
    """``(grupos, campos)``: las claves de los loops y las de sus campos.

    La lista de filas de un grupo nunca es una celda de la hoja de casos (va en la hoja de
    su loop, #1498). Un campo de loop tampoco abre columna, salvo que un caso lo haya
    respondido **en la raíz** —antes de que el grupo fuera repetible o de mover el campo
    adentro—: esa respuesta se conserva como «ya no está en el formulario».
    """
    grupos, de_campos = set(), set()
    for grupo, campos in repetibles_de(definicion):
        grupos.add(grupo["clave"])
        de_campos.update(campo["clave"] for campo in campos)
    return grupos, de_campos


def _lotes(pks, tamano=None):
    """Los ids de a ``tamano``: ninguna consulta del export mira más casos que eso.

    El tamaño se lee del módulo en cada llamada —y no como valor por defecto, que se
    congela al importar— para que los tests puedan achicarlo y comprobar el recorte.
    """
    tamano = tamano or LOTE_RESPUESTAS
    for inicio in range(0, len(pks), tamano):
        yield pks[inicio : inicio + tamano]


def _contestadas_de_data(data):
    """``{clave: celda}`` con lo que el contrato anterior dejó en ``Formulario.data``.

    Solo entran las claves **con** valor: una respuesta vacía no distingue a una pregunta
    que ya no está en el formulario de una que nadie contestó.
    """
    contestadas = {}
    for bolsa, prefijo in (("globales", "pg"), ("requisitos", "rn")):
        for pk, valor in _como_dict(data.get(bolsa)).items():
            valores = _valores_de(valor)
            if valores:
                contestadas[f"{prefijo}-{pk}"] = " | ".join(valores)
    return contestadas


def _adjuntos_de_los_casos(pks):
    """``{pk: {clave: [nombres de archivo]}}`` del lote: en esa columna va el nombre del
    archivo. Por lote y no por convocatoria —como hasta el Cambio 189— para que el
    diccionario no crezca con la convocatoria entera."""
    adjuntos = {}
    for form_id, pg_id, rn_id, clave_propia, archivo in (
        # Los de las celdas de un loop van en la hoja del loop (#1498).
        AdjuntoFormulario.objects.filter(formulario_id__in=pks, fila="")
        .order_by()
        .values_list("formulario_id", "pregunta_global_id", "requisito_nativo_id", "clave", "archivo")
    ):
        clave = clave_propia or (f"pg-{pg_id}" if pg_id else f"rn-{rn_id}")
        adjuntos.setdefault(form_id, {}).setdefault(clave, []).append(_nombre_archivo(archivo))
    return adjuntos


def _claves_sin_columna(pks, campos_vigentes, planos, en_definicion):
    """Las claves respondidas que no tienen columna ni en el formulario vigente ni en el
    catálogo: cada una se vuelve una columna «ya no está en el formulario» (PERF-03).

    Es una pasada **propia y anterior** a la de las filas, y no un subproducto de ella,
    porque el encabezado del archivo se escribe antes que la primera fila y estas
    columnas solo se conocen mirando lo que contestó cada caso.

    Cuesta lo menos posible: de cada caso se leen únicamente los dos JSON de respuestas
    y lo único que se mira de ellos son las claves. Una clave que ya tiene columna —las
    34 del formulario, que son la enorme mayoría de lo contestado— se descarta con una
    búsqueda en un `set`, sin formatear su valor; el motor de condiciones corre solo para
    los casos que traen alguna clave desconocida, que es lo que no pasa casi nunca.

    **Cota conocida: el primer byte del CSV es O(convocatoria).** Barata por caso, pero
    la pasada recorre **todos** los casos antes de que el encabezado exista, así que el
    streaming empieza recién cuando termina: 3,9-6,2 s con 20.000 casos en el banco, y
    unos 40-60 s con 200.000. Para la ventana de 60 s del proxy (`nginx.conf:97`) eso
    pone el acantilado del CSV alrededor de los 190.000 casos —cinco veces más lejos que
    el del XLSX, que se arma entero dentro del request—. **Se deja así a propósito:**
    saltearla obliga a abrir columnas con el archivo ya empezado (el encabezado del CSV
    ya se mandó) o a volver a leer la convocatoria entera, que es justo lo que PERF-03
    sacó. Si algún día hace falta, lo que la cierra es una cola, no un atajo acá.
    """
    conocidas = set(campos_vigentes) | set(en_definicion)
    extra = set()
    for lote in _lotes(pks):
        for data, respuestas in Formulario.objects.filter(pk__in=lote).order_by().values_list("data", "respuestas"):
            respuestas = _como_dict(respuestas)
            data = _como_dict(data)
            candidatas = set()
            for bolsa, prefijo in (("globales", "pg"), ("requisitos", "rn")):
                for pk, valor in _como_dict(data.get(bolsa)).items():
                    clave = f"{prefijo}-{pk}"
                    if clave not in conocidas and clave not in extra and _valores_de(valor):
                        candidatas.add(clave)
            for clave, valor in respuestas.items():
                if clave not in conocidas and clave not in extra and _texto_legible({}, valor):
                    candidatas.add(clave)
            if not candidatas:
                continue
            # Lo que una condición ocultó no es una respuesta y no abre columna, igual
            # que en la pasada de las filas.
            ocultos = condiciones.aplicar(planos, respuestas)[1] if respuestas else ()
            extra |= candidatas.difference(ocultos)
    return extra


def _filas_por_persona(
    pks,
    relevamientos,
    claves,
    campos_vigentes,
    planos,
    convocatoria_pk=None,
    de_loops=frozenset(),
    informativa=False,
):
    """Las filas del export, **de a lotes**: cada lote cuesta dos consultas acotadas —el
    caso con sus respuestas, y sus adjuntos— y ninguna mira más de ``LOTE_RESPUESTAS``
    casos.

    Que sea un generador es lo que deja escribir el archivo mientras se arma: ni el
    servicio ni la respuesta tienen las 40.000 filas en memoria a la vez (PERF-03).

    **La ventana entre las dos pasadas.** El encabezado se cierra en
    :func:`_claves_sin_columna` y las filas se leen después, así que una respuesta con
    una clave **sin columna** escrita entre las dos pasadas —alguien que envía su caso
    mientras el archivo se arma— no tiene dónde salir: el export la deja afuera. Es
    inherente a armar el archivo en dos pasadas y no se arregla acá (cerrarlo pediría
    bloquear la convocatoria o volver a leerla entera, que es justo lo que PERF-03 sacó);
    lo que no puede pasar es que se pierda **en silencio**, así que se cuentan las claves
    que el encabezado no tiene y queda un ``warning`` con el conteo y la convocatoria.
    """
    posicion = {clave: i for i, clave in enumerate(claves)}
    # Las claves del formulario vigente que a propósito no tienen columna (las vinculadas
    # al legajo o al apoderado, que ya viajan en las columnas fijas) no son una pérdida.
    sin_columna = set()
    etiquetas_estado = {valor: str(etiqueta) for valor, etiqueta in Formulario.Estado.choices}
    if informativa:  # Igual que en la revisión y en el gráfico (#1513): solo cambia el rótulo.
        etiquetas_estado[Formulario.Estado.ENVIADO] = ETIQUETA_RECIBIDO
    for lote in _lotes(pks):
        adjuntos = _adjuntos_de_los_casos(lote)
        casos = {
            f["pk"]: f for f in Formulario.objects.filter(pk__in=lote).order_by().values(*_COLUMNAS_CASO, "respuestas")
        }
        # ``respuestas`` manda sobre lo que el contrato anterior dejó en ``data``: las dos
        # se escriben juntas, pero solo la primera tiene los campos propios y ya pasó por
        # el motor de condiciones.
        celdas_de, ocultas = _celdas_de_las_respuestas(casos, campos_vigentes, planos, omitir=de_loops)
        for form_id in lote:
            f = casos.get(form_id)
            if f is None:  # borrado entre la lista de ids y el lote
                continue
            rel_id, rel_nombre, canal, territorial = relevamientos[f["relevamiento_id"]]
            dni, nombre = _identificacion(f)
            creado = f["creado"]
            base = [
                rel_id,
                rel_nombre,
                canal,
                territorial,
                f["pk"],
                f["numero"],
                etiquetas_estado.get(f["estado"], f["estado"]),
                timezone.localtime(creado).strftime("%d/%m/%Y %H:%M") if creado else "",
                f["ciudadano_id"] or "",
                dni,
                nombre,
                _fecha_nacimiento(f),
                "Sí" if (f["validado_renaper"] or f["identidad_forzada"]) else "No",
                f["celular"] or "",
                f["email_contacto"] or "",
                _apoderado(f),
                f"{f['gps_lat']}, {f['gps_lng']}" if f["gps_lat"] is not None and f["gps_lng"] is not None else "",
            ]
            contestadas = _contestadas_de_data(_como_dict(f["data"]))
            for clave in ocultas.get(form_id, ()):
                contestadas.pop(clave, None)
            contestadas.update(celdas_de.get(form_id, {}))
            sin_columna |= contestadas.keys() - posicion.keys() - campos_vigentes.keys()
            celdas = [contestadas.get(clave, "") for clave in claves]
            # Un adjunto pisa lo guardado en su columna; sin columna (pregunta que ya no
            # está y nadie respondió) no hay dónde mostrarlo, igual que antes.
            for clave, nombres in adjuntos.get(form_id, {}).items():
                if clave in posicion:
                    celdas[posicion[clave]] = " | ".join(nombres)
            yield tuple(base + celdas)
    if sin_columna:
        # Solo el conteo y la convocatoria: qué contestó quién no va al log.
        logger.warning(
            "dashboard becas: %s clave(s) respondida(s) sin columna en el export "
            "(convocatoria=%s): se escribieron entre la pasada del encabezado y la de "
            "las filas y no salen en el archivo",
            len(sin_columna),
            convocatoria_pk,
        )


def _celdas_de_las_respuestas(casos, campos, planos, omitir=frozenset()):
    """``{pk: {clave: celda}}`` y ``{pk: ocultas}`` de un lote de casos ya leídos (G2-01).

    Trabaja sobre el ``respuestas`` que la consulta del lote ya trajo: hasta PERF-03 esto
    era una **segunda** consulta por los mismos ids, y con los dos pasos acotados al lote
    no tiene sentido leer dos veces la misma fila. La foto (``definicion``) sigue sin
    pedirse: es la columna más pesada del caso —15 KB— y es **la misma** para todos los
    que respondieron el mismo diseño; pedirla por fila costaba 12,5 s de los 14 s del
    export con 20.000 casos, y hacer que el motor la mire —aunque sea para hashearla y
    mandar 32 bytes— cuesta 3 s, porque InnoDB tiene que leer igual las 300 MB de páginas
    externas (medido en ``mariadb:10.11``, 08/10/2026). El texto, el tipo y las
    condiciones de cada clave salen de :func:`formulario_vigente`, que son tres consultas
    fijas.

    Lo que una condición ocultó no es una respuesta y no va a la planilla: sale de la
    celda y, si el contrato anterior lo había guardado en ``data``, también de ahí.
    """
    celdas, ocultas_por_caso = {}, {}
    for pk, caso in casos.items():
        respuestas = _como_dict(caso["respuestas"])
        if not respuestas:
            continue
        _, ocultos, _ = condiciones.aplicar(planos, respuestas)
        ocultas_por_caso[pk] = ocultos
        valores = {}
        for clave, valor in respuestas.items():
            if clave in ocultos or clave in omitir:
                continue
            texto = _texto_legible(campos.get(clave) or {}, valor)
            if texto:
                valores[clave] = texto
        celdas[pk] = valores
    return celdas, ocultas_por_caso


def respuestas_por_persona_en_lotes(convocatoria, *, incluir_publicos):
    """Base cruda de una convocatoria: **un registro por caso** (formulario enviado,
    en cualquier estado) con los datos del relevamiento, de la persona y **una columna
    por cada pregunta** del formulario, más las preguntas que ya no están en el
    formulario pero fueron respondidas en su momento.

    Devuelve ``(ReportePerezoso, texto_de_alcance)``: el encabezado y el alcance ya
    resueltos, y las filas en un iterador que se arma **por lotes** mientras se escribe
    el archivo (PERF-03 punto 3). Son dos pasadas sobre los casos, en este orden, y la
    primera existe porque el encabezado se escribe antes que la primera fila:

    1. :func:`_claves_sin_columna` —qué preguntas respondidas ya no están en el
       formulario— y, de la misma lista de ids, la cantidad de casos del alcance.
    2. :func:`_filas_por_persona`, tres consultas acotadas por lote de
       ``LOTE_RESPUESTAS`` casos. **Ninguna consulta del export trae la convocatoria
       entera**: ese era el riesgo contra el ``read_timeout`` de 10 s de ECOM.

    Las dos cotas conocidas de ese orden están declaradas donde viven: el **primer byte
    es O(convocatoria)** porque la pasada 1 recorre todos los casos antes de que exista
    el encabezado (:func:`_claves_sin_columna`), y una respuesta con una clave **sin
    columna** escrita **entre** las dos pasadas no sale en el archivo y queda en el log
    (:func:`_filas_por_persona`).

    Las columnas y su orden salen del
    **formulario vigente** de la convocatoria (:func:`formulario_vigente`: el diseño
    reconciliado con el catálogo de hoy, que es lo que incluye los **campos propios**
    del constructor), completadas con el catálogo (:func:`get_campos_formulario`) para
    que una convocatoria sin diseño ni casos siga exportando sus columnas, y con una
    columna «ya no está en el formulario» por cada clave respondida que ninguno de los
    dos nombra: **ninguna respuesta se pierde aunque su pregunta ya no exista**.

    Los valores salen de ``Formulario.respuestas`` —la única fuente que tiene los campos
    propios (``cp-…``), que no caben en ``data``— y, para los casos anteriores al Cambio
    58 que todavía no tienen foto, del ``data`` de siempre. Las respuestas de selección
    múltiple se unen con « | »; los adjuntos muestran el nombre del archivo. El alcance
    por rol lo controla la vista: acá la convocatoria ya está autorizada.

    ``incluir_publicos`` es obligatorio y sin valor por defecto a propósito (SEC-22):
    es RN-P13 y lo resuelve quien tiene al usuario a mano —la vista, que ya resolvió el
    Programa Becas—, así que este servicio no vuelve a consultar capacidades ni puede
    quedar abierto por omisión.
    """
    definicion_vigente = _definicion_vigente(convocatoria)
    campos_vigentes, planos_vigentes = _campos_y_planos(definicion_vigente)
    de_loops, campos_de_loops = _claves_de_loops(definicion_vigente)
    globales, requisitos = get_campos_formulario(convocatoria)
    definicion = [(f"pg-{p.pk}", p, "Pregunta general") for p in globales] + [
        (f"rn-{r.pk}", r, "Requisito") for r in requisitos
    ]
    en_definicion = {clave for clave, _, _ in definicion}

    relevamientos = _relevamientos_de(convocatoria, incluir_publicos=incluir_publicos)
    # Los ids, en el orden de la planilla, de una consulta angosta: 8 bytes por caso
    # contra los ~12 KB de la fila ancha, y es lo que permite leer todo lo demás por
    # lotes acotados en vez de traer la convocatoria entera de un saque. Filtrar por los
    # ids de relevamiento (y no por el join a la convocatoria) deja que el motor lea por
    # el índice (relevamiento, numero), que ya es el orden pedido, sin tabla temporal.
    pks = list(
        Formulario.objects.filter(relevamiento_id__in=list(relevamientos))
        .order_by("relevamiento_id", "numero")
        .values_list("pk", flat=True)
    )
    extra_claves = _claves_sin_columna(
        pks, campos_vigentes, planos_vigentes, (en_definicion - campos_de_loops) | de_loops
    )

    # Preguntas respondidas que ya no están en el formulario: se conservan como columnas propias.
    extras = []
    if extra_claves:

        def pks_de(prefijo):
            return [int(c[3:]) for c in extra_claves if c.startswith(f"{prefijo}-") and c[3:].isdigit()]

        textos = {f"pg-{p.pk}": p.texto for p in PreguntaGlobal.objects.filter(pk__in=pks_de("pg"))}
        textos.update({f"rn-{r.pk}": r.texto for r in RequisitoNativo.objects.filter(pk__in=pks_de("rn"))})
        for clave in sorted(extra_claves):
            extras.append((clave, f"{textos.get(clave, 'Pregunta ' + clave)} (ya no está en el formulario)"))

    # Columnas: el orden de la pantalla (el formulario vigente de la convocatoria),
    # después lo que el catálogo de hoy pide y el diseño no muestra —así una
    # convocatoria sin casos sigue exportando sus columnas— y al final los extras.
    del_catalogo = {clave: _texto_columna(campo, prefijo) for clave, campo, prefijo in definicion}
    columnas = [
        (clave, del_catalogo.get(clave) or campo.get("texto", "") or clave)
        for clave, campo in campos_vigentes.items()
        # Los campos vinculados al legajo o al apoderado (DNI, nombre, contacto…) son
        # parte del formulario, pero su respuesta va a la ficha de la persona y **ya
        # tiene su columna fija**: ponerlos acá duplicaba el encabezado «DNI» y la
        # segunda copia salía vacía. Siguen contando para las condiciones y para que
        # no se los confunda con una pregunta que ya no está en el formulario.
        if (campo.get("origen") or OrigenRequisito.PREGUNTA) == OrigenRequisito.PREGUNTA
    ]
    columnas += [
        (clave, texto)
        for clave, texto in del_catalogo.items()
        # Una pregunta del catálogo que el formulario hace dentro de un loop va en la hoja del loop.
        if clave not in campos_vigentes and clave not in de_loops and clave not in campos_de_loops
    ]
    columnas += extras
    # Dos preguntas con el mismo texto (una general y un requisito) no pueden confundirse en la planilla.
    repetidos = Counter(texto for _, texto in columnas)
    encabezados_preguntas = [f"{texto} [{clave}]" if repetidos[texto] > 1 else texto for clave, texto in columnas]

    claves = [clave for clave, _ in columnas]
    encabezados = COLUMNAS_FIJAS + tuple(encabezados_preguntas)
    alcance = (
        f"Convocatoria {convocatoria.nombre} · {convocatoria.segmento.nombre} · {len(pks)} casos, "
        f"todos los estados, sin filtro de período · generado el {timezone.localtime():%d/%m/%Y %H:%M}"
    )
    filas = _filas_por_persona(
        pks,
        relevamientos,
        claves,
        campos_vigentes,
        planos_vigentes,
        convocatoria.pk,
        de_loops=de_loops,
        informativa=convocatoria.es_informativa,
    )
    return ReportePerezoso(encabezados, filas), alcance


#: Las columnas fijas de la hoja (o el CSV) de un loop (RN-L14): quién es el caso y qué fila.
COLUMNAS_FIJAS_LOOP = ("ID caso", "DNI", "Apellido y nombre", "N.º de fila")


@dataclass(frozen=True)
class ReporteDeLoop:
    """Las filas de un loop de la convocatoria, listas para su hoja o su CSV (#1498)."""

    clave: str
    titulo: str
    reporte: ReportePerezoso


def loops_por_convocatoria(convocatorias):
    """``{pk de convocatoria: [{clave, titulo}]}`` de los grupos repetibles de sus
    diseños, en orden de pantalla y en una consulta: lo que ofrece el modal de
    exportación para el CSV de cada loop (#1498). Solo las convocatorias que tienen."""
    por_convocatoria = defaultdict(list)
    for convocatoria_id, clave, etiqueta in (
        ItemDiseno.objects.filter(
            diseno__convocatoria__in=convocatorias,
            tipo=ItemDiseno.Tipo.GRUPO,
            padre__isnull=True,
            repeticion__isnull=False,
            # Un grupo sin preguntas no tiene hoja: pediría un 404 en el CSV.
            hijos__isnull=False,
        )
        .distinct()
        .order_by("diseno__convocatoria_id", "orden", "pk")
        .values_list("diseno__convocatoria_id", "clave", "etiqueta")
    ):
        por_convocatoria[convocatoria_id].append({"clave": clave, "titulo": etiqueta or "Grupo repetible"})
    return dict(por_convocatoria)


def respuestas_de_loops_en_lotes(convocatoria, *, incluir_publicos):
    """Un :class:`ReporteDeLoop` por loop del formulario vigente (RN-L14, #1498): **una
    fila por fila respondida**, con el ID, el DNI y el nombre del caso, el número de fila
    y una columna por pregunta del loop.

    Mismo alcance que :func:`respuestas_por_persona_en_lotes` —los mismos casos, en el
    mismo orden, con el mismo ``incluir_publicos`` (SEC-22)— y la misma forma de leer: de
    a ``LOTE_RESPUESTAS`` casos, dos consultas acotadas por lote y por loop (el caso y los
    adjuntos de las celdas). Lo que una condición ocultó **en esa fila** sale vacío, igual
    que en la revisión; el archivo de una celda muestra su nombre. Una convocatoria sin
    loops devuelve ``[]`` y su archivo no cambia.
    """
    definicion = _definicion_vigente(convocatoria)
    loops = repetibles_de(definicion)
    if not loops:
        return []
    relevamientos = _relevamientos_de(convocatoria, incluir_publicos=incluir_publicos)
    pks = list(
        Formulario.objects.filter(relevamiento_id__in=list(relevamientos))
        .order_by("relevamiento_id", "numero")
        .values_list("pk", flat=True)
    )
    salida = []
    for grupo, campos in loops:
        repetidos = Counter(campo.get("texto", "") for campo in campos)
        encabezados = COLUMNAS_FIJAS_LOOP + tuple(
            f"{campo.get('texto', '')} [{campo['clave']}]"
            if repetidos[campo.get("texto", "")] > 1
            else campo.get("texto", "")
            for campo in campos
        )
        filas = _filas_de_loop(pks, definicion, grupo, campos)
        salida.append(
            ReporteDeLoop(grupo["clave"], grupo.get("titulo") or "Grupo repetible", ReportePerezoso(encabezados, filas))
        )
    return salida


def _filas_de_loop(pks, definicion, grupo, campos):
    """Las filas de un loop, de a lotes (ver :func:`respuestas_de_loops_en_lotes`)."""
    claves = [campo["clave"] for campo in campos]
    posicion = {clave: i for i, clave in enumerate(claves)}
    planos = planos_de(definicion)
    for lote in _lotes(pks):
        adjuntos = _adjuntos_de_las_celdas(lote, posicion)
        casos = {
            f["pk"]: f
            for f in Formulario.objects.filter(pk__in=lote)
            .order_by()
            .values(
                "pk",
                "ciudadano_id",
                "ciudadano__dni",
                "ciudadano__apellido",
                "ciudadano__nombre",
                "datos_identificacion",
                "respuestas",
            )
        }
        for form_id in lote:
            f = casos.get(form_id)
            if f is None:  # borrado entre la lista de ids y el lote
                continue
            respuestas = _como_dict(f["respuestas"])
            if not condiciones.filas_de(respuestas.get(grupo["clave"])):
                continue
            _, _, efectivas = condiciones.aplicar(planos, respuestas)
            dni, nombre = _identificacion(f)
            por_numero = {}
            for celda in celdas(definicion, efectivas, planos=planos, solo=grupo["clave"]):
                if celda.campo["clave"] not in posicion:
                    continue
                fila = por_numero.setdefault(celda.numero, [""] * len(claves))
                valor = _texto_legible(celda.campo, celda.valor) if celda.visible else ""
                # Sin adjuntos de celda en el lote no hace falta normalizar el uuid de la fila.
                nombres = adjuntos.get((form_id, celda.campo["clave"], id_de_fila(celda.fila))) if adjuntos else None
                fila[posicion[celda.campo["clave"]]] = " | ".join(nombres) if nombres and celda.visible else valor
            for numero in sorted(por_numero):
                yield (f["pk"], dni, nombre, numero, *por_numero[numero])


def _adjuntos_de_las_celdas(pks, posicion):
    """``{(caso, clave, fila): [nombres]}`` de los adjuntos de las celdas del lote."""
    adjuntos = {}
    for form_id, pg_id, rn_id, clave_propia, fila, archivo in (
        AdjuntoFormulario.objects.filter(formulario_id__in=pks)
        .exclude(fila="")
        .order_by()
        .values_list("formulario_id", "pregunta_global_id", "requisito_nativo_id", "clave", "fila", "archivo")
    ):
        clave = clave_propia or (f"pg-{pg_id}" if pg_id else f"rn-{rn_id}")
        if clave in posicion:
            adjuntos.setdefault((form_id, clave, id_de_fila(fila)), []).append(_nombre_archivo(archivo))
    return adjuntos


def respuestas_por_persona(convocatoria, *, incluir_publicos):
    """El mismo reporte que :func:`respuestas_por_persona_en_lotes`, con todas las filas
    ya en memoria. Es la forma que piden los llamadores que necesitan contarlas o
    recorrerlas dos veces; el export de la pantalla usa la perezosa."""
    reporte, alcance = respuestas_por_persona_en_lotes(convocatoria, incluir_publicos=incluir_publicos)
    return reporte.materializado(), alcance
