"""Helpers de dominio del Programa Becas (épica #69 / análisis #70).

Funciones puras sobre los modelos de Becas. La autorización combinada con el
RBAC (admin vs coordinador con alcance) vive en ``programas.services.autorizacion``.
"""

from django.db import models, transaction

# RED-09 (segunda parte): el helper se mudó a ``core.db`` —lo necesitan también
# ``legajos`` y ``users``, que no pueden importar un servicio de ``programas``—.
# Se reexporta desde acá porque media docena de módulos ya lo importaban de este
# nombre; borrar el reexport es un cambio aparte, no el de la mudanza.
from core.db import q_uuid_en_texto
from legajos.models import Ciudadano
from programas.models import (
    AsignacionCoordinador,
    CanalFormulario,
    Formulario,
    OrigenRequisito,
    PreguntaGlobal,
    Relevamiento,
    RequisitoNativo,
    Segmento,
    TipoCampo,
)
from programas.services.foto_campos import repetibles_de, todos_los_campos


def _filtro_canal(canal):
    """Un requisito se pide en su canal o en ambos (Cambio 58, D14)."""
    if not canal:
        return models.Q()
    return models.Q(canal=CanalFormulario.AMBOS) | models.Q(canal=canal)


def get_campos_formulario(convocatoria, canal=None):
    """Devuelve ``(globales, requisitos)`` para renderizar el formulario.

    - ``globales``: ``PreguntaGlobal`` activas, ordenadas (RN-31). Solo las de
      origen *pregunta*: los campos vinculados al legajo (Datos personales,
      Contacto, Apoderado; Cambio 58) siguen rindiéndose como bloques fijos
      hasta que el diseño por convocatoria los consuma.
    - ``requisitos``: ``RequisitoNativo`` del programa del segmento (los heredan
      todos sus segmentos), del segmento (subsegmento=None) y, si la convocatoria
      tiene subsegmento, también los del subsegmento (herencia; RN-32).
    - ``canal``: ``CanalFormulario.APP`` o ``LINK`` filtra lo que no se pide en
      ese canal; ``None`` devuelve todo.
    """
    globales = (
        PreguntaGlobal.objects.filter(activo=True, origen=OrigenRequisito.PREGUNTA)
        .filter(_filtro_canal(canal))
        .select_related("grupo")
        .order_by("orden", "id")
    )
    requisitos = (
        RequisitoNativo.objects.filter(filtro_requisitos_convocatoria(convocatoria))
        .filter(_filtro_canal(canal))
        .order_by("orden", "id")
    )
    return globales, requisitos


def filtro_requisitos_convocatoria(convocatoria):
    """La herencia de requisitos nativos de una convocatoria (RN-32), como
    ``Q``: los del programa del segmento, los del segmento (sin subsegmento) y,
    si la convocatoria tiene, los de su subsegmento."""
    filtros = models.Q(segmento_id=convocatoria.segmento_id, subsegmento__isnull=True)
    if convocatoria.subsegmento_id:
        filtros |= models.Q(subsegmento_id=convocatoria.subsegmento_id)
    programa_id = convocatoria.segmento.programa_id
    if programa_id:
        filtros |= models.Q(programa_id=programa_id)
    return filtros


def _se_pide_en(obj, canal):
    """``_filtro_canal`` en memoria: un requisito se pide en su canal o en ambos."""
    return not canal or obj.canal in (CanalFormulario.AMBOS, canal)


