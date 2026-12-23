"""Formularios del backoffice de Programas."""

import unicodedata
from datetime import datetime, time

from django import forms
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.functional import cached_property

from core.coordenadas import VALIDADORES_LATITUD, VALIDADORES_LONGITUD, exigir_par
from core.dni import normalizar_dni, validar_dni_ingresado
from core.edad import es_menor
from core.models import Localidad, Municipio, Subsecretaria
from core.selectors.geografia import localidades_operativas, municipios_operativos
from core.widgets import ChipsSelectMultiple, SwitchInput
from programas.models import (
    AsignacionCoordinador,
    CanalFormulario,
    Convocatoria,
    Dispositivo,
    Formulario,
    GrupoRequisito,
    HorarioDispositivo,
    MomentoFormulario,
    Plaza,
    PreguntaGlobal,
    PresentacionCampo,
    ProgramaSiis,
    Relevamiento,
    RequisitoNativo,
    Segmento,
    Subsegmento,
    TipoCampo,
    TipoDispositivo,
)
from programas.services.dispositivos import normalizar_codigo_institucional
from programas.services.siis import (
    SiisCatalogError,
    catalogo,
    catalogo_geografico,
    funciones_programa,
    listar_programas,
)
from programas.services.siis_envio import provincia_de
from programas.validacion_contacto import (
    AYUDA_DOCUMENTO_RESPONSABLE,
    normalizar_documento_responsable,
    normalizar_telefono,
    validar_nombre_responsable,
)
from users.presentation import etiqueta_usuario

# Clase reutilizable del design system para inputs/selects/textareas.
# Definida en static/custom/css/nodo-forms.css (alto 42px, foco de marca con ring).
INPUT_CLASS = "nodo-field"
CHECKBOX_CLASS = "h-4 w-4 rounded border-base text-fg-brand focus:ring-brand"


def _catalogo_choices(items, empty_label):
    def clave_alfabetica(item):
        nombre = str(item.get("nombre") or "")
        return unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode().casefold()

    items_ordenados = sorted(items, key=clave_alfabetica)
    return [("", empty_label)] + [(str(item["id"]), item["nombre"]) for item in items_ordenados]


def _cargar_catalogo(loader):
    try:
        return loader(), ""
    except SiisCatalogError as exc:
        return [], str(exc)
    except Exception:
        return [], "No se pudo cargar el catálogo de SIIS. Verificá la conexión e intentá nuevamente."


def _congelar_programa_siis(instance, programa):
    """Guarda en el ``ProgramaSiis`` la foto del catálogo al momento de vincularlo.

    Es la referencia contra la que después se compara el estado que informa
    SIIS, y lo que muestra el detalle informativo. El nombre se toma tal cual
    del catálogo.
    """
    ahora = timezone.now()
    instance.nombre = programa.get("nombre") or instance.nombre
    instance.siis_programa_datos = programa
    instance.siis_programa_estado = programa.get("estado") or ProgramaSiis.EstadoSiis.ACTIVO
    instance.siis_vinculado_en = ahora
    instance.siis_verificado_en = ahora


def _text_widget(rows=3):
    return forms.Textarea(attrs={"class": INPUT_CLASS, "rows": rows})


def _id_siis_widget(placeholder):
    """Input numérico de un identificador de SIIS: entero positivo, opcional."""
    return forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 1, "placeholder": placeholder})


