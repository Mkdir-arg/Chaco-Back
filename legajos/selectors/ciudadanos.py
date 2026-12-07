from django.core.cache import cache
from django.db.models import Count, Q
from django.utils import timezone

from core.edad import edad_en_anios
from core.utils_fechas import fecha_local
from programas.models import DerivacionPrograma, InscripcionPrograma, Programa

from ..models import AlertaCiudadano, Ciudadano, LegajoAtencion
from ..services import SolapasService


def buscar_ciudadanos_rapido(q):
    """
    Búsqueda rápida para el header del backoffice.
    - Input numérico: busca por DNI exacto.
    - Input texto (≥3 chars): busca por nombre o apellido (icontains).
    Retorna máximo 10 ciudadanos activos con datos para el dropdown.
    """
    q = q.strip()
    if not q:
        return []

    qs = Ciudadano.objects.filter(activo=True)

    if q.isdigit():
        qs = qs.filter(dni=q)
    elif len(q) >= 3:
        qs = qs.filter(Q(nombre__icontains=q) | Q(apellido__icontains=q))
    else:
        return []

    hoy = timezone.localdate()
    resultados = []
    for c in qs.order_by("apellido", "nombre")[:10]:
        edad = edad_en_anios(c.fecha_nacimiento, hoy)
        resultados.append(
            {
                "id": c.pk,
                "nombre": c.nombre,
                "apellido": c.apellido,
                "dni": c.dni,
                "edad": edad,
                "foto_url": c.foto.url if c.foto else None,
            }
        )
    return resultados


def get_ciudadanos_queryset(search=""):
    queryset = Ciudadano.objects.filter(activo=True)
    if search:
        queryset = queryset.filter(
            Q(dni__icontains=search) | Q(nombre__icontains=search) | Q(apellido__icontains=search)
        )
    return queryset.only("id", "nombre", "apellido", "dni", "genero", "creado").order_by("apellido", "nombre")


def get_ciudadano_unico_de_busqueda(search=""):
    """El id del único ciudadano activo que responde a la búsqueda, o ``None``.

    Sin texto, con 0 o con 2 o más coincidencias no hay «único». Se lee con ``[:2]``: alcanza
    para distinguir 1 de varios sin contar el padrón entero.
    """
    if not (search or "").strip():
        return None
    ids = list(get_ciudadanos_queryset(search).values_list("pk", flat=True)[:2])
    return ids[0] if len(ids) == 1 else None


def _build_ciudadanos_dashboard_metrics(total_ciudadanos=None):
    totales_inscripciones = InscripcionPrograma.objects.aggregate(
        total=Count("id"),
        activas=Count(
            "id",
            filter=Q(estado__in=[InscripcionPrograma.Estado.ACTIVO, InscripcionPrograma.Estado.EN_SEGUIMIENTO]),
        ),
        hoy=Count("id", filter=Q(fecha_inscripcion=timezone.localdate())),
    )
    total_inscripciones_activas = totales_inscripciones["activas"]
    total_inscripciones = totales_inscripciones["total"]
    tasa_adherencia = round((total_inscripciones_activas / total_inscripciones * 100) if total_inscripciones > 0 else 0)

    return {
        "total_ciudadanos": (
            total_ciudadanos if total_ciudadanos is not None else Ciudadano.objects.filter(activo=True).count()
        ),
        "legajos_activos": total_inscripciones_activas,
        "alertas_criticas": AlertaCiudadano.objects.filter(activa=True).count(),
        "seguimientos_hoy": totales_inscripciones["hoy"],
        "tasa_adherencia": tasa_adherencia,
        "casos_alto_riesgo": DerivacionPrograma.objects.filter(
            estado=DerivacionPrograma.Estado.PENDIENTE,
            urgencia=DerivacionPrograma.Urgencia.ALTA,
        ).count(),
    }


def get_ciudadanos_dashboard_metrics(total_ciudadanos=None):
    # ~6 COUNTs globales por cada página del listado: cache corto compartido.
    return cache.get_or_set(
        "legajos:ciudadanos_dashboard_metrics",
        lambda: _build_ciudadanos_dashboard_metrics(total_ciudadanos),
        60,
    )


