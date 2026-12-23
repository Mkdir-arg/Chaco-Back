# Dominio · Becas

Contratos que **solo existen en Becas**. Se componen con las piezas canónicas del inventario y
**no son molde** para otros módulos: convocatoria, segmento, subsegmento, cupo, lista de espera,
beneficiario, relevamiento, padrón y SIIS no se trasladan a un módulo que no los tenga.

---

## Mapa de estados

Un color por estado en todas las pantallas. **El mapeo estado → badge vive solo en estos parciales
y las pantallas los incluyen; no repiten el `if`.** Tests: `programas/tests/test_estado_badges.py`.

| Objeto | Parcial | Reglas |
|---|---|---|
| Caso | `programas/templates/programas/becas/_formulario_estado_badge.html` | `estado`: Enviado `badge-warning`, Aprobado `badge-success`, Rechazado `badge-danger`, Baja `badge-gray` «Dado de baja». Con `en_espera_activa` **suma** un `badge badge-warning` «Lista de espera» sin dot: la lista de espera no es un estado. Con `informativa` (convocatoria que no otorga beneficio) el Enviado se rotula «Recibido»: solo la etiqueta. `color_enviado` y `dot` quedan por compatibilidad; el dot va siempre |
| Relevamiento | `programas/templates/programas/becas/relevamientos/_estado_badge.html` | `rel`: «Vencido» suma `badge-warning`, igual que la convocatoria vencida |
| Convocatoria | `programas/templates/programas/becas/_convocatoria_estado_badge.html` | `convocatoria`: precedencia `pausa_efectiva` «Pausada» warning > activa y `esta_vencida` «Vencida» warning > `activo` «Activa» success > «Cerrada» gray |
| Programa, segmento y subsegmento | `programas/templates/programas/becas/_pausable_estado_badge.html` | `objeto`: «Pausado» warning > `activo` False «Inactivo» gray > «Activo» success. Usa `pausa_efectiva`; `solo_manual=True` mira solo `pausado`, para las pantallas de programa que muestran el bloqueo del sistema externo como badge aparte |

Todos con `badge badge-<tono> badge-dot`. **Pausado nunca es danger** y apagado es gris, no rojo.

**Convocatoria informativa** (`Convocatoria.ocupa_cupo` en falso, análisis 1509): no es un estado
sino un **badge adicional** `badge badge-gray` «Informativa», sin dot, que vive solo en
`programas/templates/programas/becas/_convocatoria_informativa_badge.html` (`convocatoria`) y se
incluye al lado del badge de estado de la convocatoria (listado, detalle), del relevamiento
(detalle) y del caso (encabezado de la revisión). En el caso, además, una `_alerta.html` tono
`info` «Convocatoria informativa» y sin las secciones de SIIS ni «Acciones de revisión». El check
se dibuja solo con `programas/templates/programas/becas/_ocupa_cupo_campo.html` (`field`) en las
**tres** pantallas que guardan la convocatoria —pantalla de alta, modal del listado y edición del
detalle—: un checkbox que no viaja en el POST se lee como falso. Se deshabilita con el primer
inscripto (el segmento y el subsegmento, ya con el primer relevamiento). En el dashboard la fila suma el mismo badge en `becas-dashboard.js`, y Pendientes y Cupo
muestran «—» y «no ocupa cupo».

Un módulo nuevo arma **su propio** parcial de badges con el mismo patrón:
`programas/templates/programas/dispositivos/_estado_badge.html` es el de Dispositivos. El mapeo también puede vivir en el servicio o selector del módulo, que
entrega texto y `tono` y el template dibuja `badge badge-dot badge-{{ tono }}` sin decidir nada:
así lo hace la estadía de Dispositivos (`ESTADOS_VISIBLES` de `programas/services/estadias.py`,
que leen el detalle del dispositivo, la solapa del legajo y el detalle de la estadía (P7)). De ese
módulo, `ESTADOS_VISIBLES` es contrato visual: el resto (ingreso, egreso, asignación, cambio de plaza, reserva y consulta de reservas abiertas) es dominio. **Apagado es gris, no rojo**: «Inactivo», «Cerrado» y «Sin datos» nunca van en
`badge-danger` ni en `text-fg-danger`.

Para la institución, `TONOS_ESTADO` y `estado_de_dispositivo` de
`programas/services/dispositivos.py` entregan el texto y tono del header P4/P19. El
parcial `_estado_badge.html` acepta modelos y dicts: resuelve `get_estado_display` en
el template y obtiene el tono con el filtro `tono_estado_dispositivo`, que lee el mismo
`TONOS_ESTADO` (desconocido → gray). `estado_de_tipo` conserva Activo/success e Inactivo/gray en P14.
`dispositivos_de_institucion(user, capacidad)` de ese mismo servicio es `puede_operar_institucion` como queryset (alcance sobre toda la institución, no solo ciertos edificios): decide en una consulta si la ficha propia del edificio ofrece «Editar edificio» (`url_editar`, hacia el modal de edición en la ficha de esa institución).
`miembros_del_edificio(dispositivo, edificio_pk)` del mismo servicio arma el Equipo que ve la página operativa del edificio: miembros vigentes de esa institución con alcance Institución, o con alcance Edificios que incluya este edificio.
«Enviar a validación» exige además los obligatorios visibles del formulario «Crear dispositivo»
del tipo (`_exigir_formulario_del_tipo`), y sus faltantes entran al mismo resumen lateral de P3.
Antes de exigir los datos, «Enviar a validación» y «Validar» ponen al día el contacto del legajo
con el primer responsable vigente del Equipo (`_sincronizar_contacto`, Cambio 459); por eso un
teléfono faltante se resuelve en el perfil de esa persona y el resumen de P3 lo pide ahí.
«Cerrar» e «Inactivar» rechazan con gente adentro y dicen las cifras (`_exigir_cierre_sin_compromisos`, `_liberar_reservas_al_inactivar`: el cierre
también con reservas; inactivar libera las reservas comunes), y `exigir_institucion_en_estado` decide según el estado qué se puede reservar, prestar o
reubicar (Cambio 536). El mapa deja de ofrecer «Reservar» y «Prestar» fuera de activa y «Reubicar» en cerrada: es dominio, sin cambio visual.
«Enviar a validación» se ofrece desde borrador, observado y rechazado (`estados_desde_los_que_se_envia`; Cambio 407), y «Ingresar persona» solo a quien `puede_ingresar_persona` deja entrar (`dispositivo.admitir` con alcance —desde el Cambio 446, solo el Equipo del dispositivo— y `ciudadano.ver`): el servicio es la fuente y el template solo lee la bandera. Un dispositivo inactivo se reactiva (`reactivar_dispositivo`, traza `REACTIVADO`, misma capacidad que inactivar; Cambio 409) y el cerrado no vuelve.
Los tags `estado_dispositivo` y `estado_tipo_dispositivo` solo presentan esos datos, sin consultas.

