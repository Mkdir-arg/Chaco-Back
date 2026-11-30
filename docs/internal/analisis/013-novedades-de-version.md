# Análisis funcional 013 — Novedades de versión

**Estado:** En análisis
**Fecha de análisis:** 2026-11-28
**Analista:** functional-analyst (sesión de análisis, sobre `development` @ `84aac209`)
**Sprint asociado:** Sin asignar
**Módulo/App:** `core` (backoffice) + API para Chaco-mobile
**Mockup:** [`docs/client/mockups/analisis-011-013.html`](../../client/mockups/analisis-011-013.html) — solapa «3 · Novedades de versión»

---

## 1. Contexto y motivación

El sistema sale a testing y a producción varias veces por semana (cada release a `main` deja un tag `release-AAAA.MM.DD-<sha>` y espeja a ECOM), pero el usuario no se entera de qué cambió: descubre las pantallas nuevas por casualidad o por un mensaje del equipo. Hoy no existe nada para comunicarlo: no hay número de versión visible (la imagen Docker no sabe qué versión corre: se construye como `:latest` sin SHA), no hay un changelog para el usuario (el registro de Cambios de `docs/internal/requerimientos/` es técnico e interno) y no hay ningún registro de «visto» por usuario. La única pista de versión en runtime es `APP_CAMPO_VERSION_MINIMA`, que la API de la app móvil devuelve en el login.

El pedido es **avisarle al usuario cuando sale una versión nueva y contarle qué trae**, en lenguaje de usuario, de forma que lo vea una vez sin que moleste, y que pueda volver a consultarlo.

---

## 2. Actores involucrados

| Actor | Rol en el sistema | Qué puede hacer en esta funcionalidad |
|---|---|---|
| Editor de novedades (PM / equipo) | Rol con `novedades.gestionar` | Crear la nota de una versión, cargar ítems, elegir a quién va, publicarla |
| Usuario del backoffice | Cualquier usuario con sesión | Ve el aviso una vez, consulta el historial |
| Usuario de la app móvil | Territorial / agente con sesión en Chaco-mobile | Ve las novedades de la app tras actualizar |

---

## 3. Descripción funcional

### Conceptos

- **Versión**: número visible (ej. `2026.12.03` o `1.3.0` para la app), título corto, fecha de publicación, plataforma (**Sistema web**, **App móvil** o ambas), estado (Borrador / Publicada) y si es **destacada** (abre el aviso al entrar) o **silenciosa** (solo suma el punto en «Novedades»).
- **Ítem de novedad**: tipo (**Nuevo**, **Mejora**, **Corrección**), módulo (Becas, Dispositivos…), título, descripción breve, imagen opcional, enlace opcional «Ir a la pantalla», y destinatarios opcionales por rol (si no tiene, lo ven todos).
- **Lectura**: registro de que el usuario vio una versión (cuándo).

### Flujo principal — publicar

1. Sale un release. En **Configuración › Novedades de versión**, el editor toca «Nueva versión».
2. (Opcional) «Traer cambios del release»: el sistema propone ítems en borrador a partir de los Cambios incluidos entre el tag anterior y el actual (título de cada Cambio); el editor los reescribe en lenguaje de usuario y borra los internos.
3. Carga o edita ítems, ordena, adjunta una captura si ayuda, marca destacada o silenciosa.
4. «Vista previa» muestra el aviso tal como lo va a ver un usuario de cada rol.
5. «Publicar». Desde ese momento, quien entre al sistema la ve.

### Flujo principal — usuario web

1. Entra al sistema. Si hay una versión destacada publicada, que tiene ítems para él y que no vio, se abre **una vez** el aviso «Novedades de la versión 2026.12.03» con los ítems agrupados por tipo.
2. Puede tocar «Ir a la pantalla» en un ítem (cierra el aviso y navega) o «Entendido».
3. En ambos casos queda registrada la lectura y el aviso no vuelve.
4. En la barra superior, el menú de perfil tiene **Novedades** con un punto si hay versiones sin leer (las silenciosas incluidas). Lleva al **historial**: todas las versiones publicadas, la última arriba, con filtros por módulo y tipo.
5. El pie del menú de perfil muestra la versión que está corriendo («Versión 2026.12.03»).

### Flujo principal — app móvil

