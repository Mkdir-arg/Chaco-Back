# Análisis funcional 011 — Apariencia configurable del link público de inscripción

**Estado:** En análisis
**Fecha de análisis:** 2026-11-28
**Analista:** functional-analyst (sesión de análisis, sobre `development` @ `84aac209`)
**Sprint asociado:** Sin asignar
**Módulo/App:** `programas` (Becas), `portal` (inscripción pública)
**Mockup:** [`docs/client/mockups/analisis-011-013.html`](../../client/mockups/analisis-011-013.html) — solapa «1 · Apariencia del link»

---

## 1. Contexto y motivación

Hoy Becas genera un link público de inscripción por cada relevamiento de tipo `PUBLICO` (`Relevamiento.token_publico`, URL `/portal/inscripcion/<token>/`). La estructura de esas pantallas es buena y no se discute, pero todo lo que la persona ve está fijo en el código: el panel de marca usa el gradiente global `--gradient-brand` (violeta → rosa), el pie usa `--bg-navy`, el logo es `static/custom/chaco/mini-logo.png`, y los textos («Programa +Más Futuro, Incentivo al Mérito», «Preinscripción alumnos del último año», la casilla de contacto y el WhatsApp) están escritos a mano en `portal/templates/portal/inscripcion/base_inscripcion.html` (líneas 159–175 y 194) y repetidos en `no_disponible.html` y en el correo de comprobante.

La consecuencia es que cada convocatoria nueva con otra identidad (otro programa, otra campaña, otro público) obliga a pedir un cambio de código, un PR y un deploy, y que todos los links abiertos al mismo tiempo se ven iguales aunque sean de convocatorias distintas. El pedido es darle al backoffice un módulo para **parametrizar la apariencia** del link —colores, textos y logos/imágenes— sin tocar la estructura de la página ni las preguntas del formulario, que ya se diseñan aparte con el constructor de formularios.

---

## 2. Actores involucrados

| Actor | Rol en el sistema | Qué puede hacer en esta funcionalidad |
|---|---|---|
| Administrador del programa | Rol de programa con la capacidad nueva `becas.apariencia.gestionar` | Crear, editar, duplicar y archivar apariencias; ver la vista previa; elegir la apariencia predeterminada del programa |
| Operador de convocatorias | Rol con `becas.relevamiento.crear` + `becas.relevamiento.publico` | Elegir una apariencia ya creada al crear o editar un relevamiento público (no la puede editar) |
| Persona que se inscribe | Ciudadano sin sesión | Ve el link con la apariencia elegida |
| Superadmin | Backoffice | Todo lo anterior en cualquier programa |

---

## 3. Descripción funcional

### Concepto

Se agrega una entidad **Apariencia** (en pantalla: «Apariencia del link público»), que pertenece a un programa y se puede reutilizar en muchos links. Cada relevamiento público apunta a una apariencia; si no apunta a ninguna, usa la **predeterminada del programa**, y si el programa no tiene, la **apariencia DATAÑACH** del sistema (la de hoy, que no se puede borrar). Así, nada de lo que hoy funciona cambia el día del deploy.

Lo que se parametriza, agrupado como en el mockup:

| Grupo | Campo | Hoy | Regla |
|---|---|---|---|
| Marca | Logo principal | `mini-logo.png` | PNG, JPG o WebP, hasta 1 MB, se muestra dentro de la caja blanca del panel |
| Marca | Logo secundario (opcional) | — | Ej.: logo del ministerio en el pie |
| Marca | Nombre de marca | «DATAÑACH» | Hasta 40 caracteres |
| Marca | Bajada de marca | «Portal Ciudadano · Gobierno del Chaco» | Hasta 80 |
| Colores | Color principal | `#5059bc` | Hexadecimal; se valida contraste con texto blanco (WCAG AA ≥ 4,5:1) |
| Colores | Color secundario del degradé | `#f98dff` | Si se deja vacío, el panel va de color sólido |
| Colores | Color del pie | `#252f40` | Contraste AA con texto blanco |
| Colores | Imagen de fondo del panel (opcional) | — | Se dibuja con una capa del color principal encima para mantener el contraste |
| Textos | Etiqueta (sobre el título) | «Programa +Más Futuro, Incentivo al Mérito» | Hasta 80 |
| Textos | Título | «Preinscripción alumnos del último año» | Hasta 90 |
| Textos | Bajada | «Completá la inscripción en tres pasos…» | Hasta 200 |
| Textos | Mensaje de inscripción enviada | «Tu formulario fue recibido y va a ser revisado…» | Hasta 300 |
| Textos | Mensaje de link no disponible | Texto genérico actual | Hasta 300 |
| Contacto | Correo de consultas | `consultasincentivojunvetud@gmail.com` | Correo válido |
| Contacto | WhatsApp | `3625153720` | Solo dígitos, 10 a 13 |
| Contacto | Aclaración del pie | «Solo en caso de problemas técnicos.» | Hasta 80 |

