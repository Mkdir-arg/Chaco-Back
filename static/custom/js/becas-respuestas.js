/* Becas — editar las respuestas de un caso: monta las condiciones del formulario a la fecha en que
 * la persona respondió, la misma que usa el servidor. Con la de hoy, quien respondió con 17 años y ya
 * cumplió 18 no vería las preguntas para menores. */
(function () {
  'use strict';

  var form = document.querySelector('[data-respuestas-caso]');
  if (!form) { return; }
  var partes = form.dataset.respondidoEl.split('-').map(Number);
  window.NodoFormularioTipo.montar(form, { hoy: new Date(partes[0], partes[1] - 1, partes[2]) });
}());
