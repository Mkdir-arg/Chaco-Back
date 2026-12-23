# Arquetipo · Modal de alta/edición (y confirmación con motivo)

**Golden (la única que se clona):** el modal «Nuevo programa» de
`programas/templates/programas/becas/config/programa_list.html` (bloque `x-becas-modal`), con
`programas/templates/programas/becas/_modal_header.html`,
`programas/templates/programas/becas/_modal_footer.html`, `static/custom/js/becas-modal.js` y
`programas/templates/programas/becas/_ajax_js.html`.
**Marcadores:** `scripts/design_audit.py --arquetipo modal <archivo>`.
**Componentes:** modal_partes · field · alerta · botones_badges.

Se descartó `config/convocatoria_list.html` como golden: tiene 6 labels sin `for` y el backdrop
con `style=`.

## Cuándo

- Alta o edición **corta** que no justifica perder el contexto de la lista.
- **Confirmación con motivo**: cuando la acción pide un texto (motivo, fecha, observación),
  `ModernModal` no alcanza. Se usa este arquetipo con `<form method="post">` y un textarea
  `nodo-field` requerido. Para un sí/no sin datos, el arquetipo es Confirmación.

## Esqueleto (copiar literal; cambiar solo lo que está entre <>)

```django
{% extends "includes/base.html" %}
{% load static nodo_ui %}

{% block main-content %}
<div x-data="{ modalCrear: false }" @becas-saved.window="modalCrear=false">

  {# Los overlays fixed van FUERA del space-y-*: el margin-top los corre y el clic en esa franja no cierra #}
  <div class="space-y-5">
    {% page_header titulo="<Entidades>" bajada="<bajada>" %}
      {% if puede_crear %}
      <button type="button" @click="modalCrear=true" class="btn-nodo btn-brand btn-base">
        <i class="fas fa-plus" aria-hidden="true"></i> Nuevo <entidad>
      </button>
      {% endif %}
    {% endpage_header %}
    <div id="<entidad>s-table" class="bg-white rounded-xl border border-base shadow-sm overflow-hidden">
      {% include "<app>/<modulo>/_<entidad>s_table.html" %}
    </div>
  </div>

  {# Modal: x-becas-modal da foco, Tab atrapado, Escape y bloqueo del scroll del fondo #}
  <div x-show="modalCrear" x-cloak x-becas-modal="modalCrear" class="fixed inset-0 z-50 flex items-center justify-center p-4">
    <div class="absolute inset-0 bg-black/50 backdrop-blur-sm" @click="modalCrear=false"></div>
    <div class="relative bg-white rounded-2xl shadow-xl w-full max-w-[560px] max-h-[90vh] flex flex-col overflow-hidden" @click.stop
         role="dialog" aria-modal="true" aria-labelledby="modal-crear-titulo">
      {% include "programas/becas/_modal_header.html" with titulo="Nuevo <entidad>" titulo_id="modal-crear-titulo" icono="fa-<x>" cerrar="modalCrear=false" %}
      <form method="post" action="{% url '<app>:<entidad>_crear' %}" data-ajax class="flex flex-col flex-1 min-h-0">
        {% csrf_token %}
        <div class="px-6 py-6 space-y-5 overflow-y-auto min-h-0">
          <div>
            {# El error general va ADENTRO del bloque: como hijo directo de space-y-5 suma un hueco de 20px aunque esté oculto #}
            <p class="mb-2 text-xs text-fg-danger hidden" data-error="__all__" role="alert"></p>
            <label for="{{ form.<campo>.id_for_label }}" class="block text-sm font-medium text-heading mb-1"><Etiqueta> <span class="text-fg-danger">*</span></label>
            {{ form.<campo> }}
            {% if form.<campo>.help_text %}<p class="mt-1 text-xs text-body-subtle">{{ form.<campo>.help_text }}</p>{% endif %}
            <p class="mt-1 text-xs text-fg-danger hidden" data-error="<campo>"></p>
          </div>
          {% include "components/_alerta.html" with tono="info" texto="<nota que explica de dónde salen los datos>" %}
        </div>
        {% include "programas/becas/_modal_footer.html" with cancelar="modalCrear=false" accion_texto="Guardar" %}
      </form>
    </div>
  </div>
</div>
{% endblock %}

{% block customJS %}{% include "programas/becas/_ajax_js.html" %}
<script src="{% static 'custom/js/becas-modal.js' %}"></script>{% endblock %}
```

