/* NODO — «Buscar persona» por DNI en el Formulario 1 de Emergencia: «Nuevo caso» de la mesa y la puerta del dispositivo (issue 1386)
 *
 * Mejora progresiva sobre `[data-consulta-persona]` (ver `_formulario1_bloques.html`). Al tocar el botón manda el DNI
 * (y el sexo, si ya se pidió) a `data-consulta-url` por POST con CSRF; el servidor es la misma consulta de identidad
 * que usa la app de campo. Responde con:
 *   200 legajo    completa nombre y apellido y avisa «Encontrada en los legajos de DATAÑACH».
 *   200 personas  completa y avisa «Encontrada en Base de Personas».
 *   404 no_en_legajo  pide el sexo (aparece el selector); al volver a tocar consulta Base de Personas.
 *   404 fallecido     lo avisa y no completa nada.
 *   404 otro          «No la encontramos: cargá nombre y apellido».
 *   429 / 502 / red   avisa sin datos; la carga manual sigue disponible.
 * Los avisos salen por `window.toast`. Todo texto del servidor se escribe con textContent o como valor de un campo:
 * nunca innerHTML. Si este archivo falla, el bloque queda oculto y el formulario es el de siempre.
 *
 * Atributos del contenedor: data-consulta-url, data-consulta-dni (id del DNI), data-consulta-completa
 * (`campo:id,campo:id`: nombre y apellido).
 */
(function () {
    'use strict';

    function aviso(tipo, texto) {
        if (typeof window.toast === 'function') window.toast(tipo, texto);
    }

    function avisar(campo) {
        campo.dispatchEvent(new Event('input', { bubbles: true }));
        campo.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function csrf(form) {
        var el = form && form.querySelector('input[name="csrfmiddlewaretoken"]');
        return el ? el.value : '';
    }

    function montar(raiz) {
        var url = raiz.getAttribute('data-consulta-url');
        var dni = document.getElementById(raiz.getAttribute('data-consulta-dni'));
        var boton = raiz.querySelector('[data-consulta-boton]');
        var grupoSexo = raiz.querySelector('[data-consulta-sexo-grupo]');
        var sexo = raiz.querySelector('[data-consulta-sexo]');
        if (!url || !dni || !boton) return;

        var destinos = {};
        (raiz.getAttribute('data-consulta-completa') || '').split(',').forEach(function (par) {
            var partes = par.split(':');
            if (partes.length === 2) destinos[partes[0]] = document.getElementById(partes[1]);
        });
        var enCurso = false;
        raiz.hidden = false;

        // Cambiar el DNI invalida lo que se pidió: el sexo se vuelve a pedir si hace falta.
        dni.addEventListener('input', function () {
            if (grupoSexo) grupoSexo.hidden = true;
            if (sexo) sexo.value = '';
        });

        function completar(datos) {
            Object.keys(destinos).forEach(function (clave) {
                var campo = destinos[clave];
                if (campo && datos[clave]) {
                    campo.value = datos[clave];
                    avisar(campo);
                }
            });
        }

        function resolver(estado, cuerpo) {
            if (estado === 200 && cuerpo && cuerpo.success && cuerpo.data) {
                completar(cuerpo.data);
                aviso('success', cuerpo.origen === 'legajo'
                    ? 'Encontrada en los legajos de DATAÑACH.'
                    : 'Encontrada en Base de Personas.');
                return;
            }
            if (estado === 404 && cuerpo && cuerpo.no_en_legajo) {
                if (grupoSexo) grupoSexo.hidden = false;
                if (sexo) sexo.focus();
                aviso('info', 'No figura en los legajos. Elegí el sexo y tocá «Buscar persona» para consultar Base de Personas.');
                return;
            }
            if (estado === 404 && cuerpo && cuerpo.fallecido) {
                aviso('warning', 'Base de Personas informa que la persona falleció. No se completó nada.');
                return;
            }
            if (estado === 404) {
                aviso('info', 'No la encontramos: cargá nombre y apellido.');
                return;
            }
            if (estado === 429) {
                aviso('error', 'Superaste el tope de consultas de identidad. Probá de nuevo más tarde o cargá nombre y apellido a mano.');
                return;
            }
            if (estado === 400) {
                aviso('error', 'Escribí un DNI válido para buscar a la persona.');
                return;
            }
            aviso('error', 'No pudimos consultar ahora. Cargá nombre y apellido a mano.');
        }

        boton.addEventListener('click', function () {
            if (enCurso) return;
            var valor = (dni.value || '').trim();
            if (!valor) {
                aviso('warning', 'Escribí el DNI para buscar a la persona.');
                dni.focus();
                return;
            }
            var datos = new FormData();
            datos.append('dni', valor);
            if (sexo && grupoSexo && !grupoSexo.hidden && sexo.value) datos.append('sexo', sexo.value);
            enCurso = true;
            boton.disabled = true;
            fetch(url, {
                method: 'POST',
                body: datos,
                credentials: 'same-origin',
                headers: { 'Accept': 'application/json', 'X-CSRFToken': csrf(dni.form), 'X-Requested-With': 'XMLHttpRequest' }
            }).then(function (r) {
                return r.json().then(function (c) { return { estado: r.status, cuerpo: c }; },
                    function () { return { estado: r.status, cuerpo: null }; });
            }).then(function (r) {
                resolver(r.estado, r.cuerpo);
            }).catch(function () {
                resolver(0, null);
            }).then(function () {
                enCurso = false;
                boton.disabled = false;
            });
        });
    }

    function iniciar() {
        Array.prototype.forEach.call(document.querySelectorAll('[data-consulta-persona]'), montar);
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar);
    else iniciar();
})();