def _campo_dict(obj, alcance):
    grupo = getattr(obj, "grupo", None)
    datos = {
        "id": obj.pk,
        "texto": obj.texto,
        "tipo": obj.tipo,
        "opciones": obj.opciones or [],
        # Cómo mostrar las opciones (Cambio 56). Solo aplica a los tipos
        # selector; la app de campo decide su propio control con este dato.
        "presentacion": obj.presentacion,
        "obligatorio": obj.obligatorio,
        "orden": obj.orden,
        "alcance": alcance,
        "subsegmento_id": getattr(obj, "subsegmento_id", None),
        # Cambio 58: canal, origen y grupo del catálogo. La app vieja los ignora.
        "canal": obj.canal,
        "origen": getattr(obj, "origen", OrigenRequisito.PREGUNTA),
        "vinculo": getattr(obj, "vinculo", ""),
        "grupo": {"clave": grupo.clave, "nombre": grupo.nombre} if grupo is not None else None,
    }
    # G1-08: a qué campo del alta en SIIS alimenta este dato. Va **solo cuando
    # hay destino**: la foto del caso son ~27 KB y ``programas_formulario`` pesa
    # 283 MB en producción (Cambio 106), así que una clave vacía por campo se
    # paga por cada caso. Lo que marca que la foto es de las nuevas es la clave
    # ``destinos_siis`` del nivel de arriba, no esta.
    destino = getattr(obj, "destino_siis", "") or ""
    if destino:
        datos["destino_siis"] = destino
    # Cambio 418: opciones que salen del catálogo geográfico (Provincia/Localidad).
    # Mismo criterio que arriba: la clave va solo cuando hay fuente, así la foto de
    # los casos de siempre no cambia. ``depende_de`` es la clave del ítem de la
    # Provincia («pg-<pk>»). Una Localidad sin Provincia (borrada por fuera del
    # ABM, que lo impide) no tiene con qué filtrar: se sirve como texto libre.
    fuente = getattr(obj, "fuente_opciones", None)
    if fuente:
        if fuente == PreguntaGlobal.FuenteOpciones.LOCALIDAD and not obj.depende_de_id:
            datos["tipo"] = TipoCampo.STRING
        else:
            datos["fuente_opciones"] = fuente
            if obj.depende_de_id:
                datos["depende_de"] = f"pg-{obj.depende_de_id}"
    return datos


CAPACIDAD_CATALOGOS = "catalogos"


def definicion_para_cliente(definicion, capacidades):
    """Adapta la definición a lo que el cliente declara que sabe dibujar (Cambio 418).

    La app instalada pinta todas las opciones de un selector sin virtualizar: con las
    8779 localidades se cuelga. Quien **no** declara la capacidad ``catalogos`` recibe
    Provincia y Localidad como texto (``STRING``) y sin la clave ``catalogos``: carga
    el dato a mano, igual que antes de este cambio. Con la capacidad, la definición
    sale como está (``SELECTOR`` + ``fuente_opciones`` + ``catalogos``).
    """
    if CAPACIDAD_CATALOGOS in capacidades:
        return definicion
    definicion.pop("catalogos", None)
    listas = [
        definicion.get("globales") or [],
        definicion.get("requisitos") or [],
        todos_los_campos(definicion),
    ]
    for lista in listas:
        for campo in lista:
            if campo.get("fuente_opciones"):
                campo["tipo"] = TipoCampo.STRING
                campo.pop("fuente_opciones", None)
                campo.pop("depende_de", None)
    return definicion


def _usa_catalogos(campos):
    return any(c.get("fuente_opciones") for c in campos)


def _localidades_sin_provincia_en_el_canal(definicion):
    """Una Localidad cuya Provincia no se sirve en este canal sale como texto libre.

    Sin la Provincia no hay con qué filtrar y la Localidad quedaría vacía y
    sin poder contestarse (Cambio 418). Mismo criterio que la Localidad
    huérfana de ``_campo_dict``: ``STRING`` sin ``fuente_opciones`` ni
    ``depende_de``.
    """
    servidas = {c.get("clave") for c in todos_los_campos(definicion)}
    listas = [definicion["globales"], definicion["requisitos"], todos_los_campos(definicion)]
    for lista in listas:
        for campo in lista:
            if campo.get("fuente_opciones") == PreguntaGlobal.FuenteOpciones.LOCALIDAD and (
                campo.get("depende_de") not in servidas
            ):
                campo["tipo"] = TipoCampo.STRING
                campo.pop("fuente_opciones", None)
                campo.pop("depende_de", None)