Lo que **no** se parametriza: la estructura (panel a la izquierda, stepper de 3 pasos, columna de contenido), la tipografía Manrope, los colores de botones y campos del formulario (siguen el sistema de diseño), el aviso de la Ley 25.326 y las preguntas.

### Flujo principal — crear una apariencia

1. El administrador entra a **Programas › Configuración › Apariencias del link** (listado).
2. Toca «Nueva apariencia». Se abre el editor: formulario a la izquierda y **vista previa en vivo** a la derecha, con conmutador Escritorio / Celular y selector de pantalla (Paso 1, Paso 2, Inscripción enviada, No disponible).
3. Completa nombre interno, sube logos, elige colores y escribe textos. La vista previa se actualiza al instante. Si un color no alcanza el contraste mínimo, el campo muestra el aviso «El texto blanco no se lee bien sobre este color (3,1:1; mínimo 4,5:1)» y no deja guardar.
4. Guarda. La apariencia queda **Activa** y disponible para elegir.

### Flujo principal — usarla en un link

1. Al crear o editar un relevamiento público (modal actual de `convocatoria_detail.html` / `relevamiento_form.html`), aparece el selector «Apariencia del link» con las apariencias activas del programa y una miniatura.
2. El detalle del relevamiento muestra la apariencia elegida junto al botón «Copiar link», con un enlace «Ver cómo se ve».
3. La persona que abre el link ve las 6 pantallas (paso 1, paso 2, confirmación, no disponible, ya inscripto, demasiados intentos) y el correo de comprobante con esa apariencia.

### Flujos alternativos

**Editar una apariencia que ya usan links abiertos**
- Condición: la apariencia está asignada a uno o más relevamientos públicos en curso.
- Comportamiento: antes de guardar se avisa «Esta apariencia la usan 3 links abiertos. Los cambios se ven al instante.» con la lista. Se guarda igual (no hay versiones; ver pregunta 2).

**Duplicar**
- Condición: se quiere una variante (otra campaña con el mismo logo).
- Comportamiento: «Duplicar» crea una copia «(copia)» en estado Activa.

**Archivar**
- Condición: la apariencia ya no se usa.
- Comportamiento: deja de ofrecerse en el selector. Los links que la tenían la siguen mostrando hasta que se les cambie. No se borra (los formularios enviados la referencian en el comprobante).

**Predeterminada del programa**
- Condición: se marca una apariencia como predeterminada.
- Comportamiento: los relevamientos públicos sin apariencia propia la usan. Solo una por programa.

---

## 4. Requerimientos

### Requerimientos funcionales

| ID | Requerimiento | Prioridad | Notas |
|---|---|---|---|
| RF-011-01 | Listado de apariencias del programa con nombre, miniatura de colores, links que la usan, estado y acciones (editar, duplicar, archivar, marcar predeterminada) | Alta | Arquetipo Listado |
| RF-011-02 | Editor con los campos de la tabla de §3 y vista previa en vivo de 4 pantallas en escritorio y celular | Alta | Ver §8, novedades de diseño |
| RF-011-03 | Validación de contraste AA de los 3 colores contra texto blanco, en el navegador y en el servidor | Alta | El servidor es el que decide |
| RF-011-04 | Subida de logos e imagen de fondo con validación de tipo real (firma), tamaño y dimensiones | Alta | Reusa `validar_foto` con tope propio de 1 MB |
| RF-011-05 | Selector de apariencia en el alta y edición de relevamiento público | Alta | Solo apariencias activas del mismo programa |
| RF-011-06 | Las 6 pantallas del link y el correo de comprobante toman colores, textos, logos y contacto de la apariencia efectiva | Alta | Fallback: relevamiento → programa → DATAÑACH |
| RF-011-07 | Apariencia DATAÑACH del sistema creada por migración con los valores actuales, no editable ni archivable | Alta | Garantiza cero cambio visual en el deploy |
| RF-011-08 | Aviso de impacto al editar una apariencia en uso por links abiertos | Media | |
| RF-011-09 | Duplicar y archivar | Media | |
| RF-011-10 | Enlace «Ver cómo se ve» desde el detalle del relevamiento, que abre la vista previa sin inscribir | Media | |

