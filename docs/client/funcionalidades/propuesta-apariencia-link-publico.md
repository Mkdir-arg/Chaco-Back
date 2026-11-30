# Apariencia del link público de inscripción — Propuesta

!!! abstract "En una línea"
    Que el Ministerio pueda cambiar por sí mismo **los colores, los logos, los textos y los datos de contacto** del link de inscripción de Becas, sin pedir una modificación al sistema cada vez que sale una convocatoria con otra identidad.

| | |
|---|---|
| **Programa** | Becas |
| **Estado** | Propuesta, a aprobar por el Ministerio |
| **Esfuerzo estimado** | 112 h |
| **Fecha** | 30/11/2026 |

!!! success "Mockup navegable"
    Las pantallas están dibujadas sobre el sistema real: **[Apariencia del link — mockup](../mockups/analisis-011-013.html#apariencia)**.

---

## Problema de hoy

Cada convocatoria pública de Becas tiene su link de inscripción. La **estructura** de esas pantallas es buena y no se discute, pero todo lo que la persona ve está fijo: los colores, el logo, el título («Preinscripción alumnos del último año»), el correo y el WhatsApp de consultas.

Por eso:

- Una convocatoria con otra identidad (otro programa, otra campaña, otro público) obliga a pedir un cambio al equipo de desarrollo y a esperar una publicación.
- Todos los links abiertos al mismo tiempo se ven iguales, aunque sean de convocatorias distintas.
- Los mismos textos están repetidos en el correo de comprobante, que también hay que cambiar aparte.

---

## Qué se propone

Un módulo del sistema para **crear «apariencias»** y elegirlas para cada link. Una apariencia es un conjunto de:

| Grupo | Qué se puede definir |
|---|---|
| **Marca** | Logo principal, logo secundario opcional, nombre y bajada de la marca |
| **Colores** | Color principal, color secundario del degradé, color del pie e imagen de fondo opcional |
| **Textos** | Etiqueta, título y bajada de la página, mensaje de inscripción enviada y mensaje de link no disponible |
| **Contacto** | Correo de consultas, WhatsApp y aclaración del pie |

### Cómo funciona para el usuario

1. El administrador del programa entra a la lista de apariencias y toca **«Nueva apariencia»**.
2. Completa los datos y ve una **vista previa en vivo**, en escritorio y en celular, de las pantallas que va a ver la persona.
3. Si un color no permite leer bien el texto blanco, el sistema lo avisa y no deja guardar: la página tiene que poder leerse siempre.
4. Al crear o editar una convocatoria pública, quien la arma **elige la apariencia** de una lista, con una miniatura de sus colores.
5. La persona que abre el link ve esa apariencia en todas las pantallas de la inscripción, y la recibe también en el correo de comprobante.

### Reglas que importan

- **Nada cambia el día de la publicación.** Los valores de hoy quedan guardados como la apariencia «DATAÑACH», que no se puede borrar ni modificar. Los links que ya existen se ven exactamente igual.
- Cada programa puede marcar una apariencia como **predeterminada**: los links que no tengan una propia usan esa.
- Se puede **duplicar** una apariencia para armar una variante, y **archivar** la que ya no se usa. Los links que la tenían siguen mostrándola.
- Al editar una apariencia que usan links abiertos, el sistema avisa cuántos son y que el cambio se ve al instante.
- Los logos se aceptan en PNG, JPG o WebP, de hasta 1 MB. No se aceptan otros formatos.
- Los campos opcionales que se dejan vacíos toman el valor de la apariencia DATAÑACH.
- Solo quien tiene permiso de **administrar apariencias** puede crearlas o editarlas; quien arma convocatorias solo puede elegir una ya creada.

---

## Pantallas

*Ver: [Apariencia del link — todas las pantallas](../mockups/analisis-011-013.html#apariencia)*

| Pantalla | Qué muestra |
|---|---|
| **1a · Listado de apariencias** | Cada apariencia con su paleta de colores, los links que la usan, su estado y las acciones de editar, duplicar, archivar y marcar como predeterminada |
| **1b · Editor con vista previa en vivo** | El formulario de la apariencia a la izquierda y, a la derecha, cómo se ve en escritorio y en celular, con el aviso de contraste |
| **1c · Elegir la apariencia al crear un relevamiento público** | Un selector más en la ventana que ya existe para crear el relevamiento |
| **1d · El mismo link con otra apariencia** | Lo que ve la persona, con otro logo, otros colores y otros textos, y qué cambió y qué no |

---

## Qué queda fuera

- Cambiar la **estructura** de la página, el orden de los pasos o la tipografía.
- Personalizar los botones, los campos o los colores del formulario de inscripción (las preguntas se siguen armando con el constructor de formularios).
- Una dirección web propia para cada convocatoria.
- Programar cambios («que cambie el lunes») o guardar el historial de versiones de una apariencia.
- La apariencia del portal ciudadano general.

---

## Esfuerzo

**Total: 112 h.**

| Bloque | Qué incluye | Horas |
|---|---|---:|
| Base de la función | Guardar las apariencias, conservar la actual como DATAÑACH y elegir la que corresponde a cada link | 14 |
| Administración | Lista, alta y edición, duplicar, archivar, marcar como predeterminada, vista previa en vivo y selector de colores con control de contraste | 27 |
| Aplicación en el link y el correo | Las seis pantallas del link y el correo de comprobante toman la apariencia; el selector en la convocatoria y el enlace «Ver cómo se ve»; logos visibles sin iniciar sesión | 21 |
| Permisos | Quién puede administrar y quién solo elegir, con sus pruebas | 8 |
| Diseño y pruebas | Diseño de las piezas nuevas y revisión visual (14 h) · pruebas funcionales y de calidad (24 h) | 38 |
| Puesta en marcha y capacitación | Publicación en pruebas y capacitación a quienes la usan | 4 |
| **Total** | | **112** |

---

## Decisiones del Ministerio

| Decisión | Propuesta por defecto |
|---|---|
| ¿La apariencia se asigna a cada link o a la convocatoria completa? | A cada link: es lo que se comparte con la gente |
| ¿Hace falta guardar el historial de cambios de una apariencia? | No en esta etapa; el sistema registra la última modificación y quién la hizo |
| ¿Quién administra las apariencias: solo el administrador del programa o también quien arma las convocatorias? | Solo quien tenga el permiso de administrar apariencias; el resto elige |
| ¿El correo de comprobante usa la misma apariencia? | Sí |
| ¿Se permite una imagen de fondo en el panel de marca? | Sí, opcional, con una capa de color para que el texto se lea |