En `ESTADOS_VISIBLES`, una estadía activa se presenta como «Alojada» (`info`) y una
egresada como «Egresada» (`gray`). El motivo y destino obligatorios del egreso y la
exclusión de intervalos de alojamiento superpuestos en el ingreso son validaciones de dominio:
no agregan estados ni alteran los textos y tonos de ese mapa.
En el mapa de estadías, `ACTIVA` entrega «Alojada»/`info` y `EGRESADA`, «Egresada»/`gray`.
Los estados de `ReservaPlaza` no alimentan ese badge: consumir o liberar una reserva
no agrega estados visuales al alojamiento.

---

## Identificadores de integración (programa y segmento)

Evidencia: `programas/templates/programas/becas/config/_siis_programa_modal.html` (bloque del pop
up «Detalle SIIS», que `programa_detail.html` incluye con `identificadores_programa=programa`) y
`programas/templates/programas/becas/config/segmento_list.html` (modal «Editar segmento»), que
`programas/templates/programas/becas/config/_segmentos_table.html` alimenta.
El checkbox del modal usa `.nodo-checks`: `focus:ring-brand` solo colorea un anillo que el checkbox canónico no activa.

Estado en SIIS: el aviso «SIIS inactivo» (badge y alerta `bg-warning-soft` de `programa_detail.html`,
`segmento_detail.html`, `_segmentos_table.html` y `_siis_programa_modal.html`) es **informativo**: no
pausa el programa ni sus hijos, y solo frena el alta en SIIS desde el proceso masivo. El selector de
convocatoria de `RelevamientoForm` (`programas/forms.py`) excluye por pausa manual, no por SIIS.
Las opciones del selector de convocatoria llevan `data-segmento` y las del de territorial `data-segmentos`
(ids separados por espacio: un territorial puede tener varios segmentos); el filtro dependiente de
`_filtro_territorial.html` compara por pertenencia, no por igualdad.

Programa que no valida con SIIS (`programa.valida_siis` falso, sin `siis_programa_id`): las pantallas de
configuración y la revisión del caso ocultan todo lo de SIIS —columna «ID SIIS» en «—», botón y modal
«Detalle SIIS», identificadores, `destino_siis` del requisito y las tarjetas de resultado y alta
(`siis_aplica`)—, sin cambiar el resto. En `segmento_list.html` el bloque de identificadores se esconde con
`programas_sin_siis_ids` (`json_script`) y el programa de la fila.

Contrato: los identificadores que viajan a un sistema externo se editan como `input type="number"`
con `nodo-field`, agrupados en una grilla (`sm:grid-cols-3` en el programa, `sm:grid-cols-2` en el
segmento, que no repite los que son únicos por programa) y **siempre dentro del pop up del
registro al que pertenecen**, separados del resto con `pt-4 border-t border-light` y un título.

- El pop up que los suma ensancha su panel a `max-w-2xl` (sin el bloque sigue en `max-w-[560px]`)
  y **no repite arriba, como dato de solo lectura, ningún identificador que abajo sea editable**:
  el valor que informó la integración va bajo su propio campo, en la línea del nombre técnico.
- El `<form>` vive en el cuerpo scrolleable con `id`, y su submit en el pie fijo del modal
  apuntándole con el atributo `form=`, al lado de «Cerrar» (`btn-tertiary` + `btn-brand`).
- Cada campo lleva la etiqueta en lenguaje del usuario y debajo, en `text-xs text-body-subtle`, el
  nombre técnico que espera el servicio (`jurid · el catálogo informó #28`), porque quien los
  completa los copia de una comunicación del organismo. El `placeholder` dice de dónde sale el valor por defecto si se deja vacío.
- Cuando un valor editado difiere del que trajo la integración, la pantalla lo dice en la alerta
  inline tonal de arriba del formulario —`rounded-lg bg-warning-soft border border-warning-subtle`,
  `role="alert"`, un `<li>` por identificador contrastando «se manda #X» contra «el catálogo
  informó #Y»— y el formulario se sigue pudiendo guardar: es una advertencia, no un bloqueo.

---

## Panel de integración con el sistema externo en el caso

Evidencia: `programas/templates/programas/becas/revision/_detalle/_siis_resultado.html` y
`programas/templates/programas/becas/revision/_detalle/_siis_envio.html`, y `programas/templates/programas/becas/config/_siis_programa_modal.html`.

Patrón para informar el estado de un intento contra un sistema externo: surface estándar con
header `px-5 py-4 border-b border-light` e ícono `text-fg-brand`; dentro, el último intento como
`badge` con texto (`badge-success` enviado, `badge-warning` incompleto o error técnico,
`badge-danger` rechazado) más fecha y usuario a la derecha en `text-xs text-body-subtle`, y el
identificador externo en un `dl`.

