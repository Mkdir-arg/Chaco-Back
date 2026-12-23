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
import uuid
from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from core.validators import validar_firma
from programas.models import TipoCampo
from programas.services.condiciones import filas_de
from programas.services.filas import celdas, es_id_de_fila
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
from programas.services.foto_campos import MAXIMO_FILAS, es_repetible, etiqueta_de_fila, todos_los_campos
from programas.services.respuestas import aplicar, id_de_fila, planos_de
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


# ── Grupo repetible (#1495, épica #1491) ─────────────────────────────────────

#: Lo que el navegador reemplaza por el id de la fila nueva al clonar el prototipo.
MARCA_FILA_NUEVA = "__FILA__"

#: Un loop se carga en tabla si tiene hasta estas columnas y todas entran en un renglón.
#: Si se sube, agregar las columnas nuevas en `nodo-forms.css` (`data-loop-columnas` y `:nth-child`).
MAXIMO_COLUMNAS_TABLA = 5
TIPOS_DE_UN_RENGLON = (TipoCampo.STRING, TipoCampo.INT, TipoCampo.DATE, TipoCampo.SELECTOR)


def entra_en_tabla(items):
    """Si las filas de un loop se cargan en tabla: pocas preguntas, todas de un renglón y sin
    textos intercalados. Si no, cada fila es una tarjeta."""
    return 0 < len(items) <= MAXIMO_COLUMNAS_TABLA and all(
        item.get("tipo_item") == "campo" and item.get("tipo") in TIPOS_DE_UN_RENGLON for item in items
    )