class ProgramaSiisCreateForm(forms.ModelForm):
    """Alta de programa. Si valida con SIIS el programa se elige del catálogo y no
    se inventa nada: el nombre y el detalle se congelan tal cual los informa el
    servicio. Si no valida, se escribe el nombre a mano y no se copia nada de SIIS
    (``siis_programa_id`` queda vacío).

    La jurisdicción y la función son opcionales acá (Cambio 82): quien ya las
    sabe las deja cargadas de entrada y se ahorra volver al detalle. Vacías,
    salen de la foto del catálogo.
    """

    valida_siis = forms.BooleanField(label="Valida con SIIS", required=False, initial=True, widget=SwitchInput())
    nombre = forms.CharField(
        label="Nombre", required=False, max_length=200, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    siis_programa_id = forms.ChoiceField(
        label="Programa SIIS", required=False, choices=(), widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    field_order = ["valida_siis", "nombre", "siis_programa_id", "siis_jurid", "siis_funcion_id"]

    class Meta:
        model = ProgramaSiis
        fields = ["nombre", "siis_programa_id", "siis_jurid", "siis_funcion_id"]
        widgets = {
            "siis_jurid": _id_siis_widget("La que informe SIIS"),
            "siis_funcion_id": _id_siis_widget("Opcional"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        programas, error = _cargar_catalogo(listar_programas)
        self._programas_siis = {programa["id"]: programa for programa in programas}
        self.fields["siis_programa_id"].choices = _catalogo_choices(programas, "Seleccioná un programa…")
        if error:
            self.fields["siis_programa_id"].help_text = error
        self.fields["siis_jurid"].required = False
        self.fields["siis_funcion_id"].required = False

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("valida_siis"):
            valor = cleaned.get("siis_programa_id")
            if not valor:
                if "siis_programa_id" not in self.errors:
                    self.add_error("siis_programa_id", "Elegí el programa del catálogo de SIIS.")
            elif ProgramaSiis.objects.filter(siis_programa_id=int(valor)).exists():
                self.add_error("siis_programa_id", "Ese programa SIIS ya está vinculado.")
            elif ProgramaSiis.todos.filter(siis_programa_id=int(valor)).exists():
                # La columna es UNIQUE y la fila eliminada sigue en la base.
                self.add_error("siis_programa_id", "Ese programa SIIS está vinculado a un programa eliminado.")
            else:
                cleaned["siis_programa_id"] = int(valor)
            # El nombre sale del catálogo: lo que se haya escrito se ignora.
            cleaned["nombre"] = ""
        else:
            nombre = (cleaned.get("nombre") or "").strip()
            if not nombre:
                self.add_error("nombre", "Escribí el nombre del programa.")
            elif ProgramaSiis.objects.filter(nombre__iexact=nombre).exists():
                self.add_error("nombre", "Ya existe un programa con ese nombre.")
            cleaned["nombre"] = nombre
            # Sin SIIS no se guarda nada de SIIS, aunque el POST lo traiga.
            cleaned["siis_programa_id"] = None
            cleaned["siis_jurid"] = None
            cleaned["siis_funcion_id"] = None
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        if not self.cleaned_data.get("valida_siis"):
            instance.siis_programa_id = None
            instance.siis_jurid = None
            instance.siis_funcion_id = None
            instance.siis_programa_datos = {}
            instance.siis_programa_estado = ""
            instance.siis_vinculado_en = None
            instance.siis_verificado_en = None
            if commit:
                instance.save()
            return instance
        programa = self._programas_siis.get(instance.siis_programa_id)
        if programa:
            _congelar_programa_siis(instance, programa)
        # Si lo cargado a mano coincide con lo que trajo la API, no es un
        # override: se guarda vacío para que no aparezca marcado como pisado.
        if instance.siis_jurid and instance.siis_jurid == instance.siis_jurid_api:
            instance.siis_jurid = None
        if commit:
            instance.save()
        return instance


class ProgramaSiisIdentificadoresForm(forms.ModelForm):
    """Los tres identificadores que viajan al dar de alta un beneficiario.

    Cambio 82: se escriben a mano. El catálogo de funciones viene vacío cuando
    SIIS no reconoce el programa, y ahí el select dejaba a la convocatoria sin
    ninguna salida. El plan (``id_plan_soc``) se guarda como *override* del id
    que trajo la API —``siis_programa_id`` no se toca, porque es la clave con la
    que se sincroniza el estado contra el catálogo— y la pantalla avisa cuando
    difiere.
    """

    class Meta:
        model = ProgramaSiis
        fields = ["siis_id_plan_soc", "siis_jurid", "siis_funcion_id"]
        widgets = {
            "siis_id_plan_soc": _id_siis_widget("El del catálogo"),
            "siis_jurid": _id_siis_widget("La que informe SIIS"),
            "siis_funcion_id": _id_siis_widget("Sin configurar"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre in self.fields:
            self.fields[nombre].required = False
        # Los campos muestran el valor efectivo, no el override: el usuario ve
        # lo que hoy se está mandando y lo edita desde ahí.
        if not self.instance.siis_id_plan_soc:
            self.fields["siis_id_plan_soc"].initial = self.instance.siis_programa_id
        if not self.instance.siis_jurid:
            self.fields["siis_jurid"].initial = self.instance.siis_jurid_api

    def clean_siis_id_plan_soc(self):
        """Igual al id de la API no es un override: se guarda vacío."""
        valor = self.cleaned_data.get("siis_id_plan_soc")
        return None if valor == self.instance.siis_programa_id else valor

    def clean_siis_jurid(self):
        valor = self.cleaned_data.get("siis_jurid")
        return None if valor and valor == self.instance.siis_jurid_api else valor

    def save(self, commit=True):
        instance = super().save(commit=False)
        # El nombre de la función es informativo y solo lo sabe el catálogo. Si
        # el id cambió, se vuelve a buscar; con el catálogo caído o sin esa
        # función, se limpia antes que mostrar el nombre de otra.
        if "siis_funcion_id" in self.changed_data:
            funciones, _ = _cargar_catalogo(lambda: funciones_programa(instance.siis_id_plan_soc_efectivo))
            catalogo = {funcion["id"]: funcion for funcion in funciones}
            instance.siis_funcion_nombre = (catalogo.get(instance.siis_funcion_id) or {}).get("nombre", "")
        if commit:
            instance.save(
                update_fields=[
                    "siis_id_plan_soc",
                    "siis_jurid",
                    "siis_funcion_id",
                    "siis_funcion_nombre",
                    "modificado",
                ]
            )
        return instance


class DatosSiisForm(forms.Form):
    """Correcciones del coordinador para el alta del beneficiario en SIIS.

    Todos los campos son opcionales: solo lo completado pisa lo que salió del
    relevamiento (``Formulario.datos_siis``). Las validaciones espejan las del
    manual (barrio de 4 caracteres como mínimo, altura entera, dpto de 2).

    ``actuales`` son las correcciones ya guardadas del caso, y hacen falta para
    dos cosas que sin ellas no se pueden (SIIS-17): ofrecer **quitar** una
    corrección —lo vacío se descarta, así que sin esto una corrección cargada mal
    solo se podía tapar con otra— y validar la localidad contra la provincia
    guardada cuando el POST no la trae, que es lo que pasa siempre que se corrige
    solo la localidad.
    """

    #: Centinela de «quitar»: el campo elegido se borra de ``datos_siis``.
    QUITAR = "quitar"

    CAMPOS_TEXTO = ("barrio_actual", "calle_actual", "dpto_actual")
    CAMPOS = (
        "prov_actual",
        "loc_actual",
        "barrio_actual",
        "calle_actual",
        "nro_actual",
        "piso_actual",
        "dpto_actual",
        "est_civil",
        "prov_nacim",
        "loc_nacim",
        "id_plan_soc",
        "jurid",
        "id_fun_x_plan",
    )

    prov_actual = forms.ChoiceField(
        label="Provincia del domicilio", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    loc_actual = forms.IntegerField(
        label="Localidad del domicilio", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    barrio_actual = forms.CharField(
        label="Barrio", required=False, max_length=50, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    calle_actual = forms.CharField(
        label="Calle", required=False, max_length=50, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    nro_actual = forms.IntegerField(
        label="Altura / número",
        required=False,
        min_value=0,
        widget=forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0}),
    )
    piso_actual = forms.IntegerField(
        label="Piso", required=False, min_value=0, widget=forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0})
    )
    dpto_actual = forms.CharField(
        label="Departamento",
        required=False,
        max_length=2,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "maxlength": 2}),
    )
    est_civil = forms.ChoiceField(
        label="Estado civil", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    prov_nacim = forms.ChoiceField(
        label="Provincia de nacimiento", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    loc_nacim = forms.IntegerField(
        label="Localidad de nacimiento", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    # Los tres ids de la integración. Salen del programa vinculado; acá se
    # corrigen cuando ese vínculo no los informa y el caso no puede esperar.
    id_plan_soc = forms.ChoiceField(
        label="Programa social (SIIS)", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    jurid = forms.ChoiceField(
        label="Jurisdicción (SIIS)", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    id_fun_x_plan = forms.IntegerField(
        label="Función por programa (SIIS)", required=False, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    quitar = forms.MultipleChoiceField(
        label="Quitar corrección",
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="El campo vuelve a lo que salió del relevamiento.",
    )

    def __init__(self, *args, actuales=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.actuales = actuales if isinstance(actuales, dict) else {}
        provincias, error_prov = _cargar_catalogo(lambda: catalogo_geografico("provincias"))
        estados, error_est = _cargar_catalogo(lambda: catalogo("estados-civiles"))
        jurisdicciones, error_jur = _cargar_catalogo(lambda: catalogo("jurisdicciones"))
        programas_siis, error_prog = _cargar_catalogo(listar_programas)
        self.error_catalogo = error_prov or error_est or error_jur or error_prog
        self.fields["jurid"].choices = _catalogo_choices(jurisdicciones, "Sin cambios")
        self.fields["id_plan_soc"].choices = _catalogo_choices(programas_siis, "Sin cambios")
        opciones_prov = _catalogo_choices(provincias, "Sin cambios")
        self.fields["prov_actual"].choices = opciones_prov
        self.fields["prov_nacim"].choices = opciones_prov
        self.fields["est_civil"].choices = _catalogo_choices(estados, "Sin cambios")
        # Los selects de localidad se llenan en el navegador según la provincia
        # (``becas:siis_localidades``); el valor inicial se conserva en ``data-actual``.
        # ``id_fun_x_plan`` depende del programa elegido: el navegador lo llena
        # contra ``becas:siis_funciones``, igual que las localidades.
        for campo in ("loc_actual", "loc_nacim", "id_fun_x_plan"):
            actual = (self.initial or {}).get(campo)
            if actual not in (None, ""):
                self.fields[campo].widget.attrs["data-actual"] = str(actual)
        # Solo se puede quitar lo que está puesto. Sin correcciones guardadas el
        # campo no existe, y así el modal no muestra un bloque vacío.
        quitables = [(campo, self.fields[campo].label) for campo in self.CAMPOS if campo in self.actuales]
        if quitables:
            self.fields["quitar"].choices = quitables
        else:
            del self.fields["quitar"]

    def _a_quitar(self):
        return set(self.cleaned_data.get("quitar") or ())

    def _provincia_de_referencia(self, campo_provincia):
        """La provincia contra la que cruzar la localidad.

        La del POST si vino; si no, la **ya guardada**, que es el caso normal:
        el modal manda solo lo que se tocó, así que corregir únicamente la
        localidad dejaba la validación cruzada sin provincia y no corría. Si se
        está quitando la corrección de provincia no hay contra qué cruzar: la
        que va a valer sale del relevamiento y este form no la conoce.
        """
        if campo_provincia in self._a_quitar():
            return None
        return self.cleaned_data.get(campo_provincia) or self.actuales.get(campo_provincia)

    def _validar_localidad(self, campo, campo_provincia):
        loc = self.cleaned_data.get(campo)
        if loc is None or campo in self._a_quitar():
            return
        prov = self._provincia_de_referencia(campo_provincia)
        localidades, error = _cargar_catalogo(lambda: catalogo_geografico("localidades"))
        if error:
            self.add_error(campo, error)
            return
        candidatas = [i for i in localidades if i["id"] == loc]
        if not candidatas:
            self.add_error(campo, "La localidad no está en el catálogo de SIIS.")
            return
        # El ID se numera dentro de cada provincia: no alcanza con el primer
        # ítem que tenga ese número (p. ej. 1/1 Resistencia y 21/1 La Plata).
        if prov and not any(provincia_de(i) in (None, int(prov)) for i in candidatas):
            self.add_error(campo, "La localidad no pertenece a la provincia elegida.")
        elif not prov and len(candidatas) > 1:
            self.add_error(campo_provincia, "Elegí la provincia para identificar la localidad.")

    def clean_barrio_actual(self):
        barrio = " ".join((self.cleaned_data.get("barrio_actual") or "").split())
        if barrio and len(barrio) < 4:
            raise forms.ValidationError("El barrio debe tener al menos 4 caracteres.")
        return barrio

    def clean_dpto_actual(self):
        return (self.cleaned_data.get("dpto_actual") or "").strip().upper()

    def clean(self):
        cleaned = super().clean()
        quitar = self._a_quitar()
        for campo in sorted(quitar):
            if cleaned.get(campo) not in (None, ""):
                self.add_error(
                    "quitar",
                    f"«{self.fields[campo].label}» no puede quitarse y completarse en el mismo guardado: "
                    "elegí una de las dos cosas.",
                )
        self._validar_localidad("loc_actual", "prov_actual")
        self._validar_localidad("loc_nacim", "prov_nacim")
        return cleaned

    def como_datos_siis(self):
        """Solo lo completado, con los tipos que espera la API (enteros para ids y números)."""
        datos = {}
        for campo in self.CAMPOS:
            valor = self.cleaned_data.get(campo)
            if valor in (None, ""):
                continue
            datos[campo] = valor if campo in self.CAMPOS_TEXTO else int(valor)
        return datos

    def campos_a_quitar(self):
        """Las claves que hay que **sacar** de ``datos_siis`` (SIIS-17)."""
        return self._a_quitar()


class SegmentoForm(forms.ModelForm):
    """Edición de segmento. El programa no se cambia desde acá: mover un
    segmento de programa alteraría los requisitos heredados y la vigencia."""

    class Meta:
        model = Segmento
        fields = [
            "nombre",
            "descripcion",
            "cupo_maximo",
            "requiere_gps",
            "activo",
            # Cambio 82: jurisdicción y función del alta en SIIS, a mano. El
            # identificador del plan sale del programa vinculado.
            "siis_jurid",
            "siis_id_fun_x_plan",
        ]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "descripcion": _text_widget(),
            "cupo_maximo": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0}),
            "requiere_gps": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
            "activo": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
            "siis_jurid": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 1, "placeholder": "Del programa"}),
            "siis_id_fun_x_plan": forms.NumberInput(
                attrs={"class": INPUT_CLASS, "min": 1, "placeholder": "Del programa"}
            ),
        }

    def _sin_siis(self):
        programa = self.instance.programa if self.instance.programa_id else None
        return programa is not None and not programa.valida_siis

    def clean_siis_jurid(self):
        # En un programa que no valida con SIIS estos identificadores no existen.
        return None if self._sin_siis() else self.cleaned_data.get("siis_jurid")

    def clean_siis_id_fun_x_plan(self):
        return None if self._sin_siis() else self.cleaned_data.get("siis_id_fun_x_plan")

    def clean_nombre(self):
        nombre = self.cleaned_data["nombre"]
        if self.instance.pk and self.instance.programa_id:
            duplicado = Segmento.objects.filter(programa_id=self.instance.programa_id, nombre=nombre).exclude(
                pk=self.instance.pk
            )
            if duplicado.exists():
                raise forms.ValidationError("Ya existe un segmento con ese nombre en este programa.")
        return nombre


class SegmentoCreateForm(forms.ModelForm):
    """Alta de segmento — modal "Nuevo segmento" del kit.

    El segmento nace dentro de un programa (vínculo SIIS ya resuelto a ese
    nivel) y el nombre lo pone el operador. Suma ``coordinador`` (se persiste
    como ``AsignacionCoordinador`` en la vista) y deja fuera GPS/activo.
    """

    coordinador = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="Coordinador asignado",
        empty_label="Seleccioná…",
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )

    class Meta:
        model = Segmento
        fields = ["programa", "nombre", "descripcion", "cupo_maximo"]
        widgets = {
            "programa": forms.Select(attrs={"class": INPUT_CLASS}),
            "nombre": forms.TextInput(
                attrs={
                    "class": INPUT_CLASS,
                    "placeholder": "Ej: Producción Territorial / Fuego y Barro",
                }
            ),
            "descripcion": forms.Textarea(
                attrs={
                    "class": INPUT_CLASS,
                    "rows": 2,
                    "placeholder": "Población objetivo del segmento",
                }
            ),
            "cupo_maximo": forms.NumberInput(
                attrs={
                    "class": INPUT_CLASS,
                    "min": 0,
                    "placeholder": "Ej: 500",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["descripcion"].required = True
        self.fields["programa"].required = True
        self.fields["programa"].queryset = ProgramaSiis.objects.order_by("nombre")
        self.fields["programa"].empty_label = "Seleccioná un programa…"
        from programas.services.autorizacion import usuarios_coordinadores_becas

        self.fields["coordinador"].queryset = usuarios_coordinadores_becas().select_related("profile")
        self.fields["coordinador"].label_from_instance = etiqueta_usuario

    def clean(self):
        cleaned = super().clean()
        programa, nombre = cleaned.get("programa"), cleaned.get("nombre")
        if programa and nombre and Segmento.objects.filter(programa=programa, nombre=nombre).exists():
            self.add_error("nombre", "Ya existe un segmento con ese nombre en este programa.")
        return cleaned


class SubsegmentoForm(forms.ModelForm):
    """El segmento se fija desde la vista (no es un campo editable)."""

    class Meta:
        model = Subsegmento
        fields = ["nombre", "descripcion", "cupo_maximo", "referente"]
        widgets = {
            "nombre": forms.TextInput(
                attrs={
                    "class": INPUT_CLASS,
                    "placeholder": "Ej: Ladrillo",
                }
            ),
            "descripcion": forms.Textarea(
                attrs={
                    "class": INPUT_CLASS,
                    "rows": 2,
                    "placeholder": "Opcional",
                }
            ),
            "cupo_maximo": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0}),
            "referente": forms.Select(attrs={"class": INPUT_CLASS}),
        }

    def __init__(self, *args, segmento=None, **kwargs):
        super().__init__(*args, **kwargs)
        # El subsegmento es local: su nombre lo escribe el operador. Antes se
        # copiaba del catálogo de segmentos de SIIS, que ECOM dejó de exponer.
        self.fields["descripcion"].required = False
        if segmento is not None:
            self.instance.segmento = segmento
        # Un solo referente por subsegmento: elegir otro reemplaza al anterior.
        from programas.services.autorizacion import usuarios_coordinadores_regionales_becas

        self.fields["referente"].required = False
        self.fields["referente"].empty_label = "Sin referente asignado"
        self.fields["referente"].queryset = usuarios_coordinadores_regionales_becas().select_related("profile")
        self.fields["referente"].label_from_instance = etiqueta_usuario

    def clean_nombre(self):
        nombre = (self.cleaned_data.get("nombre") or "").strip()
        duplicado = Subsegmento.objects.filter(segmento_id=self.instance.segmento_id, nombre__iexact=nombre)
        if self.instance.pk:
            duplicado = duplicado.exclude(pk=self.instance.pk)
        if duplicado.exists():
            raise forms.ValidationError("Ya existe un subsegmento con ese nombre en este segmento.")
        return nombre


class _OpcionesMixin(forms.ModelForm):
    """Maneja ``opciones`` (JSON) vía un textarea (una opción por línea), válido
    solo para los tipos SELECTOR / SELECTOR_MULTIPLE."""

    opciones_texto = forms.CharField(
        required=False,
        label="Opciones (una por línea)",
        help_text="Solo para Selector / Selector múltiple.",
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 4}),
    )
    tipo_field_name = "tipo"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.opciones:
            self.fields["opciones_texto"].initial = "\n".join(self.instance.opciones)

    def clean(self):
        cleaned = super().clean()
        tipo = cleaned.get(self.tipo_field_name)
        texto = (cleaned.get("opciones_texto") or "").strip()
        # Cambio 418: con fuente de catálogo las opciones no se cargan ni se guardan.
        if cleaned.get("fuente_opciones"):
            cleaned["_opciones"] = None
        elif tipo in TipoCampo.selectores():
            opciones = [linea.strip() for linea in texto.splitlines() if linea.strip()]
            if not opciones:
                self.add_error("opciones_texto", "Indicá al menos una opción para este tipo de campo.")
            cleaned["_opciones"] = opciones
        else:
            cleaned["_opciones"] = None
        return cleaned

    def save(self, commit=True):
        self.instance.opciones = self.cleaned_data.get("_opciones")
        return super().save(commit=commit)


class _PresentacionMixin(forms.ModelForm):
    """``presentacion`` solo tiene sentido en los tipos selector (Cambio 56).

    Si el operador elige otro tipo, el valor se normaliza a ``LISTA`` en vez de
    rechazar el alta: es un ajuste de presentación, no un dato del requisito, y
    dejarlo en ``BUSCADOR`` sobre un campo de texto solo guardaría basura que
    nadie lee. Lo usan los dos configuradores de requisitos de Becas; los campos
    de tipos de dispositivo quedan afuera (su formulario es otra superficie).
    """

    def clean(self):
        cleaned = super().clean()
        es_selector = cleaned.get(self.tipo_field_name) in TipoCampo.selectores()
        if not es_selector or not cleaned.get("presentacion"):
            cleaned["presentacion"] = PresentacionCampo.LISTA
        return cleaned


class _OrdenUnicoMixin:
    """``orden`` opcional y sin repetidos dentro de su alcance.

    Si el operador no lo escribe, se autonumera como el último + 1; si lo
    escribe, no puede chocar con el de otro registro del mismo alcance (dos
    requisitos no pueden compartir la misma posición en el formulario).
    Las subclases definen el alcance en ``hermanos_orden()``.

    Hoy solo lo usa ``PreguntaGlobalForm``: los requisitos nativos dejaron de
    tener el campo y se ordenan arrastrando (Cambio 264).
    """

    # Texto del error de choque; las subclases lo ajustan al alcance real.
    mensaje_orden_duplicado = "Ya hay otro registro con el orden {orden}. Elegí un número libre."

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields["orden"]
        campo.required = False
        campo.help_text = "Si lo dejás vacío se numera automáticamente."
        campo.widget.attrs.setdefault("placeholder", "Automático")

    def hermanos_orden(self):
        """Queryset de los registros que comparten la numeración."""
        raise NotImplementedError

    def clean_orden(self):
        orden = self.cleaned_data.get("orden")
        hermanos = self.hermanos_orden()
        if self.instance.pk:
            hermanos = hermanos.exclude(pk=self.instance.pk)
        if orden in (None, ""):
            ultimo = hermanos.aggregate(m=models.Max("orden"))["m"]
            return (ultimo or 0) + 1
        if hermanos.filter(orden=orden).exists():
            raise forms.ValidationError(self.mensaje_orden_duplicado.format(orden=orden))
        return orden


class TipoDispositivoForm(forms.ModelForm):
    """Tipo de institución. «Sectores y plazas» reemplaza a la casilla vieja «Maneja camas».

    La casilla principal no es un campo del modelo: lo que decide si la institución tiene
    sectores y plazas es `TipoDispositivo.maneja_plazas` (tipos admitidos o plaza obligatoria).
    `maneja_camas` queda sincronizado al guardar para lo que todavía lo lea.
    """

    maneja_sectores_plazas = forms.BooleanField(
        label="Maneja sectores y plazas",
        required=False,
        widget=SwitchInput(attrs={"x-model": "plazas"}),
        help_text="Las instituciones de este tipo cargan sectores y plazas, y el ingreso asigna una plaza.",
    )
    tipos_plaza_admitidos = forms.MultipleChoiceField(
        label="Tipos de plaza que admite",
        required=False,
        choices=Plaza.Tipo.choices,
        widget=ChipsSelectMultiple,
    )

    field_order = [
        "codigo",
        "nombre",
        "descripcion",
        "maneja_sectores_plazas",
        "tipos_plaza_admitidos",
        "plaza_obligatoria_al_ingresar",
        "umbral_ocupacion_amarillo",
        "umbral_ocupacion_rojo",
        "ubicacion_reservada",
        "maneja_stock",
        "activo",
    ]

    class Meta:
        model = TipoDispositivo
        fields = [
            "codigo",
            "nombre",
            "descripcion",
            "plaza_obligatoria_al_ingresar",
            "umbral_ocupacion_amarillo",
            "umbral_ocupacion_rojo",
            "ubicacion_reservada",
            "maneja_stock",
            "activo",
        ]
        widgets = {
            "codigo": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "nombre": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "descripcion": _text_widget(rows=3),
            "plaza_obligatoria_al_ingresar": SwitchInput(),
            "umbral_ocupacion_amarillo": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0, "max": 100}),
            "umbral_ocupacion_rojo": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0, "max": 100}),
            "ubicacion_reservada": SwitchInput(),
            "maneja_stock": SwitchInput(),
            "activo": SwitchInput(),
        }
        help_texts = {
            "maneja_stock": (
                "Sus instituciones llevan stock por edificio: lo recibido de la mesa, ingresos, entregas a "
                "personas, traspasos y ajustes. Sin esto, la mesa no les puede enviar kits."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre, default in (
            ("umbral_ocupacion_amarillo", 50),
            ("umbral_ocupacion_rojo", 80),
        ):
            self.fields[nombre].required = False
            self.fields[nombre].initial = getattr(self.instance, nombre, default) or default
        self.fields["plaza_obligatoria_al_ingresar"].label = "Exige asignar una plaza al ingresar"
        ayuda_exigir = "Destildala en los tipos que atienden sin cama (por ejemplo, un comedor o un centro de día)."
        self.fields["plaza_obligatoria_al_ingresar"].help_text = ayuda_exigir
        # Tipo nuevo: viene tildada. Es solo el valor inicial: un POST sin la casilla guarda False.
        self.fields["plaza_obligatoria_al_ingresar"].initial = True
        if self.instance.pk:
            # Un tipo de la v1 (solo `maneja_camas`) se arregla abriéndolo y guardándolo:
            # la casilla viene tildada y con «Cama». La migración programas.0106
            # (convertir_tipos_dispositivo_v1) convierte los tipos existentes; esto cubre al que quede sin convertir.
            tipos = self.instance.tipos_de_plaza
            if self.instance.maneja_camas and not tipos:
                tipos = [Plaza.Tipo.CAMA]
                if not self.instance.plaza_obligatoria_al_ingresar:
                    self.initial["plaza_obligatoria_al_ingresar"] = True
            self.fields["maneja_sectores_plazas"].initial = self.instance.maneja_plazas or self.instance.maneja_camas
            self.fields["tipos_plaza_admitidos"].initial = tipos

    def deja_de_llevar_stock(self):
        """Si este guardado destilda «Lleva stock» en un tipo que lo llevaba (lee el valor de antes: ``initial``)."""

        return bool(self.instance.pk and self.initial.get("maneja_stock") and not self.cleaned_data.get("maneja_stock"))

    def _validar_dejar_de_llevar_stock(self, cleaned):
        """RN-010-16, el aviso temprano: destildar se rechaza si alguna institución del tipo tiene saldo mayor que 0.

        Es una lectura sin candado, para dar el error en el campo. La que decide es la de :meth:`save`, que cuenta
        **bajo candado** dentro de la transacción que guarda: entre esta lectura y el guardado puede entrar un ingreso.
        """

        if not self.deja_de_llevar_stock():
            return
        from programas.services.stock import exigir_sin_saldo_para_dejar_de_llevar

        try:
            exigir_sin_saldo_para_dejar_de_llevar(self.instance, bloquear=False)
        except ValidationError as error:
            self.add_error(None, error)

    def save(self, commit=True):
        """Guarda el tipo; si destilda «Lleva stock», cuenta el saldo bajo candado en la misma transacción (RN-010-16).

        Levanta ``ValidationError({"maneja_stock": …})`` si en el medio entró stock: la vista lo vuelve al campo.
        """

        with transaction.atomic():
            if commit and self.deja_de_llevar_stock():
                from programas.services.stock import exigir_sin_saldo_para_dejar_de_llevar

                exigir_sin_saldo_para_dejar_de_llevar(self.instance, bloquear=True)
            tipo = super().save(commit=False)
            tipo.tipos_plaza_admitidos = list(self.cleaned_data.get("tipos_plaza_admitidos") or [])
            tipo.maneja_camas = bool(self.cleaned_data.get("maneja_sectores_plazas"))
            if commit:
                tipo.save()
            return tipo

    def _plazas_cargadas(self):
        if not self.instance.pk:
            return 0
        return Plaza.objects.filter(sector__dispositivo__tipo=self.instance).count()

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("maneja_sectores_plazas"):
            if not cleaned.get("tipos_plaza_admitidos"):
                self.add_error("tipos_plaza_admitidos", "Elegí al menos un tipo de plaza.")
        else:
            cleaned["tipos_plaza_admitidos"] = []
            cleaned["plaza_obligatoria_al_ingresar"] = False
            ya_manejaba = self.instance.pk and (self.instance.maneja_plazas or self.instance.maneja_camas)
            cargadas = self._plazas_cargadas() if ya_manejaba else 0
            if cargadas:
                self.add_error(
                    "maneja_sectores_plazas",
                    ("Hay 1 plaza cargada" if cargadas == 1 else f"Hay {cargadas} plazas cargadas")
                    + " en instituciones de este tipo: no se puede dejar de manejar plazas mientras existan.",
                )
        self._validar_dejar_de_llevar_stock(cleaned)
        amarillo = cleaned.get("umbral_ocupacion_amarillo")
        rojo = cleaned.get("umbral_ocupacion_rojo")
        cleaned["umbral_ocupacion_amarillo"] = (
            amarillo if amarillo is not None else getattr(self.instance, "umbral_ocupacion_amarillo", 50) or 50
        )
        cleaned["umbral_ocupacion_rojo"] = (
            rojo if rojo is not None else getattr(self.instance, "umbral_ocupacion_rojo", 80) or 80
        )
        if cleaned["umbral_ocupacion_amarillo"] >= cleaned["umbral_ocupacion_rojo"]:
            self.add_error("umbral_ocupacion_rojo", "El umbral rojo debe ser mayor que el amarillo.")
        return cleaned


class FranjaHorariaForm(forms.Form):
    """Una franja del legajo: día, desde y hasta (P3).

    Los tres campos son opcionales para el form porque una fila vacía no es un error: es
    la fila de «agregar» que no se usó. Una fila a medias sí lo es. Lo que cruza franjas
    —superposición, inicio posterior al fin, tope por día— lo dice el servicio, desde el
    formset.
    """

    dia = forms.TypedChoiceField(
        label="Día",
        choices=[("", "Elegí el día"), *HorarioDispositivo.Dia.choices],
        coerce=int,
        empty_value=None,
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    hora_desde = forms.TimeField(
        label="Desde",
        required=False,
        widget=forms.TimeInput(format="%H:%M", attrs={"class": INPUT_CLASS, "type": "time"}),
    )
    hora_hasta = forms.TimeField(
        label="Hasta",
        required=False,
        widget=forms.TimeInput(format="%H:%M", attrs={"class": INPUT_CLASS, "type": "time"}),
    )

    _MENSAJES_FALTA = {
        "dia": "Elegí el día.",
        "hora_desde": "Indicá desde qué hora.",
        "hora_hasta": "Indicá hasta qué hora.",
    }

    def clean(self):
        datos = super().clean()
        if self.errors or all(datos.get(campo) is None for campo in self._MENSAJES_FALTA):
            return datos
        for campo, mensaje in self._MENSAJES_FALTA.items():
            if datos.get(campo) is None:
                self.add_error(campo, mensaje)
        return datos

    @property
    def tiene_datos(self):
        """Si la fila trae algo: va a la tabla de franjas y no al bloque de agregar."""
        return any(str(self[campo].value() or "").strip() for campo in self._MENSAJES_FALTA)

    @property
    def texto_dia(self):
        etiquetas = {str(valor): etiqueta for valor, etiqueta in HorarioDispositivo.Dia.choices}
        return etiquetas.get(str(self["dia"].value() or ""), "—")

    def _texto_hora(self, campo):
        valor = self[campo].value()
        if isinstance(valor, time):
            return f"{valor:%H:%M}"
        return str(valor or "")[:5] or "—"

    @property
    def texto_desde(self):
        return self._texto_hora("hora_desde")

    @property
    def texto_hasta(self):
        return self._texto_hora("hora_hasta")

    def franja(self):
        from programas.services.horarios_dispositivo import Franja

        datos = getattr(self, "cleaned_data", {})
        if any(datos.get(campo) is None for campo in self._MENSAJES_FALTA):
            return None
        return Franja(datos["dia"], datos["hora_desde"], datos["hora_hasta"])


class BaseFranjaHorariaFormSet(forms.BaseFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields["DELETE"].label = "Quitar"
        form.fields["DELETE"].widget.attrs["class"] = CHECKBOX_CLASS

    def filas_cargadas(self):
        """Las filas con algún dato: la tabla de franjas."""
        return [form for form in self.forms if form.tiene_datos]

    def filas_vacias(self):
        """Las filas sin datos: el bloque para agregar (sin JS, una franja por fila)."""
        return [form for form in self.forms if not form.tiene_datos]

    def _filas_con_franja(self):
        return [form for form in self.forms if not self._should_delete_form(form) and form.franja() is not None]

    def clean(self):
        from programas.services.horarios_dispositivo import errores_de_franjas

        # Solo las filas válidas: que una tenga un error no puede tapar una superposición
        # entre otras dos, o la persona corrige la primera y recién ahí se entera de la otra.
        filas = [form for form in self._filas_con_franja() if not form.errors]
        for posicion, campo, mensaje in errores_de_franjas([form.franja() for form in filas]):
            filas[posicion].add_error(campo, mensaje)

    def franjas(self):
        return [form.franja() for form in self._filas_con_franja()]


# `max_num`/`absolute_max` acotan lo que un POST armado a mano puede pedir que se instancie; el tope
# de negocio (franjas por día) lo pone el servicio.
FRANJAS_PREFIJO = "franjas"
FranjaHorariaFormSet = forms.formset_factory(
    FranjaHorariaForm, formset=BaseFranjaHorariaFormSet, extra=3, can_delete=True, max_num=60, absolute_max=60
)


def _opciones_de_localidad(heredada=""):
    """Las localidades de la provincia, una opción por nombre, que es lo que se guarda.

    Un nombre que existe en más de un municipio va una sola vez con los municipios en la
    etiqueta: dos opciones con el mismo valor harían que al volver a mostrar el form se
    marque siempre la primera, diga lo que diga la persona. Un valor guardado que no está
    en el catálogo (padrón importado, texto libre de antes) se ofrece primero, marcado,
    para que editar otro campo no lo borre.
    """
    municipios = {}
    for localidad in localidades_operativas():
        municipios.setdefault(localidad.nombre, set()).add(localidad.municipio.nombre)
    opciones = [("", "Elegí una localidad")]
    if heredada and heredada not in municipios:
        opciones.append((heredada, f"{heredada} (cargado antes)"))
    for nombre, de_municipios in municipios.items():
        etiqueta = nombre if len(de_municipios) == 1 else f"{nombre} ({' / '.join(sorted(de_municipios))})"
        opciones.append((nombre, etiqueta))
    return opciones


def tipos_para_dispositivo(dispositivo=None):
    """Los tipos que se pueden elegir en P3: los activos y, en la edición, el que el
    dispositivo ya tiene aunque se haya desactivado."""
    tipos = TipoDispositivo.objects.all()
    if dispositivo is not None and dispositivo.pk and dispositivo.tipo_id:
        return tipos.filter(Q(activo=True) | Q(pk=dispositivo.tipo_id))
    return tipos.filter(activo=True)


def formulario_tipo_para(tipo_id, dispositivo=None, data=None, files=None):
    """La sección «Crear dispositivo» del tipo para P3, o ``None``: un tipo que no se
    puede elegir, que no tiene ese formulario o que lo dio de baja no pide nada.

    Se arma desde la foto **vigente** y, en la edición, precarga lo que el dispositivo ya
    respondió en ese mismo formulario (por clave). Prefijo ``formulario``: sus campos no
    chocan con los del legajo.
    """
    from programas.forms_dinamicos import formulario_del_diseno
    from programas.services.respuestas_dispositivo import (
        formulario_vigente,
        guardadas_y_urls,
    )

    diseno = formulario_vigente(tipo_id, MomentoFormulario.CREAR_DISPOSITIVO, tipos=tipos_para_dispositivo(dispositivo))
    if diseno is None:
        return None
    # En la edición el archivo ya guardado vale como cargado («Ya cargado»): acá no se descartan.
    guardadas, urls = guardadas_y_urls(dispositivo, diseno)
    return formulario_del_diseno(diseno, data, files, guardadas, urls_archivos=urls)


# Lo que el alta ya no pide a mano: sale del primer responsable elegido (Cambio 450).
CAMPOS_CONTACTO_DEL_RESPONSABLE = ("responsable_nombre", "responsable_documento", "contacto_telefono", "contacto_email")


class ResponsablesSelectMultiple(forms.SelectMultiple):
    """El buscador de responsables del alta: cada opción lleva el nombre y el teléfono de la persona.

    El alta los muestra como «Datos de contacto» de la primera píldora y avisa si falta el nombre o
    el teléfono, que hacen falta para enviar a validación. ``data-persona`` es cómo se la nombra en
    el aviso (la misma etiqueta del listado). Documento y email no viajan a la página.
    """

    def __init__(self, contactos, attrs=None):
        super().__init__(attrs)
        self.contactos = contactos

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        opcion = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        contacto = self.contactos.get(str(value))
        if contacto:
            opcion["attrs"]["data-persona"] = contacto["persona"]
            opcion["attrs"]["data-nombre"] = contacto["responsable_nombre"]
            opcion["attrs"]["data-telefono"] = contacto["contacto_telefono"]
        return opcion


class DispositivoForm(forms.ModelForm):
    """Alta y edición del legajo institucional de un dispositivo."""

    # Se guarda el nombre en el mismo CharField (los filtros y el padrón lo leen como
    # texto); el catálogo es la lista de opciones y lo que un POST puede mandar.
    localidad = forms.ChoiceField(
        label="Localidad",
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={"invalid_choice": "Elegí una localidad del listado."},
    )

    class Meta:
        model = Dispositivo
        fields = [
            "tipo",
            "codigo",
            "nombre",
            "categoria",
            "area_ministerio",
            "titularidad_inmueble",
            "dependencia_gestion",
            "localidad",
            "domicilio",
            "latitud",
            "longitud",
            "responsable_nombre",
            "responsable_documento",
            "contacto_telefono",
            "contacto_email",
        ]
        widgets = {
            "tipo": forms.Select(attrs={"class": INPUT_CLASS}),
            "codigo": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "nombre": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "categoria": forms.Select(attrs={"class": INPUT_CLASS}),
            "area_ministerio": forms.Select(attrs={"class": INPUT_CLASS}),
            "titularidad_inmueble": forms.Select(attrs={"class": INPUT_CLASS}),
            "dependencia_gestion": forms.Select(attrs={"class": INPUT_CLASS}),
            "domicilio": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "latitud": forms.NumberInput(attrs={"class": INPUT_CLASS, "step": "0.000001"}),
            "longitud": forms.NumberInput(attrs={"class": INPUT_CLASS, "step": "0.000001"}),
            "responsable_nombre": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "responsable_documento": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "contacto_telefono": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "contacto_email": forms.EmailInput(attrs={"class": INPUT_CLASS}),
        }
        help_texts = {"responsable_documento": AYUDA_DOCUMENTO_RESPONSABLE}

    def __init__(self, *args, con_responsables=False, **kwargs):
        from programas.services.dispositivos import campos_para_validacion
        from programas.services.horarios_dispositivo import franjas_del_dispositivo

        super().__init__(*args, **kwargs)
        self._responsable_del_equipo = None
        if con_responsables:
            self._agregar_responsables()
        else:
            self._contacto_desde_el_equipo()
        self.fields["localidad"].choices = _opciones_de_localidad(self.instance.localidad if self.instance.pk else "")
        guardadas = franjas_del_dispositivo(self.instance)
        # Un POST sin el bloque de franjas (sin su management form) no las toca: no es
        # «borralas todas», es que no vinieron.
        self.franjas_enviadas = self.is_bound and f"{FRANJAS_PREFIJO}-TOTAL_FORMS" in self.data
        # Con datos, sin `initial`: el formset saltea la fila extra que «no cambió» respecto
        # de su inicial, y si las franjas guardadas cambiaron entre el GET y el POST una
        # fila agregada igual a una guardada se perdería en silencio.
        self.franjas = FranjaHorariaFormSet(
            self.data if self.franjas_enviadas else None,
            prefix=FRANJAS_PREFIJO,
            initial=None
            if self.franjas_enviadas
            else [{"dia": f.dia, "hora_desde": f.desde, "hora_hasta": f.hasta} for f in guardadas],
        )
        # Un horario escrito antes de las franjas se muestra, sin editar, hasta que se
        # cargue la primera: al guardar con franjas el servicio lo reemplaza por su resumen.
        self.horario_heredado = "" if guardadas else self.instance.horarios
        self.fields["tipo"].queryset = tipos_para_dispositivo(self.instance).order_by("nombre")
        # Área del Ministerio = subsecretaría (decisión del PM, 09/09/2026): las activas, y
        # la ya guardada aunque se haya dado de baja, para no perderla al editar.
        areas = Q(activo=True)
        if self.instance.area_ministerio_id:
            areas |= Q(pk=self.instance.area_ministerio_id)
        self.fields["area_ministerio"].queryset = (
            Subsecretaria.objects.filter(areas).select_related("secretaria").order_by("nombre")
        )
        self.formulario_tipo = formulario_tipo_para(
            self._tipo_elegido(),
            self.instance,
            data=self.data if self.is_bound else None,
            files=self.files if self.is_bound else None,
        )
        # El asterisco de P3 marca lo que hace falta para **enviar a validación**, no para
        # guardar: el borrador se guarda incompleto a propósito y la bajada lo dice. Se
        # marca el campo sin tocar `required`, así que la validación no cambia (lo exige
        # `enviar_a_validacion`, con la misma lista). Lo dibuja `components/_field.html`.
        for nombre in campos_para_validacion():
            if nombre in self.fields:
                self.fields[nombre].marca_requerido = True
        # Cambio 493: el mismo rango que Ciudadano y Emergencia (`core.coordenadas`). Va en el
        # form y no en el modelo para no sumar una migración solo de validadores.
        self.fields["latitud"].validators += VALIDADORES_LATITUD
        self.fields["longitud"].validators += VALIDADORES_LONGITUD

    def clean(self):
        datos = super().clean()
        exigir_par(self)
        return datos

    def _agregar_responsables(self):
        """Alta: los responsables del dispositivo (Cambio 411), pares «Persona — Rol», al menos uno.

        Solo el alta lo pide: la edición no exige responsables, se gestionan desde la solapa Equipo.
        Desde el Cambio 450 es un buscador múltiple y reemplaza a «Responsable y contacto»: esos
        cuatro datos salen del primer responsable elegido (``datos_de_contacto``).
        """
        from programas.services.dispositivos import datos_de_contacto, nombre_de_persona
        from programas.services.equipo_dispositivo import pares_persona_rol

        pares = pares_persona_rol()
        self._pares_responsables = {par["valor"]: (par["usuario"], par["rol"]) for par in pares}
        for nombre in CAMPOS_CONTACTO_DEL_RESPONSABLE:
            del self.fields[nombre]
        self.fields["responsables"] = forms.MultipleChoiceField(
            label="Responsables del dispositivo",
            required=True,
            choices=[(par["valor"], par["etiqueta"]) for par in pares],
            widget=ResponsablesSelectMultiple(
                contactos={
                    par["valor"]: {**datos_de_contacto(par["usuario"]), "persona": nombre_de_persona(par["usuario"])}
                    for par in pares
                },
                attrs={
                    "class": INPUT_CLASS,
                    "data-buscador": "1",
                    "data-buscador-placeholder": "Buscá por nombre o rol",
                },
            ),
            help_text=(
                "Quienes arman el Equipo del dispositivo. Buscá y elegí al menos una persona con su rol; "
                "el responsable y el contacto del legajo se toman de la primera."
            ),
            error_messages={
                "required": "Indicá al menos un responsable del dispositivo.",
                "invalid_choice": "Elegí personas y roles del listado.",
            },
        )

    def _contacto_desde_el_equipo(self):
        """Edición (Cambio 459): con un responsable en el Equipo, el contacto sale de esa persona.

        Los cuatro campos dejan de pedirse, igual que en el alta; se corrigen en el perfil de la
        persona o cambiando los responsables en la solapa Equipo. Un legajo sin responsables (anterior
        al Cambio 411) sigue con los campos escritos a mano.
        """
        from programas.services.dispositivos import responsable_de_contacto

        self._responsable_del_equipo = responsable_de_contacto(self.instance)
        if self._responsable_del_equipo is not None:
            for nombre in CAMPOS_CONTACTO_DEL_RESPONSABLE:
                del self.fields[nombre]

    def clean_responsables(self):
        # En el orden del listado, que es el de las píldoras: la primera da el contacto del legajo.
        elegidos = set(self.cleaned_data["responsables"])
        return [par for valor, par in self._pares_responsables.items() if valor in elegidos]

    @property
    def responsable_de_contacto(self):
        """La persona de la que sale el contacto del legajo: en el alta la primera elegida; en la
        edición el primer responsable del Equipo (Cambio 459). None si no hay."""
        if "responsables" not in self.fields:
            return self._responsable_del_equipo
        elegidos = {str(valor) for valor in (self["responsables"].value() or [])}
        return next((usuario for valor, (usuario, _rol) in self._pares_responsables.items() if valor in elegidos), None)

    @property
    def contacto_de_alta(self):
        """Los datos que el alta copia al legajo (``datos_de_contacto`` de la primera persona), o None."""
        from programas.services.dispositivos import datos_de_contacto

        if "responsables" not in self.fields:
            return None
        usuario = self.responsable_de_contacto
        return datos_de_contacto(usuario) if usuario is not None else None

    @property
    def contacto_del_equipo(self):
        """Edición: el contacto que el legajo toma de su responsable al guardar (Cambio 459), o None."""
        from programas.services.dispositivos import contacto_del_equipo

        if self._responsable_del_equipo is None:
            return None
        return contacto_del_equipo(self.instance, self._responsable_del_equipo)

    @property
    def faltantes_responsable(self):
        """Lo que hace falta del primer responsable para enviar a validación.

        En el alta, ``ninguno`` si no se eligió a nadie; en el alta y en la edición, ``nombre`` y/o
        ``telefono`` cuando no hay uno válido: son los dos datos de contacto que exige `enviar_a_validacion`.
        """
        if "responsables" in self.fields:
            contacto = self.contacto_de_alta
            if contacto is None:
                return ["ninguno"]
        else:
            contacto = self.contacto_del_equipo
            if contacto is None:
                return []
        return [
            clave
            for clave, campo in (("nombre", "responsable_nombre"), ("telefono", "contacto_telefono"))
            if not contacto[campo]
        ]

    @property
    def persona_de_contacto(self):
        """Cómo se nombra en el aviso a la persona de la que sale el contacto (aunque su nombre no valga)."""
        from programas.services.dispositivos import nombre_de_persona

        usuario = self.responsable_de_contacto
        return nombre_de_persona(usuario) if usuario is not None else ""

    def save(self, commit=True):
        # Lo mismo que muestra el resumen: una sola definición de «la primera persona elegida».
        for campo, valor in (self.contacto_de_alta or {}).items():
            setattr(self.instance, campo, valor)
        return super().save(commit)

    def clean_codigo(self):
        codigo = normalizar_codigo_institucional(self.cleaned_data["codigo"])
        duplicado = Dispositivo.objects.filter(codigo__iexact=codigo)
        if self.instance.pk:
            duplicado = duplicado.exclude(pk=self.instance.pk)
        if duplicado.exists():
            raise forms.ValidationError("Ya existe un dispositivo con este código institucional.")
        return codigo

    def clean_responsable_documento(self):
        valor = self.cleaned_data.get("responsable_documento")
        return normalizar_documento_responsable(valor) if valor and valor.strip() else valor

    def clean_contacto_telefono(self):
        valor = self.cleaned_data.get("contacto_telefono")
        return normalizar_telefono(valor) if valor and valor.strip() else valor

    def clean_responsable_nombre(self):
        valor = self.cleaned_data.get("responsable_nombre")
        return validar_nombre_responsable(valor) if valor and valor.strip() else valor

    def _tipo_elegido(self):
        """El tipo cuya sección «Crear dispositivo» se muestra: el del POST si vino (con
        errores vuelve con lo elegido), si no el guardado. Un valor que no es un id de un
        tipo elegible no arma sección: el campo ``tipo`` ya lo rechaza."""
        if not self.is_bound:
            return self.instance.tipo_id
        valor = str(self.data.get(self.add_prefix("tipo")) or "")
        if not (valor.isascii() and valor.isdecimal()):
            return None
        return int(valor)

    def _formulario_tipo_valido(self):
        """La sección del tipo, si la hay. Sin la marca del diseño en el POST la página
        no la mostraba (sin JS, recién elegido el tipo): no se guarda nada y vuelve con la
        sección dibujada para completarla."""
        formulario = self.formulario_tipo
        if formulario is None:
            return True
        if str(self.data.get("formulario_tipo_diseno") or "") != str(formulario.diseno.pk):
            self.formulario_tipo = formulario_tipo_para(formulario.diseno.tipo_dispositivo_id, self.instance)
            self.add_error(None, "El tipo elegido tiene preguntas propias: completalas abajo y volvé a guardar.")
            return False
        return formulario.is_valid()

    def is_valid(self):
        # Las validaciones corren siempre, para que vuelvan juntos los errores del legajo,
        # los de las franjas y los del formulario del tipo.
        legajo_valido = super().is_valid()
        formulario_valido = self._formulario_tipo_valido()
        if not self.franjas_enviadas:
            return legajo_valido and formulario_valido
        franjas_validas = self.franjas.is_valid()
        # Lo que el formset rechaza entero (un POST con más filas que el tope) no tiene
        # fila donde pintarse: va arriba, con los errores generales del form.
        for error in self.franjas.non_form_errors():
            self.add_error(None, error)
        return legajo_valido and franjas_validas and formulario_valido

    def franjas_horarias(self):
        """Las franjas limpias para `reemplazar_franjas`, o `None` si el POST no las trajo."""
        return self.franjas.franjas() if self.franjas_enviadas else None

    @property
    def requisitos_validacion(self):
        from programas.services.dispositivos import campos_para_validacion

        # Con responsable (alta, o edición con Equipo) el responsable y el teléfono no son campos:
        # los cubre `faltantes_responsable`.
        return [self[nombre] for nombre in campos_para_validacion() if nombre in self.fields]

    @property
    def faltantes_validacion(self):
        return [campo for campo in self.requisitos_validacion if not str(campo.value() or "").strip()]

    @property
    def faltantes_formulario_tipo(self):
        """Los textos de los obligatorios visibles del formulario del tipo sin responder:
        también los exige «Enviar a validación» y van al mismo resumen."""
        if self.formulario_tipo is None:
            return []
        return [campo.get("texto", "") for campo in self.formulario_tipo.faltantes()]

    @property
    def hay_faltantes(self):
        return bool(self.faltantes_validacion or self.faltantes_formulario_tipo or self.faltantes_responsable)


class BusquedaCiudadanoDNIForm(forms.Form):
    dni = forms.CharField(
        label="DNI",
        max_length=20,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "inputmode": "numeric", "autocomplete": "off"}),
    )
    sexo = forms.ChoiceField(
        label="Sexo registral (solo para consultar RENAPER si no existe el legajo)",
        choices=[("", "No consultar RENAPER"), ("M", "Masculino"), ("F", "Femenino")],
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )

    def clean_dni(self):
        # RED-48: una sola regla de DNI en el repo (`core.dni.dni_valido`).
        dni = validar_dni_ingresado(self.cleaned_data["dni"])
        return dni


class GrupoRequisitoForm(forms.ModelForm):
    """Grupo de requisitos generales (Cambio 58). Los protegidos se renombran
    y cambian de canal; su clave y su carácter de protegido no se tocan.

    ``condicion_defecto`` viaja como JSON desde el editor del modal: es la
    condición con la que el grupo entra a cada diseño **nuevo** (la del
    Apoderado: «edad < 18»); las convocatorias existentes no se tocan, cada
    una la ajusta en su constructor."""

    class Meta:
        model = GrupoRequisito
        fields = ["nombre", "subtitulo", "canal", "condicion_defecto"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "subtitulo": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "canal": forms.Select(attrs={"class": INPUT_CLASS}),
            "condicion_defecto": forms.HiddenInput(),
        }

    def clean_condicion_defecto(self):
        condicion = self.cleaned_data.get("condicion_defecto")
        if not condicion:
            return None
        if not isinstance(condicion, dict):
            raise forms.ValidationError("La condición no tiene la forma esperada; recargá la página.")
        from programas.services.diseno import validar_condicion_defecto

        errores = validar_condicion_defecto(condicion, self.instance if self.instance.pk else None)
        if errores:
            raise forms.ValidationError(" ".join(errores))
        return condicion

    def clean_nombre(self):
        nombre = (self.cleaned_data.get("nombre") or "").strip()
        duplicado = GrupoRequisito.objects.filter(nombre__iexact=nombre)
        if self.instance.pk:
            duplicado = duplicado.exclude(pk=self.instance.pk)
        if duplicado.exists():
            raise forms.ValidationError("Ya existe un grupo con ese nombre.")
        return nombre


MSG_LOCALIDADES_DEPENDEN = "Hay preguntas de Localidad que dependen de ésta: tiene que seguir siendo una Provincia."
MSG_NO_DESACTIVAR_PROVINCIA = (
    "No se desactivó: la pregunta «{texto}» (Localidad) depende de ésta. Desactivá esa primero."
)
MSG_NO_ACTIVAR_LOCALIDAD = "No se activó: depende de «{texto}», que está inactiva. Activá esa primero."


class PreguntaGlobalForm(_OrdenUnicoMixin, _PresentacionMixin, _OpcionesMixin):
    """Requisitos generales: el orden es único entre todas las preguntas.

    Cambio 58: cada pregunta pertenece a un grupo y declara su canal. Los
    campos **protegidos** (vinculados al legajo o al apoderado) no cambian de
    tipo ni de opciones —los dicta el legajo— y los de identidad tampoco de
    obligatoriedad ni de estado (D12); lo demás (texto, grupo, orden, canal) sí.
    """

    mensaje_orden_duplicado = "Ya hay otra pregunta con el orden {orden}. Elegí un número libre."
    # Lo que un protegido no puede cambiar desde el backoffice.
    _BLOQUEADOS_PROTEGIDO = ("tipo", "presentacion", "opciones_texto", "fuente_opciones", "depende_de")
    _BLOQUEADOS_IDENTIDAD = ("obligatorio", "activo")

    class Meta:
        model = PreguntaGlobal
        fields = [
            "texto",
            "tipo",
            "presentacion",
            "grupo",
            "canal",
            "obligatorio",
            "orden",
            "activo",
            "destino_siis",
            "fuente_opciones",
            "depende_de",
        ]
        widgets = {
            "texto": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "tipo": forms.Select(attrs={"class": INPUT_CLASS}),
            "presentacion": forms.Select(attrs={"class": INPUT_CLASS}),
            "fuente_opciones": forms.Select(attrs={"class": INPUT_CLASS}),
            "depende_de": forms.Select(attrs={"class": INPUT_CLASS}),
            "grupo": forms.Select(attrs={"class": INPUT_CLASS}),
            "canal": forms.Select(attrs={"class": INPUT_CLASS}),
            "obligatorio": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
            "orden": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0}),
            "activo": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
            "destino_siis": forms.Select(attrs={"class": INPUT_CLASS}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        grupo = self.fields["grupo"]
        grupo.queryset = GrupoRequisito.objects.order_by("orden", "id")
        grupo.required = False
        grupo.empty_label = "Sin grupo (Cuestionario social)"
        # Un POST sin canal (pantallas o clientes anteriores al Cambio 58) vale «ambos».
        self.fields["canal"].required = False
        # Cambio 418: Localidad se filtra por una pregunta de Provincia (otra, nunca ella misma).
        depende = self.fields["depende_de"]
        depende.required = False
        depende.empty_label = "Sin dependencia"
        depende.queryset = PreguntaGlobal.objects.filter(fuente_opciones=PreguntaGlobal.FuenteOpciones.PROVINCIA)
        if self.instance.pk:
            depende.queryset = depende.queryset.exclude(pk=self.instance.pk)
        self.fields["fuente_opciones"].required = False
        self.fields["fuente_opciones"].choices = [("", "Opciones cargadas a mano")] + list(
            PreguntaGlobal.FuenteOpciones.choices
        )
        if self.instance and self.instance.pk and self.instance.protegido:
            bloqueados = list(self._BLOQUEADOS_PROTEGIDO)
            if self.instance.es_identidad:
                bloqueados += list(self._BLOQUEADOS_IDENTIDAD)
            for nombre in bloqueados:
                self.fields[nombre].disabled = True

    def clean(self):
        cleaned = super().clean()
        self._limpiar_fuente_catalogo(cleaned)
        # Cambio 418 (decisión 11) y 445: una pregunta de catálogo nace inactiva; el PM la
        # activa cuando la app nueva esté publicada. Va antes de validar la activación y el
        # destino SIIS, que se evalúan sobre lo que de verdad se va a guardar.
        if not self.instance.pk and cleaned.get("fuente_opciones"):
            cleaned["activo"] = False
        self._limpiar_activacion_catalogo(cleaned)
        if cleaned.get("grupo") is None:
            cleaned["grupo"] = GrupoRequisito.objects.filter(clave="cuestionario").first()
        if not cleaned.get("canal"):
            cleaned["canal"] = CanalFormulario.AMBOS
        if self.instance and self.instance.pk and self.instance.protegido:
            # Un campo disabled toma el valor de la instancia, pero un POST
            # armado a mano no puede colar un cambio de tipo ni de opciones.
            cleaned["tipo"] = self.instance.tipo
            cleaned["presentacion"] = self.instance.presentacion
            cleaned["_opciones"] = self.instance.opciones
            cleaned["fuente_opciones"] = self.instance.fuente_opciones
            cleaned["depende_de"] = self.instance.depende_de
            if self.instance.es_identidad:
                cleaned["obligatorio"] = True
                cleaned["activo"] = True
        # Una sola pregunta **activa** por destino SIIS: si hubiera dos, el payload
        # no sabría cuál respuesta tomar. MySQL no soporta constraints condicionales,
        # así que la regla vive acá.
        destino = cleaned.get("destino_siis") or ""
        if destino and cleaned.get("activo", True):
            otras = PreguntaGlobal.objects.filter(activo=True, destino_siis=destino)
            if self.instance.pk:
                otras = otras.exclude(pk=self.instance.pk)
            otra = otras.first()
            if otra is not None:
                etiqueta = PreguntaGlobal.DestinoSiis(destino).label
                self.add_error(
                    "destino_siis",
                    f"Ya hay una pregunta activa que alimenta «{etiqueta}»: «{otra.texto}».",
                )
        return cleaned

    def _limpiar_fuente_catalogo(self, cleaned):
        """Cambio 418: reglas de una pregunta cuyas opciones salen del catálogo.

        Con fuente el tipo es siempre SELECTOR en lista (sin opciones fijas);
        Localidad exige una Provincia de la que depender; Provincia no depende
        de nadie. Y un destino SIIS de domicilio que ya tiene un requisito
        nativo se avisa, porque en el envío a SIIS el nativo le gana a la
        pregunta general (``siis_envio``) y la de catálogo quedaría sin efecto.
        """
        if self.instance.pk and self.instance.protegido:
            return
        Fuente = PreguntaGlobal.FuenteOpciones
        fuente = cleaned.get("fuente_opciones") or None
        cleaned["fuente_opciones"] = fuente
        tiene_dependientes = bool(self.instance.pk) and self.instance.dependientes.exists()
        if not fuente:
            cleaned["depende_de"] = None
            # Dejar de ser de catálogo con Localidades que dependen de ésta las dejaría huérfanas.
            if tiene_dependientes:
                self.add_error("fuente_opciones", MSG_LOCALIDADES_DEPENDEN)
            return
        cleaned["tipo"] = TipoCampo.SELECTOR
        cleaned["presentacion"] = PresentacionCampo.LISTA
        cleaned["_opciones"] = None
        depende = cleaned.get("depende_de")
        if fuente == Fuente.LOCALIDAD:
            if depende is None:
                if "depende_de" not in self.errors:
                    self.add_error("depende_de", "Elegí la pregunta de Provincia que filtra a esta Localidad.")
            elif depende.fuente_opciones != Fuente.PROVINCIA:
                self.add_error("depende_de", "Tiene que ser una pregunta de Provincia del catálogo.")
            if tiene_dependientes:
                self.add_error("fuente_opciones", MSG_LOCALIDADES_DEPENDEN)
        else:
            if depende is not None:
                self.add_error("depende_de", "La Provincia no depende de otra pregunta.")
            cleaned["depende_de"] = None
        destino = cleaned.get("destino_siis") or ""
        if (
            destino in (PreguntaGlobal.DestinoSiis.PROVINCIA_ACTUAL, PreguntaGlobal.DestinoSiis.LOCALIDAD_ACTUAL)
            and RequisitoNativo.objects.filter(destino_siis=destino).exists()
        ):
            etiqueta = PreguntaGlobal.DestinoSiis(destino).label
            self.add_error(
                "destino_siis",
                f"Ya hay un requisito de segmento que alimenta «{etiqueta}» a SIIS y tiene prioridad "
                "sobre esta pregunta: SIIS no tomaría su respuesta. Sacale ese destino al requisito "
                "o dejá ésta sin destino SIIS.",
            )

    def _limpiar_activacion_catalogo(self, cleaned):
        """Cambio 418: mismas reglas de activación que ``pregunta_toggle_activo``.

        El par Provincia/Localidad se mueve ordenado: una Provincia no se
        desactiva con Localidades activas que dependen de ella, ni una
        Localidad se activa con su Provincia inactiva.
        """
        if self.instance.pk and self.instance.protegido:
            return
        activo = cleaned.get("activo", True)
        if self.instance.pk and not activo and self.instance.activo:
            dependiente = self.instance.dependientes.filter(activo=True).first()
            if dependiente is not None:
                self.add_error("activo", MSG_NO_DESACTIVAR_PROVINCIA.format(texto=dependiente.texto))
        depende = cleaned.get("depende_de")
        if activo and depende is not None and not depende.activo:
            self.add_error("activo", MSG_NO_ACTIVAR_LOCALIDAD.format(texto=depende.texto))

    def hermanos_orden(self):
        return PreguntaGlobal.objects.all()


class RequisitoNativoForm(_PresentacionMixin, _OpcionesMixin):
    """El ancla (programa, segmento o subsegmento) se fija desde la vista.

    Sin ``orden`` (Cambio 264): el orden de cada lista se define arrastrando
    en la pantalla (``requisitos_reordenar``). El alta entra al final de su
    lista y la edición conserva la posición que tenía.
    """

    obligatorio = forms.TypedChoiceField(
        label="Obligatorio",
        choices=[(True, "Obligatorio"), (False, "Opcional")],
        coerce=lambda x: x in (True, "True", "1", 1),
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        initial=True,
    )

    class Meta:
        model = RequisitoNativo
        fields = ["texto", "tipo", "presentacion", "canal", "obligatorio", "destino_siis"]
        widgets = {
            "texto": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "tipo": forms.Select(attrs={"class": INPUT_CLASS}),
            "presentacion": forms.Select(attrs={"class": INPUT_CLASS}),
            "canal": forms.Select(attrs={"class": INPUT_CLASS}),
            "destino_siis": forms.Select(attrs={"class": INPUT_CLASS}),
        }

    def __init__(self, *args, programa=None, segmento=None, subsegmento=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Un POST sin canal (pantallas o clientes anteriores al Cambio 58) vale «ambos».
        self.fields["canal"].required = False
        if programa is not None:
            self.instance.programa = programa
        if segmento is not None:
            self.instance.segmento = segmento
        # subsegmento puede ser None (requisito del segmento) o una instancia.
        self.instance.subsegmento = subsegmento

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("canal"):
            cleaned["canal"] = CanalFormulario.AMBOS
        # Cambio 80: un solo requisito por destino SIIS dentro del mismo ancla
        # (programa, segmento o subsegmento); si hubiera dos, el alta no sabría
        # qué respuesta tomar. Dos segmentos distintos sí pueden repetir destino.
        destino = cleaned.get("destino_siis") or ""
        if destino:
            otros = self.hermanos_orden().filter(destino_siis=destino)
            if self.instance.pk:
                otros = otros.exclude(pk=self.instance.pk)
            otro = otros.first()
            if otro is not None:
                etiqueta = PreguntaGlobal.DestinoSiis(destino).label
                self.add_error(
                    "destino_siis",
                    f"Ya hay un requisito que alimenta «{etiqueta}» en este mismo nivel: «{otro.texto}».",
                )
        return cleaned

    def save(self, commit=True):
        # Alta: al final de su lista (la del programa, la del segmento o la del
        # subsegmento). Edición: el orden no viaja en el POST y se conserva.
        if self.instance.pk is None:
            ultimo = self.hermanos_orden().aggregate(m=models.Max("orden"))["m"]
            self.instance.orden = (ultimo or 0) + 1
        return super().save(commit=commit)

    def hermanos_orden(self):
        """Los requisitos de la misma lista: la que comparte la numeración y
        donde se controla el destino SIIS (Cambio 80)."""
        # Por ``_id`` para no explotar cuando el form se instancia sin ancla
        # (la vista de listado lo usa solo para renderizar el modal).
        return RequisitoNativo.objects.filter(
            programa_id=self.instance.programa_id,
            segmento_id=self.instance.segmento_id,
            subsegmento_id=self.instance.subsegmento_id,
        )


class AsignacionCoordinadorForm(forms.ModelForm):
    """Asigna un coordinador (usuario con rol Coordinador) a un segmento."""

    class Meta:
        model = AsignacionCoordinador
        fields = ["coordinador"]
        widgets = {"coordinador": forms.Select(attrs={"class": INPUT_CLASS})}

    def __init__(self, *args, segmento=None, **kwargs):
        super().__init__(*args, **kwargs)
        if segmento is not None:
            self.instance.segmento = segmento
        # Solo usuarios con el rol Coordinador de Becas (#74).
        from programas.services.autorizacion import usuarios_coordinadores_becas

        coordinadores = usuarios_coordinadores_becas().select_related("profile")
        # En el selector solo se ofrecen coordinadores todavía disponibles para
        # este segmento. En un POST conservamos el queryset completo para que
        # ``clean()`` pueda informar explícitamente una asignación duplicada en
        # lugar de devolver el error genérico de "opción no válida".
        if segmento is not None and not self.is_bound:
            coordinadores = coordinadores.exclude(
                pk__in=AsignacionCoordinador.objects.filter(
                    segmento=segmento,
                ).values("coordinador_id"),
            )
        self.fields["coordinador"].queryset = coordinadores
        self.fields["coordinador"].label_from_instance = etiqueta_usuario

    def clean(self):
        cleaned = super().clean()
        coord = cleaned.get("coordinador")
        seg = self.instance.segmento
        if coord and seg:
            existe = AsignacionCoordinador.objects.filter(segmento=seg, coordinador=coord)
            if self.instance.pk:
                existe = existe.exclude(pk=self.instance.pk)
            if existe.exists():
                self.add_error("coordinador", "Ese coordinador ya está asignado a este segmento.")
        return cleaned


class ConvocatoriaForm(forms.ModelForm):
    """Convocatoria: segmento requerido + subsegmento opcional del segmento (RN-30)."""

    class Meta:
        model = Convocatoria
        fields = [
            "nombre",
            "segmento",
            "subsegmento",
            "fecha_inicio",
            "fecha_fin",
            "descripcion",
            "ocupa_cupo",
            "activo",
        ]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "segmento": forms.Select(attrs={"class": INPUT_CLASS}),
            "subsegmento": forms.Select(attrs={"class": INPUT_CLASS}),
            "fecha_inicio": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": INPUT_CLASS, "type": "date"},
            ),
            "fecha_fin": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": INPUT_CLASS, "type": "date"},
            ),
            "descripcion": _text_widget(),
            "ocupa_cupo": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
            "activo": forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
        }

    def __init__(self, *args, subsegmentos_permitidos=None, operador=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.operador = operador
        self.fields["subsegmento"].required = False
        self._exigir_subsegmento_al_regional()
        segmento_id = self.data.get("segmento") if self.is_bound else self.instance.segmento_id
        try:
            segmento_id = int(segmento_id) if segmento_id else None
        except (TypeError, ValueError):
            segmento_id = None
        subsegmentos = (
            Subsegmento.objects.select_related("segmento").filter(segmento_id=segmento_id)
            if segmento_id
            else Subsegmento.objects.none()
        )
        if subsegmentos_permitidos is not None:
            subsegmentos = subsegmentos.filter(pk__in=subsegmentos_permitidos)
        self.fields["subsegmento"].queryset = subsegmentos
        if self.instance.pk:
            for field_name in ("fecha_inicio", "fecha_fin"):
                self.fields[field_name].required = False
                self.fields[field_name].help_text = "Dejalo sin cambios para mantener la fecha actual."
        self._congelar_alcance_si_ya_tiene_relevamientos()

    #: Lo que se bloquea una vez que la convocatoria tiene relevamientos (BEC-06).
    CAMPOS_DE_ALCANCE = ("segmento", "subsegmento")

    def _congelar_alcance_si_ya_tiene_relevamientos(self):
        """El segmento y el subsegmento dejan de editarse en cuanto hay relevamientos.

        BEC-06: mover una convocatoria con 300 aprobados de S1 a S2 libera 300
        lugares en S1, se pasa del cupo de S2, cambia los requisitos y el programa
        SIIS de casos ya informados, y deja la lista de espera apuntando al
        segmento viejo (`ListaEspera.segmento` no se migra). Ninguna de esas cuatro
        consecuencias tiene aviso ni vuelta atrás desde la pantalla.

        Mover una convocatoria de verdad es una operación de datos —hay que migrar
        también la lista de espera—, no una edición de formulario.

        «Otorga beneficio» no mueve nada de eso mientras no haya casos: se bloquea recién
        con el primer inscripto (pedido del PM, 23/12/2026).
        """
        inscriptos = self.instance.inscriptos_por_relevamiento() if self.instance.pk else []
        if any(inscriptos):
            self.fields["ocupa_cupo"].disabled = True
            self.fields["ocupa_cupo"].help_text = Convocatoria.OCUPA_CUPO_CONGELADO
        self.alcance_congelado = bool(inscriptos)
        if not self.alcance_congelado:
            return
        for nombre in self.CAMPOS_DE_ALCANCE:
            campo = self.fields[nombre]
            campo.disabled = True
            campo.help_text = "No se puede cambiar: la convocatoria ya tiene relevamientos."
        if self.is_bound:
            # Un campo `disabled` toma su valor del `instance` y no del POST, así que
            # el queryset del subsegmento tiene que salir del segmento **guardado**:
            # armado desde `self.data`, un POST con otro segmento dejaba al
            # subsegmento real fuera de las opciones y el form moría con «opción no
            # válida». Sin `bound` el queryset de arriba ya sale del `instance`, así
            # que no se rehace (sería una consulta más en cada apertura de la pantalla).
            self.fields["subsegmento"].queryset = Subsegmento.objects.select_related("segmento").filter(
                segmento_id=self.instance.segmento_id
            )

    def _exigir_subsegmento_al_regional(self):
        """Para el Coordinador Regional el subsegmento deja de ser opcional.

        Su alcance se define por subsegmento (``convocatorias_visibles``), así que
        una convocatoria a nivel segmento se guardaba bien y desaparecía del listado
        de quien acababa de crearla: quedaba fuera de su propio alcance. No se
        amplía su visibilidad —vería las convocatorias de sus pares del mismo
        segmento, que es justo lo que el rol separa—, se le exige el dato que hace
        suya la convocatoria.
        """
        if self.operador is None:
            return
        from programas.services.autorizacion import es_coordinador_regional_becas

        if not es_coordinador_regional_becas(self.operador):
            return
        campo = self.fields["subsegmento"]
        campo.required = True
        campo.error_messages["required"] = (
            "Elegí el subsegmento a tu cargo: una convocatoria a nivel segmento queda "
            "fuera de tu alcance y no la verías en tu listado."
        )

    def clean(self):
        """ "Fecha manda": no se puede dejar activa una convocatoria con la fecha
        de fin ya vencida. Para reactivar una vencida hay que extender la fecha."""
        cleaned = super().clean()
        if self.instance.pk:
            for field_name in ("fecha_inicio", "fecha_fin"):
                if not cleaned.get(field_name):
                    cleaned[field_name] = getattr(self.instance, field_name)
        activo = cleaned.get("activo")
        fecha_inicio = cleaned.get("fecha_inicio")
        fecha_fin = cleaned.get("fecha_fin")
        # BEC-20: una convocatoria que termina antes de empezar nace vencida y
        # `procesar_vencimientos` la cierra en la corrida siguiente, sin que nadie
        # entienda por qué desapareció.
        if fecha_inicio and fecha_fin and fecha_fin < fecha_inicio:
            self.add_error("fecha_fin", "La fecha de fin no puede ser anterior a la de inicio.")
        elif activo and fecha_fin and fecha_fin < timezone.localdate():
            self.add_error(
                "fecha_fin",
                "Para activar la convocatoria, extendé la fecha de fin a hoy o una posterior.",
            )
        return cleaned

    def save(self, commit=True):
        # Si queda activa, limpiamos la marca de cierre automático (una
        # reactivación deja de ser un "cierre por vencimiento").
        convocatoria = super().save(commit=False)
        if convocatoria.activo:
            convocatoria.cerrada_automaticamente = False
            convocatoria.cerrada_el = None
        if commit:
            convocatoria.save()
        return convocatoria


class _SelectConSegmento(forms.Select):
    """Select cuyas opciones llevan ``data-segmento`` (convocatorias) o
    ``data-segmentos`` (territoriales: ids separados por espacio).

    Lo usa el filtro dependiente convocatoria → territorial del alta de
    relevamiento (el JS del template oculta los territoriales que no
    pertenecen al segmento de la convocatoria elegida). Un territorial puede
    tener varios segmentos; se leen del prefetch de ``segmentos_territoriales``.
    """

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        instance = getattr(value, "instance", None)
        segmento_id = getattr(instance, "segmento_id", None)
        if segmento_id:
            option["attrs"]["data-segmento"] = segmento_id
        elif hasattr(instance, "segmentos_territoriales"):
            ids = [str(asignacion.segmento_id) for asignacion in instance.segmentos_territoriales.all()]
            if ids:
                option["attrs"]["data-segmentos"] = " ".join(ids)
        fecha_inicio = getattr(instance, "fecha_inicio", None)
        fecha_fin = getattr(instance, "fecha_fin", None)
        if fecha_inicio and fecha_fin:
            option["attrs"]["data-fecha-inicio"] = fecha_inicio.isoformat()
            option["attrs"]["data-fecha-fin"] = fecha_fin.isoformat()
        return option


class RelevamientoForm(forms.ModelForm):
    """ABM de relevamiento. El territorial se elige entre los usuarios con rol
    Territorial **del segmento de la convocatoria** (``AsignacionTerritorial``).

    La zona dejó de escribirse a mano: se elige del catálogo de localidades
    (`/configuracion/localidades/`) con dos selectores encadenados, Municipio y
    Localidad, ambos acotados a la provincia que opera el sistema. ``zona`` sigue
    siendo texto en el modelo —no hubo migración— y guarda el nombre de la
    localidad elegida; el municipio solo filtra y no se persiste.
    """

    municipio = forms.ModelChoiceField(
        queryset=Municipio.objects.none(),
        label="Municipio",
        empty_label="Elegí un municipio",
        widget=forms.Select(attrs={"class": INPUT_CLASS, "data-municipio": "1"}),
        help_text="Filtra las localidades disponibles.",
    )
    # El padrón de habilitados (RN-P14) se carga en la convocatoria desde el
    # Cambio 57: ya no es un campo del relevamiento.
    # Pisa el CharField del modelo: el operador elige una Localidad y
    # ``clean_zona`` la reduce al texto que se guarda.
    zona = forms.ModelChoiceField(
        queryset=Localidad.objects.none(),
        label="Localidad",
        empty_label="Elegí primero el municipio",
        widget=forms.Select(attrs={"class": INPUT_CLASS, "data-localidad": "1"}),
    )

    field_order = [
        "tipo",
        "convocatoria",
        "territorial",
        "municipio",
        "zona",
        "fecha_asignada",
        "fecha_hasta",
        "cupo_maximo",
        "confirmar_por_email",
        "observaciones",
    ]

    class Meta:
        model = Relevamiento
        fields = [
            "tipo",
            "convocatoria",
            "territorial",
            "fecha_asignada",
            "fecha_hasta",
            "zona",
            "cupo_maximo",
            "confirmar_por_email",
            "observaciones",
        ]
        widgets = {
            # x-model: los templates del alta togglean campos por tipo (Alpine).
            "tipo": forms.Select(attrs={"class": INPUT_CLASS, "x-model": "tipoRel"}),
            "convocatoria": forms.Select(attrs={"class": INPUT_CLASS}),
            "territorial": forms.Select(attrs={"class": INPUT_CLASS}),
            "fecha_asignada": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}
            ),
            "fecha_hasta": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}
            ),
            "cupo_maximo": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 1}),
            "confirmar_por_email": forms.CheckboxInput(attrs={"class": "h-4 w-4"}),
            "observaciones": forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3}),
        }

    def __init__(
        self,
        *args,
        segmentos_permitidos=None,
        convocatorias_permitidas=None,
        territoriales_permitidos=None,
        operador=None,
        puede_publico=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.operador = operador
        # Gateo RBAC (RN-P13, análisis #289): sin la capacidad
        # ``becas.relevamiento.publico`` el selector de tipo no existe y el
        # form es exactamente el de siempre. El intento de forzar tipo=PUBLICO
        # por POST se rechaza en clean().
        self.puede_publico = puede_publico
        if not puede_publico:
            self.fields.pop("tipo")
            # ``confirmar_por_email`` no se remueve (Cambio 44): los avisos por
            # correo ya no son exclusivos del link público —también avisan cómo
            # se resolvió un formulario cargado por el territorial—, así que el
            # toggle se ofrece en los dos tipos. ``tipo`` sí sigue siendo del
            # flujo público y sigue gateado por RBAC (RN-P13).
        else:
            # Retrocompatibilidad: un POST sin tipo sigue siendo un alta
            # territorial (clean_tipo aplica el default del modelo).
            self.fields["tipo"].required = False
        from programas.services.autorizacion import usuarios_territoriales_becas

        terr_qs = usuarios_territoriales_becas().select_related("profile").prefetch_related("segmentos_territoriales")
        conv_qs = (
            Convocatoria.objects.select_related("segmento", "subsegmento")
            .filter(
                activo=True,
                pausado=False,
                segmento__pausado=False,
            )
            # La pausa baja del programa (solo manual: el estado en SIIS no pausa).
            # Es una property en el modelo; acá se filtra por columnas porque
            # esto es un queryset. El Q por isnull conserva los segmentos
            # históricos sin programa.
            .filter(models.Q(segmento__programa__isnull=True) | models.Q(segmento__programa__pausado=False))
            .filter(models.Q(subsegmento__isnull=True) | models.Q(subsegmento__pausado=False))
        )
        if segmentos_permitidos is not None:
            conv_qs = conv_qs.filter(segmento__in=segmentos_permitidos)
        if convocatorias_permitidas is not None:
            conv_qs = conv_qs.filter(pk__in=convocatorias_permitidas)
        if territoriales_permitidos is not None:
            terr_qs = terr_qs.filter(pk__in=territoriales_permitidos)

        # ModelChoiceIteratorValue expone la instancia de cada opción; así el
        # widget agrega data-segmento sin evaluar ambos querysets por duplicado.
        self.fields["convocatoria"].widget = _SelectConSegmento(attrs={"class": INPUT_CLASS})
        self.fields["territorial"].widget = _SelectConSegmento(attrs={"class": INPUT_CLASS})
        self.fields["territorial"].queryset = terr_qs
        self.fields["territorial"].label_from_instance = etiqueta_usuario
        self.fields[
            "territorial"
        ].help_text = "Solo se listan los territoriales del segmento de la convocatoria elegida."
        self.fields["convocatoria"].queryset = conv_qs
        self.fields["observaciones"].required = False
        # Compatibilidad con clientes/formularios anteriores: un relevamiento
        # de un solo día usa fecha_desde como fecha_hasta y el cupo conserva
        # el valor vigente (o el default del modelo en un alta).
        self.fields["fecha_hasta"].required = False
        self.fields["cupo_maximo"].required = False
        # El modelo permite territorial nulo (públicos), pero para el flujo
        # territorial sigue siendo obligatorio a nivel form.
        self.fields["territorial"].required = True
        if self._tipo_elegido() == Relevamiento.Tipo.PUBLICO:
            for campo in ("territorial", "municipio", "zona"):
                self.fields[campo].required = False
        self._preparar_localidad()

    @cached_property
    def sin_convocatorias(self):
        """No queda ninguna convocatoria abierta para el alta (pausadas, cerradas o fuera
        del alcance del operador): la pantalla avisa en vez de mostrar un select vacío."""
        return not self.fields["convocatoria"].queryset.exists()

    def _tipo_elegido(self):
        """Tipo efectivo del alta: lo elegido en el POST (si la capacidad lo
        habilitó), o el del modelo/instancia. Sin capacidad siempre es
        TERRITORIAL: el campo no existe y el clean() rechaza el intento."""
        if "tipo" not in self.fields:
            return Relevamiento.Tipo.TERRITORIAL
        if self.is_bound:
            return self.data.get(self.add_prefix("tipo")) or Relevamiento.Tipo.TERRITORIAL
        return self.initial.get("tipo") or self.instance.tipo or Relevamiento.Tipo.TERRITORIAL

    def _preparar_localidad(self):
        """Deja listos los dos selectores de la zona.

        El de Localidad se llena por AJAX al elegir el municipio, así que se
        renderiza vacío: mandar las localidades de toda la provincia en cada carga
        de la pantalla es peso muerto, y son cientos. La validación **no** usa esas
        opciones sino el queryset completo, de modo que un POST armado a mano
        tampoco puede meter una localidad de otra provincia.

        Cuando el form vuelve con errores hay que repoblar las opciones del
        municipio elegido, o el operador pierde lo que había seleccionado.
        """
        self.fields["municipio"].queryset = municipios_operativos()
        self.fields["zona"].queryset = localidades_operativas()

        municipio_id = self.data.get(self.add_prefix("municipio")) if self.is_bound else None
        opciones = []
        if municipio_id:
            opciones = [(loc.pk, loc.nombre) for loc in self.fields["zona"].queryset.filter(municipio_id=municipio_id)]
        vacia = "Elegí una localidad" if opciones else "Elegí primero el municipio"
        self.fields["zona"].widget.choices = [("", vacia), *opciones]

    def clean_tipo(self):
        return self.cleaned_data.get("tipo") or Relevamiento.Tipo.TERRITORIAL

    def clean_zona(self):
        """Del catálogo al texto: se guarda el nombre de la localidad.

        El cruce contra el municipio se hace acá porque ``field_order`` lo limpia
        antes; después de esto la instancia de Localidad se pierde.
        """
        if self._tipo_elegido() == Relevamiento.Tipo.PUBLICO:
            return ""
        localidad = self.cleaned_data.get("zona")
        if localidad is None:
            return ""
        municipio = self.cleaned_data.get("municipio")
        if municipio is not None and localidad.municipio_id != municipio.pk:
            raise forms.ValidationError("Esa localidad no pertenece al municipio elegido.")
        return localidad.nombre

    def clean(self):
        cleaned = super().clean()
        # Sin la capacidad, un POST armado a mano con tipo=PUBLICO se rechaza
        # explícitamente (ocultar no es bloquear).
        if not self.puede_publico and self.data.get(self.add_prefix("tipo")) == Relevamiento.Tipo.PUBLICO:
            raise forms.ValidationError("No tenés permiso para crear relevamientos de formulario público.")
        if cleaned.get("tipo") == Relevamiento.Tipo.PUBLICO:
            if cleaned.get("territorial"):
                self.add_error("territorial", "Un relevamiento de formulario público no lleva territorial.")
            cleaned["territorial"] = None
            cleaned["zona"] = ""
            cleaned["municipio"] = None
        convocatoria = cleaned.get("convocatoria")
        territorial = cleaned.get("territorial")
        if convocatoria and territorial:
            if not territorial.segmentos_territoriales.filter(segmento_id=convocatoria.segmento_id).exists():
                self.add_error("territorial", "El territorial no pertenece al segmento de la convocatoria.")
        fecha_desde = cleaned.get("fecha_asignada")
        fecha_hasta = cleaned.get("fecha_hasta")
        if fecha_desde and fecha_hasta is None:
            fecha_hasta = timezone.make_aware(
                datetime.combine(fecha_desde.date(), time(23, 59, 59)), timezone.get_current_timezone()
            )
        if fecha_hasta:
            cleaned["fecha_hasta"] = fecha_hasta
        if not cleaned.get("cupo_maximo"):
            cleaned["cupo_maximo"] = self.instance.cupo_maximo or Relevamiento._meta.get_field("cupo_maximo").default
        if fecha_desde and fecha_hasta and fecha_hasta < fecha_desde:
            self.add_error("fecha_hasta", "La fecha hasta no puede ser anterior a la fecha desde.")
        return cleaned


class CupoRelevamientoForm(forms.ModelForm):
    class Meta:
        model = Relevamiento
        fields = ["cupo_maximo"]
        widgets = {"cupo_maximo": forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 1})}

    def clean_cupo_maximo(self):
        cupo = self.cleaned_data["cupo_maximo"]
        utilizados = self.instance.lugares_ocupados
        if cupo < utilizados:
            raise forms.ValidationError(
                f"No puede reducirse por debajo de las {utilizados} {self.instance.rotulo_lugares_ocupados}."
            )
        return cupo


