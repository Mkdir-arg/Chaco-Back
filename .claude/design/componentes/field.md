# Componente · Campo de formulario (`components/_field.html`, `nodo-field`, `.nodo-checks`)

**Clasificación:** Canónico reutilizable. Pieza única.
**Evidencia:** `templates/components/_field.html`, `static/custom/css/nodo-forms.css`,
`core/templatetags/nodo_ui.py` (`campo_control`, `campo_wrapper_class`),
`programas/forms.py` (`INPUT_CLASS`).
**Consumidores de referencia:** `programas/templates/programas/becas/config/segmento_form.html`
(golden del arquetipo Formulario), `configuracion/templates/configuracion/secretaria_form.html`.

Es **una sola pieza para todo el repo**. Hasta FE-23 había dos —una en Becas y otra en
Dispositivos, con otro dialecto de label—: las dos se borraron.

## Invocación

```django
{% for field in form %}{% include "components/_field.html" %}{% endfor %}
{% with field=form.nombre %}{% include "components/_field.html" %}{% endwith %}
```

| Parámetro | Efecto |
|---|---|
| `field` | `BoundField` (obligatorio) |
| `wrapper_class` | clases del contenedor; por defecto `mb-4`. Un formulario cuya grilla ya separa con `gap`/`space-y` pasa `wrapper_class=""` |

Render de cada campo:

```html
<div class="mb-4">
  <label class="block text-sm font-medium text-heading mb-1" for="…">Etiqueta <span class="text-fg-danger">*</span></label>
  <input class="nodo-field" aria-describedby="id_campo-ayuda" …>
  <p id="id_campo-ayuda" class="mt-1 text-xs text-body-subtle">ayuda</p>
  <p id="id_campo-error" class="mt-1 text-xs text-fg-danger hidden" data-error="campo"></p>
</div>
```

- El asterisco sale de `field.field.required` o `campo.marca_requerido`; esta marca no cambia `required` y la bajada explica la transición que exige esos datos. También la usa el edificio deshabilitado (`required=False`) de `AsignarRelevamientoForm` (`programas/forms_dispositivos.py`), que es un dato obligatorio de la asignación. El mismo form suma `tipo` (select «Formulario del relevamiento», con la misma marca) cuando el edificio aloja a más de un tipo. El aviso «sin formulario» (`aviso_formulario`) lo calcula la vista y se lo pasa al form.
- La ayuda va en `text-body-subtle`; el rojo queda **solo** para el error.
- «Nuevo/Editar sector» (`SectorForm`, `programas/forms_dispositivos.py`, Cambio 429): suma `edificio`, un `Select` con solo los edificios vinculados al dispositivo (`dispositivo=` obligatorio en el form) y activos (Cambio 583: un sector en edición conserva su edificio aunque esté inactivo). Es `required` en el alta; en la edición no lo es pero lleva `marca_requerido`, porque se exige mientras el sector quede activo (`clean`) y un sector de baja no lo necesita. Sin edificios vinculados, la bajada dice «Vinculá un edificio a la institución desde su ficha, con «Vincular edificio»» (Cambio 435, texto de Cambio 570).
- «Sumar persona» al Equipo (`SumarMiembroEquipoForm`, `programas/forms_equipo_dispositivo.py`, Cambio 411): un `Select` único de pares «Persona — Rol» y un `SwitchInput` «Es responsable»; con `auto_id="equipo_%s"` para no chocar con otros formularios de la pantalla. Suma `tipo_contratacion` (Cambio 523): un `Select` obligatorio con `INPUT_CLASS`, opción vacía «Elegí el tipo de contratación» y las cuatro opciones de `MiembroEquipoDispositivo.TipoContratacion`, renderizado con `_field.html` entre el buscador y el switch «Es responsable»; `CrearPersonaEquipoForm` lo suma igual, entre «Rol» y el switch. El buscador «Persona» lleva `marca_requerido` (Cambio 569): asterisco sin cambiar `required`, porque lo que viaja es `persona_rol`.
- Localidad del edificio (`EdificioForm`, `programas/forms_dispositivos.py`, Cambio 527): `Select` del catálogo con `_opciones_de_localidad`, el mismo de `DispositivoForm`; sin variante nueva.
- El alta y la edición del edificio viven en la sección «Edificios» de la ficha de la institución (`EdificioForm`); no hay una solapa «Infraestructura».
- Campo ARCHIVO del formulario del tipo (`RespuestasDisenoForm`, `programas/forms_dinamicos.py`, Cambio 625): con un archivo ya guardado, `legajo/_formulario_tipo_filas.html` lo nombra en «Ya cargado: <nombre>» como enlace (`archivo_guardado_url`, nueva pestaña, `text-fg-brand hover:underline`) cuando el form recibe `urls_archivos`; sin variante nueva del campo. El formulario «Crear edificio» (`formulario_edificio_para`, `programas/forms_dispositivos.py`) lo usa igual en «Nuevo/Editar edificio» y, desde el PR 3, en «Vincular edificio» (la sección se pide al elegir el edificio y precarga lo ya respondido). Las URLs salen de la misma lectura que los valores precargados (`guardadas_y_urls`).
- Selector de agentes al reasignar un relevamiento (`ReasignarRelevamientoForm`, `programas/forms_dispositivos.py`): cada opción es «Nombre Apellido · usuario» (solo el usuario si no hay nombre), para distinguir homónimos; la ayuda del campo es la de la pantalla.
- «Corregir novedad» de la bitácora (`CorreccionForm`, `programas/forms_bitacora.py`, Cambio 426): suma `personas` (`ChipsSelectMultiple`) y `adjuntos` (`AdjuntosField`) con los mismos campos del alta, sin variante nueva; desde el Cambio 436 también `quitar_adjuntos` y `quitar_personas` (`_IdsField`, ids de las casillas «Quitar» de la novedad elegida, `.nodo-checks`; el servicio los valida contra los de esa novedad); el formulario lleva `auto_id="id_corr_%s"` porque convive con el modal de alta en la misma página.
- Tipo de dispositivo (`TipoDispositivoForm`, `programas/forms.py`, Cambio 499): suma el interruptor «Ubicación reservada» (`SwitchInput`, no `CheckboxInput`) en `_tipo_form_fields.html` con el mismo marcado de label, ayuda y `data-error` que «Maneja sectores y plazas»; sin variante nueva. La ayuda de «Lleva stock de insumos» sale de `help_texts` del form y avisa que sin eso la mesa no puede enviar kits (Cambio 661).
- **El `<p>` del error está siempre**, con `data-error="<campo>"` y oculto mientras no haya
  texto: es donde el guardado AJAX (`programas/templates/programas/becas/_ajax_js.html`) lo
  escribe sin recargar. En un form con prefijo (el formulario del tipo dentro del modal de
  egreso: control `formulario-pg-<pk>`, error `data-error="pg-<pk>"`), `_ajax_js.html` busca
  primero el nombre exacto y, si no hay, el control que termina en `-<clave>`; al corregir, va
  sacando el prefijo hasta dar con el `<p>`. Así el campo con prefijo recibe `aria-invalid`, foco
  y limpieza igual que uno sin prefijo.
