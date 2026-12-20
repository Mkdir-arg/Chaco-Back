# Componente · Solapas (tabs) del backoffice

**Clasificación:** Canónico reutilizable.
**Evidencia (markup completo, con ARIA):**
`programas/templates/programas/becas/cupo/segmento_detail.html`.
**Secundarias:** `programas/templates/programas/becas/config/programa_detail.html` (carga diferida
y solapa condicionada por permiso) y
`programas/templates/programas/becas/relevamientos/convocatoria_detail.html` (deep link; ya
tiene ARIA desde FE-24).

Una acción que el servidor va a rechazar **no se dibuja**, viva en el panel que viva: en
`convocatoria_detail.html` los cuatro botones de export van bajo el mismo flag que decide la
solapa Reportes, aunque uno de ellos esté en el panel de Beneficiarios (Cambio 193, ronda 2).
La solapa «Casos» pasa `informativa=convocatoria.es_informativa` al badge de estado del caso:
en una convocatoria informativa el ENVIADO se muestra «Recibido» (Cambio 652).

No hay include ni tag: las solapas se clonan de la golden de detalle con su ARIA.

## Contrato

```django
<div class="space-y-5" x-data="{ tab: new URLSearchParams(window.location.search).get('tab') || 'uno' }">
  <div class="bg-white rounded-xl border border-base shadow-sm overflow-hidden">

    <div class="border-b border-base flex gap-1 px-2 flex-wrap" role="tablist" aria-label="Secciones del segmento">
      <button @click="tab='uno'" type="button" role="tab" id="tab-uno" aria-controls="panel-uno"
              :aria-selected="tab==='uno'"
              class="px-4 py-3 text-sm border-b-2 -mb-px transition flex items-center gap-1.5 whitespace-nowrap"
              :class="tab==='uno' ? 'text-fg-brand border-brand font-bold' : 'text-body-subtle border-transparent hover:text-body font-medium'">
        <i class="fas fa-users" aria-hidden="true"></i> Uno
        <span class="badge" :class="tab==='uno' ? 'badge-info' : 'badge-gray'">{{ n_uno }}</span>
      </button>
    </div>

    <div x-show="tab==='uno'" x-cloak role="tabpanel" id="panel-uno" aria-labelledby="tab-uno">…</div>
  </div>
</div>
```

- Las solapas van **dentro de una surface**, como primera fila. En el arquetipo Dashboard la barra
  ocupa sola su surface y cada panel es una pila de surfaces debajo (`arquetipos/dashboard.md`).
- Barra: `border-b border-base flex gap-1 px-2 flex-wrap` con `role="tablist"` y `aria-label`. Con 4 o más solapas o etiquetas largas (relevamientos, detalle del dispositivo) la barra se parte en dos: envoltorio `border-b border-base` y, adentro, `flex gap-1 px-2 overflow-x-auto -mb-px` con el `role="tablist"`; las solapas van **sin** `-mb-px` y con `shrink-0` (junto con `whitespace-nowrap`): sin `shrink-0` el flex las comprime y el ícono y el contador quedan encimados sobre la etiqueta. A 390 px quedan en una fila con scroll horizontal. Con `overflow-x-auto` en la misma barra que lleva el borde y solapas con `-mb-px`, el navegador fuerza `overflow-y:auto`: aparece una barra vertical y se recorta el subrayado activo.
- Ítem: `px-4 py-3 text-sm border-b-2 -mb-px transition flex items-center gap-1.5`; activo
  `text-fg-brand border-brand font-bold`; inactivo
  `text-body-subtle border-transparent hover:text-body font-medium`.
- Cada botón: `type="button"`, `role="tab"`, `id="tab-<x>"`, `aria-controls="panel-<x>"` y
  `:aria-selected`.
- Cada panel: `role="tabpanel"`, `id="panel-<x>"`, `aria-labelledby="tab-<x>"`, con `x-cloak`.
- Contadores: `badge` con variante **declarada** (`badge-info` en la activa, `badge-gray` en las
  demás), nunca utilidades de color sueltas.
- Deep link por querystring:
  `tab: new URLSearchParams(window.location.search).get('tab') || '<default>'` en el `x-data`.
  Con vista que resuelve la solapa, `tab: '{{ solapa }}'` y `x-cloak` solo en los paneles inactivos; ver
  `arquetipos/dashboard.md`.

## Teclado

Lo da `static/custom/js/nodo-tabs.js`, que el shell carga **una sola vez** para todo el
backoffice: ← → mueven el foco con vuelta circular, Home/End van a los extremos, y el
`tabindex` itinerante deja tabulable solo la solapa activa (Tab entra y sale de la barra en
un paso). Activa la solapa disparando su `click()`, así que no necesita saber nada del
estado de la pantalla (salvo la solapa marcada con `data-solapa-navega`, que es la que, sin su contenido, abre otra
página: con las flechas solo recibe el foco, y se abre con Enter, Espacio o clic). Antes de cada foco por teclado reparte el `tabindex` siempre (la enfocada `"0"`, las demás `"-1"`: al volver con ← a la solapa que ya era la activa el click no cambia `aria-selected`, y sin esto quedarían dos tabulables); lee `aria-selected` para repartir el `tabindex` y un
`MutationObserver` lo recalcula cuando ese atributo cambia. Si la barra desborda en horizontal (celular), al montar y en cada cambio deja a la vista la solapa activa moviendo solo el `scrollLeft` de la barra; sin desborde no hace nada y nunca toca el scroll vertical.

**Una pantalla no escribe su propio manejo de teclado.** Lo único que tiene que hacer es
declarar el ARIA del contrato de arriba.

## Reglas

- **Una barra de solapas solo contiene solapas.** Lo que abre **otra pantalla** va como acción
  del encabezado (`btn-nodo btn-secondary btn-sm`), no como una solapa con `ml-auto`.
- Solapa con carga diferida: su `@click` agrega `$dispatch('<evento>')` y el JS escucha ese
  evento en `window`.
- Solapa que navega (`data-solapa-navega`, solo mientras su contenido no está cargado): su `@click` es
  `window.location.href='<url con ?tab=>'`; el atributo evita que pasar por ella con las flechas recargue la página.
  Ver `arquetipos/detalle.md`.
- Solapa condicionada por permiso: el mismo `{% if %}` envuelve **el botón y el panel**.
- Una acción de la pantalla que lleva a una solapa (un botón de «Qué hacer ahora» que dice «Anotar un contacto») solo cambia
  el estado del `x-data` (`@click="tab='contactos'"`), que el contenedor comparte con los modales; no escribe su propio manejo
  de solapas. Consumidor: la ficha del caso de Emergencia (`emergencia/casos/detail.html`, `tab: '{{ solapa }}'`).
- Si una solapa tiene listado paginado, ver la limitación de `components/_paginacion.html` en su
  ficha: una sola lista paginada por pantalla.
- Un `<form method="get">` dentro de una solapa —filtros en píldora, un buscador— lleva **su**
  clave en el oculto `tab`, no la que resolvió el servidor: si no, filtrar desde cualquier solapa
  que no sea la activa devuelve a la activa. Ver `componentes/filtros.md`.
  En el arquetipo Dashboard la barra es una sola, arriba, y copia la solapa visible al enviar.

## Prohibido

- Solapas sin `tablist`/`tab`/`aria-controls`/`tabpanel`/`aria-labelledby`.
- `<a href="#…">` como solapa.
- Calcular el contenido de todas las solapas en la vista cuando el volumen puede crecer.
- Perder la solapa activa al paginar o exportar: viaja en la querystring.
- Un handler de `keydown` propio sobre la barra de solapas: ya está en el shell.
