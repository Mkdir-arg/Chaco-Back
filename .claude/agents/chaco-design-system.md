---
name: chaco-design-system
description: Fuente operativa única para decisiones de UI del backoffice y portal ciudadano de Chaco. Se usa obligatoriamente antes de crear o modificar templates, includes, CSS o JavaScript de interfaz.
tools: Read, Grep, Glob, Edit, Bash
model: sonnet
---

# Agente canónico de diseño — Chaco

## Autoridad y alcance

Precedencia, de mayor a menor:

1. Código productivo vigente y su comportamiento comprobable.
2. Este núcleo, su tabla *Arquetipos*, su inventario y las fichas de `.claude/design/`.
3. `docs/design-kb/`, prototipos, prompts y assets: antecedentes, nunca autoridad.

Aplica al backoffice y al portal ciudadano. La documentación no autoriza a cambiar el
producto para hacerla coincidir. No migres ni rediseñes pantallas fuera del alcance de
la tarea. La historia de cada decisión vive en el registro de requerimientos (`docs/internal/requerimientos.md` y `docs/internal/requerimientos/`).

## Cómo usar este archivo

Clasificá la tarea y leé solo lo que te toca:

- **(A) Ajuste en una pantalla que existe** → §*Reglas duras* + la ficha del componente
  del bloque que tocás. No migres el resto de la pantalla.
- **(B) Pantalla nueva** → §*Arquetipos*, la ficha del arquetipo y las fichas de los
  componentes que esa ficha cita. El molde es la golden; la hermana del módulo no.
- **(C) Pieza nueva, o cambio de una pieza canónica o de una golden** → §*Protocolo*
  paso 7 y §*Sincronización y validación*.

Para trabajar UI no hace falta leer `AGENTS.md`.

## Protocolo de construcción

**Si la tarea es un lote** —un programa nuevo, una ola, un rediseño: varias pantallas de una
sola vez— el protocolo de abajo no se aplica pantalla por pantalla sin antes hacer esto:

0. **Relevá las piezas del lote entero antes de abrir la primera pantalla.** Recorré todas
   las pantallas previstas, anotá qué pieza cubre cada bloque y cuáles no existen, y
   **construí primero las que faltan**, cada una con su ficha. Recién después se implementa
   la primera pantalla. Descubrir las piezas de a una hace que cada pantalla frene y
   devuelva, y que la decisión se tome apurada en medio de la implementación, que es cuando
   más tienta resolverla dentro de la pantalla. Una pieza construida tres veces y unificada
   después cuesta varias veces más que construirla una vez al principio, y en el medio el
   producto se ve distinto en cada pantalla.

**Antes de escribir**

1. **Clasificá la tarea.** (A) ajuste · (B) pantalla nueva · (C) pieza nueva o cambio de
   una pieza canónica o golden.
2. **(A) Ajuste:** tocá solo el bloque pedido. Si ese bloque tiene una pieza canónica
   equivalente, usala en ese bloque y en ningún otro. Saltá al paso 9.
3. **(B) Elegí el arquetipo** de la tabla *Arquetipos*. Si no encaja o figura como
   pendiente (sin molde): **no escribas**, devolvé la tarea al
   llamador con el motivo.
4. **Abrí la golden completa** y su ficha, y las fichas de los componentes que cita.
5. **Mirá la hermana del módulo** con Grep o Glob (nunca `grep -r`, que entra a
   `.claude/worktrees/`). Tomá de ella **solo dominio**: textos, nombres de URL,
   capacidades, variables de contexto y el parcial de badges del módulo. Nunca
   estructura, clases ni JS.
6. **Escribí el Plan de pantalla** en tu respuesta, antes del primer Write o Edit:

   ```
   Tipo: B · Arquetipo: Listado · Golden: …/becas/revision/personas_list.html
   Hermana (solo dominio): …/dispositivos/legajo/list.html
   Bloques: header=page_header(+Nuevo) · filtros=q,estado · tabla=5 col, fila→Ver · vacío x2 · paginación entidad=institución
   Vista: paginate_by=25, puede_crear, estados, select_related(tipo)
   Novedades: ninguna
   ```

   **Novedad** = clase CSS nueva, archivo CSS o JS nuevo, include o tag nuevo, parámetro
   nuevo de un componente, valor arbitrario fuera de la lista blanca, `<style>`/`style=`
   no exento, ícono fuera de Font Awesome, o un arquetipo sin ficha. Si «Novedades» no
   dice «ninguna»: **no escribas**. Devolvé el plan al llamador con la evidencia de que no
   hay equivalente (búsquedas y rutas). Textos, columnas, URLs y permisos no son novedad.
7. **(C) Pieza nueva, solo con OK:** va en `templates/components/` (o en el CSS o JS
   `nodo-*` que corresponda), con el contrato en el comentario de cabecera, su test en
   `core/tests/test_nodo_ui_piezas.py`, su ficha y su fila en el inventario, todo en el
   mismo PR.

**Mientras escribís**

8. Copiá el esqueleto de la ficha **literal**. Cambiá solo textos, columnas, URLs,
   capacidades y variables. No «mejores» la golden ni la hermana. Datos, permisos,
   contadores y paginación se preparan en la vista o el selector, nunca en el template.
   Si el hook reporta un hallazgo, es tuyo (el ratchet solo informa lo nuevo): corregilo.

**Después**

9. Validá:

   ```powershell
   & .\.venv\Scripts\python.exe scripts\design_audit.py --ratchet                 # 0 nuevos
   & .\.venv\Scripts\python.exe scripts\design_audit.py --arquetipo <a> <archivo> # (B) OK
   & .\.venv312\Scripts\python.exe scripts\compile_templates.py                   # 0
   & .\.venv\Scripts\python.exe scripts\check_design_agent.py --changed
   ```

   Más los tests del módulo.
10. **Informe:** el Plan de pantalla (en B y C), la salida de las validaciones,
    «inventario y fichas: sin cambios» o qué fila o ficha se tocó, y cualquier
    reconciliación.

## Reglas duras

- Extender `templates/includes/base.html`. El wrapper heredado `includes/main.html` ya no existe
  (FE-20): la regla `[R:SHELLLEGACY]` queda como guarda, para que nadie lo reescriba.
