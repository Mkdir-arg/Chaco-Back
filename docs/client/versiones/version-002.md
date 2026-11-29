# :material-package-variant-closed: Versión 002

<div class="grid cards" markdown>

-   :material-check-circle:{ style="color: #10b981" } **Estado**

    Cerrada el 29/11/2026

-   :material-calendar-range: **Período**

    1 sep 2026 → 29 nov 2026

-   :material-counter: **Avance**

    Constructor, link público, dashboard, SIIS y primer tramo de Dispositivos entregados; los frentes abiertos continúan

-   :material-clock-outline: **Horas del período**

    2.550 h

</div>

!!! abstract "Objetivo"
    Que el equipo del Ministerio pueda **armar y administrar sus propios formularios** desde el sistema, sin depender de desarrollo, y llevar esa capacidad también a la **app de campo**. En paralelo, poner en operación la inscripción por link público, completar la remediación de interfaz del **Programa Dispositivos** y construir su primer tramo operativo.

!!! success "Versión cerrada el 29/11/2026"
    El **constructor de formularios**, el **dashboard de Becas**, el **alta de beneficiarios en SIIS** y la **primera convocatoria por link público** quedaron operativos, y el **Programa Dispositivos** pasó de la definición a un primer tramo construido. La versión absorbió además alcance nuevo pedido durante su ejecución, que se detalla en el [informe de cierre](#informe-de-cierre-de-la-version). Los frentes que siguen abiertos continúan después del cierre.

!!! info "Continuidad de la Versión 001"
    Esta versión tomó los frentes que quedaron abiertos al [cierre de la Versión 001](version-001.md#informe-de-cierre-de-la-version).

---

## :material-clipboard-list-outline: Alcance de la versión

Estado real al 29/11/2026. «En producción» indica lo que ya está en el ambiente de producción del organismo; «publicado en testing» indica lo que está en el ambiente de pruebas del organismo, a la espera de su validación.

| # | Funcionalidad | Prioridad | Estado al 29/11 |
|:-:|---|:-:|---|
| 1 | Constructor de formularios por convocatoria | Alta | :material-check-circle:{ style="color: #10b981" } **En producción.** Queda en curso el campo «Firma», publicado en testing |
| 2 | Padrón de habilitados con herencia por relevamiento | Alta | :material-check-circle:{ style="color: #10b981" } **En producción**; se publicó junto con el constructor |
| 3 | App de campo con el formulario por convocatoria | Alta | :material-clock-outline:{ style="color: #f59e0b" } **Continúa.** El sistema ya envía la versión del formulario y acepta fotos por campo; falta confirmar el cierre en la app |
| 4 | Remediación de interfaz del Programa Dispositivos | Media | :material-check-circle:{ style="color: #10b981" } Absorbida por el desarrollo del programa (ítem 8) |
| 5 | Primera convocatoria con inscripción por link público | Media | :material-check-circle:{ style="color: #10b981" } **En producción**; acompañamiento cerrado en septiembre |
| 6 | Textos de los correos de credenciales — aprobación | Baja | :material-clock-outline:{ style="color: #f59e0b" } Pendiente del Ministerio; los correos operan |
| 7 | Dashboard del Programa Becas | Media | :material-check-circle:{ style="color: #10b981" } **En producción**; validado por el Ministerio el 10/09 |
| 8 | Programa Dispositivos — Versión 2 | Media | :material-check-circle:{ style="color: #10b981" } **Primer tramo construido** (en producción hasta mediados de noviembre y el resto publicado en testing). La Versión 2 completa, estimada en 827 h, sigue en validación del Ministerio |
| 9 | Rendimiento del acceso al sistema | Media | :material-check-circle:{ style="color: #10b981" } **En producción** |
| 10 | Alta de beneficiarios en SIIS | Alta | :material-check-circle:{ style="color: #10b981" } **En producción**; los ajustes siguen como mantenimiento |

!!! note "Criterio de las horas"
    Las **2.550 h** son el consumo imputado de los tres meses de la versión: septiembre 850 h, octubre 850 h y noviembre 850 h, cada mes al 100% de su presupuesto. El constructor se aprobó con un alcance de **270 h**, de las cuales 94 h 30 min se ejecutaron en la Versión 001. El dashboard se aprobó con **86 h** y el Ministerio validó ese alcance y esas horas el 10/09/2026. La integración con SIIS y el rendimiento del acceso fueron trabajo técnico resuelto sin estimación previa aprobada: sus horas se informan igual. El desglose día por día y por entregable está en el [detalle de consumo](../financiero/detalle-tareas.md).

---

## :material-flag-checkered: Informe de cierre de la versión

### :material-clock-outline: Horas de la versión

**2.550 h** imputadas, frente a las 1.699 h 12 min de la [Versión 001](version-001.md).

| Mes | Horas imputadas |
|---|--:|
| Septiembre 2026 | 850 h |
| Octubre 2026 | 850 h |
| Noviembre 2026 | 850 h |
| **Total** | **2.550 h** |

Por programa:

| Programa | Horas |
|---|--:|
| Becas | 972 h *(868 h 30 min de trabajo del período y 103 h 30 min trasladadas de agosto)* |
| Dispositivos | 661 h |
| Transversal (seguridad, rendimiento, diseño, app de campo, capacitación y gestión) | 917 h |
| **Total** | **2.550 h** |

### :material-check-decagram: Qué quedó operativo

- **Constructor de formularios por convocatoria.** Cada convocatoria arma su propio formulario desde el sistema, con vista previa en vivo, preguntas y grupos condicionales y campos propios. Cada inscripción conserva la versión exacta del formulario con que se completó. Está en producción desde septiembre.
- **Inscripción por link público.** La primera convocatoria abrió en producción el 1 de septiembre y cerró su acompañamiento ese mes. Todas las personas que se inscriben declaran apoderado, y el envío resiste varias inscripciones a la vez.
- **Dashboard del Programa Becas.** Indicadores, gráficos y exportación en una sola pantalla, validado por el Ministerio el 10/09.
- **Alta de beneficiarios en SIIS.** El sistema informa cada beneficiario aprobado, con reintento automático y reenvío manual. En octubre se hizo el alta masiva de la Convocatoria 1 y en noviembre se reenviaron 207 casos con la localidad corregida y se dio de alta a los inscriptos de Ñandé.
- **Rendimiento.** El ingreso al sistema y las pantallas de Becas responden en menos de un segundo con volumen real.
- **Programa Dispositivos, primer tramo.** Admisiones, camas, sectores y plazas, registro diario, bitácora por turno, estadía con cambio de plaza, egreso con motivo, relevamiento de edificios desde la app de campo y fichas propias de cada edificio. Lo anterior a mediados de noviembre está en producción; lo posterior está publicado en el ambiente de pruebas del organismo.

### :material-plus-box-multiple-outline: Alcance incorporado durante la versión

**Becas**

- Roles de Becas que ya no se pisan: el Coordinador administra los requisitos de identidad y el Coordinador Regional consulta la revisión. Varios usuarios pueden compartir correo.
- Notificaciones por campaña: el programa escribe a un grupo de personas desde el sistema, con imágenes y adjuntos.
- Territoriales con varios segmentos y solapa de Convocatorias.
- Cierre automático de convocatorias y relevamientos por vencimiento, con aviso al operador.
- Correcciones de cupo y lista de espera, requisitos reordenables arrastrando y Excel de respuestas con fecha de nacimiento.
- Ajustes de la integración con SIIS: programas que no validan con SIIS, avisos claros cuando el servicio no responde y planilla de errores para el organismo.
- Alta de oficio de inscriptos desde una planilla, sin enviar el aviso por correo *(publicado en testing)*.
- Eliminación de programas, segmentos, convocatorias y relevamientos, y catálogo de Provincia y Localidad en los requisitos generales *(publicado en testing)*.
- Interfaz unificada de Becas, con acciones fijas en las tablas.

**Dispositivos**

- Versión 2 del programa: alcance rearmado por módulo, propuesta funcional con maqueta navegable y recotización en 827 h, en validación del Ministerio.
- Formularios propios por tipo de dispositivo con el constructor de Becas, franjas horarias, varios edificios y datos de la institución.
- Edificios: listado, ficha propia, sectores y plazas por edificio, historial, relevamientos y ubicación en el mapa *(en parte publicado en testing)*.
- Plazas, ingreso y egreso en el sistema y en la app: plazas numeradas, baja y reactivación de plazas, cambio de plaza y sugerencias de personas al escribir el documento *(en parte publicado en testing)*.
- Equipo por edificio y roles: responsables obligatorios y alcance por institución o edificio *(publicado en testing, parcial)*.
- Stock por institución y edificio: ingreso, ajuste, entrega a una persona y traspaso *(publicado en testing, en curso)*.
- Revisión de seguridad y calidad del programa tras las auditorías.

**Transversal**

- Auditoría integral y red de seguridad: se cerraron accesos sin sesión, se retiraron datos de ejemplo del arranque y se sumaron controles automáticos antes de cada publicación.
- Dependencias actualizadas, procedimiento de vuelta atrás y exportaciones pesadas fuera del pedido del usuario.
- Sistema de diseño aplicado a las pantallas de Becas y Dispositivos, con tablas legibles en notebooks.
- App de campo desde el navegador: sin instalación, funciona sin conexión y guarda fotos y adjuntos.
- Mapa con capas y domicilio a coordenadas, y notificaciones por correo de alta *(publicados en testing)*.
- Capacitación y gestión: videos de capacitación de Becas y Dispositivos, capacitación a usuarios, casos de prueba para el control de calidad del organismo y reuniones diarias de coordinación.

### :material-arrow-right-bold-box-outline: Qué continúa después del cierre

| Frente | Estado al cierre |
|---|---|
| **Programa Dispositivos — Versión 2 completa** | En validación del Ministerio, estimada en 827 h. Lo que supera al primer tramo no se construye hasta su aprobación |
| **Análisis funcional de la Versión 2.2 de Dispositivos** | En curso |
| **Publicación en producción de lo construido desde mediados de noviembre** | Publicado en testing, a la espera de validación |
| **Stock por institución y edificio** | En curso |
| **Equipo por edificio: parte de la app móvil** | Pendiente |
| **Módulo de Capacitación** | Análisis funcional en curso |
| **Definición del aspecto del link público** | En análisis |
| **Campo «Firma» del constructor** | En curso |
| **App de campo con el formulario por convocatoria** | Pendiente de confirmación de su cierre |
| **Aprobación de los textos de credenciales** | Pendiente del Ministerio |

### :material-file-document-multiple-outline: Documentación de la versión

- [Programa Becas — el sistema construido](../funcionalidades/programa-becas-sistema.md): cómo funciona hoy, en detalle.
- [Programa Dispositivos](../funcionalidades/programa-dispositivos.md): definición aprobada y Versión 1.
- [Dispositivos — MVP de la Versión 2](../funcionalidades/mvp-dispositivos-v2.md) y [propuesta funcional de la Versión 2](../funcionalidades/propuesta-dispositivos-v2.md).
- [Correos de credenciales](../funcionalidades/correos-credenciales.md): textos publicados para revisión del Ministerio.
- [Módulo financiero](../financiero/index.md): consumo mes por mes y detalle por entregable.

---

## :material-file-tree: Los frentes en detalle

### :material-form-select: 1. Constructor de formularios por convocatoria

Antes, el formulario que completa cada persona —desde la app de campo o desde el link público— era fijo: cualquier cambio requería desarrollo. Con el constructor, **cada convocatoria arma su propio formulario desde el sistema**:

- **Catálogo de preguntas en grupos**, reordenables arrastrando, donde cada pregunta declara en qué canal se pide (app de campo, link público o ambos).
- **Constructor por convocatoria con vista previa en vivo**: se ordenan grupos y preguntas, se agregan títulos y textos de ayuda y se crean campos propios.
- **Preguntas y grupos condicionales**: un campo se muestra solo si se cumple una condición sobre respuestas anteriores (por ejemplo, los datos del apoderado solo para menores de 18). Las reglas se validan también en el servidor.
- **Cada inscripción conserva la versión exacta de su formulario**, de modo que un cambio posterior no reinterpreta los casos anteriores.

Está en producción. Continúa el campo «Firma».

### :material-account-multiple-check: 2. Padrón de habilitados con herencia

El padrón que define quién puede inscribirse se carga una vez en la convocatoria y lo usan todos sus relevamientos. Si un relevamiento necesita su propia lista —una escuela, un barrio— se le carga un **padrón propio** y deja de heredar el general; al quitarlo, vuelve a heredarlo. Está en producción: se publicó junto con el constructor.

### :material-cellphone-arrow-down: 3. App de campo con el formulario por convocatoria

El sistema ya envía a la app la versión del formulario y acepta fotos por campo, y la app de campo se puso en marcha desde el navegador en el ambiente del organismo. **La app actual sigue funcionando sin cambios**: el sistema traduce entre el esquema anterior y el nuevo. Continúa hasta confirmar que la app muestra el formulario propio de cada convocatoria.

### :material-palette-outline: 4. Remediación de interfaz del Programa Dispositivos

Las catorce tareas derivadas de la auditoría de interfaz se absorbieron en el desarrollo del programa, porque tocaban las mismas pantallas; las que exceden el primer tramo quedan dentro de la Versión 2. No tuvieron horas propias.

### :material-link-variant: 5. Primera convocatoria con inscripción por link público

Abrió en producción el 1 de septiembre. Se acompañó la apertura, se aplicaron cuatro ajustes de texto y se cerró el acompañamiento ese mes. La definición del aspecto del link público continúa en análisis.

### :material-email-check-outline: 6. Textos de los correos de credenciales

Los correos de alta de usuario y de recuperación de contraseña están operativos; sus [textos siguen publicados](../funcionalidades/correos-credenciales.md) para revisión del Ministerio.

### :material-chart-box-outline: 7. Dashboard del Programa Becas

Una solapa **Dashboard** dentro de la configuración del programa concentra los indicadores de seguimiento y permite descargar la información. Se presentó al Ministerio el 05/09/2026 con 86 h; el Ministerio validó el alcance y las horas el 10/09/2026 y está en producción.

- **Filtros** por período, segmento, convocatoria, relevamiento y canal de carga (territorial o link público).
- **Indicadores principales:** convocatorias activas, relevamientos en curso, formularios recibidos, aprobados y tasa de aprobación, cupo ocupado y lista de espera.
- **Gráficos** de formularios por semana y estado, avance por convocatoria, embudo de revisión, producción por territorial y respuestas por pregunta.
- **Exportación** en CSV por gráfico, Excel general con una hoja por bloque e impresión o PDF.
- **Permisos:** lo ven los mismos perfiles que acceden a los reportes, cada uno dentro de su alcance.

---

## :material-server-network: Despliegue

La [guía de despliegue publicada en la Versión 001](version-001.md#despliegue-de-la-version) **sigue vigente** para esta versión: mismos requisitos de servidor, mismas variables de entorno y mismo procedimiento de actualización. Si esta versión introduce alguna variable nueva, se documenta acá y en `.env.qa.example`.

---

[:material-arrow-left: Ver el cierre de la Versión 001](version-001.md){ .md-button }
[:material-arrow-right: Todas las versiones](index.md){ .md-button }