1. El usuario actualiza la app (o el servidor publica una versión para «App móvil»).
2. Al abrir, la app pide `GET /api/core/novedades/?plataforma=APP` y, si hay sin leer, muestra una hoja inferior «Novedades» con los ítems; al cerrarla envía la lectura.
3. En el perfil de la app, «Novedades» abre el historial.

### Flujos alternativos

**Varias versiones sin leer** (el usuario no entró en 2 semanas)
- Comportamiento: un solo aviso con las versiones apiladas, la más nueva arriba, máximo 3; el resto en «Ver todas las novedades».

**Versión sin ítems para el rol del usuario**
- Comportamiento: no se le abre aviso ni se le marca punto.

**Corrección de una nota publicada**
- Comportamiento: se puede editar el texto; no vuelve a abrir el aviso a quien ya la leyó.

**Despublicar**
- Comportamiento: vuelve a Borrador y desaparece del historial; las lecturas se conservan.

---

## 4. Requerimientos

### Requerimientos funcionales

| ID | Requerimiento | Prioridad | Notas |
|---|---|---|---|
| RF-013-01 | ABM de versiones con ítems (tipo, módulo, título, descripción, imagen, enlace, roles) | Alta | |
| RF-013-02 | Aviso al entrar, una sola vez, para versiones destacadas con ítems visibles para el usuario | Alta | Arquetipo Modal |
| RF-013-03 | Registro de lectura por usuario y versión | Alta | |
| RF-013-04 | «Novedades» en el menú de perfil con indicador de no leídas y página de historial con filtros | Alta | |
| RF-013-05 | Versión en ejecución visible (menú de perfil) e informada por la API | Alta | Requiere inyectar la versión en la imagen, §6.3 |
| RF-013-06 | Vista previa por rol antes de publicar | Media | |
| RF-013-07 | «Traer cambios del release»: borrador de ítems desde los Cambios entre dos tags | Media | Ahorra redacción, no reemplaza la revisión |
| RF-013-08 | API para la app: listar novedades por plataforma y marcar leídas | Media | El trabajo en Chaco-mobile se estima aparte |
| RF-013-09 | Métrica simple: cuántos usuarios leyeron cada versión | Baja | |

### Requerimientos no funcionales

| ID | Requerimiento | Categoría |
|---|---|---|
| RNF-013-01 | La consulta de «hay novedades sin leer» se resuelve con una consulta y se cachea por usuario hasta que publique una versión nueva o lea; no suma carga a cada página | Performance |
| RNF-013-02 | El aviso cumple el arquetipo Modal: `role="dialog"`, foco atrapado, Escape, devolución del foco | Accesibilidad |
| RNF-013-03 | Los textos de ítems son texto plano (sin HTML); las imágenes pasan por `validar_foto` | Seguridad |
| RNF-013-04 | El aviso no se muestra en pantallas públicas ni en el cambio obligatorio de contraseña | Usabilidad |

---

## 5. Reglas de negocio

| ID | Regla | Consecuencia si no se cumple |
|---|---|---|
| RN-013-01 | El número de versión es único por plataforma, y `AMBAS` choca con `WEB` y con `APP` (validación en el servicio, no `UniqueConstraint` condicional, que no existe en MySQL/MariaDB) | Error de validación |
| RN-013-02 | No se publica una versión sin ítems | Botón deshabilitado con motivo |
| RN-013-03 | Un usuario ve una versión si al menos un ítem no tiene roles o coincide con alguno de sus roles | — |
| RN-013-04 | El aviso se abre solo para versiones destacadas; las silenciosas solo marcan el punto | — |
| RN-013-05 | Leer = cerrar el aviso, tocar un enlace o abrir el historial con esa versión visible | — |
| RN-013-06 | A un usuario nuevo no se le muestran versiones anteriores a su alta (arranca «al día») | Evita 20 avisos el primer día |

---

## 6. Modelo de datos y técnica

### 6.1 Modelos (en `core`, transversal)

| Modelo | Campos clave |
|---|---|
| `NotaVersion` (TimeStamped) | `numero`, `plataforma` (WEB/APP/AMBAS), `titulo`, `estado`, `destacada`, `publicada_en`, `release_tag` (opcional, ej. `release-2026.12.03-ab12cd34`); `UniqueConstraint(numero, plataforma)` |
| `ItemNovedad` | `nota` FK, `orden`, `tipo` (NUEVO/MEJORA/CORRECCION), `modulo`, `titulo` (90), `descripcion` (400), `imagen` (ImageField), `url_destino` (nombre de URL de Django validado, no URL libre), `roles` M2M Group |
| `LecturaNovedad` | `usuario` FK, `nota` FK, `leida_en`; `UniqueConstraint(usuario, nota)` |