def definicion_formulario(relevamiento, con_catalogos=True):
    """Definición del formulario para la app de campo (#82) y el link público.

    Devuelve preguntas globales y requisitos (con herencia de subsegmento) según
    la convocatoria del relevamiento, filtrados por el canal del relevamiento
    (Cambio 58), más el flag ``requiere_gps`` del segmento.

    ``con_catalogos=False`` omite la clave ``catalogos`` (Cambio 418): quien solo
    necesita la estructura —la foto que se guarda por caso— no paga la lectura
    del catálogo geográfico.
    """
    from programas.services.diseno import catalogo_convocatoria, items_vigentes, plan_por_defecto, serializar

    convocatoria = relevamiento.convocatoria
    canal = CanalFormulario.del_relevamiento(relevamiento)
    # El catálogo se lee una sola vez (dos consultas) y de ahí salen las listas
    # planas de siempre y la estructura anidada: antes ``get_campos_formulario``
    # y el plan por defecto o la reconciliación repetían las lecturas por nivel
    # —hasta ocho consultas por definición, servida en cada paso 2 del link y
    # en cada detalle y alta de la app (Cambio 91)—. Mismo resultado.
    catalogo = catalogo_convocatoria(convocatoria)
    preguntas, requisitos = catalogo
    globales = [p for p in preguntas if p.origen == OrigenRequisito.PREGUNTA and _se_pide_en(p, canal)]
    requisitos = [r for r in requisitos if _se_pide_en(r, canal)]
    # Cambio 58: la estructura anidada (grupos → campos y textos, con
    # condiciones) sale del diseño de la convocatoria, reconciliado en memoria
    # con el catálogo de hoy (RN-1: lo nuevo entra, lo desactivado sale, sin
    # escribir en un GET); si todavía no lo abrió nadie, del plan por defecto.
    # Las listas planas de siempre se conservan para la app vieja.
    diseno = getattr(convocatoria, "diseno", None)
    if diseno is not None:
        items = items_vigentes(diseno, catalogo)
    else:
        items = plan_por_defecto(convocatoria, catalogo=catalogo)
    estructura = serializar(items, canal)
    # El default de campo conserva menores; un diseño guardado manda su
    # condición explícita (incluido None: se pide a todos). El link no cambia.
    if diseno is None and canal == CanalFormulario.APP:
        nacimiento = next(
            (
                p
                for p in preguntas
                if p.origen == OrigenRequisito.LEGAJO and p.vinculo == "fecha_nacimiento" and _se_pide_en(p, canal)
            ),
            None,
        )
        if nacimiento is not None:
            for grupo in estructura:
                if grupo["clave"] == "g-apoderado" and grupo.get("condicion") is None:
                    grupo["condicion"] = {
                        "modo": "todas",
                        "reglas": [{"fuente": f"pg-{nacimiento.pk}", "op": "edad_menor", "valor": 18}],
                    }
    # Grupo repetible (#1493): las listas planas son para la app que no lee ``items`` y
    # manda ``data`` por pk, que no puede expresar filas. Una pregunta del catálogo que
    # vive en un loop no se le ofrece suelta: se respondería una vez y se perdería.
    en_loops = {campo["clave"] for _, campos in repetibles_de({"items": estructura}) for campo in campos}
    globales = [p for p in globales if f"pg-{p.pk}" not in en_loops]
    requisitos = [r for r in requisitos if f"rn-{r.pk}" not in en_loops]
    definicion = {
        "requiere_gps": convocatoria.segmento.requiere_gps,
        "acepta_respuestas": True,
        "canal": canal,
        "version": diseno.version if diseno is not None else 0,
        "items": estructura,
        "globales": [_campo_dict(p, "global") for p in globales],
        "requisitos": [_campo_dict(r, _alcance_requisito(r)) for r in requisitos],
    }
    _localidades_sin_provincia_en_el_canal(definicion)
    # Cambio 418: el catálogo geográfico viaja una sola vez, a nivel superior, y solo
    # si alguna pregunta de este formulario lo usa. Una resolución por definición
    # (cacheada), nunca por ítem; no entra en la foto del caso ni en la huella.
    if con_catalogos and (_usa_catalogos(definicion["globales"]) or _usa_catalogos(todos_los_campos(definicion))):
        from programas.services.catalogo_geografico import catalogos_geograficos

        definicion["catalogos"] = catalogos_geograficos()
    return definicion


