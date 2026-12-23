# Arquetipo · Formulario de página

**Golden (la única que se clona):** `programas/templates/programas/becas/config/segmento_form.html`
(29 líneas) + el include de campo `templates/components/_field.html`.
**Marcadores:** `scripts/design_audit.py --arquetipo formulario <archivo>`.
**Componentes:** page_header · field · form_errores · alerta · botones_badges.

No hay golden secundaria. La variante con `fieldset` por tipo es una regla de esta ficha.

## Cuándo

Alta o edición de un registro en su propia pantalla, con los campos de un Django Form o
ModelForm. Si el alta es corta y no vale perder el contexto de la lista, el arquetipo es
Modal. Si el usuario carga muchas filas de lo mismo, no es este arquetipo: frená.

## Esqueleto (copiar literal; cambiar solo lo que está entre <>)

```django
{% extends "includes/base.html" %}
{% load nodo_ui %}
{% block title %}<Módulo> · {% if form.instance.pk %}Editar{% else %}Nuevo{% endif %} <entidad>{% endblock %}

{% block main-content %}
<div class="space-y-5">
  {% url '<app>:<lista>' as url_lista %}
  {% with titulo_pagina=form.instance.pk|yesno:"Editar <entidad>,Nuevo <entidad>" %}
  {% page_header titulo=titulo_pagina volver_url=url_lista volver_label="<entidades>" %}
    {% bajada %}{% if form.instance.pk %}<qué se puede cambiar>{% else %}<qué se carga ahora y qué después>{% endif %}{% endbajada %}
  {% endpage_header %}
  {% endwith %}
  <form method="post" class="bg-white rounded-xl border border-base shadow-sm p-6">
    {% csrf_token %}
    {% include "components/_form_errores.html" %}
    {% for field in form %}{% include "components/_field.html" %}{% endfor %}
    <div class="flex justify-end gap-3 mt-6 pt-4 border-t border-light">
      <a href="{% url '<app>:<lista>' %}" class="btn-nodo btn-tertiary btn-base">Cancelar</a>
      <button type="submit" class="btn-nodo btn-brand btn-base"><i class="fas fa-check" aria-hidden="true"></i> Guardar <entidad></button>
    </div>
  </form>
</div>
{% endblock %}
```

Vista: `CreateView`/`UpdateView` (o función) con un Django Form o ModelForm. **La validación
vive en el form y en los servicios**, nunca en el template. Los widgets ya traen `nodo-field`
desde `INPUT_CLASS` de `programas/forms.py`: el template no agrega clases a los controles.
Un formulario armado por el constructor (P17) también: en P3, `_formulario_tipo.html` dibuja
el formulario «Crear dispositivo» del tipo con `programas.forms_dinamicos.RespuestasDisenoForm`
en **su propia tarjeta**, después de «Horario de atención» (surface canónica con encabezado
`px-5 py-4 border-b border-light`: `h2` «Formulario del dispositivo» + bajada `text-xs`, y cuerpo
`p-5` con un bloque por grupo —`h3` + bajada `text-xs`, `border-t border-light mt-5 pt-4` desde
el segundo—, campos con el campo canónico en `sm:grid-cols-2`). Sin formulario del tipo no sale
ni la tarjeta (el wrapper `data-formulario-tipo` es `contents`). Lo reemplaza `dispositivos:formulario_tipo_seccion` al cambiar el tipo; las condiciones las evalúa
`nodo-condiciones.js` y las repite el servidor. El form pasa a `multipart/form-data` por los
campos de archivo; el asterisco marca lo que exige «Enviar a validación».
Las pantallas que **exigen** el formulario (egreso, ingreso, «Crear edificio») juntan sus errores con `RespuestasDisenoForm.errores_completos()`. Egreso y «Crear edificio» (nuevo, editar, vincular) además cotejan el formulario vigente con el que se dibujó, con `formulario_del_tipo_cambio` (ocultos `formulario_tipo_diseno` y `formulario_tipo_version`); el ingreso no coteja.
El paso «Confirmar» del asistente de ingreso (P6) reusa la misma tarjeta con `formulario_titulo` y
`formulario_nota` por contexto (título «Formulario de ingreso», «Los campos con * son obligatorios para
confirmar el ingreso.»), dentro del mismo `<form enctype="multipart/form-data">`; ahí los obligatorios
visibles bloquean el ingreso. La lectura (solapa Datos de P4 y detalle de la estadía, P7) usa
`dispositivos/_formulario_respondido.html`: `section` con `border-t border-light mt-6 pt-5`, `h2` +
`badge badge-gray` con la versión, `h3` por grupo y `dl` en grilla.
La misma tarjeta va dentro del modal de egreso (P4 solapa Estadías y P7), debajo de los campos fijos y
envuelta en `data-formulario-tipo-egreso`; el modal manda `FormData`, así que los archivos suben. Con 1 o más grupos
no va la tarjeta (con 0 grupos sí): `legajo/_formulario_tipo_secciones.html` dibuja cada grupo como una sección del cuerpo del modal,
con índice si son 2 o más (`componentes/indice_secciones.md`); los campos son los mismos, vía `legajo/_formulario_tipo_filas.html`,
que también usa la tarjeta. Un archivo ya guardado se ofrece como «Ya cargado: <a>nombre</a>»: el enlace (`archivo_guardado_url`,
nueva pestaña, `/media/` protegido) sale de `urls_archivos` del form; sin URL es solo texto. Las
condiciones de las tres pantallas las monta `static/custom/js/nodo-formulario-tipo.js`
(`NodoFormularioTipo.montar`), que reemplazó los scripts inline de `legajo/form.html` y
`ingreso/paso_confirmar.html`.
Lo mismo vale para los forms chicos que viven en un modal, como `FormularioTipoNuevoForm`
(P17, «Nuevo formulario» del detalle del tipo): el select llega con `INPUT_CLASS` y el modal
solo pone etiqueta y error.