## Confirmación con motivo

Mismo esqueleto, con:

- título y tono del encabezado según la acción (`tono="danger"` para lo destructivo);
- cuerpo con un solo control: `<textarea name="motivo" class="nodo-field" rows="3" required>`
  con su label canónico y su `<p data-error="motivo">`;
- `{% include "components/_alerta.html" with tono="warning" … %}` explicando la consecuencia;
- pie con `accion_tono="danger"` y el texto en «Sí, <verbo>».

Nada de `ModernModal` con input ni de un `Swal.fire` nuevo.

Consumidor: Observar y Rechazar en P4
(`programas/templates/programas/dispositivos/legajo/detail.html`) envían con `data-ajax`:
éxito `{ok, redirect}`, error HTTP 400 `{ok:false, errors}` con `motivo` o `__all__`.
Sin JS conservan el POST clásico con CSRF y mensajes al volver al detalle.
El 400 AJAX deja `aria-invalid`, suma el id del error a `aria-describedby` (derivado del control si el `<p>` no lo trae) y enfoca el primer campo con error.
Al corregir (`input`/`change`) o reenviar, el handler limpia error y ARIA sin quitar la ayuda.

## Variantes permitidas

- Campos en dos columnas: `<div class="grid grid-cols-1 sm:grid-cols-2 gap-4">`.
- Panel más ancho cuando suma un bloque de identificadores: `max-w-2xl` en vez de `max-w-[560px]`.
- **Panel ancho con índice de secciones**: `max-w-4xl` cuando el cuerpo trae 2 o más secciones largas (el formulario
  del tipo en «Registrar egreso»): el cuerpo es `data-indice-cuerpo` y suma `components/_indice_secciones.html` +
  `nodo-indice-secciones.js` (ficha `componentes/indice_secciones.md`). Con menos secciones, `max-w-[560px]` sin índice.
- Form fuera del panel scrolleable: el `<form id="…">` en el cuerpo y el submit del pie
  apuntándole con `form_id` de `_modal_footer.html`.
- **Form fuera del panel con confirmación previa**: si el pie envía el form de la página (`form_id`) pero el envío
  tiene que pasar antes por el modal («Confirmar recepción», `emergencia/kits/recibir.html`), el `<form>` lleva
  `@submit="if (!modalConfirmar) { $event.preventDefault(); if ($el.reportValidity()) modalConfirmar = true }"` y el
  botón que abre el modal es `type="submit"`: así Enter en un campo abre el modal igual que el clic, y nunca envía
  sin confirmar. El submit del pie del modal sí envía (con `modalConfirmar` en `true`).
- **Cuerpo de «Registrar egreso» compartido**: `programas/templates/programas/dispositivos/_form_egreso.html` es el
  cuerpo del `<form data-ajax>` (`EgresoForm` con `_field.html`, «Pertenencias devueltas» como `SwitchInput`, formulario
  del tipo `formulario_egreso` si lo pide, nota de consecuencia). Lo incluyen P4 (`legajo/detail.html`, un modal para
  todas las filas, con `estadia_egreso` para la línea «Ingreso … · N días») y P7 (`estadia/detalle.html`, sin esa
  línea). Cada pantalla conserva su encabezado, el `<form>` (URL de POST, `volver`) y el pie; el cuerpo no se copia.
  Con el formulario del tipo de 1 o más grupos el cuerpo va en secciones planas, sin tarjeta anidada (los campos fijos son la
  sección «Datos del egreso», cada grupo otra; `legajo/_formulario_tipo_secciones.html`); con 2 o más suma el índice y
  `max-w-4xl` (`formulario_egreso.varios_grupos`), con 1 queda el panel de 560 px sin índice. Sin formulario, como siempre.
  Con el panel ancho el form lleva `data-toast-temporal` (el aviso «Revisá los datos» se cierra a los 7 s y no tapa el pie).
  Los campos fijos viven en `_form_egreso_campos.html`.
  Los modales «Nuevo edificio» y «Editar edificio» de P4 (`legajo/detail.html`) suman, debajo de los datos del edificio y
  envuelto en `data-formulario-tipo-edificio`, el formulario «Crear edificio» del tipo con las mismas secciones planas
  (`_formulario_tipo_secciones.html`, prefijo `edificio-seccion`); con él el `<form>` lleva `enctype="multipart/form-data"`.
  El aviso «Los datos son del inmueble…» va **antes** del formulario del tipo (junto a los campos del edificio): lo del formulario
  es de esta institución. El modal «Vincular un edificio» suma, debajo de su aviso y en `<div class="contents" data-formulario-tipo-vincular
  data-url>` (vacío al abrir), la sección del tipo que el navegador pide a `dispositivos:edificio_formulario` (GET, `?edificio=<id>`) al
  elegir el edificio, igual que P3 con el cambio de tipo (script en línea de `legajo/detail.html`, sin archivo nuevo); su `<form>` lleva
  siempre `enctype="multipart/form-data"`. Los scripts que necesita todo formulario del tipo en un modal (buscador, condiciones,
  `NodoFormularioTipo`, firma) están en `legajo/_formulario_tipo_js.html`, que la página incluye UNA vez con egreso, edificio o vincular;
  `_estadia_modales_js.html` lo incluye solo si la página no lo hizo (`scripts_del_tipo_cargados`).
  Su ubicación usa la pieza «Domicilio con mapa» con `a_pedido` y `automatico` (Cambio 633): Google ubica la dirección sin
  botón y el envío AJAX espera la respuesta; un resultado aproximado no se guarda (`componentes/ubicacion_domicilio.md`).
  Un edificio de ubicación reservada sigue con latitud y longitud a mano, sin la pieza.
  Observar y Rechazar (P4) no tienen Form de Django: su `textarea` a mano es el canon de «Confirmación con motivo».