class FilasRepetiblesMixin:
    """Los loops de un formulario armado desde una foto: lo comparten el paso 2 del link
    (``InscripcionPaso2Form``) y el de un tipo de dispositivo (``RespuestasDisenoForm``).

    Cada celda (fila × campo) es un field nombrado ``<clave>__<_fila>``. Las filas que
    vienen en el POST las dice el oculto ``<clave del loop>__filas`` (los ``_fila``
    separados por coma, en orden), así el navegador agrega y quita filas sin que el
    servidor tenga que adivinar cuántas hay. Sin POST salen las guardadas o, si no hay,
    una fila vacía. El prototipo (``MARCA_FILA_NUEVA``) se dibuja aparte, para clonar.

    Lo que cada formulario define: ``_campo_de_celda(item, nombre, guardada, prototipo)``,
    que arma el field (y, si no es prototipo, lo registra en ``self.fields``) y devuelve el
    dict que dibuja el template, como ``_preparar_campo``.
    """

    #: La fecha con la que se evalúan las condiciones. ``None`` es hoy.
    hoy = None

    def _se_edita(self, item):
        """Si el ítem se ofrece para cargar. ``RespuestasCasoForm`` deja afuera a algunos."""
        return True

    def _iniciar_loops(self):
        self._celdas = []  # [(clave_loop, _fila, item, nombre)]
        self._ids_por_loop = {}
        self._problemas_de_filas = []

    def nombre_de_celda(self, clave, fila):
        return f"{clave}__{fila}"

    def _ids_de_filas(self, clave_loop, guardadas):
        """Los ``_fila`` del loop, en orden: los del POST, o los guardados, o uno nuevo."""
        if self.is_bound:
            crudo = str(self.data.get(self.add_prefix(f"{clave_loop}__filas"), "") or "")
            # Se corta apenas se pasa el tope: el POST del link público no tiene login y
            # puede traer decenas de miles de ids.
            partes = crudo.split(",", MAXIMO_FILAS * 2 + 1)
            validos, vistos, mal_armada = [], set(), False
            for parte in partes:
                fila = parte.strip()
                if not fila:
                    continue
                if len(fila) > 36 or not es_id_de_fila(fila) or fila in vistos:
                    mal_armada = True
                    continue
                vistos.add(fila)
                validos.append(fila)
                if len(validos) > MAXIMO_FILAS:
                    self._problemas_de_filas.append(f"Se pueden cargar hasta {MAXIMO_FILAS} filas por grupo.")
                    break
            if mal_armada:
                self._problemas_de_filas.append("Una fila del formulario llegó mal armada: recargá la página.")
            return validos[:MAXIMO_FILAS]
        ids = [str(fila.get("_fila")) for fila in filas_de(guardadas) if es_id_de_fila(fila.get("_fila"))]
        return ids or [str(uuid.uuid4())]

    def _preparar_loop(self, grupo, guardadas):
        """El dict que dibuja ``components/_filas_repetibles.html`` para un loop."""
        clave = grupo["clave"]
        items = [item for item in grupo.get("items") or [] if self._se_edita(item)]
        por_id = {str(fila.get("_fila")): fila for fila in filas_de(guardadas)}
        ids = self._ids_de_filas(clave, guardadas)
        self._ids_por_loop[clave] = ids
        campos = [item for item in items if item.get("tipo_item") == "campo"]

        def celdas_de(fila, prototipo=False):
            salida = []
            for item in items:
                if item.get("tipo_item") != "campo":
                    salida.append({"tipo": "texto", "clave": item["clave"], "texto": item.get("texto", "")})
                    continue
                nombre = self.nombre_de_celda(item["clave"], fila)
                guardada = None if prototipo else (por_id.get(fila) or {}).get(item["clave"])
                if not prototipo:
                    self._celdas.append((clave, fila, item, nombre))
                salida.append(self._campo_de_celda(item, nombre, guardada, prototipo))
            return salida

        filas = [
            {"id": fila, "numero": numero, "etiqueta": etiqueta_de_fila(grupo, numero), "items": celdas_de(fila)}
            for numero, fila in enumerate(ids, start=1)
        ]
        return {
            "tipo": "loop",
            "clave": clave,
            "titulo": grupo.get("titulo", ""),
            "subtitulo": grupo.get("subtitulo", ""),
            "repetible": grupo.get("repetible") or {},
            "etiqueta_prototipo": etiqueta_de_fila(grupo, MARCA_FILA_NUEVA),
            "nombre_filas": self.add_prefix(f"{clave}__filas"),
            "ids": ",".join(ids),
            "maximo": MAXIMO_FILAS,
            "marca": MARCA_FILA_NUEVA,
            "filas": filas,
            "prototipo": celdas_de(MARCA_FILA_NUEVA, prototipo=True),
            "campos": campos,
            "en_tabla": entra_en_tabla(items),
        }

    def _filas_de(self, cleaned, serializar, guardadas=None):
        """``{clave_loop: [fila]}`` con lo respondido en cada celda, antes de las condiciones."""
        loops = {}
        guardadas = guardadas or {}
        for clave_loop, ids in self._ids_por_loop.items():
            previas = {str(fila.get("_fila")): fila for fila in filas_de(guardadas.get(clave_loop))}
            loops[clave_loop] = [{"_fila": fila} for fila in ids]
            indice = {fila: n for n, fila in enumerate(ids)}
            for clave, fila, item, nombre in self._celdas:
                if clave != clave_loop:
                    continue
                valor = serializar(item, cleaned.get(nombre))
                if valor is None and es_adjunto(item):
                    # Sin archivo nuevo vale el que ya estaba en esa fila.
                    valor = (previas.get(fila) or {}).get(item["clave"])
                if valor is not None:
                    loops[clave_loop][indice[fila]][item["clave"]] = valor
        return loops

    def _limpiar_celdas(self, cleaned, ocultos, efectivas, exigir_obligatorios):
        """Las celdas ocultas por sus condiciones (o por su loop) no se validan y se
        descartan; con ``exigir_obligatorios``, una visible obligatoria y vacía es error."""
        visibles = {
            (celda.grupo["clave"], celda.fila, celda.campo["clave"])
            for celda in celdas(self.foto, efectivas, self.hoy)
            if celda.visible
        }
        # Una fila sin ninguna respuesta se descarta al guardar: tampoco se le exige nada.
        con_datos = {
            (clave_loop, str(fila.get("_fila")))
            for clave_loop in {celda[0] for celda in self._celdas}
            for fila in self._sin_filas_vacias(efectivas.get(clave_loop) or [])
        }
        for clave_loop, fila, item, nombre in self._celdas:
            if clave_loop in ocultos or (clave_loop, fila, item["clave"]) not in visibles:
                cleaned[nombre] = None
                self.errors.pop(nombre, None)
                continue
            if (
                exigir_obligatorios
                and (clave_loop, fila) in con_datos
                and item.get("obligatorio")
                and cleaned.get(nombre) in (None, "", [])
            ):
                if nombre not in self.errors:
                    self.add_error(nombre, "Este dato es obligatorio.")
        for problema in self._problemas_de_filas:
            self.add_error(None, problema)

    @staticmethod
    def _sin_filas_vacias(filas):
        """Una fila sin ninguna respuesta no se guarda (casos límite del análisis #1492)."""
        return [fila for fila in filas if any(clave != "_fila" for clave in fila)]

    def _archivos_de_celdas(self, ocultos, efectivas):
        """``[(clave, item, archivo, _fila)]`` de los ARCHIVO visibles de los loops con archivo nuevo."""
        visibles = {
            (celda.grupo["clave"], celda.fila, celda.campo["clave"])
            for celda in celdas(self.foto, efectivas, self.hoy)
            if celda.visible
        }
        subidos = []
        for clave_loop, fila, item, nombre in self._celdas:
            if not es_adjunto(item) or clave_loop in ocultos or (clave_loop, fila, item["clave"]) not in visibles:
                continue
            archivo = self.cleaned_data.get(nombre)
            if isinstance(archivo, dict):
                archivo = archivo.get("archivo")
            if archivo:
                subidos.append((item["clave"], item, archivo, fila))
        return subidos


