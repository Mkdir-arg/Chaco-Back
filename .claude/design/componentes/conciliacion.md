# Componente · Tabla de conciliación y celda de diferencia (`components/_celda_diferencia.html`)

**Clasificación:** Canónico reutilizable. La tabla «enviado / recibido / diferencia» **no es una tabla
nueva**: es la tabla densa canónica (`tabla.md`) con una columna cuya celda dibuja esta pieza.
**Evidencia:** `templates/components/_celda_diferencia.html`, el filtro `menos` de
`core/templatetags/nodo_ui.py`, `core/tests/test_nodo_ui_emergencia.py` (`CeldaDiferenciaTest`).
**Consumidor de referencia:** el detalle de una entrega de kits de Emergencia,
`programas/templates/programas/emergencia/kits/detail.html` (ítem · enviado · recibido · diferencia; la unidad
copiada de la línea va como metadato bajo el ítem). Las líneas llegan de `programas/selectors/kits.py`
(`lineas_de`; `entregas_por_recibir_de` cuenta las abiertas de la institución para el aviso de la ficha); el estado de la entrega y la hora de salida (no anterior al armado, al minuto) los decide `programas/services/kits.py`. «Recibida con diferencias sin revisar»
es una sola condición, `q_entrega_sin_revisar` del mismo selector, que comparten el aviso y la foto del tablero E1; desde el Cambio 586 exige además la diferencia **sin cerrar** (`cierre_diferencia` nulo: se cierra reponiendo, una sola vez, o aceptándola con motivo, ambas en `programas/services/kits.py`).
El armado que la llena es idempotente: `crear_entrega` de `programas/services/kits.py` devuelve la entrega ya creada
por el mismo `uuid_cliente` (oculto en la pantalla «Nueva entrega»), así que reenviar el formulario no duplica filas (Cambio 535).
Solo se arma para instituciones que llevan stock (`destinos_posibles` de `programas/selectors/kits.py`, Cambio 661).
La línea guarda el `nombre` del insumo al armarse (`nombre_visible` cae al del ítem si falta): la columna «Ítem» lee ese nombre, no el del catálogo, para que un insumo desactivado no cambie lo que dice una entrega vieja.
El docstring de `programas/services/kits.py` que describe el orden de los candados (entrega, línea, caso) ya no repite una línea; el código no cambió.

## Invocación

```django
<div class="overflow-x-auto">
  <table class="w-full border-collapse">
    <thead>
      <tr class="nodo-thead-row">
        <th class="nodo-th">Ítem</th>
        <th class="nodo-th text-right">Enviado</th>
        <th class="nodo-th text-right">Recibido</th>
        <th class="nodo-th">Diferencia</th>
      </tr>
    </thead>
    <tbody>
      {% for linea in lineas %}
      <tr class="hover:bg-secondary">
        <td class="nodo-td text-heading font-medium">{{ linea.item }}</td>
        <td class="nodo-td text-right">{{ linea.cantidad_enviada }}</td>
        <td class="nodo-td text-right">{{ linea.cantidad_recibida|default_if_none:"—" }}</td>
        <td class="nodo-td">{% include "components/_celda_diferencia.html" with enviada=linea.cantidad_enviada recibida=linea.cantidad_recibida only %}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</div>
```

La tabla va dentro de la card de la lista, con el contrato completo de `tabla.md`. La pieza es **el contenido
de la celda**: el `<td class="nodo-td">` lo escribe el consumidor.

| Parámetro | Efecto |
|---|---|
| `enviada` | Entero: la cantidad que salió |
| `recibida` | Entero: la cantidad que se recibió. `None` = todavía no se recibió |
| `item` | Opcional, el nombre del ítem: se suma entre paréntesis al texto del badge («−2 · faltan (Agua 6 l)»). Para una tabla donde una fila junta varios ítems (la solapa Kits del edificio) |

## Qué dibuja

| Caso | Render | Texto |
|---|---|---|
| `recibida` menor que `enviada` | `badge badge-danger` | «−2 · faltan» («−1 · falta») |
| `recibida` mayor que `enviada` | `badge badge-warning` | «+1 · de más» |
| iguales | `text-body-subtle`, sin badge | «sin diferencia» |
| `recibida` es `None` | raya `aria-hidden` + `sr-only` | «—» («Todavía no recibida» para el lector de pantalla) |
| algún valor no es un entero | raya `aria-hidden` + `sr-only` | «—» («Sin dato») |

## Reglas

- **Lo único que hace la pieza es la resta** `recibida − enviada`, con el filtro `menos` (devuelve `None` si
  alguno de los dos no es un entero). Sumar, totalizar o decidir el estado de la entrega es del servicio.
- El signo y la palabra van siempre en texto: el color solo resalta la fila que difiere. Por eso «sin
  diferencia» no lleva badge: en una entrega completa no hay nada que resaltar.
- Un dato que falta se dibuja como raya, **nunca** como «sin diferencia».
- Lo que llegó de más también es una diferencia (`warning`): no se oculta ni se pinta como éxito.

## Prohibido

- Una tabla propia para la conciliación (clases de celda sueltas, colores por fila): es la tabla canónica.
- Pintar la fila entera de rojo, o usar solo el color del número para marcar la diferencia.
- Calcular la diferencia en el template del consumidor (`{% if a != b %}`) o repetir el badge a mano.
- Usar el filtro `menos` para aritmética de negocio: existe para presentar esta diferencia.