class ReasignarTerritorialForm(forms.Form):
    territorial = forms.ModelChoiceField(
        queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        label="Nuevo territorial",
    )
    motivo = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 2}),
        label="Motivo",
    )

    def __init__(self, *args, segmento=None, **kwargs):
        super().__init__(*args, **kwargs)
        from programas.services.autorizacion import usuarios_territoriales_becas

        # Con segmento (el del relevamiento) solo ofrece territoriales asignados a él.
        self.fields["territorial"].queryset = usuarios_territoriales_becas(segmento=segmento).select_related("profile")
        self.fields["territorial"].label_from_instance = etiqueta_usuario


class ReprogramarForm(forms.Form):
    fecha_asignada = forms.DateTimeField(
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}),
        label="Nueva fecha desde",
    )
    fecha_hasta = forms.DateTimeField(
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}),
        label="Nueva fecha hasta",
    )

    def __init__(self, *args, convocatoria=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fecha_hasta"].required = False
        self.convocatoria = convocatoria
        if convocatoria is not None:
            for campo in ("fecha_asignada", "fecha_hasta"):
                self.fields[campo].widget.attrs.update(
                    min=f"{convocatoria.fecha_inicio.isoformat()}T00:00",
                    max=f"{convocatoria.fecha_fin.isoformat()}T23:59",
                )

    def clean(self):
        cleaned = super().clean()
        fecha_desde = cleaned.get("fecha_asignada")
        fecha_hasta = cleaned.get("fecha_hasta")
        if fecha_desde and fecha_hasta is None:
            fecha_hasta = timezone.make_aware(
                datetime.combine(fecha_desde.date(), time(23, 59, 59)), timezone.get_current_timezone()
            )
        if fecha_hasta:
            cleaned["fecha_hasta"] = fecha_hasta
        if fecha_desde and fecha_hasta and fecha_hasta < fecha_desde:
            self.add_error("fecha_hasta", "La fecha hasta no puede ser anterior a la fecha desde.")
        if (
            self.convocatoria
            and fecha_desde
            and not self.convocatoria.fecha_inicio <= fecha_desde.date() <= self.convocatoria.fecha_fin
        ):
            inicio = self.convocatoria.fecha_inicio.strftime("%d/%m/%Y")
            fin = self.convocatoria.fecha_fin.strftime("%d/%m/%Y")
            self.add_error(
                "fecha_asignada",
                f"La fecha desde debe estar comprendida dentro del período de la convocatoria ({inicio} - {fin}).",
            )
        if (
            self.convocatoria
            and fecha_hasta
            and not self.convocatoria.fecha_inicio <= fecha_hasta.date() <= self.convocatoria.fecha_fin
        ):
            inicio = self.convocatoria.fecha_inicio.strftime("%d/%m/%Y")
            fin = self.convocatoria.fecha_fin.strftime("%d/%m/%Y")
            self.add_error(
                "fecha_hasta",
                f"La fecha hasta debe estar comprendida dentro del período de la convocatoria ({inicio} - {fin}).",
            )
        return cleaned


class ForzarIdentidadForm(forms.Form):
    """Motivo obligatorio para validar una identidad a mano.

    Es un control que se saltea: sin el motivo escrito no queda registro de por
    qué, y la traza del caso es lo único que después explica la decisión.
    """

    motivo = forms.CharField(
        max_length=255,
        label="Motivo de la validación manual",
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3}),
        error_messages={"required": "Escribí el motivo de la validación manual."},
    )

    def clean_motivo(self):
        motivo = (self.cleaned_data.get("motivo") or "").strip()
        if len(motivo) < 10:
            raise forms.ValidationError("Contá el motivo con un poco más de detalle (al menos 10 caracteres).")
        return motivo


