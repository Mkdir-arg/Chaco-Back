"""Formularios armados desde un diseño del constructor (Cambio 58 y P17).

Un campo de la definición —la misma que consume la app de campo y el link público
(``definicion_formulario``) o la foto de un formulario de tipo de dispositivo— se
traduce a un field de Django **en un solo lugar**: lo usan el paso 2 de la inscripción
pública (``portal.forms.inscripcion``) y el formulario «Crear dispositivo» de P3. Vivía
en el portal; se mudó acá sin cambiar su comportamiento para que el backoffice lo use
sin importar del portal.
"""

import base64
import binascii
from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from core.validators import validar_firma
from programas.models import TipoCampo
from programas.services.firma import (
    FIRMA_MAX_BYTES,
    MENSAJE_FIRMA_FORMATO,
    MENSAJE_FIRMA_TAMANIO,
    MENSAJE_SIN_TRAZO,
    errores_del_firmante,
    es_firmante,
    normalizar_firmante,
    texto_del_firmante,
    validar_imagen_de_firma,
)
from programas.services.respuestas import aplicar, campos_de, planos_de
from programas.services.respuestas_dispositivo import faltantes_de, formulario_vigente, foto_vigente

INPUT_CLASS = "nodo-field w-full"

# Archivos del formulario público: upload anónimo, límites duros (análisis #289).
ARCHIVO_EXTENSIONES = (".jpg", ".jpeg", ".png", ".pdf")
ARCHIVO_MAX_BYTES = 5 * 1024 * 1024
AYUDA_ARCHIVO = "JPG, PNG o PDF, hasta 5 MB."


def _validar_archivo(archivo):
    nombre = (archivo.name or "").lower()
    if not nombre.endswith(ARCHIVO_EXTENSIONES):
        raise forms.ValidationError("Solo se aceptan archivos JPG, PNG o PDF.")
    if archivo.size > ARCHIVO_MAX_BYTES:
        raise forms.ValidationError("El archivo no puede superar los 5 MB.")
    # SIIS-16: la extensión la elige quien sube el archivo, y acá el upload es
    # **anónimo**. Sin mirar el contenido, un `.pdf` con HTML adentro quedaba en
    # `media/` y después lo abría un coordinador desde el backoffice. La firma
    # de los primeros bytes es del archivo, no de su nombre.
    validar_firma(archivo, Path(nombre).suffix, "El archivo no es un JPG, PNG o PDF válido.")


_PREFIJO_PNG = "data:image/png;base64,"