## Variantes permitidas

- Formulario con asistencia lateral (P3): grilla exterior
  `grid grid-cols-1 lg:grid-cols-3 gap-5`; contenedor del form
  `lg:col-span-2 min-w-0`; `aside space-y-5 min-w-0` con surfaces canónicas,
  encabezado `px-5 py-4 border-b border-light` y cuerpo `p-5`. Se apila en móvil.
  Conserva el esqueleto de la golden, sus campos y errores. Los paneles muestran
  información del dominio (duplicados y requisitos existentes), nunca reglas nuevas.
  El `<form>` es un contenedor `space-y-5` y no la tarjeta: la tarjeta de datos (errores,
  identidad con el estado, ubicación, responsable, horario de atención) y la del formulario del tipo
  son hermanas, y el pie queda **fuera** de ellas, después de la última.
  Estado mediante el parcial del módulo y pie `flex flex-wrap justify-end gap-3`.
  Puede sumar «Enviar a validación» si existe la transición, con su capacidad y alcance,
  guardando y enviando en una transacción del POST actual. En edición dice «Guardar cambios».
  Cuando está disponible el envío, Guardar es `btn-secondary` y Enviar es `btn-brand`;
  con JS, Enviar queda `disabled` mientras el resumen indique campos faltantes y se
  habilita al completarlos. Sin JS queda habilitado: siempre valida el servidor.
  En alta, el header de duplicados incluye `badge badge-warning` con la cantidad
  de coincidencias visibles, actualizada por la búsqueda existente (sin revelar ajenas).
  Un código duplicado bloquea el envío y lleva su aviso a la vista y al foco;
  el contenedor es enfocable con `tabindex="-1"` y conserva la alerta canónica.
  sin envío, Guardar conserva `btn-brand`. Campos en `sm:grid-cols-2`, nombre y textarea
  de ancho completo mediante `wrapper_class="sm:col-span-2"` del campo canónico.
  Evidencia: `programas/templates/programas/dispositivos/legajo/form.html` (P3).
  Se declara con `{# arquetipo: formulario + asistencia #}` en la primera línea: `design_audit.py --arquetipo formulario`
  le pide entonces el `<form>` como contenedor `space-y-5` (en vez de la surface en el `<form>`) y la grilla `lg:col-span-2`.
  «Cancelar» vuelve a donde se estaba: editando, a la ficha de la institución; creando, a la lista.
  Su JS no es inline: los archivos dispositivos-legajo-faltantes, -tipo, -franjas, -responsables y -duplicados de static/custom/js, uno por
  bloque (responsables y duplicados solo en el alta); lo que necesitan de Django viaja en `data-*` (la URL de duplicados,
  en `data-url` de su `<script>`) y los ids son los del form. Los tests de Node leen esos archivos.
  Los asteriscos marcan requisitos para validar (`marca_requerido`, sin cambiar `required`); la bajada lo explica y el borrador admite incompletos.
  «Responsables del dispositivo» (solo el alta, Cambio 411; `DispositivoForm(con_responsables=True)`): buscador múltiple con píldoras (`select data-buscador` de `nodo-buscador.js/css`, Cambio 450) de pares «Persona — Rol», con el `<label for>` dentro del `h2` de la sección, dentro de la tarjeta de datos y separado con `border-t border-light mt-5 pt-4`; mínimo uno, el error va en su `data-error="responsables"`. En el alta reemplaza a «Responsable y contacto»: debajo, «Datos de contacto: <nombre> · <teléfono>» de la primera píldora (`data-contacto-responsable`, texto `text-xs text-body-subtle`), y «Qué falta para validar» suma `data-faltante-responsable` (sin responsables / sin nombre o sin teléfono válidos en el perfil, nombrando a la persona por `data-persona`). En la edición (Cambio 459), si el Equipo tiene responsable, «Responsable y contacto» es de solo lectura: `h2` + bajada `text-xs text-body-subtle` («Se toman del primer responsable del Equipo…») + «<nombre> · <teléfono>» en `text-sm text-body`, y «Qué falta para validar» suma los mismos `data-faltante-responsable` de nombre y teléfono (sin el de «ninguno»). Un legajo sin responsables conserva los cuatro campos a mano.
  «Ubicación» (Cambio 493, fase 2): la localidad con el campo canónico y, debajo, a fila completa, la pieza
  `components/_ubicacion_domicilio.html` (domicilio → Google → marcador arrastrable, latitud y longitud como
  campos reales del form). La pantalla carga `_google_maps.html`, `nodo-ubicacion.js` y `nodo-ubicacion.css`.
  Latitud y longitud se validan con `core/coordenadas.py` (rango y «las dos o ninguna»), en el form.
  La coincidencia de nombre/localidad confirma con `ModernModal` canónico (`warning`, botón de marca); un error de búsqueda avisa con `window.toast`.
  La localidad es un `Select` común del campo canónico (`nodo-buscador.js/css` se cargan en P3 solo para
  los campos del formulario por tipo con presentación BUSCADOR, y se vuelven a montar al cambiar el tipo); un valor heredado fuera del catálogo se ofrece primero como
  «<valor> (cargado antes)». Horario de atención (solo informativo; no son los turnos de la Bitácora): las franjas guardadas van en la tabla canónica
  (`table w-full border-collapse` con `nodo-thead-row`/`nodo-th`, dentro de `overflow-x-auto`) con los campos ocultos del formset, y «Quitar»
  es `btn-tertiary btn-sm btn-fit`; la fila de carga usa el campo canónico en
  `sm:grid-cols-3` y «Agregar» es `btn-secondary btn-sm`, visible solo con JS. Sin JS,
  «Quitar» es el checkbox `DELETE` del formset. Un error que cruza filas va en la celda de su fila.

