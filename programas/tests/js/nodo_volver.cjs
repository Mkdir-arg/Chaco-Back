// Ejecuta `nodo-volver.js` con un navegador mínimo y recorre pantallas: qué destino queda en «Volver».
const assert = require('node:assert/strict');
const script = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));

const ORIGEN = 'https://ejemplo.invalid';

class Elemento {
  constructor(attrs = {}, texto = '') { this.attrs = { ...attrs }; this.textContent = texto; this.clics = 0; }
  getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; }
  setAttribute(n, v) { this.attrs[n] = String(v); }
  hasAttribute(n) { return n in this.attrs; }
  closest(sel) { return sel === '[role="dialog"]' ? (this.enDialogo ? this : null) : this; }
  click() { this.clics += 1; }
}
global.Element = Elemento;

function pestana(usuario = '7') {
  const datos = new Map();
  const almacen = {
    getItem: k => (datos.has(k) ? datos.get(k) : null),
    setItem: (k, v) => datos.set(k, String(v)),
    removeItem: k => datos.delete(k),
  };
  let oyentes = {};
  let actual = null;
  return {
    datos,
    // Abre una pantalla: `servidor` es el volver que mandó Django; `solapas`, los ids; `activa`, cuál.
    abrir(url, { servidor = '/madre/', solapas = [], activa = null, error = false, post = false, cancelar = null, id = usuario } = {}) {
      oyentes = {};
      const destino = new URL(url, ORIGEN);
      const boton = servidor === null ? null : new Elemento({ href: servidor, 'data-volver': '', 'aria-label': 'Volver a la madre' });
      const tabs = solapas.map(s => new Elemento({ id: s, role: 'tab', 'aria-selected': String(s === activa) }));
      tabs.forEach(t => { t.id = t.attrs.id; });
      const enlace = cancelar && new Elemento({ href: cancelar }, ' Cancelar ');
      global.window = {
        location: { href: destino.href, origin: ORIGEN, pathname: destino.pathname, search: destino.search },
        sessionStorage: almacen,
        addEventListener: (e, f) => { oyentes[e] = f; },
      };
      global.document = {
        readyState: 'complete',
        currentScript: new Elemento({ 'data-usuario': id, ...(error ? { 'data-sin-registro': '' } : {}), ...(post ? { 'data-respuesta-post': '' } : {}) }),
        addEventListener: (e, f) => { oyentes[e] = f; },
        querySelector: sel => (sel === 'a[data-volver]' ? boton : tabs.find(t => t.attrs['aria-selected'] === 'true') || null),
        querySelectorAll: () => (enlace ? [enlace] : []),
        getElementById: i => tabs.find(t => t.id === i) || null,
      };
      eval(script);
      actual = { boton, tabs, enlace, volver: boton && boton.attrs.href, etiqueta: boton && boton.attrs['aria-label'] };
      return actual;
    },
    salir() { oyentes.pagehide(); },
    clic(el) { oyentes.click({ target: el }); },
    enviar({ metodo = 'post', enDialogo = false } = {}) {
      const form = new Elemento({ method: metodo });
      form.enDialogo = enDialogo;
      oyentes.submit({ target: form });
    },
  };
}

// El caso que lo originó: institución, edificio, bitácora. Cada «Volver» deshace un paso.
{
  const p = pestana();
  assert.equal(p.abrir('/d/1/', { servidor: '/d/' }).volver, '/d/', 'Sin recorrido manda el servidor');
  assert.equal(p.abrir('/d/1/edificios/2/', { servidor: '/d/1/' }).volver, '/d/1/');
  const bitacora = p.abrir('/d/1/bitacora/?edificio=2', { servidor: '/d/1/' });
  assert.equal(bitacora.volver, '/d/1/edificios/2/', 'Vuelve al edificio, no a la institución');
  assert.equal(bitacora.etiqueta, 'Volver a la pantalla anterior', 'El nombre accesible no miente');
  const edificio = p.abrir('/d/1/edificios/2/', { servidor: '/d/1/' });
  assert.equal(edificio.volver, '/d/1/', 'Al volver se corta el recorrido: no rebota a la bitácora');
  assert.equal(edificio.etiqueta, 'Volver a la madre');
}

// Filtrar o paginar no suma pasos, y al volver se recuperan los filtros.
{
  const p = pestana();
  p.abrir('/lista/');
  p.abrir('/lista/?q=ana');
  p.abrir('/lista/?q=ana&page=2');
  assert.equal(p.abrir('/ficha/9/').volver, '/lista/?q=ana&page=2');
}