- **Modal por pasos que sigue un trabajo del servidor**: el encabezado queda fijo y el cuerpo con su pie es un fragmento
  (`#importacion-paso`, `tabindex="-1"`) que se reemplaza según el estado, con `_stepper.html` arriba. El JS de la pantalla
  consulta solo mientras algo corre y compara una versión que manda la vista, no el HTML (cada render trae otro token CSRF).
  Los envíos van por `data-ajax`; un paso que solo informa usa `_modal_footer.html` sin `accion_texto`. Una respuesta
  `{ok}` puede traer `nivel` («warning») para el tono del aviso de `_ajax_js.html`, o `message` vacío para que no haya aviso: tapa el pie del modal y el paso ya lo dice. Evidencia: «Importar personas» del
  detalle del relevamiento (`programas/templates/programas/becas/relevamientos/_importacion_modal.html`, Cambio 672).
- Título dinámico Nuevo/Editar: `titulo_x_text` (expresión Alpine) en `_modal_header.html`.
- Modal sin Alpine: `window.becasModal.bind(overlay, {onClose})` observa la clase `hidden` del
  overlay; Escape y cualquier `[data-becas-modal-cerrar]` llaman a `onClose`. Si el panel llega
  por `fetch` ya abierto (`data-edit-modal` en el overlay, `data-edit-modal-panel` en el panel), se
  hace `bind(modal, {onClose})` al inyectarlo y `destruir()` al cerrarlo. El fondo cierra solo si el
  `pointerdown` **también** fue afuera del panel: arrastrar desde un campo y soltar sobre el fondo
  no debe perder lo escrito. Evidencia: `programas/templates/programas/dispositivos/config/_edit_modal.html`
  y `tipo_detail.html` (P14): el JS de la pantalla solo conserva el cierre por fondo con `pointerdown`;
  foco, Tab atrapado y Escape los maneja `becas-modal.js` vía `bind`, y el envío del form `data-ajax` y sus
  errores los maneja `_ajax_js.html` (la pantalla cierra el modal con `becas-saved`; no escribe su propio `submit`).
  El cuerpo del modal «asignar relevamiento», compartido por P4 y P21, es el include
  `programas/templates/programas/dispositivos/relevamientos/_campos_asignar.html` (campos con `_field.html`, `wrapper_class=""`); suma el selector «Formulario del relevamiento» (`form.tipo`, solo si el edificio aloja a más de un tipo) y una `_alerta` `warning` cuando el tipo no tiene formulario).
- **Bloques alternativos por un switch**: un `SwitchInput` arriba (`<label class="inline-flex items-center gap-2 text-sm text-body" @change="flag = $event.target.checked">`)
  y los bloques con `x-show="flag"` / `x-show="!flag"`; el estado inicial sale del `value` del form en el `x-data` de la
  pantalla. Los campos ocultos viajan vacíos y el servidor decide. Consumidor: «Valida con SIIS» en `programa_list.html`.