class RespuestasDisenoForm(FilasRepetiblesMixin, forms.Form):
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
        self._efectivas = {}
        self._iniciar_loops()
        for grupo in foto.get("items") or []:
            if es_repetible(grupo):
                self._grupos.append(self._preparar_loop(grupo, self.guardadas.get(grupo["clave"])))
                continue
            filas = []
            for item in grupo.get("items") or []:
                if not self._se_edita(item):
                    continue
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
        self._campos.append((clave, item))
        return self._campo_de_celda(item, clave, self.guardadas.get(clave), False, en_loop=False)

    def _field_de(self, item, nombre, guardada):
        return _field_para_campo(item)

    def _campo_de_celda(self, item, nombre, guardada, prototipo, en_loop=True):
        """El field de ``item`` con el nombre ``nombre`` (la clave, o la celda de un loop)."""
        clave = nombre
        field = self._field_de(item, nombre, guardada)
        obligatorio = bool(item.get("obligatorio"))
        es_archivo = es_adjunto(item)
        field.required = False  # lo exige «Enviar a validación», con las condiciones aplicadas
        field.marca_requerido = obligatorio
        if es_firma(item):
            field.widget.firmante_guardado = texto_del_firmante(guardada)
        elif es_archivo:
            field.help_text = AYUDA_ARCHIVO
        elif guardada is not None:
            self.initial[clave] = guardada
        if prototipo:
            return {
                "tipo": "campo",
                "clave": item["clave"],
                "obligatorio": obligatorio,
                "es_archivo": es_archivo,
                "es_firma": False,
                "es_checks": item.get("tipo") == "SELECTOR_MULTIPLE" and not _es_buscador(item),
                "archivo_guardado": None,
                "archivo_guardado_url": None,
                "bound": forms.BoundField(self, field, nombre),
            }
        self.fields[clave] = field
        self.obligatorios[clave] = obligatorio
        if en_loop:
            # La URL del archivo ya guardado de una celda viene por «<clave>__<fila>» (#1497).
            return {
                "tipo": "campo",
                "clave": item["clave"],
                "obligatorio": obligatorio,
                "es_archivo": es_archivo,
                "es_firma": False,
                "es_checks": item.get("tipo") == "SELECTOR_MULTIPLE" and not _es_buscador(item),
                "archivo_guardado": _nombre_guardado(guardada) if es_archivo else None,
                "archivo_guardado_url": self._url_de_celda(item, nombre) if es_archivo else None,
                "bound": self[clave],
            }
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

    def _url_de_celda(self, item, nombre):
        """La URL del archivo ya guardado de la celda ``nombre`` (``<clave>__<fila>``).
        Las URL llegan con el ``_fila`` canónico; acá se normaliza el de la celda."""
        id_fila = nombre[len(item["clave"]) + 2 :]
        return self.urls_archivos.get(f"{item['clave']}__{id_de_fila(id_fila)}")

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
        respuestas.update(self._filas_de(cleaned, lambda _item, nuevo: serializar_valor(nuevo), self.guardadas))
        return respuestas

    def clean(self):
        cleaned = super().clean()
        _visibles, ocultos, efectivas = aplicar(self.foto, self._respuestas_de(cleaned), self.hoy)
        self._ocultos = ocultos
        self._efectivas = efectivas
        for clave, _item in self._campos:
            if clave in ocultos:
                # Oculto: no se valida y lo que haya llegado se descarta (D11).
                cleaned[clave] = None
                self.errors.pop(clave, None)
        # Las celdas de los loops: lo oculto en cada fila se descarta; los obligatorios los
        # exige «Enviar a validación» (`marcar_faltantes`), igual que un campo suelto.
        self._limpiar_celdas(cleaned, ocultos, efectivas, exigir_obligatorios=False)
        return cleaned

    # --- Salidas -----------------------------------------------------------
    def respuestas(self):
        """``{clave: valor}`` de lo visible y respondido. Fechas en ISO; un ARCHIVO
        guarda el nombre (el nuevo, o el que ya estaba si no se subió otro)."""
        respuestas = self._respuestas_de(self.cleaned_data)
        salida = {clave: valor for clave, valor in respuestas.items() if clave not in self._ocultos}
        for clave_loop in self._ids_por_loop:
            # De un loop visible se guardan sus filas efectivas: sin lo oculto en cada fila.
            if clave_loop in salida:
                salida[clave_loop] = self._sin_filas_vacias(_efectivas(self.foto, respuestas, clave_loop, self.hoy))
        return salida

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
        # Los de un loop llevan su fila: ``(clave, archivo, _fila)``.
        subidos.extend(
            (clave, archivo, fila)
            for clave, _item, archivo, fila in self._archivos_de_celdas(self._ocultos, self._efectivas)
        )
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
            nombre = self.nombre_de_celda(campo["clave"], campo["fila"]) if campo.get("loop") else campo["clave"]
            if nombre in self.fields and not self.has_error(nombre):
                self.add_error(nombre, "Este dato es obligatorio.")

    def errores_completos(self):
        """Todos los errores de una pantalla que **exige** el formulario (egreso, ingreso, alta del edificio):
        los de tipo y, si el resto es válido, los obligatorios visibles sin responder, cada uno en su campo.
        ``{}`` si se puede guardar."""
        if self.is_valid() and self.faltantes():
            self.marcar_faltantes()
        return dict(self.errors)


def _efectivas(foto, respuestas, clave_loop, hoy=None):
    """Las filas efectivas de un loop según el motor (sin lo oculto en cada fila)."""
    _, _, efectivas = aplicar(foto, respuestas, hoy)
    return efectivas.get(clave_loop, [])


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
    archivos = {campo["clave"] for campo in todos_los_campos(foto) if es_adjunto(campo)}
    salida = {}
    for clave, valor in (valores or {}).items():
        if clave in archivos:
            continue
        if isinstance(valor, list) and valor and all(isinstance(fila, dict) for fila in valor):
            # Un loop: cada fila sin sus archivos.
            valor = [{k: v for k, v in fila.items() if k not in archivos} for fila in valor]
        salida[clave] = valor
    return salida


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
