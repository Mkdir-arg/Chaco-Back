/**
 * Grupo repetible (loop) de un formulario del constructor (issue 1495, épica 1491).
 *
 * Pieza canónica con `templates/components/_filas_repetibles.html`. Hace dos cosas:
 *
 * 1. Agregar y quitar filas. «Agregar» clona el `<template data-loop-prototipo>` y reemplaza la
 *    marca (`data-loop-marca`) por un uuid nuevo en nombres, ids y `for`; «Quitar» saca la fila.
 *    Las dos actualizan el oculto `[data-loop-filas]` (los `_fila` en orden, que es lo que lee el
 *    servidor), renumeran «Integrante N» y disparan `change` en el formulario, así las condiciones
 *    se recalculan. Al llegar al máximo el botón se deshabilita y aparece el aviso.
 * 2. Le da a los motores de condiciones de cada pantalla (`nodo-formulario.js`,
 *    `nodo-formulario-tipo.js`) lo que necesitan de un loop: `respuestasDe` arma la lista de filas
 *    con el `valorDe(caja)` de cada pantalla, y `aplicarEnFilas` oculta y deshabilita, fila por fila,
 *    lo que `NodoCondiciones.evaluarFila` decide (lo oculto no viaja en el POST).
 *
 * Va por delegación y se puede cargar más de una vez.
 */