El detalle por campo va en la alerta inline tonal (`role="status"`) como lista `campo — mensaje`:
**la plantilla nunca decide la forma del dato**, la vista normaliza a `[(campo, mensaje)]` porque
el sistema externo devuelve listas y las validaciones locales frases sueltas.

Las acciones (`btn-secondary` para corregir, `btn-brand` para enviar o reenviar) se ocultan cuando
el caso tiene un **intento vigente** —uno que ocupa el caso, no simplemente el último— o falta la
capacidad: la pantalla no ofrece lo que el servicio no haría. Dos estados más del intento (Cambio 127):
`badge-info` «En proceso» mientras la llamada está en vuelo y `badge-warning` «Resultado incierto»
cuando no se sabe si el otro lado la procesó; en los dos, en lugar del botón va una alerta inline
tonal warning (`role="status"`) que dice por qué no se puede reintentar. Todo form que dispara una
acción irreversible lleva `data-un-solo-envio` y el guard de JS de la pantalla, que lo manda una
sola vez y deshabilita el botón. El historial de intentos repite el plegado del historial de
validaciones (`btn-tertiary btn-sm` con `aria-expanded`/`aria-controls` y `classList.toggle('hidden')`).

El pop up de corrección (`modal-datos-siis-overlay`, overlay
`fixed inset-0 z-[1001] hidden … bg-black/50`) y los otros dos modales propios del caso
—«Rechazar caso» (`modal-rechazo-overlay`, tono danger, pie que envía el form oculto
`#form-rechazar` con `form=`) y «Validar identidad manualmente» (`modal-forzar-overlay`, tono
warning)— siguen
el patrón de modal canónico: panel `bg-white rounded-2xl shadow-xl max-h-[90vh] flex flex-col` con
`role="dialog" aria-modal="true" aria-labelledby`, las partes de header y pie, y cuerpo
`overflow-y-auto min-h-0` con los campos en `grid-cols-1 sm:grid-cols-2`. El foco, el Tab
atrapado, Escape y el bloqueo del scroll de fondo los pone
`window.becasModal.bind(overlay, {onClose})`; el clic en el fondo lo cierra la propia pantalla.

Los selects dependientes se llenan por `fetch` contra un endpoint JSON propio y avisan los fallos
con `window.toast('error', mensaje)`, nunca en silencio: el valor ya guardado viaja en
`data-actual` del `<select>`, el listado se repuebla en cada `change` del campo del que depende y
la primera opción es siempre «Sin cambios».

**Estado del caso:** el badge del encabezado sale del parcial único, nunca de un mapeo a mano; la
lista de espera no es un estado sino un badge adicional «Lista de espera · posición N», y mientras
dura el caso no ofrece «Aprobar»: lo explica una alerta inline `role="status"` con link a Cupo.

**Cómo llegó el caso (G1-04 / G1-05).** Lo que el servidor tuvo que decidir solo al recibir una
carga de la app de campo se cuenta con las dos piezas que ya están en la pantalla, sin markup
propio: un **badge adicional** del encabezado —`badge badge-warning` con ícono, al lado de
«Duplicado por resolver»— para «Sincronizado tarde» (la captura se hizo en fecha y el teléfono la
subió después del cierre), y la **alerta inline** `components/_alerta.html` con `tono="warning"`
para las observaciones de la carga (una obligatoria sin responder, una opción fuera del
formulario, el GPS que faltaba). Las dos son advertencias, no bloqueos: «Aprobar» sigue
habilitado, que es la regla de la ficha de la alerta. La vista entrega el texto **ya armado** en
una sola cadena; la plantilla no recorre ni formatea la lista, igual que con el detalle por campo
del panel de integración.

**Panel «Aviso al ciudadano»** (G1-14, Cambio 176): misma surface estándar que las secciones
hermanas —`bg-white rounded-xl border border-base shadow-sm overflow-hidden`, header
`px-5 py-4 border-b border-light` con `<h2 class="text-heading font-bold text-base">` e ícono
`text-fg-brand` con `aria-hidden="true"`, cuerpo `p-6`—. El encabezado usa la utilidad `text-base`
y **no** el `style="font-size:16px"` que arrastran las secciones vecinas: la medida es la misma y
la deuda no se propaga a lo nuevo. Aparece solo con el caso ya resuelto; cuando no hay a quién
avisar (toggle apagado o sin correo de contacto) el cuerpo es una sola línea
`text-sm text-body-subtle` que dice por qué, sin botón. El reenvío es un `<form method="post">` con
un `btn-nodo btn-secondary btn-base`: es una acción de apoyo sobre algo ya resuelto, no la acción
principal de la pantalla.

---

## Sexo del titular, en la tarjeta Identidad del caso

El control de sexo se edita solo con la clave `sexo_protegido` en falso; si no, va como texto. La
calcula `programas/services/identidad.py`, la misma función que usa la vista al guardar: el template
no vuelve a decidir con `validado_renaper`.

Un caso del link público sin identidad validada puede no tener legajo: el DNI lleva al lado «sin
legajo hasta validar la identidad» y el control de sexo corrige lo declarado en el caso.

## Mapa del lugar de la toma, en el detalle del caso

Evidencia: `programas/templates/programas/becas/revision/_detalle/_trazabilidad.html`.

El `iframe` del mapa **no se carga al abrir la pantalla**: su URL viaja en `data-src` y la pone un
botón «Ver el mapa», que se esconde al usarse. Lleva `referrerpolicy="no-referrer"`. La razón no es de
performance: las coordenadas del domicilio de una persona son un dato del caso, y cargar el mapa solo
se las manda a un tercero —con la IP del backoffice y el `Referer` de la pantalla— cuando alguien
decide mirarlo. Las coordenadas como texto y el enlace «Abrir mapa» siguen visibles.

---