- Modal anidado sobre otro: el de arriba atrapa Tab y Escape; el de abajo no se cierra.
- **Modal sin Alpine de dos pasos (buscar → alta)**: un solo `role="dialog"` con dos paneles
  —`<form role="search">` GET sin `{% csrf_token %}` (no muta) y el form de alta de siempre—, en el
  que el paso se alterna con la **clase** `hidden`: en un contenedor `.flex` el atributo `[hidden]`
  pierde contra `display:flex`. El paso 1 trae campo de búsqueda, resultados en `aria-live="polite"`
  (`role="status"` para «Buscando…» y el conteo), filas armadas con `createElement`/`textContent`
  (nunca `innerHTML` con datos del servidor), estado vacío con `_estado_vacio.html` sin `accion_url`
  (la acción es el botón «Crear … nuevo» del propio modal) y un tope visible («Hay más resultados»).
  El paso 2 suma «Volver a buscar» (`btn-tertiary mr-auto`) y se precarga con lo tipeado. Los tipos
  que no buscan abren directo en el paso 2, sin «Volver a buscar». Evidencia:
  `users/templates/user/_alta_rapida_modal.html` (territorial de Becas).
  El `agente` de Dispositivos (desde los modales de asignar/reasignar/crear relevamiento) pasa por el MISMO paso 1, con otro endpoint (`users:usuario_buscar_agente`, `data-action-agente` del form de búsqueda) y los textos por tipo (dos bloques `data-quick-user-vacio="territorial|agente"` y `data-quick-user-nuevo-texto`); el script del modal resuelve el tipo con la tabla `BUSQUEDA` (url, parámetros y fila por tipo): busca entre quien ya tiene el rol de agente y, desde el Cambio 408, entre los usuarios activos del backoffice sin él (no superusuarios ni ciudadanos del portal), y «Seleccionar» solo deja a esa persona en el `<select>` destino (no da ningún rol); quien no es asignable al edificio va con el botón deshabilitado y el motivo. Quien tiene cuenta pero no el rol llega con `sumable: true`, DNI y correo enmascarados y el botón `btn-brand btn-sm` «Sumar como agente» (`data-action-agente-sumar`): confirma con `ModernModal` (`type: 'confirm'`, sin `Swal.fire` nuevo) y recién ahí hace el POST a `users:usuario_sumar_agente`, que da solo el grupo sembrado de agente; si la respuesta trae `asignable: true` queda elegido en el `<select>` como con «Seleccionar», si no (personal de una institución del edificio) el modal avisa con un toast y no lo agrega. El botón aporta el edificio (`data-edificio-id`, o `data-edificio-source` en P4, donde el edificio se elige en el modal; sin edificio elegido avisa con un toast y no abre). Con el estado vacío en pantalla, el «Crear … nuevo» del pie (`data-quick-user-crear-pie`) se oculta y queda el del cuerpo, para que el botón no aparezca dos veces (Cambio 412); quien no tiene nombre ni apellido se muestra con su correo enmascarado. «Crear agente nuevo» pasa al paso 2, con correo obligatorio y sin los campos de institución, observación y clave. El botón «Crear agente» (include `programas/templates/programas/dispositivos/relevamientos/_boton_crear_agente.html`, `btn-tertiary btn-sm`, `data-quick-user="agente"`) va bajo el select de agente y su `data-user-select` es un selector único por modal (`#form-…-relevamiento select[name=asignado_a]`), solo si el servidor calculó `puede_crear_agente`.
