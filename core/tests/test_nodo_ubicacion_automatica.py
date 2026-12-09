"""Pieza «Domicilio con mapa» en modo automático (Cambio 633): el edificio se ubica con Google sin botón.

Corre `nodo-ubicacion.js` en node con Google simulado, como `test_nodo_ubicacion_aviso.py`. Cada escenario devuelve,
después de cada acción, cuántas consultas se le hicieron a Google, qué quedó en latitud, qué aviso se ve y qué pasó
con el envío del formulario.
"""

import json
import os
import subprocess
from pathlib import Path

from django.test import SimpleTestCase

from core.tests.js_harness import NODE, requiere_node

JS = Path(__file__).resolve().parents[2] / "static" / "custom" / "js"

_HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const fuente = fs.readFileSync(process.env.FUENTE, 'utf8');
const fuenteMapa = fs.readFileSync(process.env.FUENTE_MAPA, 'utf8');
const escenarios = JSON.parse(process.env.ESCENARIOS);
function el() {
  const e = {dataset: {}, hidden: false, className: '', disabled: false, value: '', children: [], listeners: {},
    textContent: '', _h: '', classList: {toggle() {}},
    addEventListener(t, f) { this.listeners[t] = f; }, setAttribute() {}, removeAttribute() {},
    hasAttribute() { return false; }, appendChild(c) { this.children.push(c); return c; },
    querySelector() { return el(); }, querySelectorAll() { return []; }, focus() {}, dispatchEvent() {}};
  Object.defineProperty(e, 'innerHTML', {get() { return this._h; }, set(v) { this._h = v; if (v === '') { this.children = []; } }});
  return e;
}
async function correr(esc) {
  const piezas = {}, campos = {d: el(), ex: el(), loc: el(), la: el(), lo: el()};
  campos.d.id = 'd';
  campos.d.value = esc.calle === undefined ? 'Santa Fe' : esc.calle;
  campos.ex.value = '461';
  campos.loc.options = [{value: '', text: '---------'}, {value: 'Resistencia', text: 'Resistencia'}];
  campos.loc.selectedIndex = esc.sinLocalidad ? 0 : 1;
  campos.la.value = esc.lat0 || '';
  campos.lo.value = esc.lng0 || '';
  const raiz = el();
  Object.assign(raiz.dataset, {domicilio: 'd', latitud: 'la', longitud: 'lo', provincia: 'Chaco',
    domicilioExtra: 'ex', localidad: 'loc'});
  const atributos = ['data-a-pedido'].concat(esc.automatico === false ? [] : ['data-automatico']);
  raiz.hasAttribute = (a) => atributos.includes(a);
  raiz.querySelector = function (sel) {
    const alerta = /data-ubicacion-alerta="([^"]+)"/.exec(sel);
    if (alerta) { return {content: {cloneNode() { return {alerta: alerta[1]}; }}}; }
    const clave = /\[data-([a-z-]+)\]/.exec(sel)[1];
    return piezas[clave] || (piezas[clave] = el());
  };
  const lista = raiz.querySelector('[data-ubicacion-candidatos-lista]');
  lista.querySelector = function () { return this.children[0].children[0]; };
  let reenvios = 0, reenvioFrenado = false;
  const form = el();
  // Como el navegador: requestSubmit vuelve a disparar `submit`, que tiene que pasar sin frenarse.
  form.requestSubmit = () => {
    reenvios += 1;
    form.listeners.submit({submitter: null, preventDefault() { reenvioFrenado = true; }, stopPropagation() {}});
  };
  raiz.closest = () => form;
  let alVerse = null;
  const consultas = [];
  const mapa = {};
  let marcador = null;
  class Marcador {
    constructor(o) { this.position = o.position; marcador = this; }
    addListener(t, f) { this[t] = f; }
  }
  const librerias = [
    {AdvancedMarkerElement: Marcador, PinElement: class { constructor() { this.element = {}; } }},
    {Geocoder: class { geocode(o) {
      consultas.push(o.address);
      return new Promise((r) => setTimeout(() => r({results: esc.resultados}), esc.demora || 0));
    } }}
  ];
  // Como el navegador: darle el foco a un candidato de la lista saca el foco de la calle.
  function crear() {
    const e = el();
    e.focus = () => { documento.activeElement = e; if (campos.d.listeners.focusout) { campos.d.listeners.focusout(); } };
    return e;
  }
  const documento = {readyState: 'complete', addEventListener() {}, createElement: crear, activeElement: null,
    createTextNode: (t) => ({t}), documentElement: {},
    getElementById: (id) => campos[id] || null, querySelectorAll: () => [raiz]};
  Object.assign(globalThis, {
    window: globalThis, MutationObserver: class { observe() {} },
    IntersectionObserver: class { constructor(f) { alVerse = f; } observe() {} },
    getComputedStyle: () => ({getPropertyValue: () => 'x'}),
    document: documento, addEventListener() {}
  });
  delete globalThis.NodoMapa;
  vm.runInThisContext(fuenteMapa);
  Object.assign(NodoMapa, {configurado: true, importar: () => Promise.resolve(librerias),
    crearMapa: () => Promise.resolve({addListener(t, f) { mapa[t] = f; }, panTo() {}, setZoom() {}})});
  vm.runInThisContext(esc.topeCorto ? fuente.replace('ESPERA_AL_GUARDAR_MS = 8000', 'ESPERA_AL_GUARDAR_MS = 100') : fuente);
  // En Windows un setTimeout corto tarda hasta ~16 ms: las esperas dejan margen para la cadena de promesas.
  const espera = (ms) => new Promise((r) => setTimeout(r, ms || 60));
  await espera();
  const aviso = () => { const a = piezas['ubicacion-aviso']; return a.hidden || !a.children[0] ? null : a.children[0].alerta; };
  const vistos = [];
  for (const accion of esc.acciones) {
    let prevenido = null;
    if (accion === 'salir') {
      documento.activeElement = null;
      if (campos.d.listeners.focusout) { campos.d.listeners.focusout(); }
    } else if (accion === 'al-numero') {
      documento.activeElement = campos.ex;
      if (campos.d.listeners.focusout) { campos.d.listeners.focusout(); }
    } else if (accion.startsWith('calle:')) {
      campos.d.value = accion.slice(6);
    } else if (accion === 'enter') {
      documento.activeElement = campos.d;
      campos.d.listeners.keydown({key: 'Enter', preventDefault() {}});
    } else if (accion === 'ver') {
      if (alVerse) { alVerse([{isIntersecting: true}]); }
    } else if (accion === 'enviar') {
      const evento = {submitter: null, preventDefault() { prevenido = true; }, stopPropagation() {}};
      prevenido = false;
      if (form.listeners.submit) { form.listeners.submit(evento); }
    } else if (accion.startsWith('elegir:')) {
      lista.children[Number(accion.split(':')[1])].children[0].listeners.click();
    } else if (accion === 'tocar') {
      mapa.click({latLng: {lat: -27.4, lng: -58.9}});
    } else if (accion === 'esperar') {
      await espera(400);
    }
    await espera();
    vistos.push({consultas: consultas.length, lat: campos.la.value, aviso: aviso(), prevenido, reenvios, reenvioFrenado});
  }
  return vistos;
}
(async () => {
  const salida = [];
  for (const esc of escenarios) { salida.push(await correr(esc)); }
  console.log(JSON.stringify(salida));
})();
"""


def _resultado(tipo, direccion="Santa Fe 461, Resistencia"):
    return {
        "formatted_address": direccion,
        "geometry": {"location_type": tipo, "location": {"lat": -27.451, "lng": -58.987}},
    }


PRECISO = [_resultado("ROOFTOP")]
APROXIMADO = [_resultado("GEOMETRIC_CENTER")]


@requiere_node
class UbicacionAutomaticaTest(SimpleTestCase):
    def correr(self, *escenarios):
        proceso = subprocess.run(
            [NODE, "-e", _HARNESS],
            env={
                **os.environ,
                "FUENTE": str(JS / "nodo-ubicacion.js"),
                "FUENTE_MAPA": str(JS / "nodo-mapa.js"),
                "ESCENARIOS": json.dumps(list(escenarios)),
            },
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(proceso.returncode, 0, proceso.stderr)
        return json.loads(proceso.stdout)

    def test_al_salir_de_la_direccion_un_resultado_preciso_se_escribe_solo(self):
        (pasos,) = self.correr({"resultados": PRECISO, "acciones": ["salir"]})

        self.assertEqual(pasos[0]["consultas"], 1)
        self.assertEqual(pasos[0]["lat"], "-27.451000")
        self.assertIsNone(pasos[0]["aviso"])

    def test_un_resultado_aproximado_no_se_guarda_y_avisa(self):
        (pasos,) = self.correr({"resultados": APROXIMADO, "acciones": ["salir"]})

        self.assertEqual(pasos[0]["consultas"], 1)
        self.assertEqual(pasos[0]["lat"], "")
        self.assertEqual(pasos[0]["aviso"], "aproximado-sin-guardar")

    def test_un_candidato_aproximado_elegido_de_la_lista_tampoco_se_guarda(self):
        varios = [_resultado("GEOMETRIC_CENTER", "A"), _resultado("ROOFTOP", "B")]
        aproximado, preciso = self.correr(
            {"resultados": varios, "acciones": ["salir", "elegir:0"]},
            {"resultados": varios, "acciones": ["salir", "elegir:1"]},
        )

        # Con varios resultados no se escribe nada hasta que la persona elige.
        self.assertEqual(aproximado[0]["lat"], "")
        self.assertEqual(aproximado[1]["lat"], "")
        self.assertEqual(aproximado[1]["aviso"], "aproximado-sin-guardar")
        self.assertEqual(preciso[1]["lat"], "-27.451000")

    def test_sin_el_modo_automatico_salir_no_consulta(self):
        # El domicilio de una persona sigue a pedido (SEC-33): salir del campo no le manda nada a Google.
        (pasos,) = self.correr({"automatico": False, "resultados": PRECISO, "acciones": ["salir", "ver"]})

        self.assertEqual([p["consultas"] for p in pasos], [0, 0])

    def test_pasar_de_la_calle_al_numero_no_consulta(self):
        (pasos,) = self.correr({"resultados": PRECISO, "acciones": ["al-numero", "salir"]})

        self.assertEqual([p["consultas"] for p in pasos], [0, 1])

    def test_sin_calle_o_sin_localidad_no_consulta(self):
        sin_calle, sin_localidad = self.correr(
            {"calle": "", "resultados": PRECISO, "acciones": ["salir"]},
            {"sinLocalidad": True, "resultados": PRECISO, "acciones": ["salir"]},
        )

        self.assertEqual(sin_calle[0]["consultas"], 0)
        self.assertEqual(sin_localidad[0]["consultas"], 0)

    def test_la_misma_direccion_se_consulta_una_sola_vez_y_una_nueva_vuelve_a_consultar(self):
        aproximada, precisa = self.correr(
            {"resultados": APROXIMADO, "acciones": ["salir", "salir", "ver", "calle:Santa Fe 2", "salir"]},
            {"resultados": PRECISO, "acciones": ["salir", "salir", "enviar"]},
        )

        self.assertEqual([p["consultas"] for p in aproximada], [1, 1, 1, 1, 2])
        self.assertEqual([p["consultas"] for p in precisa], [1, 1, 1])

    def test_editar_un_edificio_sin_coordenadas_lo_ubica_al_verse(self):
        sin_punto, con_punto = self.correr(
            {"resultados": PRECISO, "acciones": ["ver"]},
            {"lat0": "-27.5", "lng0": "-58.9", "resultados": PRECISO, "acciones": ["ver", "salir", "enviar"]},
        )

        self.assertEqual(sin_punto[0]["consultas"], 1)
        self.assertEqual(sin_punto[0]["lat"], "-27.451000")
        # Con coordenadas guardadas para la misma dirección no se gasta una consulta.
        self.assertEqual([p["consultas"] for p in con_punto], [0, 0, 0])
        self.assertEqual(con_punto[-1]["lat"], "-27.5")

    def test_el_punto_marcado_a_mano_no_lo_pisa_google(self):
        (pasos,) = self.correr({"resultados": PRECISO, "acciones": ["ver", "tocar", "calle:Otra 10", "salir"]})

        self.assertEqual([p["consultas"] for p in pasos], [1, 1, 1, 1])
        self.assertEqual(pasos[-1]["lat"], "-27.400000")

    def test_guardar_espera_a_google_y_despues_reenvia_una_sola_vez(self):
        (pasos,) = self.correr({"resultados": PRECISO, "demora": 200, "acciones": ["enviar", "esperar"]})

        # El primer envío se frena (el AJAX no lo ve) y sale solo cuando Google contestó, con el punto escrito.
        self.assertTrue(pasos[0]["prevenido"])
        self.assertEqual(pasos[0]["reenvios"], 0)
        self.assertEqual(pasos[1]["reenvios"], 1)
        self.assertEqual(pasos[1]["lat"], "-27.451000")

    def test_la_busqueda_manual_tambien_cuenta_como_consultada(self):
        varios = [_resultado("ROOFTOP", "A"), _resultado("ROOFTOP", "B")]
        con_varios, aproximado, sin_resultados = self.correr(
            {"resultados": varios, "acciones": ["enter", "salir"]},
            {"resultados": APROXIMADO, "acciones": ["enter", "salir", "enviar"]},
            {"resultados": [], "acciones": ["enter", "salir", "enviar"]},
        )

        # Con varios resultados el foco pasa a la lista y sale de la calle: eso no vuelve a consultar.
        self.assertEqual([p["consultas"] for p in con_varios], [1, 1])
        self.assertEqual([p["consultas"] for p in aproximado], [1, 1, 1])
        self.assertEqual([p["consultas"] for p in sin_resultados], [1, 1, 1])
        self.assertFalse(sin_resultados[-1]["prevenido"])

    def test_el_reenvio_despues_de_esperar_no_se_vuelve_a_frenar(self):
        (pasos,) = self.correr({"resultados": PRECISO, "demora": 200, "acciones": ["enviar", "esperar"]})

        self.assertEqual(pasos[1]["reenvios"], 1)
        self.assertFalse(pasos[1]["reenvioFrenado"])

    def test_si_google_tarda_mas_que_el_tope_guarda_igual_sin_coordenadas(self):
        (pasos,) = self.correr(
            {"resultados": PRECISO, "demora": 1500, "topeCorto": True, "acciones": ["enviar", "esperar"]}
        )

        self.assertTrue(pasos[0]["prevenido"])
        self.assertEqual(pasos[1]["reenvios"], 1)
        self.assertFalse(pasos[1]["reenvioFrenado"])
        self.assertEqual(pasos[1]["lat"], "")

    def test_un_segundo_guardar_durante_la_espera_no_arma_otro_envio(self):
        (pasos,) = self.correr(
            {"resultados": PRECISO, "demora": 1500, "topeCorto": True, "acciones": ["enviar", "enviar", "esperar"]}
        )

        self.assertTrue(pasos[1]["prevenido"])
        self.assertEqual(pasos[-1]["reenvios"], 1)

    def test_guardar_sin_nada_que_ubicar_no_se_frena(self):
        sin_direccion, ya_ubicado = self.correr(
            {"calle": "", "resultados": PRECISO, "acciones": ["enviar"]},
            {"resultados": PRECISO, "acciones": ["salir", "enviar"]},
        )

        self.assertFalse(sin_direccion[0]["prevenido"])
        self.assertFalse(ya_ubicado[1]["prevenido"])
        self.assertEqual(ya_ubicado[1]["reenvios"], 0)