## Solapa «Convocatorias» del detalle del segmento

Evidencia: `programas/templates/programas/becas/config/segmento_detail.html`,
`programas/selectors/convocatorias.py` (`convocatorias_de_segmento`).

Solo lectura, al lado de «Requisitos del segmento». Tabla canónica con Nombre (enlace a
`becas:convocatoria_detalle`), Subsegmento («Todo el segmento» si es nulo), Período,
Relevamientos y Estado (`_convocatoria_estado_badge.html`); sin acciones de activar, desactivar
ni reactivar, que viven en el listado y el detalle de convocatorias. La solapa decide por la
capacidad `becas.convocatoria.ver` (flag `puede_ver_convocatorias`, resuelto en la vista), no por
rol ni por `solo_sus_subsegmentos`; las filas se acotan con `convocatorias_visibles`, así que el
Coordinador Regional ve solo las de su subsegmento. Vacío: `_estado_vacio.html`. Las cuatro solapas de la pantalla llevan el ARIA completo de `componentes/tabs.md` (el `{% if %}` de cada una envuelve botón y panel) y contadores `badge-info` / `badge-gray`.

---

## Modal de requisito (alta / edición)

Evidencia: `programas/templates/programas/becas/config/requisitos_segmento.html`,
`programas/templates/programas/becas/config/segmento_detail.html`,
`programas/templates/programas/becas/config/subsegmento_detail.html` y
`programas/templates/programas/becas/config/programa_detail.html`, alimentados por
`programas/templates/programas/becas/config/_requisitos_page_table.html`,
`programas/templates/programas/becas/config/_requisitos_panel.html`,
`programas/templates/programas/becas/config/_requisitos_programa_panel.html` y
`programas/templates/programas/becas/config/_requisitos_propios_panel.html` vía `openEdit` /
`openReqEdit` (y `openEditar` en el modal de segmento).

Contrato: todo control con `nodo-field`; **cada campo del modelo que el formulario acepte tiene su
control en todos los modales**, porque el POST reemplaza el registro completo y un campo ausente
se guarda vacío (el selector «Este dato alimenta a SIIS como», `destino_siis`, se sumó a los cinco
a la vez, con `badge badge-info` «SIIS: …» en las filas). Las mismas etiquetas y ayudas que el
modal de preguntas generales. **Sin campo «Orden»** (Cambio 264): el formulario ya no lo acepta,
el alta entra al final de su lista, la edición conserva la posición y el orden se cambia
arrastrando (ver *Drag & drop*); la fila de Tipo y Obligatorio queda en `sm:grid-cols-2` y
`openEdit` / `openReqEdit` ya no reciben el orden.
**Canal en la fila:** la celda Tipo de las cuatro listas y de las heredadas de solo lectura
(`segmento_detail.html`, `subsegmento_detail.html`) repite el par de `_pregunta_row.html`:
`badge badge-white` con el tipo y, si el canal no es «ambos», otro con `get_canal_display`. Nunca
en `.js-lista-texto`, que lee el anuncio del drag & drop.
`requisitos_segmento.html` y `subsegmento_detail.html` ya usan el helper de modales y las partes
de header y pie; `segmento_detail.html` y `programa_detail.html` siguen con marcado propio hasta
su propia migración.

**Opciones del catálogo (Cambio 445):** los modales de preguntas generales (`pregunta_list.html`) llevan
«Opciones del catálogo» (`fuente_opciones`) y «Depende de» (`depende_de`, solo con Localidad), con las
choices y las Provincias candidatas que arma la vista desde `PreguntaGlobalForm` (`fuente_choices`,
`depende_de_choices`); con fuente se ocultan opciones y presentación y el tipo queda en Selector. La
fila pasa `fuente` y `depende` en el objeto de `openEdit`. El alta con fuente nace inactiva
(`PreguntaGlobalForm.clean()` fuerza `activo=False`), las comunes siguen activas. Crear o editar una
Provincia responde con `redirect` al listado, para que «Depende de» ofrezca la candidata nueva.
**Quién ve las acciones:** el alta y las acciones de fila (editar, eliminar) de un requisito **del
programa** se dibujan con los flags que calcula la vista —`puede_crear_requisito_programa` y
`puede_editar_requisito_programa`: la capacidad **y** administrar Becas, la misma puerta que
`_assert_scope_requisito`—, nunca con `request.user|puede:"becas.requisito.*"` solo: el Coordinador
tiene esas capacidades para sus segmentos y vería botones que le dan 403. La lista transversal
(`_requisitos_page_table.html`) mezcla filas de segmento y de programa y aplica el flag a las segundas.

---

## Cupo: qué número manda, y qué campo se congela

**El cupo del subsegmento es una referencia de distribución, no un tope.** Quien decide aprobar o
mandar a lista de espera es el cupo del **segmento** (`services/cupo.get_cupo_stats`); el del
subsegmento solo valida que lo distribuido no se pase del segmento (RN-40). La pantalla lo dice,
no lo deja deducir: la bajada de `programas/templates/programas/becas/config/subsegmento_detail.html`
rotula **«Cupo asignado»** —no «máximo»— con la aclaración entre paréntesis, y la tarjeta
«Distribución del cupo» de `config/segmento_detail.html` lo repite debajo de los lugares
disponibles. Un rótulo que promete un tope que el sistema no aplica es la clase de número que la
Ola 5 PR 7 ya tuvo que corregir en otras cinco pantallas.