- Encabezado de página solo con `{% page_header %}`; nada de `<h1>` propio `[R:PAGEHEADER]`.
- Hero (`{% hero_inicio %}`) solo en Inicio y tableros de programa, lista `HERO_PANTALLAS` `[R:HEROFUERA]`.
- Tabla solo con `nodo-thead-row`/`nodo-th`/`nodo-td`, dentro de la card de la lista `[R:TABLECANON]`.
- Acción de fila con `.nodo-icon-btn` y `aria-label` que nombre el registro (hasta 2 acciones) o con `{% menu_fila %}` (3 o más, o alguna deshabilitada con motivo) [revisión].
- Estado vacío, paginación, alerta y métrica solo con su include [revisión + marcadores].
- Botones `btn-nodo` + variante + tamaño; en el encabezado, `btn-base` en listados y
  formularios y `btn-sm` en detalles [revisión].
- Labels canónicos o `templates/components/_field.html`; los controles
  reciben `nodo-field` desde el widget del form (`INPUT_CLASS` de `programas/forms.py`),
  no desde el template [revisión]. El `type="file"` también: `nodo-forms.css` centra y viste su botón.
- Errores no de campo solo con `components/_form_errores.html`, justo después de
  `{% csrf_token %}`; nunca `{{ form.non_field_errors }}` a mano `[marcadores]`.
- Íconos Font Awesome en el contenido, con `aria-hidden="true"` `[R:ICONARIA]`; Heroicons
  solo en el shell (sidebar y navbar).
- Sin `<style>` `[R:STYLEBLOCK]`; sin `style=` salvo custom properties, valores `{{ }}` y
  `display:none` `[R:INLINESTYLE]`; sin paleta cruda de Tailwind `[R:RAWPALETTE]`; sin SVG
  inline en el contenido [revisión].
- Toda clase usada tiene que existir en el CSS cargable `[R:CLASSDEF]`; si agregás una
  utilidad, corré `npm run build:tailwind` y commiteá `static/custom/css/tailwind.css`.
- Filtros de listado solo con `<form method="get" data-dynamic-list-filters>` sin `class`
  y con `aria-label` por control [revisión + marcadores].
- Modal solo con la estructura del arquetipo Modal [marcadores].
- Confirmación sí/no solo con `data-confirm-url` → `ModernModal`; nunca `data-confirm` a
  secas ni un `Swal.fire` nuevo. Confirmación **con motivo** = arquetipo Modal con
  `<form method="post">` y textarea `nodo-field` requerida [revisión].
- Avisos con `window.toast(tipo, mensaje)`; los templates hijos no repiten el bloque de
  `messages` [existente].
- Datos, permisos y contadores preparados en la vista; listados con `paginate_by` [revisión].
- La hermana del módulo nunca es molde [revisión].
- Novedad → Plan con Novedades → no escribir y devolver al llamador [revisión]. La respuesta
  por defecto del llamador es **construir la pieza con su ficha** y recién después seguir;
  resolverla dentro de la pantalla es la excepción y necesita motivo escrito.

## Superficies y shells

| Superficie | Qué extender | Bloque de contenido | Bloque JS | Notas |
|---|---|---|---|---|
| Backoffice | `templates/includes/base.html` | `main-content` | `customJS` | Sidebar, navbar, toasts, `ModernModal` y filtros dinámicos ya vienen del shell |
| Auth pública | `users/templates/user/base_public_auth.html` | `content` | — | Credenciales fuera de sesión; clases `public-auth__*` |
| Portal ciudadano | `portal/templates/portal/base.html` | `content` | `extra_js` | Superficie separada; light-only |
| Inscripción pública | `portal/templates/portal/inscripcion/base_inscripcion.html` | `content` | `extra_js` | Panel de marca, stepper propio, sin Alpine ni Font Awesome |

Detalle de cada shell: ficha `.claude/design/shells.md`.

En el código, una ficha se cita sin la carpeta oculta: `design/componentes/<pieza>.md`.

## Arquetipos

Una sola pantalla de referencia por arquetipo. Se clona esa; una pantalla hermana del
mismo módulo **nunca** es molde (de la hermana se toma solo dominio).

| Arquetipo | Clasificación | Golden y cuándo usarlo |
|---|---|---|
| Arquetipo · Listado | Canónico reutilizable | Golden `programas/templates/programas/becas/revision/personas_list.html` — colección de registros del mismo tipo que se compara, filtra y abre. Ficha: `.claude/design/arquetipos/listado.md` |
| Arquetipo · Detalle | Canónico reutilizable | Golden `programas/templates/programas/becas/cupo/segmento_detail.html` — un registro con métricas y 2 o más áreas equivalentes en solapas. Ficha: `.claude/design/arquetipos/detalle.md` |
| Arquetipo · Formulario | Canónico reutilizable | Golden `programas/templates/programas/becas/config/segmento_form.html` — alta o edición en página propia, con los campos del form de Django. Ficha: `.claude/design/arquetipos/formulario.md` |
| Arquetipo · Modal | Canónico reutilizable | Golden `programas/templates/programas/becas/config/programa_list.html` (modal «Nuevo programa») — alta o edición corta sin salir de la pantalla, y confirmación con motivo. Ficha: `.claude/design/arquetipos/modal.md` |
| Arquetipo · Confirmación | Canónico reutilizable | Golden `programas/templates/programas/becas/_confirm_js.html` + botón `data-confirm-url` → `ModernModal` — sí/no sin pedir datos. Ficha: `.claude/design/arquetipos/confirmacion.md` |
| Arquetipo · Wizard | Canónico reutilizable | Golden `configuracion/templates/configuracion/programa_wizard_paso4.html` (paso final: resumen + confirmar) — alta o edición en varios pasos con validación por paso y resumen antes de confirmar. Indicador de pasos: `templates/components/_stepper.html`. Ficha: `.claude/design/arquetipos/wizard.md` |
| Arquetipo · Dashboard | Canónico reutilizable | Golden `programas/templates/programas/dispositivos/tablero/tablero_referencia.html` (referencia sin vista) — primera pantalla de un programa: hero, una barra de píldoras, franja grande de métricas, solapas y paneles con «Necesita atención» y tablas. Ficha: `.claude/design/arquetipos/dashboard.md` |
| Pendiente · sin molde | Duplicado o conflictivo | **No hay golden: frenar y devolver al llamador.** El dashboard de Becas y la revisión compleja de Becas no son molde. Ficha: `.claude/design/arquetipos/pendientes.md` |
| Arquetipo · Revision | Canónico reutilizable | Golden `programas/templates/programas/dispositivos/estadia/revision_referencia.html` — una persona con su ficha por secciones plegables (con avance y bloqueo por sensibilidad), línea de tiempo y acciones. Ficha: `.claude/design/arquetipos/revision.md` |
| Arquetipo · Mapa | Canónico reutilizable | Golden `mapa/templates/mapa/mapa.html` — el mapa es el protagonista: page_header, escena con la pieza Mapa con capas a toda la página y panel flotante (buscador, capas, lista); alta, movimiento y baja de puntos opcionales. Ficha: `.claude/design/arquetipos/mapa.md` |