- **Formulario de un destino con tabla de cantidades** (Cambio 586, «Nueva entrega» de kits de Emergencia).
  Dos surfaces `bg-white rounded-xl border border-base shadow-sm p-6`: primero «Destino» (un `<form method="get">`
  con el campo canónico, que no escribe nada) y, con el destino elegido, el `<form method="post">` con la tabla
  canónica (`nodo-thead-row`/`nodo-th`/`nodo-td` dentro de `overflow-x-auto`, `<caption class="sr-only">`) de una fila por
  ítem: columna informativa «Le falta (estimado)» y el campo de cantidad con el control canónico (`campo_control`); la
  unidad va en `<span id="<auto_id>-ayuda">` y el input la nombra con `aria-describedby`. Lo que rechaza el servicio
  vuelve arriba con `_form_errores`. Pie: «Cancelar» `btn-tertiary` y la acción `btn-brand`. No usa la sesión: lo elegido
  viaja en un oculto y la vista lo revalida. Un enlace `btn-tertiary btn-sm` («Cargar lo estimado») rellena con un GET y
  no se ofrece cuando la pantalla ya está atada a algo (una reposición). Evidencia:
  `programas/templates/programas/emergencia/kits/nueva.html` (destino = una institución), que dibuja la tabla con la pieza
  `components/_tabla_cantidades.html` (`componentes/tabla_cantidades.md`),
  `programas/templates/programas/dispositivos/stock/entregar.html` (destino = una persona),
  `programas/templates/programas/dispositivos/stock/ingresar.html` (sin destino: el edificio lo fija la URL) y
  `programas/templates/programas/dispositivos/stock/traspasar.html` (destino = otro edificio del alcance); no pasan los
  marcadores de campo por grilla del auditor (la tabla es el control), se validan por revisión y con el test de la vista.
  El «destino» puede ser una persona: la superficie 1 es un GET con DNI y sexo; nombre y apellido se piden cuando el
  servicio contesta `PERSONA_SIN_DATOS`, cuando la persona sale de un alta manual, o cuando la consulta rechaza el dato
  y ya venían nombre o apellido (`views/stock.py`, `_mostrar_persona`). Si el alta rechaza un nombre que vino del
  Registro (el caso de los 200 caracteres), el error sube arriba del formulario pero no se pide el nombre; un POST rechazado no vuelve a consultar al Registro. La persona se anuncia con `_alerta` info y se revalida en el POST. Entre la alerta y el form va una
  superficie de solo lectura «Lo que recibió antes» (encabezado `px-5 py-4 border-b border-light`, tabla canónica escrita a
  mano: Fecha / Institución / «Qué recibió», tope de 20 recortado en el selector, `_estado_vacio` si no hay). El saldo va
  como columna informativa «En stock» de `_tabla_cantidades`.
  Variantes del módulo Stock con la misma pieza:
  - **«Ingresar stock»** (`stock/ingresar.html`) no tiene superficie GET: el destino —el edificio— ya lo eligió la URL.
    Una sola superficie `<form method="post">` con, en este orden, el `h2` del edificio, los tres campos canónicos
    (`origen`, `origen_detalle`, `comprobante`) en `grid grid-cols-1 sm:grid-cols-2 gap-4` y, bajo `border-t border-light
    pt-4`, la tabla `_tabla_cantidades` de **todos** los insumos activos del catálogo (columna informativa «En stock»;
    cantidad vacía = no entra de ese). Sin insumos activos, `_alerta` `warning` en vez del formulario. «Obligatorio con
    “Otro”» lo decide el servicio y vuelve en el campo; no hay JS ni Alpine.
  - **«Traspasar stock»** (`stock/traspasar.html`): la superficie 1 es un GET con un `select` «Destino» cuyas opciones son
    **solo** los pares que da `destinos_de_traspaso` (no escribe nada). Con destino elegido, la superficie 2 es el POST
    con el destino en un oculto, la tabla de los insumos **con saldo** en el origen («En stock»), la observación y el
    identificador del envío. Sin destinos posibles, `_alerta` `warning` con el motivo y sin selector; sin insumos con
    saldo, `_alerta` `warning` en vez de la superficie 2. Un destino que el servicio rechaza (alcance, estado) vuelve a
    la superficie 1 con el error en el campo, sin tabla.
  - Las tres pantallas de stock comparten `FormConTablaDeCantidades` (`programas/forms_stock.py`): campos
    `cantidad_<id>`, guarda de «un insumo pedido que ya no tiene fila no se descarta en silencio» y «cargá al menos un
    insumo». Cada una dibuja sus ocultos con `form.hidden_fields` y el `auto_id` propio de la vista.
  - El ajuste de **un** insumo no es pantalla sino modal AJAX: `AjusteForm` (mismo archivo) lleva en ocultos `item`,
    `saldo_visto` y `uuid_cliente`, y a la vista `motivo`, `cantidad_contada` (con `numero(0)`, tope
    `CANTIDAD_MAXIMA`) y `detalle`. Los errores de un oculto suben al error general; el resto de las reglas (detalle
    obligatorio, saldo que cambió) las decide el servicio. Ver `modal.md`.