**«Cupo disponible» son tres números distintos, y cada pantalla lee el suyo** (RED-49). El dato que
alimenta la tarjeta «Sin distribuir» (antes «Cupo disponible»; la ficha suma «Beneficiarios», con `get_cupo_stats`, enlazada a Cupo; la solapa Subsegmentos muestra ocupado y disponible por fila) y el cuadro «Distribución del cupo» de
`config/segmento_detail.html`, más la bajada de `config/subsegmento_form.html`, es
**`cupo_sin_distribuir`** (`cupo_maximo` menos lo repartido entre subsegmentos). El de la tarjeta
homónima de `cupo/segmento_detail.html` es `stats.cupo_disponible` (`get_cupo_stats`: lugares libres
de verdad, `cupo_maximo` menos los aprobados). Y el de la app de campo es
`Relevamiento.cupos_libres_del_relevamiento`, que viaja por la API con el nombre viejo
(`cupo_disponible`) porque es contrato publicado. Los dos rótulos coinciden a propósito —son los
textos que el cliente usa— pero **las variables no se pueden intercambiar**: pasar una por la otra
cambia el número de la pantalla de configuración y la validación del alta de subsegmentos.

En `programas/templates/programas/becas/relevamientos/relevamiento_detail.html`, un relevamiento con link
público rotula **«Cupo ocupado (sin rechazadas)»** y lee `lugares_ocupados`; el territorial sigue con
«Personas relevadas». La solapa muestra siempre el total de casos.

La misma pantalla lleva **«Importar personas»** en el encabezado (`btn-tertiary btn-sm`, solo con
`becas.relevamiento.importar` y si hoy se le puede importar) y, debajo de los datos, la sección
«Importaciones» (`_importaciones.html`): tabla densa sin columna de acciones, con el avance en
`_contador_avance.html` y el estado en badge. El modal es la variante «por pasos que sigue un trabajo
del servidor» de `.claude/design/arquetipos/modal.md`.

**El segmento y el subsegmento de una convocatoria con relevamientos se muestran deshabilitados,
no escondidos.** `ConvocatoriaForm` les pone `disabled=True` y un `help_text` que dice por qué
(«No se puede cambiar: la convocatoria ya tiene relevamientos»). El control sigue en el
formulario con su valor: sacarlo dejaría la pantalla sin decir a qué segmento pertenece la
convocatoria que se está editando, y un `disabled` de Django además ignora lo que venga en el POST.

---

## Drag & drop (SortableJS)

`static/vendor/sortablejs/Sortable.min.js` (1.15.6, MIT, sin CDN por la CSP) +
`static/custom/css/nodo-constructor.css` (manija `.grip`, estados `.sortable-ghost` /
`.sortable-chosen`, `.is-saving`). Evidencia: el catálogo agrupado de requisitos generales
(`programas/templates/programas/becas/config/_preguntas_grupos.html` +
`static/custom/js/nodo-catalogo-grupos.js`), las listas de requisitos propios de programa,
segmento y subsegmento (`_requisitos_programa_panel.html`, `_requisitos_panel.html`,
`_requisitos_propios_panel.html`, mismo JS) y el constructor de formularios.
El JS re-renderiza la tabla por `innerHTML` y después llama a `window.nodoTablas.barrer()`;
la columna de acciones del catálogo lleva `nodo-col-acciones`, y los rangos de fecha de las tablas de
`config/segmento_detail.html` (pantalla sin columna de acciones propia), `whitespace-nowrap`; durante el
arrastre la celda fija toma el fondo de la fila (`static/custom/css/nodo-constructor.css`, Cambio 443) (Cambio 442; contrato en `componentes/tabla.md`).

**Lista plana** (variante del mismo JS, sin grupos): `tbody[data-sortable-lista]` con
`data-url-reordenar`, `data-puede-ordenar` y `data-indicador` (id del `<span>` de estado
«Guardando… / Orden guardado», que vive **fuera** del parcial para sobrevivir al re-render); filas
`tr[data-item-id]`, manija `.grip.lista-grip` en una primera columna con `<th>` `sr-only`
«Mover» que solo existe con permiso, y texto en `.js-lista-texto` para el anuncio. El POST manda
la lista entera `{ids: [...]}`; el servidor exige **exactamente** los propios de esa lista
(repetidos 400; faltantes, ajenos o heredados 409) y renumera 1..N. Los heredados se muestran sin
manija ni `data-item-id`. Mientras guarda, la instancia de Sortable queda `disabled` (no hay
regla `.is-saving` para la lista). El permiso (`puede_ordenar`) lo calcula la vista con la
capacidad **y** el alcance de la edición. `requisitos_segmento.html` (lista transversal que mezcla
listas) no arrastra.

- Se arrastra **solo desde la manija** (`handle`), nunca desde toda la fila.
- La manija es
  `<span class="grip" role="button" tabindex="0" aria-label="Reordenar X: flechas arriba y abajo"><i class="fas fa-grip-vertical" aria-hidden="true"></i></span>`:
  focusable y con **alternativa de teclado** (las flechas arriba y abajo mueven el grupo o la
  pregunta, y una pregunta cruza al grupo vecino en los bordes). Cada movimiento se anuncia en una
  región `aria-live` que crea el JS, el guardado va con demora de 700 ms para no disparar un POST
  por pulsación, el foco vuelve a la manija tras el re-render y `.grip:focus-visible` marca el foco
  con anillo por token.
- Se omite cuando el usuario no puede editar (`data-puede-ordenar="0"` ⇒ no se inicializa).
- Cada soltada guarda **en vivo** contra un endpoint JSON que devuelve `{ok, target, html}` (el
  mismo contrato de `ajax_ok`) y el JS reemplaza el contenedor y se vuelve a enlazar.
- Si el guardado falla (4xx/5xx o red) el JS **vuelve el DOM al último orden del servidor**
  (foto de los hijos tomada al enlazar, re-colgados sin re-render; incluye el placeholder del
  grupo vacío), deja el indicador en «No se guardó el orden», avisa por toast y devuelve el foco a
  la manija movida: la pantalla nunca muestra un orden que no se guardó. Vale para las dos
  variantes, con mouse o teclado (`JsListaRevierteSiFallaTests`).
