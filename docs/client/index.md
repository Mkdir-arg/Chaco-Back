---
hide:
  - navigation
---

# Chaco — Centro de Control del Proyecto

!!! abstract "Espacio único de seguimiento"
    Toda la información funcional y técnica del proyecto en un solo lugar: alcance, metodología, versiones, evidencias y plantillas operativas. Mantenido por el equipo, accesible para el cliente.

---

## :material-radar: Estado del proyecto

<div class="grid cards" markdown>

-   :material-progress-clock: **Estado actual**

    ---

    :material-circle:{ .lg .middle style="color: #10b981" } **En ejecución**

    Versión 003 en curso desde el 1 de diciembre; la 002 cerró el 29/11/2026.

-   :material-rocket-launch-outline: **Versiones**

    ---

    [**Versión 003**](versiones/version-003.md) en curso desde el 1 de diciembre · [Versión 002](versiones/version-002.md) cerrada el 29/11/2026

    La Versión 002 cerró con 2.550 h y los frentes abiertos continúan. La [Versión 001](versiones/version-001.md#informe-de-cierre-de-la-version) cerró al 100% del alcance.

-   :material-cash-check-outline: **Estado financiero**

    ---

    **Noviembre 2026 (cerrado):** 850h de 850h (100%), sin excedente a diciembre — trabajo del mes más el traslado de octubre

    **Octubre 2026 (cerrado):** esfuerzo real 892h, imputadas las 850h del presupuesto (100%); 42h pasaron a noviembre como consumo inicial

    **Septiembre 2026 (cerrado):** esfuerzo real 942h 30min, imputadas las 850h del presupuesto (100%); 92h 30min pasaron a octubre como consumo inicial

    **Agosto 2026 (cerrado):** 700h de 700h (100%) — presupuesto completo

    **Julio 2026 (cerrado):** 500h de 500h (100%) — presupuesto completo

    **Junio 2026 (cerrado):** 499h de 500h (100%) — dentro del presupuesto

    [:octicons-arrow-right-16: Ver dashboard](financiero/mes-2026-11.md)

-   :material-calendar-clock: **Última actualización**

    ---

    **29 de noviembre de 2026**

    Documentación viva — se actualiza al cierre de cada versión.

</div>

---


## :material-compass-outline: Accesos principales

<div class="grid cards" markdown>

-   :material-flag-checkered:{ .lg .middle } **Proyecto**

    ---

    Bases del trabajo conjunto entre ICORE y el cliente.

    [:octicons-arrow-right-16: Kick Off](kickoff.md)
    [:octicons-arrow-right-16: Equipo](team.md)
    [:octicons-arrow-right-16: Metodología](methodology.md)
    [:octicons-arrow-right-16: Arquitectura](architecture.md)
    [:octicons-arrow-right-16: Minutas](minutas/index.md)

-   :material-package-variant-closed:{ .lg .middle } **Versiones**

    ---

    Planificación y seguimiento de entregas iterativas.

    [:octicons-arrow-right-16: Todas las versiones](versiones/index.md)
    [:octicons-arrow-right-16: Versión activa (003)](versiones/version-003.md)
    [:octicons-arrow-right-16: Informe de cierre de la 001](versiones/version-001.md#informe-de-cierre-de-la-version)

-   :material-cash-multiple:{ .lg .middle } **Financiero**

    ---

    Presupuesto, consumo y estimaciones mensuales.

    [:octicons-arrow-right-16: Dashboard financiero](financiero/index.md)
    [:octicons-arrow-right-16: Septiembre 2026](financiero/mes-2026-09.md)

</div>

---

## :material-sitemap: Flujo operativo

```mermaid
flowchart LR
    A([Requerimiento]) --> B[Validar alcance]
    B --> C[Priorizar y<br/>asignar a sprint]
    C --> D[Ejecutar<br/>con trazabilidad]
    D --> E[Validar con<br/>pruebas y evidencia]
    E --> F([Cerrar sprint<br/>con reporte])

    classDef step fill:#eef2ff,stroke:#4f46e5,color:#1e1b4b
    classDef start fill:#ddd6fe,stroke:#7c3aed,color:#2e1065
    class B,C,D,E step
    class A,F start
```

1. **Registrar** el requerimiento y validar alcance.
2. **Priorizar** y asignar al sprint correspondiente.
3. **Ejecutar** desarrollo con trazabilidad en issues y PR.
4. **Validar** con pruebas funcionales y evidencia.
5. **Cerrar** sprint con reporte de resultados.

---

## :material-account-group-outline: Qué revisar según tu rol

=== ":material-clipboard-text-outline: Referente funcional"

    | Para qué | Ir a |
    |---|---|
    | Alinear objetivos y alcance | [Kick Off](kickoff.md) |
    | Entender el ciclo de trabajo | [Metodología](methodology.md) |
    | Seguir avances y entregas | [Versiones](versiones/index.md) |

=== ":material-code-tags: Desarrollo"

    | Para qué | Ir a |
    |---|---|
    | Stack, capas y decisiones técnicas | [Arquitectura](architecture.md) |
    | Versión activa y backlog | [Versiones](versiones/index.md) |
    | Estimar requerimientos | [Plantilla de estimación](templates/estimacion.md) |

=== ":material-checkbox-marked-circle-outline: QA y validación"

    | Para qué | Ir a |
    |---|---|
    | Diseñar casos de prueba base | [Caso de prueba base](templates/caso-prueba-base.md) |
    | Registrar ejecuciones | [Instancia de prueba](templates/instancia-prueba.md) |
    | Cerrar la ronda de testing | [Reporte de pruebas](templates/reporte-pruebas.md) |

---

## :material-map-marker-path: Navegación recomendada

!!! tip "Si recién empezás"
    [**Kick Off**](kickoff.md) :material-arrow-right: [**Metodología**](methodology.md) :material-arrow-right: [**Versión activa**](versiones/version-003.md)

    Tres páginas y tenés el contexto completo para participar.