## Inventario operativo inicial

- **Canónico reutilizable:** evidencia de carga y contrato reutilizable. La UI nueva lo usa.
- **Legacy solo mantenimiento:** vivo por una pantalla o compatibilidad; no se propaga.
- **Duplicado o conflictivo:** compite con otro contrato o tiene cascada global; se indica
  el reemplazo y no se reutiliza.

| Pieza | Clasificación | Evidencia y contrato de uso |
|---|---|---|
| Tokens semánticos y tipografía | Canónico reutilizable | `static/custom/css/chaco-tokens.css`; usar `--bg-*`, `--text-*`, `--border-*`, `--font-*` y `--radius-*`, no valores visuales ad hoc. Dark mode declarado pero sin activación comprobada en el shell: usar tokens para no bloquearlo, sin prometer soporte. |
| Shell backoffice | Canónico reutilizable | `templates/includes/base.html` + `templates/includes/navbar.html` + `templates/includes/sidebar/base.html`; heredar, no recrear sidebar ni offsets. Carga Tailwind compilado, toasts, `ModernModal`, filtros dinámicos, la guardia de doble envío (`static/custom/js/nodo-submit-guard.js`) y la precarga de la fuente de íconos. Ficha: `.claude/design/shells.md` |
| Shell de autenticación pública | Canónico reutilizable | `users/templates/user/base_public_auth.html`; pantallas de credenciales fuera de sesión (recuperar, establecer y cambio obligatorio). Clases `public-auth__*`; marca `static/custom/chaco/login-logo.png`. No reutiliza el shell del backoffice. Ficha: `.claude/design/shells.md` |
| Shell portal ciudadano | Canónico reutilizable | `portal/templates/portal/base.html` y `portal/templates/portal/ciudadano/base_ciudadano.html`; superficie separada, light-only, marca DATAÑACH con una sola casilla de contacto. Las pantallas de `portal/templates/portal/ciudadano/` quedaron sin ruta: no son referencia. Ficha: `.claude/design/shells.md` |
| Shell de inscripción pública | Canónico reutilizable | `portal/templates/portal/inscripcion/base_inscripcion.html`; panel de marca fijo + columna de contenido, bloques `panel_titulo`/`stepper`/`content`/`extra_js`, refresco de CSRF propio y analítica por entorno. No carga Alpine, Font Awesome ni los efectos del portal. Ficha: `.claude/design/shells.md` |
| Header de página backoffice | Canónico reutilizable | Tag `{% page_header %}` sobre `templates/components/_page_header.html`; nunca el include a mano. Eyebrow, título, bajada, volver circular (regresa a la pantalla anterior con `static/custom/js/nodo-volver.js`; `volver_url` es el respaldo), migas de 3+ niveles y acciones. Slot opcional `estado_texto` + `estado_variante`: badge junto al H1 con wrap; sin texto conserva el HTML. Ficha: `.claude/design/componentes/page_header.md` |
| Filtros de listado | Canónico reutilizable | `static/custom/js/dynamic_list_filters.js` + `templates/components/list_filters.html` (el shell lo inyecta como `template`); el `<form method="get" data-dynamic-list-filters>` va sin `class` y cada control con `aria-label`, porque el JS vacía el form al montar. Filtro rápido en píldora: `_filtro_pildora.html`, fuera de ese form. Ficha: `.claude/design/componentes/filtros.md` |
| Tabla densa backoffice | Canónico reutilizable | `static/custom/css/nodo-tables.css`: `.nodo-thead-row`, `.nodo-th`, `.nodo-td` dentro de `overflow-x-auto` + `table.w-full.border-collapse` (ancho `max-content` debajo de `lg`, 100 % desde `lg`); acción de fila con `.nodo-icon-btn` y `aria-label` con el registro. La columna de acciones se nombra con `sr-only` y lleva `nodo-col-acciones` (fija a la derecha, sombra de scroll con `nodo-tables.js`). Ficha: `.claude/design/componentes/tabla.md` |
| Menú de fila (⋮) | Canónico reutilizable | Tag `{% menu_fila id etiqueta %}` (`core/templatetags/nodo_ui.py`) + `components/_menu_fila_item.html`, `nodo-menu-fila.css` y `.js`. Foco atrapado, Escape devuelve el foco, `aria-expanded`/`aria-controls`, ítem deshabilitado con `motivo`, `texto="Más acciones"` (disparador de encabezado) y `abre_modal=` (ítem que abre un modal Alpine). Ficha: `.claude/design/componentes/tabla.md` |
| Tabla de conciliación (celda de diferencia) | Canónico reutilizable | Include `templates/components/_celda_diferencia.html` (`enviada`, `recibida`, `item` opcional): contenido de la celda «Diferencia» de una tabla densa canónica. «−2 · faltan» (`badge-danger`), «+1 · de más» (`badge-warning`), «sin diferencia» sin badge y «—» si todavía no se recibió. Solo resta, con el filtro `menos`. Ficha: `.claude/design/componentes/conciliacion.md` |
| Lista de tarjetas para móvil | Canónico reutilizable | Include `templates/components/_lista_tarjetas.html` (`nombre`, `tarjetas` armadas por la vista: título, subtítulo, badges, 2 a 4 pares, acción principal, menú ⋮ opcional): alternativa de una tabla a menos de `md`; la tabla va en `hidden md:block` y la lista `md:hidden`, con las mismas URL y `data-*`. Ficha: `.claude/design/componentes/lista_tarjetas.md` |
| Tarjeta de edificio | Canónico reutilizable | Include `templates/components/_tarjeta_edificio.html` (`edificio` dict armado por el servicio; `url_ver` y `url_editar`, `url_desvincular`, `url_agregar_persona` opcionales por capacidad): estado edilicio, ocupación con `_barra_umbral`, Disponibles / Kits / Equipo, pie «Abrir edificio», ⋮ con `menu_fila`. Ficha: `.claude/design/componentes/tarjeta_edificio.md` |
| Tarjeta de dispositivo para derivar | Canónico reutilizable | Include `templates/components/_tarjeta_dispositivo_derivar.html` (`dispositivo` dict armado por la vista: nombre, localidad, plazas libres y reservadas, `distancia_km` o `distancia_texto` en `data-distancia`, `marca` ALCANZA / FALTAN / SIN_PLAZAS, acción opcional con `accion_motivo`). No infiere el bloqueo de la marca. Ficha: `.claude/design/componentes/tarjeta_dispositivo_derivar.md` |
| Chips de enlace | Canónico reutilizable | Include `templates/components/_chips_enlace.html` (`nombre`, `chips` armados por la vista: `texto`, `url`, `activo`, `n`, `tono`, `estado`; `aria_current` opcional): filtro corto o cambio entre hermanos con recarga, `aria-current` en el activo. Ficha: `.claude/design/componentes/chips_enlace.md` |
| Estado vacío backoffice | Canónico reutilizable | Pieza única `templates/components/_estado_vacio.html`, dentro de la card de la lista; variante con filtros («Limpiar filtros») decidida con el filtro `hay_filtros` de `core/templatetags/nodo_ui.py`. Ficha: `.claude/design/componentes/estado_vacio.md` |
| Paginación | Canónico reutilizable | Pieza única `templates/components/_paginacion.html` (`page_obj`, `entidad`, `entidad_plural`, `filtros_qs`, `param`, `extra_qs`); con `param` propio por lista, una pantalla pagina más de una (una por solapa). Solo se muestra con más de una página y va dentro de la card. Ficha: `.claude/design/componentes/paginacion.md` |
| Tabla de cantidades | Canónico reutilizable | Include `templates/components/_tabla_cantidades.html`: una fila por ítem con control de cantidad, dentro del `<form>` del consumidor; ARIA (`campo_control`) y error por fila desde el servidor; sin card ni paginación; en el celular entra entera, sin scroll (`nodo-tabla-cantidades`). Ficha: `.claude/design/componentes/tabla_cantidades.md` |
| Tabla de movimientos | Canónico reutilizable | Include `templates/components/_tabla_movimientos.html`: movimientos de stock con signo escrito (+8 / −3), badge de tipo y filas armadas por el servicio (`fila_de_movimiento`); sin card ni paginación. Ficha: `.claude/design/componentes/tabla_movimientos.md` |
| Alertas inline backoffice | Canónico reutilizable | Pieza única `templates/components/_alerta.html` (`tono`, `titulo`, `texto`, `role`; opcionales `icono`, `accion_url` + `accion_texto`); bloqueo y advertencia se distinguen por el encabezado y por si la acción sigue disponible, no por el color. Ficha: `.claude/design/componentes/alerta.md` |
| Ubicación sin mapa | Canónico reutilizable | Pieza única `templates/components/_ubicacion.html` (`latitud`, `longitud`; opcionales `plano_url`, `plano_nombre`, `texto_enlace`): coordenadas legibles, enlace «Ver en el mapa» a Google Maps (`url_en_google_maps`, pestaña nueva, `noopener noreferrer`) y plano como adjunto; sin coordenadas, estado vacío. Sin librería de mapas ni CSP. Ficha: `.claude/design/componentes/ubicacion.md` |
| Cargador de Google Maps | Canónico reutilizable | Include `templates/components/_google_maps.html` (sin contexto, en `customJS`) + `static/custom/js/nodo-mapa.js`: expone `window.NodoMapa` (`configurado`, `crearMapa`, `importar`, `esPreciso`), pide Google recién en la primera llamada y usa el Map ID del ambiente. Marcadores con `AdvancedMarkerElement`, nunca `google.maps.Marker`; la CSP se abre solo con `GOOGLE_MAPS_API_KEY`. Ficha: `.claude/design/componentes/mapa_google.md` |
| Domicilio con mapa | Canónico reutilizable | Include `templates/components/_ubicacion_domicilio.html` (`domicilio`, `latitud`, `longitud`; opcionales `localidad_id`, `provincia_id`, `domicilio_extra_id`, `domicilio_externo`, `a_pedido`) + `nodo-ubicacion.js/.css`, sobre el cargador de Google Maps: geocodifica, marcador arrastrable, coordenadas en el form. `a_pedido=True` en el domicilio de una persona (SEC-33). Ficha: `.claude/design/componentes/ubicacion_domicilio.md` |
| Mapa con capas | Canónico reutilizable | Include `templates/components/_mapa_capas.html` (`nombre`, `puntos`; opcionales `etiqueta`, `alto`, `a_pedido`, `detalle`) + `nodo-mapa-capas.js/.css`: píldora o círculo (`forma`) por `tono`, detalle en InfoWindow, encuadre. El panel lo arma la pantalla y se sincroniza por `data-mapa-*` y `data-item`. Ficha: `.claude/design/componentes/mapa_capas.md` |
| Mapa de plazas y leyenda | Canónico reutilizable | Includes `templates/components/_mapa_plazas.html` (`plazas`, `total`) y `_leyenda_plazas.html` (`leyenda`): estado y `tono` los decide la vista; cada plaza lleva texto e ícono además del color, y es enlace si trae `url` o botón sin recarga si trae `click`. Tope 200 por sector. Ficha: `.claude/design/componentes/mapa_plazas.md` |
| Galería fotográfica histórica | Canónico reutilizable | Include `templates/components/_galeria_fotos.html` (`fotos`, `total`): grilla con `loading="lazy"`, `alt` real y fecha; `media/` va detrás de login. 24 a la vista y el resto plegado en `<details>` («Ver las N fotos restantes»), nunca se descartan; dentro de una línea de tiempo va como `fotos` del evento. Ficha: `.claude/design/componentes/galeria_fotos.md` |
| Errores no de campo | Canónico reutilizable | Pieza única `templates/components/_form_errores.html` (`form`, `titulo`); va justo después de `{% csrf_token %}` y solo aparece si el form trae errores del conjunto (`unique_together`, `clean()` de form), que ningún campo muestra. En un modal que se repite por fila, acotada a la fila que falló. Ficha: `.claude/design/componentes/form_errores.md` |
| Aviso con lista de errores | Canónico reutilizable | Include `templates/components/_aviso_errores.html` (`form`, por contexto) tras `_form_errores.html`: suma, sin reemplazar, un `window.toast` de error con «No se guardó: hay N cosas para corregir» y un ítem «Etiqueta: mensaje» por error, enlazado a su control (`opts.items` de `nodo-toast.js`; `prefijo` opcional nombra el ítem que se guarda). Persiste hasta cerrarlo; sin JS de pantalla. Ficha: `.claude/design/componentes/modern_modal_toast.md` |
| Stat cards / métricas | Canónico reutilizable | Pieza única `templates/components/_stat_card.html` (`etiqueta`, `valor`, `icono` sin `fas`, `tono`; opcionales `kpi_id`, `sufijo`, `nota`, `variante`: sin usarse no cambian el render); grilla del consumidor. Variantes: chica y `variante="tablero"` (grande, 52 px; tono expl?cito o gradiente sin tono; `nodo-stat-card.css`); **sin ranura de cuerpo**: minigráfico o progreso van en la pantalla. Ficha: `.claude/design/componentes/stat_card.md` |
| Línea de tiempo y sección de ficha | Canónico reutilizable | `templates/components/_linea_tiempo.html` (`eventos`: cuando, titulo, detalle, tono, badge; opcional `fotos`, galería en el evento) y `_ficha_seccion.html` (`codigo`, `titulo`, `avance`, `campos`, `bloqueada`, `completa`; plegable) con `_ficha_avance.html` y `nodo-ficha.css` (rayado). Una sección bloqueada no se oculta: muestra avance y quién la completa. Ficha: `.claude/design/componentes/ficha_timeline.md` |
| Contador de avance «N de N» | Canónico reutilizable | Include `templates/components/_contador_avance.html` (`hechos`, `total`, `etiqueta`; opcional `nombre`): «3 de 7 confirmadas» con barra `role="progressbar"` en unidades (`aria-valuemax` = total), no en porcentaje. Los números llegan contados; con total 0 no divide. Con todo hecho, tono `success`. Ficha: `.claude/design/componentes/contador_avance.md` |
| Barra con marcas de umbral | Canónico reutilizable | Include `templates/components/_barra_umbral.html` (`valor`, `maximo`; opcionales `porcentaje`, `tono` y `etiqueta` de `Tension`, `umbral_exigida`, `umbral_critica`, `texto`, `nombre`) + `nodo-barra-umbral.css`: relleno por tono, marcas por `--umbral`, cifra, badge con ícono y leyenda en texto; sin umbrales, variante sin marcas. Frase `sr-only` con valor y nivel; sin cifra, «—». Ficha: `.claude/design/componentes/barra_umbral.md` |
| Gráfico de barras pareadas | Canónico reutilizable | Include `templates/components/_barras_pareadas.html` (`periodos`, dicts u objetos con `etiqueta`, `a`, `b`, `eje` opcional; `serie_a`, `serie_b`, `titulo`; opcionales `id`, `periodo`, `tabla_abierta`) + `static/custom/css/nodo-barras.css`: dos barras por período sin JS, altura `--alto`, leyenda y totales y tabla equivalente en `<details>` que se imprime. Normaliza solo `resumen_barras`. Ficha: `.claude/design/componentes/barras_pareadas.md` |
| Hoja de impresión de tablero | Canónico reutilizable | `static/custom/css/nodo-impresion.css`, cargada por la pantalla en `page_css` (no por el shell): A4 apaisada sin shell; clases gancho `nodo-no-imprimir`, `nodo-solo-impresion`, `nodo-impresion-panel` (el Resumen sale aunque se mire otra solapa) y `nodo-impresion-desplegar`. Sin colores propios. Ficha: `.claude/design/componentes/impresion.md` |
| Ítem de lista de selección | Canónico reutilizable | Include `templates/components/_item_lista.html` (`nombre`; opcionales `meta`, `dato`, `etiqueta`, `tono`, `clave`, `activo`) + `static/custom/css/nodo-item-lista.css`: botón con nombre, dato y badge; el seleccionado es `aria-pressed="true"` (el consumidor lo alterna), foco visible, nombre recortado. La envoltura es del consumidor. Ficha: `.claude/design/componentes/item_lista.md` |
| Campos NODO y `_field.html` | Canónico reutilizable | `templates/components/_field.html` (`field`, `wrapper_class`) + `static/custom/css/nodo-forms.css`: `data-error` siempre presente; ARIA desde `campo_control` y el handler AJAX. Asterisco por `required` o `marca_requerido`, sin cambiar validación. Clase desde el widget (`core/widgets.py`, `programas/forms.py`). Ficha: `.claude/design/componentes/field.md` |
| Campo «Firma» | Canónico reutilizable | `FirmaWidget` (`programas/forms_dinamicos.py`, template `programas/templates/programas/widgets/firma.html`) dentro de `_field.html`: canvas, «Limpiar», nombre y DNI; `static/custom/js/nodo-firma.js` deja el PNG en el oculto `data-firma-trazo`. Para ver: `templates/components/_firma_respondida.html`. Sin librería ni cambios de CSP. Ficha: `.claude/design/componentes/firma.md` |
| Filas repetibles (loop) | Canónico reutilizable | Include `templates/components/_filas_repetibles.html` (`loop` de `FilasRepetiblesMixin`, `campo_template` de la celda, `grilla`) + `static/custom/js/nodo-filas-repetibles.js` + estilos `.nodo-fila-repetible` en `nodo-forms.css`: tabla (hasta 5 preguntas cortas, desde 600px) o caja por fila con «Integrante N» y «Quitar», prototipo en `<template>`, «Agregar…» al pie y oculto `…__filas`. Ficha: `.claude/design/componentes/filas_repetibles.md` |
| Tabla de filas respondidas (loop) | Canónico reutilizable | Include `templates/components/_tabla_filas_respondidas.html` (`repetible` del servicio, `valor_template` de la pantalla): lectura de un loop como tabla densa sin acciones, «Integrante N» en la primera columna y una columna por pregunta; oculto en la fila → «—». Revisión de Becas, fichas e informe de Dispositivos. Ficha: `.claude/design/componentes/filas_repetibles.md` |
| Botones y badges NODO | Canónico reutilizable | `static/custom/css/nodo-buttons.css` (`btn-nodo` + variante + tamaño, `.nodo-icon-btn`, `.nodo-icon-btn--danger`, y `btn-fit` —sin `min-width`— solo en headers densos de 3+ acciones y celdas de tabla) y `static/custom/css/nodo-badges.css` (`badge` + variante, siempre con texto además del color). `utils.css` fija `[hidden]` global (ver ficha). Ficha: `.claude/design/componentes/botones_badges.md` |
| Tarjeta de turno y entradas de bitácora | Canónico reutilizable | `templates/components/_turno_tarjeta.html` (`turno`) y `templates/components/_entradas_bitacora.html` (`entradas`, `total`): estado y tono desde la pantalla, texto escapado con ícono. `url_corregir`, `url_detalle`, `adjuntos` y `edificio` opcionales, autorizados por la vista. Tope 100, recorte en vista. Ficha: `.claude/design/componentes/turno_bitacora.md` |
| Indicador de pasos (stepper) | Canónico reutilizable | Pieza única `templates/components/_stepper.html` (`pasos` con `etiqueta` y `url`, `paso_actual` base 1) + `static/custom/css/nodo-stepper.css`; círculo de 28 px, conector de 56 px, estados hecho/actual/pendiente. El estado va también en texto `sr-only` y `aria-current="step"`; los pasos hechos son links. Ficha: `.claude/design/componentes/stepper.md` |
| Buscar persona por DNI | Canónico reutilizable | Bloque `[data-consulta-persona]` de `_formulario1_bloques.html`, solo si la pantalla pasa `url_consultar_persona` (mesa y puerta del dispositivo) + `nodo-consulta-persona.js`: botón bajo la grilla del DNI, sexo si no está en el legajo, resultado con `window.toast`. Misma consulta y tope que la app. Ficha: `.claude/design/componentes/consulta_persona.md` |
| Sugerencias de personas | Canónico reutilizable | Mejora progresiva sobre un `<input data-sugerencias-url>`: `nodo-sugerencias.js` + `.css` (`static/custom/`), solo en la pantalla que la usa. Desde 3 caracteres, combobox accesible, `textContent`; el servidor valida igual. `data-sugerencias-destino` deja el valor del par en un oculto. Selectores: `personas_sugeridas.py`, `agentes_sugeridos.py`, `equipo_sugeridas.py`. Ficha: `.claude/design/componentes/sugerencias.md` |
| Tabs backoffice | Canónico reutilizable | Solapas en una surface, con `role="tablist"` + `aria-label`, `role="tab"` + `id` + `aria-controls` + `aria-selected`, `role="tabpanel"` + `id` + `aria-labelledby`, y estado en `x-data` + querystring `tab`. **ARIA y teclado obligatorios:** el teclado lo da `static/custom/js/nodo-tabs.js` desde el shell; ninguna pantalla escribe el suyo. Lo que abre otra pantalla es acción del encabezado, no una solapa. Ficha: `.claude/design/componentes/tabs.md` |
| Índice de secciones de un modal | Canónico reutilizable | Include `templates/components/_indice_secciones.html` (`nombre`) + `static/custom/js/nodo-indice-secciones.js`: botones que llevan a cada sección (`data-indice-seccion`, `data-indice-titulo`) del cuerpo que scrollea (`data-indice-cuerpo`); `aria-current`, «Revisar» en la que tiene errores, oculto con menos de 2. Va con el panel `max-w-4xl` del Modal. No es tabs. Ficha: `.claude/design/componentes/indice_secciones.md` |
| Modal Becas accesible (partes) | Canónico reutilizable | `static/custom/js/becas-modal.js` + `programas/templates/programas/becas/_modal_header.html` + `programas/templates/programas/becas/_modal_footer.html`; **transversales**: se incluyen desde esa ruta cargando `becas-modal.js` en `customJS`, también fuera de Becas. Ficha: `.claude/design/componentes/modal_partes.md` |
| Modal global `ModernModal` y toasts | Canónico reutilizable | Markup y script en `templates/includes/base.html` (`#modal-overlay`) + `static/custom/js/nodo-toast.js` y `static/custom/css/nodo-toast.css`; motor de las confirmaciones sí/no y único sistema de avisos (`window.toast`). Ficha: `.claude/design/componentes/modern_modal_toast.md` |
| Guardado AJAX y confirmaciones de Becas | Canónico reutilizable | `programas/templates/programas/becas/_ajax_js.html` (forms `data-ajax`) y `programas/templates/programas/becas/_confirm_js.html` (`data-confirm-url`); **transversales**. Contrato JSON `{ok,target,html,message}` / `{ok:false,errors}` / `confirm_required`; al guardar, `becas-saved` con la respuesta en `detail`. Ficha: `.claude/design/arquetipos/confirmacion.md` |
| Formulario con asistencia lateral | Canónico reutilizable | P3 `programas/templates/programas/dispositivos/legajo/form.html`: grilla `grid grid-cols-1 lg:grid-cols-3 gap-5`, form en `lg:col-span-2`, paneles de dominio en surfaces canónicas. Apilado móvil; estado y envío con la regla y capacidad existentes. Ficha: `.claude/design/arquetipos/formulario.md` |
| Surface/card backoffice | Canónico reutilizable | Secciones y paneles con `bg-white rounded-xl border border-base shadow-sm overflow-hidden`; padding `p-5`/`p-6`, header interno `px-5 py-4 border-b border-light`, título interno `h2 text-heading font-bold`. Evidencia: `programas/templates/programas/becas/cupo/segmento_detail.html`. Sin cards anidadas salvo métricas o repetidos. |
| Mapa de estados por módulo | Canónico reutilizable | El módulo entrega texto y `tono` para `badge badge-dot badge-{{ tono }}`. Parciales de Becas; Dispositivos comparte `TONOS_ESTADO`: header con `estado_de_dispositivo`, `_estado_badge.html` con filtro `tono_estado_dispositivo` y texto de modelo/dict. P14: `estado_de_tipo`. Estadía: `ESTADOS_VISIBLES`; `puede_ingresar_persona(puede_admitir=)`. Reglas por estado: en la ficha. Equipo: `miembros_del_edificio`. Ficha: `.claude/design/dominio/becas.md` |
| Semáforo de SLA | Canónico reutilizable | Include `templates/components/_semaforo_sla.html` (`estado` EN_TERMINO / POR_VENCER / FUERA ya resuelto, `minutos`, `tramo`; `variante="reloj"` para el texto largo con `role="status"`): `badge badge-dot` con ícono y texto. No calcula nada; un estado desconocido dibuja «Sin SLA» en gris. Ficha: `.claude/design/componentes/semaforo_sla.md` |
| Drag & drop SortableJS | Canónico reutilizable, condicionado | `static/vendor/sortablejs/Sortable.min.js` + `static/custom/css/nodo-constructor.css`; se arrastra solo desde la manija, con alternativa de teclado y anuncio en `aria-live`, y se omite sin permiso de edición. Ficha: `.claude/design/dominio/becas.md` |
| Hero de inicio de programa | Canónico reutilizable, acotado | Tag `{% hero_inicio %}` (`core/templatetags/nodo_ui.py`) + `components/_hero_inicio.html` + `nodo-hero.css`: gradiente de marca, `h1` de 30 px, bajada y una acción. **Solo Inicio y tableros de programa**; reemplaza a `page_header` y no va en otra pantalla (`[R:HEROFUERA]` + `HeroInicioTest`). Ficha: `.claude/design/componentes/hero_inicio.md` |
| Home del backoffice | Canónico reutilizable | `templates/inicio.html` (`core.views.public.inicio_view`): cada panel que pide datos a una API con capacidad se esconde con el mismo `puede` que exige esa API; un panel no se deja fallar en consola ni se muestra vacío como si no hubiera trabajo. Los accesos rápidos siguen la misma regla con la capacidad de su destino (filtro propio en `core/templatetags/rbac.py`, derivado de la constante que usa la vista): un acceso que va a rebotar no se ofrece. |
| Dominio Becas (constructor, SIIS, identificadores, dashboard, eliminar) | Canónico reutilizable | Contratos propios del dominio: constructor de formularios (con el grupo repetible), panel e identificadores de SIIS, Identidad (sexo protegido, caso sin legajo), cupo del link, dashboard, badge «Informativa» (sin cupo; el check, hasta el primer inscripto), eliminar (baja lógica), importación por Excel. Se componen con piezas de este inventario y **no son molde** para otros módulos. Ficha: `.claude/design/dominio/becas.md` |
| Formulario público por diseño (paso 2) | Canónico reutilizable | `portal/templates/portal/inscripcion/paso2.html` + `static/custom/js/nodo-formulario.js` sobre `static/custom/js/nodo-condiciones.js`; sin JS el formulario se muestra completo y el servidor vuelve a evaluar las condiciones. Ficha: `.claude/design/dominio/inscripcion.md` |
| Confirmación SweetAlert2 | Canónico reutilizable, condicionado | `static/custom/css/nodo-swal.css`, `static/custom/js/nodo-swal-theme.js`; **legacy condicionado**: solo las pantallas que ya llaman a SweetAlert2; no se suma a pantallas nuevas. Pantalla nueva: `ModernModal`. |
| Parciales del shell legacy | Legacy solo mantenimiento | `templates/components/alertas_eventos.html`: lo único que sobrevivió al wrapper heredado, que ya no existe. No se incluye en pantallas nuevas. Reemplazo: shell del backoffice y piezas canónicas. |
| Bootstrap/AdminLTE y estilos de pantalla heredados | Legacy solo mantenimiento | `static/custom/css/main.css`, `static/custom/css/custom.css`, `static/custom/css/override.css`; mantener solo en la superficie que los consume. `override.css` define `[x-cloak]` global, así que ningún template necesita su propio `<style>` para eso. |
| Puente `paleta-unificada.css` | Legacy solo mantenimiento | Alias de compatibilidad cargados desde `templates/includes/base.html`; no usar sus utilidades en UI nueva. Reemplazo: tokens semánticos y el componente canónico aplicable. |
| `nodo-brand.css` | Duplicado o conflictivo | Selectores globales de links, submits y foco en `static/custom/css/nodo-brand.css`; el shell los neutraliza parcialmente. Reemplazo: tokens, botones, badges y campos canónicos. |
| CSS responsive/mobile global | Duplicado o conflictivo | `static/custom/css/responsive.css`, `static/custom/css/mobile-forms.css`, `static/custom/css/mobile-modals.css` y `static/custom/css/mobile-tables.css`: reglas globales que compiten con los contratos específicos. `responsive.css` tiene que preservar `.modal-responsive.hidden`: se carga después de Tailwind, igual que `nodo-buttons.css`. Reemplazo: el responsive del shell y del componente. |
| Handler inline de `data-confirm` | Duplicado o conflictivo | El handler inline que escucha `data-confirm` con SweetAlert compite con `data-confirm-url`. No se copia a pantallas nuevas; reemplazo: `ModernModal`. (El `_field.html` propio de Dispositivos, que duplicaba el campo canónico, se borró con FE-23: hay una sola pieza, `templates/components/_field.html`.) |
| SVG inline de Heroicons en el contenido | Duplicado o conflictivo | Íconos pegados a mano en templates, en vez de Font Awesome: compiten con `[R:ICONARIA]` y con el tamaño por token. Heroicons queda solo en el shell (sidebar y navbar). Evidencia: `templates/components/list_filters.html`. |
| Kits, JSX, tokens y documentos previos | Duplicado o conflictivo como autoridad | `docs/design-kb/`; pueden aportar assets o antecedentes, nunca decidir contra el runtime. Reemplazo: este inventario contrastado con código. |

