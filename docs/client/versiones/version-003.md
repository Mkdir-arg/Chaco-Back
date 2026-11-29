# :material-package-variant: Versión 003

<div class="grid cards" markdown>

-   :material-circle:{ style="color: #f59e0b" } **Estado**

    En curso

-   :material-calendar-range: **Período**

    1 dic 2026 → en curso

-   :material-counter: **Avance**

    Alcance en definición con el Ministerio

-   :material-clock-outline: **Horas del período**

    Ver [módulo financiero](../financiero/index.md)

</div>

!!! abstract "Objetivo"
    Llevar a **producción** lo construido al cierre de la Versión 002 y completar la **operación del Programa Dispositivos** —stock y equipo por edificio, y la Versión 2 completa cuando el Ministerio la apruebe—. En paralelo, cerrar las definiciones del **módulo de Capacitación** y del **aspecto del link público**.

!!! info "Continuidad de la Versión 002"
    Esta versión toma los frentes que quedaron abiertos al [cierre de la Versión 002](version-002.md#que-continua-despues-del-cierre). El alcance se completa a medida que se acuerdan las definiciones con el Ministerio: acá se publica solo lo confirmado.

---

## :material-clipboard-list-outline: Alcance de la versión

| # | Funcionalidad | Programa | Estado | Hs aprobadas |
|:-:|---|:-:|:-:|:-:|
| 1 | Publicación en producción de lo construido desde mediados de noviembre | Becas, Dispositivos y Transversal | Publicado en testing, a validar | — |
| 2 | Stock por institución y edificio | Dispositivos | En desarrollo | A estimar |
| 3 | Equipo por edificio en la app de campo | Dispositivos | Pendiente | A estimar |
| 4 | Programa Dispositivos — Versión 2 completa | Dispositivos | En validación del Ministerio | 827 h *(a aprobar)* |
| 5 | Análisis funcional de la Versión 2.2 de Dispositivos | Dispositivos | En análisis | — |
| 6 | Módulo de Capacitación | Transversal | En análisis | A estimar |
| 7 | Aspecto del link público | Becas | En análisis | A estimar |
| 8 | Campo «Firma» del constructor de formularios | Becas | Publicado en testing | — |
| 9 | App de campo con el formulario por convocatoria | Becas | Pendiente de confirmación | A estimar |
| 10 | Textos de los correos de credenciales — aprobación | Transversal | Pendiente del Ministerio | — |

!!! note "Criterio de las horas"
    La Versión 2 completa de Dispositivos está estimada en **827 h** y se construye recién cuando el Ministerio la apruebe. Los frentes marcados *A estimar* se cuantifican cuando se cierre su definición. Diciembre arranca sin horas trasladadas de noviembre. El consumo real se registra, como siempre, en el [detalle por entregable](../financiero/detalle-tareas.md).

---

## :material-file-tree: Los frentes en detalle

### :material-rocket-launch-outline: 1. Publicación en producción

Lo construido desde mediados de noviembre —entre otros, Edificios y su ficha, el equipo con alcance por edificio, plazas, ingreso y egreso desde la app de campo, el mapa con capas, el alta de oficio de inscriptos de Becas y la eliminación de programas, segmentos, convocatorias y relevamientos— está publicado en el ambiente de pruebas del organismo. Pasa a producción una vez que el Ministerio lo valide allí. El detalle está en el [alcance incorporado de la Versión 002](version-002.md#alcance-incorporado-durante-la-version).

### :material-package-variant-closed: 2. Stock por institución y edificio

Ingreso, ajuste, entrega a una persona y traspaso entre edificios, con el historial de movimientos, desde el sistema y desde la app de campo. Sigue en desarrollo: lo hecho hasta ahora está publicado en testing.

### :material-account-group-outline: 3. Equipo por edificio en la app de campo

En el sistema, cada integrante del equipo ve solo lo de sus edificios *(publicado en testing)*. Falta llevar ese mismo alcance a la app de campo.

### :material-home-city-outline: 4. Programa Dispositivos — Versión 2 completa

La [propuesta funcional de la Versión 2](../funcionalidades/propuesta-dispositivos-v2.md) está estimada en 827 h y en validación del Ministerio. El primer tramo ya se construyó en la Versión 002; el resto no se construye hasta su aprobación.

### :material-file-search-outline: 5. Versión 2.2 de Dispositivos

Análisis funcional en curso. Su alcance y sus horas se publican acá cuando se acuerden con el Ministerio.

### :material-school-outline: 6. Módulo de Capacitación

Análisis funcional en curso. Su alcance y sus horas se publican acá cuando se acuerden con el Ministerio.

### :material-link-variant: 7. Aspecto del link público

Definición en curso del aspecto de la página de inscripción por link público.

### :material-draw: 8. Campo «Firma» del constructor

Un campo nuevo del constructor de formularios para que la persona firme con el dedo y deje su nombre y DNI. Está publicado en testing, a la espera de su validación.

### :material-cellphone-arrow-down: 9. App de campo con el formulario por convocatoria

El sistema ya envía a la app la versión del formulario de cada convocatoria y acepta fotos por campo. Falta confirmar que la app muestra el formulario propio de cada convocatoria.

### :material-email-check-outline: 10. Textos de los correos de credenciales

Los correos de alta de usuario y de recuperación de contraseña están operativos; sus [textos siguen publicados](../funcionalidades/correos-credenciales.md) para revisión del Ministerio.

---

## :material-server-network: Despliegue

La [guía de despliegue publicada en la Versión 001](version-001.md#despliegue-de-la-version) **sigue vigente** para esta versión: mismos requisitos de servidor, mismas variables de entorno y mismo procedimiento de actualización.

---

[:material-arrow-left: Ver el cierre de la Versión 002](version-002.md#informe-de-cierre-de-la-version){ .md-button }
[:material-arrow-right: Todas las versiones](index.md){ .md-button }