- Los huecos vacíos llevan una fila `.sortable-placeholder` (filtrada del arrastre) para que se
  pueda soltar adentro. Sin `confirm()` ni recarga de página.
- El vendor se carga en `{% block customJS %}` **antes** del JS propio.
- Cada guardado toma primero el valor del campo `csrfmiddlewaretoken` del DOM,
  compatible con cookies `HttpOnly`; si no hay valor, usa la cookie como fallback.
  Ambas variantes releen el token al guardar (`JsOrdenCsrfTests`).
- **Gotcha del CSRF:** la cookie se lee con `document.cookie.match('(^|;)\\s*' + name + …)` con
  **doble barra** (o con `new RegExp`); con una sola, `\s` es la letra «s» y el token solo se
  encuentra si `csrftoken` es la primera cookie: el POST del reordenamiento vuelve 403. Hay un test
  que fija el patrón (`JsCatalogoTests`).

---

## Constructor de formularios (diseño + vista previa)

`programas/templates/programas/becas/formulario/convocatoria_formulario.html` +
`programas/templates/programas/becas/formulario/_constructor_items.html`,
`static/custom/js/nodo-constructor.js`, `static/custom/js/nodo-condiciones.js` (espejo del motor
del servidor) y `static/custom/css/nodo-constructor.css`.

`_constructor_cuerpo.html` (grid, vista previa y los cinco modales) lo incluyen el constructor de
la convocatoria y el editor P17 de Dispositivos (`dispositivos/config/formulario_editor.html`).
Cada uno pone su `#constructor` con los `data-url-*` y el encabezado. Parámetros: `sin_canal`
(oculta «Se pide en» y el toggle de la vista previa; manda `canal=ambos` oculto) y, en
`_constructor_items.html`, `vacio_texto`. El editor de Dispositivos no tiene «Restablecer» porque
no hay catálogo. La inclusión en Becas va sin espacios: su HTML no cambió.

Los guardados JSON del JS compartido envían `X-CSRFToken` desde el input oculto
`csrfmiddlewaretoken` dentro de `#constructor`, renderizado por `{% csrf_token %}`
en los modales del cuerpo. No requieren leer cookies desde JavaScript: funcionan
también con la cookie CSRF `HttpOnly`.

Patrón: encabezado por `{% page_header %}` con las migas de Becas, badge de versión y estado
«Guardando… / Guardado en vivo» (`aria-live`) como acciones; grid `grid-cols-1 xl:grid-cols-2` con
dos surfaces —izquierda el diseño (toolbar `btn-secondary` / `btn-brand` en `btn-sm` + contenedor
de ítems sobre `bg-tertiary`), derecha la vista previa `xl:sticky` con toggle de canal
(`aria-pressed`)—.

- Ítems del diseño: `section.cons-grupo` con header `bg-secondary` (manija `.grupo-grip`, badges,
  acciones de ícono con `aria-label`) y `ul.cons-hijos` de `li.cons-item` (manija `.item-grip`,
  `.cons-icono` por tipo, badges de alcance, origen, canal y condición), todos dentro de
  `#constructor-items`.
- La vista previa se renderiza en JS con clases `.pv-*` y controles `nodo-field`; imita la densidad
  del paso 2 del portal sin cargar su shell. Los selectores múltiples se apilan con el mismo estilo
  del paso 2 (`.pv-checks` espeja a `.nodo-checks`) y el toggle de canal `.pv-canal-btn` marca el
  foco con anillo por token.
- **Modales:** los cinco (grupo, texto, campo propio, etiqueta y condición) usan el helper de
  modales con sus partes de header y pie. Como el estado Alpine es un único `modal` de tipo string
  (no un booleano por modal), `constructorPagina()` expone un par `get`/`set` por modal (`mGrupo`,
  `mTexto`, `mPropio`, `mEtiqueta`, `mCondicion`) que lee `modal === '…'` y, al ponerse en `false`,
  llama a `cerrar()`; el título dinámico Nuevo/Editar usa `titulo_x_text`.
  El modal de condición no usa el pie canónico: tiene un tercer botón condicional («Quitar
  condición») en `justify-between`, y repite manualmente las clases del pie. Sus selects ofrecen
  solo fuentes que se piden en todos los canales del ítem (una ya guardada fuera de canal queda
  marcada «(no se pide en este canal)») y los operadores ofrecidos (`por_tipo`); uno solo
  aceptado (`aceptados`) aparece únicamente en la regla que ya lo usa.
- El aviso «El catálogo cambió desde la última vez» (`bg-warning-soft`) es una lista con una línea
  por clave de `reconciliar`: agregados, quitados, condiciones quitadas y fuentes borradas del
  catálogo («X → A, B»).
- **Guardado en vivo:** cada mutación responde `{ok, target, html, datos}`; en error el JS restaura
  el HTML anterior y avisa con `toast('error', …)` — **sin toast de éxito**: el indicador
  `aria-live` del encabezado ya informa el guardado.
- Las confirmaciones destructivas (eliminar, restablecer) van por `ModernModal.show`; si
  `ModernModal` no está cargado, la función de confirmación **falla cerrado** (avisa por toast y no
  ejecuta la acción, nunca `onConfirm()` a ciegas).
- La vista previa no promete lo que el paso 2 no hace: DNI y sexo del titular van de solo lectura
  (vienen del paso 1), el sexo del apoderado se elige con nombre (Femenino/Masculino, valor F/M) y
  los selectores múltiples se apilan con el mismo estilo del paso 2.
- Las manijas tienen la misma alternativa de teclado que el catálogo, y el movimiento viaja una
  sola vez con la posición final cuando la ráfaga termina (700 ms); el foco vuelve a la manija tras
  cada re-render.
