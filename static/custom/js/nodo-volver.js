/**
 * NODO — «Volver» regresa a la pantalla que el usuario tenía antes (Cambio 677).
 *
 * El botón de `{% page_header %}` trae del servidor un destino fijo (la pantalla «madre»), así que
 * quien entraba por otro lado —la bitácora desde un edificio— volvía a un lugar donde no había
 * estado. Este script recuerda, **por pestaña**, las pantallas recorridas y apunta el botón a la
 * anterior. Mejora progresiva: sin recorrido (enlace directo, pestaña nueva) o sin este archivo
 * queda el destino del servidor, que por eso tiene que seguir siendo correcto.
 *
 * Reglas:
 *   - Una pantalla es su ruta, sin la query: filtrar, paginar o cambiar de solapa no suma pasos,
 *     y al volver se recupera la última query y la solapa abierta.
 *   - Volver a una pantalla ya recorrida corta el recorrido ahí: no hay idas y vueltas sin fin.
 *   - Un formulario que se envió y llevó a otra pantalla sale del recorrido: después de guardar,
 *     «Volver» no reabre el formulario. Excepción: si el servidor vuelve justo a esa pantalla (el
 *     paso anterior de un asistente), se conserva. Los modales (`role="dialog"`) no cuentan.
 *   - Con `?next=` en la URL el origen ya lo resolvió la vista, y manda.
 *   - Retroceder dentro de un asistente (`data-paso-anterior`: «Anterior» y los pasos hechos) tampoco
 *     suma un paso: la pantalla que se deja sale, y «Cancelar» no lleva hacia adelante.
 *   - Las pantallas de error no se registran (`data-sin-registro`), ni la respuesta de un POST cuya
 *     ruta no se había visitado (`data-respuesta-post`): puede no aceptar GET.
 *
 * Se aplica al volver del encabezado (`data-volver`) y a los «Cancelar» de los formularios que
 * llevan al mismo destino que él. En `sessionStorage` van solo rutas de este sitio, con el id del
 * usuario en la clave para no mezclar dos cuentas en la misma pestaña.
 */
