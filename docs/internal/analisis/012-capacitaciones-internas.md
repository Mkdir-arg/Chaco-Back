# Análisis funcional 012 — Capacitaciones internas

**Estado:** En análisis
**Fecha de análisis:** 2026-11-28
**Analista:** functional-analyst (sesión de análisis, sobre `development` @ `84aac209`)
**Sprint asociado:** Sin asignar
**Módulo/App:** app nueva `capacitaciones` (transversal)
**Mockup:** [`docs/client/mockups/analisis-011-013.html`](../../client/mockups/analisis-011-013.html) — solapa «2 · Capacitaciones»

---

## 1. Contexto y motivación

El sistema crece en módulos (Becas, Dispositivos, Emergencia, Notificaciones) y cada usuario nuevo o cada cambio importante necesita explicación. Hoy esa explicación vive afuera: el video de capacitación de Becas (2 h 12 min, entregado en noviembre) circula como archivo suelto, y los instructivos se mandan por WhatsApp o correo. No hay forma de saber quién vio qué, ni de darle a un usuario nuevo un camino ordenado.

El pedido es un módulo de **capacitaciones internas** dentro del backoffice: un operador arma una capacitación sobre un módulo (empezando por Becas), la divide en **pasos** que pueden ser videos o material de lectura, y la asigna; cada usuario ve **sus capacitaciones**, las recorre paso a paso y el sistema registra su avance. El relevamiento del código confirmó que no hay nada parecido (ni modelos de ayuda, ni de progreso, ni soporte de video: los adjuntos tienen tope de 5 MB y nginx de 100 MB).

---

## 2. Actores involucrados

| Actor | Rol en el sistema | Qué puede hacer en esta funcionalidad |
|---|---|---|
| Autor de capacitaciones | Rol con `capacitaciones.gestionar` | Crear, editar, ordenar pasos, publicar, archivar y asignar capacitaciones |
| Supervisor | Rol con `capacitaciones.ver_avance` | Ver el avance por persona y por capacitación, exportar |
| Usuario del backoffice | Cualquier usuario con sesión | Ver «Mis capacitaciones», recorrerlas, marcar pasos como completados |
| Superadmin | Backoffice | Todo |

---

## 3. Descripción funcional

### Conceptos

- **Capacitación**: título, descripción, módulo del sistema al que se refiere (Becas, Dispositivos, Emergencia, General…), imagen de portada opcional, duración estimada (se calcula sola sumando los pasos y se puede corregir), si es **obligatoria**, y a quién va dirigida.
- **Paso**: unidad ordenada de la capacitación. Tipos:
  - **Video**: archivo MP4 subido al sistema (o enlace a video externo, ver pregunta 1), con texto de acompañamiento opcional.
  - **Lectura**: texto con formato básico (títulos, negrita, listas, enlaces, imágenes) escrito en el editor del sistema.
  - **Documento**: un PDF descargable/visible (manual, instructivo) con una nota.
- **Destinatarios**: por **rol** (ej. «Territorial de Becas»), por **programa** (todos los que tengan algún rol en Becas) o **usuarios puntuales**. Una capacitación sin destinatarios queda visible para todos como «disponible» pero no asignada.
- **Avance**: por usuario y paso: no iniciado / visto / completado, con fecha. La capacitación está completa cuando todos sus pasos lo están.

### Flujo principal — autor

1. Entra a **Capacitaciones › Administrar** (listado con estado, módulo, pasos, asignados y % completado).
2. «Nueva capacitación»: completa datos generales y guarda en **Borrador**.
3. En el detalle agrega pasos con «+ Video», «+ Lectura», «+ Documento». Los ordena arrastrando (con alternativa de teclado).
4. En la solapa **Destinatarios** elige roles, programas o usuarios.
5. «Vista previa» la muestra como la verá el usuario.
6. «Publicar»: pasa a **Publicada**; los destinatarios la ven en «Mis capacitaciones» y, si es obligatoria, un aviso en el inicio.

### Flujo principal — usuario