- **Grupo repetible (loop):**
  - **Modal del grupo.** Suma un bloque con borde `border-base`, con la casilla «Repetible» (checkbox + label canónica en `flex items-center gap-2`) y, al marcarla, «Nombre de cada fila» y «Texto del botón» en `grid sm:grid-cols-2`. El bloque se muestra solo si el ambiente lo habilita (`datos.repetibles.habilitado`) y el grupo puede ser un loop (`puede_ser_repetible`), o si ya lo es.
  - **Header del grupo.** El loop lleva el badge `badge-brand` «Repetible · {nombre de fila}» con el ícono `fa-repeat`.
  - **Vista previa.** Cada fila es una caja `.pv-fila` sobre `bg-tertiary`, con `.pv-fila-cabecera` («Integrante 1» + `.pv-fila-quitar`) y sus campos en `.pv-campos`. El botón para agregar es `btn-secondary btn-sm pv-agregar` (alineado al inicio) con el texto configurado y se deshabilita al llegar al máximo.
  - **Editor de condiciones.** Ofrece el loop anterior como fuente «Cantidad de filas de «…»» (operadores numéricos). Un campo de un loop mirado desde afuera suma debajo de la fuente un segundo select con «en alguna / en ninguna / en todas las filas».

---

## Dashboard del programa — **no es molde**

`programas/templates/programas/becas/config/_dashboard_panel.html`,
`programas/templates/programas/becas/config/_dashboard_card.html` y
`static/custom/js/becas-dashboard.js`. Se compone con piezas del inventario, pero **tiene deuda
propia**: los seis KPIs siguen armados en línea porque `_stat_card.html` no expresa el valor
compuesto, la nota, el minigráfico ni el medidor, y darle parámetros nuevos es una novedad que
necesita OK. No se clona para una pantalla nueva. Lo que vale como contrato:

- Tarjeta de gráfico: `data-dash-card`, header con título y subtítulo (`data-dash-sub`) que
  completa el JS, alternador gráfico/tabla (`data-dash-toggle`, `aria-pressed`), descarga CSV
  (`data-dash-exportar` + `data-bloque`) y cuerpo con `data-dash-grafico` (canvas),
  `data-dash-tabla` y `data-dash-vacio`.
- **Gráficos:** Chart.js vendorizado con carga diferida. **El JS no trae colores:** los lee de los
  tokens en runtime (`getComputedStyle(...).getPropertyValue('--color-brand-500')`) con nombres CSS
  como fallback. Un color por serie de magnitud; colores semánticos solo para estados; sin doble
  eje; leyenda o etiqueta siempre y **tabla equivalente**.
- Las tablas se arman con `textContent`, nunca con `innerHTML` de datos.
- **Estado de carga visible:** mientras se calcula, la leyenda de fecha dice «Calculando…» y las
  tarjetas bajan a `opacity-60`; la petición se cancela a los 60 s y toda falla (HTTP no OK,
  respuesta que no es el tablero, red, excepción al pintar) se muestra en una alerta inline danger
  con el detalle y un `console.error`. Nunca se deja el tablero vacío en silencio.
- Si falla solo un bloque, el servidor devuelve el resto con `avisos` y la pantalla lo muestra en
  una caja `role="status"` warning (`data-dash="aviso"`), distinta de la de error.
- Un color por serie de magnitud (barras horizontales, `barThickness` 18, `borderRadius` 4 solo en
  el extremo, valor al final de la barra). La tarjeta «Estado de los formularios» no usa canvas:
  barra apilada de `div` con `background: var(--color-*)` y separadores de 2 px en
  `var(--bg-primary)`, una fila por estado (punto de color, nombre, cantidad `tabular-nums`, %) y
  el corte por canal con medidores. El alcance vigente se muestra como chips `badge badge-white`.
  El indicador de formularios lleva un minigráfico SVG de doce semanas con `stroke="currentColor"`
  sobre `text-body-subtle` y el último punto en `text-fg-brand`. Las tarjetas de barras fijan su
  alto según la cantidad de filas y la grilla usa `items-start` para que no se estiren.
- **Pop up «Exportar respuestas por persona»:** es el **arquetipo Modal**, sin excepciones —
  `x-becas-modal="modalRespuestas"`, backdrop propio `bg-black/50 backdrop-blur-sm`, panel
  `max-w-[560px] max-h-[90vh] flex flex-col`, cuerpo `overflow-y-auto min-h-0`,
  `_modal_header.html` y `_modal_footer.html`, y la nota con
  `components/_alerta.html tono="info"`. Se abre desde el botón `btn-nodo btn-secondary btn-sm`
  de la tarjeta de respuestas y desde el menú Exportar. El `<form id="dash-form-respuestas">`
  envuelve cuerpo y pie y lleva un `nodo-field` de convocatoria obligatorio con su
  `data-dash="respuestas-error"` y un segundo `nodo-field` de formato (XLSX / CSV) con su nota
  `text-xs text-body-subtle`. El JS escucha `dash-respuestas-abierto` para heredar la
  convocatoria del filtro y, al enviar, navega a la URL de descarga (`data-url-respuestas`, con
  `/0/` como marcador del id y `/FORMATO/` como marcador del formato). El pie dice «Descargar»,
  no «Descargar Excel»: el formato lo elige el campo. Grupo repetible (issue 1498): un tercer
  `nodo-field` «Archivo» (`data-dash="respuestas-archivo-caja"`, oculto con `hidden`) aparece solo
  en CSV y si la convocatoria tiene loops; las opciones salen de `json_script`
  `dash-respuestas-loops` y el JS agrega `?loop=<clave>` a la URL. En XLSX los loops van como
  hojas del mismo libro y el campo no se muestra.
- **Tarjeta de respuestas por fila (RN-L13):** las preguntas por fila salen en el mismo selector
  con «(por fila)»; el subtítulo dice `filas con respuesta` (campo `unidad` del JSON) y suma el
  `aviso` de la pregunta general que también se hace por fila. Sin tarjeta ni pieza nueva.
