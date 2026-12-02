# Programa Dispositivos — Propuesta de la Versión 3

!!! abstract "En una línea"
    Completar lo que la [propuesta de la Versión 2](propuesta-dispositivos-v2.md) definió y el [MVP](mvp-dispositivos-v2.md) no construyó: el circuito completo de la persona (autorización previa, traslados, seguimiento sin plaza, permisos de salida), los formularios con información sensible, el pase de guardia, la mirada de red, lo que falta del edificio y el programa Merenderos. Son **557 horas** en seis etapas que se aprueban por separado.

| | |
|---|---|
| **Programa** | Dispositivos y Merenderos |
| **Estado** | Propuesta, a aprobar por el Ministerio |
| **Esfuerzo estimado** | 557 h · seis etapas · unas 11 semanas |
| **Base** | La [propuesta funcional de la Versión 2](propuesta-dispositivos-v2.md) (827 h), descontado lo que ya construyó el [MVP](mvp-dispositivos-v2.md) |
| **Fecha** | 02/12/2026 |

!!! tip "Pantallas y flujos"
    La propuesta está dibujada sobre el sistema que funciona hoy: **[mockup de la Versión 3](../mockups/dispositivos-v3/v3/index.html)**, ordenado por etapa. Cada punto del análisis enlaza a la pantalla que le corresponde.

!!! note "Versión 3 de Dispositivos no es la Versión 003 del sistema"
    La [Versión 003](../versiones/version-003.md) es la entrega del sistema completo de este período. Esta propuesta habla de la **tercera versión del programa Dispositivos**. Si se aprueba, se ejecuta dentro de las versiones del sistema que correspondan.

---

## 1. De dónde sale