class VolverACampoForm(forms.Form):
    """Fecha nueva para devolver un relevamiento a EN_CURSO.

    El campo es opcional: si el relevamiento todavía tiene período vigente
    alcanza con volverlo a campo. Se pide cuando la fecha ya pasó, porque la
    regla de vencimiento (``procesar_vencimientos``) devolvería el relevamiento
    a EN_REVISION esa misma noche y la reapertura duraría hasta las 03:10.
    """

    fecha_hasta = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}),
        label="Nueva fecha hasta",
    )

    #: El detalle del relevamiento muestra este form y el de reprogramar a la vez, y
    #: los dos tienen un campo `fecha_hasta`: con el `auto_id` de Django quedaban dos
    #: `id="id_fecha_hasta"` y dos `id="id_fecha_hasta-error"` en la misma página, así
    #: que el `<label for>` apuntaba al control del otro form y el lector de pantalla
    #: leía el error equivocado. Solo cambia el `id` del HTML: el `name` del POST sigue
    #: siendo `fecha_hasta` y la vista que lo procesa no se entera.
    AUTO_ID = "id_volver_%s"

    def __init__(self, *args, convocatoria=None, **kwargs):
        kwargs.setdefault("auto_id", self.AUTO_ID)
        super().__init__(*args, **kwargs)
        self.convocatoria = convocatoria
        if convocatoria is not None:
            self.fields["fecha_hasta"].widget.attrs.update(
                min=f"{convocatoria.fecha_inicio.isoformat()}T00:00",
                max=f"{convocatoria.fecha_fin.isoformat()}T23:59",
            )

    def clean_fecha_hasta(self):
        fecha_hasta = self.cleaned_data.get("fecha_hasta")
        if not fecha_hasta:
            return fecha_hasta
        if fecha_hasta <= timezone.now():
            raise forms.ValidationError("La nueva fecha hasta tiene que ser futura.")
        if self.convocatoria and not (
            self.convocatoria.fecha_inicio <= fecha_hasta.date() <= self.convocatoria.fecha_fin
        ):
            inicio = self.convocatoria.fecha_inicio.strftime("%d/%m/%Y")
            fin = self.convocatoria.fecha_fin.strftime("%d/%m/%Y")
            raise forms.ValidationError(
                f"La fecha hasta debe estar comprendida dentro del período de la convocatoria ({inicio} - {fin})."
            )
        return fecha_hasta