def formulario_por_client_uuid(relevamiento, client_uuid):
    """Busca la clave idempotente sin depender del lookup UUID del motor.

    La columna es texto de 36 (admite el UUID con guiones que llega por API) y
    conviven filas con y sin guiones, así que se compara contra las dos formas
    como texto plano. Antes se normalizaba la columna con ``REPLACE(CAST(...))``:
    eso anulaba el índice único y cada envío recorría todos los formularios del
    relevamiento —con el lock del relevamiento tomado—; con miles de casos la
    cola de envíos pasaba el ``read_timeout`` de 10 s y el portal daba 500
    (24/09/2026, 165 errores en el paso 2 de la inscripción pública).
    """
    if not client_uuid:
        return None
    return relevamiento.formularios.filter(q_uuid_en_texto("client_uuid", client_uuid)).order_by("pk").first()


def formulario_por_client_uuid_global(client_uuid):
    """La clave idempotente en **toda** la base (``client_uuid`` es UNIQUE global).

    Misma comparación como texto que :func:`formulario_por_client_uuid`, sin el
    filtro por relevamiento: la API de campo la usa para distinguir el reintento
    del mismo alta de una colisión con el caso de otro relevamiento u otra persona.
    """
    if not client_uuid:
        return None
    return (
        Formulario.objects.filter(q_uuid_en_texto("client_uuid", client_uuid))
        .select_related("ciudadano")
        .order_by("pk")
        .first()
    )


def relevamiento_publico_por_token(token, queryset=None):
    """Queryset de relevamientos públicos con ese ``token_publico`` (con o sin guiones).

    Una sola consulta por el índice único. ``token`` es un ``uuid.UUID`` (el
    conversor ``<uuid:token>`` de la URL ya lo entrega así).
    """
    if queryset is None:
        queryset = Relevamiento.objects.all()
    return queryset.filter(q_uuid_en_texto("token_publico", token), tipo=Relevamiento.Tipo.PUBLICO)


def _alcance_requisito(requisito):
    if requisito.subsegmento_id:
        return "subsegmento"
    return "segmento" if requisito.segmento_id else "programa"


def get_segmentos_coordinador(user):
    """Segmentos sobre los que ``user`` tiene una asignación de coordinador activa."""
    if user is None or not getattr(user, "is_authenticated", False):
        return Segmento.objects.none()
    return Segmento.objects.filter(
        asignaciones_coordinador__coordinador=user,
        asignaciones_coordinador__activo=True,
    ).distinct()


