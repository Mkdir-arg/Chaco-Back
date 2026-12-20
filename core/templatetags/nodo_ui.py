"""Piezas de estructura de página del backoffice (sistema de diseño NODO).

Encabezado de página::

    {% load nodo_ui %}
    {% page_header titulo=obj.nombre eyebrow="Programa Dispositivos" volver_url=url_padre volver_label="convocatorias" migas=migas %}
      {% bajada %}{{ obj.segmento.nombre }}{% if obj.subsegmento %} · {{ obj.subsegmento.nombre }}{% endif %}{% endbajada %}
      <span class="badge badge-success badge-dot">Activa</span>
      <a href="…" class="btn-nodo btn-brand btn-sm">Editar</a>
    {% endpage_header %}

Renderiza ``templates/components/_page_header.html``: ``eyebrow`` opcional (línea chica
en mayúsculas sobre el título), título ``h1``, bajada,
botón volver circular con ``aria-label="Volver a {volver_label}"``, migas de
pan (solo con tres niveles o más) y, a la derecha, el cuerpo del bloque
(badges y acciones).
``estado_texto`` y ``estado_variante`` opcionales colocan el estado junto al título;
sin texto conservan el HTML previo. El tono lo decide el módulo y el tag valida
que sea una variante de badge existente (por defecto, ``gray``).

Escape:

- ``titulo``, ``eyebrow=`` y ``bajada=`` se escapan siempre. La única forma de pasar HTML
  por ``bajada=`` es marcarlo explícitamente desde la plantilla
  (``bajada=texto|safe``); este módulo nunca marca como seguro un valor
  recibido por argumento.
- ``{% bajada %}…{% endbajada %}`` (tiene precedencia sobre ``bajada=``) es un
  fragmento de la propia plantilla: cada variable de adentro pasa por el
  autoescape como en cualquier otro lugar, así que un enlace escrito en la
  plantilla sale como HTML y un nombre cargado por un usuario sale escapado.
  Se reconoce solo como hijo directo del bloque, no dentro de un ``{% if %}``.
- El cuerpo del bloque (acciones) es plantilla, con el mismo autoescape.

``migas`` es una lista de ``{"label": str, "url": str | None}`` ordenada de la
raíz a la página actual (p. ej. la que arma ``becas_migas``). El último
elemento es la página actual y se muestra sin enlace. Con menos de tres
elementos no se muestran: en pantallas de uno o dos niveles alcanza el volver.

Filtros activos::

    {% if request.GET|hay_filtros:"page,tab" %}…{% endif %}

``hay_filtros`` es ``True`` si algún parámetro que no esté en la lista de
excluidos (separada por comas; por defecto ``page``) trae un valor no vacío.
Sirve para que el estado vacío (``components/_estado_vacio.html``) distinga
«no hay nada» de «los filtros no traen nada».

Querystring sin algunas claves::

    {{ request.GET|sin_parametros:"beneficiarios_page"|sin_parametros:"tab=beneficiarios" }}

``sin_parametros`` devuelve el querystring codificado (sin ``?``) de un
``QueryDict`` —o de otro querystring ya codificado, así se encadena— sacando
las claves que se le pasan. Lo usa ``components/_paginacion.html`` para armar
el enlace de la página siguiente cuando la pantalla pagina con un parámetro
propio (``param``/``extra_qs``): sin esto el enlace salía con el parámetro de
página repetido.

Menú de fila (botón ⋮ de las tablas densas)::

    {% menu_fila id="cis-3" etiqueta="Acciones de CIS N.º 3" %}
      {% include "components/_menu_fila_item.html" with texto="Ver ficha" icono="fa-eye" url=url only %}
      {% include "components/_menu_fila_item.html" with texto="Reasignar" icono="fa-user-pen" motivo="Solo con relevamiento vencido" only %}
    {% endmenu_fila %}

Renderiza ``templates/components/_menu_fila.html``: un ``.nodo-icon-btn`` de 28 px con
``aria-label=etiqueta``, ``aria-expanded`` y ``aria-controls``, y el menú ``role="menu"`` con los
ítems del bloque. El teclado, el foco y la posición los pone ``static/custom/js/nodo-menu-fila.js``.

- ``etiqueta`` nombra el registro («Acciones de CIS N.º 3», no «Acciones»): la leen el lector de
  pantalla y el tooltip. Se escapa.
- ``id`` tiene que ser único en la página (el del registro con un prefijo de la tabla, p. ej.
  ``cama-{{ cama.pk }}``): de él sale el ``id`` del menú que apunta ``aria-controls``. Se sanea a
  letras, números, ``_`` y ``-``.
- ``texto`` opcional (p. ej. ``texto="Más acciones"``): el disparador pasa a ser un botón
  ``btn-nodo btn-secondary btn-sm btn-fit`` con ese texto y un caret, para encabezados de página. Sin
  él, el ⋮ de siempre.
- Un ítem puede abrir un modal Alpine con ``abre_modal="modalObservar"`` (solo el nombre de la
  variable del ``x-data``; el filtro ``nombre_alpine`` descarta cualquier otra cosa).
- Si el bloque no dibuja ningún ítem (todos condicionados por permiso, p. ej.) no se dibuja ni el
  botón: un ⋮ que abre un menú vacío es un control roto.
"""

