"""Backoffice — Revisión de casos de Becas (#77).

Un «caso» es la persona que completó un relevamiento, por link público o por
territorial; en el modelo es ``Formulario`` (vocabulario del PM, 27/08/2026).

Acceso granular: ``becas.revision.ver`` para listar/consultar, ``becas.revision.editar``
para iniciar revisión, editar contacto, aprobar/rechazar y terminar. Con alcance
por segmento. La validación SIIS conserva y presenta el detalle auditable de ECOM.
"""

import logging
from datetime import datetime, time, timedelta
from functools import cached_property, wraps
from urllib.parse import urlparse

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import ListView

from core.rbac import CapacidadRequeridaMixin, puede, puede_alguna, requiere, respuesta_sin_permiso
from legajos.models import Ciudadano
from programas.forms import (
    CiudadanoGeneroRevisionForm,
    DatosSiisForm,
    FormularioRevisionForm,
    ForzarIdentidadForm,
    RevisionPersonasFiltroForm,
)
from programas.models import (
    Formulario,
    ListaEspera,
    Relevamiento,
    Segmento,
    ValidacionSIS,
)
from programas.selectors.revision import (
    apoderado_pedido,
    contexto_identidad,
    contexto_respuestas,
    contexto_siis,
)
from programas.services.acreditacion import acreditar_caso_sin_legajo
from programas.services.autorizacion import (
    assert_alcance_formulario,
    assert_alcance_relevamiento,
    aviso_sin_segmentos_becas,
    convocatorias_visibles,
    es_admin_becas,
    programa_becas,
    puede_relevamiento_publico,
    puede_validar_identidad,
    sin_formularios_publicos_si_no_puede,
)
from programas.services.avisos_resolucion import CAMPO_TRAZA_AVISO, enviar_aviso_resolucion, resultado_vigente
from programas.services.becas import alta_incompleta, registrar_traza, resolver_ciudadano_offline
from programas.services.cupo import (
    CONVOCATORIA_INFORMATIVA,
    MENSAJE_CASO_EN_ESPERA,
    aprobar_o_poner_en_espera,
    cerrar_espera_activa,
    es_caso_informativo,
)
from programas.services.edicion_respuestas import (
    llevar_contacto_a_la_ficha,
    motivo_no_editable,
    recalcular_observaciones,
)
from programas.services.identidad import casos_validados_de, gran_base_activa, sexo_protegido
from programas.services.listados import PaginadorConConteo
from programas.services.marca_de_caso import TRAZAS_EN_PANTALLA
from programas.services.marca_de_oficio import es_alta_de_oficio
from programas.services.marca_importacion import traza_de_importacion
from programas.services.padron import fila_padron, identidad_del_caso
from programas.services.personas import consultar_persona
from programas.services.respuestas import respuestas_legibles, sincronizar_desde_legacy
from programas.services.siis import SiisCatalogError, catalogo_geografico, funciones_programa
from programas.services.siis_envio import Catalogos, enviar_beneficiario_a_siis, mensaje_envio, provincia_de
from programas.services.validacion_siis import validar_formulario_en_siis
from programas.urls_seguras import next_valido, query_next, url_del_caso
from programas.views.cupo import CAP_BENEFICIARIO_VER, CAP_CUPO_VER

logger = logging.getLogger(__name__)

CAP_REVISION_VER = "becas.revision.ver"
CAP_REVISION_EDITAR = "becas.revision.editar"
#: Casos por página en la revisión de un relevamiento.
CASOS_POR_PAGINA = 50
# RED-54: `EXTENSIONES_IMAGEN` y las constantes de SIIS se fueron con sus
# funciones a `programas/selectors/revision.py`; acá no las leía nadie más.

#: TIT-9 / DE-3: al caso se llega desde varias pantallas y el volver tiene que
#: devolver a la de origen. La clave es el ``url_name`` del ``next`` validado y el
#: valor, el nombre con el que se anuncia («Volver a …»). Un ``next`` que resuelva
#: a cualquier otra vista se ignora: el volver cae en los casos del relevamiento,
#: como antes.
ETIQUETA_ORIGEN_CASO = {
    "revision_formularios": "los casos del relevamiento",
    "relevamiento_detalle": "el relevamiento",
    "convocatoria_detalle": "la convocatoria",
    "cupo_segmento": "Cupo y beneficiarios",
    "revision": "la bandeja de casos",
    "renaper_pendientes": "Pendientes de validación",
    "becas_ciudadano_detalle": "el ciudadano",
    "formulario_detalle": "el otro caso",
}
#: Bandejas transversales a los relevamientos: la jerarquía Programa → Segmento →
#: Convocatoria → Relevamiento no es el camino que recorrió el usuario, así que las
#: migas arrancan en «Revisión». El valor es la miga intermedia (``None`` = ninguna).
BANDEJAS_CASO = {"revision": None, "renaper_pendientes": "Pendientes de validación"}
#: ALR-16: de menor a mayor. Un aviso compuesto sale con el nivel del peor resultado.
NIVELES_AVISO = ("success", "info", "warning", "error")


def _aware_start(fecha):
    return timezone.make_aware(datetime.combine(fecha, time.min), timezone.get_current_timezone())


def _marcar_carga_duplicada_pendiente(formularios):
    """Deja ``tiene_carga_duplicada_pendiente`` en cada caso de la página.

    Antes se anotaba con ``Exists(duplicado_de_id=OuterRef("pk"))``. ``duplicado_de_id``
    es casi siempre NULL, así que MySQL le asigna cardinalidad 1, descarta el índice y
    resuelve la subconsulta dependiente con un scan completo de la tabla **por cada
    fila**. Medido contra 40.000 casos: 3,3 s para una página de 50 y 182 s para un
    relevamiento entero, muy por encima del ``read_timeout`` de 10 s de producción.
    Resuelto por lote sobre los ids de la página, es una consulta indexada de pocos ms.
    """
    formularios = list(formularios)
    ids = [f.pk for f in formularios]
    con_conflicto = (
        set(
            Formulario.objects.filter(duplicado_de_id__in=ids, conflicto_resuelto=False).values_list(
                "duplicado_de_id", flat=True
            )
        )
        if ids
        else set()
    )
    for formulario in formularios:
        formulario.tiene_carga_duplicada_pendiente = formulario.pk in con_conflicto
    return formularios


def _pagina_hidratada(pks, orden, duplicados=True, espera=False):
    """Trae los datos de presentación **solo** de los casos de la página.

    La página se elige con una consulta liviana (ver ``RevisionPersonasListView``) y
    recién acá se pagan los ``select_related``. Ninguna de las tres plantillas de
    revisión abre las respuestas (``data``, ``respuestas``), los datos para SIIS ni la
    foto del formulario (``definicion``, ~7 KB por caso): los cuatro JSON se difieren,
    que son casi todo el ancho de la fila y un ``json.loads`` cada uno.

    ``espera=True`` suma ``en_espera_activa`` (una consulta por página) para que el
    listado pueda mostrar «Lista de espera» junto al estado.
    """
    filas = (
        Formulario.objects.filter(pk__in=pks)
        .select_related("ciudadano", "relevamiento__convocatoria__segmento", "relevamiento__territorial")
        .defer("data", "respuestas", "definicion", "datos_siis")
        .order_by(*orden)
    )
    pagina = _marcar_carga_duplicada_pendiente(filas) if duplicados else list(filas)
    return _marcar_en_espera_activa(pagina) if espera else pagina


def _puede_publico(user):
    """RN-P13 con el alcance del Programa Becas (la regla vive en ``services.autorizacion``)."""
    return puede_relevamiento_publico(user, programa=programa_becas(user))


def _sin_publicos(qs, user):
    """RN-P13 sobre un queryset de ``Formulario`` de estas bandejas."""
    return sin_formularios_publicos_si_no_puede(qs, user, programa=programa_becas(user))


def _pendientes_de_renaper(user):
    """Casos sin validar contra RENAPER **del alcance del usuario** (SEC-06).

    La bandeja listaba ``Formulario.objects.filter(validado_renaper=False)`` sin más:
    la capacidad de la pantalla era ``becas.programa.administrar``, que el mixin evaluaba
    **sin alcance**, así que un rol de **otro** programa con esa capacidad tildada veía
    —y revalidaba— los casos de todo Becas. Acá el alcance va en la consulta. Desde el
    Cambio 334 la pantalla también la abre ``becas.revision.identidad`` (el
    Coordinador), y para él este recorte es el que la acota a sus segmentos.

    Para el admin del programa ``convocatorias_visibles`` son *todas*, así que filtrar
    no recorta nada y mete un ``IN`` con la tabla entera; para el resto el recorte sí
    acota y viaja como **ids planos**, no como subconsulta (es el patrón del cupo: con
    los joins adentro MariaDB materializa los casos del segmento y se come el
    ``read_timeout``).
    """
    qs = _sin_publicos(Formulario.objects.filter(validado_renaper=False), user)
    if es_admin_becas(user):
        return qs
    convocatorias = list(convocatorias_visibles(user).order_by().values_list("pk", flat=True))
    return qs.filter(relevamiento__convocatoria_id__in=convocatorias)