- Medidores de progreso: pista `h-2 rounded-full bg-brand-soft overflow-hidden` y relleno con
  `background: var(--text-fg-brand)` (`--text-fg-warning-subtle` o `--text-fg-danger` por
  severidad). Ocultar en impresión con la clase `dash-no-print` (regla `@media print` local del
  panel).

---

## Home del backoffice

`templates/inicio.html` (ruta `/inicio/`, `core.views.public.inicio_view`). Encabezado
**canónico** (`{% page_header %}` con el saludo como título, la bajada en el bloque
`{% bajada %}` y «Ver ciudadanos» como acción): **no hay hero** (el canon no los usa en
backoffice operativo; la única pieza admitida es `{% hero_inicio %}`, ficha `componentes/hero_inicio.md`). Alpine `dashboardInicio()`: buscador de ciudadanos con typeahead
(`AbortController` + número de secuencia para descartar respuestas tardías), stat cards, «Mi
trabajo de hoy» —un solo feed, el de derivaciones pendientes, en una grilla de una columna—,
accesos rápidos y la grilla «Cobertura por programa» (barras de progreso + tarjeta de tendencias
con Chart.js vendorizado y carga diferida por `IntersectionObserver`).

**Cada pieza que pide datos a una API con capacidad se esconde con el mismo `puede` que exige esa
API:** tarjeta de búsqueda rápida y feed de derivaciones con `ciudadano.ver` (la tarjeta sobrevive
con solo `ciudadano.crear`, pero sin el input), tarjeta de tendencias con `dashboard.ver` —si falta el canvas, el JS no
llama a `dashboard:api_tendencias`—. El typeahead pega a `dashboard:api_buscar_ciudadanos`. Un panel no se deja pedir y fallar en consola, ni se muestra vacío como si no
hubiera trabajo pendiente: la bajada del encabezado solo dice «Todo al día» a quien tiene
`ciudadano.ver`, la capacidad del único contador que queda; sin ella, saludo neutro. Sus cuatro stat cards son
conteos globales, sin gate de capacidad, y cada una cuenta lo que dice su rótulo: «Legajos
activos» agrega `LegajoAtencion` con la regla de `legajos.selectors.legajos`, la misma que usa
`/legajos/reportes/`. Siguen armadas a mano —`_stat_card.html` no tiene pie de tarjeta—, y
migrarlas necesita OK: es la misma novedad que frena los KPIs del dashboard de Becas.

## Listados sin segmentos asignados

Coordinador, referente y coordinador regional sin asignación vigente ven los listados vacíos por el alcance, no
porque no haya datos. Convocatorias, relevamientos y la bandeja de revisión (`personas_list.html`, golden del
Listado) agregan **una rama** al estado vacío, antes de la variante con filtros:
`{% elif aviso_sin_segmentos %}` → `_estado_vacio.html` con `icono="fa-user-lock"`, el título «Tu usuario no tiene
segmentos asignados en Becas» y `texto=aviso_sin_segmentos`. El texto sale de
`autorizacion.aviso_sin_segmentos_becas(user)`, que reusa `segmentos_visibles` y devuelve `""` para admin,
superusuario y quien sí tiene segmentos. El texto nombra la acción según el rol (coordinador: «Asignar coordinador» en el
segmento; regional: «Referente asignado» del subsegmento; referente: «Coordinador del Referente» en el usuario, o
segmentos para su coordinador). Es informativo: no cambia el alcance ni los 403.

## Eliminar programa, segmento, convocatoria o relevamiento (baja lógica)

Evidencia: `programas/templates/programas/becas/config/_programas_table.html`,
`programas/templates/programas/becas/config/_segmentos_table.html`,
`programas/templates/programas/becas/relevamientos/_convocatorias_table.html` y
`programas/templates/programas/becas/relevamientos/relevamiento_list.html`. Sin piezas nuevas: es el mismo
botón de tacho que «Eliminar subsegmento» (`_subsegmentos_panel.html`) —`nodo-icon-btn nodo-icon-btn--danger` +
`fa-trash`, último de la columna de acciones— con la confirmación de `_confirm_js.html`
(`data-confirm-danger="true" data-confirm-icon="danger" data-confirm-ok="Sí, eliminar"`). El cuerpo dice qué
arrastra la cascada y que con casos cargados o un relevamiento en campo (en curso, o hasta 24 h después de la
fecha de fin de su período: la gracia de sincronización) no se elimina nada. El botón se dibuja solo con `becas.<nivel>.eliminar` (en
relevamientos, el flag `puede_eliminar` de la vista); el bloqueo lo avisa el toast de error después del POST,
no se anticipa en la tabla. `relevamiento_list.html` incluye
`_confirm_js.html` porque no carga `_ajax_js.html`.

## Territorial: buscar antes de crear, y segmentos múltiples

Un territorial puede trabajar en varios segmentos (Cambio 355). El botón «Crear territorial» de los
formularios de relevamiento abre `_alta_rapida_modal.html` en un **buscador** (nombre, apellido, DNI o
correo): si la persona ya tiene cuenta, «Asignar a este segmento» le suma el segmento destino
(`users:usuario_asignar_territorial`) y «Seleccionar» la elige si ya estaba; si no está, «Crear
territorial nuevo» pasa al formulario de siempre, precargado. El `<select>` destino actualiza la opción si
existe (suma segmentos en `dataset.segmentos`) y la agrega si no. Los inactivos aparecen sin botón: los
reactiva el administrador del programa. A quien no tiene ningún segmento del operador se le enmascaran DNI
y correo. En el ABM de Usuarios el segmento es un selector múltiple (`.nodo-checks`); quien no es dueño de
la cuenta —el segmento de la asignación más antigua— ve el aviso «Datos de la cuenta bloqueados» y edita
solo sus segmentos. Coordinador y referente se crean sin buscador.