### 6.2 Backoffice

- Context processor: el hook ya existe (`core/context_processors.py`, `sidebar_badges`, cuyo comentario dice que el próximo badge entra ahí). Suma `novedades_sin_leer` (cantidad) y `novedad_destacada` (la nota a abrir), con caché por usuario.
- `templates/includes/base.html` incluye el modal de novedades si `novedad_destacada`; al cerrar hace `POST core:novedad_leida`.
- `templates/includes/navbar.html`: ítem «Novedades» con punto en el menú de perfil, y «Versión X» al pie del menú. **No** se usa la campanita (es de alertas de legajos por WebSocket).
- Capacidad nueva `novedades.gestionar` (global) en `core/rbac.py`; el ABM va en el grupo Configuración del sidebar.

### 6.3 Versión en runtime

Hoy no hay. Propuesta mínima:
1. `publish-main.yml` ya calcula la fecha y el SHA del tag; escribe `VERSION` (`2026.12.03+ab12cd34`) en la raíz del árbol que se publica en `main`.
2. `.gitlab-ci.yml` de ECOM pasa `--build-arg APP_VERSION=$(cat VERSION)`; el `Dockerfile` lo deja en `ENV APP_VERSION`.
3. `settings.APP_VERSION = env("APP_VERSION", default="dev")`; se muestra en el menú y se devuelve en `api/users/me/` y en el login de la app (junto a `version_minima`).

Riesgo: tocar el pipeline de ECOM (`.gitlab-ci.yml`) requiere coordinar con ellos; si no se puede, el `VERSION` escrito en el árbol alcanza leyéndolo desde disco al arrancar.

### 6.4 Borrador desde Cambios

Comando `manage.py borrador_novedades --desde <tag> --hasta <tag>` (o botón en el ABM que lo invoca) que lee los títulos de los Cambios (`docs/internal/requerimientos/N.md`) mergeados entre los dos tags. **Ojo:** `docs/` no viaja en el release a `main` (se publica sin docs ni `.claude`), así que el borrador se genera en el entorno de desarrollo y se carga como JSON, o se arma a partir de los títulos de los PR del release (`git log` del tag). Se decide en implementación; por eso es prioridad Media.

### 6.5 API (app móvil)

- `GET /api/core/novedades/?plataforma=APP&no_leidas=1` → versiones con ítems visibles para el usuario.
- `POST /api/core/novedades/<id>/leida/`.
- El login de la app suma `app.version_servidor`: tocar esa respuesta (`programas/api/views.py`) obliga a actualizar el test de contrato en el mismo diff (N-07).

---

## 7. Pantallas

| Pantalla | Arquetipo | Golden | Novedad de diseño |
|---|---|---|---|
| Aviso «Novedades de la versión» | Modal | `becas/config/programa_list.html` (modal) | **Ítem de novedad** (badge de tipo + módulo + título + texto + enlace): pieza nueva chica |
| Historial de novedades | Listado | `becas/revision/personas_list.html` | Reusa la misma pieza Ítem de novedad agrupada por versión en lugar de tabla: hay que decidirlo en la ficha |
| ABM de versiones | Listado + Detalle | goldens respectivas | Ninguna |
| Alta/edición de versión con ítems | Formulario | `becas/config/segmento_form.html` | Lista de ítems ordenable (SortableJS, condicionado) |
| Hoja de novedades en la app | — (Chaco-mobile) | — | Componente nuevo en la app |

---

## 8. Casos límite y excepciones

| Caso | Comportamiento esperado |
|---|---|
| El usuario cierra la pestaña con el aviso abierto sin tocar nada | No cuenta como leída; vuelve a aparecer la próxima vez (una vez más) |
| Usuario sin ningún rol | Ve solo ítems sin roles |
| `url_destino` a una pantalla sin permiso para ese rol | El enlace no se muestra (se valida con la capacidad del destino, como los accesos rápidos del Inicio) |
| Dos versiones publicadas el mismo día | Número distinto (`2026.12.03` y `2026.12.03.2`) |
| Ambiente DEV/QA | Se puede publicar en QA para probar; las notas no viajan solas entre ambientes (se cargan en cada uno o se exportan) |

