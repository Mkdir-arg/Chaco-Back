// Importación de personas por Excel, en el detalle del relevamiento (tarea 1475).
//
// La revisión del archivo y el alta de los casos corren en el servidor. Mientras haya una en marcha, se
// consulta su estado y se reemplazan los dos fragmentos que la muestran: el paso del modal y la sección
// «Importaciones». Con nada corriendo no se consulta nada.
(function () {
  'use strict';

  var CADA_MS = 2000;
  // Con el servidor caído se espera cada vez más, hasta un minuto.
  var MAXIMO_MS = 60000;

  var seccion = document.getElementById('importaciones-relevamiento');
  if (!seccion) return;
  var paso = document.getElementById('importacion-paso');
  var espera = CADA_MS;
  var temporizador = null;
  // Al terminar, el cupo, los contadores y la lista de personas de la página quedaron viejos.
  var recargarAlCerrar = false;

  function actual() {
    return seccion.querySelector('[data-importaciones]');
  }

  function reemplazar(nodo, html) {
    // Un botón que se deshabilitó al enviar ya soltó el foco: con el modal abierto, también vuelve al paso.
    var enfocado = document.activeElement;
    var teniaFoco = nodo.contains(enfocado) || (enfocado === document.body && nodo.offsetParent !== null);
    nodo.innerHTML = html;
    if (window.Alpine && typeof window.Alpine.initTree === 'function') window.Alpine.initTree(nodo);
    // Lo enfocado ya no existe: sin esto el foco cae fuera del modal.
    if (teniaFoco && nodo.tabIndex === -1) nodo.focus();
  }

  function aplicar(datos) {
    var antes = actual();
    if (antes && antes.dataset.version === datos.version) return;
    var faltaba = antes && antes.dataset.estado !== 'TERMINADA';
    reemplazar(seccion, datos.seccion);
    if (paso && datos.paso) reemplazar(paso, datos.paso);
    if (window.nodoTablas) window.nodoTablas.barrer();
    if (!faltaba || datos.estado !== 'TERMINADA') return;
    // Con el modal cerrado no se recarga sola: puede haber otro formulario a medio completar.
    recargarAlCerrar = Boolean(paso && paso.offsetParent !== null);
    if (!window.toast) return;
    window.toast('success', recargarAlCerrar
      ? 'Terminó la importación.'
      : 'Terminó la importación. Actualizá la página para ver a las personas.');
  }

  function programar() {
    clearTimeout(temporizador);
    var nodo = actual();
    if (nodo && nodo.dataset.corriendo === '1') temporizador = setTimeout(consultar, espera);
  }

  function consultar() {
    if (document.hidden) { programar(); return; }
    fetch(actual().dataset.url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (respuesta) {
        // Sesión vencida o sin acceso: insistir no lo arregla.
        if (respuesta.redirected || respuesta.status === 401 || respuesta.status === 403) return null;
        if (!respuesta.ok) throw new Error(respuesta.status);
        return respuesta.json();
      })
      .then(function (datos) {
        if (!datos) return;
        espera = CADA_MS;
        aplicar(datos);
        programar();
      })
      .catch(function () {
        espera = Math.min(espera * 2, MAXIMO_MS);
        programar();
      });
  }

  // Lo que devuelven subir, confirmar y retomar (`data-ajax`) trae los mismos fragmentos.
  window.addEventListener('becas-saved', function (evento) {
    var datos = evento.detail || {};
    if (typeof datos.seccion !== 'string') return;
    espera = CADA_MS;
    aplicar(datos);
    programar();
  });

  window.addEventListener('importacion-cerrada', function () {
    if (recargarAlCerrar) window.location.reload();
  });

  programar();
})();
