"""El formulario para editar las respuestas de un caso en revisión (#1476)."""

from datetime import date

from django import forms
from django.core.exceptions import ValidationError

from programas.forms_dinamicos import INPUT_CLASS, RespuestasDisenoForm, _field_para_campo, es_adjunto
from programas.models import OrigenRequisito, TipoCampo
from programas.services.catalogo_geografico import localidad_pertenece
from programas.services.condiciones import filas_de
from programas.services.filas import problemas_de_forma
from programas.services.foto_campos import es_repetible, todos_los_campos
from programas.services.respuestas import campos_de, fecha_de_referencia, huella_definicion

MENSAJE_CAMBIO_EN_EL_MEDIO = (
    "Las respuestas del caso cambiaron mientras esta pantalla estaba abierta. Volvé al caso y editalas de nuevo."
)
_VACIOS = (None, "", [])


class RespuestasCasoForm(RespuestasDisenoForm):
    """Las preguntas del caso contra **su** foto (E-7), con las condiciones a la fecha en que respondió.

    No se editan acá la identidad, el contacto ni el apoderado, que tienen su sección en el detalle, ni los
    archivos y firmas. Igual cuentan para las condiciones y se conservan como estaban.

    Una respuesta guardada que el control no puede mostrar (una opción que ya no está, un número que llegó
    como texto) se conserva si no se la corrige: guardar otra cosa no la borra.
    """

    version = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, caso, catalogos=None, **kwargs):
        self.catalogos = catalogos
        self.hoy = fecha_de_referencia(caso)
        self._conservar = {}
        self._reenvio = {}  # {nombre: lo que manda el control de una respuesta que no puede mostrar, si no lo tocan}
        self._provincias = {}  # {nombre de la localidad: (nombre de su provincia, la guardada)}
        self._loops_fijos = set()
        guardadas = caso.respuestas or {}
        # Una lista que llegó mal armada (filas sin identificador, o de más) se conserva sin ofrecerla.
        self._mal_armadas = {clave for clave, _ in problemas_de_forma(caso.definicion, guardadas)}
        super().__init__(*args, foto=caso.definicion, guardadas=guardadas, **kwargs)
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
        if not self._se_puede_mostrar(field, nombre, guardada):
            valor = ", ".join(map(str, guardada)) if isinstance(guardada, list) else guardada
            field.help_text = f"Llegó «{valor}», que no es una respuesta válida. Queda así si no la corregís."
            marcadas = guardada if isinstance(guardada, list) and hasattr(field, "choices") else []
            self._reenvio[nombre] = {str(valor) for valor in marcadas if field.valid_value(valor)}
        return field

    def _se_puede_mostrar(self, field, nombre, guardada):
        """Si el control dibuja la respuesta guardada, y por lo tanto la vuelve a mandar igual."""
        try:
            limpia = field.clean(guardada)
        except ValidationError:
            return False
        if isinstance(limpia, date):
            return limpia.isoformat() == str(guardada)  # el control de fecha solo entiende ISO
        if nombre in self._provincias:
            # El navegador solo ofrece las localidades de la provincia elegida.
            return localidad_pertenece(self._provincias[nombre][1], guardada, self.catalogos)
        return True

    def _atar_a_la_provincia(self, field, item, nombre, guardada):
        clave_provincia = item.get("depende_de") or ""
        fila = nombre[len(item["clave"]) :]  # «__<fila>» en un loop, vacío si no
        if clave_provincia:
            field.widget.attrs["data-geo-provincia"] = f"{clave_provincia}{fila}"
            respuestas = self._fila_guardada(fila.removeprefix("__")) if fila else self.guardadas
            self._provincias[nombre] = (f"{clave_provincia}{fila}", respuestas.get(clave_provincia))
        field.widget.attrs["data-geo-valor"] = (self.data.get(nombre) if self.is_bound else guardada) or ""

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

    def _respuestas_de(self, cleaned):
        cleaned = dict(cleaned)
        for nombre, guardada in self._conservar.items():
            if nombre not in self.errors and self._quedo_igual(nombre, cleaned):
                cleaned[nombre] = guardada
        respuestas = {**self._fijas, **super()._respuestas_de(cleaned)}
        self._conservar_en_filas(respuestas)
        return respuestas

    def _quedo_igual(self, nombre, cleaned):
        """Si nadie corrigió una respuesta que el formulario no devuelve tal como está guardada."""
        enviada = cleaned.get(nombre)
        if nombre not in self._reenvio:
            sin_enviar = nombre not in self.data and not isinstance(self.fields[nombre], forms.MultipleChoiceField)
            return sin_enviar and enviada in _VACIOS
        if nombre in self._provincias:
            provincia, guardada = self._provincias[nombre]
            if provincia in self.fields and (cleaned.get(provincia) or guardada) != guardada:
                return False  # con otra provincia, la localidad vieja ya no vale
        return set(enviada if isinstance(enviada, list) else filter(None, [enviada])) == self._reenvio[nombre]

    def _sin_filas_vacias(self, filas):
        """Una fila que solo tiene lo que no se edita acá (un archivo) no está vacía."""
        editables = {item["clave"] for _, _, item, _ in self._celdas}
        propias = {
            str(fila.get("_fila"))
            for clave in self._ids_por_loop
            for fila in filas_de(self.guardadas.get(clave))
            if set(fila) - editables != {"_fila"} or set(fila) == {"_fila"}
        }
        con_datos = {str(fila["_fila"]) for fila in super()._sin_filas_vacias(filas)}
        return [fila for fila in filas if str(fila["_fila"]) in con_datos | propias]

    def _conservar_en_filas(self, respuestas):
        """Lo que no se edita de cada fila (un archivo, una firma) sigue en su fila."""
        for grupo in self.foto.get("items") or []:
            if not es_repetible(grupo) or grupo["clave"] not in respuestas:
                continue
            ajenos = {item["clave"] for item in todos_los_campos({"items": [grupo]}) if not self._se_edita(item)}
            previas = {str(fila.get("_fila")): fila for fila in filas_de(self.guardadas.get(grupo["clave"]))}
            for fila in respuestas[grupo["clave"]]:
                previa = previas.get(str(fila.get("_fila"))) or {}
                fila.update({clave: previa[clave] for clave in ajenos if clave in previa})