def coordinador_gestiona_segmento(user, segmento):
    """¿``user`` tiene asignación de coordinador activa sobre ``segmento``?

    Chequeo puro sobre ``AsignacionCoordinador`` (sin considerar el rol Admin).
    La verificación completa de acceso está en
    :func:`programas.services.autorizacion.puede_gestionar_segmento`.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return AsignacionCoordinador.objects.filter(coordinador=user, segmento=segmento, activo=True).exists()


def trazas_de(formulario, usuario, cambios):
    """Las filas de ``TracaFormulario`` de una lista de cambios, **sin guardarlas**.

    ``cambios``: iterable de ``(campo, valor_anterior, valor_nuevo)``. Una fila por
    cambio (RN-14/29). Existe aparte de :func:`registrar_traza` porque los procesos
    por lotes —el cruce del padrón, PERF-04— acumulan las filas de miles de casos y
    las escriben con un solo ``bulk_create``: con un INSERT por caso, subir un padrón
    de una convocatoria grande son miles de sentencias dentro del request.
    """
    from programas.models import TracaFormulario

    return [
        TracaFormulario(
            formulario=formulario,
            editado_por=usuario,
            campo=campo,
            valor_anterior="" if va in (None, "") else str(va),
            valor_nuevo="" if vn in (None, "") else str(vn),
        )
        for (campo, va, vn) in cambios
    ]


def registrar_traza(formulario, usuario, cambios):
    """Registra en ``TracaFormulario`` una lista de cambios de campos (RN-14/29).

    ``cambios``: iterable de ``(campo, valor_anterior, valor_nuevo)``. Crea una
    fila inmutable por cambio. Devuelve la cantidad registrada.
    """
    from programas.models import TracaFormulario

    objs = trazas_de(formulario, usuario, cambios)
    if objs:
        TracaFormulario.objects.bulk_create(objs)
    return len(objs)


def _completar_contacto(ciudadano, formulario):
    """RN-10, volcado al legajo: el celular y el correo que la persona respondió
    en el formulario completan el legajo **solo si estaba vacío**; nunca pisan
    un dato ya cargado por otro programa."""
    completar = []
    if formulario.celular and not ciudadano.telefono:
        ciudadano.telefono = formulario.celular
        completar.append("telefono")
    if formulario.email_contacto and not ciudadano.email:
        ciudadano.email = formulario.email_contacto
        completar.append("email")
    if completar:
        ciudadano.save(update_fields=[*completar, "modificado"])
    return completar


_ETIQUETA_IDENTIDAD = {"nombre": "nombre", "apellido": "apellido", "fecha_nacimiento": "fecha de nacimiento"}


def marca_de_identidad_acreditada(ciudadano, datos):
    """SIIS-08: la constancia de que el legajo que ya existía no coincide con la
    identidad que acreditó el padrón o Base de Personas.

    Un legajo creado antes con datos autodeclarados —o falsos, G1-01— recibe un
    caso validado y se queda como estaba: se completan ``genero`` y ``localidad``
    si faltaban, y nada más. El caso figura como validado, pero el alta en SIIS
    sale con el nombre del legajo, que es el que nadie verificó, y el alta en
    SIIS no tiene baja.

    **D-S08, opción mínima (default registrado):** no se corrige el legajo acá
    —quién manda sobre el legajo es una decisión del cliente— sino que se guarda
    la identidad acreditada y se frena el envío hasta que un coordinador resuelva
    cuál de las dos vale. Se guarda la identidad, no «hay conflicto»: así
    ``armar_payload`` vuelve a comparar contra el legajo de ese momento y el
    caso se destraba solo cuando alguien corrige el legajo, sin necesitar que
    nadie se acuerde de borrar una marca.

    Devuelve ``(marca, cambios)`` —lo que se suma a ``datos_siis`` y las líneas de la
    traza—, o ``(None, [])`` si no hay nada que anotar. No escribe: la usan el camino por
    caso y el cruce del padrón, que va en lotes.
    """
    from programas.services.identidad import (
        CLAVE_IDENTIDAD_ACREDITADA,
        ORIGENES_ACREDITADOS,
        diferencias_con_el_legajo,
    )

    origen = str(datos.get("origen") or "").strip().lower()
    if origen not in ORIGENES_ACREDITADOS:
        return None, []
    acreditada = {
        "nombre": datos.get("nombre") or "",
        "apellido": datos.get("apellido") or "",
        "fecha_nacimiento": str(datos.get("fecha_nacimiento") or ""),
        "origen": origen,
    }
    diferencias = diferencias_con_el_legajo(ciudadano, acreditada)
    if not diferencias:
        return None, []
    cambios = [
        (f"Identidad acreditada ({origen}) · {_ETIQUETA_IDENTIDAD[campo]}", del_legajo, acreditado)
        for campo, (del_legajo, acreditado) in diferencias.items()
    ]
    return {CLAVE_IDENTIDAD_ACREDITADA: acreditada}, cambios


def sumar_a_datos_siis(formulario, marca):
    corrientes = formulario.datos_siis if isinstance(formulario.datos_siis, dict) else {}
    formulario.datos_siis = {**corrientes, **marca}


def _anotar_identidad_acreditada(formulario, ciudadano, datos):
    """La marca de :func:`marca_de_identidad_acreditada` en un caso, con su traza.

    Devuelve True si tocó ``formulario.datos_siis``.
    """
    marca, cambios = marca_de_identidad_acreditada(ciudadano, datos)
    if marca:
        sumar_a_datos_siis(formulario, marca)
        registrar_traza(formulario, None, cambios)
    return bool(marca)


def alta_incompleta(formulario):
    """¿Un envío anterior se cortó después de insertar el caso? Se nota en que
    no tiene la foto de la definición o en que la identificación offline sigue
    sin resolverse a un legajo.

    Lo usan la API de la app (reintento de un alta) y la revisión, que con un
    «Guardar» sin cambios solo repara lo que quedó a medias (#347)."""
    datos = formulario.datos_identificacion if isinstance(formulario.datos_identificacion, dict) else {}
    return not formulario.definicion or (not formulario.ciudadano_id and bool(datos.get("dni")))


def carga_anonima_sin_aprobar(formulario):
    """¿Lo que trae el caso lo tipeó alguien sin sesión y todavía nadie lo aprobó? (B-SEG-04)

    Es el caso del link público. El alta de oficio también cuelga de un relevamiento
    público, pero tiene un usuario responsable en ``created_by``.
    """
    return (
        formulario.created_by_id is None
        and formulario.estado in (Formulario.Estado.ENVIADO, Formulario.Estado.RECHAZADO)
        and formulario.relevamiento.es_publico
    )


def datos_del_legajo(datos):
    """Los campos con los que nace un legajo a partir de ``datos_identificacion``."""
    # G1-06: la fecha puede venir en cualquier formato (o ser imposible)
    # y hasta acá llegaba cruda al ORM. El alta explota **después** del
    # commit del caso: 500, la app reintenta por ser 5xx y el caso queda
    # sin legajo. La API ya la normaliza al entrar; este es el cinturón
    # para los otros caminos y para los datos ya guardados.
    from programas.services.personas import fecha_iso

    genero = str(datos.get("sexo") or datos.get("genero") or "").strip().upper()
    return {
        "nombre": datos.get("nombre", ""),
        "apellido": datos.get("apellido", ""),
        "fecha_nacimiento": fecha_iso(datos.get("fecha_nacimiento")) or None,
        "genero": genero if genero in Ciudadano.Genero.values else "",
        # La localidad viene del padrón (Cambio 57) y solo completa el legajo:
        # nunca pisa una ya cargada.
        "localidad_id": datos.get("localidad_id") or None,
    }


def completar_identidad(ciudadano, nuevos):
    """Completa en memoria el sexo y la localidad que falten. Devuelve los campos tocados."""
    completar = [campo for campo in ("genero", "localidad_id") if nuevos[campo] and not getattr(ciudadano, campo)]
    for campo in completar:
        setattr(ciudadano, campo, nuevos[campo])
    return completar


def _vincular_titular(formulario, *, solo_existente):
    """Vincula el caso a su legajo por DNI. Devuelve los campos del caso que cambió.

    Con ``solo_existente`` no crea el legajo ni le escribe nada al que ya está.
    """
    datos = formulario.datos_identificacion
    dni = datos.get("dni") if datos else None
    if formulario.ciudadano_id or not dni:
        return []
    campos = ["ciudadano", "datos_identificacion"]
    if solo_existente:
        ciudadano = Ciudadano.objects.filter(dni=dni).first()
        if ciudadano is None:
            return []
    else:
        nuevos = datos_del_legajo(datos)
        ciudadano, creado = Ciudadano.objects.get_or_create(dni=dni, defaults=nuevos)
        if not creado:
            completar = completar_identidad(ciudadano, nuevos)
            if completar:
                ciudadano.save(update_fields=[*completar, "modificado"])
            if _anotar_identidad_acreditada(formulario, ciudadano, datos):
                campos.append("datos_siis")
    formulario.ciudadano = ciudadano
    formulario.datos_identificacion = None
    return campos


def _vincular_apoderado(formulario):
    """Vincula el legajo del apoderado por DNI: lo crea, o completa lo que tenga vacío."""
    declarado = {
        "nombre": formulario.apoderado_nombre,
        "apellido": formulario.apoderado_apellido,
        "fecha_nacimiento": formulario.apoderado_fecha_nacimiento,
        "genero": formulario.apoderado_genero,
    }
    apoderado, creado = Ciudadano.objects.get_or_create(dni=formulario.apoderado_dni, defaults=declarado)
    if not creado:
        completar = [campo for campo, valor in declarado.items() if valor and not getattr(apoderado, campo)]
        for campo in completar:
            setattr(apoderado, campo, declarado[campo])
        if completar:
            apoderado.save(update_fields=[*completar, "modificado"])
    formulario.apoderado_ciudadano = apoderado
    return ["apoderado_ciudadano"]


@transaction.atomic
def resolver_ciudadano_offline(formulario):
    """Resuelve el ciudadano de un formulario que llegó por sync offline.

    Si ``ciudadano`` es None y hay ``datos_identificacion``, vincula el legajo por DNI
    (lo crea con datos mínimos si no existe) y limpia ``datos_identificacion``. Con el
    legajo ya vinculado solo completa lo que tenga vacío del contacto y del apoderado.

    **Link público (B-SEG-04).** Nada de lo que se tipeó sin sesión llega a un legajo
    sin que alguien lo valide (:func:`carga_anonima_sin_aprobar`):

    - sin identidad validada, el caso se vincula al legajo que ya exista, sin
      escribirle nada; si no hay legajo no se crea y el caso conserva
      ``datos_identificacion``;
    - con la identidad validada, el legajo se crea o se completa con esa identidad;
    - el contacto y el apoderado, que nunca se validan contra una fuente, esperan a que
      el caso se apruebe (:func:`volcar_carga_aprobada`).
    """
    anonima = carga_anonima_sin_aprobar(formulario)
    campos = _vincular_titular(formulario, solo_existente=anonima and not formulario.validado_renaper)
    apoderado_desactualizado = bool(
        formulario.apoderado_ciudadano_id and formulario.apoderado_ciudadano.dni != formulario.apoderado_dni
    )
    if anonima:
        if apoderado_desactualizado:
            # Se corrigió el DNI en la revisión: el vínculo viejo ya no es de esta persona.
            formulario.apoderado_ciudadano = None
            campos.append("apoderado_ciudadano")
    else:
        if formulario.ciudadano_id:
            _completar_contacto(formulario.ciudadano, formulario)
        if formulario.apoderado_dni and (not formulario.apoderado_ciudadano_id or apoderado_desactualizado):
            campos.extend(_vincular_apoderado(formulario))
    if campos:
        formulario.save(update_fields=[*campos, "modificado"])
    return formulario.ciudadano


@transaction.atomic
def volcar_carga_aprobada(formulario):
    """Pasa al legajo el contacto y el apoderado de un caso del link recién aprobado (B-SEG-04).

    Un apoderado ya vinculado no se toca: puede tener el DNI corregido en su legajo, y
    ``apoderado_dni`` conserva el que se declaró.
    """
    if formulario.ciudadano_id:
        _completar_contacto(formulario.ciudadano, formulario)
    if formulario.apoderado_dni and not formulario.apoderado_ciudadano_id:
        formulario.save(update_fields=[*_vincular_apoderado(formulario), "modificado"])