- **ARIA:** `aria-describedby` apunta a la ayuda, y suma el error **solo cuando hay error**
  (si no, cada campo se leería con una descripción vacía); con errores el control lleva
  además `aria-invalid="true"`. Lo pone `{% campo_control field %}`, porque una plantilla no
  puede llamar a `BoundField.as_widget(attrs=…)`.
- En AJAX, el 400 suma ese ARIA (deriva `<id del control>-error` si falta), enfoca el primer campo con error y limpia al corregir/reenviar, conservando la ayuda.

## La clase del control la pone el widget

`nodo-field` llega desde `INPUT_CLASS` en los widgets del form (`programas/forms.py`), **no desde
el template**. Un control escrito a mano en el template (un filtro, un campo de un modal que no
sale del form) sí lo lleva en el markup:
`<select name="estado" class="nodo-field" aria-label="Estado">`.

No hay «clases equivalentes»: es `nodo-field` o nada.
## Dos formularios en la misma pantalla: el `auto_id` lo decide el form

La pieza arma tres `id` a partir del `BoundField`: `field.id_for_label` para el `<label for>` y
`{{ field.auto_id }}-ayuda` / `{{ field.auto_id }}-error` para la ayuda y el error. Con el
`auto_id` de fábrica de Django (`id_%s`) eso sale del **nombre del campo**, así que dos
formularios distintos renderizados en la misma página con un campo que se llama igual dejan
`id` repetidos: el `<label for>` apunta al control del otro form y el lector de pantalla anuncia
el error equivocado.

