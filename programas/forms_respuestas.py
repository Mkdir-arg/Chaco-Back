"""El formulario para editar las respuestas de un caso en revisión (#1476)."""

from django import forms
from django.core.exceptions import ValidationError

from programas.forms_dinamicos import INPUT_CLASS, RespuestasDisenoForm, _field_para_campo, es_adjunto
from programas.models import OrigenRequisito, TipoCampo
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
        self._invalidas = set()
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
        self._fijas |= {clave: guardadas[clave] for clave in self._mal_armadas}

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
        if grupo["clave"] in self._mal_armadas:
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
        try:
            field.clean(guardada)
        except ValidationError:
            valor = ", ".join(map(str, guardada)) if isinstance(guardada, list) else guardada
            field.help_text = f"Llegó «{valor}», que no es una respuesta válida. Queda así si no la corregís."
            self._invalidas.add(nombre)
        return field

    def _atar_a_la_provincia(self, field, item, nombre, guardada):
        clave_provincia = item.get("depende_de") or ""
        fila = nombre[len(item["clave"]) :]  # «__<fila>» en un loop, vacío si no
        if clave_provincia:
            field.widget.attrs["data-geo-provincia"] = f"{clave_provincia}{fila}"
        field.widget.attrs["data-geo-valor"] = (self.data.get(nombre) if self.is_bound else guardada) or ""

    # --- Lo que consume el template ---------------------------------------
    def fijas(self):
        """Lo que no se edita pero mira una condición: el navegador lo lee de acá."""
        return [
            {"clave": clave, "valor": "firmado" if isinstance(valor, dict) else str(valor)}
            for clave, valor in self._fijas.items()
            if clave not in self._mal_armadas
        ]

    # --- Validación --------------------------------------------------------
    def clean_version(self):
        if self.cleaned_data["version"] != self.huella:
            raise ValidationError(MENSAJE_CAMBIO_EN_EL_MEDIO)
        return self.huella

    def _respuestas_de(self, cleaned):
        cleaned = dict(cleaned)
        for nombre, guardada in self._conservar.items():
            sin_enviar = nombre not in self.data and not isinstance(self.fields[nombre], forms.MultipleChoiceField)
            if (
                cleaned.get(nombre) in _VACIOS
                and nombre not in self.errors
                and (sin_enviar or nombre in self._invalidas)
            ):
                cleaned[nombre] = guardada
        respuestas = {**self._fijas, **super()._respuestas_de(cleaned)}
        self._conservar_en_filas(respuestas)
        return respuestas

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
