# Contrato de la app de campo de Emergencia

Qué le pide la app (`Chaco-mobile`) al back para el **módulo Emergencia** y qué recibe. Las claves de
cada respuesta están fijadas con igualdad exacta en `programas/tests/base_emergencia_api.py`
(constantes `CLAVES_*`, que usan los `test_emergencia_api_*`): agregar una clave es seguro; renombrarla o sacarla es un release coordinado de
la app, y el test y este documento se tocan en el mismo diff. El esquema OpenAPI publicado
(`/api/schema/`) documenta los mismos extremos.

Base: `/api/emergencia/`. Autenticación: `Authorization: Token <token>`, el mismo token del resto de la
app.

Alcance de esta versión: login, perfil y **M1 · Ingreso de familias** (Formulario 1 del agente
territorial, PR 5), **M3 · Recepción de kits** en el dispositivo (PR 9-API, §9 a §12) y **M2 · Llegada de
familias** (PR 8, §13).

Roles, pantallas del backoffice, flujo de punta a punta y casos de prueba del módulo: [`emergencia-manual.md`](emergencia-manual.md).

## Resumen de extremos

| Método y ruta | Quién | Para qué |
|---|---|---|
| `POST /api/becas/auth/token/` | cualquiera con usuario y clave | Login de la app; `modulos` puede traer `"emergencia"` |
| `GET /api/emergencia/` | módulo | Índice del namespace |
| `GET /api/emergencia/perfil/` | módulo | Qué accesos mostrar en la pantalla inicial: M1 con `relevar`, M2 con `llegadas`, M3 con `kits` |
| `POST /api/emergencia/personas/consultar/` | módulo | Nombre y edad a partir del DNI |
| `GET /api/emergencia/personas/sugerir/?q=` | agente | Sugerencias de personas del legajo mientras se escribe el DNI (#1299) |
| `GET /api/emergencia/localidades/` | módulo | Lista de localidades para el Formulario 1 |
| `POST /api/emergencia/casos/` | agente | Enviar una familia (multipart, idempotente) |
| `GET /api/emergencia/casos/mios/` | agente | «Mis envíos» |
| `GET /api/emergencia/mis-dispositivos/` | módulo | Dispositivos donde el usuario es de la guardia, qué hace en cada uno (`admite`, `recibe_kits`) y sus pendientes |
| `GET /api/emergencia/dispositivos/{id}/entregas/` | kits | Entregas de kits de un dispositivo (`?pendientes=1`: las que esperan recepción) |
| `GET /api/emergencia/entregas/{id}/` | kits | Una entrega con sus líneas |
| `POST /api/emergencia/entregas/{id}/recibir/` | kits | Confirmar la recepción (multipart, idempotente, con conexión) |
| `GET /api/emergencia/dispositivos/{id}/buscar/?dni=` | llegadas | Buscar a la familia por DNI (§13.2) |
| `GET /api/emergencia/dispositivos/{id}/derivaciones/` | llegadas | Las familias derivadas a la sede que esperan respuesta (§13.2.1) |
| `GET /api/emergencia/derivaciones/{id}/` | llegadas | La tarjeta de una derivación pendiente, sin buscar el DNI (§13.2.2) |
| `POST /api/emergencia/derivaciones/{id}/aceptar/` | llegadas | Aceptar la derivación y reservar camas (§13.3) |
| `POST /api/emergencia/derivaciones/{id}/rechazar/` | llegadas | Rechazar la derivación con motivo (§13.4) |
| `GET /api/emergencia/casos/{id}/integrantes/` | llegadas | Las personas de la familia y el contador (§13.5) |
| `POST /api/emergencia/casos/{id}/integrantes/` | llegadas | Agregar una persona (idempotente) (§13.5) |
| `POST /api/emergencia/casos/{id}/integrantes/{n}/quitar/` | llegadas | Quitar a quien se agregó por error en la puerta, sin confirmar (idempotente) (§13.5) |
| `GET /api/emergencia/casos/{id}/integrantes/{n}/` | llegadas | Una persona con su ficha (§13.6) |
| `PATCH /api/emergencia/casos/{id}/integrantes/{n}/` | llegadas | Completar las secciones 4 a 8 (§13.6) |
| `GET /api/emergencia/dispositivos/{id}/plazas/?caso=` | llegadas | Mapa de camas para elegir (§13.7) |
| `POST /api/emergencia/casos/{id}/integrantes/{n}/confirmar/` | llegadas | Confirmar a la persona con su ficha y su cama (idempotente) (§13.8) |
| `POST /api/emergencia/casos/{id}/alojar/` | llegadas | «Familia alojada» (§13.9) |
| `POST /api/emergencia/casos/{id}/cerrar-diferencia/` | llegadas | Cerrar con diferencia (§13.9) |
| `POST /api/emergencia/casos/{id}/cancelar-ingreso/` | llegadas | Cancelar el ingreso (§13.9) |
| `POST /api/emergencia/dispositivos/{id}/ingreso-directo/` | llegadas | «Ingresar igual» (multipart, idempotente, se encola) (§13.10) |
| `POST /api/emergencia/dispositivos/{id}/avisar-mesa/` | llegadas | «Avisar a la mesa» (multipart, idempotente) (§13.10) |
| `POST /api/emergencia/dispositivos/{id}/ingresar-con-caso/` | llegadas | «Ingresar con este caso»: solo `{dni}` (§13.10.1) |
| `POST /api/emergencia/dispositivos/{id}/avisar-con-caso/` | llegadas | «Avisar a la mesa» sobre el caso abierto: solo `{dni}` (§13.10.1) |
| `GET /api/emergencia/motivos-egreso/` | módulo | Motivos de egreso vigentes (§15) |
| `GET /api/emergencia/estadias/{id}/egreso/formulario/` | `dispositivo.egresar` | El formulario de egreso del tipo, o `null` (§15) |
| `POST /api/emergencia/estadias/{id}/egresar/` | `dispositivo.egresar` | Egreso de una persona, con el formulario del tipo si lo pide (§15) |
| `GET /api/emergencia/estadias/{id}/plazas-para-cambio/` | `dispositivo.admitir` | Plazas libres del dispositivo (§15) |
| `POST /api/emergencia/estadias/{id}/cambiar-plaza/` | `dispositivo.admitir` | Cambio de plaza de una estadía (§15) |
| `POST /api/emergencia/plazas/{id}/reservar/` | módulo | Reservar una cama (§16) |
| `POST /api/emergencia/plazas/{id}/prestar/` | módulo | Prestar una cama (§16) |
| `POST /api/emergencia/plazas/{id}/liberar/` | módulo | Liberar la reserva o el préstamo (§16) |
| `POST /api/emergencia/plazas/{id}/fuera-servicio/` | módulo | Sacar una cama de servicio (§16) |
| `POST /api/emergencia/plazas/{id}/volver-servicio/` | módulo | Volver una cama a servicio (§16) |
| `GET /api/emergencia/stock/` | stock | Los pares institución-edificio cuyo stock ve el usuario (§17) |
| `GET /api/emergencia/dispositivos/{d}/edificios/{e}/stock/` | stock | El saldo del edificio por insumo y lo que el usuario puede hacer (§17) |
| `GET /api/emergencia/dispositivos/{d}/edificios/{e}/stock/movimientos/` | stock | El libro del edificio, de a 50 (§17) |
| `GET /api/emergencia/dispositivos/{d}/edificios/{e}/stock/destinos-traspaso/` | `stock.ingresar` | A qué edificios puede traspasar desde este (§17) |
| `GET /api/emergencia/dispositivos/{d}/edificios/{e}/stock/persona/?dni=` | `stock.entregar` + `ciudadano.ver` | A quién se le entrega y qué recibió antes; no escribe (§17) |
| `POST /api/emergencia/dispositivos/{d}/edificios/{e}/stock/entregas/` | `stock.entregar` + `ciudadano.ver` | Entrega insumos a una persona; idempotente por `uuid_cliente` (§17.1) |
| `POST /api/emergencia/dispositivos/{d}/edificios/{e}/stock/ingresos/` | `stock.ingresar` | Suma stock cargado a mano (§17.1) |
| `POST /api/emergencia/dispositivos/{d}/edificios/{e}/stock/traspasos/` | `stock.ingresar` (origen y destino) | Pasa insumos a otro par institución-edificio (§17.1) |
| `POST /api/emergencia/dispositivos/{d}/edificios/{e}/stock/ajustes/` | `stock.ajustar` | Lleva el saldo de un insumo a lo contado (§17.1) |

«Módulo», «agente», «kits», «llegadas» y «stock» son los permisos del namespace (§2).

## 1. Login

`POST /api/becas/auth/token/` con `{"username", "password"}`. Es el login de siempre: **las claves del
cuerpo no cambian**; lo nuevo es un valor posible dentro de `modulos`.

```json
{"token": "05d464237bbd70934fe586144a27d808e022f889", "user_id": 7, "username": "agente",
 "modulos": ["emergencia"], "app": {"version_minima": null}}
```

`modulos` lista a qué módulos entra el usuario, **siempre en este orden**: `"becas"`, `"dispositivos"`,
`"emergencia"`. Trae `"emergencia"` cuando el usuario cumple alguna de estas:

- es **agente territorial**: capacidad `emergencia.relevar` en el programa Emergencia;
- es de la **guardia de un dispositivo**: integra el Equipo de algún dispositivo con un rol que tiene
  `dispositivo.admitir` o `emergencia.recibir_kit`;
- lleva **stock**: integra el Equipo de una institución cuyo tipo lleva stock con un rol que tiene `stock.ver`
  (PR 7a). Quien **solo** lleva stock entra al módulo con eso, sin ninguna otra capacidad de Emergencia;
- es **administrador del programa Dispositivos**.

La capacidad tildada en un rol **sin** estar en el Equipo de ningún dispositivo no abre el módulo.
Quien trabaja en la mesa (`emergencia.operar`, `emergencia.supervisar`) no abre la app por eso: la mesa
es del backoffice.

| Usuario | `modulos` |
|---|---|
| Agente con `emergencia.relevar` | `["emergencia"]` |
| Territorial de Becas | `["becas"]` |
| Territorial de Becas que además releva | `["becas", "emergencia"]` |
| Agente edilicio que además releva | `["dispositivos", "emergencia"]` |
| Guardia con `dispositivo.admitir` en su Equipo | `["emergencia"]` |
| Miembro del Equipo de una institución con stock, solo con `stock.ver` | `["emergencia"]` |
| Administrador del programa Dispositivos | `["emergencia"]` |

Errores del login (sin cambios): 400 credenciales inválidas; 403
`{"detail": "El usuario no tiene acceso a la app de campo."}` si no abre ningún módulo; 403
`{"codigo": "debe_cambiar_contrasena", "detail": "…"}` si tiene que cambiar la clave provisoria; 429 por
demasiados intentos fallidos.

## 2. Permisos y códigos de error

Cinco permisos, los cinco con el mismo `code` que el resto de la app:

| Permiso | Regla | 403 |
|---|---|---|
| **Módulo** | El de **campo**: agente, guardia o administrador de Dispositivos. **No** suma a quien solo tiene `stock.ver`: ese usuario recibe 403 `SIN_MODULO` en toda ruta de este permiso (identidad §4, localidades, plazas, estadías, llegadas, kits), como antes del stock. Solo el perfil y las rutas de «Stock» abren con la regla del login (§1), que sí lo suma | `{"detail": "El usuario no tiene acceso al módulo Emergencia.", "code": "SIN_MODULO"}` |
| **Agente** | `emergencia.relevar` en el programa Emergencia | `{"detail": "El usuario no tiene permiso para relevar familias en Emergencia. Pedile a quien administra los usuarios que te sume el rol de agente territorial.", "code": "SIN_MODULO"}` |
| **Kits** | Abre el módulo **y** tiene `emergencia.recibir_kit` en el Equipo de algún dispositivo (o administra el programa Dispositivos con esa capacidad) | `{"detail": "El usuario no recibe kits en ningún dispositivo. Pedile a quien arma el equipo del dispositivo que te sume con un rol que reciba kits.", "code": "SIN_MODULO"}` |
| **Llegadas** | Abre el módulo **y** tiene `dispositivo.admitir` en el Equipo de algún dispositivo (o administra el programa Dispositivos con esa capacidad) | `{"detail": "El usuario no admite familias en ningún dispositivo. Pedile a quien arma el equipo del dispositivo que te sume con un rol que admita familias.", "code": "SIN_MODULO"}` |
| **Stock** | Abre el módulo (con la regla del login, que suma a quien solo lleva stock) **y** tiene `stock.ver` sobre un edificio **activo** de una institución cuyo tipo lleva stock (con su alcance: Institución o Edificios) | `{"detail": "El usuario no lleva stock en ningún dispositivo. Pedile a quien arma el equipo del dispositivo que te sume con un rol que vea el stock.", "code": "SIN_MODULO"}` |

Nota sobre el módulo de campo y el stock: el login le ofrece `"emergencia"` a quien solo lleva stock, y esa persona
abre el perfil (con `stock: true`) y las rutas de «Stock»; todo lo demás le contesta lo mismo que antes de que existiera
el stock.

**Alcance por dispositivo (kits y llegadas).** Los permisos «kits» y «llegadas» dicen que el usuario
recibe kits o admite familias *en algún lado*. Qué dispositivo, qué entrega, qué derivación y qué caso son
suyos se resuelve por alcance, y lo que no es suyo contesta **404** con el
mismo cuerpo que un id que no existe (`{"detail": "No encontrado."}`): la respuesta no confirma que la
entrega o el caso existen ni nombra al otro dispositivo. Un caso es «del usuario» si su **última**
derivación es hacia un dispositivo donde admite: el que la guardia rechazó y la mesa derivó a otro lado
deja de serlo. El 403 queda para quien no tiene el permiso en ningún
dispositivo.

El token no abre nada por sí solo: un usuario de Becas recibe 403 `SIN_MODULO` en todo
`/api/emergencia/`, y un usuario de Emergencia recibe 403 `SIN_MODULO` en todo `/api/becas/` y
`/api/dispositivos/`.

| Código HTTP | `code` | Cuándo | Qué hace la app |
|---|---|---|---|
| 401 | — | Sin token o token inválido | Volver al login |
| 403 | `SIN_MODULO` | El usuario no tiene el permiso de la ruta | Mostrar `detail`; no reintentar |
| 403 | `SIN_PERMISO` | Ve la estadía pero no tiene la capacidad de la acción (§15) | Mostrar `detail`; no reintentar |
| 400 | `VALIDACION` | El envío no es válido (§6) | Mostrar el detalle por campo; el agente corrige y reenvía con el **mismo** `uuid_cliente` |
| 400 | `VALIDACION` + `persona_registrada` | El DNI ya está registrado como otra persona (§6, «DNI ya registrado») | Preguntar «¿Es esa persona?» con las tres salidas; **no** reintentar solo desde la cola |
| 409 | `UUID_EN_USO` | Ese `uuid_cliente` ya creó un caso de **otro** usuario, o ya es el de la recepción de **otra** entrega | No reintentar con ese identificador |
| 409 | — (trae `estado_actual`) | La entrega ya fue recibida o la mesa la canceló (§12); el caso ya no está como la acción necesita: otra guardia actuó desde su teléfono o el backoffice, la mesa canceló, el cron venció (§13) | Mostrar `detail` y recargar con `estado_actual` (§13.1) |
| 409 | `EGRESO_CON_FORMULARIO` | El tipo pide formulario de egreso y no vino (app vieja), o tiene un archivo o firma obligatorios (§15) | Mostrar `detail`: el egreso se registra desde el backoffice |
| 409 | `FORMULARIO_CAMBIO` | La versión del formulario (de ingreso, §18, o de egreso, §15) ya no es la vigente | Volver a pedir el formulario, conservar lo escrito y reenviar |
| 404 | — | El dispositivo, la entrega, la derivación o el caso no existen, o no son del usuario | Recargar «mis dispositivos» |
| 429 | — | Tope de consultas de identidad (§4, que también cuenta cada rechazo «DNI ya registrado» de §6) o de búsquedas por DNI (§13.2). Trae `Retry-After` | Identidad: seguir con carga manual del nombre. Búsqueda: esperar `Retry-After` y volver a buscar |

## 3. Perfil

`GET /api/emergencia/perfil/` — qué accesos muestra la pantalla inicial del módulo.

```json
{"relevar": true, "llegadas": false, "kits": true, "dispositivo": true, "plazas": false, "stock": false}
```

**Qué ofrece la app, una clave por módulo:**

| Clave | Abre | Cuándo es `true` |
|---|---|---|
| `relevar` | M1 · «Ingreso de familias» | agente territorial: `emergencia.relevar` en el programa Emergencia |
| `llegadas` | M2 · «Llegada de familias» | admite familias en **algún** dispositivo: `dispositivo.admitir` en su Equipo, o administra el programa Dispositivos **con** esa capacidad |
| `kits` | M3 · «Recepción de kits» | recibe kits en **algún** dispositivo: `emergencia.recibir_kit` en su Equipo, o administra el programa Dispositivos **con** esa capacidad |
| `dispositivo` | — | `llegadas` **o** `kits`: opera en algún dispositivo |
| `plazas` | «Plazas y estadías» | ve un edificio con `dispositivo.ver` **y** abre el módulo de campo: quien solo tiene `stock.ver` la recibe en `false` (esas rutas le dan 403). Aditiva |
| `stock` | «Stock» (§17) | ve el stock de al menos un edificio **activo** de una institución que lo lleva: `stock.ver` con su alcance. Aditiva (PR 7a) |

- `llegadas` y `kits` son **aditivas** (Cambio 475): la app que no las lee sigue andando con
  `dispositivo`, que no cambió de significado. La app nueva ofrece M2 solo con `llegadas` y M3 solo con
  `kits`: con `dispositivo` sola le ofrecía las dos a quien tenía una, y la otra contestaba 403
  `SIN_MODULO`.
- La capacidad tildada en un rol **sin** Equipo no cuenta para ninguna de las dos: no hay dispositivo
  sobre el que ejercerla.
- Qué dispositivos y qué hace el usuario en cada uno, en «mis dispositivos» (§9: `admite` y
  `recibe_kits`).

Todas en `false` solo le pasa al administrador del programa Dispositivos que no tiene
`dispositivo.admitir` ni `emergencia.recibir_kit` (PR 8): entra al módulo (§1, el login no cambió) pero
no tiene nada que hacer en la app; mostrar «No tenés tareas en la app. Pedí que te sumen al equipo de un
dispositivo».

## 4. Consulta de identidad

`POST /api/emergencia/personas/consultar/` (JSON). **Mismo cuerpo, misma respuesta y mismos códigos**
que `POST /api/becas/personas/consultar/`; existe aparte porque aquella exige `becas.campo`. Pide el permiso
«Módulo» **de campo** (§2): quien solo tiene `stock.ver` recibe 403 `SIN_MODULO` y no consulta identidades por acá; su
única puerta a una persona es `stock/persona/` (§17), que exige `stock.entregar` y `ciudadano.ver`.

```json
{"dni": "30111222", "sexo": "F"}
```

`dni` se queda con los dígitos (acepta puntos, espacios o guiones; **con letras, 400**, #1441); `sexo` es `F` o `M` (admite minúscula) y **es opcional** (ver «Sin sexo»). `relevamiento`, si viene, se
ignora: Emergencia no tiene padrones. Si hay un legajo con ese DNI —**activo o no y de cualquier
género**— responde el legajo (`origen: "legajo"`, con `localidad_id` y `localidad_texto` del legajo),
**aunque Base de Personas la encuentre con otros datos**: es la persona de la que el envío (§6) va a colgar
el caso, porque el DNI es único. Sin legajo, responde Base de Personas (`origen: "personas"`). Una persona
que Base de Personas informa fallecida es 404 aunque tenga legajo. La consulta de Becas no busca en
legajos (Cambio 486) y sigue exigiendo el sexo.

**Sin sexo (Cambio 522).** Si `sexo` falta o viene vacío, se busca **solo en legajos** (no se llama a Base de
Personas). Es lo que usa la puerta del dispositivo, que sabe el DNI y no el sexo:

```json
{"success": true, "origen": "legajo",
 "data": {"nombre": "Rosa", "apellido": "Benitez", "fecha_nacimiento": "1984-03-02",
          "localidad_id": 7, "localidad_texto": "Resistencia", "dni": "30111222", "sexo": "F"},
 "datos_api": {}}
```

`data.sexo` es el género del legajo si es `F` o `M`; si el legajo no lo tiene o es «X», va `""`. **Cuando responde
el legajo, `data.sexo` es siempre el del legajo, venga o no `sexo` en el cuerpo** (#1301): un `sexo` distinto del
legajo no lo pisa (con `{"dni": "30503030", "sexo": "M"}` sobre un legajo F, `data.sexo` es `"F"`). La app busca
solo por DNI y pide el sexo únicamente ante el 404 `no_en_legajo`, para volver a consultar con él (Base de Personas
lo exige). Sin legajo:
404 `{"success": false, "no_en_legajo": true, "error": "No figura en los legajos de DATAÑACH."}`. Un `sexo`
presente que no sea F ni M sigue siendo 400.

```json
{"success": true, "origen": "personas",
 "data": {"nombre": "Rosa", "apellido": "Benitez", "fecha_nacimiento": "1984-03-02",
          "localidad_id": null, "localidad_texto": "", "dni": "30111222", "sexo": "F"},
 "datos_api": {}}
```

| Código | Cuerpo | Cuándo |
|---|---|---|
| 400 | `{"success": false, "error": "DNI y sexo (F o M) son requeridos."}` | Falta el DNI, o el sexo viene y no es F ni M. El texto nombra el sexo aunque acá sea opcional: queda igual a propósito, porque la app publicada lee `error` |
| 404 | `{"success": false, "no_en_legajo": true, "error": "…"}` | Solo sin sexo: no figura en los legajos |
| 404 | `{"success": false, "error": "…"}` | No figura en Base de Personas ni en legajos: pedir nombre y apellido (alta mínima) |
| 404 | `{"success": false, "fallecido": true, "error": "…"}` | Base de Personas la informa fallecida |
| 429 | cuerpo estándar de DRF, con `Retry-After` | Se pasó el tope |
| 502 | `{"success": false, "error": "…"}` | Base de Personas no respondió y no está en legajos |

El tope es **por usuario** (120 por hora) y la cubeta es **la misma** que la de la consulta de Becas:
quien tiene los dos módulos no suma dos cuotas.

### Sugerencias de personas (#1299)

`GET /api/emergencia/personas/sugerir/?q=<DNI tecleado>`. Pide `emergencia.relevar`, a diferencia de la consulta de
persona, que alcanza con el módulo (la guardia la usa en la puerta); y comparte
**la misma cubeta `personas_campo`** (SEC-25, 120 por hora y por usuario): enumerar nombres por prefijo es una
consulta de identidad por otra puerta. Cada pedido que busca descuenta una; el 429 trae `Retry-After`. Con menos de **5**
dígitos (`q` se normaliza como un DNI: solo dígitos; el backoffice sigue con 3) responde la lista vacía sin buscar y sin
descontar: una unidad de cubeta revela hasta 10 personas, y el mínimo de 5 es el que la app ya usa. Es lo mismo
que el paso 1 de Dispositivos (Cambio 416): `programas.selectors.personas_sugeridas.sugerir_personas`, por prefijo
de DNI, tope de 10.

```json
{"resultados": [{"apellido": "Acevedo", "nombre": "Adriana", "dni": "49103788"}], "hay_mas": false}
```

Solo lectura, `Cache-Control: no-store`, sin otro dato de la persona. No está en el índice de la raíz (§8): la app
vieja no lo necesita y la raíz no cambia. Una app que no lo conozca sigue funcionando; un back sin la ruta responde
404 y la app lo trata como «sin sugerencias».

## 5. Localidades

`GET /api/emergencia/localidades/` — las localidades de la provincia, por nombre, **sin paginar**. La
app guarda la lista entera al entrar al módulo y la refresca una vez por día.

```json
[{"id": 12, "nombre": "Barranqueras"}, {"id": 3, "nombre": "Resistencia"}]
```

No trae coordenadas: no se puede preseleccionar «la más cercana al GPS». El `id` es el que va en
`localidad` del envío.

## 6. Enviar una familia

`POST /api/emergencia/casos/` — `multipart/form-data` (también acepta JSON si no hay fotos).

| Campo | Tipo | Obligatorio | Regla |
|---|---|---|---|
| `uuid_cliente` | UUID | **sí** | Lo genera el celular al abrir el formulario. Identifica el envío (ver «Idempotencia») |
| `relevado_en` | fecha y hora ISO 8601 con zona | no | Hora del teléfono al tocar «Enviar». Ver «Hora del relevamiento» |
| `traslado` | texto | **sí** | `BOMBEROS`, `EJERCITO`, `DEFENSA_CIVIL`, `POLICIA`, `MUNICIPIO`, `AUTOEVACUADO`, `OTRA` |
| `traslado_otro` | texto | si `traslado` es `OTRA` | Hasta 120 caracteres |
| `dni` | texto | **sí** | DNI del responsable, 7 u 8 dígitos (puntos, espacios o guiones; con letras, 400) |
| `nombre`, `apellido` | texto | si la persona no está en el legajo | Alta mínima del responsable. Si está, se omiten, coinciden con el legajo (sin importar acentos ni mayúsculas) o van con `identidad_en_conflicto`; si no, 400 (ver «DNI ya registrado») |
| `fecha_nacimiento` | `AAAA-MM-DD` | no | Solo se usa en el alta mínima |
| `telefono` | texto | no | Contacto para la mesa. Con valor, 8 a 15 dígitos (se guarda solo con dígitos y un `+` inicial); si no, 400 `telefono` |
| `documento_extraviado` | booleano | no | Perdió el documento pero sabe el número |
| `identidad_en_conflicto` | booleano | no | Tras el 400 de «DNI ya registrado», el agente sostiene que el DNI es correcto y es otra persona. En multipart: `true` / `false`. Sin conflicto se ignora |
| `responsable_aparte` | booleano | no (vale `false`) | `true`: las seis cantidades son los **acompañantes** y el total suma al responsable. La app actual lo manda siempre en `true`. Sin él (una app anterior, o un envío que quedó en su cola) el responsable ya está contado en las cantidades |
| `menores_f`, `menores_m`, `adultos_f`, `adultos_m`, `mayores_f`, `mayores_m` | entero ≥ 0 | no (valen 0) | Con `responsable_aparte`: quienes vienen con el responsable, pueden ser todas 0. Sin él: la suma tiene que ser ≥ 1 y el responsable está incluido |
| `dependientes` | entero ≥ 0 | no | ≤ total |
| `mayores_dependientes` | entero ≥ 0 | no | ≤ mayores; con `responsable_aparte`, ≤ mayores + 1 (el responsable puede ser ese mayor) |
| `lactantes` | entero ≥ 0 | no | ≤ menores |
| `embarazo`, `electrodependiente`, `medicacion_critica`, `mascotas` | booleano | no | En multipart: `true` / `false` |
| `direccion` | texto | **sí** | Calle y número o una referencia. Hasta 240 caracteres |
| `localidad` | entero | no | `id` de §5 |
| `latitud`, `longitud` | decimal | no | Van juntas. Sin GPS no se mandan |
| `precision_m` | decimal | no | Precisión del GPS en metros |
| `observaciones` | texto | no | |
| `foto_vivienda`, `foto_acceso` | archivo | no | Ver «Fotos» |

Cualquier otra clave se ignora. En particular **`total` y `prioridad` no se leen**: los calcula el
servidor.

Respuesta **201** (creado) o **200** (ya existía), con el mismo cuerpo:

```json
{"id": 184, "numero": "2026-C-000184", "prioridad": "MEDIA", "total_declarado": 5}
```

`prioridad` es `ALTA`, `MEDIA` o `BAJA`. El caso nace `NUEVO`, sin tomar.

**Una familia, un caso abierto** (Cambio 579, **aditivo**): la respuesta suma `"ya_tenia_caso": false`. Si la
familia (el DNI del responsable, o el de un integrante ya confirmado) **ya tiene un caso abierto**, el servidor
**no abre otro**: contesta **200** con ese caso (`id`, `numero`, `prioridad`, `total_declarado`) y
`"ya_tenia_caso": true`, y deja en el historial del caso que se volvió a relevar: el detalle de esa entrada
trae lo declarado (necesidades, observaciones, teléfono, ubicación) y las fotos que faltaban se agregan al caso;
**no se pisa** nada de lo que el caso ya tenía. Para la app en producción es un reenvío más (ya trata el 200 como
enviado); la nueva puede avisar «esta familia ya estaba cargada». Ese envío también es idempotente: el mismo
`uuid_cliente` otra vez devuelve **200** con el mismo caso y no repite nada.

### Idempotencia

- El mismo `uuid_cliente` enviado otra vez por el mismo usuario devuelve **200** con el caso que ya
  existía. **No se vuelven a validar las reglas del Formulario 1 ni se escribe nada**: no importa qué
  datos traiga el segundo cuerpo. Lo único que se mira antes es que se pueda leer: los tipos (un entero
  donde va un entero), que las fotos sean JPEG de hasta 5 MB y que `relevado_en` no esté adelantada más
  de un día.
- La cola sin señal reintenta con el mismo `uuid_cliente` hasta recibir 200 o 201.
- Tras un **400**, el agente corrige y reenvía con el **mismo** `uuid_cliente`: ese envío no creó nada.
- **409 `UUID_EN_USO`**: el identificador ya creó un caso de otro usuario. No es un reenvío.

```json
{"detail": "Ese identificador de envío ya se usó en otro caso.", "code": "UUID_EN_USO"}
```

### DNI ya registrado

Si el DNI ya es de una persona registrada (la misma regla de §4) y `nombre` o `apellido` vienen con
texto que no coincide con el legajo, el envío no crea nada y responde **400** `VALIDACION` con el mensaje
en `dni` y la clave `persona_registrada`, que trae **solo** apellido y nombre:

```json
{"dni": ["Ese DNI ya está registrado como FARIÑA, Joaquin. Si es esa persona, enviá sin nombre ni apellido; si el DNI está mal, corregilo; si el DNI es correcto y es otra persona, envialo con identidad a revisar."],
 "detail": "Ese DNI ya está registrado como FARIÑA, Joaquin. …",
 "non_field_errors": ["…"],
 "persona_registrada": {"apellido": "FARIÑA", "nombre": "Joaquin"},
 "code": "VALIDACION"}
```

La app pregunta «¿Es esa persona?» y reenvía con el **mismo** `uuid_cliente`:

| Salida | Reenvío | Resultado |
|---|---|---|
| Sí, es esa persona | Sin `nombre` ni `apellido` | 201 con la persona registrada |
| Corregir DNI | Con el DNI corregido | Lo de siempre |
| El DNI es correcto, es otra persona | Con lo cargado e `identidad_en_conflicto=true` | 201: el caso queda con la persona registrada, **que no se modifica**, y marcado «Identidad a revisar» para la mesa |

Un 400 con `persona_registrada` que llega desde la cola sin señal queda entre los pendientes y **no** se
reintenta solo: necesita que el agente elija. Ningún otro 400 trae `persona_registrada`. La app que no
conoce la clave lo muestra como cualquier error de campo.

Cada rechazo con `persona_registrada` **descuenta de la misma cubeta que la consulta de identidad** (§4,
120 por hora por usuario): el nombre de la persona es una consulta de identidad por otra puerta. Con la
cubeta agotada, el envío en conflicto responde **429** con `Retry-After` y sin el nombre; no se creó nada
y se reenvía con el mismo `uuid_cliente` después de esperar.

### Fotos

- Hasta dos: `foto_vivienda` y `foto_acceso`, una de cada una, en el mismo request que el caso.
- **Solo JPEG** (extensión `.jpg` o `.jpeg` y contenido JPEG de verdad) y hasta **5 MB** cada una. HEIC,
  HEIF, PNG y WEBP se rechazan: la app convierte y comprime antes de enviar (objetivo: 3 MB).
- Una foto rechazada rechaza el envío entero (400): no queda un caso sin su foto.
- La respuesta no devuelve las fotos. Se guardan detrás de login y solo las ve la mesa.

### Hora del relevamiento

`relevado_en` es la **única** hora del teléfono que se guarda; ningún tiempo del SLA se calcula con
ella. La hora de recepción (`creado_en` en «Mis envíos») es del servidor.

| `relevado_en` | Qué pasa |
|---|---|
| No viene | Vale la hora del servidor |
| En el pasado, aunque sean días | Se guarda como vino (un envío puede esperar sin señal) |
| Adelantada hasta 5 minutos | Se guarda como vino |
| Adelantada entre 5 minutos y 24 horas | Se guarda la hora del servidor (reloj mal puesto) |
| Adelantada más de 24 horas | 400 en `relevado_en` |

### Errores del envío

400, con `code: "VALIDACION"`, un `detail` legible (el primer mensaje), `non_field_errors` con todos los
mensajes y **una clave por cada campo con error**, cada una con su lista de mensajes:

```json
{"total": ["Cargá al menos una persona."],
 "direccion": ["Escribí la dirección o una referencia: es el mínimo para ubicar a la familia."],
 "detail": "Cargá al menos una persona.",
 "non_field_errors": ["Cargá al menos una persona.",
                      "Escribí la dirección o una referencia: es el mínimo para ubicar a la familia."],
 "code": "VALIDACION"}
```

Las claves de campo son los nombres de la tabla de arriba, más `total` cuando las seis cantidades suman
cero. Los casos que la app tiene que esperar: falta `uuid_cliente`; `traslado` vacío o desconocido;
`traslado_otro` vacío con `OTRA`; `dni` inválido; `nombre` cuando la persona no está en el legajo;
`total`; `dependientes`, `mayores_dependientes` o `lactantes` fuera de rango; `direccion` vacía o larga;
`localidad` que no existe; `latitud` fuera de rango; `foto_vivienda` o `foto_acceso` que no es JPEG o
pasa de 5 MB; `relevado_en` ilegible o adelantada más de un día.

## 7. Mis envíos

`GET /api/emergencia/casos/mios/` — los últimos **50** casos que el agente relevó en territorio, del
más nuevo al más viejo, sin paginar.

```json
[{"numero": "2026-C-000185", "estado": "EN_GESTION", "total_declarado": 2,
  "creado_en": "2026-11-12T10:05:00-03:00"},
 {"numero": "2026-C-000184", "estado": "NUEVO", "total_declarado": 5,
  "creado_en": "2026-11-12T10:00:00-03:00"}]
```

`estado`: `NUEVO`, `EN_GESTION`, `DERIVADO`, `INGRESO_EN_CURSO`, `ALOJADO` o `CERRADO`. `creado_en` es
cuándo lo recibió el servidor. La lista local de la app (pendiente de envío, error) no sale de acá: esto
es lo que ya llegó.

## 8. Índice

`GET /api/emergencia/` — las rutas del namespace, con su URL absoluta. La app no la necesita.

```json
{"perfil": "https://…/api/emergencia/perfil/",
 "personas/consultar": "https://…/api/emergencia/personas/consultar/",
 "localidades": "https://…/api/emergencia/localidades/",
 "casos": "https://…/api/emergencia/casos/",
 "casos/mios": "https://…/api/emergencia/casos/mios/",
 "mis-dispositivos": "https://…/api/emergencia/mis-dispositivos/"}
```

Las rutas que llevan un id (entregas, dispositivos, derivaciones, casos) no figuran en el índice.

## 9. Mis dispositivos

`GET /api/emergencia/mis-dispositivos/` — los dispositivos donde el usuario es de la guardia de
Emergencia: tiene `dispositivo.admitir` **o** `emergencia.recibir_kit` en su Equipo (el administrador del
programa Dispositivos los ve todos). Por nombre, **sin paginar**. Con más de uno, la app pide elegir el
dispositivo primero (RU-5).

```json
[{"id": 7, "nombre": "Club Sarmiento", "admite": true, "recibe_kits": true,
  "entregas_pendientes": 2, "plazas_libres": 9, "derivaciones_pendientes": 1},
 {"id": 9, "nombre": "Escuela 12", "admite": true, "recibe_kits": false,
  "entregas_pendientes": 0, "plazas_libres": 3, "derivaciones_pendientes": 0}]
```

- `admite` (Cambio 475): el usuario admite familias **en este** dispositivo (`dispositivo.admitir` con
  alcance). La app ofrece M2 («Llegada de familias») en ese dispositivo solo si es `true`.
- `recibe_kits` (Cambio 475): el usuario recibe kits **en este** dispositivo (`emergencia.recibir_kit`
  con alcance). La app ofrece M3 («Recepción de kits») en ese dispositivo solo si es `true`.
- Las dos son **aditivas**, y al menos una es `true` en cada fila (si no, el dispositivo no aparece).
  Son la misma regla que aplica el back en cada ruta del dispositivo: con `admite: false`, las de §13
  contestan 404 para ese dispositivo (o 403 si no admite en ninguno); con `recibe_kits: false`, las de
  §10 a §12, igual.
- `entregas_pendientes`: cuántas entregas de kits puede recibir el usuario en ese dispositivo (en camino
  o preparadas). Es `0` donde solo admite familias y no recibe kits (`recibe_kits: false`).
- El agente territorial, que abre el módulo pero no es de ninguna guardia, recibe `[]`.
- `plazas_libres` (PR 8): camas libres ahora —la misma cuenta que `buscar` (§13.2)—. `0` donde el
  usuario solo recibe kits (`admite: false`).
- `derivaciones_pendientes` (PR 8): derivaciones por aceptar o rechazar. `0` donde solo recibe kits.
- Con alcance **Edificios** en el Equipo (Cambio 532), `plazas_libres` y `derivaciones_pendientes` cuentan
  solo lo de **sus** edificios —las camas de sus sectores y las derivaciones a ellos—, no toda la
  institución. Las claves no cambian.

## 10. Entregas de un dispositivo

`GET /api/emergencia/dispositivos/{id}/entregas/` — las entregas de kits del dispositivo `id`, que tiene
que ser uno donde el usuario recibe kits (si no, 404).

- Con `?pendientes=1`: las que esperan recepción —`EN_CAMINO` y también `PREPARADA`, por si llegó sin que
  la mesa la marcara—, de la más vieja a la más nueva, sin tope. Es la lista de M3-1.
- Sin el parámetro: las últimas **50** de cualquier estado, de la más nueva a la más vieja.

```json
[{"id": 31, "numero": "2026-K-000031", "estado": "EN_CAMINO",
  "despachada_en": "2026-11-12T10:00:00-03:00", "recibida_en": null,
  "observacion_mesa": "Entregar a la directora.", "observacion_dispositivo": "",
  "requiere_edificio": true, "edificios": [{"id": 3, "nombre": "Edificio Alfa"}, {"id": 4, "nombre": "Edificio Beta"}],
  "lineas": [{"item": 12, "nombre": "Colchón", "unidad": "unidad", "enviada": 10, "recibida": null},
             {"item": 14, "nombre": "Kit alimentario", "unidad": "kit", "enviada": 3, "recibida": null}]}]
```

| Clave | Qué es |
|---|---|
| `id` | El que va en las rutas de §11 y §12 |
| `numero` | Número legible de la entrega, «2026-K-000031» |
| `estado` | `PREPARADA`, `EN_CAMINO`, `RECIBIDA`, `RECIBIDA_CON_DIFERENCIAS` o `CANCELADA` |
| `despachada_en` | Cuándo salió. `null` si la mesa no la marcó en camino |
| `recibida_en` | Cuándo se confirmó la recepción (hora del servidor). `null` si todavía no |
| `observacion_mesa` | Nota de la mesa para quien recibe. Puede venir vacía |
| `observacion_dispositivo` | Lo que escribió quien la recibió. Vacía hasta la recepción |
| `lineas[].item` | `id` del ítem: es la clave de `cantidades[<id>]` en §12 |
| `lineas[].nombre`, `lineas[].unidad` | Para mostrar. La unidad es la del momento en que se armó la entrega |
| `lineas[].enviada` | Lo que salió: con esto se **precarga** la cantidad a confirmar |
| `lineas[].recibida` | Lo que se confirmó. `null` hasta la recepción |
| `requiere_edificio` | `true` si hay que elegir `edificio_id` al recibirla (§12): la entrega **no tiene edificio** (anteriores al Cambio 523) **y** la institución lleva stock. `false` en el resto. Aditiva (PR 7a) |
| `edificios` | Entre cuáles elige quien recibe, `[{id, nombre}]`: los edificios activos vinculados a la institución que el usuario alcanza con `emergencia.recibir_kit`. `[]` si no hay nada que elegir (la entrega ya tiene edificio, la institución no lleva stock o no hay ninguno activo). Aditiva (PR 7a) |

La respuesta no trae la foto del remito: se guarda detrás de login y la ven la mesa y el equipo del
dispositivo desde el backoffice.

## 11. Una entrega

`GET /api/emergencia/entregas/{id}/` — **la misma forma** que cada elemento de §10. 404 si no existe o
es de un dispositivo donde el usuario no recibe kits.

## 12. Recibir una entrega

`POST /api/emergencia/entregas/{id}/recibir/` — `multipart/form-data`. **Requiere conexión**: no se
encola (la mesa está esperando la respuesta, y una recepción hecha mientras tanto desde el backoffice
daría 409).

| Campo | Tipo | Obligatorio | Regla |
|---|---|---|---|
| `uuid_cliente` | UUID | **sí** | Lo genera el celular al abrir la recepción. Identifica el envío (ver «Idempotencia») |
| `cantidades[<id del ítem>]` | entero ≥ 0 | **sí, uno por cada línea** | Cuánto llegó de ese ítem, aunque sea `0`. Ejemplo: `cantidades[12]=8` |
| `remito` | archivo | **sí** | Foto del remito. **Solo JPEG** (extensión `.jpg`/`.jpeg` y contenido JPEG de verdad), hasta **5 MB** |
| `observacion` | texto | no | Lo que la mesa tiene que saber |
| `edificio_id` | entero | **solo si la entrega trae `requiere_edificio: true`** | En qué edificio se recibe: lo recibido se **suma al stock de ese edificio**. Tiene que ser uno de `edificios` (§10). Si la entrega ya tiene edificio o la institución no lleva stock, se ignora |

Vale sobre una entrega `EN_CAMINO` y también sobre una `PREPARADA`. Respuesta **200**:

```json
{"estado": "RECIBIDA_CON_DIFERENCIAS",
 "diferencias": [{"item": 12, "enviada": 10, "recibida": 8}]}
```

- `estado`: `RECIBIDA` si todas las cantidades coinciden con lo enviado; `RECIBIDA_CON_DIFERENCIAS` si
  alguna difiere. **Llegar de más también es una diferencia.**
- `diferencias`: solo las líneas donde `recibida` es distinta de `enviada`; `[]` si llegó completa. El
  nombre del ítem sale de `lineas` (§10), por `item`.

Después de confirmada, la recepción **no se corrige**: no hay ruta para cambiar las cantidades.

### Idempotencia

- El mismo `uuid_cliente` enviado otra vez sobre la misma entrega devuelve **200** con el mismo cuerpo
  que la primera vez. **No se escribe nada** ni se vuelven a mirar las cantidades, el remito ni el edificio, pero
  el cuerpo del reenvío **sí se valida en su forma** (UUID, enteros): un reenvío mal formado es 400.
- Tras un **400**, se corrige y se reenvía con el **mismo** `uuid_cliente`: ese envío no escribió nada.
- **409 `UUID_EN_USO`**: ese identificador ya es el de la recepción de **otra** entrega.

```json
{"detail": "Ese identificador de envío ya se usó en otra recepción.", "code": "UUID_EN_USO"}
```

### La entrega ya no se puede recibir (409)

Otra guardia la confirmó —desde su teléfono, con otro `uuid_cliente`, o desde el backoffice— o la mesa
la canceló mientras se cargaba la recepción. No se escribe nada y el remito no se guarda.

```json
{"detail": "Entrega 2026-K-000031 cancelada por la mesa a las 15:02. Ya no se puede recibir.",
 "estado_actual": "CANCELADA"}
```

`estado_actual` es `RECIBIDA`, `RECIBIDA_CON_DIFERENCIAS` o `CANCELADA`. La app muestra `detail` y
recarga la lista de entregas.

### Errores de la recepción

400, con la misma forma que el de §6 (`code: "VALIDACION"`, `detail`, `non_field_errors` y una clave por
campo con error):

```json
{"remito": ["Falta la foto del remito."], "detail": "Falta la foto del remito.",
 "non_field_errors": ["Falta la foto del remito."], "code": "VALIDACION"}
```

| Clave | Cuándo |
|---|---|
| `uuid_cliente` | Falta o no es un UUID |
| `cantidades` | No viene ninguna; falta la de algún ítem de la entrega (el mensaje dice cuál); alguna no es un entero ≥ 0; viene la de un ítem que no es de la entrega |
| `remito` | Falta; no es JPEG; pasa de 5 MB |
| `edificio_id` | Falta con `requiere_edificio: true` («Elegí en qué edificio se recibe…»); no es un edificio vinculado a la institución, está inactivo o queda fuera del alcance de `emergencia.recibir_kit`; la institución lleva stock y no tiene ningún edificio activo («vinculale uno para recibir esta entrega») |

404: la entrega no existe o es de un dispositivo donde el usuario no recibe kits. 403 `SIN_MODULO`: el
usuario no recibe kits en ningún dispositivo.

## 13. M2 · Llegada de familias

La guardia del dispositivo recibe a la familia: la busca por DNI, acepta o rechaza la derivación,
confirma a cada persona con su ficha mínima y su cama, y cierra el ingreso (N de N, o con diferencia).
Sin derivación, ingresa igual o avisa a la mesa. Es **la misma secuencia y las mismas reglas** que la
pantalla E6 del backoffice: las dos llaman a las mismas funciones del servidor (RU-1, RU-2), así que lo
que una guardia hace desde la PC la otra lo ve desde el teléfono, y al revés.

Todas las rutas exigen el permiso **llegadas** (§2) y el alcance por dispositivo. **Requieren conexión**
(RU-3, RN-3.11): aceptar, confirmar y alojar trabajan sobre camas compartidas con toda la red y no se
encolan. La app avisa antes de empezar («Sin conexión: no podés reservar camas»). Lo único que se encola
es el **ingreso directo** (§13.10).

### 13.1 Recorrido

```
mis-dispositivos ─► buscar?dni= ─┬─ DERIVACION (PENDIENTE) ─► aceptar ─► integrantes ─► confirmar × N ─► alojar
                                 │                          └► rechazar                └► cerrar-diferencia
                                 │   DERIVACION (ACEPTADA) ─────────────► integrantes        └► cancelar-ingreso
                                 ├─ SIN_DERIVACION ─┬─ puede_ingresar_igual y plazas_libres ≥ 1 ─► ingreso-directo ─► integrantes …
                                 │                  └─ puede_avisar_a_la_mesa ─► avisar-mesa
                                 └─ ALOJADA (fin)
```

El estado del recorrido es **el del caso en el servidor**, no el del teléfono: ante cualquier 409 la
app recarga la pantalla que corresponde a `estado_actual`.

| `estado_actual` | Pantalla a la que vuelve la app |
|---|---|
| `DERIVADO` | M2-2 (la derivación sigue pendiente) |
| `INGRESO_EN_CURSO` | M2-3, integrantes |
| `ALOJADO`, `CERRADO` | M2-3 en modo lectura (familia alojada) |
| `EN_GESTION`, `NUEVO` | M2-1: el caso volvió a la mesa; buscar de nuevo |

### 13.2 Buscar a la familia

`GET /api/emergencia/dispositivos/{id}/buscar/?dni=30111222` — el DNI del responsable **o de cualquier
persona ya confirmada** de la familia. `{id}` es un dispositivo de «mis dispositivos».

Las diez claves vienen **siempre**; las que no aplican al resultado, en `null` (o `""`, o `false`).

```json
{"resultado": "DERIVACION", "dni": "30111222", "plazas_libres": 9,
 "mensaje": "",
 "derivacion": {
   "id": 55, "estado": "PENDIENTE", "plazas_pedidas": 7,
   "vence_en": "2026-11-12T12:00:00-03:00", "vencida": false,
   "derivada_en": "2026-11-12T10:00:00-03:00", "derivada_por": "Ana López",
   "caso": {"id": 184, "numero": "2026-C-000184", "estado": "DERIVADO", "prioridad": "ALTA", "total_declarado": 7},
   "responsable": {"nombre": "Rosa", "apellido": "Benítez", "dni": "30111222", "identidad_a_revisar": null},
   "grupo": {"menores_f": 2, "menores_m": 3, "adultos_f": 1, "adultos_m": 1, "mayores_f": 0, "mayores_m": 0,
             "dependientes": 0, "mayores_dependientes": 0, "lactantes": 1, "responsable_aparte": false},
   "necesidades": ["embarazo"], "telefono": "3624000000", "observaciones": "Vienen con un perro."},
 "alojada_aca": null, "alojada_en": "", "alojada_desde": null,
 "puede_ingresar_igual": false, "puede_avisar_a_la_mesa": false}
```

| `resultado` | Qué significa | Qué hace la app |
|---|---|---|
| `DERIVACION` | Hay una derivación `PENDIENTE` o `ACEPTADA` **hacia este dispositivo** | `PENDIENTE` → M2-2 (aceptar o rechazar). `ACEPTADA` → M2-3 con `derivacion.caso.id` |
| `SIN_DERIVACION` | No hay nada para este dispositivo. **Incluye** una derivación a otro dispositivo: no se dice cuál ni que existe (RU-9). La excepción es la derivación a **otro edificio de este mismo dispositivo**: sigue siendo `SIN_DERIVACION`, pero `derivada_a_otro_edificio` viene en `true` | M2-6: «Ingresar igual» si `puede_ingresar_igual` y `plazas_libres ≥ 1`; «Avisar a la mesa» si `puede_avisar_a_la_mesa`. Mostrar `mensaje` (si la derivación de acá venció, lo dice) |
| `ALOJADA` | La persona tiene una estadía abierta en la red | Mostrar `mensaje` y nada más. `alojada_aca`: si es en este dispositivo. `alojada_en` y `alojada_desde`, solo si el usuario puede ver ese dispositivo; si no, vacíos |

- `puede_ingresar_igual` y `puede_avisar_a_la_mesa` (Cambio 532, **aditivas**): solo con `SIN_DERIVACION`
  (en los otros resultados, `false`). Dicen si el usuario tiene el alcance para cada botón de M2-6:
  «Ingresar igual» y «Avisar a la mesa» valen con cualquier alcance del Equipo, también **Edificios**
  (decisión del PM del 24/11/2026: antes «Ingresar igual» exigía la institución entera). Con alcance Edificios,
  «Ingresar igual» es **solo con las camas de sus edificios**: `plazas_libres` ya cuenta solo esas (las camas
  de sectores sin edificio solo cuentan con alcance Institución). `puede_ingresar_igual` no mira las camas: el
  botón va si es `true` **y** `plazas_libres ≥ 1`. Un alcance Edificios sin edificios vigentes da `false`
  (fail-closed). Una app anterior que no las lee sigue andando: `ingreso-directo` contesta 404 solo si el
  usuario no tiene alcance (§13.10).
- `derivacion.edificio` (Cambio 553, **aditiva**): `{id, nombre}` del edificio al que se derivó la familia, o
  `null` si la derivación no lo trae. Solo con `DERIVACION`.
- `derivada_a_otro_edificio` y `edificio_derivado` (Cambio 553, **aditivas**): con `SIN_DERIVACION`, `true` y
  `{id, nombre}` cuando la familia ya tiene una derivación `PENDIENTE` o `ACEPTADA` hacia **otro edificio de
  este dispositivo**, fuera del alcance del usuario (en los demás casos, `false` y `null`). El `mensaje` ya trae
  el texto («La familia ya está derivada al edificio X de este dispositivo. No la avises a la mesa.») y
  `puede_avisar_a_la_mesa` / `puede_ingresar_igual` vienen en `false`: la app muestra `mensaje` y no ofrece
  ningún botón. Solo se nombra el edificio destino.
- `caso_abierto` y `puede_ingresar_con_caso` (Cambio 579, **aditivas**): con `SIN_DERIVACION`, si la familia ya
  tiene un caso abierto en cualquier estado (derivado a otra institución, sin tomar, alojado…), `caso_abierto`
  trae **solo** `{id, numero, familia, personas, estado, estado_texto, derivada_a, derivada_en,
  derivada_a_otra, en_este_dispositivo}` —`familia` es el apellido del responsable; `derivada_a` y `derivada_en`
  vienen **solo** si la derivación vigente es de **este** dispositivo: con la derivación (pendiente o aceptada),
  el ingreso en curso o el alojamiento en **otra institución** vienen en `null`, para que quien no tiene alcance
  sobre ella no se entere dónde está la familia (RU-9, decisión del PM del 23-nov-2026). `derivada_a_otra`
  (**aditiva**, booleano) es `true` en ese caso: la pantalla dice «derivada a otra institución» sin el nombre— y nada de la ficha, los contactos ni las fotos; si no, `null`. `derivacion` sigue en
  `null`. `puede_ingresar_con_caso` dice si «Ingresar» sobre ese caso está permitido desde este dispositivo
  (alcance sobre el dispositivo o sus edificios y camas libres, salvo que la familia ya esté alojada acá, donde no
  se miran las camas; no lo está si el caso es de otra institución y ya está ingresado o alojado). La app nueva
  ofrece «Ingresar con este caso» (`ingresar-con-caso`, si es `true`) o «Avisar a la mesa» (`avisar-con-caso`, si
  `puede_avisar_a_la_mesa`) en vez de cargar el Formulario 1 de nuevo (§13.10.1); la anterior no lee estas claves
  y sigue andando (§13.10). Con `caso_abierto`, **no** usar `puede_ingresar_igual`: puede venir en `true` aunque el
  caso no se pueda tomar.
- `plazas_libres` cuenta las camas libres de **todo el dispositivo** que el usuario alcanza (con alcance
  Edificios, las de sus edificios), **no** las del edificio de la derivación. Sirve para decidir el botón de
  M2-6 y como referencia; no anticipa cuántas reserva «Aceptar», que toma solo del edificio derivado
  (§13.3, Cambio 532).
- `responsable.identidad_a_revisar`: `{"nombre", "apellido"}` tal como los cargó quien relevó, cuando el
  DNI ya era de otra persona registrada y se envió con `identidad_en_conflicto` (§6). Viene **solo
  mientras la mesa no lo revisó**; si no, `null`. Es un aviso: la app lo muestra («Identidad a revisar: se
  cargó como Gómez, Pedro») y no bloquea nada (Cambio 486).
- `vencida: true` es una derivación pendiente con `vence_en` pasado que la mesa todavía no marcó: **se
  puede aceptar igual** (RN-3.3; la familia está en la puerta).
- `necesidades`: los avisos del Formulario 1 marcados en `true` (`embarazo`, `electrodependiente`,
  `medicacion_critica`, `mascotas`).
- `grupo.responsable_aparte`: con `true`, las franjas son los acompañantes y el responsable suma uno
  más a `caso.total_declarado` (§6). Con `false`, el responsable está contado en las franjas.
- 400 `dni` si viene vacío o no es un DNI.
- 429 pasado el tope de búsquedas **del usuario** (`emergencia_buscar`, 300 por hora, aparte del de
  identidad de §4): la búsqueda dice si un DNI está derivado o alojado en la red, y sin tope un token
  perdido enumera DNIs. Trae `Retry-After`; la app avisa y deja volver a buscar después. Un 403 no gasta
  la cubeta.

### 13.2.1 Derivaciones por recibir (Cambio 576)

`GET /api/emergencia/dispositivos/{id}/derivaciones/` — la lista que la web muestra en «Derivaciones por
recibir»: las familias derivadas a la sede que **esperan respuesta**. La app la muestra al elegir la sede,
antes del buscador por DNI, que se mantiene. `{id}` es un dispositivo de «mis dispositivos» con `admite: true`.
**Aditivo**: ninguna ruta ni clave existente cambia; una app anterior no la usa y sigue andando.

Sin parámetros. Respuesta 200: una **lista** (vacía si no hay ninguna), ordenada por `vence_en` ascendente
(la que vence antes, arriba), que es el orden de la web. Sin paginar: son las pendientes de una sede.

```json
[
  {"id": 55, "apellido": "Benítez", "personas": 7, "caso_numero": "2026-C-000184", "prioridad": "ALTA",
   "vence_en": "2026-11-12T12:00:00-03:00", "por_vencer": false,
   "edificio": {"id": 8, "nombre": "Edificio Norte"}}
]
```

| Clave | Qué es |
|---|---|
| `id` | `id` de la **derivación**: el mismo que `derivacion.id` de §13.2 y el que llevan `aceptar`/`rechazar` (§13.3, §13.4) |
| `apellido` | Apellido del responsable: la app dice «Familia Benítez» |
| `personas` | Cantidad de personas declaradas (`caso.total_declarado` de §13.2) |
| `caso_numero`, `prioridad` | Número del caso y su prioridad (`BAJA`, `MEDIA` o `ALTA`) |
| `vence_en` | ISO 8601 con zona |
| `por_vencer` | `true` si faltan **menos de 60 minutos** para `vence_en` o ya pasó (una vencida que la mesa todavía no marcó se acepta igual, §13.2): destacarla |
| `edificio` | `{id, nombre}` del edificio al que va la familia, o `null` si la derivación no lo trae |

- **Qué entra:** derivaciones `PENDIENTE` de casos `DERIVADO` hacia esa sede, las mismas que
  `llegadas_del_dispositivo` da a la web. Las aceptadas (ingreso en curso), rechazadas, vencidas y
  canceladas no aparecen.
- **Alcance (Cambio 523):** con alcance **Edificios**, solo las derivaciones de sus edificios; las que no
  tienen edificio, solo con alcance Institución. Es el mismo filtro de `buscar` y de `aceptar`.
- **Sin datos personales de más:** ni DNI, ni nombres de integrantes, ni domicilio, ni teléfono. Eso se
  ve al abrir la derivación (`buscar` por DNI, o `aceptar`).
- **Abrir una fila:** el flujo es el de §13.3 y §13.4 con `derivaciones/{id}/aceptar/` y
  `derivaciones/{id}/rechazar/`, usando el `id` de la fila. Para mostrar la tarjeta completa antes de
  decidir (necesidades, teléfono, observaciones), la app sigue pidiendo `buscar?dni=`, que necesita el DNI:
  esta lista no lo trae a propósito.
- **Errores:** 401 sin token; 403 `SIN_MODULO` sin `dispositivo.admitir` en ningún dispositivo; 404 si la
  sede no existe o es de otro dispositivo (el mismo cuerpo, no se nombra a nadie).
- Es de solo lectura, no gasta la cubeta de `emergencia_buscar` y necesita conexión como el resto de M2.
- `mis-dispositivos` sigue trayendo `derivaciones_pendientes`: es la cuenta de esta lista y sirve para
  decidir si pedirla.

### 13.2.2 Una derivación por recibir (Cambio 577)

`GET /api/emergencia/derivaciones/{id}/` — la tarjeta de M2-2 para decidir («Aceptar y reservar camas» o
«Rechazar») al tocar una fila de §13.2.1, **sin conocer el DNI**. `{id}` es el `id` de la fila. **Aditivo.**

La respuesta es **la misma** que `derivacion` de §13.2 (las mismas claves, `edificio` incluido), con una
sola diferencia: `responsable.identidad_a_revisar` viene **siempre `null`**. La tarjeta de la web tampoco lo
muestra al abrir una fila (el aviso aparece recién con el ingreso en curso); si la app lo necesita, lo sigue
obteniendo de `buscar?dni=`. Lo demás (nombre y DNI del responsable, teléfono, observaciones, necesidades,
franjas, quién derivó) es lo que la web ya muestra en esa tarjeta a quien tiene `dispositivo.admitir`.

```json
{"id": 55, "estado": "PENDIENTE", "plazas_pedidas": 7,
 "vence_en": "2026-11-12T12:00:00-03:00", "vencida": false,
 "derivada_en": "2026-11-12T10:00:00-03:00", "derivada_por": "Ana López",
 "edificio": {"id": 8, "nombre": "Edificio Norte"},
 "caso": {"id": 184, "numero": "2026-C-000184", "estado": "DERIVADO", "prioridad": "ALTA", "total_declarado": 7},
 "responsable": {"nombre": "Rosa", "apellido": "Benítez", "dni": "30111222", "identidad_a_revisar": null},
 "grupo": {"menores_f": 2, "menores_m": 3, "adultos_f": 1, "adultos_m": 1, "mayores_f": 0, "mayores_m": 0,
           "dependientes": 0, "mayores_dependientes": 0, "lactantes": 1, "responsable_aparte": false},
 "necesidades": ["embarazo"], "telefono": "3624000000", "observaciones": "Vienen con un perro."}
```

- **Permisos y alcance:** los de `aceptar` y `rechazar` (§13.3, §13.4): `dispositivo.admitir` y, con alcance
  Edificios, solo las derivaciones de sus edificios (Cambio 523). Fuera de alcance o inexistente: 404, el
  mismo cuerpo. Sin la capacidad, 403 `SIN_MODULO`. Sin token, 401.
- **Solo pendientes:** una derivación que ya no está pendiente (aceptada, rechazada, vencida por el cron o
  cancelada por la mesa) contesta el **409** `{detail, estado_actual}` que daría `aceptar`. La app recarga la
  lista; si `estado_actual` es `INGRESO_EN_CURSO`, sigue en M2-3 (§13.1).
- Solo lectura; consultas fijas, no dependen de los datos.

### 13.3 Aceptar la derivación

`POST /api/emergencia/derivaciones/{id}/aceptar/` (JSON). `{id}` es `derivacion.id` de §13.2.

```json
{"uuid_cliente": "6b1f…"}
```

`uuid_cliente` es opcional y **no se guarda**: aceptar no es idempotente. Si la respuesta se pierde y la
app reintenta, recibe 409 con `estado_actual: "INGRESO_EN_CURSO"` y sigue a los integrantes, que es lo
mismo que habría hecho con el 200.

Respuesta **200**:

```json
{"caso": {"id": 184, "numero": "2026-C-000184", "estado": "INGRESO_EN_CURSO", "prioridad": "ALTA", "total_declarado": 7},
 "reservadas": 5, "faltantes": 2, "mensaje": "Reservé 5 de 7 · faltan 2 camas",
 "integrantes": [{"n": 1, "estado": "SIN_CONFIRMAR", …}, …]}
```

- Reserva **hasta** `plazas_pedidas` camas, elegidas por el servidor (el sector con más libres primero),
  **solo del edificio de la derivación** (el que eligió la mesa al derivar; sin edificio, de todo el
  dispositivo). Por eso `faltantes` puede ser mayor que cero aunque `plazas_libres` de §13.2 —que cuenta el
  dispositivo entero— alcanzara (Cambio 532).
  Menos de las pedidas es válido: `faltantes > 0` y la app muestra `mensaje`. Se puede seguir.
- `integrantes`: las N filas de la familia (§13.5), todas sin confirmar.
- 400 `plazas`: el edificio de la derivación no tiene **ninguna** cama libre («Sin plazas · rechazá con motivo o liberá
  camas»), o una cama se ocupó mientras se aceptaba (volver a tocar «Aceptar»).
- 409: otra guardia ya la aceptó (desde su teléfono o desde el backoffice), la mesa la canceló o el cron
  la venció.

### 13.4 Rechazar la derivación

`POST /api/emergencia/derivaciones/{id}/rechazar/` (JSON).

| Campo | Obligatorio | Regla |
|---|---|---|
| `motivo` | **sí** | `SIN_PLAZAS` (Sin plazas), `NO_CUMPLE_PERFIL` (No cumple perfil), `NO_LLEGO` (No llegó), `OTRO` |
| `observacion` | con `OTRO` | Qué pasó |

Respuesta **200** `{"caso_estado": "EN_GESTION"}`: el caso volvió a la mesa con el motivo. 400 `motivo`
u `observacion`; 409 si ya no estaba pendiente.

### 13.5 Integrantes (M2-3)

`GET /api/emergencia/casos/{id}/integrantes/` — `{id}` es `caso.id`.

```json
{"caso": {"id": 184, "numero": "2026-C-000184", "estado": "INGRESO_EN_CURSO", "prioridad": "ALTA", "total_declarado": 7},
 "derivacion": {"id": 55},
 "integrantes": [
   {"id": 311, "n": 1, "estado": "CONFIRMADA", "ficha_completa": false,
    "persona": {"id": 9, "nombre": "Benítez, Rosa", "dni": "30111222"},
    "responsable": {"id": 9, "nombre": "Benítez, Rosa", "dni": "30111222"},
    "plaza": {"id": 41, "codigo": "B-12", "nombre": "B-12 (Pabellón B)"},
    "parentesco": "Jefe/a de hogar",
    "confirmada_en": "2026-11-12T10:20:00-03:00", "egresado_en": null, "puede_quitarse": false},
   {"id": 312, "n": 2, "estado": "SIN_CONFIRMAR", "ficha_completa": false, "persona": null, "responsable": null,
    "plaza": null, "parentesco": "", "confirmada_en": null, "egresado_en": null, "puede_quitarse": false}],
 "confirmadas": 1, "total_declarado": 7, "declaradas_al_relevar": 7, "con_ficha_incompleta": 1}
```

| Clave | Qué es |
|---|---|
| `derivacion.id` | La derivación aceptada de **este** ingreso. Si la mesa vuelve a derivar el caso al mismo dispositivo y se acepta de nuevo, cambia. La app la guarda con la pantalla y la manda como `derivacion` en los cierres de §13.9 |
| `integrantes[].n` | Número de la persona en la familia (sin huecos salvo que se haya quitado una agregada, §13.5): va en las rutas de §13.6 a §13.8 |
| `integrantes[].estado` | `SIN_CONFIRMAR`, `CONFIRMADA` o `EGRESADA` (confirmada que ya se fue) |
| `integrantes[].ficha_completa` | Secciones 4 a 8 con algún dato o «sin datos». `false` → «ficha incompleta» |
| `integrantes[].persona` | La persona confirmada (legajo); `null` hasta confirmar |
| `integrantes[].responsable` | Solo en `n` 1: el responsable que cargó el caso, `{id, nombre, dni}`, **también sin confirmar** (Cambio 521). La app rotula con él la persona 1 en vez de «Persona 1». En las demás, `null` |
| `integrantes[].plaza` | La cama **de hoy** (si la cambiaron desde el mapa, la nueva) |
| `integrantes[].es_adulto` | (Cambio 553, **aditiva**) `true` solo si la persona está `CONFIRMADA`, sin egresar y con 18 años cumplidos (por la fecha de la ficha o la del legajo): la misma regla con la que el servidor valida `adulto_responsable_orden`. La app ofrece en el selector las filas con `es_adulto` y excluye la fila propia |
| `integrantes[].id` | (Cambio 539, **aditiva**) La clave de la **fila**, no de la persona: `n` se reusa cuando se quita una agregada y se suma otra, `id` no. «Quitar persona» lo reenvía en el cuerpo. Una app que no lo lee sigue andando |
| `integrantes[].puede_quitarse` | (Cambio 537, **aditiva**) `true` si la persona se agregó en la puerta con «Agregar persona», sigue `SIN_CONFIRMAR` y el ingreso está en curso: la app ofrece «Quitar persona». Nunca es `true` para el responsable ni para las del Formulario 1 (`n` de 1 a `declaradas_al_relevar`). Una app que no la lee sigue andando |
| `confirmadas` / `total_declarado` | El contador «1 de 7 confirmadas» |
| `declaradas_al_relevar` | Lo que dijo el Formulario 1. Si `total_declarado` es mayor, «llegaron 8 sobre 7» |

Con `confirmadas == total_declarado` la app ofrece «Familia alojada» (§13.9); con `0 < confirmadas <
total_declarado`, «Cerrar con diferencia»; con `0`, «Cancelar ingreso».

Abre con el ingreso aceptado: `INGRESO_EN_CURSO`, `ALOJADO` o `CERRADO` (la app vuelve acá después de
cerrar). Antes de aceptar o después de un rechazo, una cancelación o un vencimiento, 409 con `estado_actual`
y un `detail` que dice qué pasó y qué hacer. Es **el mismo** `{detail, estado_actual}` en el `GET` y en
cualquier acción sobre el caso (`POST`/`PATCH` de §13.5 a §13.9): lo arma el servidor con una sola regla.

| Qué pasó | `detail` | `estado_actual` |
|---|---|---|
| La derivación sigue pendiente: todavía no se aceptó (§13.3) | «El caso 2026-C-000184 ya no está para esto. Buscá a la familia de nuevo.» | `DERIVADO` |
| El cron la venció | «La derivación venció a las 12:00. Pedile a la mesa que vuelva a derivar o ingresala igual si tenés plazas.» | `EN_GESTION` |
| La mesa la canceló | «La mesa canceló la derivación. Si la familia está en la puerta, avisale a la mesa.» | `EN_GESTION` |
| La guardia la rechazó o canceló el ingreso | «La derivación ya fue rechazada o el ingreso se canceló. Buscá a la familia de nuevo.» | `EN_GESTION` o `NUEVO` |
| Un cierre de §13.9 trajo una `derivacion` que ya no es la del caso (solo en esos `POST`) | «El ingreso del caso 2026-C-000184 cambió: la derivación que viste ya no es la vigente. Recargá la pantalla.» | El de hoy |

La app no compara `detail`: lo muestra, y recarga con `estado_actual` (§13.1).

**Agregar persona** (RN-3.8): `POST /api/emergencia/casos/{id}/integrantes/` con `{"uuid_cliente": "…"}`
(obligatorio). Respuesta **201** `{"integrante": {…fila…}, "total_declarado": 8}`; el reenvío del mismo
`uuid_cliente` devuelve **200** con la misma fila, sin sumar otra. La persona nueva no tiene cama
reservada: se elige una libre al confirmarla.

**Quitar persona** (Cambios 537 y 539): `POST /api/emergencia/casos/{id}/integrantes/{n}/quitar/`, cuerpo **opcional**
`{"id": 311}` con el `id` de la fila que la pantalla mostró (§13.5). Con `id`, si ese ya no es el de la fila que hoy
tiene el número `n` (se quitó, se agregó otra y reusó el número), el pedido es un reenvío tardío: **200** con
`ya_estaba_quitada: true` y no se toca nada. Sin `id` (app vieja) actúa sobre el número, como antes. Un `id` que no es entero (o `null`) es **400** con el
error en `id`. Deshace
«Agregar persona» cuando la guardia se equivocó. Respuesta **200** `{"n": 8, "total_declarado": 7,
"ya_estaba_quitada": false}`; repetirla (reintento, doble toque) devuelve **200** con `ya_estaba_quitada: true` y
no toca nada, pero **solo si la traza del caso dice que esa persona se quitó**: un `n` que nunca existió es **400**
(`orden`: «Esa persona no es de esta familia»). Si la baja deja a la derivación con más camas reservadas que personas
sin confirmar, se libera la sobrante (la de la plaza con id más alto) sin que la app haga nada. Solo se quita a quien se agregó en la puerta y todavía no se confirmó (`puede_quitarse` de la fila):
si no, **400** `{"orden": ["Solo se puede quitar a quien se agregó en la puerta y todavía no ingresó. …"]}` (el
responsable, una persona del Formulario 1 o una ya confirmada). Con el ingreso que ya no está en curso, **409** con
`estado_actual` (§13.1); sin alcance sobre el edificio de la derivación, **404**. `total_declarado` baja en uno y
queda en la traza del caso. Como la numeración no se compacta, tras quitar la persona 8 la siguiente que se agregue
recibe el 8 de nuevo; si se quita una del medio queda un hueco, y `n` **ya no llega siempre hasta `total_declarado`**:
la app usa el `n` de cada fila y no lo calcula.

### 13.6 Una persona y su ficha

`GET /api/emergencia/casos/{id}/integrantes/{n}/` — la fila de §13.5 más:

- `ficha`: el Formulario 2 guardado (§13.11), para precargar la pantalla. `{}` sin confirmar, salvo la
  **persona 1** sin confirmar y sin ficha guardada, que llega precargada con el responsable (Cambio 521):
  `{"parentesco": {"parentesco": "JEFE"}, "datos_personales": {"dni", "nombre", "apellido", …}}` con lo que el
  legajo tenga (sexo, nacimiento) y el teléfono del Formulario 1. Es solo lo inicial: se confirma igual (§13.8).
- `secciones_incompletas`: los rótulos de las secciones 4 a 8 que faltan, en orden («Educación», …).
- `identidad_a_revisar`: en la persona 1 (el responsable), la misma marca que `responsable` de §13.2;
  en las demás personas, y cuando no hay marca o ya se revisó, `null`.

404 si `n` no es de la familia.

**Completar la ficha** (secciones 4 a 8, con el ingreso en curso o la familia ya alojada):
`PATCH /api/emergencia/casos/{id}/integrantes/{n}/` (JSON).

```json
{"ficha": {"educacion": {"nivel_educativo": "PRIMARIO", "asiste_escuela": true},
           "vacunacion": {"sin_datos": true}}}
```

Cada sección **que viene** reemplaza a la guardada; las que no vienen quedan como estaban. Las tres del
mínimo no se cambian por acá. Respuesta **200** `{"ficha_completa": false, "secciones_incompletas":
["Salud y medicación", "Trabajo", "Observaciones, mascotas y adulto responsable"]}`. 400 `orden` si la
persona todavía no se confirmó, o por campo si un valor no es del tipo.

### 13.7 Mapa de camas

`GET /api/emergencia/dispositivos/{id}/plazas/?caso=184` — para elegir la cama de una persona.

```json
{"caso": 184,
 "sectores": [
   {"sector": {"id": 3, "nombre": "Pabellón A", "perfil": "Familias", "edificio": {"id": 2, "nombre": "Edificio Central"}},
    "plazas": [
      {"id": 41, "codigo": "A-01", "nombre": "A-01 (Pabellón A)", "estado": "RESERVADA_FAMILIA",
       "elegible": true, "texto": "Reservada para esta familia", "tono": "warning", "detalle": ""},
      {"id": 42, "codigo": "A-02", "nombre": "A-02 (Pabellón A)", "estado": "OCUPADA",
       "elegible": false, "texto": "Ocupada", "tono": "info", "detalle": ""}],
    "total": 40, "libres": 12, "reservadas_familia": 7}]}
```

| `estado` | Elegible | Qué es |
|---|---|---|
| `RESERVADA_FAMILIA` | sí | Guardada para **esta** familia al aceptar. Son las que se eligen por defecto (resaltadas) |
| `LIBRE` | sí | Libre, sin reserva. Para cuando la familia creció o se cambia la cama |
| `OCUPADA` | no | Con una persona alojada |
| `FUERA_SERVICIO` | no | `detalle` trae el motivo |
| `RESERVADA` | no | Guardada para **otra** persona o familia. No se dice para quién |

- `sector.edificio` (Cambio 553, **aditiva**): `{id, nombre}` del edificio del sector, o `null` si no tiene.
  Con alcance Edificios solo vienen los sectores de los edificios del usuario.
- La app mira solo `elegible` para dejar elegir. `texto` y `tono` son los del backoffice: se pueden
  ignorar.
- `?caso=` tiene que ser un caso derivado a **este** dispositivo (si no, 404). Sin él, ninguna cama
  sale `RESERVADA_FAMILIA`.
- Sectores activos que tienen camas, por nombre; camas por código, **a lo sumo 200 por sector** (`total`
  dice cuántas hay).

### 13.8 Confirmar a una persona (M2-4)

`POST /api/emergencia/casos/{id}/integrantes/{n}/confirmar/` (JSON).

```json
{"uuid_cliente": "0c6e…",
 "plaza_id": 41,
 "ficha": {
   "parentesco": {"parentesco": "HIJO"},
   "datos_personales": {"dni": "45111222", "nombre": "Juan", "apellido": "Benítez", "sexo": "M",
                        "fecha_nacimiento": "2012-03-10"},
   "avisos_salud": {"embarazo": false, "discapacidad": false, "electrodependiente": false,
                    "medicacion_critica": false, "alergias_graves": false},
   "observaciones": {"adulto_responsable": "Rosa Benítez"}}}
```

| Campo | Obligatorio | Regla |
|---|---|---|
| `uuid_cliente` | **sí** | Lo genera el celular al abrir la ficha. Ver «Idempotencia» |
| `ficha` | **sí** | El Formulario 2 (§13.11): el mínimo y, si se quiere, las secciones 4 a 8 |
| `plaza_id` | **sí** | Una cama `elegible` de §13.7 |

En **una** transacción: alta mínima de la persona si no está en el legajo, su vínculo con el
responsable, la estadía en esa cama (la reserva de la familia se consume) y la fila confirmada. Si algo
falla no queda nada a medias.

Respuesta **201**:

```json
{"integrante": {"n": 2, "estado": "CONFIRMADA", "ficha_completa": false, "persona": {…}, "plaza": {…}, …},
 "confirmadas": 2, "total_declarado": 7, "reserva_liberada": false}
```

`reserva_liberada: true` cuando la persona entró en una cama `LIBRE` y la familia ya tenía más camas
reservadas que personas por confirmar: el servidor devolvió una (la familia nunca retiene camas de más).

**Idempotencia.** El mismo `uuid_cliente` otra vez sobre la misma persona devuelve **200** con la misma
fila, sin escribir nada. La persona confirmada por **otro** envío (otra guardia, desde el teléfono o el
backoffice) es **409**.

Errores 400 (`code: "VALIDACION"`, una clave por campo, **con el nombre plano del campo de la ficha**):

| Clave | Cuándo |
|---|---|
| `parentesco`, `parentesco_otro` | Falta el parentesco, o el texto con `OTRO` |
| `dni` | Falta o no es un número de DNI («Sin un número de DNI válido no se puede confirmar… cerrá con diferencia»); la persona ya está confirmada en esta familia; ya tiene una estadía abierta en la red (dice dónde solo si el usuario puede ver ese dispositivo) |
| `nombre`, `apellido`, `sexo`, `fecha_nacimiento` | Faltan (si la persona ya está en el legajo, alcanza con el DNI) |
| `embarazo`, `discapacidad`, `electrodependiente`, `medicacion_critica`, `alergias_graves` | Sin responder: las cinco van, aunque sea `false` |
| `medicacion_critica_nombre`, `medicacion_critica_tiene_dosis` | Con `medicacion_critica: true` |
| `adulto_responsable` | La persona tiene menos de 16 años |
| `adulto_responsable_orden` | No es un adulto confirmado de esta familia (con `adulto_responsable_orden`) |
| `plaza` | Sin `plaza_id`; la cama no es de este dispositivo, está ocupada, fuera de servicio o reservada para otra persona; no queda ninguna cama libre («Sin cama libre · liberá una o cerrá con diferencia») |
| `orden` | `n` no es de la familia |
| otra clave de la ficha | El valor no es del tipo (opción fuera de lista, fecha ilegible, texto largo) |

### 13.9 Cerrar el ingreso

**Familia alojada** (M2-5, con N de N confirmadas): `POST /api/emergencia/casos/{id}/alojar/` (JSON).

| Campo | Obligatorio | Regla |
|---|---|---|
| `sector` | no | `id` de un sector del dispositivo (los de §13.7). Preseleccionar el de las camas de la familia |
| `aula` | no | Aula o dormitorio, hasta 80 caracteres |
| `tarjeta_entregada` | no | Booleano |
| `tarjeta_numero` | con la tarjeta entregada | Hasta 40 caracteres |
| `encargado` | no | **Obsoleto, se ignora**: quien recibe es siempre el usuario autenticado (el servidor guarda su id y su nombre). Se sigue aceptando para las versiones viejas de la app; la app nueva no lo manda |
| `derivacion` | no | `derivacion.id` de §13.5 (ver «La derivación vista», abajo) |

**Cerrar con diferencia** (RN-3.9, llegaron menos, con al menos una confirmada):
`POST /api/emergencia/casos/{id}/cerrar-diferencia/` con `{"motivo", "observacion", "derivacion"}`. `motivo`:
`QUEDO_CON_FAMILIARES`, `NO_LLEGO` (No llegó al centro), `DERIVADO_A_SALUD`, `OTRO` (con `observacion`
obligatoria). Es también el cierre para quien no sabe su número de DNI: `OTRO` y contarlo.

**Cancelar el ingreso** (sin nadie confirmado; el caso vuelve a la mesa):
`POST /api/emergencia/casos/{id}/cancelar-ingreso/` con `{"motivo", "derivacion"}` (`motivo`: texto
obligatorio, hasta 200).

**La derivación vista** (Cambio 477): los tres aceptan `derivacion`, **opcional**, con el `derivacion.id`
de §13.5. Ninguno de los tres es idempotente y los tres actúan sobre la **última** derivación del caso:
si la respuesta de un cancelar se pierde y, antes del reintento, la mesa vuelve a derivar al mismo
dispositivo y otra guardia acepta, el reintento sin `derivacion` cancelaría ese ingreso **nuevo** con el
motivo viejo. Con `derivacion`, el servidor lo compara (con el caso bloqueado) **antes** de mirar el estado:

| Caso (cancelar-ingreso) | Respuesta |
|---|---|
| (a) Primer envío, `derivacion` es la del ingreso | **200** como siempre |
| (b) Reintento de un cancelar que **sí llegó**, sin nueva derivación | **409** de estado, `estado_actual: EN_GESTION` (o `NUEVO`): **se hizo**, la app sigue a M2-1 |
| (c) Reintento después de que la mesa volvió a derivar al mismo dispositivo (aceptada o todavía pendiente) | **409** «El ingreso del caso … cambió: la derivación que viste ya no es la vigente. Recargá la pantalla.», `estado_actual` el de hoy (`INGRESO_EN_CURSO`, `DERIVADO`…). No cancela nada |
| (d) `derivacion` que no existe o es de otro caso | El mismo **409** de (c): no se dice si existe. Un valor que no es un entero ≥ 1 es **400** `derivacion` |
| (e) Sin `derivacion` (o `null`) | Como antes del Cambio 477 (la app publicada sigue andando) |

Si la mesa volvió a derivar a **otro** dispositivo, el caso deja de ser de esta guardia y la respuesta es
**404**, con o sin `derivacion`. `alojar` y `cerrar-diferencia` siguen la misma regla: `derivacion` vieja
→ el 409 de (c) sin escribir nada.

Las tres responden **200** con la misma forma:

```json
{"estado": "ALOJADO", "total_alojado": 5, "liberadas": 2}
```

| | `estado` | `total_alojado` | `liberadas` |
|---|---|---|---|
| Alojar | `ALOJADO` | N | Reservas que sobraban (la mesa pidió más camas que personas) |
| Diferencia | `ALOJADO` | Las confirmadas | Las reservas sin usar |
| Cancelar | `EN_GESTION` (o `NUEVO` si era un ingreso directo) | `null` | Todas las de la familia |

`estado` puede ser `CERRADO` si al alojar ya no quedaba nadie con estadía abierta. 400 por campo, o en
`non_field_errors` cuando la acción no corresponde al contador (alojar con alguien sin confirmar,
diferencia sin nadie o con todos confirmados, cancelar con alguien confirmado). 409 si el ingreso ya no
está en curso.

### 13.10 Sin derivación: ingresar igual o avisar a la mesa (M2-6)

**Ingresar igual**: `POST /api/emergencia/dispositivos/{id}/ingreso-directo/` — `multipart/form-data`,
el **mismo Formulario 1 de §6** con dos diferencias: **no** lleva `relevado_en`, y `direccion` y
`localidad` son opcionales (sin ellas valen las del dispositivo). Exige al menos una cama libre.

Respuesta **201**:

```json
{"caso": {"id": 190, "numero": "2026-C-000190", "estado": "INGRESO_EN_CURSO", "prioridad": "MEDIA", "total_declarado": 3},
 "reservadas": 3, "faltantes": 0, "integrantes": [{"n": 1, "estado": "SIN_CONFIRMAR", …}, …]}
```

El caso nace con origen dispositivo y el ingreso ya en curso (sin pasar por la mesa), con las camas que
alcanzaron reservadas: se sigue en §13.5. **Es lo único de M2 que se encola sin señal** (RU-3): la
cola reintenta con el **mismo** `uuid_cliente` hasta recibir 200 o 201; el reenvío devuelve **200** con
el mismo caso y lo que reservó la primera vez, sin volver a mirar las camas. 409 `UUID_EN_USO` si ese
identificador ya creó un caso de otro usuario. 400 como §6 —incluido el de «DNI ya registrado» con
`persona_registrada`, y `identidad_en_conflicto` para enviar con identidad a revisar—, más `plazas` (no hay camas libres; mostrar
«Avisar a la mesa») y `dispositivo` (no recibe familias). Exige alcance del Equipo sobre el dispositivo: con
alcance **Institución**, camas de cualquier edificio y las sin edificio; con alcance **Edificios** (decisión del
PM del 24/11/2026), **solo camas de sus edificios** vigentes, y el caso queda en el edificio de la cama
elegida. Si en sus edificios no hay camas libres, contesta 400 `plazas` (como sin camas) y `plazas_libres` de
`buscar` ya viene en 0 para él. Sin alcance (o con Edificios sin edificios vigentes) contesta 404, como un
dispositivo ajeno; la app no ofrece el botón si `puede_ingresar_igual` es `false` o `plazas_libres` es 0
(§13.2, Cambio 532). Las camas se reservan **todas en un mismo edificio** —el que tiene más libres entre las
suyas—, que queda como el edificio del ingreso; si no alcanzan, faltan. Con alcance Edificios, tomar el caso
abierto de este dispositivo (derivación pendiente, ingreso en curso o alojado) exige que su derivación sea de uno de sus
edificios; si es de otro, contesta 404 y no devuelve integrantes.

**Avisar a la mesa**: `POST /api/emergencia/dispositivos/{id}/avisar-mesa/` — el mismo cuerpo. Crea el
caso `NUEVO` con la marca «En la puerta de …»; la mesa lo deriva y la guardia busca de nuevo. No exige
camas. Respuesta **201** (o **200** en el reenvío) `{"caso": {…}}`. Idempotente igual que el ingreso
directo. Vale con cualquier alcance del Equipo, también Edificios (Cambio 532; antes contestaba 404).

**400 si la familia ya está derivada a este dispositivo** (Cambio 553): si el DNI del responsable tiene una
derivación `PENDIENTE` o `ACEPTADA` hacia este mismo dispositivo, de cualquier edificio, el servidor rechaza con
`{"detail": "La familia ya está derivada al edificio X de este dispositivo. No la avises a la mesa.", "code":
"VALIDACION", "non_field_errors": [...]}` y **no crea el caso**. Es el mismo texto de `mensaje` de §13.2. Un
reintento con el mismo `uuid_cliente` de un aviso ya creado no pasa por esta guarda.

**Una familia, un caso abierto** (Cambio 579, **aditivo**): `ingreso-directo` y `avisar-mesa` no abren un caso
si la familia ya tiene uno abierto; lo **suman** y la respuesta trae el mismo cuerpo de siempre más
`"ya_tenia_caso": true` (**201**, o **200** en el reenvío). El envío que **se sumó** a un caso existente no deja
un caso con su `uuid_cliente`, así que el servidor lo anota en el caso: el reenvío del mismo `uuid_cliente`
devuelve **200** con ese caso y **no ejecuta nada de nuevo** (no cancela otra derivación que la mesa haya hecho
mientras tanto, no suma las personas dos veces, no mira las camas):

- `ingreso-directo`: el ingreso se hace sobre el caso existente. Con una derivación **pendiente a otra
  institución**, se cancela sola (se liberan las camas que tuviera, queda en el historial y la mesa lo ve). Con
  el caso **alojado en este dispositivo**, las personas que llegan después se suman a ese caso y el ingreso vuelve
  a estar en curso para confirmarlas (decisión 8): la respuesta trae `reservadas: 0` y `faltantes` = las personas
  sumadas, porque para ellas todavía no se reservó nada.
- `avisar-mesa`: el aviso se suma al caso (marca «En la puerta de …»; con una derivación pendiente a otra
  institución, la cancela y la mesa ve a la familia esperando en la puerta).
- **400** (`code: "VALIDACION"`, con `detail` legible, como cualquier error de campo) cuando **no** se puede sumar
  desde este dispositivo. Si el caso está ingresado o alojado en **otra institución** (no se ingresa acá, y
  tampoco se avisa: no hay nada que avisar), el cuerpo trae además `caso_abierto` (las mismas claves de §13.2,
  con `derivada_a` y `derivada_en` en `null` y `derivada_a_otra` en `true`). Con el caso **alojado en este dispositivo**, `avisar-mesa` rechaza:
  la familia ya está alojada. Si la derivación
  pendiente es a este mismo dispositivo (se acepta en vez de ingresar igual) o a otro edificio de él, solo el
  `detail`. La app anterior muestra el `detail`; la nueva puede leer `caso_abierto`. `POST /casos/` (§6) devuelve 200 en vez de 400 (la mesa, desde la web, es la única que abre un
  caso nuevo para una familia que ya tiene uno, con un motivo).

### 13.10.1 Con el caso que la familia ya tenía (Cambio 658)

Las dos salidas de «Esta familia ya tiene un caso abierto», **sin Formulario 1**. El cuerpo es JSON con el `dni` que
devolvió `buscar`; el caso lo resuelve el servidor y un id de caso en el cuerpo no se lee:

```json
{"dni": "33444555"}
```

- `POST /api/emergencia/dispositivos/{id}/ingresar-con-caso/`: ingresa a la familia sobre ese caso. Responde **200**
  con el mismo cuerpo que `ingreso-directo` y `ya_tenia_caso: true`; se sigue en §13.5. Una derivación pendiente a
  otra institución se cancela sola. Con la familia **alojada acá**, el ingreso vuelve a estar en curso con una
  persona más para confirmar (`reservadas: 0`, `faltantes` = las sumadas).
- `POST /api/emergencia/dispositivos/{id}/avisar-con-caso/`: suma el aviso al caso. Responde **200** con
  `{"caso": {…}, "ya_tenia_caso": true}`. No exige camas.

No llevan `uuid_cliente` ni se encolan sin señal. Repetir `ingresar-con-caso` con el ingreso ya en curso devuelve el
mismo ingreso sin escribir nada; repetir `avisar-con-caso` no abre otro caso, pero deja otra línea en el historial.

Errores: **400** `VALIDACION` en `dni` (falta, la familia ya no tiene un caso abierto o tiene una derivación
pendiente a este dispositivo), en `plazas` (no hay camas libres) o con `caso_abierto` (ingresada o alojada en otra
institución); **404** sin alcance sobre el dispositivo o el edificio del caso; **409** si el caso cambió mientras
tanto; **429** por el tope de `emergencia_buscar`, que comparten con la búsqueda. Ante un 400 o un 409, la app
muestra el `detail` y vuelve a buscar.

### 13.11 La ficha individual (Formulario 2)

Esquema **fijo y versionado** (decisión 6 del PM). La única definición es
`ESQUEMA_FICHA` en `programas/services/emergencia_ficha.py` (reexportado por `emergencia_alojar`); lo de abajo es su copia para la app.
Se manda anidada por sección; lo que no es del esquema se ignora. Una pregunta sin responder **no se
manda** (o se manda `null` o `""`); `false` **es** una respuesta. Lo que se guarda lleva además
`"version": 1`.

| Sección | Campo | Tipo | Mínimo |
|---|---|---|---|
| `parentesco` | `parentesco` | `JEFE`, `CONYUGE`, `HIJO`, `OTRO` | **sí** |
| | `parentesco_otro` | texto ≤ 80 | con `OTRO` |
| `datos_personales` | `dni` | texto ≤ 12 (se queda con los dígitos; con letras, 400) | **sí** |
| | `nombre`, `apellido` | texto ≤ 120 | **sí** (los completa el legajo si la persona existe) |
| | `sexo` | `F`, `M`, `X` | **sí** (ídem) |
| | `fecha_nacimiento` | `AAAA-MM-DD` | **sí** (ídem; vale aproximada) |
| | `fecha_nacimiento_aproximada` | booleano | no |
| | `telefono` | texto ≤ 40 | no. Con valor, 8 a 15 dígitos (se normaliza); si no, 400 `telefono` |
| | `documento_extraviado` | booleano | no |
| `avisos_salud` | `embarazo`, `discapacidad`, `electrodependiente`, `medicacion_critica`, `alergias_graves` | booleano | **las cinco respondidas** |
| | `medicacion_critica_nombre` | texto ≤ 200 | con `medicacion_critica: true` |
| | `medicacion_critica_tiene_dosis` | booleano | con `medicacion_critica: true` |
| | `alergias_graves_detalle` | texto ≤ 200 | no |
| `educacion` | `nivel_educativo` | `SIN_INSTRUCCION`, `INICIAL`, `PRIMARIO`, `SECUNDARIO`, `TERCIARIO`, `UNIVERSITARIO` | no |
| | `escuela` | texto ≤ 200 | no |
| | `asiste_escuela` | booleano | no |
| `vacunacion` | `esquema_al_dia` | booleano | no |
| | `vacunacion_observacion` | texto ≤ 500 | no |
| `salud` | `obra_social` | texto ≤ 120 | no |
| | `enfermedades_cronicas`, `medicacion_habitual` | texto ≤ 500 | no |
| `trabajo` | `ocupacion`, `ingresos` | texto ≤ 200 | no |
| `observaciones` | `observaciones` | texto ≤ 1000 | no |
| | `mascotas` | booleano | no |
| | `adulto_responsable` | texto ≤ 200 | **sí si la persona tiene menos de 16 años** |
| | `adulto_responsable_orden` | texto ≤ 3 (el `orden` de la persona) | no. Opcional y **todavía sin uso en la app**: si viene, tiene que ser un adulto (18 años o más) ya confirmado de la misma familia, y el servidor copia su nombre en `adulto_responsable`. Sin él, `adulto_responsable` sigue siendo texto libre (pendiente de la app: ofrecer un selector con los adultos confirmados). Al guardar una sección que no sea «observaciones», o «observaciones» sin ninguno de los dos campos, se conservan los valores guardados y no se revalida el adulto |

Las secciones 4 a 8 (`educacion` a `observaciones`) aceptan además `"sin_datos": true` («pregunté y no
hay nada que cargar»), que cuenta como sección completa. `ficha_completa` es `true` cuando las cinco
tienen algún dato o `sin_datos`. Los nombres de campo no se repiten entre secciones: por eso los
errores 400 usan el nombre plano del campo.

## 14. Plazas y estadías (lectura) — Cambio 596

Vale para **cualquier** institución y edificio, de Emergencia o no. Quién ve qué es el alcance de la web
(`dispositivo.ver` con `q_edificios_en_alcance`); el permiso de módulo es el de todo el namespace. Un
edificio o una institución ajenos, desvinculados o fuera de alcance contestan **404**, igual que un id
inexistente. Las fechas son ISO 8601 con zona.

**Perfil.** `GET /api/emergencia/perfil/` suma la clave aditiva `plazas`: `true` si el usuario ve al menos
un edificio con `dispositivo.ver` en su alcance. Las demás claves no cambian.

| Método y ruta | Para qué |
|---|---|
| `GET /api/emergencia/edificios/` | Un ítem por par institución-edificio en alcance, por nombre de edificio, sin paginar |
| `GET /api/emergencia/dispositivos/{d}/edificios/{e}/mapa/` | El mapa de camas del edificio con las acciones que el usuario puede ejercer |
| `GET /api/emergencia/dispositivos/{d}/edificios/{e}/estadias/?estado=&sector=&q=&page=` | Las estadías de la institución en ese edificio, paginadas de a 25; `q` busca por DNI o nombre (§14) |

```json
// edificios/
[{"dispositivo": {"id": 7, "nombre": "Sede Central"},
  "edificio": {"id": 3, "nombre": "Edificio Alfa", "direccion": "Calle 1 100, Resistencia, Chaco"},
  "resumen": {"total": 6, "libres": 3, "ocupadas": 1, "reservadas": 1, "prestadas": 1, "fuera_servicio": 0}}]

// mapa/
{"dispositivo": {"id": 7, "nombre": "Sede Central", "estado": "ACTIVO"},
 "edificio": {"id": 3, "nombre": "Edificio Alfa"},
 "resumen": {"total": 6, "libres": 3, "ocupadas": 1, "reservadas": 1, "prestadas": 1, "fuera_servicio": 0},
 "puede": {"egresar": true, "admitir": true, "editar": true, "ver_personas": true},
 "sectores": [{"id": 5, "nombre": "Pabellón 1", "tipo": "…", "resumen": {"…": 0},
   "plazas": [{"id": 41, "codigo": "C001", "tipo": "CAMA", "estado": "ocupada",
     "persona": {"nombre": "Benítez, Rosa", "dni": "30000001"},
     "estadia_id": 12, "reserva_id": null, "desde": "2026-11-24T10:00:00-03:00", "hasta": null,
     "acciones": ["egresar", "reubicar", "fuera_servicio"], "bloqueo": "La plaza está ocupada: …"}]}]}
```

- `estado` de la plaza: `disponible`, `ocupada`, `reservada`, `prestada` o `fuera_servicio`.
- `acciones` es lo que la web ofrece (`acciones_de_plaza`) filtrado a `egresar`, `reubicar`, `liberar`,
  `reservar`, `prestar`, `fuera_servicio`, `volver` e `ingresar` (Cambio 614, §18; solo en la cama disponible). Con la plaza ocupada, `fuera_servicio` viene con su
  `bloqueo` (el motivo); es `""` en las demás.
- `reserva_id` es la reserva o préstamo **sin liberar**, aunque haya vencido (la plaza se ve `disponible` y
  ofrece `liberar`). `desde`/`hasta` son los de la estadía (ingreso) o los de la reserva.
- Sin `ciudadano.ver`, `persona` es `null` (ni nombre ni DNI) y no se ofrecen `ingresar`, `reservar` ni `prestar`.
- Las capacidades se evalúan **sobre este edificio**: con alcance Edificios, un edificio ajeno es 404.

```json
// estadias/ — `estado`: activa (por defecto) o egresada
{"count": 1, "next": null, "previous": null,
 "results": [{"id": 12, "persona": {"nombre": "Benítez, Rosa", "dni": "30000001"},
   "sector": {"id": 5, "nombre": "Pabellón 1"}, "plaza": {"id": 41, "codigo": "C001"},
   "fecha_ingreso": "2026-11-24T10:00:00-03:00", "fecha_egreso": null, "estado": "activa",
   "origen": "emergencia", "emergencia": {"caso_numero": "E-0001"}, "acciones": ["egresar", "reubicar"]}]}
```

`origen` es `emergencia` (con `emergencia.caso_numero`) o `dispositivo` (con `emergencia: null`). Solo
aparecen las estadías con plaza en este edificio. Una página fuera de rango devuelve la última.

**Buscador `?q=`** (Cambio 637, **aditivo**; la app vieja no lo manda y no cambia nada). Se combina con `estado` y
`sector`, pagina igual y no agrega consultas por fila.

- `q` se recorta; con **menos de 2 caracteres útiles** se ignora (como si no viniera).
- Si `q`, sin puntos, espacios ni guiones, son **solo dígitos**, busca por DNI (contiene): `"30.111"` encuentra
  a `30111222`.
- Si no, **cada palabra** tiene que estar en el nombre **o** en el apellido (sin importar mayúsculas ni el orden,
  AND entre palabras): `"ramirez lucas"` encuentra a «Ramirez, Lucas».
- **Sin `ciudadano.ver`, `q` se ignora** y la lista viene sin filtrar: la fila no muestra a la persona, y buscar
  por DNI permitiría enumerar quién está alojado.
- Sin coincidencias, la página viene vacía (`count: 0`).

## 15. Egreso y cambio de plaza de una estadía (Cambio 597)

Vale para **cualquier** dispositivo y edificio, con el alcance de la web: una estadía de un edificio que el usuario no ve (o que no existe) es **404**; verla pero no tener la capacidad de la acción es **403** `{"detail", "code": "SIN_PERMISO"}`. Egresar pide `dispositivo.egresar`; cambiar de plaza, `dispositivo.admitir`. Las reglas son las de `estadias.egresar_persona` / `cambiar_plaza`.

- `GET motivos-egreso/` → `[{"id", "nombre"}]` (solo activos).
- `GET estadias/{id}/egreso/formulario/` (Cambio 637): el formulario de **Egreso** vigente del tipo del dispositivo, con el mismo formato que el del ingreso (§18.2): `{"formulario": null}` si el tipo no pide ninguno, si no `{"formulario": {"definicion": {…foto vigente…}, "version": 3, "requiere_archivo": false}}`. `requiere_archivo` es `true` si la definición tiene un campo **ARCHIVO** obligatorio (aunque dependa de una condición; es conservador, igual que el ingreso, §18) y entonces el egreso se registra en el backoffice; un campo **FIRMA** no bloquea, se manda en la respuesta (abajo). Lo ve quien puede egresar a esa persona: estadía ajena o inexistente 404, sin `dispositivo.egresar` 403 `SIN_PERMISO`.
- `POST estadias/{id}/egresar/` body `{"motivo_egreso_id", "destino", "pertenencias_devueltas": bool, "observaciones": "", "fecha_egreso": iso|null, "formulario": {"version": 3, "respuestas": {"c9": "…"}}}` (`formulario` es opcional, **aditivo**) → 200 `{"ok": true, "mapa": {…}}`. Motivo ausente o inactivo, destino vacío, fecha futura o estadía ya cerrada: 400 `VALIDACION` con el campo (`motivo`, `destino`, `fecha_egreso`, `estado`). Orden de las respuestas:
  1. Estadía ajena 404; sin la capacidad 403 `SIN_PERMISO`.
  2. El tipo pide formulario de egreso y el cuerpo **no** trae `formulario`: 409 `{"detail": "Este egreso se registra desde el backoffice.", "code": "EGRESO_CON_FORMULARIO"}` (la app vieja sigue mostrando su aviso).
  3. Cuerpo inválido: 400 `VALIDACION`.
  4. `formulario.version` distinta de la vigente, o se mandó `formulario` y el tipo ya no pide ninguno: 409 `{"detail": "El formulario de egreso cambió. Volvé a cargarlo.", "code": "FORMULARIO_CAMBIO"}`. La app vuelve a pedir `egreso/formulario/`, conserva lo escrito y reenvía.
  5. Falta un campo **ARCHIVO** obligatorio visible: 409 `EGRESO_CON_FORMULARIO` (mismo `detail` del punto 2). Los ARCHIVO **opcionales** se descartan (la app no los sube). Las FIRMA no entran acá: ver «Campo FIRMA».
  6. Respuestas inválidas: 400 `{"code": "VALIDACION", "detail": "<primer error>", "respuestas": [...], "claves": {"c9": "texto"}}`, idéntico al ingreso (§18.3).
  7. Todo bien: el egreso y las respuestas se guardan en **una** transacción (si guardar las respuestas falla, la estadía sigue activa) → 200.

  Ninguna rama de error escribe nada.

  **Campo FIRMA** (aditivo; el ingreso, §18, no cambia). El valor de un campo FIRMA en `formulario.respuestas` es `{"firma": "data:image/png;base64,<…>", "firmante": {"nombre": "Ana Gómez", "dni": "30.111.222"}}`. El servidor decodifica el PNG y lo valida con las mismas reglas que la web (PNG real, hasta 1 MB, contenido) y valida al firmante (nombre y DNI de 7 u 8 números; el DNI puede traer puntos). Lo guardado queda igual que en la web: `{"nombre", "dni", "firmado": <fecha del servidor>, "archivo": "firma-<clave>.png"}` más el adjunto de la imagen; el nombre del archivo lo genera el sistema. Una firma inválida (formato, tamaño o imagen) o un firmante inválido es 400 `VALIDACION` con `claves[<clave>]` = el texto del error; una FIRMA obligatoria visible sin firma también es 400 con `claves` (no 409). Si algo falla después de escribir la imagen, el egreso no queda y el archivo se borra. El cuerpo JSON con la firma (≤ ~1,4 MB en base64) entra holgado en `DATA_UPLOAD_MAX_MEMORY_SIZE` (5 MB). Una firma mandada en un campo que no es FIRMA no se toma como firma (no se escribe ningún archivo); el campo se valida con su propio tipo.
- `GET estadias/{id}/plazas-para-cambio/` → `{"sectores": [{"id", "nombre", "plazas": [{"id", "codigo", "tipo"}]}]}`: las libres del mismo dispositivo (sin la plaza actual ni sectores sin libres).
- `POST estadias/{id}/cambiar-plaza/` body `{"plaza_id", "motivo"}` → 200 `{"ok": true, "mapa": {…}}`. Plaza ocupada, de otro dispositivo o de un tipo que el dispositivo no admite, o motivo vacío: 400. Si la estadía no tenía plaza, se le asigna (motivo opcional), como la web.

`mapa` es el mismo cuerpo que `GET dispositivos/{id}/edificios/{id}/mapa/` (§14) del edificio de la plaza (en el cambio, el de la plaza nueva), para repintar sin otro pedido; `null` si la estadía no tenía plaza o el edificio no está en el alcance.

## 16. Acciones de cama (Cambio 598)

Cinco `POST` sobre una cama (`{id}` = `plaza.id` del mapa del edificio). Todos bajo el permiso de módulo; la
capacidad de cada acción se resuelve por cama, igual que la web (`PlazaReservarView` y hermanas, `acciones_de_plaza`).
Las acciones que ofrece cada cama son las de `plazas[].acciones` del mapa: la app solo muestra esas.

| Ruta | Cuerpo | Capacidad |
|---|---|---|
| `plazas/{id}/reservar/` | `{"dni", "sexo"?: "F\|M\|X", "desde"?: iso, "hasta"?: iso, "motivo"?: ""}` | `dispositivo.admitir` + `ciudadano.ver` |
| `plazas/{id}/prestar/` | igual, con `hasta` **obligatorio** | `dispositivo.admitir` + `ciudadano.ver` |
| `plazas/{id}/liberar/` | `{"motivo"?: ""}` | `dispositivo.admitir` |
| `plazas/{id}/fuera-servicio/` | `{"motivo"}` (obligatorio) | `dispositivo.editar` |
| `plazas/{id}/volver-servicio/` | sin cuerpo | `dispositivo.editar` |

La persona se busca **solo por DNI en el Legajo** (`buscar_ciudadano_por_dni`, acepta puntos); no se da de alta desde acá.
`sexo` se acepta pero no se usa. `desde` se acepta y se ignora: la reserva arranca ahora. `hasta` tiene que ser posterior a ahora. Si el servicio rechaza a la persona (p. ej. ya tiene otra plaza), el error sale en la clave `dni`, como en la web.

**200** `{"ok": true, "mapa": {...}}`: el mapa del edificio de la cama, ya actualizado (el mismo cuerpo de
`GET dispositivos/{d}/edificios/{e}/mapa/`). «Sacar de servicio» y «volver a servicio» son idempotentes: si la cama ya
estaba así, 200 sin cambios.

| Código | Cuándo | Cuerpo |
|---|---|---|
| 400 | cuerpo inválido; la cama no admite la acción en su estado (ocupada, ya reservada, institución no activa…); persona sin Legajo | `{"code": "VALIDACION", "detail", "<campo>": [...], "non_field_errors": [...]}`; la cama ocupada que se quiere sacar de servicio trae el motivo de `bloqueo_de_plaza` en `detail`; persona inexistente: `code: "PERSONA_NO_ENCONTRADA"` |
| 403 | ve la cama pero no tiene la capacidad de la acción | `{"detail", "code": "SIN_PERMISO"}` (o `SIN_MODULO` si no abre el módulo) |
| 404 | la cama no existe, es de un sector dado de baja o de un edificio fuera de su alcance | `{"detail": "No encontrado."}` |

## 17. Stock — lectura (PR 7a) y escritura (PR 7b)

Lectura en este apartado; las escrituras, en §17.1. Vale para
**instituciones cuyo tipo lleva stock** y **edificios activos**. Quién ve qué es el alcance de la web: `stock.ver`
con su alcance (Institución o Edificios, `q_edificios_en_alcance`). El permiso «Stock» (§2) dice que el usuario ve
el stock *de algún edificio*; qué institución y qué edificio son suyos se resuelve por alcance, y lo ajeno, lo
que no existe, lo no vinculado entre sí, el edificio fuera del alcance y la institución que no lleva stock
contestan **404** con el mismo cuerpo (`{"detail": "No encontrado."}`). Ver el edificio pero no tener la capacidad
de la consulta es **403** `{"detail", "code": "SIN_PERMISO"}`. Toda respuesta va con `Cache-Control: no-store`.

| Método y ruta | Capacidad | Para qué |
|---|---|---|
| `GET stock/` | `stock.ver` | Un ítem por par institución-edificio, por nombre, sin paginar |
| `GET dispositivos/{d}/edificios/{e}/stock/` | `stock.ver` | El saldo del edificio, por insumo |
| `GET dispositivos/{d}/edificios/{e}/stock/movimientos/?tipo=&item=&cursor=` | `stock.ver` | El libro, de a 50, del más nuevo al más viejo |
| `GET dispositivos/{d}/edificios/{e}/stock/destinos-traspaso/` | `stock.ingresar` | A qué pares puede traspasar desde este |
| `GET dispositivos/{d}/edificios/{e}/stock/persona/?dni=&sexo=` | `stock.entregar` + `ciudadano.ver` | A quién se le va a entregar y qué recibió antes |

```json
// stock/
[{"dispositivo": {"id": 7, "nombre": "Sede Central"}, "edificio": {"id": 3, "nombre": "Edificio Alfa"},
  "insumos_con_saldo": 4, "puede": {"entregar": true, "ingresar": true, "ajustar": false}}]

// dispositivos/7/edificios/3/stock/
{"dispositivo": {"id": 7, "nombre": "Sede Central"}, "edificio": {"id": 3, "nombre": "Edificio Alfa"},
 "puede": {"entregar": true, "ingresar": true, "ajustar": false},
 "saldos": [{"item_id": 12, "nombre": "Colchón", "unidad": "unidad", "cantidad": 18, "activo": true}],
 "insumos_activos": [{"item_id": 12, "nombre": "Colchón", "unidad": "unidad"}]}

// dispositivos/7/edificios/3/stock/movimientos/
{"resultados": [{"id": 90, "tipo": "ENTREGA_PERSONA", "item_id": 12, "nombre": "Colchón", "unidad": "unidad",
   "cantidad": -2, "saldo_posterior": 18, "creado_en": "2026-11-26T10:00:00-03:00",
   "usuario": "Gabi Guardia", "detalle": "Entrega a persona"}],
 "siguiente": 41}

// dispositivos/7/edificios/3/stock/destinos-traspaso/
[{"dispositivo": {"id": 8, "nombre": "Escuela 12"}, "edificio": {"id": 5, "nombre": "Edificio Beta"}}]

// dispositivos/7/edificios/3/stock/persona/?dni=30111222
{"persona": {"dni": "30111222", "nombre": "Ana", "apellido": "Paz"},
 "historial": [{"creado_en": "2026-11-20T09:00:00-03:00", "institucion": "Otra institución",
   "lineas": [{"nombre": "Colchón", "unidad": "unidad", "cantidad": 1}]}]}
```

- **`puede`** son los mismos predicados que aplican las escrituras (`entregar` además exige `ciudadano.ver`);
  la app muestra solo los botones que vienen en `true`. En la lista se calcula por conjuntos, y un test lo compara
  contra los predicados para varios perfiles.
- **Lista.** Solo instituciones que llevan stock y edificios **activos** (sin edificio activo no se opera).
  `insumos_con_saldo` cuenta los insumos con saldo mayor que 0.
- **Saldos.** Un insumo desactivado con saldo > 0 se lista con `activo: false` (solo se puede bajar); con saldo 0
  no se lista. `insumos_activos` es lo que se puede cargar, tenga o no saldo.
- **Libro.** Se pagina por `cursor` (el `siguiente` de la página anterior; `null` si no hay más), por `id`: un
  movimiento nuevo no corre la página. `tipo` es uno de los de `MovimientoStock`, `item` un `id` de insumo. Un
  valor inválido es 400 `VALIDACION`. **No nombra a la persona de una entrega** (ni copia la observación, que es
  texto libre) **ni a la otra institución de un traspaso** («Traspaso a otra institución»): quien mira puede no
  alcanzarla.
- **Persona.** Exige poder entregar **antes** de tocar el padrón (403 `SIN_PERMISO` si no). Descuenta de la cubeta
  `personas_campo` —la misma de `personas/consultar/`—, solo cuando efectivamente consulta: un 404, un 400 o un 403
  no la gastan. **No escribe**: no da de alta el legajo ni la persona (eso es del POST de entrega). Con legajo
  resuelve por el legajo; sin legajo y con `sexo` (`F`/`M`/`X`) consulta al Registro; sin legajo y sin `sexo`, o si
  el Registro no la tiene, contesta **200** con `persona: null` e `historial: []`: la app pide nombre y apellido al
  entregar. El historial son las últimas entregas de esa persona en toda la red; las de otra institución figuran
  como «Otra institución», sin nombre.

| Código | Cuándo |
|---|---|
| 400 `VALIDACION` | `movimientos/`: `tipo`, `item` o `cursor` inválidos. `persona/`: falta el DNI, no es válido, `sexo` fuera de la lista o persona fallecida |
| 403 `SIN_MODULO` | No ve stock en ningún edificio (§2) |
| 403 `SIN_PERMISO` | Ve el edificio pero no puede traspasar (`destinos-traspaso/`) ni entregar (`persona/`) |
| 404 | La institución o el edificio no existen, no están vinculados, están fuera del alcance de `stock.ver` o la institución no lleva stock |
| 429 | `persona/`: tope de consultas de identidad (`personas_campo`). Trae `Retry-After` |

### 17.1 Escritura (PR 7b)

Cuatro `POST` en JSON, todos sobre un par institución-edificio, **sin cola offline** (decisión 7): la app necesita
conexión y no los reintenta sola con otro `uuid_cliente`. Cada uno llama a la **misma función** que la web
(`services.stock`): ninguna regla de saldo, de estado o de permiso es de la API.

| Ruta (bajo `dispositivos/{d}/edificios/{e}/stock/`) | Capacidad | Cuerpo |
|---|---|---|
| `entregas/` | `stock.entregar` + `ciudadano.ver` | `uuid_cliente`, `dni`, `lineas`, `sexo`?, `nombre`?, `apellido`?, `observacion`? |
| `ingresos/` | `stock.ingresar` | `uuid_cliente`, `lineas`, `origen`, `origen_detalle`?, `comprobante`? |
| `traspasos/` | `stock.ingresar` en el origen **y** en el destino | `uuid_cliente`, `destino_dispositivo_id`, `destino_edificio_id`, `lineas`, `observacion`? |
| `ajustes/` | `stock.ajustar` | `uuid_cliente`, `item_id`, `cantidad_contada`, `saldo_visto`, `motivo`, `detalle`? |

- **`lineas`**: `[{"item_id": 12, "cantidad": 2}]`, al menos una, sin repetir insumo, cantidades enteras mayores que 0
  (el tope por saldo lo pone el servicio). Entregar y traspasar admiten un insumo desactivado mientras tenga saldo;
  ingresar, no.
- **`origen`**: `DONACION`, `MUNICIPIO`, `COMPRA`, `OTRO_PROGRAMA`, `OTRO` (con `OTRO`, `origen_detalle` es obligatorio).
- **`motivo`**: `INVENTARIO_INICIAL`, `CONTEO_PERIODICO`, `ROTURA_VENCIMIENTO`, `PERDIDA_ROBO`, `CORRECCION_CARGA`, `OTRO`
  (con `OTRO` y `CORRECCION_CARGA`, `detalle` es obligatorio). `saldo_visto` es el saldo que la app mostró al abrir el
  conteo; si cambió, 409 `SALDO_CAMBIO`. Contar lo mismo que hay es 400.
- **Persona (`entregas/`)**: sale del legajo, del Registro (con `sexo`) o del alta mínima (con `nombre` y `apellido`).
  Si no alcanza, 400 `PERSONA_SIN_DATOS` con `pide_sexo` y `motivo`. La respuesta **no devuelve datos de la persona**.
- **Traspaso**: el destino sale de `destinos-traspaso/`. Uno inexistente, no vinculado o fuera del alcance de
  `stock.ingresar` contesta lo mismo: 400 `VALIDACION` con `destino`. Es inmediato; el destino no confirma.
- **Orden de los chequeos**: 401 → 403 `SIN_MODULO` → 404 (par fuera de alcance) → 403 `SIN_PERMISO` → 400 (forma) →
  reglas del servicio.

**Idempotencia.** `uuid_cliente` es obligatorio. **201** la primera vez; **200** con `ya_existia: true` si el mismo
usuario lo reenvía para la misma acción y el mismo lugar (y, en un traspaso, el mismo destino): devuelve el resultado
de la primera vez y **no mueve el saldo**. Un reenvío con el cuerpo malformado es 400 antes de llegar al servicio. Si el
`uuid_cliente` ya es de otro usuario, de otra acción, de otro edificio o de otro destino: 409 `UUID_EN_USO`.

```json
// 201 (o 200 con "ya_existia": true)
{"id": 91, "tipo": "ENTREGA_PERSONA", "uuid_cliente": "5b0e...", "ya_existia": false,
 "creado_en": "2026-11-26T10:00:00-03:00",
 "movimientos": [{"item_id": 12, "nombre": "Colchón", "unidad": "unidad", "cantidad": -2, "saldo_posterior": 16}]}

// 409 SALDO_INSUFICIENTE: los saldos de todas las líneas que salen
{"detail": "No alcanza el stock de: Colchón (hay 1, pediste 2). Recargá para ver el saldo actual.",
 "code": "SALDO_INSUFICIENTE",
 "saldos": [{"item_id": 12, "nombre": "Colchón", "unidad": "unidad", "cantidad": 1, "alcanza": false}]}

// 409 SALDO_CAMBIO
{"detail": "El saldo cambió mientras contabas: ahora hay 7 y habías visto 10. Volvé a contar.",
 "code": "SALDO_CAMBIO", "saldo_actual": 7, "saldo_visto": 10}

// 400 PERSONA_SIN_DATOS
{"detail": "La persona no está en el legajo: indicá su sexo ...", "code": "PERSONA_SIN_DATOS",
 "non_field_errors": ["..."], "pide_sexo": true, "motivo": ""}
```

`movimientos` trae solo los del **edificio de origen**: en un traspaso, la salida; nunca el otro lado.

| Código | Cuándo |
|---|---|
| 400 `VALIDACION` | Cuerpo mal armado, líneas, `origen`, `motivo`, destino inválido, nada que ajustar, DNI inválido o persona fallecida. Detalle por campo (`item_id`, `lineas`, `destino`…) |
| 400 `PERSONA_SIN_DATOS` | `entregas/`: no hay legajo ni datos del Registro y faltan `nombre` y `apellido` (o `sexo`) |
| 403 `SIN_MODULO` / `SIN_PERMISO` | No ve stock en ningún edificio / ve el edificio pero no tiene la capacidad de la acción |
| 404 | El par no existe, no está vinculado, queda fuera de `stock.ver` o la institución no lleva stock (mismo cuerpo) |
| 409 `SALDO_INSUFICIENTE` | Una salida supera el saldo leído bajo candado. Con `saldos`. No se mueve nada |
| 409 `SALDO_CAMBIO` | `ajustes/`: el saldo ya no es `saldo_visto`. Con `saldo_actual` |
| 409 `UUID_EN_USO` | Ese `uuid_cliente` es de otra operación, otro usuario, otro edificio u otro destino |
| 409 `STOCK_NO_HABILITADO` | La institución no está activa (ingresar, entregar y recibir un traspaso lo exigen), el edificio está inactivo o la institución de destino de un traspaso no lleva stock |
| 429 | Tope de escrituras de stock del usuario (`stock_escritura`, 600/hora). Trae `Retry-After` |

## 18. Ingresar a una persona en una cama (Cambio 614)

La cama `disponible` ofrece la acción `ingresar` en `plazas[].acciones` del mapa (§14), solo cuando la web ofrecería «Ingresar persona»:
`dispositivo.admitir` sobre el edificio **y** `ciudadano.ver`, con la institución **ACTIVA**. El flujo es el asistente de la web en tres pasos y
**no consulta el Registro de Personas**: la persona que no está en el padrón se da de alta a mano (`estado_renaper` vacío).

| Método y ruta | Paso |
|---|---|
| `GET dispositivos/{d}/ingreso/persona/?dni=` | 1. ¿La persona está en el padrón? ¿Ya está alojada? |
| `GET dispositivos/{d}/ingreso/formulario/` | 2. El formulario de **ingreso** del tipo, o `null` |
| `POST dispositivos/{d}/ingresar/` | 3. Confirmar: alta si hace falta + estadía + respuestas, en **una** transacción |

**Quién puede (los tres).** Institución que el usuario no ve (o inexistente): **404** `{"detail": "No encontrado."}`. La ve pero no tiene `dispositivo.admitir` sobre ella o `ciudadano.ver`: **403** `{"detail", "code": "SIN_PERMISO"}` (`SIN_MODULO` si no abre el módulo). Institución que no está ACTIVA: **400** `VALIDACION` con la clave `dispositivo`. Dar de alta a una persona nueva pide además `ciudadano.crear`: **403** `SIN_PERMISO`, sin escribir nada (usar un legajo que ya existe no lo pide).

### 18.1 Paso 1: la persona

`GET dispositivos/{d}/ingreso/persona/?dni=30.111.222` (acepta puntos, espacios o guiones). DNI con letras o que no tiene 7 u 8 dígitos: 400 `{"code": "VALIDACION", "detail", "dni": [...]}`.

```json
// en el padrón y libre
{"encontrada": true,
 "persona": {"id": 812, "dni": "30111222", "nombre_completo": "Rosa Benítez"},
 "alojada": false, "alojamiento": null, "plaza_reservada_id": null}

// en el padrón y ya alojada en algún dispositivo
{"encontrada": true,
 "persona": {"id": 812, "dni": "30111222", "nombre_completo": "Rosa Benítez"},
 "alojada": true,
 "alojamiento": {"mensaje": "La persona ya figura alojada en Club Sarmiento (C002) desde el 25/11/2026 09:30. Registrá el egreso o el traslado antes de alojarla de nuevo.",
                 "dentro_del_alcance": true, "dispositivo": "Club Sarmiento", "plaza": "C002", "desde": "2026-11-25T09:30:00-03:00"},
 "plaza_reservada_id": null}

// no está en el padrón y el usuario puede darla de alta: la app pide los datos y los manda en `persona_nueva` (paso 3)
{"encontrada": false, "puede_dar_de_alta": true}

// no está en el padrón y el usuario NO tiene `ciudadano.crear`
{"encontrada": false, "puede_dar_de_alta": false}
```

- `puede_dar_de_alta` solo viene con `encontrada: false` (con `true` no existe) y es `ciudadano.crear` del usuario, el mismo chequeo que hace el paso 3 para una persona nueva. Con `false` la app **no deja seguir**: muestra «La persona no está en el padrón y no tenés permiso para darla de alta.» y no pide el formulario de alta. Si `puede_dar_de_alta` no viene (servidor anterior al Cambio 616), la app sigue como antes y decide el 403 del `POST ingresar`. El `POST ingresar` sigue rechazando con 403 `SIN_PERMISO` («No tenés permiso para dar de alta personas en el padrón.»): es la defensa real, el campo solo evita llegar hasta ahí.

- `alojada: true` con `alojamiento.dentro_del_alcance: false`: está alojada en una institución fuera del alcance del usuario; `dispositivo` y `plaza` vienen vacíos (`""`), `desde` en `null`, y el `mensaje` dice a quién pedir el egreso. La app lo muestra y **no deja seguir**: el paso 3 lo rechazaría igual.
- `plaza_reservada_id`: la cama que la persona tiene reservada o prestada **en este dispositivo**. El ingreso la consume (la cama es elegible para ella aunque el mapa la muestre `reservada` o `prestada`).
- **Tope (SEC-25)**: consultar un DNI descuenta de la cubeta `personas_campo` del usuario, la misma de la consulta de identidad y de la sugerencia por DNI. Superada: **429** con `Retry-After` (segundos). Lo que se rechaza antes (institución ajena 404, sin capacidad 403, dispositivo inactivo o DNI mal formado 400) no gasta la cubeta. La app no encadena consultas: una por cada DNI que el agente confirma.

### 18.2 Paso 2: el formulario de ingreso

`GET dispositivos/{d}/ingreso/formulario/`: sin formulario, `{"formulario": null}`. Con formulario, **el mismo formato que el formulario del relevamiento** (`{definicion, version}`; la app reusa su renderizador), más `requiere_archivo`:

```json
{"formulario": {"version": 4,
  "definicion": {"version": 4, "canal": null, "destinos_siis": [],
                 "items": [{"tipo_item": "grupo", "clave": "g1", "titulo": "Datos del ingreso", "items": [
                   {"tipo_item": "campo", "clave": "c9", "texto": "Cantidad de pertenencias", "tipo": "INT", "obligatorio": true},
                   {"tipo_item": "campo", "clave": "c10", "texto": "Observaciones", "tipo": "STRING", "obligatorio": false}]}]},
  "requiere_archivo": false}}
```

`requiere_archivo: true` avisa que la definición tiene un campo de **archivo o firma obligatorio** (la app no puede mandarlos, ver 18.3): la app puede avisar de entrada que ese ingreso se hace en el backoffice. Los archivos y firmas **opcionales** se omiten del formulario que dibuja la app.

### 18.3 Paso 3: confirmar

`POST dispositivos/{d}/ingresar/`. Una de las dos formas de indicar a la persona (las dos juntas, o ninguna: 400 en `ciudadano_id` o `persona_nueva`):

```json
// persona que ya está en el padrón (paso 1: encontrada)
{"plaza_id": 41, "ciudadano_id": 812,
 "formulario": {"version": 4, "respuestas": {"c9": 3, "c10": "Llega con mochila"}}}

// persona nueva: se da de alta al confirmar. Obligatorios: dni, nombre, apellido.
// sexo (F|M|X) y fecha_nacimiento (AAAA-MM-DD, no futura) son opcionales
{"plaza_id": 41,
 "persona_nueva": {"dni": "40111222", "nombre": "Lucía", "apellido": "Ferreyra", "sexo": "F", "fecha_nacimiento": "1990-05-17"}}
```

- `plaza_id` es la cama del mapa. Tiene que estar **disponible** (o ser la que la persona tiene guardada) y en un edificio donde el usuario puede admitir; si no, 400 en `plaza_id`. Se puede omitir solo si el tipo del dispositivo no maneja plazas ni exige asignarla.
- `formulario` se manda **solo si el paso 2 trajo uno**; `version` es la que la app dibujó. Las `respuestas` son `{clave: valor}` como en el relevamiento (texto: string; entero: número o string numérico; selector: una opción; múltiple: lista; fecha: `AAAA-MM-DD`). Se validan con el mismo motor: obligatorios visibles, condiciones y tipos.
- Si `persona_nueva.dni` ya está en el padrón se usa **ese legajo** (no se duplica ni se pisan sus datos).
- No hay `fecha_ingreso`: el ingreso es ahora.

**201** `{"ok": true, "estadia_id": 230, "mapa": {…}}`: `mapa` es el cuerpo de `GET dispositivos/{d}/edificios/{e}/mapa/` (§14) del edificio de la cama, ya con la persona en ella (`null` si no se mandó `plaza_id`).

| Código | Cuándo | Cuerpo |
|---|---|---|
| 400 | cuerpo inválido, persona inexistente (`ciudadano_id`), alta inválida, cama tomada, persona ya alojada, respuestas inválidas, institución no activa | `{"code": "VALIDACION", "detail", "<campo>": [...], "non_field_errors": [...]}` |
| 403 | sin `dispositivo.admitir`, `ciudadano.ver` o (para el alta) `ciudadano.crear` | `{"detail", "code": "SIN_PERMISO"}` |
| 404 | institución fuera de alcance o inexistente | `{"detail": "No encontrado."}` |
| 409 | `FORMULARIO_CAMBIO` o `INGRESO_CON_ARCHIVO` (abajo) | `{"detail", "code"}` |

Los errores del alta salen **por campo** (`dni`, `nombre`, `apellido`, `sexo`, `fecha_nacimiento`) en el nivel del cuerpo. Cama tomada en carrera: `{"code": "VALIDACION", "detail": "…", "plaza_id": ["…"]}`; la app recarga el mapa. Persona ya alojada: `detail` con el mensaje del paso 1. Respuestas inválidas:

```json
{"code": "VALIDACION", "detail": "«Cantidad de pertenencias» es obligatorio.",
 "respuestas": ["«Cantidad de pertenencias» es obligatorio."], "claves": {"c9": "«Cantidad de pertenencias» es obligatorio."}}
```

`claves` es `{clave del campo: texto}` para pintar el error en cada campo.

**409 `FORMULARIO_CAMBIO`** `{"detail": "El formulario de ingreso cambió. Volvé a cargarlo.", "code": "FORMULARIO_CAMBIO"}`: la `version` mandada ya no es la vigente, o el tipo ya no tiene formulario. La app vuelve a pedir el paso 2, conserva lo escrito y reenvía. No se escribió nada.

**409 `INGRESO_CON_ARCHIVO`** `{"detail": "Este ingreso se hace desde el backoffice.", "code": "INGRESO_CON_ARCHIVO"}`: el formulario tiene un campo de archivo o firma **obligatorio** visible. La app no sube archivos en este paso (no hay estadía a la que adjuntarlos antes de confirmar), así que ese ingreso se hace en el backoffice; no se escribió nada. Los archivos opcionales se omiten y, aunque `respuestas` traiga una marca de «adjunto» para ellos, no se guarda (no hay archivo). Igual que `EGRESO_CON_FORMULARIO` (§15).

**Atomicidad.** El alta de la persona, la estadía y las respuestas del formulario entran juntas o no entran: si algo falla (cama tomada, persona alojada, respuestas) no queda legajo huérfano ni estadía a medias.
