"""Formularios de la inscripción pública de Becas (#293 paso 1, #294 paso 2)."""

from django import forms

from core.dni import validar_dni_ingresado

# La traducción campo → field vive en `programas.forms_dinamicos` desde que la usa también
# el formulario de un tipo de dispositivo (P17). Se re-exporta: la importan los tests.
from programas.forms_dinamicos import (  # noqa: F401
    ARCHIVO_EXTENSIONES,
    ARCHIVO_MAX_BYTES,
    FilasRepetiblesMixin,
    _attrs_buscador,
    _es_buscador,
    _field_para_campo,
    _validar_archivo,
    es_adjunto,
    es_firma,
    valor_de_firma,
)
from programas.services.catalogo_geografico import localidad_pertenece
from programas.services.foto_campos import es_repetible
from programas.services.personas import fecha_iso
from programas.services.respuestas import aplicar, foto_definicion, legible, planos_de

INPUT_CLASS = "nodo-field w-full"


class InscripcionPaso1Form(forms.Form):
    dni = forms.CharField(
        label="Número de documento",
        max_length=12,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "inputmode": "numeric", "placeholder": "Ej. 30.123.456"}),
    )
    sexo = forms.ChoiceField(
        label="Sexo (como figura en tu DNI)",
        choices=(("", "Elegí una opción"), ("F", "Femenino"), ("M", "Masculino")),
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    captcha = forms.CharField(
        label="Verificación",
        # Opcional a nivel form: con reCAPTCHA activo este campo no se renderiza
        # —el token viaja en `g-recaptcha-response`— y exigirlo dejaba el paso 1
        # imposible de completar. Quien valida de verdad es `captcha_valido()`
        # en la vista, antes que el form, en los dos modos.
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "inputmode": "numeric", "autocomplete": "off"}),
    )

    def clean_dni(self):
        # RED-48: la regla de largo es la de `padron.dni_valido`, no una copia.
        dni = validar_dni_ingresado(self.cleaned_data["dni"])
        return dni

    def clean_sexo(self):
        sexo = self.cleaned_data["sexo"]
        if sexo not in ("F", "M"):
            raise forms.ValidationError("Seleccioná una opción.")
        return sexo