import re
from collections.abc import Mapping

from django import template
from django.conf import settings
from django.http import QueryDict
from django.template.base import NodeList, token_kwargs

from core.coordenadas import url_en_google_maps

register = template.Library()


@register.filter
def dni(valor):
    """Presenta los dígitos con puntos, sin normalizar ni convertir la identidad.

    Conserva ceros iniciales y devuelve intactos los valores vacíos/no numéricos.
    Solo se usa en texto visible: nunca en controles, URLs o atributos de datos.
    """
    texto = str(valor)
    if not (texto.isascii() and texto.isdecimal()):
        return valor
    grupos = [texto[max(0, fin - 3) : fin] for fin in range(len(texto), 0, -3)]
    return ".".join(reversed(grupos))


@register.filter
def menos(valor, otro):
    """Resta entera para presentar una diferencia (``recibida|menos:enviada``).

    ``None`` si alguno de los dos no es un entero: quien dibuja distingue «falta el dato»
    de «la diferencia es cero».
    """
    try:
        return int(valor) - int(otro)
    except (TypeError, ValueError):
        return None


@register.simple_tag
def porcentaje_barra(valor, maximo, porcentaje=None):
    """El porcentaje entero que dibuja ``components/_barra_umbral.html``, o ``None`` si no hay cifra.

    Si llega ``porcentaje`` ya calculado (``Tension.porcentaje``) gana, para que la barra diga el mismo
    número que el resto de la pantalla. Si no, redondea ``valor * 100 / maximo`` como
    ``tension_de_ocupacion``. Sin máximo positivo o sin valor no hay porcentaje: ``None``, nunca 0.
    """
    if porcentaje is not None and porcentaje != "":
        return entero_o_none(porcentaje)
    valor, maximo = entero_o_none(valor), entero_o_none(maximo)
    if valor is None or maximo is None or maximo <= 0:
        return None
    return round(valor * 100 / maximo)


@register.filter
def entero_o_none(valor):
    """Entero para dibujar (un umbral de ``_barra_umbral.html``), o ``None`` si no es un número.

    Distingue «no hay umbral» de «el umbral es 0»: el template condiciona por ``is not None``.
    """
    if valor is None or valor == "":
        return None
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _entero(valor):
    """Entero no negativo para dibujar; lo que falta o no es entero cuenta como 0."""
    try:
        return max(int(valor or 0), 0)
    except (TypeError, ValueError):
        return 0


def _campo(periodo, clave):
    if isinstance(periodo, Mapping):
        return periodo.get(clave)
    return getattr(periodo, clave, None)


@register.filter
def resumen_barras(periodos):
    """Escala, totales y períodos normalizados del gráfico de barras pareadas
    (``components/_barras_pareadas.html``): el único lugar donde se normaliza.

    Cada período (dict u objeto con atributos) sale como ``etiqueta``, ``eje`` (por defecto la
    etiqueta), ``a``, ``b`` (enteros; lo que falta o no es entero cuenta 0) y ``alto_a``/``alto_b``
    (porcentaje entero sobre el tope). ``tope`` es el máximo de las dos series redondeado hacia
    arriba a par, para que la guía del medio (``medio``) sea un entero; con todo en cero, ``tope``
    es 0 y las barras quedan en 0 % sin dividir.
    """
    filas = []
    for periodo in periodos or ():
        etiqueta = _campo(periodo, "etiqueta")
        etiqueta = "" if etiqueta is None else etiqueta
        filas.append(
            {
                "etiqueta": etiqueta,
                "eje": _campo(periodo, "eje") or etiqueta,
                "a": _entero(_campo(periodo, "a")),
                "b": _entero(_campo(periodo, "b")),
            }
        )
    maximo = max((max(f["a"], f["b"]) for f in filas), default=0)
    tope = maximo + maximo % 2
    for fila in filas:
        fila["alto_a"] = round(fila["a"] * 100 / tope) if tope else 0
        fila["alto_b"] = round(fila["b"] * 100 / tope) if tope else 0
    return {
        "periodos": filas,
        "tope": tope,
        "medio": tope // 2,
        "total_a": sum(f["a"] for f in filas),
        "total_b": sum(f["b"] for f in filas),
    }