## Vocabulario visual permitido

Lista blanca. Lo que no está acá es una **novedad** (protocolo, paso 6).

- **Color semántico:** `bg-white`, `bg-secondary`, `bg-tertiary`, `bg-{brand|success|warning|danger|info}-soft`,
  `border-base`, `border-light`, `border-brand`, `border-{tono}-subtle`, `text-heading`,
  `text-body`, `text-body-subtle`, `text-fg-{brand|danger|success|warning|info}`.
  Los cinco tonos existen compilados en las tres familias (`bg-{tono}-soft`,
  `border-{tono}-subtle`, `text-fg-{tono}`). Si una de las quince falta, es un hueco
  del set y se completa en `chaco-tokens.css` + `tailwind.config.js`: no se parchea la
  pieza con `border-base`, que es lo que esconde el hueco para la siguiente.
- **Tipografía por rol:** título de página vía `{% page_header %}`; título de surface
  `h2 text-heading font-bold`; subtítulo `h3 text-sm font-bold text-heading`; texto
  `text-sm`; metadato `text-xs text-body-subtle`; números de métrica `text-2xl font-bold`.
- **Espaciado:** página `space-y-6` (listado) o `space-y-5` (detalle y formulario);
  surface `p-5`/`p-6`; header de surface `px-5 py-4 border-b border-light`; grillas
  `gap-3`/`gap-4`.