---

## 9. Dependencias

- Para la versión en runtime: `publish-main.yml` y, en lo posible, `.gitlab-ci.yml` de ECOM.
- Para la app: trabajo en el repo Chaco-mobile (proyecto «Chaco APP»).
- Ficha de la pieza «Ítem de novedad».

---

## 10. Fuera de alcance

- Envío por correo o push de las novedades (se puede sumar con Notificaciones / SES en v2).
- Novedades para ciudadanos en el portal.
- Tours guiados sobre la pantalla (resaltar botones nuevos).
- Bloquear el uso hasta leer.

---

## 11. Preguntas abiertas (con propuesta por defecto)

| # | Pregunta | Propuesta | Responsable | Estado |
|---|---|---|---|---|
| 1 | «Usuario de la aplicación»: ¿el sistema web, la app móvil o ambos? | Ambos; v1 web + API, la hoja de la app como tarea de Chaco APP | PM | Abierta |
| 2 | ¿Quién redacta las notas? | El PM, con el borrador automático como punto de partida | PM | Abierta |
| 3 | ¿Formato del número de versión? | Fecha del release (`2026.12.03`) en web; semver actual en la app (`1.2.44`) | PM | Abierta |
| 4 | ¿Se avisa en cada release o solo en los que traen algo visible? | Solo los que tienen ítems; los releases técnicos no generan nota | PM | Abierta |
| 5 | ¿Se puede tocar el pipeline de ECOM para inyectar la versión? | Sí, con aviso a ECOM | ECOM | Abierta |

---

## 12. Criterios de aceptación

- [ ] Dada una versión destacada publicada con 3 ítems sin roles, cuando un usuario entra, entonces ve el aviso una vez y al recargar no vuelve.
- [ ] Dado un ítem solo para el rol «Territorial», cuando entra un usuario sin ese rol, entonces no lo ve y, si era el único ítem, no se le abre aviso.
- [ ] Dada una versión silenciosa, cuando el usuario entra, entonces no se abre aviso pero «Novedades» tiene punto.
- [ ] Dado el deploy de un release, cuando se abre el menú de perfil, entonces muestra el número de versión que corre.
- [ ] Dado un usuario creado hoy, cuando entra por primera vez, entonces no ve avisos de versiones anteriores.
- [ ] Dada la app con sesión, cuando pide `/api/core/novedades/?plataforma=APP`, entonces recibe solo las versiones de App o Ambas con ítems para su rol.

---

## 13. Estimación

| Ref | Tarea | Horas |
|---|---|---:|
| N-01 | Modelos, migraciones, capacidad, admin | 5 |
| N-02 | ABM de versiones e ítems (listado, form, orden, vista previa por rol, publicar) | 13 |
| N-03 | Aviso al entrar (modal + pieza Ítem de novedad con ficha) y registro de lectura | 8 |
| N-04 | «Novedades» en el menú con punto, historial con filtros, context processor con caché | 8 |
| N-05 | Versión en runtime (`VERSION` en publish-main, build arg, setting, menú, API) | 5 |
| N-06 | Borrador desde los cambios del release | 7 |
| N-07 | API para la app (listar y marcar leída) + `version_servidor` en el login con su test de contrato | 5 |
| N-08 | Tests (visibilidad por rol con mutación, una sola vez, usuario nuevo) | 7 |
| | **Desarrollo (backend + web)** | **58** |
| | Diseño UX/UI | 8 |
| | Pruebas funcionales y QA | 16 |
| | Despliegue (pipeline + ECOM) | 3 |
| | Capacitación (al editor de novedades) | 1 |
| | **Total web + API** | **86** |
| | App móvil Chaco-mobile (hoja de novedades, historial, lectura) — proyecto Chaco APP | 16 |

---

## 14. Historial de cambios del análisis

| Fecha | Cambio | Motivo |
|---|---|---|
| 30/11/2026 | RN-013-01 cubre `AMBAS`; contrato de la API del login en N-07 | Auditoría del PR #1426 |

| 28/11/2026 | Estimación revisada: más horas de desarrollo, diseño y QA | Pedido del PM: la primera versión quedaba corta |
| 2026-11-28 | Versión inicial | Propuesta 3 del PM |