TEMPLATE_PAGE_HEADER = "components/_page_header.html"
EXCLUIDOS_HAY_FILTROS = "page"
MIGAS_MINIMO = 3
ARGUMENTOS = ("titulo", "eyebrow", "bajada", "volver_url", "volver_label", "migas", "estado_texto", "estado_variante")
VARIANTES_ESTADO = frozenset(("gray", "white", "brand", "success", "danger", "warning", "info"))


def _o_vacio(renderizado):
    """El fragmento renderizado tal cual, o ``""`` si es solo espacio."""
    return renderizado if renderizado.strip() else ""


class BajadaNode(template.Node):
    """``{% bajada %}…{% endbajada %}``: fuera de ``page_header`` renderiza tal cual."""

    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        return self.nodelist.render(context)


class PageHeaderNode(template.Node):
    def __init__(self, kwargs, acciones, bajada):
        self.kwargs = kwargs
        self.acciones = acciones
        self.bajada = bajada

    def render(self, context):
        valores = {nombre: valor.resolve(context) for nombre, valor in self.kwargs.items()}
        migas = list(valores.get("migas") or [])
        if len(migas) < MIGAS_MINIMO:
            migas = []
        # ``NodeList.render`` ya devuelve ``SafeString`` (cada variable pasó por el
        # autoescape); se descarta si queda solo espacio, sin ``strip()``, que lo
        # convertiría en ``str`` y lo haría escapar de nuevo.
        bajada = _o_vacio(self.bajada.render(context)) if self.bajada is not None else valores.get("bajada")
        plantilla = context.template.engine.get_template(TEMPLATE_PAGE_HEADER)
        with context.push(
            titulo=valores.get("titulo"),
            eyebrow=valores.get("eyebrow"),
            bajada=bajada,
            volver_url=valores.get("volver_url"),
            volver_label=valores.get("volver_label"),
            migas=migas,
            acciones=_o_vacio(self.acciones.render(context)),
            estado_texto=valores.get("estado_texto"),
            estado_variante=(
                valores.get("estado_variante") if valores.get("estado_variante") in VARIANTES_ESTADO else "gray"
            ),
        ):
            return plantilla.render(context)


@register.tag("bajada")
def do_bajada(parser, token):
    nodelist = parser.parse(("endbajada",))
    parser.delete_first_token()
    return BajadaNode(nodelist)


@register.tag("page_header")
def do_page_header(parser, token):
    bits = token.split_contents()
    nombre_tag = bits[0]
    restantes = bits[1:]
    kwargs = token_kwargs(restantes, parser)
    if restantes:
        raise template.TemplateSyntaxError(
            f"'{nombre_tag}' solo acepta argumentos con nombre ({', '.join(ARGUMENTOS)}); sobra: {restantes[0]!r}"
        )
    desconocidos = set(kwargs) - set(ARGUMENTOS)
    if desconocidos:
        raise template.TemplateSyntaxError(f"'{nombre_tag}' no acepta: {', '.join(sorted(desconocidos))}")
    if "titulo" not in kwargs:
        raise template.TemplateSyntaxError(f"'{nombre_tag}' requiere titulo=")

    cuerpo = parser.parse(("endpage_header",))
    parser.delete_first_token()

    bajada = None
    acciones = NodeList()
    for nodo in cuerpo:
        if isinstance(nodo, BajadaNode):
            if bajada is not None:
                raise template.TemplateSyntaxError(f"'{nombre_tag}' admite un solo {{% bajada %}}")
            bajada = nodo.nodelist
        else:
            acciones.append(nodo)
    return PageHeaderNode(kwargs, acciones, bajada)


TEMPLATE_MENU_FILA = "components/_menu_fila.html"
ARGUMENTOS_MENU_FILA = ("id", "etiqueta")
ARGUMENTOS_MENU_FILA_OPCIONALES = ("texto",)
ARGUMENTOS_MENU_FILA_ADMITIDOS = ARGUMENTOS_MENU_FILA + ARGUMENTOS_MENU_FILA_OPCIONALES
IDENTIFICADOR_ALPINE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ID_NO_VALIDO = re.compile(r"[^\w-]+")


