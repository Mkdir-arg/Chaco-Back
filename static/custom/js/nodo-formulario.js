/**
 * Condiciones en vivo del formulario público (Cambio 58, task 345).
 *
 * Lee los ítems del formulario de `#formulario-items` (clave, tipo, padre,
 * condición) y, cada vez que la persona responde, oculta o muestra lo que
 * corresponda con `NodoCondiciones` —el mismo motor que corre en el servidor—.
 * Un campo oculto se deshabilita para que no viaje en el POST; el servidor lo
 * vuelve a evaluar igual, así que esto es comodidad, no seguridad.
 *
 * Sin JS (o si algo falla) el formulario se muestra completo y se envía: el
 * servidor decide qué se exige y qué se guarda.
 */
(function () {
  'use strict';

  function init() {
    var form = document.querySelector('form[data-formulario-dinamico]');
    var datos = document.getElementById('formulario-items');
    if (!form || !datos || !window.NodoCondiciones) { return; }

    var items;
    try { items = JSON.parse(datos.textContent); } catch (e) { return; }
    if (!items || !items.length) { return; }

    // Sin ninguna condición no hay nada que recalcular.
    var hayCondiciones = items.some(function (i) {
      return i.condicion && (i.condicion.reglas || []).length;
    });
    if (!hayCondiciones) { return; }

    // Grupo repetible (issue 1495): los hijos de un loop se leen y se ocultan fila por fila
    // (`nodo-filas-repetibles.js`), no como un campo suelto.
    var loops = window.NodoCondiciones.loopsDe ? window.NodoCondiciones.loopsDe(items) : { grupos: new Set(), grupoDe: {} };
    var contenedores = {};
    items.forEach(function (item) {
      if (item.padre && loops.grupos.has(item.padre)) { return; }
      contenedores[item.clave] = form.querySelector('[data-item="' + item.clave + '"]');
    });
    function hijosDe(clave) { return items.filter(function (i) { return i.padre === clave; }); }

    // Valor actual de una caja (un campo), leído de sus controles; null si está vacía.
    function valorDe(caja) {
      var multiples = caja.querySelectorAll('input[type="checkbox"]');
      if (multiples.length) {
        var marcados = [];
        multiples.forEach(function (c) { if (c.checked) { marcados.push(c.value); } });
        return marcados.length ? marcados : null;
      }
      // El <select> va primero: el buscador con píldoras (nodo-buscador.js)
      // monta su input de búsqueda antes del select nativo y lo vacía al
      // elegir; leer el primer control diría «vacío» con una opción elegida.
      // Una firma (Cambio 480): respondida si el recuadro tiene trazo.
      var trazo = caja.querySelector('[data-firma-trazo]');
      if (trazo) { return trazo.value ? 'firmado' : null; }
      var control = caja.querySelector('select') ||
        caja.querySelector('textarea, input:not([type="hidden"]):not(.nodo-buscador__input)');
      if (!control) {
        // Dato fijo del paso 1 (identidad ya validada): se muestra como texto.
        // El dato fijo viaja crudo en data-valor (lo que se ve está formateado).
        return caja.dataset.valor || null;
      }
      if (control.multiple) {
        var elegidos = Array.prototype.filter.call(control.options, function (o) { return o.selected; })
          .map(function (o) { return o.value; });
        return elegidos.length ? elegidos : null;
      }
      if (control.type === 'file') {
        return (control.files && control.files.length) ? control.files[0].name : null;
      }
      return control.value || null;
    }

    function respuestas() {
      var out = {};
      items.forEach(function (item) {
        var caja = contenedores[item.clave];
        if (!caja) { return; }
        if (loops.grupos.has(item.clave) && window.NodoFilasRepetibles) {
          out[item.clave] = window.NodoFilasRepetibles.respuestasDe(caja, hijosDe(item.clave), valorDe);
          return;
        }
        if (item.tipo !== 'campo') { return; }
        var valor = valorDe(caja);
        if (valor !== null) { out[item.clave] = valor; }
      });
      return out;
    }

    function aplicar() {
      var leidas = respuestas();
      var resultado = window.NodoCondiciones.aplicar(items, leidas);
      items.forEach(function (item) {
        var caja = contenedores[item.clave];
        if (!caja) { return; }
        var oculto = resultado.ocultos.has(item.clave);
        caja.hidden = oculto;
        // Un control deshabilitado no viaja en el POST: lo oculto no se guarda.
        caja.querySelectorAll('select, textarea, input').forEach(function (control) {
          control.disabled = oculto;
        });
      });
      loops.grupos.forEach(function (clave) {
        var caja = contenedores[clave];
        if (!caja || !window.NodoFilasRepetibles) { return; }
        var contexto = {};
        Object.keys(resultado.efectivas || {}).forEach(function (k) { if (k !== clave) { contexto[k] = resultado.efectivas[k]; } });
        window.NodoFilasRepetibles.aplicarEnFilas(caja, hijosDe(clave), leidas[clave] || [], contexto, loops, resultado.ocultos.has(clave));
      });
    }

    form.addEventListener('change', aplicar);
    form.addEventListener('input', aplicar);
    aplicar();
  }

  document.addEventListener('DOMContentLoaded', init);
})();