1. En el sidebar, **Mis capacitaciones** con un contador de pendientes.
2. Ve tres grupos: **Para hacer** (asignadas, sin terminar; las obligatorias primero), **Completadas** y **Disponibles** (publicadas para todos, no asignadas).
3. Abre una capacitación: a la izquierda el índice de pasos con su estado; a la derecha el paso actual (reproductor de video, texto o PDF).
4. Un video se marca **visto** al llegar al 90 % de reproducción; cualquier paso se puede marcar **completado** con el botón «Marcar como completado y seguir».
5. Al completar el último paso: «¡Terminaste la capacitación!» y queda en Completadas con fecha.

### Flujos alternativos

**Editar una capacitación publicada**
- Condición: se agrega o cambia un paso de una capacitación que ya hicieron algunos usuarios.
- Comportamiento: los pasos nuevos quedan pendientes para todos; quien ya había completado vuelve a «En curso» con el aviso «Se agregó contenido nuevo». Cambiar el texto de un paso no reinicia el avance.

**Archivar**
- Condición: la capacitación quedó vieja.
- Comportamiento: deja de mostrarse en Para hacer y Disponibles; el historial de avance se conserva y sigue en Completadas de quien la terminó.

**Usuario que pierde el rol**
- Comportamiento: la capacitación deja de estar asignada (pasa a Disponibles si es para todos); su avance se conserva.

**Video que no carga**
- Comportamiento: mensaje «No pudimos cargar el video» con enlace de descarga directa; el paso se puede marcar completado igual.

---

## 4. Requerimientos

### Requerimientos funcionales

| ID | Requerimiento | Prioridad | Notas |
|---|---|---|---|
| RF-012-01 | ABM de capacitaciones con estados Borrador / Publicada / Archivada | Alta | |
| RF-012-02 | Pasos de tipo Video, Lectura y Documento, ordenables | Alta | |
| RF-012-03 | Subida de video MP4 (H.264) hasta 500 MB con barra de progreso | Alta | Ver §6.4 |
| RF-012-04 | Editor de lectura con formato básico y vista previa; el HTML se sanea en el servidor | Alta | `nh3`, ya en requirements |
| RF-012-05 | Destinatarios por rol, por programa y por usuario | Alta | |
| RF-012-06 | «Mis capacitaciones» con Para hacer / Completadas / Disponibles y contador en el sidebar | Alta | |
| RF-012-07 | Vista de cursado: índice de pasos con estado, reproductor, «Marcar como completado y seguir» | Alta | |
| RF-012-08 | Registro de avance por usuario y paso, con video visto al 90 % | Alta | |
| RF-012-09 | Avance por capacitación (quién la completó, quién no, % por persona) y exportación CSV | Media | |
| RF-012-10 | Aviso en el Inicio cuando hay capacitaciones obligatorias pendientes | Media | Panel del home, con la regla de capacidad del home |
| RF-012-11 | Vista previa del autor sin registrar avance | Media | |
| RF-012-12 | Duplicar capacitación | Baja | |

### Requerimientos no funcionales

| ID | Requerimiento | Categoría |
|---|---|---|
| RNF-012-01 | Los videos se sirven detrás de login por `media_protegida` (una regla más en `REGLAS`), con soporte de `Range` (avance/retroceso sin descargar todo) cuando está prendido `MEDIA_X_ACCEL`: Django solo autoriza y el servidor de adelante entrega los bytes | Performance / Seguridad |
| RNF-012-02 | Solo puede ver un video o PDF quien tenga la capacitación asignada, disponible o sea autor | Seguridad |
| RNF-012-03 | El HTML de lectura pasa por `nh3` con lista blanca (p, h2, h3, strong, em, ul, ol, li, a[href], img[src de la propia capacitación]) | Seguridad |
| RNF-012-04 | Reproductor accesible: controles nativos, subtítulos `.vtt` opcionales, el estado de cada paso también en texto | Accesibilidad |
| RNF-012-05 | El volumen de `media/` en PRD tiene que contemplar ~20 GB para videos; se valida con ECOM antes de producción | Infraestructura |
| RNF-012-06 | La subida grande no pasa por memoria de Django (`FILE_UPLOAD_MAX_MEMORY_SIZE` ya la manda a disco) | Performance |

---

## 5. Reglas de negocio

