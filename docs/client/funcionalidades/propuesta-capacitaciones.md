# Capacitaciones internas — Propuesta

!!! abstract "En una línea"
    Un espacio dentro del sistema para que el Ministerio arme **capacitaciones por módulo** (con videos, lecturas y documentos), las asigne a quien corresponda y **sepa quién avanzó y quién no**.

| | |
|---|---|
| **Alcance** | Transversal: todo el sistema, empezando por Becas |
| **Estado** | Propuesta, a aprobar por el Ministerio |
| **Esfuerzo estimado** | 156 h |
| **Fecha** | 30/11/2026 |

!!! success "Mockup navegable"
    Las pantallas están dibujadas sobre el sistema real: **[Capacitaciones — mockup](../mockups/analisis-011-013.html#capacitaciones)**.

---

## Problema de hoy

El sistema suma módulos (Becas, Dispositivos, Notificaciones…) y cada persona nueva, o cada cambio importante, necesita una explicación. Hoy esa explicación vive afuera del sistema:

- El video de capacitación de Becas (2 h 12 min) circula como un archivo suelto.
- Los instructivos se mandan por WhatsApp o por correo.
- No hay forma de saber quién vio qué, ni de darle a un usuario nuevo un camino ordenado para aprender.

---

## Qué se propone

Un módulo de **capacitaciones internas** dentro del backoffice.

### Cómo se arma una capacitación

Quien tenga el permiso de **autor**:

1. Crea la capacitación: título, descripción, módulo al que se refiere (Becas, Dispositivos, General…), imagen de portada, duración estimada y si es **obligatoria**.
2. La divide en **pasos**, que pueden ser:
    - **Video**: un archivo de video subido al sistema, con un texto de acompañamiento.
    - **Lectura**: un texto con formato básico (títulos, negritas, listas, enlaces e imágenes).
    - **Documento**: un PDF (manual o instructivo) con una nota.
3. Ordena los pasos arrastrándolos (también se puede con el teclado).
4. Elige **a quién va dirigida**: por rol (por ejemplo, «Territorial de Becas»), por programa o a personas puntuales.
5. Mira la **vista previa**, tal como la va a ver el usuario, y la **publica**.

### Cómo la usa cada persona

1. En el menú aparece **«Mis capacitaciones»**, con un contador de pendientes.
2. Ve tres grupos: **Para hacer** (las obligatorias primero), **Completadas** y **Disponibles** (publicadas para todos, sin asignar).
3. Al abrir una capacitación ve a la izquierda el **índice de pasos** con su estado y a la derecha el paso actual.
4. Un video queda como **visto** al reproducirse casi completo; cualquier paso se puede marcar como completado con el botón **«Marcar como completado y seguir»**.
5. Al terminar el último paso, la capacitación pasa a Completadas con la fecha.

### Seguimiento

Los supervisores ven, por capacitación, **quién la completó y quién no**, con el avance de cada persona, y pueden **exportarlo a una planilla**. Si hay capacitaciones obligatorias pendientes, se muestra un aviso en el Inicio (no bloquea el uso del sistema).

### Reglas que importan

- Una capacitación se publica solo si tiene al menos un paso.
- El video se sube en formato MP4, hasta 500 MB; los documentos, hasta 20 MB.
- Si se agrega un paso a una capacitación ya publicada, quien la había completado vuelve a «En curso» con el aviso de que hay contenido nuevo. Cambiar el texto de un paso no reinicia el avance.
- El **avance nunca se borra**: ni al archivar la capacitación ni si la persona cambia de rol.
- Un video o documento solo lo ve quien tiene la capacitación asignada o disponible, y los autores.
- Si un video no carga, se ofrece la descarga directa y el paso se puede marcar como completado igual.

---

## Pantallas

*Ver: [Capacitaciones — todas las pantallas](../mockups/analisis-011-013.html#capacitaciones)*

| Pantalla | Qué muestra |
|---|---|
| **2a · Mis capacitaciones** | Las capacitaciones de cada persona en tarjetas, agrupadas en Para hacer, Completadas y Disponibles |
| **2b · Cursar una capacitación** | El índice de pasos con su estado, el reproductor o el texto del paso actual y el botón para completar y seguir |
| **2c · Administrar: detalle de una capacitación** | Las solapas Pasos, Destinatarios y Avance, con el orden de los pasos y el seguimiento por persona |

---

## Qué queda fuera

- Evaluaciones o cuestionarios con nota y certificado.
- Capacitaciones para ciudadanos o para la app móvil.
- Conversión automática de los videos a otros formatos.
- Comentarios o preguntas en cada paso.
- Recordatorios por correo.

---

## Esfuerzo

**Total: 156 h.**

| Bloque | Qué incluye | Horas |
|---|---|---:|
| Base, permisos y pruebas | Estructura de la función, permisos de autor y de supervisor, grupo propio en el menú y pruebas de seguridad | 18 |
| Administración y contenidos | Lista, alta y edición, publicar, archivar y duplicar; pasos de video, lectura y documento con su orden; editor de lectura; subida de videos con barra de progreso y reproducción con avance y retroceso | 43 |
| Destinatarios y «Mis capacitaciones» | Asignación por rol, programa o persona; las tres listas de cada usuario y el contador del menú | 16 |
| Cursado y seguimiento | Pantalla de cursado, registro de avance, avance por capacitación con exportación y aviso en el Inicio | 22 |
| Diseño y pruebas | Diseño de la pantalla de cursado y de tres piezas nuevas (18 h) · pruebas funcionales y de calidad (30 h) | 48 |
| Puesta en marcha y primera capacitación | Preparación del espacio para los videos en cada ambiente (5 h) · carga de la primera capacitación de Becas junto con el equipo (4 h) | 9 |
| **Total** | | **156** |

!!! warning "Dependencia"
    La subida de videos grandes requiere que el proveedor de infraestructura habilite el tamaño de subida, el espacio de almacenamiento y la configuración que permite adelantar y retroceder el video sin descargarlo entero. **Mientras eso no esté habilitado, los videos se enlazan desde un servicio externo**, aunque el Ministerio haya elegido subirlos al sistema. Enlazar videos externos baja el esfuerzo de los videos pero suma una revisión de seguridad.

---

## Decisiones del Ministerio

| Decisión | Propuesta por defecto |
|---|---|
| ¿Los videos se suben al sistema o se enlazan desde un servicio externo? | Se suben al sistema: los datos y el acceso quedan dentro |
| ¿Cuánto espacio de almacenamiento para videos se puede contar en producción? | 20 GB iniciales |
| ¿Hace falta una evaluación al final de cada capacitación? | No en esta etapa |
| ¿Quién es autor de capacitaciones? ¿Se crea un rol «Capacitador»? | Sí, un rol nuevo de Backoffice con el permiso de autor |
| ¿Las capacitaciones obligatorias bloquean el uso del sistema? | No: solo se muestra un aviso en el Inicio |
| ¿El texto de las lecturas se escribe en un editor visual o en un formato simple? | Editor visual mínimo |