### Requerimientos no funcionales

| ID | Requerimiento | Categoría |
|---|---|---|
| RNF-011-01 | Los logos e imágenes de una apariencia asignada a un link se sirven **sin sesión** (hoy `/media/` exige login) por una vista propia que solo entrega archivos de apariencias activas o en uso | Seguridad |
| RNF-011-02 | No se aceptan SVG ni HTML; los textos se escapan siempre (sin HTML enriquecido) | Seguridad |
| RNF-011-03 | Los colores llegan a la página como custom properties CSS validadas por regex `^#[0-9a-fA-F]{6}$`; nunca se interpola texto libre dentro de CSS | Seguridad |
| RNF-011-04 | La apariencia efectiva se resuelve con una consulta (select_related) y se cachea por relevamiento 5 minutos; el link público no suma consultas por pantalla | Performance |
| RNF-011-05 | Solo roles con `becas.apariencia.gestionar` en el programa editan; el resto solo elige | Seguridad |

---

## 5. Reglas de negocio

| ID | Regla | Consecuencia si no se cumple |
|---|---|---|
| RN-011-01 | Una apariencia pertenece a un solo programa y solo se asigna a relevamientos públicos de ese programa | El form rechaza la elección |
| RN-011-02 | Cada color debe tener contraste ≥ 4,5:1 con blanco | No se guarda; error en el campo |
| RN-011-03 | Hay como máximo una apariencia predeterminada por programa | Al marcar una, la anterior deja de serlo (en la misma transacción) |
| RN-011-04 | La apariencia DATAÑACH del sistema no se edita ni se archiva | Acciones deshabilitadas con motivo |
| RN-011-05 | Una apariencia archivada no se ofrece, pero los links que ya la tienen la siguen usando | — |
| RN-011-06 | Los campos vacíos opcionales heredan de DATAÑACH (ej.: sin WhatsApp, el pie muestra solo el correo) | — |
| RN-011-07 | El nombre interno es único por programa | Error de validación |

---

## 6. Modelo de datos y técnica

### 6.1 `AparienciaLinkPublico` (tabla nueva en `programas`, hereda `TimeStamped`)

| Campo | Tipo | Notas |
|---|---|---|
| `programa` | FK `Programa`, null | null solo para la del sistema |
| `nombre` | Char 80 | único por programa (`UniqueConstraint` sin condición; ver memoria de MariaDB) |
| `es_sistema` | Bool | `True` solo en DATAÑACH |
| `es_predeterminada` | Bool | unicidad por programa resuelta en el servicio con `select_for_update()` (no hay `UniqueConstraint` condicional en MariaDB) |
| `estado` | Char: `ACTIVA` / `ARCHIVADA` | |
| `logo`, `logo_secundario`, `imagen_fondo` | ImageField, opcionales | `upload_to` nuevo en `core/rutas_media.py` (`apariencias/<uuid>/`), validador `validar_logo_apariencia` (firma + 1 MB + máx. 2000 px) |
| `color_principal`, `color_secundario`, `color_pie` | Char 7 | `RegexValidator` + validador de contraste |
| `marca_nombre`, `marca_bajada`, `etiqueta`, `titulo`, `bajada` | Char | longitudes de §3 |
| `texto_confirmacion`, `texto_no_disponible` | Text 300 | |
| `contacto_email`, `contacto_whatsapp`, `contacto_aclaracion` | Char | |
| `clave_publica` | UUID, único | nombre de los archivos públicos, no expone el pk. Migración a `char(36)` (patrón de `programas.0073`) y búsqueda con `q_uuid_en_texto`, por MariaDB |

`Relevamiento` suma `apariencia = FK(AparienciaLinkPublico, null, on_delete=PROTECT)`. Migración de datos: crea DATAÑACH con los valores actuales y copia `mini-logo.png` como logo.