class MenuFilaNode(template.Node):
    def __init__(self, kwargs, items):
        self.kwargs = kwargs
        self.items = items

    def render(self, context):
        valores = {nombre: valor.resolve(context) for nombre, valor in self.kwargs.items()}
        # ``NodeList.render`` ya devuelve ``SafeString`` (cada variable pasó por el autoescape).
        items = _o_vacio(self.items.render(context))
        if not items:
            return ""
        identificador = ID_NO_VALIDO.sub("-", str(valores["id"]))
        plantilla = context.template.engine.get_template(TEMPLATE_MENU_FILA)
        with context.push(
            id=identificador, etiqueta=valores["etiqueta"], texto=valores.get("texto") or "", items=items
        ):
            return plantilla.render(context)


@register.tag("menu_fila")
def do_menu_fila(parser, token):
    bits = token.split_contents()
    nombre_tag = bits[0]
    restantes = bits[1:]
    kwargs = token_kwargs(restantes, parser)
    if restantes:
        raise template.TemplateSyntaxError(
            f"'{nombre_tag}' solo acepta argumentos con nombre ({', '.join(ARGUMENTOS_MENU_FILA_ADMITIDOS)}); "
            f"sobra: {restantes[0]!r}"
        )
    desconocidos = set(kwargs) - set(ARGUMENTOS_MENU_FILA_ADMITIDOS)
    if desconocidos:
        raise template.TemplateSyntaxError(f"'{nombre_tag}' no acepta: {', '.join(sorted(desconocidos))}")
    for obligatorio in ARGUMENTOS_MENU_FILA:
        if obligatorio not in kwargs:
            raise template.TemplateSyntaxError(f"'{nombre_tag}' requiere {obligatorio}=")
    items = parser.parse(("endmenu_fila",))
    parser.delete_first_token()
    return MenuFilaNode(kwargs, items)


@register.filter
def nombre_alpine(valor):
    """El nombre de una variable Alpine si es un identificador simple, o ``""``: nunca una expresión."""
    if not isinstance(valor, str):
        return ""
    return valor if IDENTIFICADOR_ALPINE.fullmatch(valor) else ""


@register.filter
def hay_filtros(parametros, excluidos=EXCLUIDOS_HAY_FILTROS):
    """``True`` si algún parámetro no excluido trae un valor no vacío.

    ``parametros`` es un ``QueryDict`` (``request.GET``) o un ``dict``;
    ``excluidos`` es una lista separada por comas (paginación, solapa…).
    """
    if not parametros:
        return False
    fuera = {nombre.strip() for nombre in str(excluidos or "").split(",") if nombre.strip()}
    for clave in parametros:
        if clave in fuera:
            continue
        if hasattr(parametros, "getlist"):
            valores = parametros.getlist(clave)
        else:
            valor = parametros[clave]
            valores = valor if isinstance(valor, (list, tuple)) else [valor]
        if any(str(valor).strip() for valor in valores if valor is not None):
            return True
    return False


SEPARADOR_CLAVES = re.compile(r"[,&]")


def _sin_escapar(texto):
    """``&amp;`` → ``&``: el separador de un querystring, no la entidad HTML.

    La pieza de paginación escribe sus enlaces con ``&amp;`` —es lo correcto dentro
    de un atributo— y su comentario dice «querystring ya codificado», así que un
    consumidor que pasa ``extra_qs="tab=ben&amp;modo=lista"`` está siendo coherente
    con lo que ve. Sin esta normalización, el separador partía en ``amp;modo``, la
    clave no se sacaba y el enlace salía con el parámetro repetido.
    """
    return str(texto).replace("&amp;", "&")


@register.filter
def querystring_crudo(valor):
    """Un querystring con el ``&`` sin escapar, listo para que lo escape la plantilla.

    Lo usa ``components/_paginacion.html`` sobre ``extra_qs``: si el consumidor lo
    escribió como lo ve en el HTML del enlace (``tab=ben&amp;modo=lista``), imprimirlo
    tal cual lo escapaba una segunda vez (``&amp;amp;``) y el navegador mandaba un
    parámetro llamado ``amp;modo``.
    """
    return _sin_escapar(valor or "")