- **Editar respuestas de un caso** (Cambio 671, `programas/templates/programas/becas/revision/formulario_respuestas.html`): el
  esqueleto de la golden con los grupos de `RespuestasCasoForm` dentro de la misma surface, cada uno con `h2 text-heading font-bold`
  y `border-t border-light mt-5 pt-4` desde el segundo, y sus celdas vía `dispositivos/legajo/_formulario_tipo_filas.html` (por eso
  no pasa el marcador del include de campo: se valida por revisión). Lo que no se edita pero mira una condición va en un `div hidden`,
  sin `name`. Las condiciones corren a la fecha en que la persona respondió: opción `hoy` de `NodoFormularioTipo.montar`. Se entra
  por «Editar respuestas» (`btn-tertiary btn-sm`) en el encabezado de la sección «Respuestas» del caso, solo mientras está pendiente.
- Campos agrupados: varios `{% for %}` sobre subconjuntos del form dentro de bloques con
  `h2 text-heading font-bold` + `border-t border-light pt-4`.
- Grilla de dos columnas: envolver los `{% include %}` de campo en
  `<div class="grid grid-cols-1 sm:grid-cols-2 gap-4">`.
- Acción auxiliar al lado de un campo: `btn-nodo btn-tertiary btn-sm` justo después del
  `{% include %}` de ese campo, condicionada por capacidad (como «Crear coordinador» en la
  golden, que es **de dominio** y no se copia).
