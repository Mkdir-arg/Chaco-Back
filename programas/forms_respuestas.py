"""El formulario para editar las respuestas de un caso en revisión (#1476)."""

import re
from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.utils.functional import cached_property

from programas.forms_dinamicos import INPUT_CLASS, RespuestasDisenoForm, _field_para_campo, es_adjunto
from programas.models import OrigenRequisito, TipoCampo
from programas.services.catalogo_geografico import localidad_pertenece
from programas.services.condiciones import filas_de
from programas.services.filas import celdas, id_de_fila, problemas_de_forma
from programas.services.foto_campos import repetibles_de, todos_los_campos
from programas.services.respuestas import aplicar, campos_de, fecha_de_referencia, huella_definicion

MENSAJE_CAMBIO_EN_EL_MEDIO = (
    "Las respuestas del caso cambiaron mientras esta pantalla estaba abierta. Volvé al caso y editalas de nuevo."
)
_VACIOS = (None, "", [])
#: Lo que acepta un ``<input type="number">``.
_NUMERO_HTML = re.compile(r"-?\d*\.?\d+([eE][-+]?\d+)?")


class RespuestasCasoForm(RespuestasDisenoForm):
    """Las preguntas del caso contra **su** foto (E-7), con las condiciones a la fecha en que respondió.

    No se editan acá la identidad, el contacto ni el apoderado, que tienen su sección en el detalle, ni los
    archivos y firmas. Igual cuentan para las condiciones y se conservan como estaban.

    Una respuesta guardada que el control no puede mostrar (una opción que ya no está, un número que llegó
    como texto) se conserva si no se la corrige: guardar otra cosa no la borra.
    """

    version = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, data=None, *, caso, catalogos=None):
        self._caso = caso
        self.catalogos = catalogos
        self.hoy = fecha_de_referencia(caso)
        self._conservar = {}
        self._reenvio = {}  # {nombre: lo que manda, si no lo tocan, un control que no devuelve igual la respuesta}
        self._provincias = {}  # {nombre de la localidad: (nombre de su provincia, la guardada)}
        self._loops_fijos = set()
        guardadas = caso.respuestas or {}
        # Una lista que llegó mal armada (filas sin identificador, o de más) se conserva sin ofrecerla.
        self._mal_armadas = {clave for clave, _ in problemas_de_forma(caso.definicion, guardadas)}
        self.foto = caso.definicion
        self._vistas_al_abrir = self._a_la_vista(guardadas)
        super().__init__(data.copy() if data else None, foto=caso.definicion, guardadas=guardadas)
        for nombre in self._reenvio.keys() & self._conservar.keys():
            if self._forma_ajena(self.fields[nombre], self._conservar[nombre]):
                self.initial[nombre] = ""  # el control mostraría el texto de la lista, o una de sus opciones
        self.huella = huella_definicion(guardadas)
        self.initial["version"] = self.huella
        self._grupos = [grupo for grupo in self._grupos if self._tiene_campos(grupo)]
        editables = {clave for clave, _ in self._campos}
        self._fijas = {
            campo["clave"]: guardadas[campo["clave"]]
            for campo in campos_de(self.foto)
            if campo["clave"] not in editables and guardadas.get(campo["clave"]) not in _VACIOS
        }
        self._fijas |= {clave: guardadas[clave] for clave in self._loops_fijos if guardadas.get(clave) not in _VACIOS}

    @staticmethod
    def _tiene_campos(grupo):
        if grupo.get("tipo") == "loop":
            return bool(grupo["campos"])
        return any(fila["tipo"] == "campo" for fila in grupo["items"])

    def _se_edita(self, item):
        if item.get("tipo_item") != "campo":
            return True
        return not es_adjunto(item) and (item.get("origen") or OrigenRequisito.PREGUNTA) == OrigenRequisito.PREGUNTA

    def _preparar_loop(self, grupo, guardadas):
        sin_campos = not any(item.get("tipo_item") == "campo" and self._se_edita(item) for item in grupo["items"])
        if sin_campos or grupo["clave"] in self._mal_armadas:
            self._loops_fijos.add(grupo["clave"])
            return {"tipo": "loop", "clave": grupo["clave"], "campos": []}
        return super()._preparar_loop(grupo, guardadas)

    def _ids_de_filas(self, clave_loop, guardadas):
        if not self.is_bound and not filas_de(guardadas):
            return []  # sin la fila en blanco del alta: contaría como una respuesta en las condiciones
        nombre = f"{clave_loop}__filas"
        if self.is_bound and nombre not in self.data:
            # Un grupo a la vista siempre manda sus filas, aunque sean ninguna: este estaba escondido.
            self.data[nombre] = ",".join(str(fila["_fila"]) for fila in filas_de(guardadas))
        return super()._ids_de_filas(clave_loop, guardadas)

    def _field_de(self, item, nombre, guardada):
        field = _field_para_campo(item, self.catalogos)
        if item.get("fuente_opciones") == "localidad" and self.catalogos:
            self._atar_a_la_provincia(field, item, nombre, guardada)
        if guardada in _VACIOS:
            return field
        if item.get("tipo") == TipoCampo.STRING:
            # La app no pone tope: lo que ya entró se tiene que poder volver a guardar.
            varias_lineas = "\n" in str(guardada)
            widget = forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3}) if varias_lineas else field.widget
            field = forms.CharField(label=field.label, max_length=max(500, len(str(guardada))), widget=widget)
        self._conservar[nombre] = guardada
        multiple = isinstance(field, forms.MultipleChoiceField)
        reenvio = [str(valor) for valor in guardada] if multiple and isinstance(guardada, list) else [str(guardada)]
        if not self._se_puede_mostrar(field, nombre, guardada):
            valor = ", ".join(map(str, guardada)) if isinstance(guardada, list) else guardada
            field.help_text = f"Llegó «{valor}», que no es una respuesta válida. Queda así si no la corregís."
            reenvio = self._reenvio[nombre] = self._lo_que_muestra(field, reenvio)
        elif multiple:
            self._reenvio[nombre] = reenvio  # vuelve en el orden de las opciones, que puede no ser el guardado
        if self.is_bound and nombre not in self.data and not multiple:
            self.data.setlist(nombre, reenvio)  # estaba escondido: solo un selector múltiple puede no viajar vacío
        return field

    @staticmethod
    def _lo_que_muestra(field, valores):
        """De una respuesta que no cierra, lo que el control igual muestra y vuelve a mandar."""
        if isinstance(field, forms.MultipleChoiceField):
            return [valor for valor in valores if field.valid_value(valor)]
        if isinstance(field, forms.IntegerField) and _NUMERO_HTML.fullmatch(valores[0]):
            field.widget.attrs["step"] = "any"  # con el paso por defecto no deja corregir un decimal
            return valores
        return []

    @staticmethod
    def _forma_ajena(field, guardada):
        """Una lista o un objeto en una pregunta de una sola respuesta."""
        return isinstance(guardada, (list, dict)) and not isinstance(field, forms.MultipleChoiceField)

    def _se_puede_mostrar(self, field, nombre, guardada):
        """Si el control dibuja la respuesta guardada, y por lo tanto la vuelve a mandar igual."""
        if self._forma_ajena(field, guardada):
            return False
        try:
            limpia = field.clean(str(guardada) if isinstance(field, forms.DateField) else guardada)
        except ValidationError:
            return False
        if isinstance(limpia, date):
            return limpia.isoformat() == str(guardada)  # el control de fecha solo entiende ISO
        if isinstance(limpia, int):
            return str(limpia) == str(guardada)
        if nombre in self._provincias and self._provincias[nombre][0] in self._vistas_al_abrir:
            # El navegador solo ofrece las localidades de la provincia elegida, si está a la vista.
            return localidad_pertenece(str(self._provincias[nombre][1] or ""), guardada, self.catalogos)
        return True

    def _atar_a_la_provincia(self, field, item, nombre, guardada):
        clave_provincia = item.get("depende_de") or ""
        fila = nombre[len(item["clave"]) :]  # «__<fila>» en un loop, vacío si no
        if clave_provincia:
            field.widget.attrs["data-geo-provincia"] = f"{clave_provincia}{fila}"
            respuestas = self._fila_guardada(fila.removeprefix("__")) if fila else self.guardadas
            self._provincias[nombre] = (f"{clave_provincia}{fila}", respuestas.get(clave_provincia))
        field.widget.attrs["data-geo-valor"] = (self.data.get(nombre, guardada) if self.is_bound else guardada) or ""

    def _fila_guardada(self, id_fila):
        filas = (fila for clave in self._ids_por_loop for fila in filas_de(self.guardadas.get(clave)))
        return next((fila for fila in filas if str(fila.get("_fila")) == id_fila), {})

    # --- Lo que consume el template ---------------------------------------
    def fijas(self):
        """Lo que no se edita pero mira una condición: el navegador lo lee de acá."""
        return [
            {"clave": clave, "valor": "firmado" if isinstance(valor, dict) else str(valor)}
            for clave, valor in self._fijas.items()
            if clave not in self._loops_fijos
        ]

    # --- Validación --------------------------------------------------------
    def clean_version(self):
        if self.cleaned_data["version"] != self.huella:
            raise ValidationError(MENSAJE_CAMBIO_EN_EL_MEDIO)
        return self.huella

    def clean(self):
        for nombre in self._reenvio:
            if nombre in self.errors and self._quedo_igual(nombre):
                del self.errors[nombre]
        return super().clean()

    def _respuestas_de(self, cleaned):
        cleaned = dict(cleaned)
        multiples = {nombre for nombre in self._conservar if isinstance(self.fields[nombre], forms.MultipleChoiceField)}
        iguales = {nombre for nombre in self._reenvio if self._quedo_igual(nombre)}
        # Un selector múltiple que no viajó puede estar vacío o escondido. El navegador evalúa las condiciones
        # con lo que muestra, no con lo guardado, y no conoce las filas de los grupos que no se ofrecen.
        mostrado = cleaned | {n: self._conservar[n] for n in iguales - multiples if self._reenvio[n]}
        fijas = {clave: valor for clave, valor in self._fijas.items() if clave not in self._loops_fijos}
        escondidos = multiples - self._a_la_vista({**fijas, **super()._respuestas_de(mostrado)})
        for nombre in escondidos:
            self.data.setlist(nombre, self._reenvio[nombre])  # si el envío se rechaza, vuelve marcado
        cleaned |= {nombre: self._conservar[nombre] for nombre in iguales | escondidos}
        respuestas = {**self._fijas, **super()._respuestas_de(cleaned)}
        for clave in self._ids_por_loop:
            self._conservar_en_filas(clave, respuestas[clave])
        return respuestas

    def _a_la_vista(self, respuestas):
        """Los nombres de los controles y las claves de los loops que esas respuestas dejan visibles."""
        _, ocultos, efectivas = aplicar(self.foto, respuestas, self.hoy)
        claves = {campo["clave"] for campo in campos_de(self.foto) if self._se_edita(campo)}
        claves |= {grupo["clave"] for grupo, _ in repetibles_de(self.foto)}
        celdas_visibles = {
            self.nombre_de_celda(celda.campo["clave"], celda.fila)
            for celda in celdas(self.foto, efectivas, self.hoy)
            if celda.visible
        }
        return (claves - set(ocultos)) | celdas_visibles

    def _quedo_igual(self, nombre):
        """Si nadie tocó una respuesta que el control no muestra tal como está guardada."""
        if nombre in self._provincias:
            provincia, guardada = self._provincias[nombre]
            if provincia in self.fields and self.data.get(provincia, "") != (guardada or ""):
                if provincia not in self._reenvio or not self._quedo_igual(provincia):
                    return False  # con otra provincia, la localidad vieja ya no vale
        return {valor for valor in self.data.getlist(nombre) if valor} == set(self._reenvio[nombre])

    @cached_property
    def _claves_editables(self):
        return {campo["clave"] for campo in todos_los_campos(self.foto) if self._se_edita(campo)}

    @cached_property
    def _filas_propias(self):
        """Las filas guardadas que no están vacías aunque no quede nada para editar: tienen un archivo, o ya
        habían llegado sin respuestas."""
        con_adjunto = {id_de_fila(fila) for fila in self._caso.adjuntos.values_list("fila", flat=True)}
        propias = set()
        for clave in self._ids_por_loop:
            for fila in filas_de(self.guardadas.get(clave)):
                respondidas = {item for item, valor in fila.items() if item != "_fila" and valor not in _VACIOS}
                if respondidas - self._claves_editables or not respondidas or id_de_fila(fila["_fila"]) in con_adjunto:
                    propias.add(str(fila["_fila"]))
        return propias

    def _sin_filas_vacias(self, filas):
        con_datos = {str(fila["_fila"]) for fila in super()._sin_filas_vacias(filas)}
        return [fila for fila in filas if str(fila["_fila"]) in con_datos | self._filas_propias]

    def _conservar_en_filas(self, clave, filas):
        """Lo que no se edita de cada fila (un archivo) sigue en su fila."""
        previas = {str(fila["_fila"]): fila for fila in filas_de(self.guardadas.get(clave))}
        for fila in filas:
            previa = previas.get(str(fila["_fila"]), {})
            fila.update({item: valor for item, valor in previa.items() if item not in self._claves_editables})
