# Novedades de versión — Propuesta

!!! abstract "En una línea"
    **Avisarle al usuario cuando sale una versión nueva y contarle qué trae**, en lenguaje claro, una sola vez y sin molestar, con un historial para volver a consultarlo.

| | |
|---|---|
| **Alcance** | Transversal: sistema web y app móvil |
| **Estado** | Propuesta, a aprobar por el Ministerio |
| **Esfuerzo estimado** | 102 h: 86 h del sistema web + 16 h de la app móvil |
| **Fecha** | 30/11/2026 |

!!! success "Mockup navegable"
    Las pantallas están dibujadas sobre el sistema real: **[Novedades de versión — mockup](../mockups/analisis-011-013.html#novedades)**.

---

## Problema de hoy

El sistema se actualiza varias veces por semana, pero **el usuario no se entera de qué cambió**: descubre las pantallas nuevas por casualidad o por un mensaje del equipo.

- No hay un número de versión visible: nadie puede decir «estoy en la versión tal».
- No existe un resumen de cambios pensado para quien usa el sistema (el registro que lleva el equipo es técnico e interno).
- No queda constancia de quién vio cada novedad.

---

## Qué se propone

### Cómo se publica una novedad

1. Cuando sale una versión, el **editor de novedades** (en general, quien gestiona el proyecto) crea la nota de esa versión.
2. Carga los ítems. Cada uno es del tipo **Nuevo**, **Mejora** o **Corrección**, con módulo, título, descripción breve, imagen opcional, un enlace «Ir a la pantalla» opcional y, si hace falta, los roles a los que se dirige.
3. Para ahorrar redacción, el sistema puede **proponer un borrador** a partir de los cambios incluidos en la versión; el editor los reescribe en lenguaje de usuario y descarta los internos.
4. Marca la nota como **destacada** (abre un aviso al entrar) o **silenciosa** (solo deja un punto en «Novedades»).
5. Mira la **vista previa** según el rol de quien la va a ver y la publica.

### Cómo lo ve el usuario del sistema web

- Al entrar, si hay una versión destacada que le corresponde y todavía no vio, se abre **una sola vez** el aviso «Qué hay de nuevo», con los ítems agrupados por tipo. Puede ir directo a la pantalla nueva o tocar «Entendido».
- En el menú de la persona aparece **«Novedades»**, con un punto cuando hay versiones sin leer, y lleva al **historial** de todas las versiones, con filtros por módulo y tipo.
- Al pie del mismo menú se muestra **qué versión está corriendo**.

### Cómo lo ve el usuario de la app móvil

Al abrir la app después de actualizarla, aparece una hoja con lo nuevo de la app; en el perfil queda el historial.

### Reglas que importan

- Cada persona ve solo lo que corresponde a su rol. Si una versión no trae nada para ella, no se le abre aviso ni se le marca el punto.
- Si alguien estuvo dos semanas sin entrar, ve **un solo aviso** con las versiones apiladas (hasta tres); el resto queda en «Ver todas las novedades».
- Corregir el texto de una nota ya publicada no vuelve a abrir el aviso a quien ya la leyó.
- **Una persona nueva arranca «al día»**: no ve las versiones anteriores a su alta.
- No se publica una nota sin ítems.
- El aviso no aparece en las pantallas públicas ni cuando el sistema obliga a cambiar la contraseña.

---

## Pantallas

*Ver: [Novedades de versión — todas las pantallas](../mockups/analisis-011-013.html#novedades)*

| Pantalla | Qué muestra |
|---|---|
| **3a · Aviso al entrar** | La ventana que se muestra una vez, con los ítems de la versión agrupados por tipo |
| **3b · Menú de perfil e historial de novedades** | El punto de «sin leer», la versión en ejecución y el historial de versiones con filtros |
| **3c · Cargar la nota de una versión** | El formulario del editor, con la lista de ítems ordenable y la vista previa por rol |
| **3d · En la app móvil** | La hoja de novedades que se abre al actualizar la app |

---

## Qué queda fuera

- Enviar las novedades por correo o como notificación al celular.
- Novedades para ciudadanos en el portal.
- Recorridos guiados que resalten los botones nuevos sobre la pantalla.
- Obligar a leer la novedad antes de seguir usando el sistema.

---

## Esfuerzo

**Total: 102 h.**

### Sistema web: 86 h

| Bloque | Qué incluye | Horas |
|---|---|---:|
| Base y permisos | Estructura de la función, permiso de editor y pruebas de quién ve qué | 12 |
| Administración de versiones | Lista, alta y edición de notas con sus ítems, vista previa por rol, publicar y el borrador automático desde los cambios de la versión | 20 |
| Aviso e historial | Aviso al entrar, registro de lectura, «Novedades» en el menú con su punto y el historial con filtros | 16 |
| Versión visible y conexión con la app | Mostrar el número de versión en ejecución y preparar el envío de novedades a la app | 10 |
| Diseño y pruebas | Diseño (8 h) · pruebas funcionales y de calidad (16 h) | 24 |
| Puesta en marcha y capacitación | Publicación en pruebas y capacitación al editor | 4 |
| **Subtotal sistema web** | | **86** |

### App móvil: 16 h

| Bloque | Qué incluye | Horas |
|---|---|---:|
| Hoja de novedades en la app | La hoja que se abre al actualizar, el historial en el perfil y el registro de lectura | 16 |
| **Subtotal app móvil** | | **16** |

!!! note "Se puede aprobar por separado"
    La parte del sistema web se puede construir sin la de la app; la app se suma cuando el Ministerio lo decida.

---

## Decisiones del Ministerio

| Decisión | Propuesta por defecto |
|---|---|
| Cuando se habla de «usuarios de la aplicación», ¿se trata del sistema web, de la app móvil o de ambos? | Ambos: primero el sistema web y la preparación para la app, y la hoja de la app como tarea aparte |
| ¿Quién redacta las notas? | Quien gestiona el proyecto, con el borrador automático como punto de partida |
| ¿Qué formato tiene el número de versión? | La fecha de la versión (por ejemplo, 2026.12.03) en el sistema web y el número actual en la app (por ejemplo, 1.2.44) |
| ¿Se avisa en todas las versiones o solo en las que traen algo visible? | Solo en las que tienen ítems; las versiones técnicas no generan nota |
| ¿Se autoriza al proveedor de infraestructura a ajustar el proceso de publicación para que el sistema conozca su número de versión? | Sí, con aviso al proveedor |