Se resuelve dándole `auto_id` propio a uno de los dos (`kwargs.setdefault("auto_id", "id_<algo>_%s")`
en su `__init__`), **no** `prefix`: `prefix` cambia también el `name` del POST y obliga a tocar la
vista que lo procesa. Caso vivo: `VolverACampoForm` y `ReprogramarForm` comparten `fecha_hasta` en
el detalle del relevamiento, y el primero declara `AUTO_ID = "id_volver_%s"`. Lo mismo hace
`IngresoAltaMinimaForm` (`programas/forms_ingreso.py`) con `id_alta_%s`: convive con `IngresoPersonaForm`,
que también tiene `dni`, en el paso 1 del ingreso a un dispositivo (Cambio 375).
El buscador del paso 1 (`IngresoPersonaForm`) no tiene sexo: `IngresoSexoForm` (`auto_id` `id_sexo_%s`, DNI deshabilitado y tomado de la sesión) lo pide en su propia tarjeta «Consultar el Registro de Personas» solo si la persona no está en el legajo. Es un `<form>` con su `csrf_token`, un oculto `accion=consultar_registro`, un oculto `persona` y `_field.html` para cada campo —el error del sexo sale por el mismo mecanismo que el de cualquier campo—; el botón «Consultar» es el primario y el «Continuar» del buscador pasa a secundario mientras esa tarjeta está visible. Las opciones del select de sexo y las del género del alta mínima son una sola lista (`OPCIONES_DE_SEXO_O_GENERO` en `programas/forms_ingreso.py`).
El `dni` de `IngresoPersonaForm` lleva además `data-sugerencias-*` (`attrs_sugerencias`, ficha `sugerencias.md`) con su
propio aviso de vacío (Cambio 416): es mejora progresiva, el campo sigue siendo un `TextInput` común.

De `programas/forms.py` la evidencia de diseño es **`INPUT_CLASS`, los `widget=…` que la usan y `marca_requerido`**;
el resto del archivo es validación de dominio (`clean_*`, validaciones cruzadas) y no define nada
visual. Un cambio ahí que no toque `INPUT_CLASS`, un widget ni `marca_requerido` no mueve esta ficha.
Caso: los `clean_dni` de `programas/forms.py`, `forms_dispositivos.py`, `forms_equipo_dispositivo.py` y `forms_ingreso.py` validan con `core.dni.validar_dni_ingresado` (Cambio 635: un DNI con letras se rechaza con `MENSAJE_DNI_INVALIDO`); es validación de dominio, sin cambio de widget ni de clase. El placeholder del DNI deja de pedir «sin puntos».
Caso: `RevisionPersonasFiltroForm` (filtros GET de la bandeja de revisión) solo valida la entrada; sus controles los escribe la plantilla del listado dentro de `data-dynamic-list-filters` y no usan `INPUT_CLASS`.

**Un campo que sale del form sale también de los modales que lo dibujan a mano.** Los modales de
requisito escriben sus controles sin `{{ form.campo }}` en la edición; cuando `RequisitoNativoForm`
dejó de tener `orden` (Cambio 264, el orden pasó al arrastre), el widget y los controles
`name="orden"` de las cuatro pantallas se fueron en el mismo diff. Un input que el form ya no lee es un control que no
guarda nada.

**Formularios armados en runtime: queda uno.** El F-00 de Dispositivos (`F00DinamicoForm`) armaba
sus campos leyendo la configuración del tipo y les ponía `INPUT_CLASS`/`CHECKBOX_CLASS` a mano,
igual que el constructor de Becas. Se fue con `CampoTipoDispositivo` (MVP v2, release A), así que
el único form dinámico vivo es el de Becas: si hace falta volver a rendir un formulario
configurable, el molde es ese y no uno nuevo.

**Campo de archivo: `accept` junto a `nodo-field`.** Los `ClearableFileInput` que aceptan adjuntos
llevan `attrs={"class": INPUT_CLASS, "accept": ACCEPT_ADJUNTO}` —la constante vive en
`core.validators` y se arma desde `ADJUNTO_EXTENSIONES`, la misma lista blanca que valida el
servidor (SEC-15); `programas/forms.py` y `legajos/forms/contactos.py` la importan de ahí—. El
`accept` es **comodidad del selector de archivos, no validación**: se saltea cambiando el filtro
del diálogo, y quien rechaza es el validador del campo. Escribir la lista a mano en el template o
en el widget duplica una regla que ya tiene dueño.

**Un campo que el negocio congela se deshabilita, no se saca.** Cuando una regla hace que un
campo deje de poder cambiarse —el segmento de una convocatoria que ya tiene relevamientos,
BEC-06—, el form le pone `disabled=True` y un `help_text` que dice el motivo. El control sigue
renderizado con su valor y con `nodo-field`: esconderlo dejaría la pantalla sin mostrar un dato
que el operador necesita leer, y `disabled` además hace que Django ignore lo que venga en el
POST, así que la regla no depende del navegador.