- **Modal abierto por parámetro GET y armado por el servidor**: cuando el contenido depende del
  registro (un selector acotado por el edificio de la fila) y lo dispara un menú de fila, que solo
  navega. La vista lee `?<accion>=<id>`, valida que el registro siga siendo gestionable, arma el
  form y deja el `x-data` del modal en `true`; si no es gestionable no lo abre. Esos parámetros no
  cuentan como filtro (`hay_filtros` con exclusiones) ni viajan en la paginación. Al cerrarlo el
  parámetro queda en la URL y un recargue lo reabre: se acepta, porque evita JS propio. Evidencia:
  `programas/templates/programas/dispositivos/relevamientos/list.html` (P21): asignar,
  reasignar y cancelar piden datos; marcar como revisado usa la confirmación sí/no
  (`arquetipos/confirmacion.md`), sin formulario de datos adicional. El modal de asignación
  presenta Edificio, Agente territorial, Vence e Indicaciones en ese orden, en bloques apilados.
  Otro consumidor: «Ajustar» del stock del edificio
  (`programas/templates/programas/dispositivos/edificios/operativo/_stock_ajuste_modal.html`, `?tab=stock&ajustar=<insumo>`):
  el `x-data` de la página suma `modalAjustar: true` cuando la vista pasa `ajuste`, y el molde sigue siendo la golden
  `becas/config/programa_list.html` (el de P21 es solo evidencia de esta variante). Limitación: tras la recarga no hay
  disparador al que devolver el foco al cerrar, y cae en el `body`. Un saldo que cambió mientras se contaba (`SaldoCambio`)
  se resuelve reabriendo el modal con el saldo de ahora y un aviso, no con un mensaje en el campo. El aviso dice
  «Hay <cantidad> ahora (<unidad>)»: la unidad va como rótulo entre paréntesis, igual que en la tabla.
- **Paso previo de elección**: un modal con `<form method="get">` (sin `{% csrf_token %}` ni
  `data-ajax`, porque no muta) que elige el registro y reabre la pantalla con el modal del paso
  siguiente. Conserva la solapa y los filtros activos en `<input type="hidden">` armados en la
  vista, así el guardado vuelve a donde estaba. Evidencia: «Nuevo relevamiento» de P21.
  Sin elección no envía: `novalidate` y un `@submit` de Alpine muestran «Elegí un edificio para
  continuar.» en un `role="alert"` sobre la lista, en vez del aviso nativo del navegador (Cambio 447).
- **Alta que elige el registro adentro**: el esqueleto de la golden tal cual (botón `<button type="button" @click>` y modal
  con `x-show`, formulario con la página, sin parámetro GET: el GET es solo para lo que depende de un registro). El campo
  que elige el registro es un `<select>`, o va fijo y deshabilitado (usa el inicial e ignora el POST) con un solo candidato,
  y el POST cuelga del padre. Los ids llevan `auto_id` propio (`relev_%s`): la página ya trae otro campo `edificio`.
  Evidencia: «Nuevo relevamiento» del listado de relevamientos
  (`programas/templates/programas/dispositivos/relevamientos/list.html`).
- **Modales del Equipo**: viven en `legajo/_equipo_modales.html`, que `legajo/detail.html` incluye; piden al contenedor `modalEquipo`, `modalCrearPersona` y `modalAlcance`.
- **Modales de la estadía** (cambiar o asignar plaza, registrar egreso): viven en `legajo/_estadia_modales.html` (scripts del egreso en `_estadia_modales_js.html`), que `legajo/detail.html` y la solapa Estadías del edificio incluyen; piden al contenedor `modalCambio`, `modalEgreso` y `egreso`, y `next_url` opcional para volver a la página que los abrió.

## Prohibido

- `<style>` local o `[x-cloak]` propio; `style="backdrop-filter:blur(4px)"` (la clase compilada
  es `backdrop-blur-sm`).
- Labels con valores arbitrarios (`text-[13px] font-semibold mb-1.5`) o sin `for`.
- Texto de ayuda en `text-fg-danger`: la ayuda va en `text-body-subtle` y el rojo queda para
  el error.
- Overlay dentro del `space-y-*` de la página.
- Un modal propio sin `role="dialog"`, `aria-modal="true"` y `aria-labelledby`.
- `Swal.fire` nuevo.

## Checklist (la usa el revisor)

- [ ] `--arquetipo modal` OK y `--ratchet` con 0 nuevos.
- [ ] `x-becas-modal` presente y `becas-modal.js` cargado en `customJS`.
- [ ] `role="dialog"`, `aria-modal="true"`, `aria-labelledby` apuntando al `id` del título.
- [ ] Cuerpo `overflow-y-auto min-h-0`; header y pie `flex-shrink-0`; el pie se ve en pantallas bajas.
- [ ] Cada campo tiene label con `for`, `data-error="<campo>"` y, si hay errores generales,
      `data-error="__all__"`.
- [ ] El POST va por `data-ajax` con el include de guardado, o es un POST clásico con CSRF.
- [ ] Clic afuera, Escape y la X cierran; el foco vuelve al disparador.