La Versión 2 se definió completa y se estimó en 827 horas. El Ministerio eligió arrancar por un recorte de 700 horas, el MVP, que puso en marcha el relevamiento de los edificios en campo y el ingreso y egreso de las personas. Durante la construcción, el MVP adelantó varias piezas de la Versión 2: el encuadre jurídico, los tipos y estados de plaza, la reserva y el préstamo, el versionado de las novedades y el configurador de formularios, entre otras. El detalle está en [«Lo que se sumó durante la construcción»](mvp-dispositivos-v2.md#lo-que-se-sumo-durante-la-construccion).

Esta propuesta toma **lo que queda** de la Versión 2. Se revisó funcionalidad por funcionalidad contra el sistema que funciona hoy, no contra el documento original, y se estimó solo lo que falta construir.

**No incluye:**

- El **stock de insumos** y el **equipo por edificio en la aplicación**, que son frentes propios de la [Versión 003](../versiones/version-003.md) con sus horas a estimar.
- La **Versión 2.2**, el análisis en curso de los nuevos pedidos de las instituciones. Su alcance y sus horas se publican cuando se acuerden.
- Lo que la propuesta de la Versión 2 ya dejaba afuera en su [sección 7](propuesta-dispositivos-v2.md#7-lo-que-queda-fuera-de-esta-version): medicación, historial clínico, recursos humanos, control de acceso físico, tablero de comando central y Línea 102.

---

## 2. Análisis funcional, etapa por etapa

Cada punto dice qué hace hoy el sistema, cómo funciona con la Versión 3, qué reglas sigue y, si depende de una definición del Ministerio, cuál es. Al final de cada punto están las pantallas del [mockup](../mockups/dispositivos-v3/v3/index.html) que lo muestran.

### Etapa 1 · El circuito completo de la persona — 130 h

Cuando esta etapa está funcionando, una persona deja de ser «un ingreso y un egreso» y pasa a tener un recorrido completo en la red: pide plaza con autorización, se traslada sin desaparecer de ningún lado, sale con permiso y se sabe si vuelve. Y las reglas que hoy son distintas en cada institución las fija el Ministerio, tipo por tipo.

*Ver el circuito completo: [de la solicitud al ingreso](../mockups/dispositivos-v3/v3/e1-f1.html)*

#### 1.1 Solicitud de ingreso con autorización previa

- **Hoy:** No existe: todo ingreso es directo, también en el CIS N.º 3 y en el Parador Nocturno, que necesitan que el programa central autorice antes.
- **Cómo funciona:**
    1. En un tipo de institución que lo exige, el operador carga una **solicitud de ingreso** para la persona, con el motivo y lo que haya a mano.
    2. El programa central la ve en su bandeja y la **autoriza, la rechaza con motivo o la devuelve pidiendo datos**.
    3. Si la autoriza, fija la **vigencia** (por ejemplo, 72 horas) y puede **reservar la plaza** para la persona en ese lapso.
    4. Cuando la persona llega, el operador la ingresa desde la solicitud autorizada: el asistente de ingreso ya trae la plaza reservada y el número de autorización.
    5. Si la vigencia se vence sin que llegue, la solicitud caduca y la plaza reservada se libera.
- **Reglas:**
    - En los tipos que la exigen, no se puede ingresar a una persona sin una solicitud autorizada y vigente. En los demás tipos el ingreso sigue siendo directo.
    - Quien carga la solicitud no puede autorizarla.
    - Una solicitud devuelta vuelve al operador con lo que falta; al completarla, vuelve a la bandeja.
    - Cada paso queda en la trazabilidad con quién, cuándo y por qué, y se ve en la línea de tiempo de la estadía.
    - Autorizar, rechazar o devolver es una capacidad del rol, que se tilda como las demás.
- **Queda para definir:** qué tipos de institución exigen autorización previa, quién la otorga y por cuánto tiempo vale.

*Ver: [bandeja del programa central](../mockups/dispositivos-v3/v3/e1-p1.html) · [ingreso desde una solicitud autorizada](../mockups/dispositivos-v3/v3/e1-p2.html)*

#### 1.2 Traslado entre dispositivos con estado en tránsito

- **Hoy:** Un traslado se registra como un egreso en el origen y un ingreso en el destino, sin vínculo entre los dos. El formulario de traslado ya se puede armar en el configurador, pero ninguna acción lo pide todavía.
- **Cómo funciona:**
    1. El operador del origen elige **Trasladar** en la estadía, indica el destino y el motivo.
    2. La estadía pasa a **en tránsito**: se ve en las dos instituciones a la vez, y la plaza de origen queda reservada.
    3. El destino ve el tránsito entrante y lo **recibe** (con plaza) o lo **rechaza** con motivo.
    4. Al recibir, se cierra la estadía en el origen, se abre la nueva en el destino con el mismo legajo y la plaza de origen se libera.
    5. Si el destino rechaza, o el plazo se vence, la persona vuelve a figurar alojada en el origen y se avisa a quien la trasladaba.
- **Reglas:**
    - Una persona en tránsito nunca figura alojada en dos lugares. El origen no puede egresarla ni trasladarla de nuevo mientras dure el tránsito.
    - El plazo del tránsito lo configura el Ministerio; pasado el plazo, el sistema avisa en el origen y en el destino. Avisa y no cierra nada solo.
    - El destino puede recibir sin plaza: la persona queda en espera, y el origen sigue mostrándola alojada y marcada.
    - Rechazar exige motivo, y queda a la vista de los dos lados.
    - Cada paso deja su movimiento y su novedad en la bitácora de cada institución.

*Ver: [tránsitos entrantes y lo que ve el origen](../mockups/dispositivos-v3/v3/e1-p3.html)*

#### 1.3 Estadía ambulatoria

- **Hoy:** No existe. Cada persona tiene una sola estadía abierta en toda la red, y el asistente de ingreso obliga a resolver si ya figura alojada en otro lugar. Abordaje Psicosocial, que sigue a personas sin darles plaza, no tiene dónde registrarlo.
- **Cómo funciona:**
    1. En un tipo que lo permite, el operador abre un **seguimiento ambulatorio** para la persona: sin plaza, con un referente.
    2. Durante el seguimiento se cargan contactos y novedades, igual que en cualquier estadía.
    3. Si la persona después necesita alojamiento, se la ingresa en una institución residencial **sin cerrar el seguimiento**: las dos conviven.
    4. El seguimiento se cierra con motivo cuando termina, o cuando el referente lo da de baja.
- **Reglas:**
    - Una persona puede tener **un seguimiento ambulatorio y una estadía residencial** a la vez. No puede tener dos residenciales.
    - El seguimiento no ocupa plaza ni cuenta en el censo de alojados; tiene su propia cuenta de personas en seguimiento.
    - El asistente de ingreso lo muestra como dato —«compatible con alojarla»— y no como freno.
    - En el legajo ciudadano se ven los dos, con su estado.
- **Queda para definir:** la regla de una sola plaza por persona en toda la red, con esta excepción, que la v2 dejó como decisión por defecto a confirmar.

*Ver: [estadía ambulatoria](../mockups/dispositivos-v3/v3/e1-p4.html)*

#### 1.4 Permiso de salida

- **Hoy:** No existe. La bitácora tiene reservado un tipo «Permiso», pero nada lo genera: hoy una salida transitoria hay que anotarla como novedad suelta, y el sistema no sabe que la persona no está.
- **Cómo funciona:**
    1. El operador elige **Permiso de salida** en la estadía, con el motivo y la **fecha y hora de regreso previsto**.
    2. La persona pasa a figurar **con permiso de salida**: sigue alojada y su plaza queda guardada, pero no cuenta como presente en el censo de esa noche.
    3. Cuando regresa, el operador registra el **regreso** con la hora real.
    4. Si pasa la hora prevista y no volvió, el sistema **avisa** al turno y al responsable.
- **Reglas:**
    - La plaza sigue siendo de la persona durante el permiso. Se puede prestar (ver 1.7) y vuelve a ella al regresar.
    - El permiso vencido avisa; no da de baja a nadie. Si no vuelve, el operador decide si es un egreso por abandono.
    - El censo del turno cuenta las personas con permiso de salida aparte de las presentes.
    - La salida y el regreso generan sus novedades en la bitácora y quedan en la línea de tiempo.
    - No se puede egresar a una persona con permiso abierto sin registrar antes su regreso o su baja.

*Ver: [permiso de salida](../mockups/dispositivos-v3/v3/e1-p5.html)*

#### 1.5 Ingreso excepcional sobre la capacidad

- **Hoy:** No existe. Si el tipo maneja plazas, el ingreso se hace sobre una plaza libre; si no hay ninguna, no se puede ingresar a la persona.
- **Cómo funciona:**
    1. En el paso de la plaza, cuando no queda ninguna libre, además de «Sin plaza» aparece **Ingreso excepcional**.
    2. Al elegirlo, el sistema pide **quién lo autoriza** y **el motivo**.
    3. La persona ingresa sin plaza asignada, marcada como excepcional, y la institución muestra que está por encima de su capacidad.
    4. Cuando se libera una plaza, el operador puede asignársela a quien ingresó de forma excepcional.
- **Reglas:**
    - El sistema avisa y **no bloquea**: la institución decide, y el aviso de ocupación crítica queda a la vista.
    - Sin autorizante y sin motivo, no se confirma el ingreso excepcional.
    - La autorización queda en la trazabilidad y se ve en la ficha de la estadía.
    - La capacidad se mide por plazas operativas: el excedente figura como tal en el tablero y el censo, sin tocar el número de plazas.
- **Queda para definir:** quién autoriza un ingreso por encima de la capacidad y hasta qué límite.

*Ver: [paso de la plaza con ingreso excepcional](../mockups/dispositivos-v3/v3/e1-p2.html)*

#### 1.6 Aviso de reingreso al ingresar

- **Hoy:** El detalle de la estadía lleva una marca de «Reingreso», pero el operador se entera después de haber ingresado a la persona, no mientras la ingresa.
- **Cómo funciona:**
    1. Al buscar a la persona en el asistente de ingreso, el sistema revisa **toda la red**.
    2. Si hay estadías anteriores cerradas, muestra un aviso en el paso de la plaza: dónde, cuándo y con qué motivo de egreso.
    3. El operador sigue con el ingreso; la estadía nueva queda marcada como reingreso.
- **Reglas:**
    - Es un aviso y nunca un freno.
    - El aviso solo cuenta lo que el rol del operador puede ver: de las instituciones fuera de su alcance dice que hay un antecedente, sin detalle.
    - El último motivo de egreso se muestra, porque a veces condiciona el nuevo ingreso (por ejemplo, un egreso por abandono).

*Ver: [aviso de reingreso en el ingreso](../mockups/dispositivos-v3/v3/e1-p2.html)*

#### 1.7 Préstamo de plaza entre residentes

- **Hoy:** Se puede prestar una plaza **libre** por 12 o 24 horas. No se puede prestar la de una persona alojada que está ausente, que es lo que pasa durante un permiso.
- **Cómo funciona:**
    1. Una plaza cuyo titular está con permiso de salida (o ausente) se ofrece como **prestable**.
    2. El operador elige a quién se la presta, entre los residentes de la institución, y por cuánto: 12 o 24 horas.
    3. La persona que recibe la plaza figura en ella durante el préstamo; **el titular conserva su vínculo** con la plaza.
    4. Al vencer el préstamo, o cuando el titular vuelve, la plaza vuelve a él y se avisa a quien la tenía prestada.
- **Reglas:**
    - El titular nunca pierde su plaza por un préstamo.
    - Un préstamo vencido sin devolución avisa; no desaloja a nadie por sí solo.
    - Solo se presta en los tipos que lo permiten.
    - La plaza prestada se ve como tal en el mapa, con titular y prestatario, y queda en la bitácora.
- **Queda para definir:** si el préstamo es de 12 o de 24 horas, y si la plaza prestada cuenta como disponible.

*Ver: [préstamo entre residentes](../mockups/dispositivos-v3/v3/e1-p6.html)*

#### 1.8 Reglas por tipo de institución

- **Hoy:** Cada tipo ya define qué tipos de plaza admite, si exige plaza al ingresar y sus umbrales de ocupación. Los motivos de egreso son una lista única para todos los tipos, y las demás reglas (autorización previa, préstamo, límite de permanencia) no existen.
- **Cómo funciona:**
    1. El Ministerio abre un tipo de institución en la configuración y completa sus reglas: si **exige autorización previa**, si **permite préstamo**, si admite **seguimiento ambulatorio**, el **límite de permanencia** y los **motivos de egreso** propios.
    2. Desde ese momento, las pantallas de todas las instituciones de ese tipo se comportan según esas reglas.
    3. Cambiar una regla alcanza a lo que se registre desde entonces; lo anterior no se reescribe.
- **Reglas:**
    - Sin desarrollo: todo se cambia desde la pantalla de configuración del tipo.
    - El límite de permanencia, por ejemplo las 48 horas de UPI y ECA cuando el ingreso viene de una medida judicial, **avisa** al llegar; no egresa a nadie.
    - Los motivos de egreso del tipo reemplazan a la lista general; un motivo ya usado no se borra, se da de baja.
    - Cada cambio de regla queda con quién y cuándo.
- **Queda para definir:** qué tipos exigen autorización previa y por cuánto vale; la regla del préstamo.

*Ver: [reglas del tipo de institución](../mockups/dispositivos-v3/v3/e1-p7.html)*

#### 1.9 Separación de funciones

- **Hoy:** No existe para los movimientos de las personas. Existe la capacidad de validar una institución recién creada, y ningún movimiento tiene un paso de validación.
- **Cómo funciona:**
    1. Los movimientos que el Ministerio defina como validables —por ejemplo, un ingreso excepcional o un traslado— quedan **pendientes de validación** al registrarse.
    2. Otra persona, con la capacidad de validar, los revisa y los **valida o los observa**.
    3. Al validar, el movimiento queda firme; al observar, vuelve a quien lo registró con el comentario.
- **Reglas:**
    - **Quien registra un movimiento no puede validarlo.** Lo rechaza el sistema, no depende del criterio de nadie; el botón se ve desactivado y dice por qué.
    - Lo pendiente de validar cuenta y se ve; no frena la operación de la persona.
    - Se registran quién registró, quién validó y cuándo.

*Ver: [validación de movimientos](../mockups/dispositivos-v3/v3/e1-p8.html)*

### Etapa 2 · Formularios, información sensible y turno — 108 h

Cuando esta etapa está funcionando, los formularios que el Ministerio arma se piden solos en cada momento del circuito, la información delicada de las personas la lee solo quien corresponde y queda registrado quién la leyó, y el cambio de turno deja de ser un cuaderno: se entrega, se recibe y queda constancia.

#### 2.1 Formularios conectados a todo el circuito

- **Hoy:** El configurador ya permite armar el formulario de la asignación de plaza, el de las novedades del turno y el del traslado, además de los propios. Se piden solos el de **ingreso** y el de **egreso**; los otros se pueden armar pero ninguna acción los llama.
- **Cómo funciona:**
    1. El Ministerio arma el formulario de un momento en la configuración del tipo, como hoy.
    2. Cuando el operador **asigna o cambia una plaza**, el sistema pide el formulario de asignación de plaza antes de confirmar.
    3. Cuando **carga una novedad del turno** o **cierra el turno**, pide el formulario de novedades.
    4. Cuando **traslada** a una persona, pide el formulario de traslado.
    5. Lo respondido queda en la ficha de la persona, con la versión del formulario que se usó, y se ve en la solapa correspondiente.
- **Reglas:**
    - Si el tipo no armó el formulario de un momento, la acción sigue como hasta ahora, sin pedir nada.
    - Los campos obligatorios bloquean la acción; los opcionales no.
    - Cambiar el formulario después no reescribe lo ya respondido: cada respuesta guarda la versión con la que se cargó.
    - Un formulario propio, sin momento asignado, se completa desde la ficha de la persona.

*Ver: [traslado y asignación de plaza con su formulario](../mockups/dispositivos-v3/v3/e2-p1.html)*

#### 2.2 Niveles de sensibilidad por sección

- **Hoy:** No existe. Todo el que ve la estadía de una persona ve todas sus secciones, sin distinción.
- **Cómo funciona:**
    1. Al armar un formulario, el Ministerio marca cada sección con un nivel: **general, social, salud, psicosocial o judicial**.
    2. En cada rol se tilda qué niveles puede leer, como cualquier otra capacidad.
    3. Quien **no tiene el nivel** ve que la sección existe, cuánto está completa y qué equipo la completa, pero no su contenido.
    4. Quien **sí lo tiene** debe confirmar la lectura al abrir la sección, y esa confirmación se registra.
    5. Dentro de las secciones sensibles, el copiado y la exportación quedan bloqueados y el contenido lleva una marca de agua con el usuario y la hora.
- **Reglas:**
    - Ocultar no alcanza: la verificación se hace en cada pantalla y en cada pedido al sistema.
    - El registro de lectura guarda quién, qué sección, de qué persona y cuándo, **cada vez** que se abre.
    - Una captura de pantalla no se puede impedir en ningún sistema web; la protección es el permiso, el aviso, el bloqueo de copia, la marca de agua y la auditoría.
    - La sensibilidad es independiente del alcance: ver una institución no da acceso a lo sensible de sus personas.
    - Una sección sin nivel declarado es general.
- **Queda para definir:** qué roles ven cada nivel y qué secciones de cada formulario corresponden a cada nivel.

*Ver: [niveles por sección](../mockups/dispositivos-v3/v3/e2-p2.html) · [sección bloqueada y aviso de lectura](../mockups/dispositivos-v3/v3/e2-p3.html)*

#### 2.3 Lectura, impresión y exportación de los formularios

- **Hoy:** La ficha de la estadía muestra lo respondido en los formularios de ingreso y egreso. No se puede imprimir ni exportar un formulario, y no hay distinción por sensibilidad.
- **Cómo funciona:**
    1. Desde la ficha de la persona, el operador elige **Imprimir** o **Exportar**.
    2. El sistema arma el documento con las secciones que el rol puede leer; las otras se listan como «no incluida: requiere nivel salud».
    3. Cada página lleva la marca de agua con el usuario, la fecha y la hora.
    4. La salida queda registrada: quién la sacó, de qué persona, qué secciones y cuándo.
- **Reglas:**
    - Las secciones sensibles solo salen con el nivel correspondiente; sin él, no hay forma de exportarlas.
    - Imprimir o exportar una sección sensible repite la confirmación de lectura.
    - El documento no incluye lo que el rol no ve, ni siquiera como encabezado vacío con datos.

*Ver: [impresión y exportación de la ficha](../mockups/dispositivos-v3/v3/e2-p4.html)*

#### 2.4 Pase de guardia

- **Hoy:** La bitácora tiene turnos, novedades que se agregan y no se pisan, y el censo calculado. No existe el acto de entregar el turno: la bitácora no sabe quién entregó ni quién recibió.
- **Cómo funciona:**
    1. Al terminar el turno, el responsable elige **Cerrar turno**.
    2. El sistema le muestra el **censo** del turno y le pide su **resumen** y lo **pendiente** para el que sigue.
    3. Al confirmar, el turno queda cerrado y el pase queda como una entrada de la bitácora.
    4. El responsable del turno siguiente ve el pase **como primera cosa** al entrar y lo **recibe**.
    5. Queda constancia de quién entregó, quién recibió y a qué hora.
- **Reglas:**
    - Los tipos de novedad que el Ministerio defina como obligatorios deben estar cargados para poder cerrar.
    - Un turno sin cerrar al terminar su horario avisa; no se cierra solo.
    - Un turno cerrado no se reabre: lo que falte se carga como novedad nueva en el turno siguiente o se regulariza (ver 2.5).
    - Lo pendiente de un pase sin recibir sigue a la vista del responsable de la institución.
- **Queda para definir:** qué tipos de novedad son obligatorios en el pase de guardia.

*Ver: [cierre del turno y recepción del pase](../mockups/dispositivos-v3/v3/e2-p5.html)*

#### 2.5 Regularización de días anteriores

- **Hoy:** Solo se puede cargar o corregir una novedad dentro del turno en curso. Lo que pasó en un turno anterior no se puede cargar.
- **Cómo funciona:**
    1. Quien tiene la capacidad de regularizar elige un día anterior dentro de la **ventana configurable** y el turno que corresponda.
    2. Carga la novedad como cualquier otra, con la fecha y el turno en que ocurrió.
    3. La novedad queda marcada **«cargada fuera de término»**, con quién la cargó y cuándo.
- **Reglas:**
    - Pasada la ventana, no se puede cargar; hay que pedirle al programa central que lo resuelva.
    - La marca de fuera de término no se saca y se ve en la bitácora, en el censo y en la línea de tiempo.
    - La regularización agrega, no pisa: lo ya cargado de ese turno se conserva.
    - Cargar fuera de término es una capacidad aparte de cargar novedades.
- **Queda para definir:** cuántos días se aceptan para regularizar.

*Ver: [regularización de un día anterior](../mockups/dispositivos-v3/v3/e2-p6.html)*

#### 2.6 Tipos de novedad configurables

- **Hoy:** Los tipos de novedad son una lista fija: general, incidente, visita, salud, alimentos, limpieza y mantenimiento. Cambiarla requiere desarrollo.
- **Cómo funciona:**
    1. El Ministerio abre el tipo de institución y entra en el catálogo de tipos de novedad.
    2. Agrega, renombra, ordena o da de baja tipos, y marca cuáles son **obligatorios en el pase de guardia**.
    3. Las instituciones de ese tipo ven la lista nueva al cargar la próxima novedad.
- **Reglas:**
    - Un tipo con novedades cargadas no se borra: se da de baja y deja de ofrecerse.
    - Los tipos que genera el sistema —ingreso, egreso, movimiento, permiso y pase— no se pueden quitar ni renombrar.
    - Cada tipo puede tener su propio color para distinguirlo en la bitácora.
    - Los cambios quedan con quién y cuándo.

*Ver: [catálogo de tipos de novedad](../mockups/dispositivos-v3/v3/e2-p7.html)*

#### 2.7 Alcance por subsecretaría

- **Hoy:** El acceso a una institución se da por Equipo (el rol se asigna a una o varias instituciones, o a algunos de sus edificios) o por la capacidad de ver todas en solo lectura. Cada institución ya tiene cargada su subsecretaría, pero no se usa para dar acceso.
- **Cómo funciona:**
    1. Al armar un rol, se elige el nivel de alcance: **institución**, **subsecretaría** o **total**.
    2. Con alcance de subsecretaría se elige cuál. El rol ve desde ese momento todas las instituciones de ella y ninguna de otra.
    3. Si una institución se crea o cambia de subsecretaría, el acceso se actualiza solo.
- **Reglas:**
    - El programa central sigue con alcance por institución, con las que se le asignen, aunque sean de subsecretarías distintas.
    - El alcance por subsecretaría no da acceso a lo sensible: eso lo da el nivel (ver 2.2).
    - Un rol con capacidades operativas sin alcance cargado no ve ninguna institución.

*Ver: [rol con alcance por subsecretaría](../mockups/dispositivos-v3/v3/e2-p8.html)*

### Etapa 3 · La red y la conducción — 97 h

Con esta etapa, quien conduce el programa deja de armar la foto de la red llamando institución por institución: ve dónde hay plazas, quién espera, qué derivaciones están trabadas y qué se está venciendo, todo acotado a lo que le corresponde ver, y puede sacarlo en un archivo.

#### 3.1 Lista de espera de cada institución

- **Hoy:** No existe: el sistema no tiene espera para Dispositivos. Cuando una institución no tiene plaza, la persona queda fuera del sistema o anotada en un papel.
- **Cómo funciona:**
    1. El equipo de la institución anota a la persona en la espera: motivo, origen (ingreso directo, derivación, traslado) y, si corresponde, la medida judicial.
    2. El sistema le calcula la prioridad con los criterios que el Ministerio configuró (medida judicial, edad, riesgo) y la ubica en la lista. Ejemplo: una adolescente de 15 años con medida judicial pasa adelante de un adulto sin ella en la UPI.
    3. Cuando se libera una plaza, el sistema **sugiere** a quién le toca y avisa al responsable de la institución.
    4. Una persona del equipo revisa la sugerencia y **promueve**, o elige a otra y deja el motivo.
    5. Al promover, se abre el ingreso normal con la plaza reservada para esa persona.
- **Reglas:**
    - El sistema nunca promueve solo: sugerir es una cosa y decidir es otra, y la decisión queda con nombre y fecha.
    - Si el equipo saltea a quien el sistema sugirió, tiene que escribir el motivo.
    - Una persona no puede esperar dos veces en la misma institución, y si ya está alojada en la red el sistema lo avisa al anotarla.
    - Cada cambio de posición, cada promoción y cada baja de la espera quedan en el historial de la persona.
    - Cada institución ve solo su espera; quien conduce la red ve la de todas las que tiene a su alcance.
- **Queda para definir:** el peso de cada criterio y su orden (por ejemplo, si la medida judicial siempre pasa por encima de la edad), y desde cuántos días de espera se considera «prolongada».

*Ver: [lista de espera](../mockups/dispositivos-v3/v3/e3-p1.html) · [criterios de prioridad](../mockups/dispositivos-v3/v3/e3-p2.html)*

#### 3.2 Derivaciones entre instituciones y a organismos externos

- **Hoy:** Existe solo para Emergencia: la mesa deriva a una familia a una institución, que acepta, rechaza con motivo o deja vencer. Entre instituciones, o hacia un hospital o un juzgado, no hay derivación: se resuelve fuera del sistema.
- **Cómo funciona:**
    1. Quien deriva elige el destino —otra institución del programa o un organismo externo—, escribe el motivo y marca la urgencia. Antes de elegir ve dónde hay plazas (punto 3.3).
    2. La derivación le llega a la institución de destino con un plazo para responder. Ejemplo: CIS N.º 3 deriva a un adulto al Parador Nocturno con 48 horas de plazo.
    3. El destino **acepta**, o **rechaza escribiendo el motivo**. Si no responde, vence.
    4. Si acepta, se abre sola la solicitud de ingreso o la estadía que corresponda al tipo de institución, con los datos ya cargados.
    5. Si rechaza o vence, quien derivó recibe el aviso y decide el paso siguiente.
    6. En un organismo externo, quien deriva registra la respuesta que le comunican y cierra la derivación.
- **Reglas:**
    - Derivar no reserva plaza: la reserva el destino al aceptar, y la plaza reservada tiene su propio vencimiento.
    - Una persona tiene una sola derivación abierta a la vez.
    - Rechazar sin motivo no se puede; el motivo lo ve quien derivó y quien conduce la red.
    - Los avisos de «por vencer» y «vencida» le llegan a las dos puntas.
    - Todo el recorrido queda en el historial de la persona, con quién hizo cada paso y cuándo.
- **Queda para definir:** si la derivación a un organismo externo (hospital, juzgado) se registra como destino de egreso o como una derivación con seguimiento (pendiente 11 de la reunión de arranque), y el plazo de respuesta por tipo de institución.

*Ver: [derivaciones recibidas](../mockups/dispositivos-v3/v3/e3-p3.html) · [circuito de la derivación](../mockups/dispositivos-v3/v3/e3-f1.html)*

#### 3.3 Plazas disponibles en la red

- **Hoy:** Cada institución muestra sus plazas libres en su propio mapa. No hay una vista que junte las de toda la red; Emergencia sí muestra las camas cercanas, pero solo a su mesa.
- **Cómo funciona:**
    1. Quien va a derivar o a decidir una espera abre «Dónde hay plazas».
    2. Filtra por tipo de institución, sector (por ejemplo, mujeres o niñez) y localidad.
    3. El sistema lista las instituciones con plazas disponibles ahora, cuántas hay y de qué tipo.
    4. Desde cada fila puede iniciar la derivación o anotar a la persona en la espera de esa institución.
- **Reglas:**
    - Cuenta como disponible la plaza operativa que no está ocupada ni reservada; las prestadas se muestran aparte.
    - Es solo lectura: ver las plazas de otra institución no permite ver a quién aloja.
    - Las plazas libres se ven en toda la red, para poder derivar; todo lo demás se limita al alcance de quien mira.
    - Las cifras salen del mismo cálculo que usa el tablero, así que no pueden diferir.
- **Queda para definir:** si las plazas prestadas cuentan como disponibles (pendiente 4 de la reunión de arranque).

*Ver: [dónde hay plazas](../mockups/dispositivos-v3/v3/e3-p4.html)*

#### 3.4 Tablero de la red

- **Hoy:** No existe: no hay una pantalla de conducción. El sistema calcula la ocupación y la disponibilidad de cada institución y las muestra en su detalle, pero nadie las ve juntas.
- **Cómo funciona:**
    1. El director, la supervisora o el administrador entran al tablero y ven su alcance: una institución, una subsecretaría o toda la red.
    2. Arriba ven la capacidad, la ocupación, lo disponible y los avisos activos; abajo, la ocupación por institución con su estado (normal, exigida o crítica).
    3. Filtran por subsecretaría, tipo, localidad y período.
    4. Ven también los ingresos y egresos del período, la permanencia promedio y los alojados por sector.
    5. Exportan lo que están viendo, con los filtros aplicados.
- **Reglas:**
    - Las instituciones sin plazas, como Mírame/Vedia, muestran las personas en seguimiento y no un porcentaje de ocupación.
    - Los números se calculan en el momento a partir de las estadías y las plazas: nadie los carga a mano.
    - Cada persona ve solo lo que está dentro de su alcance, y los totales se recalculan sobre ese recorte.
    - Los estados usan el vocabulario operativo (normal, exigida, crítica) y no el nombre del color.
- **Queda para definir:** los términos del vocabulario de ocupación, que el área de Salud tiene que confirmar (pendiente 12 de la reunión de arranque).

*Ver: [tablero de la red](../mockups/dispositivos-v3/v3/e3-p5.html)*

#### 3.5 Avisos configurables por regla

- **Hoy:** Hay seis avisos que se calculan solos y se ven en el detalle de la institución: préstamo o reserva vencida, reserva abierta hace más de siete días, plazas fuera de servicio, edificio crítico, relevamiento vencido e institución sin turnos. Los plazos vienen fijos; nadie los puede cambiar.
- **Cómo funciona:**
    1. El Ministerio abre la configuración de avisos y ve la lista de reglas: permanencia excedida, turno sin cerrar, traslado vencido, documentación vencida, formulario incompleto y espera prolongada, además de las seis que ya existen.
    2. Para cada regla define el plazo, la severidad y a quién avisa. Ejemplo: permanencia mayor a 48 horas en UPI y ECA, avisa a la supervisora y al coordinador.
    3. Puede apagar una regla o ajustarla por tipo de institución.
    4. El aviso aparece en el detalle de la institución y en el tablero, con el enlace a la pantalla donde se resuelve.
- **Reglas:**
    - Los avisos informan y nunca bloquean: una institución con todos los avisos encendidos sigue ingresando y egresando personas.
    - Un aviso desaparece solo cuando se resuelve en su origen; no se cierra a mano.
    - Ver el aviso es de todos los que ven la institución; el enlace para resolverlo solo aparece a quien tiene permiso.
    - Cambiar una regla queda registrado: quién, cuándo y de qué valor a qué valor.
    - Cada regla nueva funciona cuando existe el dato que mira: traslado vencido, turno sin cerrar y documentación vencida dependen de las etapas 1, 2 y 4.
- **Queda para definir:** los plazos iniciales de cada regla y quién recibe cada aviso.

*Ver: [avisos configurables](../mockups/dispositivos-v3/v3/e3-p6.html)*

#### 3.6 Reportes exportables

- **Hoy:** Solo se exporta el padrón de instituciones, en CSV o Excel, con los mismos filtros del listado.
- **Cómo funciona:**
    1. Quien necesita un reporte entra a Reportes y elige uno: ocupación, movimientos, censo diario, bitácora, lista de espera o derivaciones.
    2. Elige el período y los filtros (institución, tipo, localidad).
    3. El sistema muestra una vista previa con las primeras filas y el alcance aplicado.
    4. Descarga el archivo en CSV o Excel.
    5. Queda registrado quién exportó qué, cuándo y con qué filtros.
- **Reglas:**
    - Cada reporte sale acotado al alcance de quien lo pide: dos personas con alcances distintos descargan archivos distintos.
    - Los datos sensibles de las personas (salud, judicial) salen solo si quien lo pide tiene el nivel correspondiente; si no, la columna sale vacía y marcada.
    - Los reportes grandes se arman por tandas, para que no se corten.
    - Ningún reporte permite cambiar datos.
- **Queda para definir:** qué roles pueden exportar listados con nombre de persona y cuáles solo cifras agregadas.

*Ver: [reportes exportables](../mockups/dispositivos-v3/v3/e3-p7.html)*

#### 3.7 Importador con pantalla propia

- **Hoy:** Existe un importador de instituciones por línea de comandos, que lo corre el equipo técnico con un archivo normalizado. No carga sectores, plazas ni personas, y no tiene pantalla.
- **Cómo funciona:**
    1. El administrador baja la plantilla, la completa con instituciones, sectores, plazas y, si quiere, las personas alojadas hoy, y la sube.
    2. El sistema revisa el archivo **sin guardar nada** y muestra el resultado: cuántas filas están bien, cuáles tienen error y cuáles repiten una institución ya cargada.
    3. El administrador corrige el archivo o decide qué hacer con las repetidas.
    4. Confirma, y recién entonces se carga todo junto.
    5. Lo cargado queda con el nivel de confianza «migrado», con la fuente, la fecha y quien lo cargó. El equipo territorial lo verifica en campo y pasa a «verificado».
- **Reglas:**
    - Si hay errores, el sistema explica fila por fila qué falta; no carga una parte y deja la otra.
    - Una institución con un código que ya existe no se pisa: se marca y se decide.
    - Las personas alojadas se buscan por documento en el legajo ciudadano; la que no está se informa, no se crea sola.
    - La carga se puede deshacer completa mientras no se haya trabajado sobre lo cargado.
    - Quedan registrados el archivo, quién lo subió y el resultado.

*Ver: [carga del archivo](../mockups/dispositivos-v3/v3/e3-p8.html) · [resultado de la revisión](../mockups/dispositivos-v3/v3/e3-p9.html)*

#### 3.8 Exportación de la auditoría

- **Hoy:** Cada institución guarda un historial inmutable de lo actuado, que se lee en pantalla en la solapa Historial. No se puede sacar en un archivo ni ver el de toda la red junto.
- **Cómo funciona:**
    1. Una persona autorizada del Ministerio entra a la auditoría del programa.
    2. Filtra por período, institución, tipo de acción (ingreso, egreso, traslado, cambio de formulario, exportación) o usuario.
    3. Ve cada registro con su antes y su después, escrito para que lo entienda un operador y no un técnico.
    4. Exporta el resultado en CSV o Excel.
    5. La exportación misma queda registrada en la auditoría.
- **Reglas:**
    - El historial no se edita ni se borra, ni siquiera por quien administra el programa.
    - Solo la ven los roles con permiso explícito sobre la auditoría.
    - El contenido de las secciones sensibles no aparece: el registro dice que se leyó o se cambió, no qué decía.
    - El archivo lleva en el encabezado quién lo pidió, cuándo y con qué filtros.

*Ver: [auditoría del programa](../mockups/dispositivos-v3/v3/e3-p10.html)*

### Etapa 4 · La institución y el edificio — 114 h

Cuando esta etapa está funcionando, el legajo de cada institución dice qué papeles tiene en regla y de dónde salió cada dato, y el edificio deja de ser solo una dirección: se sabe de quién es, qué servicios tiene, cuándo se lo relevó y qué se paga por él. Los vencimientos avisan solos y escalan cuando nadie actúa.

#### 4.1 Documentación de la institución con vigencia

- **Hoy:** el legajo tiene las solapas Datos, Estadías, Equipo e Historial. Se pueden adjuntar archivos en el formulario del alta, pero no hay una solapa de documentación, ni fecha de vigencia, ni aviso.
- **Cómo funciona:**
  1. El responsable institucional o el coordinador abre la solapa **Documentación** del legajo y sube cada documento (habilitación, personería, contrato, seguro, informe bromatológico).
  2. Indica de qué tipo es y hasta cuándo vale.
  3. El sistema muestra cada documento como **vigente**, **por vencer** (30 días antes) o **vencido**.
  4. A los 30 días del vencimiento avisa al responsable y al coordinador, dentro del sistema y por correo.
  5. Cuando se sube la renovación, el documento anterior queda en el historial y el aviso se apaga.
- **Reglas:**
  - Los tipos de documento que se piden los define el Ministerio para cada tipo de institución.
  - Un documento vencido **avisa y queda marcado en el legajo; no bloquea** el ingreso de personas.
  - Nunca se borra un documento: se reemplaza y el anterior queda con su fecha.
  - Cada carga, reemplazo y baja deja constancia de quién y cuándo.
  - Un documento sin fecha de vigencia se acepta solo si el tipo lo permite (por ejemplo, una escritura).
- **Queda para definir:** qué documentos exige cada tipo de institución y con cuántos días de anticipación se avisa en cada caso.

*Ver: [solapa Documentación](../mockups/dispositivos-v3/v3/e4-p1.html)*

#### 4.2 Inauguración pendiente y suspensión, con reactivación

- **Hoy:** una institución pasa por Borrador, Pendiente de validación, Activo, Observado o Rechazado, y después puede inactivarse o cerrarse. Cerrar se rechaza si hay personas alojadas, reservas o derivaciones en curso; inactivar se rechaza con personas alojadas, derivaciones en curso o reservas de derivación, y libera las reservas comunes y los préstamos. No existe un estado para la institución que está lista pero todavía no abrió, ni uno que suspenda los ingresos y conserve a quienes ya están adentro.
- **Cómo funciona:**
  1. Una institución validada que todavía no abrió queda en **inauguración pendiente**: tiene legajo, edificio y plazas, pero no admite ingresos ni aparece como disponible para derivaciones.
  2. El día que abre, el coordinador la pasa a **activa** indicando la fecha de apertura real.
  3. Para **suspender**, el coordinador elige el motivo (refacción, falta de personal, orden judicial, otro) y, si lo sabe, la fecha prevista de vuelta.
  4. Mientras está suspendida **no admite ingresos nuevos, pero conserva a las personas alojadas**, que siguen con su estadía, su bitácora y sus plazas.
  5. Para **reactivar**, el coordinador confirma y la institución vuelve a admitir ingresos.
- **Reglas:**
  - Inauguración pendiente y suspendida no cuentan como plazas disponibles en el tablero ni en las derivaciones.
  - Suspender no obliga a egresar a nadie; cerrar sí, con el asistente que ya existe.
  - La suspensión exige motivo, y reactivar exige confirmación; ambos quedan en el historial.
  - Si pasa la fecha prevista de vuelta y la institución sigue suspendida, avisa al coordinador.
  - Una institución en inauguración pendiente que lleva más de 90 días sin abrir también avisa.

*Ver: [flujo de estados](../mockups/dispositivos-v3/v3/e4-f1.html) · [institución suspendida](../mockups/dispositivos-v3/v3/e4-p2.html)*

#### 4.3 Fusión de instituciones repetidas

- **Hoy:** al dar de alta, el sistema avisa si ya hay una institución con el mismo código, un nombre parecido o la misma localidad. Si el duplicado igual se cargó, no hay forma de unir las dos fichas.
- **Cómo funciona:**
  1. El administrador elige las dos fichas repetidas desde el listado o desde el aviso del alta.
  2. El sistema las muestra **lado a lado**, campo por campo, y marca las diferencias.
  3. El administrador elige cuál queda como principal y, para cada dato distinto, cuál valor se conserva.
  4. El sistema muestra todo lo que se va a mover: personas alojadas, estadías, sectores y plazas, edificios, documentación, equipo e historial.
  5. Al confirmar, la ficha repetida pasa a «unida a…» y todo queda bajo la principal.
- **Reglas:**
  - Solo el administrador superior puede fusionar.
  - Si las dos fichas tienen personas alojadas en la misma plaza o un sector con el mismo nombre, el sistema pide resolverlo antes de unir.
  - La ficha repetida **no se borra**: queda consultable y apunta a la principal.
  - Una fusión no se deshace desde la pantalla; por eso pide una segunda confirmación.
  - Queda constancia de qué se unió, quién lo hizo, cuándo y qué valor se eligió en cada diferencia.

*Ver: [fusión de instituciones](../mockups/dispositivos-v3/v3/e4-p3.html)*

#### 4.4 Servicios que brinda y procedencia del dato

- **Hoy:** el legajo muestra el tipo de institución y, cuando el dato vino de una carga inicial, la «procedencia del padrón» (fuente, fecha y responsable). No hay un listado de servicios que brinda y no se registra el nivel de confianza.
- **Cómo funciona:**
  1. En el legajo, el responsable marca **qué servicios brinda** la institución (alojamiento, comida, higiene, atención psicosocial, orientación, otros), con los horarios si corresponde.
  2. Cada dato importante del legajo —domicilio, responsable, capacidad, servicios— guarda de dónde salió: **fuente, fecha, responsable de la carga y nivel de confianza** (verificado en campo, declarado por la institución, migrado sin verificar).
  3. Un dato modificado a mano pasa a figurar con la fuente y el responsable de esa edición.
  4. El legajo muestra una marca junto a cada dato y un resumen de cuántos están verificados.
  5. Los reportes distinguen lo verificado de lo migrado.
- **Reglas:**
  - Un dato migrado que nadie verificó **nunca se muestra como oficial** en un reporte.
  - Verificar un dato lo hace una persona distinta de la que lo cargó.
  - Los servicios que brinda alimentan el buscador y los filtros del listado.
  - Cambiar la fuente o el nivel de confianza queda en el historial.
  - Una institución sin servicios cargados se puede guardar, pero el legajo lo marca como incompleto.
- **Queda para definir:** la lista de servicios y los niveles de confianza que quiere usar el Ministerio.

*Ver: [servicios y procedencia](../mockups/dispositivos-v3/v3/e4-p4.html)*

#### 4.5 Infraestructura: tenencia, servicios y plano

- **Hoy:** el edificio tiene domicilio, ubicación en el mapa, las instituciones que lo ocupan y sus sectores. El legajo registra de quién es el inmueble (titularidad), pero no **cómo lo usa** la institución (propio, alquilado, comodato…), ni qué servicios tiene, ni el plano.
- **Cómo funciona:**
  1. En el edificio se abre la solapa **Infraestructura**.
  2. Se carga la **tenencia**: propio, alquilado, comodato, donado o mixto, con el propietario y el vencimiento del contrato cuando corresponde.
  3. Se marcan los **servicios disponibles**: luz, agua de red o fuente alternativa (pozo, acarreo, cisterna), internet y señal de celular.
  4. Se sube el **plano o layout** del edificio y se indica si está **en obra**.
  5. El sistema guarda quién lo actualizó y cuándo; los datos son del edificio, así que los ven todas las instituciones que lo comparten.
- **Reglas:**
  - Los datos son del edificio, no de cada institución: se cargan una sola vez.
  - La tenencia «mixto» exige aclarar qué parte es de cada tipo.
  - Marcar un edificio «en obra» acorta el plazo de relevamiento (ver 4.6).
  - Cada cambio queda en el historial del edificio, con fecha y responsable.
  - Un servicio «no disponible» avisa al coordinador si el tipo de institución lo necesita (por ejemplo, agua en un alojamiento).
- **Queda para definir:** si Merenderos usa esta solapa o una versión reducida, porque su marco edilicio es distinto.

*Ver: [solapa Infraestructura del edificio](../mockups/dispositivos-v3/v3/e4-p5.html)*

#### 4.6 Vencimiento automático del relevamiento y «Relevar ya»

- **Hoy:** el coordinador fija el vencimiento al crear cada relevamiento. El aviso «Relevamiento edilicio vencido» se ve dentro del sistema y no bloquea nada. No hay plazo automático, ni aviso por correo, ni forma de forzar un relevamiento.
- **Cómo funciona:**
  1. El plazo corre desde el último relevamiento realizado: **seis meses** en condiciones normales, **un mes** si el edificio está en obra.
  2. Treinta días antes del vencimiento el edificio figura «por vencer» y el sistema avisa al coordinador por correo y en pantalla.
  3. Si el plazo vence sin relevamiento, el aviso se repite y el edificio pasa a «vencido».
  4. El administrador superior puede apretar **«Relevar ya»** para forzar un relevamiento inmediato ante un reclamo puntual, sin esperar el plazo.
  5. «Relevar ya» abre el alta del relevamiento con el edificio cargado; el coordinador solo elige el agente externo.
- **Reglas:**
  - El sistema **avisa y registra; nunca bloquea** la operación del edificio.
  - Un edificio sin ningún relevamiento previo se considera vencido desde que se carga.
  - El agente sigue siendo externo a la institución relevada.
  - «Relevar ya» exige un motivo, que queda en la trazabilidad.
  - Un relevamiento ya en curso no se duplica: el botón lo muestra en lugar de crear otro.

*Ver: [vencimientos y «Relevar ya»](../mockups/dispositivos-v3/v3/e4-p6.html)*

#### 4.7 Informe oficial del relevamiento

- **Hoy:** el relevamiento realizado se consulta en pantalla, con su criticidad, observaciones y fotos. No se genera un documento ni queda vinculado al legajo.
- **Cómo funciona:**
  1. El agente termina de cargar el relevamiento y el coordinador lo marca como **revisado**.
  2. Al revisarlo, el sistema genera el **informe oficial**: edificio, fecha, agente, criticidad, estado de cada rubro, observaciones y fotos, con un número correlativo.
  3. El informe queda guardado en el legajo de **cada institución** que ocupa el edificio, en la solapa Documentación.
  4. Se puede descargar en PDF para presentar ante otros organismos.
  5. Si el coordinador corrige algo después, se genera una versión nueva y la anterior queda visible.
- **Reglas:**
  - El informe solo se genera de un relevamiento revisado, y lo revisa una persona distinta de la que lo cargó.
  - Un informe emitido no se edita: se reemplaza por una versión nueva.
  - Cada versión muestra quién la generó y cuándo.
  - Las fotos del informe son las del relevamiento; no se agregan otras.
  - Quien ve el legajo de la institución ve el informe, sin pedir permiso aparte.

*Ver: [informe oficial](../mockups/dispositivos-v3/v3/e4-p7.html)*

#### 4.8 Consumos y contratos

- **Hoy:** no existe: no se registra el alquiler, la luz, el agua ni internet de una institución.
- **Cómo funciona:**
  1. En el legajo se abre la solapa **Consumos y contratos**.
  2. El responsable carga cada ítem —alquiler, luz, agua, internet— con el proveedor, el importe, el vencimiento y la periodicidad.
  3. Cuando se paga, registra el pago con la fecha y **adjunta el comprobante**.
  4. **Siete días antes** del vencimiento el sistema avisa al responsable y al coordinador.
  5. Si el plazo vence sin pago registrado, **escala a la autoridad superior** del área de la que depende la institución.
- **Reglas:**
  - Registrar el pago exige el comprobante; sin él, el ítem no pasa a «al día».
  - El sistema **avisa y escala; nunca bloquea** el funcionamiento de la institución.
  - Un ítem no se borra: se da de baja con motivo y queda en el historial.
  - Cada aviso y cada escalada queda registrado con fecha y destinatario.
  - Cuando el edificio lo ocupan varias instituciones, el ítem se asigna a la que lo paga.
- **Queda para definir:** quién es la «autoridad superior» en cada tipo de institución.

*Ver: [consumos y contratos](../mockups/dispositivos-v3/v3/e4-p8.html)*

### Etapa 5 · Tableros por rol — 42 h

Con esta etapa, cada responsable abre el sistema y encuentra primero lo que necesita para su trabajo, dentro de lo que le toca ver, y puede dejarse avisos propios para las fechas que el sistema no conoce.

#### 5.1 Tableros configurables para el Administrador y el Director o Coordinador

- **Hoy:** No existe. El Dashboard del sistema muestra cifras generales del organismo —personas, inscripciones, alertas— iguales para todos y sin datos del programa Dispositivos. Nadie puede elegir qué ver.
- **Cómo funciona:**
    1. El Administrador abre la configuración del Dashboard y elige un rol: Administrador o Director/Coordinador.
    2. Marca los indicadores que quiere para ese rol, agrupados por tema: ocupación y capacidad, movimiento, infraestructura, consumos y contratos. Ejemplo: ocupación de la red, plazas disponibles ahora, tránsitos abiertos y relevamientos vencidos.
    3. Mira la vista previa y guarda.
    4. Cada persona de ese rol ve su Dashboard armado así, y puede ocultar o reordenar los indicadores para ella.
    5. Si hace falta, el Administrador restablece el armado inicial.
- **Reglas:**
    - Todos los indicadores se calculan con datos que el sistema ya tiene; no se cargan a mano ni agregan pantallas de carga.
    - Cada persona ve los indicadores recortados a su alcance (su institución, su subsecretaría o toda la red). El alcance no se configura dos veces.
    - El agente territorial no accede: no ve el Dashboard y el ítem no aparece en su menú. Si prueba la dirección a mano, el sistema se la niega.
    - Los indicadores de infraestructura y de consumos aparecen cuando existen esos datos (etapa 4).
    - Quién cambió el armado de un rol y cuándo queda registrado.
- **Queda para definir:** la lista final de indicadores que ofrece cada tema y quién más, además del Administrador, puede armar el tablero de un rol. La jerarquía fina (ministro, subsecretario, director) se ajusta cuando llegue el organigrama oficial.

*Ver: [armado del tablero por rol](../mockups/dispositivos-v3/v3/e5-p1.html) · [tablero del Director](../mockups/dispositivos-v3/v3/e5-p2.html)*

#### 5.2 Recordatorios personalizados por institución

- **Hoy:** No existe. El sistema avisa de lo que sabe calcular (reservas vencidas, relevamientos vencidos, edificio crítico), pero no hay dónde anotar una fecha propia, como la renovación de la habilitación de bomberos.
- **Cómo funciona:**
    1. Quien tiene a cargo una institución crea un recordatorio: qué es, de qué institución (o de varias), la fecha y si se repite (no repite, trimestral o anual).
    2. Elige a quién avisa —por ejemplo, el responsable institucional y el coordinador— y el canal: plataforma, correo o los dos.
    3. El sistema avisa unos días antes y el día de la fecha. Ejemplo: «Renovación de habilitación de bomberos · CIS N.º 3 · 14/11».
    4. Cuando se cumple, la persona lo marca como hecho y, si se repite, el sistema agenda el siguiente.
    5. Un recordatorio sin cumplir pasa a figurar vencido en el Dashboard de quien corresponde.
- **Reglas:**
    - Un recordatorio no bloquea nada: avisa, igual que los avisos automáticos.
    - Cada persona crea recordatorios solo para instituciones de su alcance, y solo quienes los crearon o tienen mayor alcance los editan.
    - No reemplaza a los vencimientos que el sistema ya controla (relevamientos, documentación, contratos): está pensado para lo que ellos no cubren.
    - Quien recibe el aviso ve quién lo creó y puede marcarlo como hecho.
    - Crear, editar, cumplir y borrar un recordatorio quedan registrados.
- **Queda para definir:** con cuántos días de anticipación avisa por defecto, y si los recordatorios llegan solo a la plataforma o también por correo.

*Ver: [recordatorios](../mockups/dispositivos-v3/v3/e5-p3.html)*

### Etapa 6 · Merenderos — 66 h

Cuando esta etapa está funcionando, cada merendero tiene su legajo, sus papeles con vigencia, los kits que recibió y las raciones que sirvió cada mes, y el Ministerio puede ver si lo que entrega alcanza para lo que se sirve. Merenderos sigue siendo un programa propio, con su grupo en el menú, y comparte con Dispositivos el legajo institucional y las alertas.

#### 6.1 Legajo del merendero

- **Hoy:** no existe: el programa Merenderos se retiró del sistema en noviembre porque no tenía datos cargados, así que esta etapa lo vuelve a armar sobre el legajo institucional que ya usa Dispositivos.
- **Cómo funciona:**
  1. El área de merenderos da de alta el merendero con el mismo legajo que una institución: identidad, encuadre, ubicación en el mapa, responsable, **servicios que brinda** (desayuno, almuerzo, merienda, cena) y **días de funcionamiento**.
  2. Pasa por validación, y lo valida una persona distinta de la que lo cargó.
  3. En el menú, el grupo **Merenderos** tiene su propio tablero y listado, con la misma navegación que Dispositivos.
  4. En el legajo, la solapa **Documentación** guarda habilitación, personería y demás papeles, cada uno con su fecha de vigencia y su aviso de vencimiento (igual que en la etapa 4).
  5. Cada edición del legajo agrega una entrada al **historial** con qué cambió, quién y cuándo.
- **Reglas:**
  - La capacidad declarada se carga en raciones por día y es la que usa la cobertura (6.5).
  - Un documento vencido **bloquea las entregas nuevas** (ver 6.3) y avisa; no cierra el merendero.
  - Los estados son los del legajo institucional: activo, suspendido, inactivo y cerrado.
  - Los datos guardan su fuente y su fecha, como en el resto de las instituciones.
  - Un merendero no se borra: se cierra o se inactiva.
- **Queda para definir:** si los servicios se configuran por cada merendero o son los mismos para todos, y qué documentos son obligatorios.

*Ver: [legajo del merendero](../mockups/dispositivos-v3/v3/e6-p1.html)*

#### 6.2 Catálogo de insumos y kits

- **Hoy:** no existe para Merenderos. El programa de Emergencia ya tiene un catálogo de kits y entregas con remito, y se reutiliza su mecanismo.
- **Cómo funciona:**
  1. El área de merenderos abre **Catálogo** dentro del grupo Merenderos.
  2. Carga los **insumos** (leche, cacao, pan, azúcar, harina) con su unidad.
  3. Arma cada **kit** indicando qué insumos lleva y en qué cantidad.
  4. Indica a **cuántas raciones equivale** el kit, y de qué servicio (desayuno, merienda).
  5. El kit activo queda disponible para las entregas; uno que ya no se usa se desactiva.
- **Reglas:**
  - La equivalencia en raciones la cargan las personas autorizadas del área y cada cambio queda en el historial.
  - Un kit **no se borra**: se desactiva, porque las entregas anteriores lo referencian.
  - Cambiar el contenido de un kit **no modifica las entregas ya hechas**: guardan lo que llevaban ese día.
  - El nombre de un insumo no se repite.
  - La equivalencia en raciones tiene que ser mayor que cero.
- **Queda para definir:** si el Ministerio ya tiene un catálogo con contenido y equivalencias, o lo armamos juntos en la reunión de arranque.

*Ver: [catálogo de insumos y kits](../mockups/dispositivos-v3/v3/e6-p2.html)*

#### 6.3 Entregas

- **Hoy:** no existe para Merenderos. En Emergencia, la entrega ya tiene remito adjunto, estados y recepción con diferencias.
- **Cómo funciona:**
  1. Desde el legajo del merendero, el área elige **Registrar entrega**.
  2. Selecciona el kit del catálogo y la cantidad; el sistema calcula las raciones que equivale.
  3. Indica **quién recibe** (nombre y DNI de la persona del merendero) y adjunta el **remito**.
  4. Si el merendero tiene un documento vencido, el sistema **no deja registrar la entrega** y muestra cuál falta.
  5. Si una entrega se cargó por error, el área la **anula con motivo**: queda visible, tachada, y deja de contar.
- **Reglas:**
  - El bloqueo por documentación aplica solo a entregas nuevas; las ya hechas no cambian.
  - El remito es obligatorio y se ve solo con el permiso del programa.
  - Una entrega anulada no se borra ni se edita: queda con el motivo, quién anuló y cuándo.
  - Anular una entrega descuenta sus raciones de la cobertura.
  - Se avisa cuando se registra una entrega muy superior a la capacidad declarada, sin bloquearla.

*Ver: [nueva entrega con bloqueo](../mockups/dispositivos-v3/v3/e6-p3.html)*

#### 6.4 Prestación mensual

- **Hoy:** no existe para Merenderos.
- **Cómo funciona:**
  1. Cada mes, el merendero o el área abre la **prestación mensual**: una grilla con los **servicios** y los **días de funcionamiento** del legajo; los días que no funciona no se piden.
  2. Se cargan las raciones servidas por día y servicio, con una observación si hace falta.
  3. El sistema calcula los **totales** por día, por servicio y del mes; nadie los escribe.
  4. Cuando el mes está completo, **otro rol** —no quien cargó— lo **cierra**.
  5. Un mes cerrado se puede **reabrir con motivo**, para corregirlo.
- **Reglas:**
  - Quien carga no cierra: el cierre lo hace una persona distinta, como en el resto del sistema.
  - Las raciones son números enteros, no negativos.
  - Un mes cerrado no se edita; reabrirlo exige motivo y queda en la trazabilidad con quién y cuándo.
  - No se puede cargar un día futuro.
  - Si cambia el legajo (servicios o días) a mitad de mes, la grilla respeta lo que valía cada día.
- **Queda para definir:** si la prestación se carga en raciones o como una marca por servicio (sirvió / no sirvió).

*Ver: [prestación mensual](../mockups/dispositivos-v3/v3/e6-p4.html)*

#### 6.5 Cobertura alimentaria

- **Hoy:** no existe: no hay forma de comparar lo que un merendero sirve con lo que recibió.
- **Cómo funciona:**
  1. El sistema suma las **raciones servidas** del mes, tomadas de la prestación mensual.
  2. Suma las **raciones entregadas**, que salen de los kits entregados y sus equivalencias.
  3. Las compara contra la **capacidad declarada** del merendero.
  4. En el legajo muestra la cobertura del merendero; en el tablero, la de todos, ordenados de menor a mayor.
  5. Avisa cuando **la demanda supera la entrega**.
- **Reglas:**
  - La cobertura se calcula sola; no admite carga manual.
  - Un mes sin cerrar se muestra como «parcial».
  - El aviso va al área de merenderos, y no bloquea nada.
  - Las entregas anuladas no cuentan.
  - Si faltan datos (sin prestación o sin entregas), el tablero lo dice en lugar de mostrar 0 %.

*Ver: [cobertura alimentaria](../mockups/dispositivos-v3/v3/e6-p5.html)*

---

## 3. Esfuerzo y plazos

| Etapa | Qué queda funcionando | Horas | Duración |
|---|---|---:|---|
| **1** | El circuito completo de la persona | 130 | 2,5 semanas |
| **2** | Formularios, información sensible y turno | 108 | 2 semanas |
| **3** | La red y la conducción | 97 | 2 semanas |
| **4** | La institución y el edificio | 114 | 2 semanas |
| **5** | Tableros por rol | 42 | 1 semana |
| **6** | Merenderos | 66 | 1,5 semanas |
| | **Total** | **557** | **11 semanas** |

Cada etapa se puede usar por sí misma. El Ministerio puede aprobarlas por separado y detenerse al final de cualquiera. La etapa 2 aprovecha la 1 (formularios del traslado y de la asignación); el resto no depende de las demás.

### Cómo se compone

| Concepto | Horas |
|---|---:|
| Desarrollo backend y frontend | 421 |
| Pruebas funcionales y QA | 65 |
| Diseño UX/UI | 26 |
| Análisis funcional y definiciones con el Ministerio | 22 |
| Capacitación | 12 |
| Despliegue al ambiente de pruebas | 11 |
| **Total** | **557** |

Las horas de desarrollo salen de la [estimación de la Versión 2](estimacion-programa-dispositivos.md#114-detalle-por-modulo), módulo por módulo, descontando lo ya construido. Análisis, pruebas, diseño, despliegue y capacitación mantienen la misma proporción que en la Versión 2. Las horas son de esfuerzo técnico neto: no incluyen reuniones de seguimiento ni gestión del proyecto.

!!! info "Por qué no son 827 − 700"
    Las 700 horas del MVP no fueron un recorte de las 827: incluyeron piezas que la Versión 2 no tenía, como el funcionamiento sin conexión de la aplicación y la criticidad del relevamiento, y además adelantaron otras que sí estaban en la Versión 2. Por eso lo que queda se estimó de nuevo sobre el sistema real.

---

## 4. Lo que necesitamos del Ministerio

Las definiciones que la Versión 2 dejó para la reunión de arranque siguen abiertas, y varias bloquean una etapa:

| Definición | Etapa |
|---|---|
| Qué tipos de institución exigen autorización previa, quién la otorga y por cuánto tiempo vale | 1 |
| Quién autoriza un ingreso sobre la capacidad, y hasta qué límite | 1 |
| La regla del préstamo de plaza: 12 o 24 horas, y si la plaza prestada cuenta como disponible | 1 |
| Qué roles ven cada nivel de información sensible, y qué secciones de cada formulario corresponden a cada nivel | 2 |
| Qué tipos de novedad son obligatorios en el pase de guardia y cuántos días se aceptan para regularizar | 2 |
| Si las derivaciones a hospital o juzgado son un destino de egreso o una derivación con seguimiento | 3 |
| Merenderos: si la prestación se carga en raciones o como marca por servicio, y si existe un catálogo de kits del Ministerio | 6 |

Siguen pendientes, además, los formularios de CDI, ECA, Residencia Universitaria y Fortalecimiento Familiar. No bloquean ninguna etapa: con el configurador, se cargan cuando lleguen.