class InscripcionPaso2Form(FilasRepetiblesMixin, forms.Form):
    """Paso 2 del link: el formulario **tal como lo diseñó la convocatoria**
    (Cambio 58, task #345).

    Se construye desde ``definicion_formulario(relevamiento)["items"]`` —la
    misma definición anidada que consume la app— y cada campo se nombra por su
    clave de ítem (``pg-<pk>``, ``rn-<pk>``, ``cp-…``). Lo que el paso 1 ya sabe
    del titular (DNI, sexo y, si la identidad se validó, nombre, apellido y
    fecha de nacimiento) no se vuelve a pedir: se muestra fijo y viaja igual en
    las respuestas. Las condiciones se evalúan en el navegador mientras se
    completa y **otra vez acá** (RN-6): un campo oculto no se exige y lo
    respondido para él se descarta.
    """

    # Geolocalización del navegador (best effort — asunción del análisis #289).
    gps_lat = forms.DecimalField(required=False, max_digits=9, decimal_places=6, widget=forms.HiddenInput)
    gps_lng = forms.DecimalField(required=False, max_digits=9, decimal_places=6, widget=forms.HiddenInput)

    def __init__(self, *args, definicion, identificacion, **kwargs):
        super().__init__(*args, **kwargs)
        self.definicion = definicion
        # Cambio 418: el catálogo geográfico viaja aparte de la foto (que arma
        # solo con los ítems); de acá salen las opciones de Provincia y Localidad.
        self.catalogos = definicion.get("catalogos") or {}
        self.foto = foto_definicion(None, definicion)
        self.identificacion = identificacion
        # "personas" (Base de Personas) y "padron" (Cambio 57) traen la
        # identidad validada: no se le vuelve a pedir a la persona.
        self.es_manual = identificacion.get("origen") not in ("personas", "padron")
        self.fijas = {}  # clave → valor que ya sabemos del paso 1
        self.obligatorios = {}  # clave → bool (lo exige clean() si quedó visible)
        self._ocultos = set()
        self._campos = []  # [(clave, item)] de los que son fields
        self._grupos = []
        self._efectivas = {}
        self._iniciar_loops()
        datos = identificacion.get("datos") or {}
        for grupo in self.foto["items"]:
            if es_repetible(grupo):
                # Grupo repetible (#1495): una fila por integrante; en el link no hay nada guardado.
                self._grupos.append(self._preparar_loop(grupo, None))
                continue
            filas = []
            for item in grupo.get("items") or []:
                if item.get("tipo_item") != "campo":
                    filas.append(
                        {
                            "tipo": "texto",
                            "clave": item["clave"],
                            "texto": item.get("texto", ""),
                        }
                    )
                    continue
                filas.append(self._preparar_campo(item, datos))
            self._grupos.append(
                {
                    "clave": grupo["clave"],
                    "titulo": grupo.get("titulo", ""),
                    "subtitulo": grupo.get("subtitulo", ""),
                    "items": filas,
                }
            )

    # --- Construcción -----------------------------------------------------
    def _preparar_campo(self, item, datos):
        clave = item["clave"]
        origen = item.get("origen") or "pregunta"
        vinculo = item.get("vinculo") or ""
        fila = {
            "tipo": "campo",
            "clave": clave,
            "label": item.get("texto", ""),
            "obligatorio": bool(item.get("obligatorio")),
            "es_archivo": es_adjunto(item) and not es_firma(item),
            # Múltiple apilado (checkboxes): el template marca el contenedor
            # con .nodo-checks y el estilo vive en nodo-forms.css.
            "es_checks": item.get("tipo") == "SELECTOR_MULTIPLE" and not _es_buscador(item),
            "fijo": None,
            "fijo_texto": "",
            "bound": None,
        }
        valor_fijo = self._valor_fijo(origen, vinculo, datos)
        if valor_fijo:
            self.fijas[clave] = valor_fijo
            fila["fijo"] = valor_fijo
            fila["fijo_texto"] = legible(item, valor_fijo)
            return fila
        field = self._field_vinculado(origen, vinculo, item) or _field_para_campo(item, self.catalogos)
        if item.get("fuente_opciones") == "localidad" and self.is_bound:
            # El <select> sale vacío y lo llena el navegador: al volver con errores
            # le dice cuál era la elegida.
            field.widget.attrs["data-geo-valor"] = self.data.get(clave) or ""
        obligatorio = bool(item.get("obligatorio"))
        if origen == "legajo" and vinculo in ("nombre", "apellido", "dni", "fecha_nacimiento"):
            # La identidad del titular siempre se completa (D14 para la fecha).
            obligatorio = True
        field.required = False  # la obligatoriedad la decide clean(), con las condiciones ya aplicadas
        self.fields[clave] = field
        self.obligatorios[clave] = obligatorio
        self._campos.append((clave, item))
        fila["obligatorio"] = obligatorio
        fila["bound"] = self[clave]
        return fila

    def _campo_de_celda(self, item, nombre, guardada, prototipo):
        """Una celda de un loop: en un loop solo van preguntas sin vínculo (RN-L2), así que
        no hay dato fijo ni control vinculado. La Localidad mira la Provincia de su fila."""
        field = _field_para_campo(item, self.catalogos)
        if item.get("fuente_opciones") == "localidad" and item.get("depende_de"):
            fila = nombre.rsplit("__", 1)[1]
            field.widget.attrs["data-geo-provincia"] = self.nombre_de_celda(item["depende_de"], fila)
            if self.is_bound and not prototipo:
                field.widget.attrs["data-geo-valor"] = self.data.get(nombre) or ""
        field.required = False  # la obligatoriedad la decide clean(), con las condiciones ya aplicadas
        if not prototipo:
            self.fields[nombre] = field
        return {
            "tipo": "campo",
            "clave": item["clave"],
            "label": item.get("texto", ""),
            "obligatorio": bool(item.get("obligatorio")),
            "es_archivo": es_adjunto(item) and not es_firma(item),
            "es_checks": item.get("tipo") == "SELECTOR_MULTIPLE" and not _es_buscador(item),
            "fijo": None,
            "fijo_texto": "",
            "bound": forms.BoundField(self, field, nombre) if prototipo else self[nombre],
        }

    def _valor_fijo(self, origen, vinculo, datos):
        """Lo que ya sabemos del titular por el paso 1 y no se vuelve a pedir."""
        if origen != "legajo":
            return None
        if vinculo == "dni":
            return self.identificacion.get("dni") or None
        if vinculo == "genero":
            return self.identificacion.get("sexo") or None
        if self.es_manual:
            return None
        if vinculo in ("nombre", "apellido"):
            return datos.get(vinculo) or None
        if vinculo == "fecha_nacimiento":
            return fecha_iso(datos.get("fecha_nacimiento")) or None
        return None

    def _field_vinculado(self, origen, vinculo, item):
        """Controles con validación propia para los campos del legajo y del
        apoderado; el resto sale de la definición como cualquier campo."""
        if origen == "pregunta":
            return None
        etiqueta = item.get("texto", "")
        if vinculo == "email":
            return forms.EmailField(
                label=etiqueta,
                widget=forms.EmailInput(attrs={"class": INPUT_CLASS, "placeholder": "nombre@correo.com"}),
            )
        if vinculo == "telefono":
            return forms.CharField(
                label=etiqueta,
                max_length=20,
                widget=forms.TextInput(
                    attrs={"class": INPUT_CLASS, "inputmode": "tel", "placeholder": "Ej. 3624123456"}
                ),
            )
        if vinculo == "dni":
            return forms.CharField(
                label=etiqueta,
                max_length=12,
                widget=forms.TextInput(attrs={"class": INPUT_CLASS, "inputmode": "numeric"}),
            )
        if vinculo == "genero":
            return forms.ChoiceField(
                label=etiqueta,
                choices=(("", "Elegí una opción"), ("F", "Femenino"), ("M", "Masculino")),
                widget=forms.Select(attrs={"class": INPUT_CLASS}),
            )
        if vinculo == "fecha_nacimiento":
            return forms.DateField(label=etiqueta, widget=forms.DateInput(attrs={"class": INPUT_CLASS, "type": "date"}))
        return forms.CharField(label=etiqueta, max_length=120, widget=forms.TextInput(attrs={"class": INPUT_CLASS}))

    # --- Helpers que consume el template ----------------------------------
    def grupos(self):
        return self._grupos

    def planos(self):
        """Los ítems con sus condiciones para el motor del navegador."""
        return planos_de(self.foto)

    # --- Validación con las condiciones aplicadas (RN-6) ------------------
    @staticmethod
    def _serializar(valor):
        if valor in (None, "", []):
            return None
        if hasattr(valor, "name") and hasattr(valor, "size"):
            return valor.name  # archivo: el nombre; el archivo real va aparte
        if isinstance(valor, (list, tuple)):
            return list(valor)
        if hasattr(valor, "isoformat"):
            return valor.isoformat()
        return valor

    def _respuestas_de(self, cleaned):
        respuestas = dict(self.fijas)
        for clave, item in self._campos:
            nuevo = cleaned.get(clave)
            valor = valor_de_firma(nuevo, clave=clave) if es_firma(item) and nuevo else self._serializar(nuevo)
            if valor is not None:
                respuestas[clave] = valor
        respuestas.update(self._filas_de(cleaned, self._valor_de_celda))
        return respuestas

    def _valor_de_celda(self, item, nuevo):
        return self._serializar(nuevo)

    def clean(self):
        cleaned = super().clean()
        # El GPS es best effort y viaja en campos ocultos: uno malformado se
        # descarta entero, porque un error ahí no se puede ver ni corregir.
        if "gps_lat" in self.errors or "gps_lng" in self.errors:
            self.errors.pop("gps_lat", None)
            self.errors.pop("gps_lng", None)
            cleaned["gps_lat"] = cleaned["gps_lng"] = None
        _visibles, ocultos, efectivas = aplicar(self.foto, self._respuestas_de(cleaned))
        self._ocultos = ocultos
        self._efectivas = efectivas
        for clave, item in self._campos:
            if clave in ocultos:
                # Oculto: no se exige y lo que haya llegado se descarta (D11).
                cleaned[clave] = None
                self.errors.pop(clave, None)
                continue
            valor = cleaned.get(clave)
            if (item.get("vinculo") or "") == "dni" and valor:
                try:
                    valor = cleaned[clave] = validar_dni_ingresado(valor)
                except forms.ValidationError as error:
                    self.add_error(clave, error)
                    continue
            if self.obligatorios.get(clave) and valor in (None, "", []) and clave not in self.errors:
                self.add_error(clave, "Este dato es obligatorio.")
        # Grupo repetible (#1495): cada celda como un campo suelto, fila por fila.
        self._limpiar_celdas(cleaned, ocultos, efectivas, exigir_obligatorios=True)
        self._validar_localidades(cleaned, ocultos)
        self._validar_localidades_de_filas(cleaned)
        return cleaned

    def _validar_localidades_de_filas(self, cleaned):
        """La Localidad de una fila contra la Provincia de **esa** fila (Cambio 418)."""
        for _clave_loop, fila, item, nombre in self._celdas:
            if item.get("fuente_opciones") != "localidad" or not item.get("depende_de") or nombre in self.errors:
                continue
            localidad = cleaned.get(nombre)
            provincia = cleaned.get(self.nombre_de_celda(item["depende_de"], fila))
            if localidad and provincia and not localidad_pertenece(provincia, localidad, self.catalogos):
                self.add_error(nombre, "Esta localidad no pertenece a la provincia elegida.")

    def _validar_localidades(self, cleaned, ocultos):
        """Cambio 418: una Localidad de catálogo tiene que ser de la Provincia
        elegida. El <select> lo filtra en el navegador, pero un POST armado a mano
        no pasa por ahí. Si la Provincia no se pregunta en este canal o quedó
        oculta por una condición no hay contra qué cruzar, y no se valida."""
        claves = {clave for clave, _item in self._campos}
        for clave, item in self._campos:
            if item.get("fuente_opciones") != "localidad" or clave in ocultos or clave in self.errors:
                continue
            clave_provincia = item.get("depende_de")
            if clave_provincia not in claves or clave_provincia in ocultos:
                continue
            localidad, provincia = cleaned.get(clave), cleaned.get(clave_provincia)
            if localidad and provincia and not localidad_pertenece(provincia, localidad, self.catalogos):
                self.add_error(clave, "Esta localidad no pertenece a la provincia elegida.")

    # --- Salidas hacia la ingesta -----------------------------------------
    def respuestas(self):
        """``{clave: valor}`` de lo visible y respondido, más lo que ya sabíamos
        del titular. Fechas en ISO; los ARCHIVO guardan el nombre."""
        respuestas = dict(self.fijas)
        for clave, _item in self._campos:
            if clave in self._ocultos:
                continue
            nuevo = self.cleaned_data.get(clave)
            valor = valor_de_firma(nuevo, clave=clave) if es_firma(_item) and nuevo else self._serializar(nuevo)
            if valor is not None:
                respuestas[clave] = valor
        # Un loop visible guarda sus filas efectivas: sin lo oculto en cada fila.
        for clave_loop in self._ids_por_loop:
            if clave_loop not in self._ocultos and clave_loop in self._efectivas:
                respuestas[clave_loop] = self._sin_filas_vacias(self._efectivas[clave_loop])
        return respuestas

    def archivos(self):
        """``[(clave, item, archivo)]`` de los ARCHIVO visibles con archivo."""
        subidos = []
        for clave, item in self._campos:
            if not es_adjunto(item) or clave in self._ocultos:
                continue
            archivo = self.cleaned_data.get(clave)
            if isinstance(archivo, dict):
                archivo = archivo.get("archivo")
            if archivo:
                subidos.append((clave, item, archivo))
        # Los de un loop llevan su fila: ``(clave, item, archivo, _fila)``.
        subidos.extend(self._archivos_de_celdas(self._ocultos, self._efectivas))
        return subidos