class FormularioRevisionForm(forms.ModelForm):
    """Edición en revisión de los campos de contacto/apoderado del formulario.

    Cada cambio queda registrado en ``TracaFormulario`` (lo hace la vista, no el
    form). Las respuestas dinámicas y la identidad RENAPER no se editan acá.
    """

    # Etiquetas legibles de los campos auditables (para la traza).
    LABELS = {
        "celular": "Celular",
        "email_contacto": "Correo electrónico",
        "apoderado_nombre": "Apoderado · nombre",
        "apoderado_apellido": "Apoderado · apellido",
        "apoderado_dni": "Apoderado · DNI",
        "apoderado_genero": "Apoderado · sexo",
        "apoderado_fecha_nacimiento": "Apoderado · fecha de nacimiento",
    }

    class Meta:
        model = Formulario
        fields = [
            "celular",
            "email_contacto",
            "apoderado_nombre",
            "apoderado_apellido",
            "apoderado_dni",
            "apoderado_genero",
            "apoderado_fecha_nacimiento",
        ]
        widgets = {
            "celular": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "email_contacto": forms.EmailInput(attrs={"class": INPUT_CLASS}),
            "apoderado_nombre": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "apoderado_apellido": forms.TextInput(attrs={"class": INPUT_CLASS}),
            "apoderado_dni": forms.TextInput(attrs={"class": INPUT_CLASS, "inputmode": "numeric"}),
            "apoderado_genero": forms.Select(attrs={"class": INPUT_CLASS}),
            "apoderado_fecha_nacimiento": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": INPUT_CLASS, "type": "date"},
            ),
        }

    CAMPOS_APODERADO = (
        "apoderado_nombre",
        "apoderado_apellido",
        "apoderado_dni",
        "apoderado_genero",
        "apoderado_fecha_nacimiento",
    )

    def __init__(self, *args, pide_apoderado=True, **kwargs):
        """``pide_apoderado=False``: la foto del caso ocultó el grupo Apoderado
        (#347). Los cinco campos salen del form —no solo de la pantalla—: si
        quedaran, el POST llegaría sin ellos y el ModelForm vaciaría las
        columnas; y un apoderado que no se pidió no se exige ni se carga."""
        super().__init__(*args, **kwargs)
        self.pide_apoderado = pide_apoderado
        if not pide_apoderado:
            for campo in self.CAMPOS_APODERADO:
                self.fields.pop(campo, None)

    def clean(self):
        cleaned_data = super().clean()
        if not self.pide_apoderado:
            return cleaned_data
        fecha_nacimiento = None
        if self.instance.ciudadano_id:
            fecha_nacimiento = self.instance.ciudadano.fecha_nacimiento
        elif isinstance(self.instance.datos_identificacion, dict):
            fecha_nacimiento = self.instance.datos_identificacion.get("fecha_nacimiento")
            if isinstance(fecha_nacimiento, str):
                try:
                    fecha_nacimiento = parse_date(fecha_nacimiento)
                except ValueError:
                    fecha_nacimiento = None

        if es_menor(fecha_nacimiento):
            for campo in self.CAMPOS_APODERADO:
                if not cleaned_data.get(campo):
                    self.add_error(campo, "Este dato es obligatorio cuando la persona relevada es menor de edad.")
        return cleaned_data