### 6.2 Servicios y selectores

- `programas/selectors/apariencia.py`: `apariencia_efectiva(relevamiento)` (fallback de RN-011-06, cacheado), `apariencias_del_programa(programa, solo_activas)`.
- `programas/services/apariencia.py`: `crear`, `editar` (devuelve links afectados), `duplicar`, `archivar`, `marcar_predeterminada`, `contraste(hex) -> float` (fórmula WCAG de luminancia relativa). `editar`, `archivar` y `marcar_predeterminada` borran la caché de `apariencia_efectiva` de los relevamientos afectados, para que «los cambios se ven al instante» sea cierto.
- `portal/views/inscripcion.py`: las 6 vistas agregan `apariencia` al contexto (un context helper único).

### 6.3 Pantallas públicas

`base_inscripcion.html` deja de tener textos fijos: el bloque `panel_titulo`, la marca y el pie leen `apariencia.*`. Los colores entran como custom properties en el `<aside>`: `style="--di-color-1: {{ apariencia.color_principal }}; --di-color-2: …"` (permitido por `[R:INLINESTYLE]`: solo custom properties con valores `{{ }}`), y el CSS del shell cambia `var(--gradient-brand)` por `linear-gradient(45deg, var(--di-color-1), var(--di-color-2))`. El correo `email/confirmacion_body.html` toma los mismos valores (hoy `#5059bc`, `#f98dff`, `#252f40` fijos).

### 6.4 Archivos públicos

Vista nueva `portal:apariencia_archivo` (`/portal/apariencia/<clave_publica>/<logo|logo2|fondo>/`), sin login, que busca con `q_uuid_en_texto("clave_publica", ...)` como el token del link público, que entrega el archivo solo si la apariencia es del sistema, está activa o está asignada a un relevamiento público; cabeceras `Cache-Control: public, max-age=3600` y `X-Content-Type-Options: nosniff`. Además hay que sumar la regla del nuevo `ImageField` en `media_protegida` (el test `core/tests/test_media_protegida.py` exige regla para todo FileField) para que el backoffice también lo vea.

### 6.5 Permisos

Capacidad nueva `becas.apariencia.gestionar` (alcance programa) en `core/rbac.py`. Revisar si entra en `CAPS_ADMIN_PROGRAMA` y sus 4 lugares (memoria «Alcance de admin de programa»): propuesta **no**, es una capacidad de configuración, no de administración de usuarios.

---

## 7. Pantallas (backoffice)

| Pantalla | Arquetipo | Golden | Novedad de diseño |
|---|---|---|---|
| Listado de apariencias | Listado | `becas/revision/personas_list.html` | Miniatura de paleta en la fila (3 círculos de color con `style="--c: …"`) |
| Editor con vista previa | Formulario con asistencia lateral | `dispositivos/legajo/form.html` | **Pieza nueva** «Vista previa de link público» (iframe `srcdoc` o render server-side del shell con `?vista_previa=1`) y **campo color** (input `type=color` + hex + chip de contraste). Necesitan ficha antes de implementar |
| Selector en el relevamiento | Modal (existente) | — | Ninguna: es un `select` más |

---

## 8. Casos límite y excepciones

| Caso | Comportamiento esperado |
|---|---|
| Se sube un logo muy ancho (ej. 1200×200) | Se muestra con `object-fit: contain` dentro de la caja; la vista previa lo deja ver antes de guardar |
| Se sube un SVG o un PDF renombrado a .png | Rechazado por firma: «El archivo no es una imagen PNG, JPG o WebP» |
| Se archiva la predeterminada | Pide elegir otra o deja al programa sin predeterminada (cae a DATAÑACH) |
| Un link abierto apunta a una apariencia archivada | Sigue funcionando con esa apariencia |
| Se borra el programa (baja lógica) | Las apariencias quedan; los links ya estaban cerrados |
| Correo de comprobante en clientes que no cargan imágenes | El nombre de marca va como texto alternativo del logo |
| Título muy largo en celular | Corta en 2 líneas; el límite de 90 caracteres lo acota |

---

## 9. Dependencias

- Relevamiento público y su link (existente).
- Constructor de formularios: no se toca.
- Ficha nueva de la pieza «Vista previa de link público» y del campo color en `.claude/design/` antes de construir.