| ID | Regla | Consecuencia si no se cumple |
|---|---|---|
| RN-012-01 | Una capacitación solo se publica con al menos un paso | Botón Publicar deshabilitado con motivo |
| RN-012-02 | El video es MP4 con firma válida y hasta 500 MB; el PDF hasta 20 MB | Rechazo con mensaje |
| RN-012-03 | Una capacitación está completa cuando todos sus pasos actuales están completados | — |
| RN-012-04 | Agregar un paso a una publicada reabre la capacitación para quien la había completado | — |
| RN-012-05 | El avance nunca se borra (ni al archivar ni al perder el rol) | — |
| RN-012-06 | El autor ve todas; el usuario solo publicadas que le correspondan | 404 |
| RN-012-07 | Borrar un paso con avance registrado: baja lógica | — |

---

## 6. Modelo de datos y técnica

### 6.1 App nueva `capacitaciones`

`programas/models/__init__.py` ya pasa las 6.000 líneas y el módulo es transversal: va en una app nueva (`INSTALLED_APPS` después de `mapa`), con `services/` y `selectors/` por feature como el resto.

| Modelo | Campos clave |
|---|---|
| `Capacitacion` (TimeStamped) | `titulo`, `descripcion`, `modulo` (choices: BECAS, DISPOSITIVOS, EMERGENCIA, NOTIFICACIONES, GENERAL), `portada` (ImageField), `duracion_min`, `obligatoria`, `estado`, `publicada_en`, `creada_por` |
| `PasoCapacitacion` (TimeStamped) | `capacitacion` FK, `orden`, `tipo` (VIDEO/LECTURA/DOCUMENTO), `titulo`, `cuerpo_html` (saneado), `video` (FileField), `subtitulos` (FileField .vtt), `documento` (FileField), `duracion_min`, `eliminado` |
| `DestinatarioCapacitacion` | `capacitacion` FK + uno de: `rol` (FK Group), `programa` (FK Programa), `usuario` (FK User) — `CheckConstraint` de exactamente uno |
| `AvancePaso` | `usuario` FK, `paso` FK, `estado` (VISTO/COMPLETADO), `visto_en`, `completado_en`; `UniqueConstraint(usuario, paso)` |

«Mis capacitaciones» se resuelve en un selector: capacitaciones publicadas cuyo destinatario coincide con el usuario, con alguno de sus `groups`, o con el `RolMeta.programa` de alguno de sus roles (la relación usuario→programa es indirecta, por roles). Los destinatarios se resuelven con `Exists` (o unión de ids), no con `JOIN` + `distinct()`, para que cada capacitación aparezca una sola vez.

El contador del sidebar entra en `core/context_processors.py` `sidebar_badges` (no en un context processor nuevo), con caché por usuario que se invalida al publicar o archivar una capacitación y al registrar avance.

### 6.2 Permisos

Capacidades nuevas en `core/rbac.py`, alcance global: `capacitaciones.gestionar`, `capacitaciones.ver_avance`. «Mis capacitaciones» no pide capacidad (todo usuario con sesión). Grupo propio en el sidebar (`templates/includes/sidebar/opciones.html`), **no** dentro de «Programas», que es de Becas.

### 6.3 Editor de lectura

No hay editor enriquecido en el proyecto. Propuesta: barra mínima propia (negrita, itálica, título, lista, enlace, imagen) sobre un `contenteditable`, que envía HTML y el servidor lo sanea con `nh3` (ya usado en `notificaciones/services/html.py`). Alternativa más simple: Markdown con vista previa (suma la librería `markdown`). Es novedad de diseño: necesita ficha.

### 6.4 Video