- **Arbitrarios permitidos:** `text-[17px]`, `max-w-[560px]`, `max-h-[90vh]`, `min-h-[100dvh]`.
- **Íconos:** Font Awesome en el contenido, siempre con `aria-hidden="true"`; Heroicons
  solo en el shell.
- **Gradiente:** `var(--gradient-brand)` queda para el shell y el panel de marca de
  inscripción. En el contenido no: las iniciales de una persona van
  `w-8 h-8 rounded-full bg-brand-soft text-fg-brand` y las métricas chicas sin gradiente
  (un solo acento por bloque). Únicas excepciones: el hero de inicio de programa, solo en
  Inicio y tableros de programa, y la caja de ícono de la stat card `variante="tablero"`, en
  Inicio, tableros de programa y la franja de indicadores operativos que encabeza un detalle de
  Dispositivos (decisión C-2: P1, P4, P12, P19, P21).

## Perfiles de dominio

El lenguaje visual es el mismo en todos los módulos; el vocabulario de dominio, no.

- **Becas** es el programa más maduro y la fuente de las goldens, pero su dominio no se
  traslada: convocatoria, segmento, subsegmento, cupo, lista de espera, beneficiario,
  formulario enviado, relevamiento, padrón y SIIS **solo existen en Becas**.
- **Dispositivos** es operación institucional continua: legajo del dispositivo, estado
  operativo, tipos y auditoría de movimientos; historial que no se borra. El circuito
  operativo viejo —camas, admisiones, egresos, traslados y partes diarios— se dio de baja
  con sus modelos (MVP v2, release A) y **no es vocabulario vigente**: lo reemplazan
  sector, plaza, estadía, turno y bitácora, que entran pantalla por pantalla con el MVP
  (`docs/internal/dispositivos-v2/plan-mvp.md`). No copiar las pantallas dadas de baja.
  También es suyo el relevamiento edilicio (en código `InspeccionEdificio`; las capacidades
  `relevamiento.*` siguen siendo de Becas).