- `fieldset` condicionado por tipo (`x-show` / `:disabled` con Alpine): adentro va **solo** lo
  que aplica a ese tipo. Un control común a todos los tipos se ubica **fuera** del `fieldset`,
  o queda deshabilitado y sin enviarse para el resto. Evidencia en el alta de relevamiento
  (`relevamiento_form.html`, `relevamiento_list.html` y `convocatoria_detail.html` de
  `programas/templates/programas/becas/relevamientos/`): el toggle de avisos por correo vale para
  territoriales y públicos y por eso quedó fuera del `fieldset` de tipo público, que conserva
  cupo y padrón.
- **Alta que no se puede hacer: se avisa, no se esconde.** Si el select de una referencia queda vacío
  (convocatoria pausada o cerrada, nadie asignable), el formulario o el modal se reemplaza o se acompaña con
  `{% include "components/_alerta.html" with tono="danger" … %}` que dice el motivo y qué hacer (con
  `accion_url` solo si el usuario tiene la capacidad del destino). El motivo se calcula en la vista, nunca en
  el template. Evidencia: `convocatoria_detail.html` (motivo de la vista), `relevamiento_form.html` y
  `relevamiento_list.html` (`form.sin_convocatorias`); la ayuda del select dependiente vive en el script de
  `_filtro_territorial.html`.
- Confirmación de borrado: misma estructura, con el texto del riesgo en
  `{% include "components/_alerta.html" with tono="danger" … %}` y la acción `btn-nodo btn-danger btn-base`.
- **Confirmación de borrado** (ya listada arriba): **no** pasa `--arquetipo formulario`, y está bien.
  No tiene campos (así que no hay `_field.html` ni `_form_errores`) y su acción primaria es
  `btn-nodo btn-danger btn-base`, no `btn-brand`. El modo de marcadores no modela esa variante:
  se valida por revisión. Evidencia: los cinco `*_confirm_delete.html` de Configuración, por ejemplo
  `configuracion/templates/configuracion/provincia_confirm_delete.html`.
- **Paso de un wizard:** es del arquetipo Wizard (ficha `wizard.md`). Un paso que es una lista de
  campos sigue este esqueleto y pasa los marcadores; uno cuyo control es un grupo de radios con
  descripción por opción **no** (no cabe en `_field.html`). Evidencia:
  `configuracion/templates/configuracion/programa_wizard_paso3.html` contra
  `configuracion/templates/configuracion/programa_wizard_paso2.html`.

## Prohibido

- `<h1>` propio, «← Volver» de texto, header dentro de la card.
- `class="nodo-field"` escrito en el template sobre un control del form (lo pone el widget).
- Labels con valores arbitrarios (`block text-[13px] …`): el label canónico es
  `block text-sm font-medium text-heading mb-1` y lo rinde el include de campo.
- `<style>`, `style=`, paleta cruda, SVG inline.
- Resolver reglas de negocio o permisos en el template.
- `{{ form.non_field_errors }}` escrito a mano: la pieza es `components/_form_errores.html`.

## Alcance de la golden

El include de campo emite `aria-describedby` / `aria-invalid` mediante `campo_control`; el handler AJAX mantiene ese contrato al recibir un 400.
`user/_alta_rapida_modal.html` que la golden incluye es **de dominio**: no se copia.

## Checklist (la usa el revisor)

- [ ] `--arquetipo formulario` OK y `--ratchet` con 0 nuevos.
- [ ] `{% csrf_token %}` presente y método POST.
- [ ] Todos los campos salen del form (nada de `<input>` suelto sin `name` del form).
- [ ] Pie con Cancelar (`btn-tertiary btn-base`) y Guardar (`btn-brand btn-base`), en ese orden.
- [ ] Título calculado con `yesno` para alta/edición y `volver_url` a la lista.
- [ ] Los errores generales se muestran arriba con `role="alert"`.
- [ ] La validación está en el form o el servicio, no en la vista ni en el template.