**Un campo que el formulario no pidió sale del form, no se deshabilita.** Es el caso opuesto al
congelado: no hay dato que leer. En la revisión de Becas, si la foto del caso ocultó el grupo
Apoderado y el caso no trae apoderado, `FormularioRevisionForm(pide_apoderado=False)` saca los cinco
`apoderado_*` y `_contacto.html` dibuja el badge «No se pidió» en su lugar. Sacarlo del form —no
solo del template— es lo que evita que el POST, que llega sin esos campos, vacíe las columnas o
exija el dato. Si el caso ya tiene un apoderado cargado, el form lo pide igual y el control se
dibuja con su valor.

## Selector múltiple apilado

**Variante armada por Alpine:** «Corregir novedad» de la bitácora (Cambio 436, `bitacora.html`) usa `.nodo-checks` con filas `<label><input type="checkbox" name="quitar_…">` que Alpine arma desde `corregibles_datos` (adjuntos y personas actuales de la novedad elegida); no pasan por un widget de Django (`CorreccionForm.quitar_*` solo recibe los ids).

El contenedor del campo lleva `.nodo-checks`: el widget de Django queda como grilla de filas
clickeables, caja de 18 px con `accent-color` de marca y `:focus-visible` con anillo. Lo consumen
el paso 2 del portal (`portal/templates/portal/inscripcion/paso2.html`), la vista previa del
constructor —que lo espeja con sus propias clases— y el bloque «Quitar corrección» del modal
«Completar datos para SIIS» (`revision/_detalle/_modales.html`, `DatosSiisForm.quitar`).

Cuando el campo de checks convive con una grilla de campos normales va **fuera** de la grilla,
separado con `border-t border-light mt-2 pt-5`: metido adentro de `sm:grid-cols-2` queda en media
columna y las filas se cortan. El label de un `CheckboxSelectMultiple` no apunta a un control
único, así que ahí va un `<p class="block text-sm font-medium text-heading mb-1">` y no un
`<label for>` sin destino.

El bloque de checks **no** lleva recorrido de `.errors` cuando su form no se re-renderiza inválido: el modal
«Completar datos para SIIS» no es AJAX y su vista arma un solo aviso con todos los errores y redirige (ALR-8),
así que ese markup sería muerto y simularía una validación inline que no existe. Donde el form sí vuelve
renderizado —un formulario de pantalla completa—, el error va como en el resto de `_field.html`.