- **Transversal** (shell, usuarios, roles, legajos, portal, configuración): verificar
  consumidores en todos los módulos afectados; Becas no es el único consumidor.
- No se arman landing pages, heros, cards decorativas ni grillas de tarjetas para
  backoffice operativo: la primera pantalla es la herramienta usable. Única excepción:
  `{% hero_inicio %}`, solo en Inicio y tableros de programa; en otra pantalla se rechaza.

## Estados transversales

- **Accesibilidad:** toasts con roles y live regions; modales con `role="dialog"`,
  `aria-modal`, `aria-labelledby`, foco atrapado, Escape y devolución de foco; solapas con
  `tablist`/`tab`/`aria-controls`/`tabpanel`; botones de ícono con `aria-label` que nombra
  el registro. Todo cambio conserva o mejora ese soporte; el color nunca es el único
  indicador.
- **Responsividad:** el shell provee el sidebar móvil/colapsable; las piezas con reglas
  responsive propias se verifican en el CSS que carga esa superficie.
- **Dark mode:** `static/custom/css/chaco-tokens.css` define variables para
  `[data-theme="dark"]` y `.dark`, sin activación comprobada en el shell. Usar tokens; no
  declarar soporte funcional.
- **Portal:** light-only mientras no haya evidencia productiva distinta.