(function (global) {
  'use strict';

  if (global.NodoFilasRepetibles) { return; }

  function uuid() {
    if (global.crypto && typeof global.crypto.randomUUID === 'function') { return global.crypto.randomUUID(); }
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
      var r = Math.random() * 16 | 0;
      return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
    });
  }

  /** El `[data-loop]` de `el`: él mismo o el que contiene (las pantallas pasan la caja del grupo). */
  function elLoop(el) {
    if (!el) { return null; }
    return el.hasAttribute && el.hasAttribute('data-loop') ? el : el.querySelector('[data-loop]');
  }

  function filas(loop) {
    loop = elLoop(loop);
    if (!loop) { return []; }
    var lista = loop.querySelector('[data-loop-lista]');
    return lista ? Array.prototype.filter.call(lista.children, function (el) { return el.hasAttribute('data-loop-fila'); }) : [];
  }

  function actualizar(loop) {
    var actuales = filas(loop);
    var oculto = loop.querySelector('[data-loop-filas]');
    if (oculto) { oculto.value = actuales.map(function (f) { return f.getAttribute('data-loop-fila'); }).join(','); }
    var etiqueta = loop.getAttribute('data-loop-etiqueta') || 'Fila';
    actuales.forEach(function (fila, i) {
      var titulo = fila.querySelector('[data-loop-numero]');
      if (titulo) { titulo.textContent = etiqueta + ' ' + (i + 1); }
      var quitar = fila.querySelector('[data-loop-quitar]');
      if (quitar) { quitar.setAttribute('aria-label', 'Quitar ' + etiqueta + ' ' + (i + 1)); }
    });
    var maximo = Number(loop.getAttribute('data-loop-max')) || 50;
    var lleno = actuales.length >= maximo;
    var agregar = loop.querySelector('[data-loop-agregar]');
    if (agregar) { agregar.disabled = lleno; }
    var tope = loop.querySelector('[data-loop-tope]');
    if (tope) { tope.hidden = !lleno; }
  }

  function avisarCambio(loop) {
    loop.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function agregar(loop) {
    var maximo = Number(loop.getAttribute('data-loop-max')) || 50;
    if (filas(loop).length >= maximo) { actualizar(loop); return; }
    var prototipo = loop.querySelector('template[data-loop-prototipo]');
    var lista = loop.querySelector('[data-loop-lista]');
    if (!prototipo || !lista) { return; }
    var marca = loop.getAttribute('data-loop-marca') || '__FILA__';
    var html = prototipo.innerHTML.split(marca).join(uuid());
    var caja = document.createElement('div');
    caja.innerHTML = html.trim();
    var nueva = caja.firstElementChild;
    lista.appendChild(nueva);
    actualizar(loop);
    if (global.nodoBuscador && typeof global.nodoBuscador.montar === 'function') { global.nodoBuscador.montar(nueva); }
    var primero = nueva.querySelector('input:not([type="hidden"]), select, textarea');
    if (primero) { primero.focus(); }
    avisarCambio(loop);
  }

  function quitar(boton) {
    var fila = boton.closest('[data-loop-fila]');
    var loop = boton.closest('[data-loop]');
    if (!fila || !loop) { return; }
    var siguiente = fila.nextElementSibling || fila.previousElementSibling;
    fila.remove();
    actualizar(loop);
    var foco = (siguiente && siguiente.querySelector('[data-loop-quitar]')) || loop.querySelector('[data-loop-agregar]');
    if (foco) { foco.focus(); }
    avisarCambio(loop);
  }

  document.addEventListener('click', function (e) {
    var el = e.target instanceof Element ? e.target : null;
    if (!el) { return; }
    var botonAgregar = el.closest('[data-loop-agregar]');
    if (botonAgregar) { agregar(botonAgregar.closest('[data-loop]')); return; }
    var botonQuitar = el.closest('[data-loop-quitar]');
    if (botonQuitar) { quitar(botonQuitar); }
  });

  function iniciar(raiz) {
    (raiz || document).querySelectorAll('[data-loop]').forEach(actualizar);
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', function () { iniciar(); }); }
  else { iniciar(); }

  /** Las filas de un loop como las ve el motor: `[{_fila, <clave>: valor}]`. */
  function respuestasDe(loop, hijos, valorDe) {
    loop = elLoop(loop);
    return filas(loop).map(function (fila) {
      var out = { _fila: fila.getAttribute('data-loop-fila') };
      hijos.forEach(function (hijo) {
        if (hijo.tipo !== 'campo') { return; }
        var caja = fila.querySelector('[data-item="' + hijo.clave + '"]');
        if (!caja) { return; }
        var valor = valorDe(caja);
        if (valor !== null && valor !== undefined && valor !== '') { out[hijo.clave] = valor; }
      });
      return out;
    });
  }

  /**
   * Oculta y deshabilita, fila por fila, lo que no corresponde pedir en esa fila. `leidas` es lo
   * que devolvió `respuestasDe` para este loop; `contexto`, lo efectivo de afuera. Con `oculto`
   * (el loop entero oculto por su condición) se deshabilita todo.
   */
  function aplicarEnFilas(loop, hijos, leidas, contexto, loops, oculto) {
    loop = elLoop(loop);
    if (!loop) { return; }
    var motor = global.NodoCondiciones;
    filas(loop).forEach(function (fila, i) {
      var visibles = (oculto || !motor || !motor.evaluarFila)
        ? null
        : motor.evaluarFila(hijos, leidas[i] || {}, contexto, undefined, loops).visibles;
      hijos.forEach(function (hijo) {
        var caja = fila.querySelector('[data-item="' + hijo.clave + '"]');
        if (!caja) { return; }
        var ocultar = !!oculto || (visibles !== null && !visibles.has(hijo.clave));
        caja.hidden = ocultar;
        caja.querySelectorAll('select, textarea, input').forEach(function (control) { control.disabled = ocultar; });
      });
    });
    loop.querySelectorAll('[data-loop-quitar]').forEach(function (b) { b.disabled = !!oculto; });
    var oculto_filas = loop.querySelector('[data-loop-filas]');
    if (oculto_filas) { oculto_filas.disabled = !!oculto; }
    if (oculto) {
      var agregar = loop.querySelector('[data-loop-agregar]');
      if (agregar) { agregar.disabled = true; }
    } else {
      actualizar(loop);
    }
  }

  global.NodoFilasRepetibles = { iniciar: iniciar, respuestasDe: respuestasDe, aplicarEnFilas: aplicarEnFilas, filas: filas };
})(window);
