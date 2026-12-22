# Componente · «Buscar persona» por DNI (`nodo-consulta-persona.js`)

**Clasificación:** Canónico reutilizable. Pieza única.
**Evidencia:** `static/custom/js/nodo-consulta-persona.js`, el bloque `[data-consulta-persona]` de
`programas/templates/programas/emergencia/_formulario1_bloques.html`, `ConsultarPersonaMesaView`
(`programas/views/emergencia.py`, `emergencia:persona_consultar`), `ConsultarPersonaGuardiaView`
(`programas/views/emergencia_dispositivo.py`, `dispositivos:emergencia_consultar_persona`),
`responder_consulta_de_identidad` (`programas/respuestas_personas.py`) y `responder_consulta_de_persona`
(`programas/services/identidad.py`). **Test:** `programas/tests/test_emergencia_consultar_persona_mesa.py`.
**Consumidores:** el DNI del responsable en «Nuevo caso» de la mesa de Emergencia
(`emergencia/casos/form.html`, Cambio 649) y en el Formulario 1 de la puerta del dispositivo
(`emergencia/dispositivo/formulario1.html`: «Ingresar igual» y «Avisar a la mesa»).

Mejora progresiva debajo de la grilla «1 · Traslado y responsable» (donde está el DNI): un botón «Buscar persona» consulta la misma identidad que usa la app de campo y
completa nombre y apellido. No reemplaza a ningún campo ni a la validación: el servidor (`crear_caso`, Cambio 486)
decide igual al guardar. Sin JS el bloque queda oculto (`hidden`) y el formulario es el de siempre.

## Contrato

```html
<div hidden data-consulta-persona data-consulta-url="/emergencia/casos/consultar-persona/"
     data-consulta-dni="id_dni" data-consulta-completa="nombre:id_nombre,apellido:id_apellido">
  <div hidden data-consulta-sexo-grupo><select class="nodo-field" data-consulta-sexo>…</select></div>
  <button type="button" class="btn-nodo btn-secondary btn-sm" data-consulta-boton>Buscar persona</button>
</div>
```

- El bloque solo se dibuja si la pantalla pasa `url_consultar_persona` a `_formulario1_bloques.html` (la mesa y la
  puerta del dispositivo; cada una con su URL). La pantalla carga el JS en su `customJS`.
- `data-consulta-completa` sale de `form.completa_nombre_y_apellido` (`NuevoCasoMesaForm`), el mismo par que usa
  `data-sugerencias-completa`.
- El selector de sexo **no tiene `name`**: no viaja en el POST del formulario, solo en la consulta.
- Cambiar el DNI esconde y vacía el sexo: se vuelve a pedir si hace falta.
- Los avisos salen por `window.toast` (`success`, `info`, `warning`, `error`); nada se escribe con `innerHTML`.

## Contrato del endpoint

`POST` (sesión + CSRF) con `dni` y, opcional, `sexo` (F/M). Es `responder_consulta_de_persona(...,
buscar_en_legajos=True)`: la vista web no duplica reglas.

- 200 `origen: legajo` (`sexo` del legajo) o `origen: personas` (Base de Personas, solo con sexo). En `data` viajan **solo** `nombre`, `apellido` y `sexo` (lista blanca `CAMPOS_DE_LA_PERSONA_EN_LA_WEB`): en el primer nivel, solo `CLAVES_DE_LA_CONSULTA_EN_LA_WEB`; la fecha de nacimiento y la localidad que trae la consulta de la app no llegan a la web, que no exige `ciudadano.ver`.
- 404 `no_en_legajo` (sin sexo: la pantalla pide el sexo), 404 `fallecido` (no completa nada) u otro 404 («No la
  encontramos»).
- 400 DNI o sexo inválidos; 502 si Base de Personas falla; 429 sin datos y con `Retry-After` si se agotó la cubeta.
- Autorización: en la mesa, la del alta (`emergencia.operar` o `supervisar` en el programa, `MesaPermissionMixin`); en la
  puerta, la de la guardia (`GuardiaView`: `dispositivo.admitir` con alcance sobre ese dispositivo; sin la capacidad
  403, sin alcance 404). Las dos vistas solo llaman a `responder_consulta_de_identidad`.
- Descuenta de la cubeta `personas_campo` (SEC-25), la misma de la app y del rechazo «DNI ya registrado».
- `Cache-Control: no-store`.