## Reconciliación obligatoria

Si el inventario, una ficha, otro agente o un material histórico contradice el código:

- detené el cambio visual;
- citá las rutas que prueban el comportamiento cargado o usado;
- actualizá acá (o en la ficha) la clasificación, el contrato y el reemplazo recomendado;
- retomá solamente la tarea afectada.

Esa reconciliación no habilita migraciones laterales, limpieza masiva ni cambios de
pantallas ajenas.

## Sincronización y validación

- Si cambiás una pieza clasificada como **Canónico reutilizable** o una golden, el **mismo
  PR** tiene que actualizar su fila acá **o** su ficha en `.claude/design/`; si no,
  `scripts/check_design_agent.py` falla en el hook y en el CI. No la disparan el
  `tailwind.css` generado, los tests ni las vistas.
- La historia de los cambios va al registro de requerimientos (`docs/internal/requerimientos.md` y `docs/internal/requerimientos/`), **nunca** acá: este
  archivo describe el contrato vigente, no cómo se llegó a él.
- Límites verificados por el checker (`--limites`): **la prosa** (todo lo que no es fila de
  tabla) ≤ 16.000 bytes, cada celda del inventario ≤ 450 caracteres y cero referencias de
  historia. Las tablas no tienen tope total: el inventario es un índice y crece una fila por
  pieza, y lo que obliga a que el detalle viva en la ficha es el tope por celda.
- `scripts/design_audit.py --goldens` mantiene en 0 las goldens de la tabla *Arquetipos*;
  si una golden se mueve, se cambia acá y en `GOLDENS` de ese script.
- La auditoría mecánica es un control parcial: no sustituye verificar carga,
  accesibilidad, responsive y comportamiento de la superficie afectada.
