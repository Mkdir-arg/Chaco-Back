# Componente · Filas repetibles (grupo repetible / loop)

**Clasificación:** Canónico reutilizable. Pieza única (grupo repetible del constructor, épica 1491, issue 1495).
**Evidencia:** `templates/components/_filas_repetibles.html`, `static/custom/js/nodo-filas-repetibles.js`,
`static/custom/css/nodo-forms.css` (`.nodo-filas-repetibles__*`, `.nodo-fila-repetible*`),
`programas/forms_dinamicos.py` (`FilasRepetiblesMixin`).
**Consumidores de referencia:** formulario del tipo de dispositivo
(`programas/templates/programas/dispositivos/legajo/_formulario_tipo_filas.html`, celda
`_formulario_tipo_campo.html`) y paso 2 del link público (`portal/templates/portal/inscripcion/paso2.html`,
celda `portal/templates/portal/inscripcion/_campo_fila.html`).

## Qué dibuja

Un grupo del formulario marcado como repetible en el constructor: la persona responde sus preguntas una
vez por fila y agrega las que necesite.

- **Fila:** caja `.nodo-fila-repetible` (borde `border-base`, `radius-lg`, fondo `bg-tertiary`) con
  `.nodo-fila-repetible__cabecera`: «{nombre de la fila} N» a la izquierda y «Quitar» (botón de texto con
  una cruz, `aria-label` con el nombre de la fila) a la derecha. Debajo, la grilla de celdas que pasa el
  consumidor (`grilla`, por defecto una columna).
- **Variante tabla** (`.nodo-filas-repetibles--tabla`, `loop.en_tabla`): los títulos van una sola vez en
  `.nodo-filas-repetibles__encabezado` y cada fila es un renglón con su número, sus campos y la cruz de «Quitar».
  La decide `entra_en_tabla` (`programas/forms_dinamicos.py`): hasta 5 preguntas, todas de texto, número, fecha o
  selector, sin textos intercalados. Con archivo, firma, selector múltiple o más preguntas quedan las tarjetas.
  Se activa por el ancho del componente (`@container`, desde 600px): en el celular siguen las tarjetas. El HTML de
  la fila es el mismo en las dos formas; cada control conserva su `<label>` (oculto a la vista) y el encabezado es
  `aria-hidden`. Un campo oculto por su condición deja su lugar vacío, sin correr las columnas. En el paso 2 la
  columna de contenido pasa de 520 a 760px cuando hay un loop en tabla (`base_inscripcion.html`).
  El tope de columnas está en `MAXIMO_COLUMNAS_TABLA` y en `nodo-forms.css` (una regla por columna): se cambian juntos.
  El grupo con foco va por encima del siguiente, para que no tape la lista de un buscador (Cambio 656).
- **Íconos:** SVG en línea (`.nodo-filas-repetibles__icono`), porque el portal no carga Font Awesome.
- **Celda:** la dibuja el parcial del consumidor (`campo_template`), el mismo que usa para un campo suelto
  en esa pantalla. Cada celda conserva `data-item="<clave>"`; lo que la distingue es la fila que la contiene.
- **Agregar:** `btn-nodo btn-secondary btn-sm` con el texto configurado («Agregar integrante»; por
  defecto «Agregar otro»). Al llegar al máximo (50) se deshabilita y aparece el aviso `.nodo-filas-repetibles__tope`.
- **Prototipo:** `<template data-loop-prototipo>` con la marca `__FILA__` en nombres, `id`, `for` y
  `data-geo-provincia`. «Agregar» la reemplaza por un uuid nuevo.

## Contrato con el servidor

- Cada celda es un field `<clave>__<_fila>`. El oculto `[data-loop-filas]` (`<clave del loop>__filas`)
  lleva los `_fila` en orden: así el servidor sabe qué filas llegaron, aunque se hayan quitado del medio.
- Sin JS se ven y se envían las filas que trajo el servidor. Con JS, agregar y quitar disparan `change`
  en el formulario, así se recalculan las condiciones.
- Condiciones por fila: los motores de cada pantalla (`nodo-formulario.js`, `nodo-formulario-tipo.js`)
  leen el loop con `NodoFilasRepetibles.respuestasDe` y ocultan y deshabilitan, fila por fila, con
  `aplicarEnFilas` (lo oculto no viaja en el POST). Un loop oculto por su condición deshabilita todo,
  también el oculto de las filas. `aplicarEnFilas` recibe la fecha con la que se evalúan (por defecto, hoy).
- Un formulario puede dejar columnas afuera con `_se_edita(item)` de `FilasRepetiblesMixin`: «Editar respuestas» del caso
  (Cambio 671) no ofrece archivos ni firmas, y los conserva en su fila.

## Lectura: tabla de filas respondidas (issue 1497)

Lo ya respondido en un loop se lee con `templates/components/_tabla_filas_respondidas.html`
(`repetible` = `{etiqueta, columnas, filas}` del servicio, `valor_template` = el parcial con que la pantalla
dibuja el valor de un campo suelto, que recibe la celda como `item` y como `campo`). Es una tabla densa
canónica (ficha `tabla.md`) de solo lectura y sin columna de acciones: la primera columna es el nombre de la
fila («Integrante 2»), una columna por pregunta. Una celda que no se pedía en esa fila sale «—» con `title`;
sin filas, «Sin filas cargadas.».

- **Consumidores:** revisión del caso de Becas
  (`programas/templates/programas/becas/revision/_detalle/_respuestas.html`, valor
  `programas/templates/programas/becas/_respuesta_valor.html`), fichas de Dispositivos
  (`programas/templates/programas/dispositivos/_formulario_respondido.html`, valor
  `programas/templates/programas/dispositivos/_valor_respondido.html`) e informe del relevamiento
  (`programas/templates/programas/dispositivos/relevamientos/informe.html`, valor
  `programas/templates/programas/dispositivos/relevamientos/_valor_informe.html`).
- **Archivo de una celda:** el servicio lo resuelve por `(clave, fila)` (`_fila` canónico, `id_de_fila`).
  En la carga web, «Ya cargado» de una celda abre su archivo: la vista pasa la URL como
  `urls_archivos["<clave>__<fila>"]`.

## No hacer

- No armar filas repetidas a mano en una pantalla: es este componente o nada.
- No usar la posición de la fila como identificador: los archivos y el servidor usan el `_fila`.
