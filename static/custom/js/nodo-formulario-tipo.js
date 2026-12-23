/**
 * Condiciones del formulario del tipo de dispositivo (P17) en el navegador.
 *
 * Lo comparten las cuatro pantallas que lo dibujan: «Crear dispositivo» (P3), el último paso del
 * asistente de ingreso (P6) y los modales de egreso de P4 y P7. Las condiciones las evalúa
 * `NodoCondiciones` (cargar `nodo-condiciones.js` antes), el mismo motor que el servidor, que las
 * vuelve a evaluar al guardar: lo oculto se deshabilita para que no viaje.
 *
 *   var formulario = NodoFormularioTipo.montar(contenedor, {
 *     itemsId: 'formulario-tipo-items',   // id del json_script con los ítems planos (por defecto ese)
 *     hoy: new Date(2026, 5, 1),          // fecha con la que se evalúan las condiciones (por defecto, hoy)
 *     archivoGuardado: true,              // un ARCHIVO ya guardado (`data-valor`) cuenta como respondido
 *     alAplicar: function (info) {},      // info.faltantes: textos de los obligatorios visibles sin responder
 *   });
 *   formulario.aplicar();                 // volver a evaluar (p. ej. si cambió el contenido del contenedor)
 *
 * Los oyentes `change` e `input` quedan en el contenedor, así que sirven aunque su contenido se
 * reemplace. Sin contenedor devuelve `null`.
 */
(function (global) {
  'use strict';

  function leerItems(contenedor, itemsId) {
    var datos = contenedor.querySelector('#' + itemsId) || document.getElementById(itemsId);
    if (!datos) { return []; }
    try { return JSON.parse(datos.textContent) || []; } catch (error) { return []; }
  }

  function valorDe(caja, archivoGuardado) {
    // Una firma (Cambio 480) está respondida si hay trazo nuevo o una ya guardada.
    var trazo = caja.querySelector('[data-firma-trazo]');
    if (trazo) {
      if (trazo.value) { return 'firmado'; }
      return archivoGuardado ? (caja.dataset.valor || null) : null;
    }
    var marcas = caja.querySelectorAll('input[type="checkbox"]');
    if (marcas.length) {
      var marcadas = Array.prototype.filter.call(marcas, function (marca) { return marca.checked; })
        .map(function (marca) { return marca.value; });
      return marcadas.length ? marcadas : null;
    }
    var control = caja.querySelector('select') || caja.querySelector('textarea, input:not([type="hidden"])');
    if (!control) { return null; }
    if (control.multiple) {
      var elegidos = Array.prototype.filter.call(control.options, function (opcion) { return opcion.selected; })
        .map(function (opcion) { return opcion.value; });
      return elegidos.length ? elegidos : null;
    }
    if (control.type === 'file') {
      if (control.files && control.files.length) { return control.files[0].name; }
      return archivoGuardado ? (caja.dataset.valor || null) : null;
    }
    return control.value.trim() ? control.value : null;
  }

  function montar(contenedor, opciones) {
    if (!contenedor) { return null; }
    var config = opciones || {};
    var itemsId = config.itemsId || 'formulario-tipo-items';

    function aplicar() {
      var items = leerItems(contenedor, itemsId);
      var motor = global.NodoCondiciones;
      // Grupo repetible (issue 1495): los hijos de un loop se leen y se ocultan fila por fila.
      var loops = motor && motor.loopsDe ? motor.loopsDe(items) : { grupos: new Set(), grupoDe: {} };
      var filas = global.NodoFilasRepetibles;
      function hijosDe(clave) { return items.filter(function (i) { return i.padre === clave; }); }
      function leer(caja) { return valorDe(caja, config.archivoGuardado); }
      var cajas = {};
      var respuestas = {};
      items.forEach(function (item) {
        if (item.padre && loops.grupos.has(item.padre)) { return; }
        cajas[item.clave] = contenedor.querySelector('[data-item="' + item.clave + '"]');
        if (!cajas[item.clave]) { return; }
        if (loops.grupos.has(item.clave) && filas) {
          respuestas[item.clave] = filas.respuestasDe(cajas[item.clave], hijosDe(item.clave), leer);
          return;
        }
        if (item.tipo !== 'campo') { return; }
        var actual = leer(cajas[item.clave]);
        if (actual !== null) { respuestas[item.clave] = actual; }
      });
      var resultado = motor ? motor.aplicar(items, respuestas, config.hoy) : { ocultos: new Set(), efectivas: {} };
      var ocultos = resultado.ocultos;
      var faltantes = [];
      items.forEach(function (item) {
        var caja = cajas[item.clave];
        if (!caja) { return; }
        var oculto = ocultos.has(item.clave);
        caja.hidden = oculto;
        caja.querySelectorAll('select, textarea, input').forEach(function (control) { control.disabled = oculto; });
        if (!oculto && caja.hasAttribute('data-obligatorio') && !Object.prototype.hasOwnProperty.call(respuestas, item.clave)) {
          faltantes.push(caja.dataset.texto);
        }
      });
      loops.grupos.forEach(function (clave) {
        var caja = cajas[clave];
        if (!caja || !filas) { return; }
        var contexto = {};
        Object.keys(resultado.efectivas || {}).forEach(function (k) { if (k !== clave) { contexto[k] = resultado.efectivas[k]; } });
        var leidas = respuestas[clave] || [];
        filas.aplicarEnFilas(caja, hijosDe(clave), leidas, contexto, loops, ocultos.has(clave), config.hoy);
        if (ocultos.has(clave)) { return; }
        // Los obligatorios de cada fila que quedaron a la vista y sin responder.
        filas.filas(caja).forEach(function (fila, i) {
          // Una fila sin ninguna respuesta se descarta al guardar: no se le exige nada.
          var vacia = !Object.keys(leidas[i] || {}).some(function (k) { return k !== '_fila'; });
          if (vacia) { return; }
          var etiqueta = (fila.querySelector('[data-loop-numero]') || {}).textContent || '';
          fila.querySelectorAll('[data-obligatorio]').forEach(function (celda) {
            var clave_celda = celda.getAttribute('data-item');
            if (!celda.hidden && !Object.prototype.hasOwnProperty.call(leidas[i] || {}, clave_celda)) {
              faltantes.push(celda.dataset.texto + (etiqueta ? ' (' + etiqueta.trim() + ')' : ''));
            }
          });
        });
      });
      if (config.alAplicar) { config.alAplicar({ faltantes: faltantes }); }
    }

    contenedor.addEventListener('change', aplicar);
    contenedor.addEventListener('input', aplicar);
    aplicar();
    return { aplicar: aplicar };
  }

  global.NodoFormularioTipo = { montar: montar };
}(window));