def build_ciudadano_detail_context(ciudadano, user=None, entregas_page=None):

    from core.rbac import puede

    puede_ver_sensible = puede(user, "ciudadano.sensible")

    # Las alertas se generan por señal (al guardar legajos/contactos) y por el
    # comando periódico `generar_alertas`; la vista de detalle solo las lee.

    # Las inscripciones del ciudadano se leen UNA vez: acompañamientos, historial y línea
    # de tiempo son tres recortes del mismo conjunto y antes eran tres consultas iguales
    # con distinto WHERE. Son unas pocas filas por persona.
    # Por el manager relacionado, no por ``filter(ciudadano=...)``: así Django deja cada
    # fila apuntando al ciudadano que ya está en memoria, y ``InscripcionPrograma.__str__``
    # (que lee ``self.ciudadano.nombre_completo``) deja de releerlo de la base.
    inscripciones = list(
        ciudadano.inscripciones_programas.select_related("programa", "responsable").order_by("-fecha_inscripcion")
    )
    ESTADOS_VIGENTES = (InscripcionPrograma.Estado.ACTIVO, InscripcionPrograma.Estado.EN_SEGUIMIENTO)
    acompanamientos = [
        inscripcion
        for inscripcion in inscripciones
        if inscripcion.programa.tipo == Programa.TipoPrograma.ACOMPANAMIENTO_SOCIAL
        and inscripcion.estado in ESTADOS_VIGENTES
    ]

    # El mismo queryset alimenta el badge y la lista de la pantalla: el badge lo evalúa con
    # len(), así que la plantilla lo encuentra ya cacheado y el COUNT aparte desaparece.
    # Tiene que ser el MISMO objeto, no un clon: cualquier .filter() posterior pierde el caché.
    #
    # D-11 / SEC-11: el tipo y el mensaje de la alerta son dato sensible, igual que en las
    # APIs JSON (`alertas_ciudadano_api`), el preview del navbar y el WebSocket. La solapa
    # del detalle se renderiza del lado del servidor, así que el corte va acá: sin
    # `ciudadano.sensible` el queryset es `none()` —no consulta— y con él se quedan vacíos
    # el panel, el badge de la solapa y los tres contadores del encabezado.
    alertas_activas = (
        ciudadano.alertas.filter(activa=True).order_by("prioridad", "-creado")
        if puede_ver_sensible
        else AlertaCiudadano.objects.none()
    )

    # BEC-23: la solapa Becas del legajo oculta los casos del link público a quien no
    # tiene RN-P13 y muestra el resto (el legajo es transversal).
    resumen_becas = SolapasService.obtener_resumen_becas_ciudadano(ciudadano, user=user)
    todas_las_solapas = SolapasService.obtener_solapas_ciudadano(
        ciudadano, resumen_becas=resumen_becas, alertas_activas=alertas_activas, user=user
    )
    # La solapa «Alertas» es estática: aparece siempre, con alertas o sin ellas. Sin la
    # capacidad no hay nada que mostrar adentro, así que tampoco se dibuja el botón.
    solapas = [
        solapa
        for solapa in todas_las_solapas
        if solapa["id"] != "legajos"
        and "ACOMPANAMIENTO" not in solapa["id"]
        and (puede_ver_sensible or solapa["id"] != "alertas")
    ]
    programas_activos = [solapa["inscripcion"] for solapa in todas_las_solapas if "inscripcion" in solapa]

    context = {
        "puede_ver_sensible": puede_ver_sensible,
        "legajos": LegajoAtencion.objects.none(),
        "acompanamientos": acompanamientos,
        "acompanamientos_activos_count": len(acompanamientos),
        "solapas": solapas,
        "programas_activos": programas_activos,
    }
    context["solapas_programas"] = [s for s in context["solapas"] if not s["estatica"]]

    # Cambio 629: la solapa «Entregas de insumos» existe solo para quien tiene una capacidad de stock; el servicio
    # entrega la página ya resuelta en texto (qué lugar se nombra lo decide el alcance, no el template).
    if any(solapa["id"] == "entregas_insumos" for solapa in solapas):
        from programas.services.stock_legajo import entregas_del_legajo

        context["entregas_insumos"] = entregas_del_legajo(user, ciudadano, entregas_page)

    # --- Becas (issue #80): tab embebida, contenido con prefijo para evitar colisiones ---
    if any(solapa["id"] == "becas" for solapa in context["solapas_programas"]):
        context["becas_formularios"] = resumen_becas["formularios"]
        context["becas_estado_texto"] = resumen_becas["estado_texto"]
        context["becas_estado_color"] = resumen_becas["estado_color"]
        context["becas_segmento_nombre"] = resumen_becas["segmento_nombre"]
        context["becas_fecha_envio"] = resumen_becas["fecha_envio"]
        context["becas_Formulario"] = resumen_becas["Formulario"]

    # Historial de programas: inscripciones que ya no están vigentes
    ESTADOS_CERRADOS = (
        InscripcionPrograma.Estado.CERRADO,
        InscripcionPrograma.Estado.SUSPENDIDO,
        InscripcionPrograma.Estado.DADO_DE_BAJA,
    )
    context["historial_programas"] = [
        inscripcion for inscripcion in inscripciones if inscripcion.estado in ESTADOS_CERRADOS
    ]

    # --- Instituciones vinculadas (vía legajos) ---
    context["instituciones_ciudadano"] = []

    # G1-01 fase 2: acá se armaba `conversaciones_ciudadano` (últimas 20 conversaciones
    # por DNI) para la solapa «Conversaciones» del detalle. La solapa y la consulta se
    # fueron con el apagado de la app.

    # --- Derivaciones ---
    derivaciones_ciudadano = list(
        ciudadano.derivaciones_programas.select_related("programa_origen", "programa_destino", "derivado_por").order_by(
            "-creado"
        )[:20]
    )
    context["derivaciones_ciudadano"] = derivaciones_ciudadano

    # --- Alertas ---
    context["alertas_ciudadano"] = alertas_activas

    # --- Línea de tiempo ---
    linea = []

    for ins in inscripciones[:20]:
        linea.append(
            {
                "fecha": ins.fecha_inscripcion,
                "icono": "user-plus",
                "color_hex": ins.programa.color or "#3B82F6",
                "titulo": f"Inscripción a {ins.programa.nombre}",
                "descripcion": ins.get_estado_display(),
            }
        )

    for deriv in derivaciones_ciudadano[:10]:
        linea.append(
            {
                # `fecha_local` y no `.date()`: `creado` está en UTC, así que una
                # derivación de las 22:00 figuraba con la fecha de mañana (BEC-18).
                "fecha": fecha_local(deriv.creado),
                "icono": "share-nodes",
                "color_hex": "#F97316",
                "titulo": f"Derivación a {deriv.programa_destino.nombre}",
                "descripcion": deriv.get_estado_display(),
            }
        )

    linea.sort(key=lambda x: x["fecha"], reverse=True)
    context["linea_tiempo"] = linea[:50]
    return context
