/**
 * Motor de condiciones del formulario — espejo en JS de
 * `programas/services/condiciones.py` (Cambio 58, RN-6 y RN-7).
 *
 * Misma semántica y mismos nombres de operador: lo que decide el navegador
 * mientras la persona completa lo vuelve a decidir el servidor al guardar.
 * Una fuente vacía no cumple nada salvo `vacio` / `no_adjuntado`; un ítem
 * oculto cuenta como vacío para los que dependen de él; el hijo de un grupo
 * oculto está oculto.
 *
 * Grupo repetible (issue 1493): un grupo con `repetible: true` es un loop; su respuesta
 * es una lista de filas `[{_fila, <clave>: valor}]` y sus hijos se evalúan fila por
 * fila. Desde afuera, una regla mira un campo del loop con `filas: alguna | ninguna
 * | todas`, o el loop mismo como fuente para comparar la cantidad de filas.
 */
(function (global) {
  'use strict';

  function estaVacio(valor) {
    if (valor === null || valor === undefined) { return true; }
    if (typeof valor === 'string') { return valor.trim() === ''; }
    if (Array.isArray(valor)) { return valor.length === 0; }
    if (typeof valor === 'object') { return Object.keys(valor).length === 0; }
    return false;
  }

  function aFecha(valor) {
    if (valor instanceof Date) { return isNaN(valor.getTime()) ? null : valor; }
    if (typeof valor !== 'string') { return null; }
    var t = valor.trim();
    var anio, mes, dia;
    // Los dos formatos de `fecha_o_none` (servidor), que como `strptime` aceptan
    // el mes y el día sin el cero: «2010-3-14», «1/5/2010».
    var m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(t);
    if (m) {
      anio = +m[1]; mes = +m[2]; dia = +m[3];
    } else {
      m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(t);
      if (!m) { return null; }
      anio = +m[3]; mes = +m[2]; dia = +m[1];
    }
    // `new Date` corre el desborde («31/02/2010» pasaba a ser el 3 de marzo) y lee
    // los años de dos cifras como 19xx; el servidor devuelve None. Una fecha
    // imposible no tiene edad (issue 895).
    var fecha = new Date(2000, 0, 1);
    fecha.setFullYear(anio, mes - 1, dia);
    if (anio < 1 || fecha.getFullYear() !== anio || fecha.getMonth() !== mes - 1 || fecha.getDate() !== dia) {
      return null;
    }
    return fecha;
  }

  function aNumero(valor) {
    if (typeof valor === 'boolean') { return null; }
    if (typeof valor === 'number') { return isNaN(valor) ? null : valor; }
    if (valor === null || typeof valor !== 'string') { return null; }
    // Como `_numero` del servidor: un entero, o un decimal si lleva punto (o
    // coma). `Number()` leía «1e3», «0x10» o «Infinity» como números y el
    // servidor no (issue 895).
    var t = valor.trim().replace(/,/g, '.');
    var patron = t.indexOf('.') === -1 ? /^[+-]?\d+$/ : /^[+-]?(\d+\.\d*|\.\d+)([eE][+-]?\d+)?$/;
    return patron.test(t) ? Number(t) : null;
  }

  function aLista(valor) {
    if (valor === null || valor === undefined) { return []; }
    if (Array.isArray(valor)) { return valor.map(String); }
    return [String(valor)];
  }

  function edadEnAnios(fechaNacimiento, hoy) {
    var nac = aFecha(fechaNacimiento);
    if (!nac) { return null; }
    hoy = hoy || new Date();
    var edad = hoy.getFullYear() - nac.getFullYear();
    var antes = (hoy.getMonth() < nac.getMonth()) || (hoy.getMonth() === nac.getMonth() && hoy.getDate() < nac.getDate());
    return edad - (antes ? 1 : 0);
  }

  function evaluarRegla(regla, valor, hoy) {
    var op = regla.op;
    var esperado = regla.valor;
    var vacio = estaVacio(valor);

    if (op === 'vacio' || op === 'no_adjuntado') { return vacio; }
    if (vacio) { return false; }
    if (op === 'completo' || op === 'adjuntado') { return true; }

    if (op === 'es') { return String(valor) === String(esperado); }
    if (op === 'no_es') { return String(valor) !== String(esperado); }
    if (op === 'es_alguno') { return aLista(esperado).indexOf(String(valor)) !== -1; }
    if (op === 'incluye') { return aLista(valor).indexOf(String(esperado)) !== -1; }
    if (op === 'no_incluye') { return aLista(valor).indexOf(String(esperado)) === -1; }
    if (op === 'incluye_alguno') {
      var propios = aLista(valor);
      return aLista(esperado).some(function (v) { return propios.indexOf(v) !== -1; });
    }

    if (['eq', 'ne', 'lt', 'gt', 'le', 'ge'].indexOf(op) !== -1) {
      var a = aNumero(valor), b = aNumero(esperado);
      if (a === null || b === null) { return false; }
      return { eq: a === b, ne: a !== b, lt: a < b, gt: a > b, le: a <= b, ge: a >= b }[op];
    }

    if (op === 'edad_menor' || op === 'edad_mayor' || op === 'edad_igual') {
      var edad = edadEnAnios(valor, hoy), limite = aNumero(esperado);
      if (edad === null || limite === null) { return false; }
      return { edad_menor: edad < limite, edad_mayor: edad > limite, edad_igual: edad === limite }[op];
    }
    if (op === 'edad_entre') {
      var e = edadEnAnios(valor, hoy);
      var rango = aLista(esperado).map(aNumero);
      if (e === null || rango.length !== 2 || rango.indexOf(null) !== -1) { return false; }
      return Math.min(rango[0], rango[1]) <= e && e <= Math.max(rango[0], rango[1]);
    }
    if (op === 'anterior' || op === 'posterior') {
      var f = aFecha(valor), l = aFecha(esperado);
      if (!f || !l) { return false; }
      return op === 'anterior' ? f < l : f > l;
    }
    return false;
  }

  var OPERADORES_CANTIDAD_FILAS = ['eq', 'ne', 'lt', 'gt', 'le', 'ge'];

  function filasDe(valor) {
    if (!Array.isArray(valor)) { return []; }
    return valor.filter(function (fila) { return fila !== null && typeof fila === 'object' && !Array.isArray(fila); });
  }

  function loopsDe(items) {
    var grupos = new Set(), grupoDe = {};
    items.forEach(function (item) {
      if (item.tipo === 'grupo' && item.repetible) { grupos.add(item.clave); }
    });
    items.forEach(function (item) {
      if (item.padre && grupos.has(item.padre)) { grupoDe[item.clave] = item.padre; }
    });
    return { grupos: grupos, grupoDe: grupoDe };
  }

  function evaluarReglaEn(regla, respuestas, hoy, loops) {
    var fuente = regla.fuente;
    if (loops && loops.grupos.size) {
      if (loops.grupos.has(fuente)) {
        if (OPERADORES_CANTIDAD_FILAS.indexOf(regla.op) === -1) { return false; }
        return evaluarRegla(regla, filasDe(respuestas[fuente]).length, hoy);
      }
      var grupo = loops.grupoDe[fuente];
      var cuantificador = regla.filas;
      if (grupo && ['alguna', 'ninguna', 'todas'].indexOf(cuantificador) !== -1) {
        var resultados = filasDe(respuestas[grupo]).map(function (fila) { return evaluarRegla(regla, fila[fuente], hoy); });
        if (cuantificador === 'alguna') { return resultados.some(Boolean); }
        if (cuantificador === 'ninguna') { return !resultados.some(Boolean); }
        return resultados.length > 0 && resultados.every(Boolean);
      }
    }
    return evaluarRegla(regla, respuestas[fuente], hoy);
  }

  function evaluar(condicion, respuestas, hoy, loops) {
    if (!condicion) { return true; }
    var reglas = condicion.reglas || [];
    if (!reglas.length) { return true; }
    var modo = condicion.modo || 'todas';
    var resultados = reglas.map(function (r) { return evaluarReglaEn(r, respuestas, hoy, loops); });
    return modo === 'todas' ? resultados.every(Boolean) : resultados.some(Boolean);
  }

  /**
   * Una fila de un loop: {efectiva, visibles}. Cada fila se evalúa sola, con lo
   * efectivo de afuera más lo ya decidido en esa misma fila (como `evaluar_fila`).
   */
  function evaluarFila(hijos, fila, contexto, hoy, loops) {
    var efectiva = {}, visibles = new Set();
    if (Object.prototype.hasOwnProperty.call(fila, '_fila')) { efectiva._fila = fila._fila; }
    hijos.forEach(function (hijo) {
      if (evaluar(hijo.condicion, Object.assign({}, contexto, efectiva), hoy, loops)) {
        visibles.add(hijo.clave);
        if (hijo.tipo !== 'texto' && Object.prototype.hasOwnProperty.call(fila, hijo.clave)) {
          efectiva[hijo.clave] = fila[hijo.clave];
        }
      }
    });
    return { efectiva: efectiva, visibles: visibles };
  }

  /**
   * items: [{clave, tipo, padre, condicion}] en orden; respuestas: {clave: valor}.
   * Devuelve {visibles: Set, ocultos: Set, efectivas: {clave: valor}}.
   */
  function aplicar(items, respuestas, hoy) {
    var visibles = new Set(), ocultos = new Set(), efectivas = {};
    var loops = loopsDe(items);
    items.forEach(function (item) {
      var padre = item.padre;
      if (padre && ocultos.has(padre)) { ocultos.add(item.clave); return; }
      if (padre && loops.grupos.has(padre)) { visibles.add(item.clave); return; }
      if (evaluar(item.condicion, efectivas, hoy, loops)) {
        visibles.add(item.clave);
        var tiene = Object.prototype.hasOwnProperty.call(respuestas, item.clave);
        if (loops.grupos.has(item.clave)) {
          if (tiene) {
            var hijos = items.filter(function (hijo) { return hijo.padre === item.clave; });
            var contexto = Object.assign({}, efectivas);
            efectivas[item.clave] = filasDe(respuestas[item.clave]).map(function (fila) {
              return evaluarFila(hijos, fila, contexto, hoy, loops).efectiva;
            });
          }
        } else if (item.tipo !== 'grupo' && tiene) {
          efectivas[item.clave] = respuestas[item.clave];
        }
      } else {
        ocultos.add(item.clave);
      }
    });
    return { visibles: visibles, ocultos: ocultos, efectivas: efectivas };
  }

  global.NodoCondiciones = {
    estaVacio: estaVacio,
    edadEnAnios: edadEnAnios,
    evaluarRegla: evaluarRegla,
    evaluar: evaluar,
    evaluarFila: evaluarFila,
    filasDe: filasDe,
    loopsDe: loopsDe,
    aplicar: aplicar
  };
})(window);