@register.filter
def sin_parametros(parametros, excluidos=""):
    """Querystring de ``parametros`` sin las claves de ``excluidos``.

    ``parametros`` es un ``QueryDict`` (``request.GET``) o un querystring ya
    codificado —así el filtro se encadena consigo mismo—. ``excluidos`` es una
    lista de claves separadas por comas o por ``&``; de un par ``clave=valor``
    se usa solo la clave, para poder pasarle el mismo ``extra_qs`` que viaja en
    el enlace. Los dos toleran ``&amp;`` como separador (ver ``_sin_escapar``).

    Devuelve el querystring **sin** ``?`` y **sin** escapar: lo escapa la
    plantilla (o el ``{% firstof %}`` que lo recibe).
    """
    if not parametros:
        return ""
    if not hasattr(parametros, "getlist"):
        parametros = QueryDict(_sin_escapar(parametros))
    fuera = {
        trozo.split("=", 1)[0].strip()
        for trozo in SEPARADOR_CLAVES.split(_sin_escapar(excluidos or ""))
        if trozo.split("=", 1)[0].strip()
    }
    if not fuera:
        return parametros.urlencode()
    restantes = parametros.copy()
    for clave in fuera:
        restantes.pop(clave, None)
    return restantes.urlencode()


@register.simple_tag
def campo_control(field):
    """El control del campo con el ARIA que el include no puede escribir a mano.

    ``{{ field }}`` rinde el widget tal cual; para colgarle ``aria-describedby``
    hacia su ayuda y su error —y ``aria-invalid`` cuando el campo volvió con
    error— hay que pasar por ``BoundField.as_widget(attrs=…)``, que una plantilla
    no sabe llamar con argumentos. Las clases del widget (``nodo-field``) no se
    tocan: ``build_attrs`` las conserva.
    """
    if field is None or not hasattr(field, "as_widget"):
        return ""
    base = field.auto_id
    atributos = {}
    descripciones = []
    if base and field.help_text:
        descripciones.append(f"{base}-ayuda")
    if field.errors:
        # El `<p>` del error existe siempre (lo completa el guardado AJAX), pero
        # solo se anuncia cuando tiene texto: si no, cada campo se leería con una
        # descripción vacía.
        if base:
            descripciones.append(f"{base}-error")
        atributos["aria-invalid"] = "true"
    if descripciones:
        atributos["aria-describedby"] = " ".join(descripciones)
    return field.as_widget(attrs=atributos) if atributos else field.as_widget()


@register.simple_tag(takes_context=True)
def campo_wrapper_class(context):
    """Clases del contenedor de ``components/_field.html``.

    No se resuelve con ``|default:"mb-4"`` porque hay que distinguir «no lo
    pasaron» de ``wrapper_class=""`` (lo que pasa un formulario cuya grilla ya
    separa con ``gap``), y una variable que no existe se resuelve como ``""``.
    """
    valor = context.get("wrapper_class", "mb-4")
    return "" if valor is None else valor


TEMPLATE_HERO_INICIO = "components/_hero_inicio.html"
ARGUMENTOS_HERO_INICIO = ("titulo", "eyebrow", "bajada", "accion_url", "accion_texto", "accion_icono")


class HeroInicioNode(template.Node):
    """``{% hero_inicio %}``: el hero de la pantalla de inicio y de los tableros de programa.

    Uso::

        {% hero_inicio titulo="Red de dispositivos" eyebrow="Programa Dispositivos" accion_url=url accion_texto="Ver instituciones" accion_icono="fa-building" %}
          {% bajada %}18 instituciones en tu alcance. <strong>3</strong> con ocupación exigida.{% endbajada %}
        {% endhero_inicio %}

    **Alcance taxativo: solo la pantalla de inicio y los tableros de programa.** Ocupa el lugar
    de ``{% page_header %}`` (el ``h1`` es su título) y es el único contenido del backoffice
    con gradiente de marca. Cualquier otra pantalla usa ``page_header``: el canon sigue sin
    admitir heros en el backoffice operativo (ficha ``componentes/hero_inicio.md``).

    ``titulo`` es obligatorio; ``eyebrow``, ``bajada`` y la acción son opcionales (la acción
    exige ``accion_url`` y ``accion_texto``; ``accion_icono`` es un nombre de Font Awesome sin
    ``fas``). Todo se escapa; ``{% bajada %}`` es un fragmento de la plantilla (con
    ``<strong>``, por ejemplo) y tiene precedencia sobre ``bajada=``.
    """

    def __init__(self, kwargs, bajada):
        self.kwargs = kwargs
        self.bajada = bajada

    def render(self, context):
        valores = {nombre: valor.resolve(context) for nombre, valor in self.kwargs.items()}
        bajada = _o_vacio(self.bajada.render(context)) if self.bajada is not None else valores.get("bajada")
        plantilla = context.template.engine.get_template(TEMPLATE_HERO_INICIO)
        with context.push(**{**{nombre: valores.get(nombre) for nombre in ARGUMENTOS_HERO_INICIO}, "bajada": bajada}):
            return plantilla.render(context)