def imagen_desde_trazo(trazo, nombre="firma.png"):
    """El PNG que el recuadro de firma deja en su campo oculto (``data:image/png;base64,…``) como archivo.

    El navegador escribe el trazo en un campo oculto en vez de un ``<input type=file>``: así no
    hace falta interceptar el envío, y anda igual en los formularios que llegan por AJAX.
    """

    if not trazo:
        return None
    if not trazo.startswith(_PREFIJO_PNG):
        raise ValidationError(MENSAJE_FIRMA_FORMATO)
    datos = trazo[len(_PREFIJO_PNG) :]
    # El base64 ocupa 4/3 del binario: se corta antes de decodificar algo enorme.
    if len(datos) > FIRMA_MAX_BYTES * 4 // 3 + 4:
        raise ValidationError(MENSAJE_FIRMA_TAMANIO)
    try:
        contenido = base64.b64decode(datos, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError(MENSAJE_FIRMA_FORMATO) from error
    archivo = ContentFile(contenido, name=nombre)
    validar_imagen_de_firma(archivo)
    return archivo


class FirmaWidget(forms.MultiWidget):
    """El recuadro de firma: el trazo (oculto, lo escribe ``nodo-firma.js``), el nombre y el DNI."""

    template_name = "programas/widgets/firma.html"

    def __init__(self, attrs=None):
        clase = (attrs or {}).get("class", INPUT_CLASS)
        super().__init__(
            [
                forms.HiddenInput(attrs={"data-firma-trazo": "1"}),
                forms.TextInput(
                    attrs={"class": clase, "autocomplete": "name", "placeholder": "Nombre y apellido de quien firma"}
                ),
                forms.TextInput(
                    attrs={"class": clase, "inputmode": "numeric", "maxlength": "11", "placeholder": "DNI"}
                ),
            ],
            attrs,
        )

    def decompress(self, value):
        # No se precarga: una firma guardada se muestra aparte («Ya firmó…») y se rehace entera.
        return [None, None, None]

    def get_context(self, name, value, attrs):
        contexto = super().get_context(name, value, attrs)
        contexto["widget"]["firmante_guardado"] = getattr(self, "firmante_guardado", "")
        return contexto


class FirmaField(forms.MultiValueField):
    """Un campo «Firma» (Cambio 480): limpio vale ``{"archivo", "nombre", "dni"}`` o ``None`` si no se firmó.

    Firmar a medias es error: un trazo sin nombre o DNI, o nombre y DNI sin trazo.
    """

    widget = FirmaWidget

    def __init__(self, *, required=False, **kwargs):
        campos = (forms.CharField(required=False), forms.CharField(required=False), forms.CharField(required=False))
        super().__init__(campos, required=required, require_all_fields=False, **kwargs)

    def compress(self, data_list):
        trazo, nombre, dni = (list(data_list or []) + [None, None, None])[:3]
        if not (trazo or nombre or dni):
            return None
        if not trazo:
            raise ValidationError(MENSAJE_SIN_TRAZO)
        errores = errores_del_firmante({"nombre": nombre, "dni": dni})
        if errores:
            raise ValidationError(errores)
        return {"archivo": imagen_desde_trazo(trazo), "nombre": nombre, "dni": dni}


def es_firma(item):
    return item.get("tipo") == TipoCampo.FIRMA


def es_adjunto(item):
    """¿El campo se responde con un archivo que viaja aparte? (``TipoCampo.con_adjunto``)."""
    return item.get("tipo") in TipoCampo.con_adjunto()


def valor_de_firma(valor, *, clave):
    """Lo que se guarda en las respuestas de un campo FIRMA recién firmado: el firmante con la fecha
    del servidor y el nombre del archivo. ``valor`` es lo que devolvió :class:`FirmaField`."""

    firmante = normalizar_firmante(valor)
    valor["archivo"].name = f"firma-{clave}.png"
    return {**firmante, "archivo": valor["archivo"].name}


def _es_buscador(campo):
    """¿El campo se configuró para elegir con buscador y píldoras? (Cambio 56).

    La presentación llega en la misma definición que consume la app. Un campo
    guardado antes del cambio no la trae: se lee como lista, que es como se veía.
    """
    return campo.get("presentacion") == "BUSCADOR"


# Atributos que enganchan el control de búsqueda con píldoras sobre el <select>
# nativo. El JS (static/custom/js/nodo-buscador.js) lo monta al cargar; si no
# corre, queda el desplegable del navegador y el formulario funciona igual.
def _attrs_buscador(placeholder):
    return {"class": INPUT_CLASS, "data-buscador": "1", "data-buscador-placeholder": placeholder}


class LocalidadCatalogoField(forms.ChoiceField):
    """Localidad del catálogo (Cambio 418): el <select> viaja **vacío** y lo llena
    el navegador según la provincia elegida (``nodo-cascada-geo.js``), porque son
    8779 opciones. El servidor acepta cualquier localidad que exista en el catálogo
    y la cruza con la provincia en ``InscripcionPaso2Form.clean``."""

    def __init__(self, *, todas, **kwargs):
        super().__init__(**kwargs)
        self._todas = todas

    def valid_value(self, value):
        return value in self._todas


def _field_catalogo(campo, catalogos):
    """Provincia o Localidad de ``catalogos`` (la clave de nivel superior de la
    definición). Las opciones no vienen del campo: el campo no las lleva."""
    etiqueta = campo["texto"]
    requerido = bool(campo["obligatorio"])
    vacia = [("", "Elegí una opción")]
    if campo["fuente_opciones"] == "provincia":
        widget = forms.Select(attrs={"class": INPUT_CLASS, "data-geo": "provincia"})
        provincias = catalogos.get("provincias") or []
        return forms.ChoiceField(
            label=etiqueta, required=requerido, choices=vacia + [(p, p) for p in provincias], widget=widget
        )
    widget = forms.Select(
        attrs={"class": INPUT_CLASS, "data-geo": "localidad", "data-geo-provincia": campo.get("depende_de") or ""}
    )
    todas = {n for nombres in (catalogos.get("localidades") or {}).values() for n in nombres}
    return LocalidadCatalogoField(label=etiqueta, required=requerido, choices=vacia, widget=widget, todas=todas)


def _field_para_campo(campo, catalogos=None):
    """Traduce un campo de ``definicion_formulario`` (la misma definición que
    consume la app, RN-P12) a un field de Django. Tipos: ``TipoCampo``.

    ``catalogos`` es la clave del mismo nombre de la definición (Cambio 418): sin
    ella un campo con ``fuente_opciones`` se arma como un selector común."""
    etiqueta = campo["texto"]
    requerido = bool(campo["obligatorio"])
    tipo = campo["tipo"]
    if catalogos and campo.get("fuente_opciones") and tipo == "SELECTOR":
        return _field_catalogo(campo, catalogos)
    if tipo == "INT":
        return forms.IntegerField(
            label=etiqueta,
            required=requerido,
            widget=forms.NumberInput(attrs={"class": INPUT_CLASS, "inputmode": "numeric"}),
        )
    if tipo == "SELECTOR":
        opciones = [("", "Elegí una opción")] + [(o, o) for o in campo["opciones"]]
        if _es_buscador(campo):
            widget = forms.Select(attrs=_attrs_buscador("Buscá una opción"))
        else:
            widget = forms.Select(attrs={"class": INPUT_CLASS})
        return forms.ChoiceField(label=etiqueta, required=requerido, choices=opciones, widget=widget)
    if tipo == "SELECTOR_MULTIPLE":
        opciones = [(o, o) for o in campo["opciones"]]
        if _es_buscador(campo):
            widget = forms.SelectMultiple(attrs=_attrs_buscador("Buscá y elegí una o varias"))
        else:
            widget = forms.CheckboxSelectMultiple()
        return forms.MultipleChoiceField(label=etiqueta, required=requerido, choices=opciones, widget=widget)
    if tipo == "DATE":
        return forms.DateField(
            label=etiqueta,
            required=requerido,
            widget=forms.DateInput(attrs={"class": INPUT_CLASS, "type": "date"}),
        )
    if tipo == "FIRMA":
        return FirmaField(label=etiqueta, required=requerido)
    if tipo == "ARCHIVO":
        return forms.FileField(
            label=etiqueta,
            required=requerido,
            validators=[_validar_archivo],
            widget=forms.ClearableFileInput(attrs={"class": INPUT_CLASS, "accept": ".jpg,.jpeg,.png,.pdf"}),
        )
    return forms.CharField(
        label=etiqueta, required=requerido, max_length=500, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )


def serializar_valor(valor):
    """Un valor limpio del form, como se guarda en ``respuestas``: fechas en ISO y,
    de un archivo, el nombre (el archivo real va aparte)."""
    if valor in (None, "", []):
        return None
    if hasattr(valor, "name") and hasattr(valor, "size"):
        return valor.name
    if isinstance(valor, (list, tuple)):
        return list(valor)
    if hasattr(valor, "isoformat"):
        return valor.isoformat()
    return valor


class RespuestasDisenoForm(forms.Form):
    """Las preguntas de un formulario de tipo de dispositivo (P17), desde su foto.

    Mismo intérprete que el link público de Becas: cada campo se nombra por su clave,
    los textos se muestran en su grupo y las condiciones se evalúan en el navegador y
    **otra vez acá** (un campo oculto no se valida y lo que traiga se descarta).

    A diferencia del link, el tipo de cada valor se valida siempre pero **la
    obligatoriedad no**: el borrador se guarda incompleto y los obligatorios los exige
    «Enviar a validación» (:func:`faltantes_de`). ``guardadas`` son las respuestas ya
    guardadas (edición): precargan por clave y conservan el archivo que no se vuelve a
    subir.
    """

    def __init__(self, *args, foto, guardadas=None, urls_archivos=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.foto = foto
        self.guardadas = dict(guardadas or {})
        self.urls_archivos = dict(urls_archivos or {})  # {clave: URL de /media/} del archivo ya guardado
        self.obligatorios = {}
        self._campos = []  # [(clave, item)] de los que son fields
        self._grupos = []
        self._ocultos = set()
        for grupo in foto.get("items") or []:
            filas = []
            for item in grupo.get("items") or []:
                if item.get("tipo_item") != "campo":
                    filas.append({"tipo": "texto", "clave": item["clave"], "texto": item.get("texto", "")})
                    continue
                filas.append(self._preparar_campo(item))
            self._grupos.append(
                {
                    "clave": grupo["clave"],
                    "titulo": grupo.get("titulo", ""),
                    "subtitulo": grupo.get("subtitulo", ""),
                    "items": filas,
                }
            )

    def _preparar_campo(self, item):
        clave = item["clave"]
        field = _field_para_campo(item)
        obligatorio = bool(item.get("obligatorio"))
        es_archivo = es_adjunto(item)
        field.required = False  # lo exige «Enviar a validación», con las condiciones aplicadas
        field.marca_requerido = obligatorio
        guardada = self.guardadas.get(clave)
        if es_firma(item):
            field.widget.firmante_guardado = texto_del_firmante(guardada)
        elif es_archivo:
            field.help_text = AYUDA_ARCHIVO
        elif clave in self.guardadas:
            self.initial[clave] = self.guardadas[clave]
        self.fields[clave] = field
        self.obligatorios[clave] = obligatorio
        self._campos.append((clave, item))
        return {
            "tipo": "campo",
            "clave": clave,
            "obligatorio": obligatorio,
            "es_archivo": es_archivo,
            "es_firma": es_firma(item),
            "es_checks": item.get("tipo") == "SELECTOR_MULTIPLE" and not _es_buscador(item),
            "archivo_guardado": _nombre_guardado(guardada) if es_archivo else None,
            "archivo_guardado_url": self.urls_archivos.get(clave) if es_archivo else None,
            "bound": self[clave],
        }

    # --- Lo que consume el template ---------------------------------------
    def grupos(self):
        return self._grupos

    @property
    def varios_grupos(self):
        """2 o más grupos: el modal de egreso los dibuja como secciones con índice (regla única; la leen los templates)."""
        return len(self._grupos) > 1

    def planos(self):
        """Los ítems con sus condiciones para el motor del navegador."""
        return planos_de(self.foto)

    # --- Validación con las condiciones aplicadas (RN-6) -------------------
    def _respuestas_de(self, cleaned):
        respuestas = {}
        for clave, item in self._campos:
            nuevo = cleaned.get(clave)
            if es_firma(item) and nuevo:
                # Una firma nueva lleva la fecha de hoy, aunque firme la misma persona que la guardada.
                valor = valor_de_firma(nuevo, clave=clave)
            else:
                valor = serializar_valor(nuevo)
            if valor is None and es_adjunto(item):
                # Sin archivo nuevo vale el que ya estaba: también para las condiciones.
                valor = self.guardadas.get(clave)
            if valor is not None:
                respuestas[clave] = valor
        return respuestas

    def clean(self):
        cleaned = super().clean()
        _visibles, ocultos, _efectivas = aplicar(self.foto, self._respuestas_de(cleaned))
        self._ocultos = ocultos
        for clave, _item in self._campos:
            if clave in ocultos:
                # Oculto: no se valida y lo que haya llegado se descarta (D11).
                cleaned[clave] = None
                self.errors.pop(clave, None)
        return cleaned

    # --- Salidas -----------------------------------------------------------
    def respuestas(self):
        """``{clave: valor}`` de lo visible y respondido. Fechas en ISO; un ARCHIVO
        guarda el nombre (el nuevo, o el que ya estaba si no se subió otro)."""
        respuestas = self._respuestas_de(self.cleaned_data)
        return {clave: valor for clave, valor in respuestas.items() if clave not in self._ocultos}

    def respuestas_sin_archivos(self):
        """Lo de :meth:`respuestas` sin los campos ARCHIVO: lo que se puede conservar entre un intento y
        el siguiente (el archivo se vuelve a elegir)."""
        return sin_archivos(self.foto, self.respuestas())

    def archivos(self):
        """``[(clave, archivo)]`` de los ARCHIVO y FIRMA visibles con un archivo nuevo."""
        subidos = []
        for clave, item in self._campos:
            if not es_adjunto(item) or clave in self._ocultos:
                continue
            archivo = self.cleaned_data.get(clave)
            if isinstance(archivo, dict):
                archivo = archivo.get("archivo")
            if archivo:
                subidos.append((clave, archivo))
        return subidos

    def faltantes(self):
        """Los obligatorios visibles sin responder, con lo que el form tiene hoy: lo
        enviado si volvió del POST, lo guardado si no. Para el panel lateral."""
        if self.is_bound and hasattr(self, "cleaned_data"):
            respuestas = self.respuestas()
        else:
            respuestas = self.guardadas
        return faltantes_de(self.foto, respuestas)

    def marcar_faltantes(self):
        """Pinta «Este dato es obligatorio.» en cada obligatorio visible sin responder
        (cuando «Enviar a validación» se rechazó por el formulario)."""
        for campo in self.faltantes():
            if campo["clave"] in self.fields and not self.has_error(campo["clave"]):
                self.add_error(campo["clave"], "Este dato es obligatorio.")

    def errores_completos(self):
        """Todos los errores de una pantalla que **exige** el formulario (egreso, ingreso, alta del edificio):
        los de tipo y, si el resto es válido, los obligatorios visibles sin responder, cada uno en su campo.
        ``{}`` si se puede guardar."""
        if self.is_valid() and self.faltantes():
            self.marcar_faltantes()
        return dict(self.errors)


def formulario_del_tipo_cambio(data, formulario):
    """``True`` si el formulario del tipo vigente no es el que el modal dibujó: se publicó, cambió o se dio de
    baja con el modal abierto. Los ocultos ``formulario_tipo_diseno`` y ``formulario_tipo_version`` (los lleva
    ``_formulario_tipo_contrato.html``) dicen cuál era; sin formulario vigente el POST no los trae."""
    diseno = str(data.get("formulario_tipo_diseno") or "")
    version = str(data.get("formulario_tipo_version") or "")
    if formulario is None:
        return bool(diseno)
    return diseno != str(formulario.diseno.pk) or version != str(formulario.diseno.version)


def _nombre_guardado(guardada):
    """El nombre del archivo ya cargado: el de un ARCHIVO es el valor; el de una FIRMA, su ``archivo``."""
    if isinstance(guardada, dict):
        return guardada.get("archivo") if es_firmante(guardada) else None
    return guardada


def sin_archivos(foto, valores):
    """``valores`` sin las claves de tipo ARCHIVO de la ``foto``: el único punto que las descarta. Un
    archivo **nunca** se conserva entre un intento y el siguiente (un nombre guardado valdría como «ya
    cargado» sin que haya ningún archivo): se vuelve a elegir."""
    archivos = {campo["clave"] for campo in campos_de(foto) if es_adjunto(campo)}
    return {clave: valor for clave, valor in (valores or {}).items() if clave not in archivos}


def formulario_del_diseno(
    diseno, data=None, files=None, precargadas=None, prefijo="formulario", foto=None, urls_archivos=None
):
    """El formulario de un ``diseno`` ya elegido, armado desde su foto. Es el único constructor: lo usan
    :func:`formulario_de_momento_para` (que descarta los archivos de lo precargado) y el alta del dispositivo
    (que los conserva, para mostrar «Ya cargado»).

    ``foto`` es la de :func:`foto_vigente` si quien llama ya la armó: armarla cuesta una consulta a los ítems
    y una serialización, y no se repite.

    ``urls_archivos`` es ``{clave: URL}`` de los archivos ya guardados: con ella «Ya cargado» abre el archivo."""
    if foto is None:
        foto = foto_vigente(diseno)
    formulario = RespuestasDisenoForm(
        data, files, foto=foto, guardadas=dict(precargadas or {}), urls_archivos=urls_archivos, prefix=prefijo
    )
    formulario.diseno = diseno
    return formulario


def formulario_de_momento_para(tipo_id, momento, data=None, files=None, guardadas=None, prefijo="formulario"):
    """El formulario vigente de ``tipo_id`` para un ``momento`` (ingreso, egreso), armado desde su foto, o
    ``None`` si el tipo no tiene ninguno o lo dio de baja.

    ``guardadas`` es un dict por clave con lo que se conserva entre un intento y el siguiente. Un archivo no
    se conserva (:func:`sin_archivos`): se vuelve a elegir.
    """
    diseno = formulario_vigente(tipo_id, momento)
    if diseno is None:
        return None
    foto = foto_vigente(diseno)
    return formulario_del_diseno(diseno, data, files, sin_archivos(foto, guardadas), prefijo, foto=foto)
