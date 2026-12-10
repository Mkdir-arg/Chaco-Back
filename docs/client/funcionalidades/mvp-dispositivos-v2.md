# Programa Dispositivos — MVP de la Versión 2

!!! abstract "En una línea"
    Un primer alcance de **700 horas** que pone en funcionamiento dos cosas: el **relevamiento de los edificios en campo**, desde la aplicación móvil y aunque no haya señal, y el **circuito operativo de las personas** —quién entra, dónde está, cómo se mueve y cuándo sale—, con verificación en toda la red.

| | |
|---|---|
| **Programa** | Dispositivos |
| **Estado** | **Construido** (octubre y noviembre de 2026). Lo integrado hasta mediados de noviembre está **en producción**; lo posterior está **publicado en el ambiente de pruebas del organismo**, a la espera de validación. El stock de insumos y el equipo por edificio en la aplicación siguen como frentes propios de la [Versión 003](../versiones/version-003.md) |
| **Esfuerzo** | 700 h · aproximadamente 14 semanas |
| **Entrega** | Construido durante octubre y noviembre de 2026 |
| **Relación con la Versión 2** | Primer tramo de la [propuesta funcional completa](propuesta-dispositivos-v2.md), estimada en 827 h: las 700 h de este MVP fueron el primer tramo, con piezas que la Versión 2 no tenía ([por qué no son 827 − 700](propuesta-dispositivos-v3.md#3-esfuerzo-y-plazos)). Lo que queda, reestimado en la [Versión 3 de Dispositivos](propuesta-dispositivos-v3.md) (557 h), a aprobar por el Ministerio |
| **Última actualización** | 2026-12-10 |

!!! warning "Para qué sirve este documento"
    El alcance que definió el Ministerio está escrito en cuatro párrafos breves. Acá se abre en detalle **qué se entrega y qué no**, para que no haya sorpresas al momento de la entrega. Si algo de lo que figura acá no coincide con lo que el Ministerio tenía en mente, **es el momento de corregirlo**: una vez acordado, esto es lo que se construye.

---

## 1. Qué es este MVP

La [propuesta funcional de la Versión 2](propuesta-dispositivos-v2.md) describe el programa completo y está estimada en 827 horas repartidas en cinco etapas. Este documento define el **primer recorte que el Ministerio eligió para arrancar**: 700 horas.

El criterio del recorte es poner en marcha **el circuito de las personas** y **el relevamiento de los edificios en campo**, dejando para después la configuración avanzada, la mirada de red y el programa de Merenderos.

---

## 2. Qué se entrega

### El relevamiento en campo

- **La aplicación móvil conectada al módulo Dispositivos**: el agente entra con su usuario y ve los dispositivos sobre los que puede trabajar. Incluye los servicios del lado del sistema, la autenticación y las pruebas de integración entre ambas partes.
- **Creación y asignación del relevamiento**: el coordinador elige el dispositivo, asigna el agente que lo va a relevar y la tarea le llega a su aplicación. El agente no elige libremente qué relevar: recibe lo que se le asignó.
- **Selección del edificio** que se está relevando. Un mismo predio puede alojar más de una institución —el caso del parador, el geriátrico y Sotai compartiendo predio en Resistencia—: se releva **una sola vez** y lo ven todas las instituciones que lo comparten.
- Carga de **criticidad** —la calificación de severidad de lo que se encontró—, **observaciones** en texto y **fotos** como evidencia.
- **Responsable y fecha** se toman solos del usuario que carga y del momento de la carga: no se tipean.
- **Funcionamiento sin conexión.** El agente puede completar el relevamiento y sacar las fotos **sin señal**; cuando el celular recupera conexión, todo se sincroniza solo. Es la pieza de mayor peso técnico de este MVP.
- **Estado del relevamiento**, para saber si está asignado, cargado o revisado.
- En el backoffice, **el listado de relevamientos** de cada dispositivo y el **detalle de cada uno** con sus fotos y observaciones.
- **Semáforo de criticidad** sobre el dispositivo, para ver de un vistazo cuáles están en rojo.

### El ingreso y el egreso de las personas

- **Búsqueda de la persona por documento** en el legajo ciudadano que ya existe, con su identidad ya validada. Si no está, se da de alta ahí mismo.
- **Registro del ingreso** con fecha y hora.
- **Asignación a un sector o plaza** en los dispositivos que las manejen.
- **Verificación de la persona en toda la red.** Antes de alojarla, el sistema avisa si ya figura alojada en otro dispositivo, para que se resuelva primero. Nadie queda registrado en dos lugares a la vez.
- **Validaciones**: que la plaza esté libre y que la fecha de egreso nunca sea anterior a la de ingreso.
- **Egreso** con fecha, motivo tomado de un catálogo y destino o derivación.
- **Liberación del cupo** al egresar: la disponibilidad del dispositivo se recalcula sola, nadie la tipea.
- **La solapa Dispositivos en el legajo ciudadano**: desde la ficha de cualquier persona se ve su paso por los dispositivos, incluidas las estadías cerradas.
- **Trazabilidad** de todo el circuito: qué pasó, quién lo hizo y cuándo.

### La operación diaria del dispositivo

- **Movimientos entre sectores** dentro del mismo dispositivo, con su registro.
- **Permanencia**: cuánto tiempo lleva alojada cada persona.
- **Cambios de estado** de la estadía.
- **Novedades y observaciones**, con registro de **turno y responsable**.
- **Censo automático por turno**: existencia inicial, ingresos, egresos y existencia final se calculan solos a partir de los movimientos. Nadie tipea un número.
- **Seguimiento interno** de cada persona durante su estadía.
- **Alertas por criticidad**.
- **Vista de situación del dispositivo**: quiénes están alojados, en qué sector y cuántas plazas quedan.
- **Auditoría básica** de lo actuado.

### Lo que se sumó durante la construcción

Al construir el MVP se adelantaron piezas que la propuesta ubicaba en la Versión 2 completa, porque el circuito de las personas las necesitaba para funcionar bien:

- **Encuadre jurídico** de la institución: categoría, **titularidad del inmueble** y **dependencia de la gestión** por separado.
- **Control de duplicados** al dar de alta una institución.
- **Estados de la institución** para cerrarla o inactivarla y reactivarla, sin dejar a nadie alojado sin resolver.
- **Ubicación en el mapa** de cada edificio, con sus coordenadas.
- **Tipos de plaza** —cama, cupo o turno— y sus estados: disponible, reservada, ocupada, prestada y fuera de servicio, con la **disponibilidad neta** calculada sola.
- **Reserva de plaza** para una persona y **préstamo de plaza** por doce o veinticuatro horas, también desde la aplicación.
- **Reubicación asistida**: sacar de servicio una plaza ocupada obliga primero a mover a la persona.
- **Versionado de las novedades**: corregir una entrada agrega una versión nueva y la anterior sigue visible.
- **Formularios por tipo de institución con su configurador**: el Ministerio arma desde el sistema, sin pedir desarrollo, los formularios del alta del dispositivo, del ingreso, del egreso y del relevamiento edilicio.
- **Agente externo**: el relevamiento solo se puede asignar a alguien que no trabaja en la institución relevada.

Aparte de la Versión 2, el **stock de insumos por edificio** y el **equipo por edificio en la aplicación** son frentes propios de la [Versión 003](../versiones/version-003.md), con sus horas a estimar.

---

## 3. Qué no se entrega

Nada de esto se descarta: está definido en la [propuesta de la Versión 2](propuesta-dispositivos-v2.md) y lo que queda, reestimado en la [Versión 3 de Dispositivos](propuesta-dispositivos-v3.md) (557 h), se retoma cuando el Ministerio la apruebe. Lo que el MVP terminó adelantando figura en la sección anterior, en «Lo que se sumó durante la construcción».

### Del legajo de la institución

- **Documentación con vigencia** y aviso de vencimiento.
- Estados de **inauguración pendiente** y **suspensión**. Cerrar, inactivar y reactivar sí están.
- **Fusión** de instituciones repetidas. El control de duplicados al dar de alta sí está.

### De la infraestructura del edificio

- **Estado de tenencia**: propio, alquilado, comodato o donado.
- **Plano del edificio**. Las habitaciones se registran como sectores con sus plazas.
- **Servicios disponibles**: luz, agua, internet y señal.
- **Vencimiento automático** del relevamiento a los seis meses, o al mes si el dispositivo está en obra, con aviso por correo. Hoy el coordinador fija el vencimiento al crear el relevamiento y el aviso se ve dentro del sistema.
- El botón **«Relevar ya»** para forzar una revisión ante un reclamo puntual.
- El **informe oficial** como documento generado y vinculado al legajo. Hoy el relevamiento se consulta en pantalla, con sus fotos y observaciones.

### Del circuito de las personas

- La **solicitud de ingreso con autorización previa** del programa central, que hoy usan el CIS N.º 3 y el Parador Nocturno. Acá todo ingreso es directo.
- La **detección automática de reingreso** al momento de ingresar. Hoy el detalle de la estadía marca que es un reingreso, pero no avisa antes.
- El **ingreso excepcional por encima de la capacidad**, con registro de quién lo autorizó y por qué.
- El **traslado entre dispositivos** con estado *en tránsito* visible en las dos puntas. Un traslado se registra como un egreso acá y un ingreso allá, sin vínculo entre los dos.
- La **estadía ambulatoria**: el seguimiento de personas que no ocupan una plaza, que es como trabaja Abordaje Psicosocial.
- El **préstamo de plaza entre residentes** que conserva el vínculo del titular. Hoy se presta una plaza libre por doce o veinticuatro horas.
- El **permiso de salida con regreso previsto** y el aviso cuando la persona no vuelve.

### De la operación diaria

- El **pase de guardia**: el cierre formal del turno donde el responsable entrega un resumen y el turno siguiente lo recibe, con constancia de quién entregó y quién recibió. El censo sí se calcula solo; lo que no hay es el acto de entrega entre turnos.
- La **regularización de días anteriores** con marca de carga fuera de término.
- Los **tipos de novedad configurables** por el Ministerio.

### De los formularios

- Los formularios de la **asignación de plaza**, de las **novedades del turno** y del **traslado**, y los formularios propios: el configurador permite armarlos, pero el circuito todavía no los pide.

### De la mirada de red

- **Lista de espera** con prioridad.
- **Derivaciones** entre instituciones y a organismos externos, con aceptación, rechazo y vencimiento.
- **Tablero de toda la red** y los **reportes** de ocupación, movimientos, censo y bitácora. Hoy se exporta el padrón de instituciones.
- **Importador** con pantalla propia para el padrón inicial de instituciones, sectores, plazas y personas alojadas.

### De los permisos

- **Alcance por subsecretaría**: cada institución registra de qué subsecretaría depende, pero el permiso se sigue asignando institución por institución o edificio por edificio.
- **Niveles de sensibilidad** de la información médica, psicosocial y judicial.
- **Separación de funciones**: que quien registra un movimiento no pueda validarlo.

### De la configuración

- **Reglas por tipo de institución** que hoy no se configuran: si exige autorización previa, si permite préstamo, el límite de permanencia y los motivos de egreso propios.
- **Avisos configurables** por regla, con los que faltan: permanencia excedida, turno sin cerrar, traslado vencido y documentación vencida.

### Lo demás

- **Consumos y contratos**: alquiler, luz, agua e internet con último pago, vencimiento, comprobante, aviso y escalado.
- **Tableros configurables por rol** y recordatorios propios.
- La **exportación de la auditoría**. El historial de lo actuado se consulta en pantalla.
- El **programa Merenderos** completo.

---

## 4. Esfuerzo y plazo

El Ministerio organizó el presupuesto en cuatro bloques:

| | Bloque | Horas |
|---|---|---:|
| **1** | Aplicación, sectores y criticidad | 140 |
| **2** | Ingresos y egresos | 220 |
| **3** | Circuito interno | 240 |
| **4** | Reserva | 100 |
| | **Total** | **700** |