@register.tag("hero_inicio")
def do_hero_inicio(parser, token):
    bits = token.split_contents()
    nombre_tag = bits[0]
    restantes = bits[1:]
    kwargs = token_kwargs(restantes, parser)
    if restantes:
        raise template.TemplateSyntaxError(
            f"'{nombre_tag}' solo acepta argumentos con nombre ({', '.join(ARGUMENTOS_HERO_INICIO)}); "
            f"sobra: {restantes[0]!r}"
        )
    desconocidos = set(kwargs) - set(ARGUMENTOS_HERO_INICIO)
    if desconocidos:
        raise template.TemplateSyntaxError(f"'{nombre_tag}' no acepta: {', '.join(sorted(desconocidos))}")
    if "titulo" not in kwargs:
        raise template.TemplateSyntaxError(f"'{nombre_tag}' requiere titulo=")

    cuerpo = parser.parse(("endhero_inicio",))
    parser.delete_first_token()

    bajada = None
    for nodo in cuerpo:
        if isinstance(nodo, BajadaNode):
            if bajada is not None:
                raise template.TemplateSyntaxError(f"'{nombre_tag}' admite un solo {{% bajada %}}")
            bajada = nodo.nodelist
        elif not (isinstance(nodo, template.base.TextNode) and not nodo.s.strip()):
            raise template.TemplateSyntaxError(f"'{nombre_tag}' solo admite {{% bajada %}} en el cuerpo")
    return HeroInicioNode(kwargs, bajada)


@register.simple_tag
def url_google_maps(latitud, longitud):
    """``{% url_google_maps lat lng as url %}``: el enlace externo a Google Maps (``core.coordenadas``)."""
    return url_en_google_maps(latitud, longitud) or ""


@register.simple_tag
def google_maps_config():
    """Configuración pública de Google Maps para ``components/_google_maps.html``.

    Solo lo que el navegador necesita para cargar la API: la key (de navegador, se
    protege con la restricción por referente en Google Cloud), el Map ID y el idioma.
    Sin key devuelve ``key`` vacía y tampoco expone el Map ID: la pantalla no carga
    Google y muestra su estado vacío.
    """
    key = getattr(settings, "GOOGLE_MAPS_API_KEY", "") or ""
    return {
        "key": key,
        "mapId": (getattr(settings, "GOOGLE_MAPS_MAP_ID", "") or "") if key else "",
        "idioma": "es",
        "region": "AR",
    }


@register.simple_tag
def resumen_errores(form, prefijo=""):
    """Los errores de un form como lista plana para el aviso flotante (`components/_aviso_errores.html`).

    Devuelve ``{"titulo", "items"}`` o ``None`` si el form no trae errores (sin bindear, ausente o válido).
    Cada ítem es ``{"texto", "href"}``: ``texto`` es «Etiqueta: mensaje» (solo el mensaje si el error es del
    conjunto) y ``href`` es ``#<id del control>`` (vacío si no es de un campo). Un error por mensaje: «N» cuenta
    mensajes, no campos. Nada se marca como seguro: el JS pinta con ``textContent``.

    ``prefijo`` nombra de qué es el form cuando la pantalla tiene varios (una fila de un catálogo, un insumo): cada
    ítem sale «Prefijo · Etiqueta: mensaje» y el del conjunto, «Prefijo · mensaje». Sin él, como siempre.
    """
    errores = getattr(form, "errors", None)
    if not errores:
        return None
    items = []
    delante = f"{prefijo} · " if prefijo else ""
    for nombre, lista in errores.items():
        campo = form[nombre] if nombre in form.fields else None
        for mensaje in lista:
            if campo is None:
                items.append({"texto": f"{delante}{mensaje}", "href": ""})
            else:
                destino = campo.id_for_label
                items.append({"texto": f"{delante}{campo.label}: {mensaje}", "href": f"#{destino}" if destino else ""})
    if not items:
        return None
    total = len(items)
    cosas = "cosa" if total == 1 else "cosas"
    return {"titulo": f"No se guardó: hay {total} {cosas} para corregir", "items": items}