- Subida: `FileField` con `upload_to` en `core/rutas_media.py`, validador nuevo `validar_video` (extensión .mp4, firma `ftyp`, ≤ 500 MB). Subida con barra de progreso (XHR) para que el autor no crea que se colgó.
- nginx: `client_max_body_size` pasa de 100 M a 520 M **solo** en la ruta de subida de capacitaciones.
- Servido: **sin vista ni `location` propios**. Videos y PDF salen por `core/views/media.py` `media_protegida`, con una regla nueva en `REGLAS` para los FileField de capacitaciones (lo exige `test_media_protegida.py`). Con `MEDIA_X_ACCEL=True` la respuesta es `X-Accel-Redirect: /protected-media/<ruta>` y el servidor de adelante resuelve `Range` y sendfile; ese bloque hoy fuerza `attachment`, así que para el video en línea hay que permitir `inline` para el prefijo de capacitaciones.
- **Dependencia bloqueante:** en ECOM (testing y PRD) `MEDIA_X_ACCEL` está apagado porque falta el `location internal` en el ingress (D-09/H-05). Apagado, Django entrega el archivo con `FileResponse(..., as_attachment=True)`, sin `Range`: cada salto del video vuelve a bajar el archivo entero y ocupa un worker. Prenderlo sin el `location` da 200 con 0 bytes (`core.W004`). Hasta que ECOM cierre D-09/H-05, el video va como **enlace externo** (alternativa de §13) y los PDF por `media_protegida` sin `Range`.
- Sin transcodificación en v1: se pide MP4 H.264 (lo que exporta cualquier grabador). Se documenta en la pantalla de subida.

### 6.5 Avance

`POST capacitaciones/<id>/pasos/<id>/avance/` con `{estado}`; el reproductor envía «visto» al pasar el 90 % (`timeupdate`) una sola vez. Idempotente, y **el estado solo avanza** (VISTO < COMPLETADO): el servicio ignora una transición hacia atrás y no pisa `completado_en`, así volver a ver un paso completado no reabre la capacitación (RN-012-05).

---

## 7. Pantallas

| Pantalla | Arquetipo | Golden | Novedad de diseño |
|---|---|---|---|
| Administrar capacitaciones | Listado | `becas/revision/personas_list.html` | Ninguna (badge de estado, `_contador_avance` en columna) |
| Detalle de capacitación (Pasos / Destinatarios / Avance) | Detalle con solapas | `becas/cupo/segmento_detail.html` | Lista de pasos ordenable reusa SortableJS (condicionado) |
| Alta/edición de paso | Formulario | `becas/config/segmento_form.html` | **Editor de lectura** y **subida con progreso**: piezas nuevas con ficha |
| Mis capacitaciones | Listado | ídem | **Tarjeta de capacitación** (portada, módulo, duración, `_contador_avance`): pieza nueva; alternativa sin novedad = tabla |
| Cursado de capacitación | Pendiente · sin molde | — | **Arquetipo nuevo «Cursado»** (índice + contenido): se frena y se define con diseño antes de implementar |

---

## 8. Casos límite y excepciones

| Caso | Comportamiento esperado |
|---|---|
| Se corta la conexión durante la subida de un video de 400 MB | Error claro y reintento; no queda archivo huérfano (`archivos_atomicos`) |
| Video en formato .mov o .avi | Rechazo: «Subí el video en MP4. Desde el grabador: Exportar › MP4 (H.264)» |
| Un usuario con 3 roles recibe la misma capacitación por 2 caminos | Aparece una sola vez |
| Se borra el último paso de una publicada | No se permite (RN-012-01) |
| El usuario adelanta el video al final | Cuenta como visto (90 % del tiempo de reproducción alcanzado); se acepta: el objetivo es orientar, no examinar |
| Capacitación sin destinatarios | Disponible para todos, no asignada |

---

## 9. Dependencias

- nginx y volumen de `media/` en DEV, QA (ECOM) y PRD: hay que coordinar con ECOM el tamaño de subida y el espacio.
- **ECOM: `location internal` para `/protected-media/` en el ingress (D-09/H-05).** Sin eso no hay `Range` y los videos subidos no son viables: bloquea C-05 en modo «subido».
- Fichas nuevas: Cursado, Tarjeta de capacitación, Editor de lectura, Subida con progreso.
- Material inicial: el video de Becas existente (2 h 12 min) conviene partirlo en pasos de 5–15 min.

---

## 10. Fuera de alcance

- Evaluaciones o cuestionarios con nota y certificado (posible v2).
- Capacitaciones para ciudadanos o para la app móvil.
- Transcodificación automática, streaming adaptativo (HLS) o CDN.
- Comentarios o preguntas en cada paso.
- Recordatorios por correo (se puede sumar con el canal de Notificaciones en v2).

---

## 11. Preguntas abiertas (con propuesta por defecto)