def _requiere_identidad(view_func):
    """Puerta de las acciones de identidad del caso (Cambio 334).

    Era ``@requiere("becas.programa.administrar")``, evaluado sin programa. Ahora
    es :func:`puede_validar_identidad`: administrar el programa **o**
    ``becas.revision.identidad``, con el alcance del Programa Becas. El alcance
    por fila lo sigue poniendo ``assert_alcance_formulario`` en cada vista, y la
    respuesta sin permiso es la misma que la del decorador.
    """

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not puede_validar_identidad(request.user):
            return respuesta_sin_permiso(request, "core:inicio")
        return view_func(request, *args, **kwargs)

    return _wrapped


MENSAJE_PROGRAMA_SIN_SIIS = "Este programa no valida con SIIS."


def _programa_sin_siis(formulario):
    """¿El programa del caso no valida con SIIS? Un segmento sin programa (dato
    histórico) no cuenta: sigue el camino de siempre y el gate lo bloquea."""
    programa = formulario.relevamiento.convocatoria.segmento.programa
    return programa is not None and not programa.valida_siis


def _informar_a_siis(formulario, user):
    """Alta del beneficiario en SIIS tras la aprobación.

    Va afuera de la transacción del servicio y **nunca deshace la aprobación**:
    un fallo acá se registra (o se loguea) y el coordinador reintenta desde el
    caso. Devuelve ``(envio, nivel, texto)`` —``envio`` es ``None`` si ni siquiera
    se pudo registrar— y no avisa por su cuenta: quien llama decide si el texto va
    solo o pegado al del desenlace (ALR-16).
    """
    try:
        # SIIS-09: dentro de un request los catálogos salen de la copia local,
        # nunca de la red. Ver ``Catalogos.sin_red``.
        envio = enviar_beneficiario_a_siis(formulario, user, catalogos=Catalogos.sin_red())
    except ValueError as error:
        # SIIS-04: el estado releído bajo lock ya no habilita el envío (otro
        # revisor lo rechazó o lo dio de baja entre la carga y el POST).
        return None, "warning", str(error)
    except Exception:  # noqa: BLE001 — la aprobación ya está confirmada
        logger.exception("Fallo inesperado al informar el beneficiario %s a SIIS", formulario.pk)
        return None, "error", "No se pudo informar el beneficiario a SIIS; reintentá desde el caso."
    nivel, texto = mensaje_envio(envio)
    return envio, nivel, texto


def _espera_activa(formulario):
    """Entradas de lista de espera todavía no promovidas del caso."""
    return ListaEspera.objects.filter(formulario=formulario, promovido=False)


def _marcar_en_espera_activa(formularios):
    """Deja ``en_espera_activa`` en cada caso de la página.

    Lo consume ``_formulario_estado_badge.html`` para sumar «Lista de espera» al
    estado. Se resuelve por lote sobre los ids de la página —una consulta indexada—
    y no con ``Exists(OuterRef("pk"))``: ``ListaEspera`` tiene pocas filas frente a
    ``programas_formulario``, así que la subconsulta dependiente se paga por fila
    (misma trampa que ``_marcar_carga_duplicada_pendiente``).
    """
    formularios = list(formularios)
    ids = [f.pk for f in formularios]
    en_espera = (
        set(ListaEspera.objects.filter(formulario_id__in=ids, promovido=False).values_list("formulario_id", flat=True))
        if ids
        else set()
    )
    for formulario in formularios:
        formulario.en_espera_activa = formulario.pk in en_espera
    return formularios


def _nombre_de_url(url):
    """``url_name`` de una ruta interna, o ``""`` si no resuelve."""
    try:
        return resolve(urlparse(url).path).url_name or ""
    except Resolver404:
        return ""


def _origen_del_caso(request, formulario):
    """``(volver_url, volver_label, migas)`` del caso según el ``next`` validado.

    Sin origen (o con uno que no es una pantalla que enlace al caso) vuelve a los
    casos del relevamiento, como siempre. ``migas`` viene vacío salvo en las bandejas
    transversales: ahí la ruta es «Revisión → bandeja → Caso N», y en el resto la
    arma ``{% becas_migas %}`` con la jerarquía del programa.
    """
    destino = next_valido(request)
    nombre = _nombre_de_url(destino) if destino else ""
    if nombre not in ETIQUETA_ORIGEN_CASO:
        return (
            reverse("becas:revision_formularios", args=[formulario.relevamiento_id]),
            "los casos del relevamiento",
            [],
        )
    migas = []
    if nombre in BANDEJAS_CASO:
        migas = [{"label": "Revisión", "url": reverse("becas:revision")}]
        if BANDEJAS_CASO[nombre]:
            migas.append({"label": BANDEJAS_CASO[nombre], "url": destino})
        migas.append({"label": f"Caso {formulario.numero}", "url": None})
    return destino, ETIQUETA_ORIGEN_CASO[nombre], migas


def _aviso_unico(request, partes):
    """ALR-16: un solo mensaje por acción, con el nivel del peor resultado.

    ``partes`` es ``[(nivel, texto), …]`` en el orden en que se lee. Aprobar un caso
    dejaba hasta tres avisos encimados (el desenlace, el veredicto de SIIS y el alta
    del beneficiario); ahora sale uno, y si alguna parte falló el aviso entero se ve
    como error o advertencia.
    """
    partes = [(nivel, texto) for nivel, texto in partes if texto]
    if not partes:
        return
    nivel = max((nivel for nivel, _ in partes), key=NIVELES_AVISO.index)
    getattr(messages, nivel)(request, " ".join(texto.strip() for _, texto in partes))


def _tiene_conflicto_duplicado_pendiente(formulario):
    return (
        formulario.conflicto_duplicado and not formulario.conflicto_resuelto
    ) or formulario.cargas_en_conflicto.filter(conflicto_resuelto=False).exists()


class RevisionPersonasListView(CapacidadRequeridaMixin, LoginRequiredMixin, ListView):
    """Personas relevadas (formularios sincronizados), con su convocatoria y
    relevamiento. Puerta de entrada a la revisión caso a caso."""

    capacidades_requeridas = CAP_REVISION_VER
    template_name = "programas/becas/revision/personas_list.html"
    context_object_name = "formularios"
    paginate_by = 25

    #: Orden de la bandeja. El desempate por pk la vuelve estable entre páginas y
    #: permite rehidratar la página en el mismo orden.
    orden = ("-creado", "-pk")

    def get_queryset(self):
        # Consulta liviana: sin joins de presentación. Con los ``select_related`` acá,
        # MySQL arranca el plan por ``programas_relevamiento``, materializa las 40.000
        # filas y recién después recorta (3,7 s medidos). Sin ellos recorre el índice
        # de ``creado`` hacia atrás y corta en la página.
        # Por los ids de los relevamientos visibles, no por el join con la convocatoria:
        # con el join MySQL arranca por ``programas_relevamiento``, recorre los 22.000
        # casos y recién después ordena (18 ms medidos por página, otro tanto el COUNT);
        # con el IN sobre ``relevamiento_id`` recorre el índice de ``creado`` hacia atrás
        # y corta en la página (0,1 ms). La exclusión de los públicos también baja al
        # relevamiento, así ni la página ni el conteo hacen join.
        relevamientos = Relevamiento.objects.filter(convocatoria__in=convocatorias_visibles(self.request.user))
        if not _puede_publico(self.request.user):
            relevamientos = relevamientos.exclude(tipo=Relevamiento.Tipo.PUBLICO)
        relevamiento_ids = list(relevamientos.values_list("pk", flat=True))
        # Solo el pk: la fila entera se lee una vez, en la hidratación. Proyectando todas
        # las columnas MySQL recorre la tabla y ordena (``type=ALL`` + filesort); pidiendo
        # solo el pk el índice cubre la consulta y la página profunda baja de 255 a 42 ms.
        # Sigue siendo O(offset): si el padrón llega a cientos de miles, lo que hace falta
        # es paginar por keyset (creado, pk) < el último visto, no un OFFSET más barato.
        qs = Formulario.objects.filter(relevamiento_id__in=relevamiento_ids).only("pk").order_by(*self.orden)
        estado = self.request.GET.get("estado")
        if estado:
            qs = qs.filter(estado=estado)
        # Filtros por persona: subquery sobre ``Ciudadano`` (indexado por dni, nombre,
        # apellido y fecha de nacimiento), no un join ni una lista de ids. Sin ellos la
        # consulta queda exactamente como antes.
        filtros_persona = self.filtro_persona.filtros_ciudadano()
        if filtros_persona:
            personas = Ciudadano.objects.filter(**filtros_persona).values("pk")
            if set(filtros_persona) == {"dni"}:
                # Un caso del link sin validar todavía no tiene legajo (B-SEG-04). El id va
                # resuelto —el DNI es único— para que queden dos igualdades por índice: con
                # la subconsulta adentro del ``OR`` el motor recorre todos los casos.
                ids = [persona["pk"] for persona in personas]
                qs = qs.filter(Q(ciudadano_id__in=ids) | Q(dni_titular=filtros_persona["dni"]))
            else:
                qs = qs.filter(ciudadano_id__in=personas)
        return qs

    @cached_property
    def filtro_persona(self):
        form = RevisionPersonasFiltroForm(self.request.GET)
        form.is_valid()  # los campos inválidos quedan fuera de ``cleaned_data``
        return form

    def paginate_queryset(self, queryset, page_size):
        paginator, page, object_list, is_paginated = super().paginate_queryset(queryset, page_size)
        return paginator, page, _pagina_hidratada([f.pk for f in object_list], self.orden, espera=True), is_paginated

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["estados"] = Formulario.Estado.choices
        ctx["aviso_sin_segmentos"] = aviso_sin_segmentos_becas(self.request.user)
        ctx["estado_actual"] = self.request.GET.get("estado", "")
        ctx["filtro_nombre"] = self.request.GET.get("nombre", "")
        ctx["filtro_apellido"] = self.request.GET.get("apellido", "")
        ctx["filtro_dni"] = self.request.GET.get("dni", "")
        # Solo si es una fecha válida: el ``<input type="date">`` descarta el resto.
        fecha = self.filtro_persona.cleaned_data.get("fecha_nacimiento")
        ctx["filtro_fecha_nacimiento"] = fecha.isoformat() if fecha else ""
        # Cambio 334: la misma regla que la bandeja y las acciones de identidad.
        ctx["puede_revalidar_renaper"] = puede_validar_identidad(self.request.user)
        # El contador vive dentro del mismo ``{% if %}`` de la plantilla: para quien no
        # puede validar identidades, contarlo es un COUNT al pedo.
        if ctx["puede_revalidar_renaper"]:
            ctx["pendientes_renaper"] = _pendientes_de_renaper(self.request.user).count()
        return ctx