---

## 10. Fuera de alcance

- Cambiar la estructura de la página, el orden de los pasos o la tipografía.
- Personalizar botones, campos o colores del formulario (paso 2).
- Dominio propio por convocatoria (ej. `becas.chaco.gob.ar`).
- Versionado o programación de cambios de una apariencia («que cambie el lunes»).
- Apariencia del portal ciudadano general (`portal/base.html`), que está sin uso.

---

## 11. Preguntas abiertas (con propuesta por defecto)

| # | Pregunta | Propuesta | Responsable | Estado |
|---|---|---|---|---|
| 1 | ¿La apariencia se asigna al relevamiento (link) o a la convocatoria? | Al relevamiento: es lo que tiene token y es lo que se comparte | PM | Abierta |
| 2 | ¿Hace falta historial de cambios de una apariencia? | No en v1; queda `modificado` y quién | PM | Abierta |
| 3 | ¿Quién gestiona: solo el admin del programa o también el operador de convocatorias? | Solo quien tenga `becas.apariencia.gestionar` | PM | Abierta |
| 4 | ¿El correo de comprobante usa la misma apariencia? | Sí | PM | Abierta |
| 5 | ¿Se permite imagen de fondo en el panel? | Sí, opcional, con capa de color para el contraste | PM / Diseño | Abierta |

---

## 12. Criterios de aceptación

- [ ] Dado el deploy, cuando se abre cualquier link existente, entonces se ve exactamente igual que antes (apariencia DATAÑACH).
- [ ] Dado un admin del programa, cuando crea una apariencia con color principal `#ffd400`, entonces no puede guardar y ve el aviso de contraste.
- [ ] Dado un relevamiento público con apariencia «Campaña invierno», cuando una persona abre el link sin sesión, entonces ve logo, colores, textos y contacto de esa apariencia en las 6 pantallas y en el correo.
- [ ] Dado un logo de una apariencia no asignada ni activa, cuando se pide su URL pública, entonces responde 404.
- [ ] Dado un operador sin `becas.apariencia.gestionar`, cuando entra al listado de apariencias, entonces recibe 403, pero puede elegir una apariencia en el relevamiento.
- [ ] Dada una apariencia usada por 2 links abiertos, cuando se edita, entonces se avisa del impacto con los 2 links.

---

## 13. Estimación

Con el método del equipo (lectura del código real; techo ~45–50 % del equivalente convencional).

| Ref | Tarea | Horas |
|---|---|---:|
| A-01 | Modelo, migración con DATAÑACH, FK en Relevamiento, validadores (contraste, logo) | 8 |
| A-02 | Servicios y selector con fallback y caché | 6 |
| A-03 | Listado, alta/edición, duplicar, archivar, predeterminada | 14 |
| A-04 | Pieza «Vista previa de link público» + campo color, con fichas y tests de pieza | 13 |
| A-05 | Shell público: 6 pantallas + correo leen la apariencia | 10 |
| A-06 | Vista pública de archivos + regla en `media_protegida` | 6 |
| A-07 | Selector en el relevamiento + «Ver cómo se ve» | 5 |
| A-08 | Capacidad RBAC, tests de alcance (con mutación), snapshots de Becas | 8 |
| | **Desarrollo** | **70** |
| | Diseño UX/UI (fichas, revisión visual) | 14 |
| | Pruebas funcionales y QA (casos en testing) | 24 |
| | Despliegue a QA | 2 |
| | Capacitación | 2 |
| | **Total** | **112** |

Riesgos: los snapshots de Becas congelan el shell (regenerar); el correo en clientes viejos.

---

## 14. Historial de cambios del análisis

| Fecha | Cambio | Motivo |
|---|---|---|
| 30/11/2026 | `clave_publica` con `char(36)` + `q_uuid_en_texto`; invalidación de la caché al editar | Auditoría del PR #1426 |

| 28/11/2026 | Estimación revisada: más horas de desarrollo, diseño y QA | Pedido del PM: la primera versión quedaba corta |
| 28/11/2026 | Segunda revisión de la estimación: 91 h → 112 h | Pedido del PM: sumar más margen en este análisis |
| 2026-11-28 | Versión inicial | Propuesta 1 del PM |