| # | Pregunta | Propuesta | Responsable | Estado |
|---|---|---|---|---|
| 1 | ¿Videos subidos al sistema o enlaces a YouTube/Vimeo no listados? | Subidos (los datos y el acceso quedan en el sistema). El enlace externo suma CSP y depende de una cuenta de terceros | PM / ECOM | Abierta |
| 2 | ¿Cuánto espacio da ECOM para videos en PRD? | 20 GB iniciales | ECOM | Abierta |
| 3 | ¿Hace falta evaluación al final? | No en v1 | PM | Abierta |
| 4 | ¿Quién es autor? ¿Un rol nuevo «Capacitador»? | Capacidad `capacitaciones.gestionar` en un rol nuevo de Backoffice | PM | Abierta |
| 5 | ¿Las obligatorias bloquean el uso del sistema? | No, solo aviso en el Inicio | PM | Abierta |
| 6 | ¿Editor visual o Markdown? | Editor visual mínimo | PM / Diseño | Abierta |

---

## 12. Criterios de aceptación

- [ ] Dado un autor, cuando crea una capacitación con 1 video, 1 lectura y 1 PDF y la publica para el rol «Territorial de Becas», entonces un usuario con ese rol la ve en Para hacer y uno sin el rol no la ve.
- [ ] Dado un usuario, cuando reproduce el 90 % del video, entonces el paso queda «Visto» sin hacer nada más.
- [ ] Dado un usuario que completó los 3 pasos, cuando vuelve a «Mis capacitaciones», entonces la ve en Completadas con la fecha.
- [ ] Dado un usuario sin la capacitación asignada ni disponible, cuando pide la URL del video, entonces recibe 404.
- [ ] Dado un texto de lectura con `<script>`, cuando se guarda, entonces el script no llega a la página.
- [ ] Dado un supervisor, cuando abre la solapa Avance, entonces ve cada destinatario con «N de N pasos» y puede exportar CSV.

---

## 13. Estimación

| Ref | Tarea | Horas |
|---|---|---:|
| C-01 | App, modelos, migraciones, constraints, capacidades, grupo del sidebar | 9 |
| C-02 | Administrar: listado, alta/edición, publicar, archivar, duplicar | 10 |
| C-03 | Pasos: alta/edición por tipo, orden con SortableJS + teclado | 10 |
| C-04 | Editor de lectura (pieza + ficha + saneo `nh3`) | 9 |
| C-05 | Video: validador, subida con progreso, regla en `media_protegida` (reusa `MEDIA_X_ACCEL`), `inline` para el prefijo, servido con `Range` | 14 |
| C-06 | Destinatarios (rol, programa, usuario) y selector «Mis capacitaciones» | 8 |
| C-07 | Mis capacitaciones (tarjeta nueva + 3 grupos + contador del sidebar) | 8 |
| C-08 | Cursado (arquetipo nuevo: índice, reproductor, avance al 90 %, completar y seguir) | 14 |
| C-09 | Avance por capacitación + CSV + panel del Inicio | 8 |
| C-10 | Tests (alcance con mutación, saneo, acceso a archivos) | 9 |
| | **Desarrollo** | **99** |
| | Diseño UX/UI (arquetipo Cursado + 3 piezas con fichas) | 18 |
| | Pruebas funcionales y QA | 30 |
| | Despliegue (nginx y volumen en DEV/QA/PRD con ECOM) | 5 |
| | Capacitación (cargar la primera capacitación de Becas con el equipo) | 4 |
| | **Total** | **156** |

Riesgo principal: infraestructura de ECOM (tamaño de subida, espacio y el `location internal` de D-09/H-05). Si no se habilita, la alternativa de enlaces externos baja C-05 a 4 h y suma 2 h de CSP.

---

## 14. Historial de cambios del análisis

| Fecha | Cambio | Motivo |
|---|---|---|
| 28/11/2026 | Estimación revisada: más horas de desarrollo, diseño y QA | Pedido del PM: la primera versión quedaba corta |
| 30/11/2026 | Video servido por `media_protegida` + `MEDIA_X_ACCEL` (sin vista ni `location` propios), dependencia D-09/H-05 de ECOM, el avance solo avanza, contador en `sidebar_badges` con caché | Auditoría del PR #1426 |
| 2026-11-28 | Versión inicial | Propuesta 2 del PM |