class CiudadanoGeneroRevisionForm(forms.Form):
    """Carga el sexo registral requerido para consultar RENAPER."""

    genero = forms.ChoiceField(
        label="Sexo",
        choices=[("", "Seleccionar..."), ("M", "M"), ("F", "F"), ("X", "X")],
        widget=forms.RadioSelect(),
    )


# ── Constructor del formulario de la convocatoria (Cambio 58, fase 3) ────────


class ItemGrupoForm(forms.Form):
    """Grupo del diseño: título, subtítulo y canal (RN-2: el diseño es dueño
    de estos datos; los grupos del catálogo pueden renombrarse acá sin tocar el
    catálogo)."""

    etiqueta = forms.CharField(label="Título", max_length=240, widget=forms.TextInput(attrs={"class": INPUT_CLASS}))
    subtitulo = forms.CharField(
        label="Subtítulo", required=False, max_length=240, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    canal = forms.ChoiceField(
        label="Se pide en",
        choices=CanalFormulario.choices,
        initial=CanalFormulario.AMBOS,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )

    # Grupo repetible (#1494, épica #1491): un loop cuyas preguntas se responden una vez
    # por fila. Si se puede marcar —flag del ambiente, grupo propio— lo decide el
    # constructor al guardar (`constructor.crear_grupo` / `editar`), que conoce el ítem.
    repetible = forms.BooleanField(label="Repetible: la persona agrega una fila por cada caso", required=False)
    etiqueta_fila = forms.CharField(
        label="Nombre de cada fila",
        required=False,
        max_length=60,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Ej. Integrante"}),
    )
    texto_boton = forms.CharField(
        label="Texto del botón",
        required=False,
        max_length=60,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Agregar otro"}),
    )

    def clean_etiqueta(self):
        return (self.cleaned_data.get("etiqueta") or "").strip()

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("repetible"):
            cleaned["repeticion"] = {
                "etiqueta_fila": (cleaned.get("etiqueta_fila") or "").strip(),
                "texto_boton": (cleaned.get("texto_boton") or "").strip(),
            }
        else:
            cleaned["repeticion"] = None
        return cleaned


class ItemTextoForm(forms.Form):
    """Párrafo informativo del formulario (texto plano, D13)."""

    texto = forms.CharField(
        label="Texto", max_length=2000, widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 4})
    )
    canal = forms.ChoiceField(
        label="Se pide en",
        choices=CanalFormulario.choices,
        initial=CanalFormulario.AMBOS,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )

    def clean_texto(self):
        return (self.cleaned_data.get("texto") or "").strip()