(function () {
    'use strict';

    var MAXIMO = 30;
    var guion = document.currentScript;
    var usuario = (guion && guion.getAttribute('data-usuario')) || '';
    var CLAVE = 'nodo-volver:' + usuario;
    var CLAVE_ENVIO = CLAVE + ':envio';
    var CLAVE_REGRESO = CLAVE + ':regreso';
    var registra = seRegistra();

    // Sin almacenamiento (modo privado estricto) todo queda en el destino del servidor.
    function leer(clave) {
        try { return JSON.parse(window.sessionStorage.getItem(clave)); } catch (e) { return null; }
    }
    function guardar(clave, valor) {
        try {
            if (valor === null) window.sessionStorage.removeItem(clave);
            else window.sessionStorage.setItem(clave, JSON.stringify(valor));
        } catch (e) { /* sin almacenamiento */ }
    }

    // Ruta + query de una URL de este sitio, o '' si apunta a otro lado.
    function local(href) {
        try {
            var url = new URL(href, window.location.href);
            return url.origin === window.location.origin ? url.pathname + url.search : '';
        } catch (e) { return ''; }
    }
    function ruta(url) { return url.split('?')[0]; }

    function recorrido() {
        var guardado = leer(CLAVE);
        if (!Array.isArray(guardado)) return [];
        return guardado.filter(function (paso) {
            return paso && typeof paso.url === 'string' && /^\/(?![\/\\])/.test(paso.url);
        });
    }

    function seRegistra() {
        if (!guion) return true;
        if (guion.hasAttribute('data-sin-registro')) return false;
        return !guion.hasAttribute('data-respuesta-post') || recorrido().some(function (paso) {
            return ruta(paso.url) === window.location.pathname;
        });
    }

    function botonVolver() { return document.querySelector('a[data-volver]'); }

    // El destino que mandó el servidor, aunque el href ya se haya cambiado (bfcache).
    function destinoDelServidor(boton) {
        if (!boton) return '';
        if (!boton.hasAttribute('data-volver-servidor')) {
            boton.setAttribute('data-volver-servidor', boton.getAttribute('href'));
        }
        return local(boton.getAttribute('data-volver-servidor'));
    }

    function registrar(pasos, actual, delServidor) {
        var envio = leer(CLAVE_ENVIO);
        guardar(CLAVE_ENVIO, null);
        var ultimo = pasos[pasos.length - 1];
        if (envio && ultimo && envio === ruta(ultimo.url) && envio !== ruta(actual) && envio !== ruta(delServidor)) {
            pasos = pasos.slice(0, -1);
        }
        for (var i = 0; i < pasos.length; i++) {
            if (ruta(pasos[i].url) === ruta(actual)) {
                return pasos.slice(0, i).concat({ url: actual, solapa: pasos[i].solapa });
            }
        }
        return pasos.concat({ url: actual }).slice(-MAXIMO);
    }

    function apuntar(boton, delServidor, anterior) {
        if (!anterior || new URLSearchParams(window.location.search).has('next')) return;
        var original = boton && boton.getAttribute('data-volver-servidor');
        if (boton) {
            boton.setAttribute('href', anterior);
            // El nombre accesible del servidor solo vale si el destino es el mismo.
            if (ruta(anterior) !== ruta(delServidor)) {
                boton.setAttribute('aria-label', 'Volver a la pantalla anterior');
            }
        }
        Array.prototype.forEach.call(document.querySelectorAll('form a[href]'), function (enlace) {
            if (enlace.textContent.trim() !== 'Cancelar' || enlace.closest('[role="dialog"]')) return;
            if (original && local(enlace.getAttribute('href')) === delServidor) enlace.setAttribute('href', anterior);
        });
    }

    // Al regresar se reabre la solapa que estaba a la vista, con el mismo click que haría el usuario.
    function reabrirSolapa(paso) {
        if (leer(CLAVE_REGRESO) !== ruta(paso.url)) return;
        guardar(CLAVE_REGRESO, null);
        var tab = paso.solapa && document.getElementById(paso.solapa);
        if (tab && tab.getAttribute('role') === 'tab' && tab.getAttribute('aria-selected') !== 'true') tab.click();
    }

    function anotarSolapa() {
        if (!registra) return;
        var pasos = recorrido();
        var paso = pasos[pasos.length - 1];
        if (!paso || ruta(paso.url) !== window.location.pathname) return;
        var tab = document.querySelector('[role="tab"][aria-selected="true"][id]');
        paso.url = window.location.pathname + window.location.search;
        paso.solapa = tab ? tab.id : undefined;
        guardar(CLAVE, pasos);
    }

    function montar() {
        var boton = botonVolver();
        var delServidor = destinoDelServidor(boton);
        var pasos = recorrido();
        if (!registra) {
            var ultimo = pasos[pasos.length - 1];
            apuntar(boton, delServidor, ultimo && ultimo.url);
            return;
        }
        pasos = registrar(pasos, window.location.pathname + window.location.search, delServidor);
        guardar(CLAVE, pasos);
        var anterior = pasos[pasos.length - 2];
        apuntar(boton, delServidor, anterior && anterior.url);
        reabrirSolapa(pasos[pasos.length - 1]);
    }

    function marcarEnvio(form) {
        if (!registra || !form || (form.getAttribute('method') || 'get').toLowerCase() === 'get') return;
        if (form.closest('[role="dialog"]')) return;
        guardar(CLAVE_ENVIO, window.location.pathname);
    }

    document.addEventListener('submit', function (event) { marcarEnvio(event.target); }, true);

    document.addEventListener('click', function (event) {
        var enlace = event.target instanceof Element ? event.target.closest('a[href]') : null;
        if (!enlace) return;
        // Un envío que no cambió de pantalla (errores por AJAX, una descarga) deja de contar.
        var retrocede = registra && enlace.hasAttribute('data-paso-anterior');
        guardar(CLAVE_ENVIO, retrocede ? window.location.pathname : null);
        guardar(CLAVE_REGRESO, enlace.hasAttribute('data-volver') ? ruta(local(enlace.getAttribute('href'))) : null);
    }, true);

    window.addEventListener('pagehide', anotarSolapa);
    // «Atrás» del navegador con la página en memoria: el recorrido se recalcula desde esta pantalla.
    window.addEventListener('pageshow', function (event) { if (event.persisted) montar(); });

    // Después de Alpine, que se inicia en `DOMContentLoaded` o antes y escribe `aria-selected`.
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { setTimeout(montar, 0); });
    } else {
        montar();
    }

    // Para los tests, y para quien envíe un formulario sin pasar por el evento `submit`.
    window.NodoVolver = { montar: montar, marcarEnvio: marcarEnvio };
})();