class RenaperPendientesListView(LoginRequiredMixin, ListView):
    template_name = "programas/becas/revision/renaper_pendientes.html"
    context_object_name = "formularios"
    paginate_by = 50
    orden = ("-creado", "-pk")

    def dispatch(self, request, *args, **kwargs):
        # Cambio 334: la misma puerta que las acciones de identidad. El anónimo sigue
        # yendo al login (``LoginRequiredMixin``); el alcance por fila lo pone
        # ``_pendientes_de_renaper``.
        if request.user.is_authenticated and not puede_validar_identidad(request.user):
            return respuesta_sin_permiso(request, "core:inicio")
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        # Igual que la bandeja de personas: la página se elige sin joins de
        # presentación y se hidrata después (ver ``_pagina_hidratada``).
        queryset = _pendientes_de_renaper(self.request.user).only("pk")
        if self.request.GET.get("fecha"):
            fecha = parse_date(self.request.GET["fecha"])
            if fecha:
                queryset = queryset.filter(
                    creado__gte=_aware_start(fecha),
                    creado__lt=_aware_start(fecha + timedelta(days=1)),
                )
        # Los filtros llegan por GET: solo se aplican si son ids válidos.
        territorial = self.request.GET.get("territorial", "")
        if territorial.isdigit():
            queryset = queryset.filter(relevamiento__territorial_id=int(territorial))
        segmento = self.request.GET.get("segmento", "")
        if segmento.isdigit():
            queryset = queryset.filter(relevamiento__convocatoria__segmento_id=int(segmento))
        return queryset.order_by(*self.orden)

    def paginate_queryset(self, queryset, page_size):
        paginator, page, object_list, is_paginated = super().paginate_queryset(queryset, page_size)
        return (
            paginator,
            page,
            _pagina_hidratada([f.pk for f in object_list], self.orden, duplicados=False),
            is_paginated,
        )

    @staticmethod
    def territoriales_pendientes(base):
        """Opciones del filtro. Los formularios públicos no tienen territorial:
        quedan fuera del selector (antes generaban una opción `None`)."""
        return (
            base.exclude(relevamiento__territorial__isnull=True)
            .values("relevamiento__territorial_id", "relevamiento__territorial__username")
            .distinct()
            .order_by("relevamiento__territorial__username")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Mismo alcance que la tabla: si no, los dos selectores ofrecen territoriales y
        # segmentos de casos que la pantalla no muestra (SEC-06).
        base = _pendientes_de_renaper(self.request.user)
        context["territoriales"] = self.territoriales_pendientes(base)
        # Por relevamiento, no por formulario: filtrar por ``formularios__in=base`` compila
        # a un self-join de programas_formulario consigo misma para leer una columna que el
        # relevamiento ya determina (35 ms -> 6 ms). El conjunto es identico.
        context["segmentos"] = (
            Segmento.objects.filter(convocatorias__relevamientos__in=base.values("relevamiento_id"))
            .distinct()
            .order_by("nombre")
        )
        context["filtros"] = self.request.GET
        return context


@login_required
@requiere(CAP_REVISION_VER)
def revision_formularios(request, relevamiento_pk):
    relevamiento = get_object_or_404(Relevamiento.objects.select_related("convocatoria__segmento"), pk=relevamiento_pk)
    assert_alcance_relevamiento(request.user, relevamiento)

    # Por el manager del modelo, no por ``relevamiento.formularios``: el manager
    # relacionado empareja cada fila con el relevamiento leyendo ``relevamiento_id``, que
    # ``only("pk")`` difiere, y eso dispara una consulta por fila.
    casos = Formulario.objects.filter(relevamiento=relevamiento)
    # Un solo recorrido del relevamiento trae el total y los pendientes: eran dos COUNT
    # sobre las mismas 20.000 filas. Los pendientes son siempre los de todo el
    # relevamiento, con o sin filtro por estado.
    conteos = casos.aggregate(total=Count("pk"), pendientes=Count("pk", filter=Q(estado=Formulario.Estado.ENVIADO)))
    if relevamiento.convocatoria.es_informativa:
        # Análisis #1509: en una informativa no hay cola de revisión.
        conteos["pendientes"] = 0
    formularios = casos.order_by("numero")
    estado = request.GET.get("estado")

    # Sin paginar, un relevamiento de 3.300 casos rendía una sola página con todas las
    # filas y su JSON de respuestas. Se pagina como el resto de las bandejas.
    if estado:
        # Con filtro, lo que se pagina es el subconjunto: lo cuenta el paginador.
        paginador = Paginator(formularios.filter(estado=estado).only("pk"), CASOS_POR_PAGINA)
    else:
        paginador = PaginadorConConteo(formularios.only("pk"), CASOS_POR_PAGINA, total=conteos["total"] or 0)
    pagina = paginador.get_page(request.GET.get("page"))

    return render(
        request,
        "programas/becas/revision/formulario_list.html",
        {
            "relevamiento": relevamiento,
            # ``en_espera_activa``: el listado puede mostrar «Lista de espera» junto
            # al estado sin una consulta por fila (CMP-M1, mapa de estados).
            "formularios": _pagina_hidratada([f.pk for f in pagina], ("numero",), espera=True),
            "page_obj": pagina,
            "paginator": paginador,
            "is_paginated": pagina.has_other_pages(),
            "estados": Formulario.Estado.choices,
            "estado_actual": estado or "",
            "pendientes": conteos["pendientes"] or 0,
        },
    )


@login_required
@requiere(CAP_REVISION_VER, CAP_REVISION_EDITAR)
def formulario_detalle(request, pk):
    formulario = get_object_or_404(
        # ``programa`` lo lee ``motivo_bloqueo_aprobacion``; sin el va una consulta suelta.
        # ``subsegmento`` lo lee ``becas_migas`` para armar la ruta: es un LEFT JOIN
        # más, no una consulta más. ``diseno`` (relación inversa, otro LEFT JOIN)
        # da la versión vigente del formulario para el aviso de «cambió» (#347).
        Formulario.objects.select_related(
            "relevamiento__convocatoria__segmento__programa",
            "relevamiento__convocatoria__subsegmento",
            "relevamiento__convocatoria__diseno",
            "ciudadano",
        )
        # CMP-N1: la posición en la lista de espera viaja en la misma consulta. También si
        # algún caso de la persona tiene la identidad validada, que lee ``sexo_protegido``.
        .annotate(
            posicion_espera=Subquery(_espera_activa(OuterRef("pk")).values("posicion")[:1]),
            persona_validada=Exists(casos_validados_de(OuterRef("ciudadano_id"))),
        ),
        pk=pk,
    )
    assert_alcance_formulario(request.user, formulario)
    # Solo un caso pendiente está «en espera»: uno rechazado con su fila vieja no.
    posicion_espera = formulario.posicion_espera if formulario.estado == Formulario.Estado.ENVIADO else None

    conflicto_pendiente = None
    if formulario.conflicto_duplicado and not formulario.conflicto_resuelto:
        conflicto_pendiente = formulario
    else:
        conflicto_pendiente = formulario.cargas_en_conflicto.filter(conflicto_resuelto=False).first()
    formulario_comparacion = None
    if conflicto_pendiente:
        formulario_comparacion = (
            conflicto_pendiente.duplicado_de if formulario.pk == conflicto_pendiente.pk else conflicto_pendiente
        )

    # #347: la sección editable del apoderado sigue a la foto del caso. Con foto
    # manda la condición del grupo Apoderado: la app de campo lo oculta a los
    # adultos y `campo.aplicar_revision` borra las columnas, así que ofrecerlo
    # acá volvía a cargar —y a crear el legajo de— un apoderado que el
    # formulario no pidió. Sin foto, o por el link (cuyo grupo no tiene
    # condición), se pide a todos (Cambio 67). Un apoderado ya cargado se muestra
    # igual, para no esconder un dato del caso. Se decide **antes** de armar el
    # form: el mismo valor vale para el GET y para el POST, y se lee antes de que
    # `is_valid()` escriba el POST sobre la instancia.
    bloques_completos = respuestas_legibles(formulario)
    tiene_datos_apoderado = any(getattr(formulario, campo) for campo in FormularioRevisionForm.CAMPOS_APODERADO)
    mostrar_apoderado = apoderado_pedido(bloques_completos) or tiene_datos_apoderado
    # Cambio 336: la misma pregunta que la puerta del POST. Quien solo tiene
    # ``revision.ver`` (Referente, Coordinador Regional) ve el caso sin los
    # formularios que le contestarían 403: contacto y duplicado.
    puede_editar_caso = puede(request.user, CAP_REVISION_EDITAR)

    if request.method == "POST":
        if not puede_editar_caso:
            raise PermissionDenied("No tiene permisos para editar este formulario.")
        # Edición de campos de contacto/apoderado con traza por cambio.
        form = FormularioRevisionForm(request.POST, instance=formulario, pide_apoderado=mostrar_apoderado)
        # Solo los campos que el form tiene: sin apoderado, sus columnas no se tocan.
        editables = [campo for campo in FormularioRevisionForm.Meta.fields if campo in form.fields]
        anteriores = {campo: getattr(formulario, campo) for campo in editables}
        if form.is_valid():
            cambios = []
            for campo in editables:
                nuevo = form.cleaned_data[campo]
                if anteriores[campo] != nuevo:
                    cambios.append((FormularioRevisionForm.LABELS[campo], anteriores[campo], nuevo))
            # BEC-24: las cuatro escrituras son una sola edición. Sin la
            # transacción, un fallo en `resolver_ciudadano_offline` —que crea o
            # actualiza el legajo— dejaba las columnas del caso guardadas, las
            # respuestas por clave a medio sincronizar y **sin** traza: el caso
            # quedaba con datos nuevos y el historial diciendo que no pasó nada.
            with transaction.atomic():
                if cambios:
                    # El caso se guarda entero: sin esto se pisaría una edición de respuestas hecha en el medio.
                    formulario.refresh_from_db(
                        fields=["respuestas", "data", "observaciones_carga", "estado"],
                        from_queryset=Formulario.objects.select_for_update(),
                    )
                    form.save()
                    sincronizar_desde_legacy(formulario)  # las respuestas por clave siguen a las columnas
                    resolver_ciudadano_offline(formulario)
                    corregidas = [campo for campo in editables if anteriores[campo] != form.cleaned_data[campo]]
                    llevar_contacto_a_la_ficha(formulario, corregidas)
                    recalcular_observaciones(formulario)
                else:
                    # #347: sin cambios no se reescribe el caso (ni su `modificado`);
                    # «Guardar» solo repara lo que haya quedado a medias: la foto
                    # de un caso anterior, el legajo de un alta cortada o el del
                    # apoderado que todavía no se vinculó.
                    # Se mira antes de sacar la foto: sin foto, el alta está incompleta.
                    incompleta = alta_incompleta(formulario)
                    if not formulario.definicion:
                        sincronizar_desde_legacy(formulario)
                    if incompleta or (formulario.apoderado_dni and not formulario.apoderado_ciudadano_id):
                        resolver_ciudadano_offline(formulario)
                n = registrar_traza(formulario, request.user, cambios)
            if n:
                messages.success(request, f"Caso actualizado ({n} cambio(s) registrado(s)).")
            else:
                messages.info(request, "No hubo cambios para guardar.")
            return redirect(url_del_caso(request, formulario))
    else:
        form = FormularioRevisionForm(instance=formulario, pide_apoderado=mostrar_apoderado)
        if not puede_editar_caso:
            # Los datos de contacto se siguen viendo, pero sin campos que se puedan tocar.
            for campo in form.fields.values():
                campo.disabled = True

    volver_url, volver_label, migas_origen = _origen_del_caso(request, formulario)
    # G1-14: el aviso al ciudadano es el único hecho del circuito que no dejaba
    # rastro. Se lee de las trazas **ya traídas** para la sección «Traza de
    # cambios»: una consulta más por esto sería una consulta por cada caso que se
    # abre, y el panel es informativo.
    trazas = list(formulario.trazas.select_related("editado_por")[:TRAZAS_EN_PANTALLA])
    resultado_aviso = resultado_vigente(formulario, en_espera=posicion_espera is not None)
    ultimo_aviso = next((traza for traza in trazas if traza.campo == CAMPO_TRAZA_AVISO), None)
    return render(
        request,
        "programas/becas/revision/formulario_detalle.html",
        {
            "formulario": formulario,
            "relevamiento": formulario.relevamiento,
            "titulo_caso": f"Caso {formulario.numero}",
            # TIT-9 / DE-3: volver a la pantalla de origen, no siempre al relevamiento.
            "volver_url": volver_url,
            "volver_label": volver_label,
            "migas_origen": migas_origen,
            # El origen viaja en los POST del caso para no perderlo al guardar.
            "next_qs": query_next(request),
            "form": form,
            "mostrar_apoderado": mostrar_apoderado,
            # RED-54: los tres bloques que arma `selectors/revision.py`. Lo que
            # queda en la vista es lo que depende del request —el origen, el
            # `next`, el POST— y lo que no entra en ninguno de los tres.
            **contexto_identidad(formulario, request.user),
            # Cambio 58 (#347): con foto, un solo listado en el orden del formulario
            # que respondio; sin foto, las tres listas historicas por alcance.
            **contexto_respuestas(formulario, bloques_completos),
            **contexto_siis(formulario, request.user),
            "trazas": trazas,
            "importacion": traza_de_importacion(formulario, trazas),
            # G1-14: panel «Aviso al ciudadano». ``resultado_aviso`` vacío = el
            # caso no está resuelto y no hay nada que reenviar.
            "resultado_aviso": resultado_aviso,
            "ultimo_aviso": ultimo_aviso,
            "aviso_por_correo_activo": formulario.relevamiento.confirmar_por_email,
            "puede_reenviar_aviso": puede_editar_caso,
            "puede_editar_caso": puede_editar_caso,
            "puede_editar_respuestas": puede_editar_caso and not motivo_no_editable(formulario),
            # ``conflicto_pendiente`` ya resolvio esta misma pregunta unas lineas arriba.
            "tiene_conflicto_duplicado_pendiente": conflicto_pendiente is not None,
            "conflicto_pendiente": conflicto_pendiente,
            "formulario_comparacion": formulario_comparacion,
            # G1-04 / G1-05: lo que el servidor tuvo que decidir solo cuando
            # entró esta carga de la app. Son las dos cosas que el revisor no
            # podía saber: que la captura llegó después del cierre y qué le
            # faltaba o sobraba a lo que subió el teléfono.
            "observaciones_carga": " ".join(
                linea.strip() for linea in (formulario.observaciones_carga or "").splitlines() if linea.strip()
            ),
            # CMP-N1: en espera no se aprueba desde acá, se promueve desde Cupo.
            "posicion_espera": posicion_espera,
            "puede_ver_cupo": posicion_espera is not None
            and puede_alguna(request.user, [CAP_CUPO_VER, CAP_BENEFICIARIO_VER]),
            # Análisis #1509: sin acciones de resolución ni de SIIS.
            "es_informativo": es_caso_informativo(formulario),
        },
    )


@login_required
@requiere(CAP_REVISION_EDITAR)
def formulario_validar_sis(request, pk):
    formulario = get_object_or_404(
        Formulario.objects.select_related("ciudadano", "relevamiento__convocatoria__segmento__programa"), pk=pk
    )
    assert_alcance_formulario(request.user, formulario)
    if request.method != "POST":
        return redirect(url_del_caso(request, formulario))
    if _programa_sin_siis(formulario):
        messages.error(request, MENSAJE_PROGRAMA_SIN_SIIS)
        return redirect(url_del_caso(request, formulario))

    try:
        validacion = validar_formulario_en_siis(formulario, request.user)
    except ValueError as error:
        messages.error(request, str(error))
        return redirect(url_del_caso(request, formulario))
    if validacion.estado == ValidacionSIS.Estado.OK:
        messages.success(request, "SIIS informo que la persona es compatible.")
    elif validacion.estado == ValidacionSIS.Estado.RECHAZADO:
        messages.warning(request, f"SIIS rechazo la compatibilidad: {validacion.motivo or 'sin motivo informado'}")
    else:
        messages.error(request, validacion.motivo or "No se pudo validar contra SIIS.")
    return redirect(url_del_caso(request, formulario))


@login_required
@requiere(CAP_REVISION_EDITAR)
@require_POST
def formulario_reenviar_aviso(request, pk):
    """Vuelve a mandar el aviso de resolución al ciudadano (G1-14).

    El correo de la resolución se manda una sola vez, en el momento en que el
    técnico aprueba o rechaza, y hasta ahora su resultado se descartaba: cuando
    la persona decía «no me llegó nada» no quedaba ni el registro ni forma de
    reintentarlo sin volver a resolver el caso. El desenlace no lo elige el
    operador —lo dice el estado del caso—, así que el botón no puede mandar
    «aprobado» a alguien rechazado.
    """
    formulario = get_object_or_404(
        Formulario.objects.select_related("relevamiento__convocatoria__segmento", "ciudadano"), pk=pk
    )
    assert_alcance_formulario(request.user, formulario)
    resultado = resultado_vigente(formulario, en_espera=_espera_activa(formulario).exists())
    if not resultado:
        messages.error(request, "El caso todavía no está resuelto: no hay aviso que reenviar.")
    elif not formulario.relevamiento.confirmar_por_email:
        messages.error(request, "El relevamiento tiene apagado el aviso por correo.")
    elif not formulario.email_contacto:
        messages.error(request, "El caso no tiene correo de contacto cargado.")
    elif es_alta_de_oficio(formulario.pk):
        messages.info(request, "A un caso de alta de oficio no se le manda el aviso al ciudadano.")
    elif enviar_aviso_resolucion(
        formulario,
        resultado,
        motivo=formulario.motivo_rechazo or "",
        protocol="https" if request.is_secure() else "http",
        domain=request.get_host(),
        usuario=request.user,
    ):
        messages.success(request, f"Aviso reenviado a {formulario.email_contacto}.")
    else:
        messages.error(request, "No se pudo enviar el aviso. Quedó registrado en la traza del caso.")
    return redirect(url_del_caso(request, formulario))


@login_required
@requiere(CAP_REVISION_EDITAR)
@require_POST
def formulario_enviar_siis(request, pk):
    """Reenvío manual del alta del beneficiario (tras corregir datos o una caída de SIIS)."""
    formulario = get_object_or_404(
        Formulario.objects.select_related("relevamiento__convocatoria__segmento__programa", "ciudadano"), pk=pk
    )
    assert_alcance_formulario(request.user, formulario)
    if _programa_sin_siis(formulario):
        messages.error(request, MENSAJE_PROGRAMA_SIN_SIIS)
    elif formulario.estado != Formulario.Estado.APROBADO:
        messages.error(request, "Solo se informan a SIIS los casos aprobados.")
    else:
        _, nivel, texto = _informar_a_siis(formulario, request.user)
        getattr(messages, nivel)(request, texto)
    return redirect(url_del_caso(request, formulario))


@login_required
@requiere(CAP_REVISION_EDITAR)
@require_POST
def formulario_datos_siis(request, pk):
    """Guarda las correcciones para SIIS en ``datos_siis`` con traza. **No envía**:
    el coordinador revisa el resultado y después reenvía."""
    formulario = get_object_or_404(
        Formulario.objects.select_related("relevamiento__convocatoria__segmento__programa"), pk=pk
    )
    assert_alcance_formulario(request.user, formulario)
    if _programa_sin_siis(formulario):
        messages.error(request, MENSAJE_PROGRAMA_SIN_SIIS)
        return redirect(url_del_caso(request, formulario))
    form = DatosSiisForm(request.POST, actuales=formulario.datos_siis)
    if not form.is_valid():
        # ALR-8: era un aviso flotante por cada campo con error, encimados. Va uno
        # solo que los enumera; el modal no es AJAX, así que no hay dónde ponerlos
        # inline sin reescribir el envío (DA-3 queda para ese cambio).
        detalle = "; ".join(
            f"{form.fields[campo].label if campo in form.fields else 'Datos SIIS'}: {' '.join(errores)}"
            for campo, errores in form.errors.items()
        )
        messages.error(request, f"No se guardaron los datos para SIIS. Revisá: {detalle}")
        return redirect(url_del_caso(request, formulario))
    nuevos = form.como_datos_siis()
    quitar = form.campos_a_quitar()
    # SIIS-17: el merge va adentro de la transacción y sobre la fila releída bajo
    # candado. Leyendo `datos_siis` de la instancia del principio del request, de
    # dos guardados simultáneos el segundo borraba lo del primero sin dejar
    # rastro. Nada de red acá adentro: los catálogos ya se consultaron al validar.
    with transaction.atomic():
        caso = Formulario.objects.select_for_update().get(pk=formulario.pk)
        anteriores = caso.datos_siis if isinstance(caso.datos_siis, dict) else {}
        cambios = [
            (f"Datos SIIS · {form.fields[campo].label}", str(anteriores.get(campo, "")), str(valor))
            for campo, valor in nuevos.items()
            if anteriores.get(campo) != valor
        ]
        cambios += [
            (f"Datos SIIS · {form.fields[campo].label}", str(anteriores[campo]), "(sin corrección)")
            for campo in sorted(quitar)
            if campo in anteriores
        ]
        datos = {**anteriores, **nuevos}
        for campo in quitar:
            datos.pop(campo, None)
        caso.datos_siis = datos
        caso.save(update_fields=["datos_siis", "modificado"])
        registrar_traza(caso, request.user, cambios)
    formulario.datos_siis = caso.datos_siis
    if cambios:
        messages.success(request, "Datos para SIIS guardados. Reenviá el caso para informarlo.")
    else:
        messages.info(request, "No hubo cambios para guardar.")
    return redirect(url_del_caso(request, formulario))


@login_required
@requiere(CAP_REVISION_EDITAR)
@require_GET
def siis_localidades_json(request):
    """Localidades del catálogo de SIIS para el select dependiente de provincia."""
    try:
        provincia = int(request.GET.get("provincia") or 0)
    except ValueError:
        provincia = 0
    try:
        items = catalogo_geografico("localidades")
    except SiisCatalogError as exc:
        return JsonResponse({"localidades": [], "error": str(exc)}, status=503)
    if provincia:
        # SIIS-18: la misma lectura que el armado del payload. Antes se miraban
        # dos de las cuatro claves y, con el `or provincia`, un ítem sin ninguna
        # se daba por bueno: el select ofrecía localidades de otras provincias.
        items = [i for i in items if provincia_de(i) == provincia]
    localidades = [{"id": i["id"], "nombre": i["nombre"]} for i in sorted(items, key=lambda i: i["nombre"])]
    return JsonResponse({"localidades": localidades})


@login_required
@requiere(CAP_REVISION_EDITAR)
@require_GET
def siis_funciones_json(request):
    """Funciones del programa SIIS elegido, para el select dependiente del alta."""
    try:
        programa = int(request.GET.get("programa") or 0)
    except ValueError:
        programa = 0
    if not programa:
        return JsonResponse({"funciones": []})
    try:
        items = funciones_programa(programa)
    except SiisCatalogError as exc:
        return JsonResponse({"funciones": [], "error": str(exc)}, status=503)
    funciones = [{"id": i["id"], "nombre": i["nombre"]} for i in sorted(items, key=lambda i: i["nombre"])]
    return JsonResponse({"funciones": funciones})


@login_required
@_requiere_identidad
def formulario_actualizar_genero(request, pk):
    formulario = get_object_or_404(Formulario.objects.select_related("ciudadano"), pk=pk)
    assert_alcance_formulario(request.user, formulario)
    if request.method != "POST":
        return redirect(url_del_caso(request, formulario))
    dni, genero_anterior = identidad_del_caso(formulario)
    if not dni:
        messages.error(request, "El caso no tiene un DNI cargado.")
        return redirect(url_del_caso(request, formulario))
    if sexo_protegido(formulario):
        messages.info(request, "La identidad de la persona ya fue validada; el sexo es de solo lectura.")
        return redirect(url_del_caso(request, formulario))

    form = CiudadanoGeneroRevisionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Seleccioná un sexo válido.")
        return redirect(url_del_caso(request, formulario))

    genero_nuevo = form.cleaned_data["genero"]
    if genero_anterior == genero_nuevo:
        messages.info(request, "El sexo no cambió.")
        return redirect(url_del_caso(request, formulario))

    etiquetas = dict(Ciudadano.Genero.choices)
    if formulario.ciudadano is None:
        # Todavía sin legajo (link público sin validar): se corrige lo declarado.
        formulario.datos_identificacion = {**formulario.datos_identificacion, "sexo": genero_nuevo}
        formulario.save(update_fields=["datos_identificacion", "modificado"])
    else:
        formulario.ciudadano.genero = genero_nuevo
        formulario.ciudadano.save(update_fields=["genero", "modificado"])
    registrar_traza(
        formulario,
        request.user,
        [("Ciudadano · sexo", etiquetas.get(genero_anterior, "Sin informar"), etiquetas[genero_nuevo])],
    )
    if formulario.validado_renaper:
        messages.success(request, "Sexo guardado.")
    else:
        messages.success(request, "Sexo guardado. Ya podés revalidar con Base de Personas.")
    return redirect(url_del_caso(request, formulario))


@login_required
@requiere(CAP_REVISION_EDITAR)
def formulario_aprobar(request, pk):
    formulario = get_object_or_404(
        Formulario.objects.select_related("relevamiento__convocatoria__segmento__programa"), pk=pk
    )
    assert_alcance_formulario(request.user, formulario)
    if request.method == "POST":
        if _tiene_conflicto_duplicado_pendiente(formulario):
            messages.error(request, "Primero debés resolver el conflicto de cargas duplicadas.")
            return redirect(url_del_caso(request, formulario))
        # CMP-N1 (decisión del usuario): quien está en lista de espera se aprueba
        # promoviéndolo desde Cupo. Aprobarlo acá, con cupo libre, lo pasaba a
        # APROBADO y dejaba su fila de ``ListaEspera`` activa, colgando.
        # Chequeo barato antes de consultar a SIIS; la regla firme la vuelve a
        # mirar ``aprobar_o_poner_en_espera`` bajo el lock del segmento.
        if _espera_activa(formulario).exists():
            messages.error(request, MENSAJE_CASO_EN_ESPERA)
            return redirect(url_del_caso(request, formulario))
        # BEC-14: un doble clic en «Aprobar» llegaba dos veces acá y cada request
        # consultaba a SIIS antes de darse cuenta de que el caso ya no estaba
        # ENVIADO. La relectura es una consulta y evita la segunda consulta
        # externa; la regla firme sigue siendo el lock de ``aprobar_o_poner_en_espera``.
        estado_actual = Formulario.objects.filter(pk=formulario.pk).values_list("estado", flat=True).first()
        if estado_actual != Formulario.Estado.ENVIADO:
            messages.error(request, "El caso ya fue resuelto por otra operación: recargá la pantalla.")
            return redirect(url_del_caso(request, formulario))
        if es_caso_informativo(formulario):
            # Análisis #1509 (RN-I2): antes de consultar a SIIS, que respondería otra cosa
            # («no se consultan en SIIS») a una pregunta que acá no corresponde hacer.
            messages.error(request, CONVOCATORIA_INFORMATIVA)
            return redirect(url_del_caso(request, formulario))
        # Programa que no valida con SIIS: ni consulta ni alta ni avisos de SIIS.
        con_siis = not _programa_sin_siis(formulario)
        try:
            validacion = validar_formulario_en_siis(formulario, request.user) if con_siis else None
            resultado = aprobar_o_poner_en_espera(formulario, request.user)
        except (ValidationError, ValueError) as error:
            messages.error(request, getattr(error, "message", str(error)))
        else:
            # ALR-16: «Aprobar» tenía tres desenlaces que avisaban por separado y se
            # encimaban en pantalla (el resultado, el veredicto de SIIS y el alta del
            # beneficiario). Se juntan en un aviso, en el orden en que se lee, con el
            # nivel del peor resultado: si el alta falló, el aviso entero es un error.
            partes = []
            if resultado == "aprobado":
                partes.append(("success", "Caso aprobado."))
            else:
                segmento = formulario.relevamiento.convocatoria.segmento
                partes.append(
                    ("warning", f"No hay cupo disponible en {segmento.nombre}: se agregó a la lista de espera.")
                )
            # Cambio 81: el veredicto de SIIS no frena la aprobación, pero queda
            # dicho en pantalla para que el revisor sepa con qué aprobó.
            if validacion is None:
                pass
            elif validacion.estado == ValidacionSIS.Estado.RECHAZADO:
                partes.append(
                    (
                        "warning",
                        "SIIS informó que la persona no es compatible: "
                        f"{validacion.motivo or 'sin motivo informado'}. La decisión quedó registrada igual.",
                    )
                )
            elif validacion.estado == ValidacionSIS.Estado.ERROR:
                partes.append(
                    ("warning", "SIIS no respondió y la consulta quedó sin veredicto; el intento quedó registrado.")
                )
            if resultado == "aprobado" and con_siis:
                # Alta del beneficiario en SIIS: solo quien quedó APROBADO con cupo.
                # Quien cae en lista de espera todavía no es beneficiario.
                partes.append(_informar_a_siis(formulario, request.user)[1:])
            _aviso_unico(request, partes)
            # Aviso al ciudadano (Cambio 44). Va acá y no dentro de
            # ``aprobar_o_poner_en_espera``: el servicio es ``@transaction.atomic``
            # y un rollback dejaría el correo enviado sin forma de retractarlo.
            # ``resultado`` distingue los dos desenlaces de "Aprobar": mandar
            # «fuiste aprobado» le mentiría a quien cayó en lista de espera.
            enviar_aviso_resolucion(
                formulario,
                resultado,
                usuario=request.user,
                protocol="https" if request.is_secure() else "http",
                domain=request.get_host(),
            )
    return redirect(url_del_caso(request, formulario))


@login_required
@requiere(CAP_REVISION_EDITAR)
def formulario_resolver_duplicado(request, pk):
    formulario = get_object_or_404(Formulario, pk=pk, conflicto_duplicado=True)
    assert_alcance_formulario(request.user, formulario)
    if request.method != "POST" or formulario.conflicto_resuelto:
        return redirect(url_del_caso(request, formulario))

    decision = request.POST.get("decision")
    with transaction.atomic():
        formulario = Formulario.objects.select_for_update().get(pk=formulario.pk)
        previo = Formulario.objects.select_for_update().filter(pk=formulario.duplicado_de_id).first()
        if previo is None:
            messages.error(request, "No se encontró la carga anterior vinculada.")
            return redirect(url_del_caso(request, formulario))
        # Las dos guardas de arriba —``conflicto_resuelto`` y el estado— se
        # miraron sobre una lectura sin candado. Se rehacen acá, con las dos
        # filas bloqueadas, porque entre una y otra pudo resolverse el conflicto
        # desde otra pestaña o aprobarse el caso desde la revisión.
        if formulario.conflicto_resuelto:
            messages.error(request, "El conflicto ya lo resolvió otro usuario.")
            return redirect(url_del_caso(request, formulario))

        # Ninguna de las dos ramas manda el aviso del Cambio 44, y es deliberado:
        # las dos cargas son de la MISMA persona en el mismo relevamiento, asi que
        # el rechazo de una es limpieza de un duplicado, no la resolucion de su
        # inscripcion. La carga que sobrevive queda ENVIADO y cuando se resuelva
        # --aprobada, en espera o rechazada-- ahi si recibe el correo que
        # corresponde. Avisar aca le diria "no fue aprobada" a alguien cuyo tramite
        # sigue abierto.
        if decision == "conservar_previo":
            if formulario.estado != Formulario.Estado.ENVIADO:
                messages.error(request, "Esta carga ya fue resuelta y no puede descartarse desde aquí.")
                return redirect(url_del_caso(request, formulario))
            estado_anterior = formulario.estado
            formulario.estado = Formulario.Estado.RECHAZADO
            formulario.motivo_rechazo = f"Carga duplicada del Formulario {previo.numero}."
            formulario.conflicto_resuelto = True
            formulario.save(update_fields=["estado", "motivo_rechazo", "conflicto_resuelto", "modificado"])
            registrar_traza(
                formulario,
                request.user,
                [("Conflicto DNI", estado_anterior, f"Se conservó el caso {previo.numero}")],
            )
            cerrar_espera_activa(formulario, request.user, "carga duplicada descartada")
            messages.success(request, f"Se conservó el caso {previo.numero} y se descartó esta carga duplicada.")
        elif decision == "conservar_actual":
            if previo.estado != Formulario.Estado.ENVIADO:
                messages.error(request, "La carga anterior ya fue procesada y no puede reemplazarse desde aquí.")
                return redirect(url_del_caso(request, formulario))
            previo.estado = Formulario.Estado.RECHAZADO
            previo.motivo_rechazo = f"Reemplazado por la carga duplicada del Formulario {formulario.numero}."
            previo.save(update_fields=["estado", "motivo_rechazo", "modificado"])
            formulario.conflicto_resuelto = True
            formulario.save(update_fields=["conflicto_resuelto", "modificado"])
            registrar_traza(
                previo,
                request.user,
                [("Conflicto DNI", "ENVIADO", f"Reemplazado por el caso {formulario.numero}")],
            )
            cerrar_espera_activa(previo, request.user, "carga duplicada descartada")
            registrar_traza(formulario, request.user, [("Conflicto DNI", "PENDIENTE", "Carga conservada")])
            messages.success(request, f"Se conservó esta carga y se descartó el caso {previo.numero}.")
        else:
            messages.error(request, "Seleccioná qué carga querés conservar.")
    return redirect(url_del_caso(request, formulario))


@login_required
@requiere(CAP_REVISION_EDITAR)
def formulario_rechazar(request, pk):
    formulario = get_object_or_404(
        Formulario.objects.select_related("relevamiento__convocatoria__segmento__programa"), pk=pk
    )
    assert_alcance_formulario(request.user, formulario)
    if request.method == "POST":
        if _tiene_conflicto_duplicado_pendiente(formulario):
            messages.error(request, "Primero debés resolver el conflicto de cargas duplicadas.")
            return redirect(url_del_caso(request, formulario))
        # Simetria con la aprobacion, que corta en ``aprobar_o_poner_en_espera``.
        # Sin esta guarda un doble clic rechazaba dos veces --y desde el Cambio 44
        # mandaba dos correos-- y un POST armado a mano podia rechazar a un
        # beneficiario ya APROBADO, liberandole el cupo y avisandole que no fue
        # aprobado.
        if formulario.estado != Formulario.Estado.ENVIADO:
            messages.error(request, "Solo se pueden rechazar casos pendientes de resolución.")
            return redirect(url_del_caso(request, formulario))
        if es_caso_informativo(formulario):
            # Análisis #1509: en una informativa no hay resolución (ni el correo de rechazo).
            messages.error(request, CONVOCATORIA_INFORMATIVA)
            return redirect(url_del_caso(request, formulario))
        motivo = (request.POST.get("motivo") or "").strip()
        if not motivo:
            messages.error(request, "Debés indicar el motivo del rechazo.")
            return redirect(url_del_caso(request, formulario))
        # BEC-09: un caso que no se puede consultar en SIIS —sin ciudadano con DNI,
        # o de un segmento sin programa vinculado— igual se puede rechazar. Antes el
        # `ValueError` cortaba acá: el caso quedaba ENVIADO para siempre y
        # `relevamiento_terminar` no podía cerrar nunca su relevamiento. Es la misma
        # línea del Cambio 34: un error de consulta no impide documentar la decisión
        # local, que es lo único que el rechazo registra.
        validacion = None
        motivo_sin_consulta = ""
        # Programa que no valida con SIIS: no se consulta y no queda traza de SIIS.
        if not _programa_sin_siis(formulario):
            try:
                validacion = validar_formulario_en_siis(formulario, request.user)
            except ValueError as error:
                motivo_sin_consulta = str(error)
        estado_anterior = formulario.estado
        with transaction.atomic():
            # La guarda de arriba mira un caso leído antes de consultar a SIIS:
            # en esa ventana otro request (o el proceso masivo) puede aprobarlo.
            # Sin candado, este rechazo pisaba esa aprobación —le liberaba el
            # cupo y le mandaba el correo de «no fue aprobado»— sin dejar rastro
            # de que había algo que pisar. Se relee el estado bajo candado y se
            # decide con ese, no con el de hace un rato.
            estado_actual = (
                Formulario.objects.select_for_update().filter(pk=formulario.pk).values_list("estado", flat=True).first()
            )
            pisaria_otra_resolucion = estado_actual != Formulario.Estado.ENVIADO
            if not pisaria_otra_resolucion:
                formulario.estado = Formulario.Estado.RECHAZADO
                formulario.motivo_rechazo = motivo
                formulario.save(update_fields=["estado", "motivo_rechazo", "modificado"])
                cambios = [("estado", estado_anterior, f"RECHAZADO: {motivo}")]
                if motivo_sin_consulta:
                    cambios.append(("Consulta SIIS", "No se pudo consultar", motivo_sin_consulta))
                registrar_traza(formulario, request.user, cambios)
                # Rechazado sale de la lista de espera: si no, seguía ocupando un
                # lugar y se lo podía promover a APROBADO desde Cupo.
                cerrar_espera_activa(formulario, request.user, "caso rechazado")
        if pisaria_otra_resolucion:
            messages.error(request, "Otro usuario resolvió este caso mientras lo rechazabas. No se cambió nada.")
            return redirect(url_del_caso(request, formulario))
        # Aviso al ciudadano (Cambio 44), con el motivo textual tal como lo
        # escribió el técnico (decisión del cliente). Si el correo falla, el
        # rechazo ya quedó firme: el servicio loguea y devuelve False.
        enviar_aviso_resolucion(
            formulario,
            "rechazado",
            motivo=motivo,
            usuario=request.user,
            protocol="https" if request.is_secure() else "http",
            domain=request.get_host(),
        )
        if motivo_sin_consulta:
            messages.warning(request, f"No se pudo consultar SIIS: {motivo_sin_consulta} Quedó en la traza del caso.")
        # `validacion and`: el `ValueError` puede llegar con el mensaje vacío, y ahí
        # `motivo_sin_consulta` es falsy pero `validacion` sigue en `None`. Sin la
        # guarda eso era un `AttributeError` **después** de commitear el rechazo: el
        # caso quedaba rechazado y el operador veía un 500.
        elif validacion and validacion.estado == ValidacionSIS.Estado.ERROR:
            messages.warning(request, "SIIS no respondió correctamente; quedó registrado para reintentar.")
        messages.success(request, "Caso rechazado.")
    return redirect(url_del_caso(request, formulario))


@login_required
@_requiere_identidad
def formulario_revalidar_renaper(request, pk):
    formulario = get_object_or_404(Formulario.objects.select_related("ciudadano"), pk=pk)
    assert_alcance_formulario(request.user, formulario)
    if request.method != "POST":
        return redirect(url_del_caso(request, formulario))
    if not gran_base_activa():
        # Cambio 57: apagada por configuración mientras el servicio no responde.
        messages.error(
            request,
            "Base de Personas está desactivada por configuración. Usá «Validar contra el padrón» "
            "o la validación manual.",
        )
        return redirect(url_del_caso(request, formulario))
    ciudadano = formulario.ciudadano
    dni, sexo = identidad_del_caso(formulario)
    if not dni:
        messages.error(request, "El caso no tiene un DNI cargado para revalidar.")
        return redirect(url_del_caso(request, formulario))
    if sexo not in ("F", "M"):
        messages.error(request, "Completá el sexo F o M antes de consultar Base de Personas.")
        return redirect(url_del_caso(request, formulario))
    resultado = consultar_persona(dni, sexo)
    if not resultado.get("success"):
        mensaje = resultado.get("error") or "Base de Personas no pudo validar a la persona."
        messages.error(request, mensaje)
        return redirect(url_del_caso(request, formulario))

    datos = resultado.get("data") or {}
    estado_anterior = formulario.get_origen_validacion_display() if formulario.validado_renaper else "Pendiente"
    if ciudadano is None:
        if not (datos.get("nombre") and datos.get("apellido")):
            messages.error(request, "Base de Personas respondió sin nombre y apellido: no alcanza para validar.")
            return redirect(url_del_caso(request, formulario))
        with transaction.atomic():
            acreditar_caso_sin_legajo(
                formulario,
                request.user,
                Formulario.OrigenValidacion.PERSONAS,
                {campo: datos.get(campo) for campo in ("nombre", "apellido", "fecha_nacimiento")},
                ("Base de Personas", estado_anterior, "Validado"),
            )
        messages.success(request, "Identidad revalidada correctamente con Base de Personas.")
        return redirect(url_del_caso(request, formulario))
    cambios = []
    nuevos = {
        "nombre": datos.get("nombre") or ciudadano.nombre,
        "apellido": datos.get("apellido") or ciudadano.apellido,
        "genero": datos.get("sexo") or datos.get("genero") or ciudadano.genero,
    }
    fecha = datos.get("fecha_nacimiento")
    if isinstance(fecha, str):
        try:
            fecha = parse_date(fecha)
        except ValueError:
            fecha = None
    if fecha:
        nuevos["fecha_nacimiento"] = fecha

    with transaction.atomic():
        campos_actualizados = []
        for campo, nuevo in nuevos.items():
            anterior = getattr(ciudadano, campo)
            if anterior != nuevo:
                setattr(ciudadano, campo, nuevo)
                campos_actualizados.append(campo)
                cambios.append((f"Ciudadano · {campo}", anterior, nuevo))
        if campos_actualizados:
            ciudadano.save(update_fields=[*campos_actualizados, "modificado"])
        if not formulario.validado_renaper or formulario.origen_validacion != Formulario.OrigenValidacion.PERSONAS:
            formulario.validado_renaper = True
            # La Gran Base es la fuente oficial: manda sobre el padrón (RN-6).
            formulario.origen_validacion = Formulario.OrigenValidacion.PERSONAS
            formulario.save(update_fields=["validado_renaper", "origen_validacion", "modificado"])
            cambios.append(("Base de Personas", estado_anterior, "Validado"))
        registrar_traza(formulario, request.user, cambios)

    messages.success(request, "Identidad revalidada correctamente con Base de Personas.")
    return redirect(url_del_caso(request, formulario))


@login_required
@_requiere_identidad
def formulario_validar_padron(request, pk):
    """Valida la identidad de un caso pendiente contra el padrón de su
    convocatoria (Cambio 57). Es lo mismo que hace el cruce automático al
    subir el padrón, para un caso puntual: sirve cuando el padrón se corrigió
    después, o cuando la Gran Base está apagada y el caso entró como manual."""
    formulario = get_object_or_404(Formulario.objects.select_related("ciudadano", "relevamiento__convocatoria"), pk=pk)
    assert_alcance_formulario(request.user, formulario)
    if request.method != "POST":
        return redirect(url_del_caso(request, formulario))
    if formulario.validado_renaper:
        messages.error(request, "La identidad de este caso ya está validada.")
        return redirect(url_del_caso(request, formulario))
    ciudadano = formulario.ciudadano
    dni, sexo = identidad_del_caso(formulario)
    if not dni:
        messages.error(request, "El caso necesita un DNI para buscarlo en el padrón.")
        return redirect(url_del_caso(request, formulario))
    fila = fila_padron(formulario.relevamiento, dni, sexo)
    if fila is None:
        messages.error(request, f"El DNI {dni} no figura en el padrón de la convocatoria con ese sexo.")
        return redirect(url_del_caso(request, formulario))
    if not fila.tiene_identidad:
        messages.error(
            request,
            "La persona figura en el padrón pero sin nombre y apellido: subí un padrón con esos datos o validá a mano.",
        )
        return redirect(url_del_caso(request, formulario))

    validada = ("Validación de identidad", "Pendiente", "Validada por padrón")
    if ciudadano is None:
        with transaction.atomic():
            acreditar_caso_sin_legajo(
                formulario,
                request.user,
                Formulario.OrigenValidacion.PADRON,
                {
                    "nombre": fila.nombre,
                    "apellido": fila.apellido,
                    "fecha_nacimiento": fila.fecha_nacimiento,
                    "localidad_id": fila.localidad_id,
                },
                validada,
            )
        messages.success(request, "Identidad validada contra el padrón de la convocatoria.")
        return redirect(url_del_caso(request, formulario))

    with transaction.atomic():
        cambios = [validada]
        actualizados = []
        for campo, valor in (
            ("nombre", fila.nombre),
            ("apellido", fila.apellido),
            ("fecha_nacimiento", fila.fecha_nacimiento),
            ("localidad", fila.localidad),
        ):
            if valor and not getattr(ciudadano, campo):
                setattr(ciudadano, campo, valor)
                actualizados.append(campo)
                cambios.append((f"Ciudadano · {campo}", "", str(valor)))
        if actualizados:
            ciudadano.save(update_fields=[*actualizados, "modificado"])
        formulario.validado_renaper = True
        formulario.origen_validacion = Formulario.OrigenValidacion.PADRON
        formulario.save(update_fields=["validado_renaper", "origen_validacion", "modificado"])
        registrar_traza(formulario, request.user, cambios)
    messages.success(request, "Identidad validada contra el padrón de la convocatoria.")
    return redirect(url_del_caso(request, formulario))


@login_required
@_requiere_identidad
def formulario_forzar_identidad(request, pk):
    """Marca la identidad como validada a mano, con motivo y traza.

    Base de Personas no siempre puede validar a alguien que existe: el DNI no
    figura en la fuente, la fuente no responde, o la persona quedó fuera del
    padrón que expone. Como ``motivo_bloqueo_aprobacion`` exige identidad
    validada, sin esta salida el caso no se puede resolver nunca.

    No inventa datos: no toca nombre, apellido, fecha de nacimiento ni sexo
    —eso sigue siendo lo que cargó el territorial o la persona— y deja marcado
    que la validación fue manual, para que el dato no se lea como si lo hubiera
    devuelto la fuente.
    """
    formulario = get_object_or_404(Formulario.objects.select_related("ciudadano"), pk=pk)
    assert_alcance_formulario(request.user, formulario)
    if request.method != "POST":
        return redirect(url_del_caso(request, formulario))
    if formulario.validado_renaper:
        messages.error(request, "La identidad de este caso ya está validada.")
        return redirect(url_del_caso(request, formulario))
    if not identidad_del_caso(formulario)[0]:
        messages.error(request, "El caso necesita un DNI antes de validar la identidad.")
        return redirect(url_del_caso(request, formulario))

    form = ForzarIdentidadForm(request.POST)
    if not form.is_valid():
        messages.error(request, next(iter(form.errors.values()))[0])
        return redirect(url_del_caso(request, formulario))

    motivo = form.cleaned_data["motivo"]
    with transaction.atomic():
        formulario.validado_renaper = True
        formulario.identidad_forzada = True
        formulario.identidad_forzada_motivo = motivo
        formulario.origen_validacion = Formulario.OrigenValidacion.FORZADA
        formulario.save(
            update_fields=[
                "validado_renaper",
                "identidad_forzada",
                "identidad_forzada_motivo",
                "origen_validacion",
                "modificado",
            ]
        )
        # Un caso del link sin legajo lo crea acá, con lo declarado que el operador da por bueno.
        if not formulario.ciudadano_id:
            resolver_ciudadano_offline(formulario)
        registrar_traza(
            formulario,
            request.user,
            [("Validación de identidad", "Pendiente", f"Validada manualmente — {motivo}")],
        )
    messages.warning(
        request,
        "Identidad validada manualmente. Queda registrado en la traza junto con el motivo.",
    )
    return redirect(url_del_caso(request, formulario))


# Estados desde los que se puede cerrar la revisión: el campo ya está cerrado,
# sea porque alguien finalizó el relevamiento o porque se venció la fecha. A
# EN_REVISION solo se llega por fecha (decisión del PM, 27/08/2026): no hay
# forma manual de marcar un relevamiento «en revisión», así que terminar
# también tiene que poder hacerse desde FINALIZADO o el cierre quedaría
# esperando el vencimiento.
ESTADOS_TERMINABLES = (Relevamiento.Estado.FINALIZADO, Relevamiento.Estado.EN_REVISION)


@login_required
@requiere(CAP_REVISION_EDITAR)
def relevamiento_terminar(request, pk):
    rel = get_object_or_404(Relevamiento.objects.select_related("convocatoria__segmento"), pk=pk)
    assert_alcance_relevamiento(request.user, rel)
    if request.method == "POST":
        if rel.estado not in ESTADOS_TERMINABLES:
            messages.error(request, "Solo se puede terminar un relevamiento finalizado o en revisión.")
        elif rel.convocatoria.es_informativa:
            # Análisis #1509 (RF-6): en una convocatoria informativa los casos no se
            # resuelven, así que ninguno queda «sin revisar».
            _terminar(rel)
            messages.success(request, "Relevamiento terminado.")
        else:
            # BEC-10 (decisión D-B10): un caso en lista de espera **ya está
            # revisado**. Entró, se le miró el cupo y no había: queda esperando
            # una baja o una ampliación, que no dependen de la revisión. Contado
            # como pendiente —sigue en ENVIADO— el relevamiento no se podía
            # terminar nunca, y el cierre por vencimiento tampoco lo destraba.
            sin_revisar = rel.formularios.filter(estado=Formulario.Estado.ENVIADO)
            en_espera = sin_revisar.filter(lista_espera__promovido=False).distinct().count()
            pendientes = sin_revisar.exclude(lista_espera__promovido=False).count()
            if pendientes:
                aclaracion = f" ({en_espera} en lista de espera no cuentan)" if en_espera else ""
                messages.error(request, f"Quedan {pendientes} caso(s) sin revisar{aclaracion}.")
            else:
                _terminar(rel)
                messages.success(request, "Relevamiento terminado.")
    return redirect("becas:revision_formularios", relevamiento_pk=rel.pk)


def _terminar(rel):
    rel.estado = Relevamiento.Estado.TERMINADO
    rel.cerrado_automaticamente_en = None
    rel.save(update_fields=["estado", "cerrado_automaticamente_en", "modificado"])