**Caja con scroll para listas largas.** Cuando las opciones pueden ser decenas, el contenedor
`.nodo-checks` va además con `max-h-64 overflow-y-auto rounded-lg border border-base p-3`
(`max-h-96` no está compilada) y `role="group"` + `aria-labelledby` apuntando al `<p>` del título.
Consumidor: «Segmentos asignados (Becas)» del ABM de Usuarios (`users/templates/user/user_form.html`),
con un `ModelMultipleChoiceField` + `forms.CheckboxSelectMultiple`. Lo que el operador ve pero no puede
elegir (segmentos de otro coordinador o inactivos) **no es una opción**: va debajo como badges
`badge badge-gray badge-sm` con candado, texto «Solo lectura…» y el servidor lo conserva al guardar.
En la **ficha propia** (#1114, Cambio 453) el bloque «Roles por ámbito» se muestra entero pero de solo
lectura: cada checkbox lleva `disabled`, «Limpiar» también, y bajo el subtítulo va un
`<p class="mt-1 text-sm font-semibold text-body">` con la ayuda del campo («Tus roles los cambia otro
administrador.»). No hay pieza nueva: la regla la hace valer el servidor, el `disabled` solo la muestra.

## Chips de selección múltiple y switch

Dos presentaciones de controles que **ya existen** en Django, con widget propio en
`core/widgets.py` y CSS en `static/custom/css/nodo-forms.css`. El template sigue siendo
`_field.html`: la clase la pone el widget, no el template.

| Qué | Widget | Clase | Es |
|---|---|---|---|
| Selección múltiple en píldoras | `ChipsSelectMultiple` (sobre `CheckboxSelectMultiple`) | `.nodo-chips` en el contenedor | un checkbox real por chip; validación, `cleaned_data` y POST sin cambios |
| Interruptor encendido/apagado | `SwitchInput` (sobre `CheckboxInput`) | `.nodo-switch` en el input | un `<input type="checkbox" role="switch">`; pista 34×18 px, perilla 14 px |

```python
servicios = forms.MultipleChoiceField(choices=SERVICIOS, widget=ChipsSelectMultiple, required=False)
autoriza = forms.BooleanField(widget=SwitchInput, required=False)
```

- **Casilla que muestra otros campos** (`TipoDispositivoForm`, «Maneja sectores y plazas»): el widget lleva `x-model` sobre un `x-data` del template y los campos dependientes `x-show`, sin `x-cloak`: sin JS se ven siempre y el servidor decide en `clean()`.
  Los cinco booleanos del tipo (`maneja_sectores_plazas`, `plaza_obligatoria_al_ingresar`, `ubicacion_reservada`, `maneja_stock`, `activo`) son `SwitchInput`
  —mismo nombre de campo y mismo valor que con la casilla— con el texto al costado (`<label class="inline-flex items-center gap-2 text-sm text-body">`).

- **Accesibilidad de los chips:** el contenedor es `role="group"` con `aria-labelledby` hacia el
  label de `_field.html` (que ahora lleva `id="<auto_id>-etiqueta"` y omite `for` cuando el widget
  no tiene un único control). La ayuda y el error cuelgan del grupo, no de cada chip. La clase
  `nodo-chips` y los `aria-*` van solo en el contenedor.
- **Chip elegido:** tonos de `badge-brand` (fondo, borde y texto), negrita. Chip no elegido: borde
  base. Chip `disabled`: `--bg-disabled` + `--text-fg-disabled`. El input queda fuera de la vista
  pero enfocable: el foco se ve en el chip (`:has(input:focus-visible)`).
- **Switch:** `on` = `--bg-brand`, `off` = `--bg-gray`; la perilla se dibuja sobre el propio input
  (`appearance: none`). Con `_field.html` el label queda arriba y el interruptor abajo; para el
  texto al costado (listas de capacidades) va un `<label class="inline-flex items-center gap-2 text-sm text-body">`
  envolviendo `{{ form.campo }}` y el texto.
- **Cuándo cada uno:** pocas opciones visibles a la vez (≤ 8) → chips; una sola opción sí/no que
  se enciende o apaga → switch; muchas opciones o en columna → `.nodo-checks` (arriba).
- Un chip **no** es un badge (no informa un estado: se elige) ni un filtro: para filtrar un
  listado, la píldora de `filtros.md`.
- **Lo que el mockup muestra y esta pieza no cubre** (la primera pantalla no lo busca acá):
  chip como filtro de **selección única** (P10, bitácora: sería un `RadioSelect` con la misma
  presentación, sin probar); chip con «✕» o «+ agregar»; chip deshabilitado al 55 % de opacidad
  (acá, tokens de deshabilitado); chip elegido distinguido por color y negrita, sin marca
  adicional; switch sin ajuste para el modo de alto contraste de Windows.
- Lo que el mockup del MVP muestra como chip con «✕» o «+ agregar» (instituciones del alcance)
  **no** es esta pieza: es un selector con alta, que no existe.

## Campos dentro de un modal

En un modal con guardado AJAX el campo va con `_field.html` y `wrapper_class=""`: el cuerpo
`space-y-5` (o la grilla `gap-4`) ya separa, y el `<p data-error="<campo>">` del include es donde
el guardado AJAX escribe el error inline. Pantallas que lo usan: la bitácora (P10), «Sectores y
plazas» (P5) y el cuerpo compartido `programas/templates/programas/dispositivos/_form_cambio_plaza.html`
(P4, P5 y P7). El error general (`data-error="__all__"`) va adentro del primer bloque, no como hijo
directo del cuerpo. Un texto de ayuda propio del modal va en el `help_text` del form, no en el template.

La golden del arquetipo Modal (`programa_list.html`) conserva el campo escrito a mano, que es
equivalente y por eso no se migra:

```django
<label for="{{ form.campo.id_for_label }}" class="block text-sm font-medium text-heading mb-1">Etiqueta <span class="text-fg-danger">*</span></label>
{{ form.campo }}
{% if form.campo.help_text %}<p class="mt-1 text-xs text-body-subtle">{{ form.campo.help_text }}</p>{% endif %}
<p class="mt-1 text-xs text-fg-danger hidden" data-error="campo"></p>
```

## Prohibido

- Un `_field.html` propio por módulo. Hay **uno solo**, y labels con valores arbitrarios
  (`block text-[13px] font-semibold mb-1.5`, el dialecto que tenía Dispositivos) no vuelven.
- `class="nodo-field"` escrito en el template sobre un control que sale del form.
- Label sin `for`.
- Validar en el template: la validación vive en el Django Form y en los servicios.

## Select de catálogo geográfico (Provincia y Localidad)

`programas/forms.py` arma estos campos como `select` con `INPUT_CLASS`, igual que el resto. La
Localidad declara `depende_de` y el paso 2 del portal la filtra con `nodo-cascada-geo.js`.