class ItemEtiquetaForm(forms.Form):
    """Etiqueta de un campo del catálogo dentro del diseño: vacía = el texto
    del catálogo (RN-2)."""

    etiqueta = forms.CharField(
        label="Etiqueta en este formulario",
        required=False,
        max_length=240,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS}),
        help_text="Dejala vacía para usar el texto del catálogo.",
    )

    def clean_etiqueta(self):
        return (self.cleaned_data.get("etiqueta") or "").strip()


class ItemCampoPropioForm(forms.Form):
    """Campo propio de la convocatoria (D2): vive solo en este diseño y no se
    suma al catálogo."""

    # 120 y no los 240 del modelo: una etiqueta más larga no entra en la tarjeta del constructor
    # ni en la del formulario (QA A2-01). Lo ya guardado más largo se muestra cortado por CSS.
    texto = forms.CharField(label="Texto", max_length=120, widget=forms.TextInput(attrs={"class": INPUT_CLASS}))
    tipo = forms.ChoiceField(
        label="Tipo de campo", choices=TipoCampo.choices, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )
    opciones_texto = forms.CharField(
        label="Opciones (una por línea)",
        required=False,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 4}),
    )
    presentacion = forms.ChoiceField(
        label="Presentación",
        choices=PresentacionCampo.choices,
        initial=PresentacionCampo.LISTA,
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    obligatorio = forms.BooleanField(label="Obligatorio", required=False)
    canal = forms.ChoiceField(
        label="Se pide en",
        choices=CanalFormulario.choices,
        initial=CanalFormulario.AMBOS,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )

    def __init__(self, *args, permite_archivo=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.permite_archivo = permite_archivo

    def clean(self):
        cleaned = super().clean()
        tipo = cleaned.get("tipo")
        if tipo in TipoCampo.con_adjunto() and not self.permite_archivo:
            # Los adjuntos del caso referencian una pregunta global o un
            # requisito nativo; un archivo tiene que ser un requisito del catálogo.
            # El formulario de un tipo de dispositivo (P17) no tiene catálogo: guarda
            # sus archivos por clave (`AdjuntoRespuestaAlta`) y sí lo permite.
            self.add_error(
                "tipo", "Un campo propio no puede ser un archivo ni una firma: cargalo como requisito del catálogo."
            )
        texto = (cleaned.get("opciones_texto") or "").strip()
        opciones = []
        presentacion = PresentacionCampo.LISTA
        if tipo in TipoCampo.selectores():
            opciones = [linea.strip() for linea in texto.splitlines() if linea.strip()]
            if not opciones:
                self.add_error("opciones_texto", "Indicá al menos una opción para este tipo de campo.")
            presentacion = cleaned.get("presentacion") or PresentacionCampo.LISTA
        cleaned["propio"] = {
            "texto": (cleaned.get("texto") or "").strip(),
            "tipo": tipo,
            "opciones": opciones,
            "presentacion": presentacion,
            "obligatorio": bool(cleaned.get("obligatorio")),
        }
        return cleaned


class FormularioTipoNuevoForm(forms.Form):
    """«Nuevo formulario» de un tipo de dispositivo (P17): solo los momentos que
    el tipo todavía no usa."""

    momento = forms.ChoiceField(label="Formulario", widget=forms.Select(attrs={"class": INPUT_CLASS}))

    def __init__(self, *args, momentos=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["momento"].choices = list(momentos)


class RevisionPersonasFiltroForm(forms.Form):
    """Filtros por persona de la bandeja de revisión (``/becas/revision/``).

    Llegan por GET y son opcionales: un valor inválido (fecha mal escrita, DNI sin
    dígitos) se ignora en vez de romper la pantalla. ``filtros_ciudadano`` entrega los
    criterios listos para ``Ciudadano.objects.filter``: DNI exacto, apellido y nombre
    «empieza con» (para que los índices sirvan) y fecha de nacimiento exacta.
    """

    nombre = forms.CharField(required=False, max_length=100)
    apellido = forms.CharField(required=False, max_length=100)
    dni = forms.CharField(required=False, max_length=30)
    fecha_nacimiento = forms.DateField(required=False)

    def clean_nombre(self):
        return (self.cleaned_data.get("nombre") or "").strip()

    def clean_apellido(self):
        return (self.cleaned_data.get("apellido") or "").strip()

    def clean_dni(self):
        # Puntos, espacios y guiones se descartan: «30.123.456» busca 30123456.
        return normalizar_dni(self.cleaned_data.get("dni") or "")

    def filtros_ciudadano(self):
        """``dict`` de lookups sobre ``Ciudadano``; vacío si no hay filtro de persona."""
        datos = getattr(self, "cleaned_data", None) or {}
        if not hasattr(self, "cleaned_data"):
            self.is_valid()
            datos = self.cleaned_data
        filtros = {}
        if datos.get("dni"):
            filtros["dni"] = datos["dni"]
        if datos.get("apellido"):
            filtros["apellido__istartswith"] = datos["apellido"]
        if datos.get("nombre"):
            filtros["nombre__istartswith"] = datos["nombre"]
        if datos.get("fecha_nacimiento"):
            filtros["fecha_nacimiento"] = datos["fecha_nacimiento"]
        return filtros