// Un formulario guardado sale del recorrido; uno que volvió con errores, uno cancelado y un modal, no.
{
  const p = pestana();
  p.abrir('/lista/');
  p.abrir('/ficha/9/');
  p.abrir('/ficha/9/editar/');
  p.enviar();
  p.abrir('/ficha/9/editar/');
  p.enviar();
  assert.equal(p.abrir('/ficha/9/').volver, '/lista/', 'Tras guardar no vuelve al formulario');
  p.abrir('/alta/');
  p.enviar();
  assert.equal(p.abrir('/ficha/10/').volver, '/ficha/9/', 'El alta enviada no queda en el recorrido');
  p.enviar({ enDialogo: true });
  assert.equal(p.abrir('/ficha/11/').volver, '/ficha/10/', 'Un modal no saca a su pantalla');
  p.enviar({ metodo: 'get' });
  assert.equal(p.abrir('/ficha/12/').volver, '/ficha/11/', 'Una búsqueda tampoco');
  p.enviar();
  p.clic(new Elemento({ href: '/ficha/13/' }));
  assert.equal(p.abrir('/ficha/13/').volver, '/ficha/12/', 'Un envío que no navegó no cuenta');
}

// El paso anterior de un asistente se conserva si el servidor vuelve justo ahí.
{
  const p = pestana();
  p.abrir('/caso/1/');
  p.abrir('/caso/1/ficha/');
  p.enviar();
  assert.equal(p.abrir('/caso/1/cama/', { servidor: '/caso/1/ficha/' }).volver, '/caso/1/ficha/');
}

// Retroceder en un asistente que sale al origen: «Volver» y «Cancelar» no llevan al paso siguiente.
{
  const p = pestana();
  const paso = { servidor: '/edificio/', cancelar: '/edificio/' };
  const anterior = href => new Elemento({ href, 'data-paso-anterior': '' });
  p.abrir('/institucion/');
  p.abrir('/edificio/');
  p.abrir('/ing/persona/', paso);
  p.enviar();
  assert.equal(p.abrir('/ing/plaza/', paso).volver, '/edificio/');
  p.enviar();
  assert.equal(p.abrir('/ing/confirmar/', paso).volver, '/edificio/');
  p.clic(anterior('/ing/plaza/'));
  assert.equal(p.abrir('/ing/plaza/', paso).volver, '/edificio/');
  p.clic(anterior('/ing/persona/'));
  const persona = p.abrir('/ing/persona/', paso);
  assert.equal(persona.volver, '/edificio/');
  assert.equal(persona.enlace.attrs.href, '/edificio/');
}

// La respuesta de un POST a una ruta que solo acepta POST no queda en el recorrido; la de un formulario propio, sí.
{
  const p = pestana();
  p.abrir('/caso/1/');
  p.enviar({ enDialogo: true });
  p.abrir('/caso/1/prioridad/', { post: true });
  assert.equal(p.abrir('/plazos/').volver, '/caso/1/');
  p.abrir('/alta/');
  p.enviar();
  p.abrir('/alta/', { post: true });
  assert.equal(p.abrir('/ayuda/').volver, '/alta/');
}

// `?next=` ya lo resolvió la vista; una pantalla de error no se registra; otro usuario empieza de cero.
{
  const p = pestana();
  p.abrir('/lista/');
  assert.equal(p.abrir('/caso/5/?next=/becas/', { servidor: '/becas/' }).volver, '/becas/');
  assert.equal(p.abrir('/no-existe/', { error: true }).volver, '/caso/5/?next=/becas/');
  assert.equal(p.abrir('/caso/6/').volver, '/caso/5/?next=/becas/', 'El error no quedó en el recorrido');
  assert.equal(p.abrir('/otra/', { id: '8' }).volver, '/madre/');
}

// Solo rutas de este sitio: lo que haya en el almacenamiento no puede sacar al usuario del backoffice.
{
  const p = pestana();
  p.datos.set('nodo-volver:7', JSON.stringify([{ url: '//malo.tld/' }, { url: 'javascript:alert(1)' }, { url: '/\\malo.tld' }, 3]));
  assert.equal(p.abrir('/ficha/1/').volver, '/madre/');
  p.datos.set('nodo-volver:7', 'no es json');
  assert.equal(p.abrir('/ficha/1/').volver, '/madre/');
}

// La solapa abierta se recupera al volver con el botón, y solo ahí.
{
  const p = pestana();
  const opciones = { solapas: ['tab-a', 'tab-b'], activa: 'tab-a' };
  const ficha = p.abrir('/ficha/1/', opciones);
  ficha.tabs[0].attrs['aria-selected'] = 'false';
  ficha.tabs[1].attrs['aria-selected'] = 'true';
  p.salir();
  const detalle = p.abrir('/detalle/1/');
  p.clic(detalle.boton);
  assert.equal(p.abrir('/ficha/1/', opciones).tabs[1].clics, 1, 'Reabre la solapa que estaba a la vista');
  p.abrir('/detalle/1/');
  assert.equal(p.abrir('/ficha/1/', opciones).tabs[1].clics, 0, 'Por otro enlace abre la de siempre');
}

// «Cancelar» del formulario acompaña al botón solo si iban al mismo lugar.
{
  const p = pestana();
  p.abrir('/ficha/1/');
  assert.equal(p.abrir('/ficha/1/editar/', { cancelar: '/madre/' }).enlace.attrs.href, '/ficha/1/');
  p.abrir('/ficha/1/');
  assert.equal(p.abrir('/ficha/1/editar/', { cancelar: '/otro/' }).enlace.attrs.href, '/otro/');
}

console.log('OK');
