"""Formularios de la operación de Dispositivos (MVP v2).

Aparte de `programas/forms.py` a propósito: ese archivo es evidencia del campo canónico
(`INPUT_CLASS`), y un formulario nuevo que solo la consume no mueve esa pieza.
"""

from django import forms
from django.core.validators import MaxValueValidator
from django.db.models import Q
from django.utils import timezone
from django.utils.html import format_html

from core.coordenadas import VALIDADORES_LATITUD, VALIDADORES_LONGITUD, exigir_par
from core.dni import MENSAJE_DNI_INVALIDO, dni_valido, normalizar_dni
from core.forms_sugerencias import attrs_sugerencias
from core.widgets import SwitchInput
from programas.forms import INPUT_CLASS, _opciones_de_localidad
from programas.models import Edificio, MomentoFormulario, MotivoEgreso, Plaza, Sector
from programas.services.edificios import CAMPOS as CAMPOS_EDIFICIO
from programas.services.edificios import COORDENADAS as COORDENADAS_EDIFICIO
from programas.services.ingreso import buscar_ciudadano_por_dni
from programas.services.movimientos import ultimo_momento
from programas.services.plazas import CAPACIDAD_DECLARADA_MAXIMA, TOPE_POR_LOTE


class EgresoForm(forms.Form):
    """Egreso de una persona del dispositivo (P9 del mockup · #691).

    La regla de fondo —fecha no futura ni anterior al último movimiento, motivo vigente— la sostiene
    `programas.services.estadias.egresar_persona`, que relee la estadía con la fila
    bloqueada. Acá se repite lo que el operador puede corregir sin salir del modal.
    """

    fecha_egreso = forms.DateTimeField(
        label="Fecha y hora",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}),
        help_text="No puede ser anterior al último movimiento de la estadía.",
    )
    motivo = forms.ModelChoiceField(
        label="Motivo",
        queryset=MotivoEgreso.objects.none(),
        empty_label="Elegí un motivo",
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={"required": "Elegí el motivo del egreso."},
    )
    destino = forms.CharField(
        label="Destino",
        max_length=200,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Domicilio de familiar, otro dispositivo…"}),
        error_messages={"required": "Indicá a dónde va la persona."},
    )
    observaciones = forms.CharField(
        label="Observaciones",
        required=False,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Opcional"}),
    )
    pertenencias_devueltas = forms.BooleanField(
        label="Pertenencias devueltas y firmadas",
        required=False,
        widget=SwitchInput,
    )

    def __init__(self, *args, estadia=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.estadia = estadia
        self.fields["motivo"].queryset = MotivoEgreso.objects.filter(activo=True)
        if not self.is_bound:
            self.fields["fecha_egreso"].initial = timezone.localtime().replace(second=0, microsecond=0)

    def clean_fecha_egreso(self):
        fecha = self.cleaned_data["fecha_egreso"]
        if fecha > timezone.now():
            raise forms.ValidationError("El egreso no puede ser futuro.")
        if self.estadia is not None:
            ultimo = ultimo_momento(self.estadia)
            # El `datetime-local` no trae segundos y el último movimiento sí: se compara
            # al minuto y se conserva su instante si el egreso cae en ese mismo minuto.
            # El servicio vuelve a validar con la estadía bloqueada.
            if fecha < ultimo.replace(second=0, microsecond=0):
                raise forms.ValidationError("El egreso no puede ser anterior al último movimiento de la estadía.")
            fecha = max(fecha, ultimo)
        return fecha


class CambioPlazaForm(forms.Form):
    """Cambio de plaza dentro del mismo dispositivo (P7 del mockup · #698).

    Ofrece solo las plazas **libres**, y libres según `programas.services.ocupacion`
    (las calcula la vista con `plazas_para_ingresar`, que pasa por `estado_de_plazas`): el
    formulario no decide qué es una plaza tomada. La regla de fondo —plaza del dispositivo,
    libre con su fila bloqueada, motivo, momento ni futuro ni anterior al último
    movimiento— la sostiene `programas.services.estadias.cambiar_plaza`.

    Con una estadía **sin plaza** el mismo formulario es el de «Asignar plaza»
    (`asignar_plaza`): el motivo pasa a ser opcional y los textos dicen asignar.
    """

    plaza = forms.TypedChoiceField(
        label="Plaza de destino",
        coerce=int,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={
            "required": "Elegí la plaza a la que se mueve la persona.",
            "invalid_choice": "Esa plaza ya no está libre. Elegí otra.",
        },
    )
    momento = forms.DateTimeField(
        label="Fecha y hora",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}),
        help_text="No puede ser anterior al último movimiento de la estadía.",
    )
    motivo = forms.CharField(
        label="Motivo",
        widget=forms.Textarea(
            attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Convivencia, pedido de la persona…"}
        ),
        error_messages={"required": "El cambio de plaza exige un motivo."},
    )

    def __init__(self, *args, estadia=None, sectores=(), **kwargs):
        """`sectores` es lo que devuelve `plazas_para_ingresar`: cada sector con sus plazas y su estado."""

        super().__init__(*args, **kwargs)
        self.estadia = estadia
        grupos = []
        for item in sectores:
            libres = [(plaza["pk"], plaza["codigo"]) for plaza in item["plazas"] if plaza["disponible"]]
            if libres:
                grupos.append((item["sector"].nombre, libres))
        self.hay_plazas_libres = bool(grupos)
        self.asigna = estadia is not None and estadia.plaza_id is None
        if self.asigna:
            self.fields["plaza"].label = "Plaza"
            self.fields["plaza"].error_messages["required"] = "Elegí la plaza que se le asigna a la persona."
            self.fields["momento"].help_text = "No puede ser anterior al último movimiento de la estadía."
            self.fields["motivo"].required = False
            self.fields["motivo"].widget.attrs["placeholder"] = "Opcional: se liberó una plaza, pedido de la persona…"
        ayuda = "Solo las plazas libres del dispositivo."
        if estadia is not None and estadia.plaza_id is not None:
            ayuda += f" Ahora: {estadia.plaza.sector.nombre} · {estadia.plaza.codigo}."
        self.fields["plaza"].help_text = ayuda
        self.fields["plaza"].choices = [("", "Elegí una plaza libre"), *grupos]
        if not self.is_bound:
            self.fields["momento"].initial = timezone.localtime().replace(second=0, microsecond=0)

    def clean_motivo(self):
        motivo = self.cleaned_data["motivo"].strip()
        if not motivo and not self.asigna:
            raise forms.ValidationError("El cambio de plaza exige un motivo.")
        return motivo

    def clean_momento(self):
        momento = self.cleaned_data["momento"]
        if momento > timezone.now():
            raise forms.ValidationError(
                "La asignación no puede ser futura." if self.asigna else "El cambio no puede ser futuro."
            )
        if self.estadia is not None:
            ultimo = ultimo_momento(self.estadia)
            # Como en `EgresoForm`: el `datetime-local` no trae segundos y el
            # último movimiento sí. Un cambio cargado en el mismo minuto que el anterior
            # quedaría «anterior» por los segundos; se compara al minuto y, dentro de ese
            # minuto, el cambio va en el instante del último movimiento.
            if momento < ultimo.replace(second=0, microsecond=0):
                raise forms.ValidationError(
                    "La asignación no puede ser anterior al último movimiento de la estadía."
                    if self.asigna
                    else "El cambio no puede ser anterior al último movimiento de la estadía."
                )
            momento = max(momento, ultimo)
        return momento


# --------------------------------------------------------------------------- #
# Acciones sobre una plaza del mapa (P5)
# --------------------------------------------------------------------------- #
#
# Las reglas de fondo —que la plaza no esté tomada, que la reserva siga abierta, el
# bloqueo de la fila— viven en `programas.services.estadias`. Acá solo viaja el motivo,
# que es lo único que el modal pide.


class SacarPlazaDeServicioForm(forms.Form):
    """Sacar una plaza de servicio: el motivo es obligatorio y queda en la plaza.

    Lo exige también `estadias.sacar_plaza_de_servicio` —la regla es del servicio, no del
    modal—: acá se repite para que el operador lo corrija sin un viaje al servidor.
    """

    motivo = forms.CharField(
        label="Motivo",
        max_length=200,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Colchón roto, reparación…"}),
        help_text="Se ve en el mapa y en la alerta del dispositivo mientras la plaza esté fuera de servicio.",
        error_messages={"required": "Sacar una plaza de servicio exige un motivo."},
    )


class LiberarPlazaForm(forms.Form):
    """Liberar la reserva o el préstamo de una plaza. El motivo es opcional.

    Opcional y no obligatorio porque la reserva ya tiene el suyo —por qué se tomó— y esto
    solo lo reemplaza si se escribe algo: la mayoría de las veces se libera porque la
    persona no llegó, y obligar a tipearlo todos los días convierte el campo en ruido.
    """

    motivo = forms.CharField(
        label="Motivo",
        max_length=200,
        required=False,
        widget=forms.Textarea(
            attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Opcional: reemplaza el motivo de la reserva"}
        ),
        help_text="Opcional. Si se escribe, reemplaza el motivo con el que se tomó la plaza.",
    )


#: Los cuatro formularios del modal de una plaza conviven en la misma página, todos con
#: un campo `motivo`: cada uno lleva su prefijo de id para no repetir `id_motivo`.
AUTO_ID_PLAZA_RESERVAR = "reservar_%s"
AUTO_ID_PLAZA_PRESTAR = "prestar_%s"
AUTO_ID_PLAZA_SACAR = "sacar_%s"
AUTO_ID_PLAZA_LIBERAR = "liberar_%s"

MENSAJE_DNI_SIN_PERSONA = "No encontramos a nadie con ese DNI: dala de alta desde Ingresar persona."


class ReservarPlazaForm(forms.Form):
    """Reservar una plaza disponible para una persona del Legajo, que se busca por DNI.

    La búsqueda es la del asistente de ingreso (`ingreso.buscar_ciudadano_por_dni`): sin
    alta de personas desde acá. Las reglas de fondo —plaza libre con su fila bloqueada,
    alcance, vigencia— son de `estadias.reservar_plaza`.
    """

    dni = forms.CharField(
        label="DNI de la persona",
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Ej.: 30123456", "inputmode": "numeric"}),
        error_messages={"required": "Indicá el DNI de la persona para quien se guarda la plaza."},
    )
    motivo = forms.CharField(
        label="Motivo",
        max_length=200,
        required=False,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Opcional"}),
    )

    def __init__(self, *args, url_sugerencias=None, **kwargs):
        """`url_sugerencias`: el endpoint que sugiere personas mientras se escribe el DNI.

        Es solo presentación (`nodo-sugerencias.js`): sin la URL, o sin JavaScript, el campo es
        el mismo de siempre y `clean_dni` sigue siendo quien decide.
        """

        super().__init__(*args, **kwargs)
        self.fields["dni"].widget.attrs.update(attrs_sugerencias(url_sugerencias))

    def clean_dni(self):
        dni = normalizar_dni(self.cleaned_data.get("dni"))
        if not dni_valido(dni):
            raise forms.ValidationError(MENSAJE_DNI_INVALIDO)
        self.ciudadano = buscar_ciudadano_por_dni(dni)
        if self.ciudadano is None:
            raise forms.ValidationError(MENSAJE_DNI_SIN_PERSONA)
        return dni

    def clean(self):
        datos = super().clean()
        if not self.errors:
            datos["ciudadano"] = self.ciudadano
        return datos


class PrestarPlazaForm(ReservarPlazaForm):
    """Prestar una plaza: lo mismo que reservarla, con el vencimiento obligatorio.

    El préstamo es «por 12 o 24 h» a partir de ahora: el modal ofrece los dos atajos y
    deja la fecha y hora libres. Que sea posterior a este momento lo exige el servicio.
    """

    hasta = forms.DateTimeField(
        label="Hasta",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"class": INPUT_CLASS, "type": "datetime-local"}),
        help_text="Cuándo vence el préstamo. Pasada esa hora, la plaza vuelve a estar disponible.",
        error_messages={"required": "Un préstamo exige indicar hasta cuándo."},
    )

    field_order = ["dni", "hasta", "motivo"]


# --------------------------------------------------------------------------- #
# Relevamientos edilicios (P21 · #701)
# --------------------------------------------------------------------------- #
# Las reglas de fondo —alcance del coordinador, un solo relevamiento en curso por
# edificio, agente activo, con la capacidad y externo al edificio— las sostiene
# `programas.services.inspecciones`. Los selectores ya llegan acotados por ese servicio.


class _AgenteChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, usuario):
        return usuario.get_full_name() or usuario.username


class ElegirEdificioForm(forms.Form):
    """Primer paso de «Nuevo relevamiento»: elegir el edificio (GET).

    El agente depende del edificio —con el agente externo, el personal de sus
    instituciones no se ofrece—, así que el modal de asignación se arma ya con uno elegido.
    """

    asignar = forms.ModelChoiceField(
        label="Edificio",
        queryset=None,
        empty_label="Elegí un edificio",
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        help_text="Solo los edificios de tu alcance que no tienen un relevamiento en curso.",
    )

    def __init__(self, *args, edificios, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["asignar"].queryset = edificios


class AsignarRelevamientoForm(forms.Form):
    edificio = forms.CharField(
        label="Edificio", required=False, disabled=True, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    asignado_a = _AgenteChoiceField(
        label="Agente territorial",
        queryset=None,
        empty_label="Elegí un agente",
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={
            "required": "Elegí el agente que va a relevar.",
            "invalid_choice": "Ese agente no se puede asignar a este edificio.",
        },
    )
    fecha_vencimiento = forms.DateField(
        label="Vence",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"class": INPUT_CLASS, "type": "date"}),
        error_messages={"required": "Indicá hasta cuándo hay tiempo de relevar."},
    )
    indicaciones = forms.CharField(
        label="Indicaciones para el territorial",
        required=False,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Opcional"}),
    )

    def __init__(
        self, *args, edificio=None, agentes, agente_externo=False, tipos_formularios=(), aviso_formulario="", **kwargs
    ):
        super().__init__(*args, **kwargs)
        if edificio is not None:
            self.fields["edificio"].initial = f"{edificio.nombre} · {edificio.codigo}"
            if agente_externo:
                # La ayuda es del campo, no de la pantalla: así `_field.html` la dibuja antes del
                # error y la enlaza con `aria-describedby`. El nombre es dato de usuario: `format_html`.
                self.fields["asignado_a"].help_text = format_html(
                    "La lista solo trae agentes <strong>externos a {}</strong>.", edificio.nombre
                )
        # Deshabilitado y sin `required`, pero es un dato obligatorio de la asignación: lleva el asterisco.
        self.fields["edificio"].marca_requerido = True
        self.fields["asignado_a"].queryset = agentes
        self._tipos = {}
        # D3: el aviso de «sin formulario» lo calcula la vista (``aviso_de_tipos``).
        self.aviso_formulario = aviso_formulario
        # D1: el formulario sale del tipo de la institución. Solo si el edificio aloja a más de un
        # tipo hay que elegir; con uno, lo resuelve el servicio.
        tipos_formularios = list(tipos_formularios)
        if len(tipos_formularios) > 1:
            self._tipos = {str(tipo.pk): tipo for tipo, _formulario in tipos_formularios}
            self.fields["tipo"] = forms.ChoiceField(
                label="Formulario del relevamiento",
                choices=[
                    ("", "Elegí el tipo de institución"),
                    *[
                        (str(tipo.pk), tipo.nombre if formulario is not None else f"{tipo.nombre} · sin formulario")
                        for tipo, formulario in tipos_formularios
                    ],
                ],
                widget=forms.Select(attrs={"class": INPUT_CLASS}),
                help_text=(
                    "El edificio aloja instituciones de distintos tipos: el territorial completa el formulario "
                    "del tipo que elijas."
                ),
                error_messages={
                    "required": "Elegí de qué tipo de institución es el formulario.",
                    "invalid_choice": "Ese tipo no corresponde a ninguna institución del edificio.",
                },
            )
            self.fields["tipo"].marca_requerido = True
            self.order_fields(["edificio", "tipo", "asignado_a", "fecha_vencimiento", "indicaciones"])

    def clean_tipo(self):
        return self._tipos[self.cleaned_data["tipo"]]


#: Prefijo de los ids del modal «Crear relevamiento» de P4: comparte página con otros
#: formularios que tienen un campo `edificio`, y dos `id_edificio` en el mismo documento
#: rompen el `for` de los labels.
AUTO_ID_RELEVAMIENTO = "relev_%s"


class AsignarRelevamientoDispositivoForm(AsignarRelevamientoForm):
    """«Crear relevamiento» desde la sección «Edificios» de P4: el edificio se elige acá.

    Mismos cuatro campos que :class:`AsignarRelevamientoForm`; cambia solo el de edificio,
    que es un selector de los ``edificios`` que el servicio ya dejó elegibles (en alcance, sin
    un relevamiento en curso, de este dispositivo). Con uno solo va fijo y de solo lectura:
    un campo deshabilitado ignora lo que llegue por POST y usa el inicial, así que no se
    puede cambiar. El agente lo acota la vista (``agentes_asignables_para``) y lo decide el
    servicio contra el edificio elegido.
    """

    edificio = forms.ChoiceField(
        label="Edificio",
        choices=(),
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={
            "required": "Elegí el edificio que se va a relevar.",
            "invalid_choice": "Ese edificio no está disponible para asignarle un relevamiento.",
        },
    )

    def __init__(self, *args, edificios, aviso_formulario="", **kwargs):
        super().__init__(*args, **kwargs)
        # D3: el tipo de la institución no tiene formulario «Relevamiento» (lo decide la vista).
        self.aviso_formulario = aviso_formulario
        self._edificios = {str(edificio.pk): edificio for edificio in edificios}
        campo = self.fields["edificio"]
        opciones = [(pk, f"{e.nombre} · {e.codigo}") for pk, e in self._edificios.items()]
        if len(opciones) == 1:
            campo.choices = opciones
            campo.initial = opciones[0][0]
            campo.disabled = True
        else:
            campo.choices = [("", "Elegí un edificio"), *opciones]
            campo.help_text = "Solo los edificios de la institución que no tienen un relevamiento en curso."

    @property
    def edificio_fijo(self):
        return self.fields["edificio"].disabled

    def clean_edificio(self):
        return self._edificios[self.cleaned_data["edificio"]]


class _AgenteConUsuarioChoiceField(_AgenteChoiceField):
    """«Nombre Apellido · usuario»: dos agentes con el mismo nombre se distinguen por el usuario."""

    def label_from_instance(self, usuario):
        nombre = usuario.get_full_name()
        return f"{nombre} · {usuario.username}" if nombre else usuario.username


class ReasignarRelevamientoForm(forms.Form):
    asignado_a = _AgenteConUsuarioChoiceField(
        label="Nuevo agente territorial",
        queryset=None,
        empty_label="Elegí un agente",
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={
            "required": "Elegí el agente que va a relevar.",
            "invalid_choice": "Ese agente no se puede asignar a este edificio.",
        },
    )

    def __init__(self, *args, agentes, **kwargs):
        super().__init__(*args, **kwargs)
        # `agentes` ya viene sin el asignado actual (`agentes_para_reasignar`): una sola fuente.
        self.fields["asignado_a"].queryset = agentes


class CancelarRelevamientoForm(forms.Form):
    motivo = forms.CharField(
        label="Motivo",
        max_length=200,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3}),
        error_messages={"required": "Cancelar un relevamiento exige un motivo."},
    )


# --------------------------------------------------------------------------- #
# Capacidad instalada: sectores, plazas y edificio (carril C5 · P5 y P19)
# --------------------------------------------------------------------------- #
# Las reglas de fondo —nombre único en el dispositivo, tipo de plaza que el tipo de
# institución admite, sector sin plazas tomadas para darlo de baja, código de edificio
# único— las sostienen `programas.services.plazas` y `programas.services.edificios`, que
# releen con la fila bloqueada. Acá va lo que el operador puede corregir sin salir del modal.


class SectorForm(forms.Form):
    """Alta y edición de un sector (P5: «Nuevo sector» y «Editar sector»).

    `capacidad` es la cifra **declarada**, la del legajo: la operativa sale de contar las
    plazas y la deriva el servicio de ocupación. Que no coincidan no es un error —P5 ya lo
    muestra como diferencia— y por eso el formulario no las confronta.
    """

    edificio = forms.ModelChoiceField(
        label="Edificio",
        queryset=Edificio.objects.none(),
        required=False,
        empty_label="Elegí el edificio",
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        help_text="Solo los edificios vinculados a esta institución.",
        error_messages={"required": "Elegí el edificio del sector."},
    )
    nombre = forms.CharField(
        label="Nombre",
        max_length=120,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Pabellón A"}),
        error_messages={"required": "El sector necesita un nombre."},
    )
    tipo = forms.ChoiceField(
        label="Tipo de sector",
        choices=Sector.Tipo.choices,
        initial=Sector.Tipo.HABITACION,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    perfil = forms.CharField(
        label="Perfil de la población",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "varones, mujeres, tránsito…"}),
    )
    capacidad = forms.IntegerField(
        label="Capacidad declarada",
        min_value=0,
        max_value=CAPACIDAD_DECLARADA_MAXIMA,
        initial=0,
        widget=forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 0, "max": CAPACIDAD_DECLARADA_MAXIMA}),
        help_text="La del legajo. La operativa se cuenta desde las plazas cargadas.",
    )
    condiciones_uso = forms.CharField(
        label="Condiciones de uso",
        required=False,
        widget=forms.Textarea(attrs={"class": INPUT_CLASS, "rows": 3, "placeholder": "Opcional"}),
    )
    activo = forms.BooleanField(
        label="Sector activo",
        required=False,
        initial=True,
        widget=SwitchInput,
        help_text="Un sector dado de baja deja de dibujarse en el mapa y de ofrecerse para ingresar.",
    )

    def __init__(self, *args, dispositivo, sector=None, **kwargs):
        """Con `sector`, es edición: el switch de baja existe solo ahí.

        En el alta el sector nace activo, y ofrecer «dar de baja» en el mismo formulario
        que lo crea sería una casilla que nadie toca.

        El edificio se elige entre los **vinculados al dispositivo** (el servicio lo vuelve a
        exigir) y es obligatorio en el alta. En la edición lo es mientras el sector quede activo
        (`clean`): un sector anterior al campo, sin edificio, lo pide al guardar, pero se lo puede
        dar de baja sin elegir uno.
        """

        super().__init__(*args, **kwargs)
        self.sector = sector
        if sector is not None and sector.capacidad > CAPACIDAD_DECLARADA_MAXIMA:
            # Un sector anterior al tope: sin `max`, para poder renombrarlo o darlo de baja sin
            # tocar la cifra. `clean_capacidad` solo deja pasar un valor mayor si no cambió.
            campo = self.fields["capacidad"]
            campo.max_value = None
            campo.validators = [v for v in campo.validators if not isinstance(v, MaxValueValidator)]
            campo.widget.attrs.pop("max", None)
        # Los inactivos no se ofrecen (Cambio 583); el propio del sector en edición queda, para poder guardarlo de baja.
        elegibles = Q(activo=True) | Q(pk=sector.edificio_id) if sector is not None else Q(activo=True)
        self.fields["edificio"].queryset = (
            Edificio.objects.filter(dispositivos=dispositivo).filter(elegibles).order_by("nombre", "pk")
        )
        if not self.fields["edificio"].queryset.exists():
            self.fields[
                "edificio"
            ].help_text = "Vinculá un edificio a la institución desde su ficha, con «Vincular edificio»."
        # El asterisco de `_field.html` sale de `required` o de `marca_requerido`: en la edición el campo no
        # es `required` (un sector de baja no lo necesita) pero se pide mientras quede activo.
        self.fields["edificio"].marca_requerido = True
        if sector is None:
            del self.fields["activo"]
            self.fields["edificio"].required = True
        elif not self.is_bound:
            for campo in ("nombre", "tipo", "perfil", "capacidad", "condiciones_uso", "activo"):
                self.initial.setdefault(campo, getattr(sector, campo))
            self.initial.setdefault("edificio", sector.edificio_id)

    def clean_capacidad(self):
        capacidad = self.cleaned_data["capacidad"]
        if capacidad > CAPACIDAD_DECLARADA_MAXIMA and (self.sector is None or capacidad != self.sector.capacidad):
            raise forms.ValidationError(f"La capacidad declarada va de 0 a {CAPACIDAD_DECLARADA_MAXIMA}.")
        return capacidad

    def clean(self):
        datos = super().clean()
        # `activo` no existe en el alta: ahí el sector nace activo y el edificio siempre se exige.
        queda_activo = datos.get("activo", True) if "activo" in self.fields else True
        if queda_activo and not datos.get("edificio") and "edificio" not in self.errors:
            self.add_error("edificio", "Elegí el edificio del sector.")
        return datos


class AgregarPlazasForm(forms.Form):
    """Lote de plazas de P5 («+ Agregar plazas»): a qué sector, cuántas y con qué código.

    Los tipos ofrecidos son los que el **tipo de institución** admite
    (`TipoDispositivo.tipos_plaza_admitidos`); con la lista vacía —«sin restricción
    declarada»— se ofrecen los tres. El servicio lo vuelve a exigir.
    """

    sector = forms.ModelChoiceField(
        label="Sector",
        queryset=None,
        empty_label="Elegí el sector",
        # P5 abre el modal sin recargar: el botón de cada sector vacío elige el suyo acá.
        widget=forms.Select(attrs={"class": INPUT_CLASS, "x-model": "sectorPlazas"}),
        error_messages={"required": "Elegí a qué sector agregar las plazas."},
    )
    cantidad = forms.IntegerField(
        label="Cantidad",
        min_value=1,
        max_value=TOPE_POR_LOTE,
        widget=forms.NumberInput(attrs={"class": INPUT_CLASS, "min": 1, "max": TOPE_POR_LOTE}),
        help_text=f"Hasta {TOPE_POR_LOTE} por vez.",
        error_messages={"required": "Indicá cuántas plazas agregar."},
    )
    tipo = forms.ChoiceField(
        label="Tipo de plaza",
        choices=Plaza.Tipo.choices,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
    )
    prefijo = forms.CharField(
        label="Prefijo del código",
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "A-"}),
        help_text="Opcional. El número va detrás, de a dos dígitos: con «A-», A-01, A-02…",
    )

    def __init__(self, *args, dispositivo, sectores, **kwargs):
        # Llega con P5 aunque se abra otro modal, y SectorForm y PlazaForm también tienen
        # `tipo`: sin prefijo se repetiría id_tipo.
        kwargs.setdefault("auto_id", "id_plazas_%s")
        super().__init__(*args, **kwargs)
        self.dispositivo = dispositivo
        # El label de Sector usa el código del dispositivo; cargarlo una vez evita
        # una consulta por opción cuando hay varios pabellones en el modal.
        self.fields["sector"].queryset = sectores.select_related("dispositivo")
        admitidos = dispositivo.tipo.tipos_de_plaza
        if admitidos:
            self.fields["tipo"].choices = [
                (valor, etiqueta) for valor, etiqueta in Plaza.Tipo.choices if valor in admitidos
            ]
        self.fields["tipo"].initial = self.fields["tipo"].choices[0][0]


class PlazaForm(forms.Form):
    """Identidad de la plaza; el estado operativo se cambia desde su acción propia."""

    codigo = forms.CharField(label="Código", max_length=50, widget=forms.TextInput(attrs={"class": INPUT_CLASS}))
    tipo = forms.ChoiceField(
        label="Tipo de plaza", choices=Plaza.Tipo.choices, widget=forms.Select(attrs={"class": INPUT_CLASS})
    )

    def __init__(self, *args, dispositivo, plaza, **kwargs):
        super().__init__(*args, **kwargs)
        admitidos = dispositivo.tipo.tipos_de_plaza
        if admitidos:
            self.fields["tipo"].choices = [
                (valor, etiqueta) for valor, etiqueta in Plaza.Tipo.choices if valor in admitidos
            ]
        if not self.is_bound:
            self.initial.update(codigo=plaza.codigo, tipo=plaza.tipo)


class EdificioForm(forms.Form):
    """Alta y edición del inmueble (P19 · sección «Edificios»).

    El domicilio va **normalizado**, cada parte en su campo: `Dispositivo.domicilio` es una
    línea libre que no se puede comparar entre las instituciones de un mismo predio, y el
    edificio es justo lo que las junta.
    """

    codigo = forms.CharField(
        label="Código del edificio",
        max_length=50,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "EDI-001"}),
        error_messages={"required": "El edificio necesita un código."},
    )
    nombre = forms.CharField(
        label="Nombre",
        max_length=200,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS, "placeholder": "Predio Av. Sarmiento"}),
        error_messages={"required": "El edificio necesita un nombre."},
    )
    calle = forms.CharField(
        label="Calle",
        max_length=160,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT_CLASS}),
    )
    numero = forms.CharField(
        label="Número", max_length=20, required=False, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    piso_departamento = forms.CharField(
        label="Piso/Departamento", max_length=40, required=False, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    # Como `DispositivoForm.localidad` (Cambio 343): el catálogo es lo que se elige y lo que un POST
    # puede mandar, y se guarda el **nombre** en el mismo CharField. Escrita a mano, la localidad
    # deja al edificio sin centroide en «Derivar» y fuera de los filtros por localidad.
    localidad = forms.ChoiceField(
        label="Localidad",
        required=False,
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={"invalid_choice": "Elegí una localidad del listado."},
    )
    provincia = forms.CharField(
        label="Provincia",
        max_length=120,
        required=False,
        initial="Chaco",
        widget=forms.TextInput(attrs={"class": INPUT_CLASS}),
    )
    codigo_postal = forms.CharField(
        label="Código postal", max_length=10, required=False, widget=forms.TextInput(attrs={"class": INPUT_CLASS})
    )
    # Cambio 493/520: el punto del inmueble, del Geocoder de Google o marcado en el mapa
    # (`components/_ubicacion_domicilio.html`). Es lo que lee la distancia de «Derivar» de Emergencia.
    latitud = forms.DecimalField(
        label="Latitud",
        required=False,
        max_digits=9,
        decimal_places=6,
        validators=VALIDADORES_LATITUD,
        widget=forms.NumberInput(attrs={"class": INPUT_CLASS, "step": "0.000001"}),
    )
    longitud = forms.DecimalField(
        label="Longitud",
        required=False,
        max_digits=9,
        decimal_places=6,
        validators=VALIDADORES_LONGITUD,
        widget=forms.NumberInput(attrs={"class": INPUT_CLASS, "step": "0.000001"}),
    )

    def __init__(self, *args, edificio=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.edificio = edificio
        self.fields["localidad"].choices = _opciones_de_localidad(edificio.localidad if edificio is not None else "")
        if edificio is not None and not self.is_bound:
            self.initial.setdefault("codigo", edificio.codigo)
            for campo in (*CAMPOS_EDIFICIO, *COORDENADAS_EDIFICIO):
                self.initial.setdefault(campo, getattr(edificio, campo))

    def clean(self):
        datos = super().clean()
        exigir_par(self)
        return datos


class VincularEdificioForm(forms.Form):
    """Predio compartido: sumar a esta institución un edificio que ya existe.

    El selector llega acotado por `edificios.edificios_vinculables`, que solo ofrece los
    del alcance del usuario: sin eso, el combo sería la lista de los inmuebles de todas
    las instituciones de la provincia.
    """

    edificio = forms.ModelChoiceField(
        label="Edificio",
        queryset=None,
        empty_label="Elegí un edificio",
        widget=forms.Select(attrs={"class": INPUT_CLASS}),
        error_messages={"required": "Elegí el edificio a vincular."},
        help_text="Solo los edificios de tu alcance que esta institución todavía no ocupa.",
    )

    def __init__(self, *args, edificios, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["edificio"].queryset = edificios


def formulario_edificio_para(dispositivo, edificio=None, data=None, files=None):
    """El formulario «Crear edificio» del tipo de ``dispositivo``, o ``None`` si el tipo no lo
    pide (Cambio 625). Con ``edificio`` precarga lo que **esa** institución ya respondió sobre
    él: en la edición y al volver a vincularse. Prefijo ``formulario``, como el de P3."""
    from programas.forms_dinamicos import formulario_del_diseno
    from programas.services.respuestas_dispositivo import (
        formulario_vigente,
        respuestas_edificio_guardadas,
        urls_archivos_edificio_guardados,
    )

    diseno = formulario_vigente(dispositivo.tipo_id, MomentoFormulario.CREAR_EDIFICIO)
    if diseno is None:
        return None
    # El archivo ya guardado vale como cargado («Ya cargado»): acá no se descarta.
    guardadas = respuestas_edificio_guardadas(edificio, dispositivo, diseno)
    # Sin nada guardado no hay archivo que enlazar: la consulta de los adjuntos se ahorra.
    urls = urls_archivos_edificio_guardados(edificio, dispositivo, diseno) if guardadas else {}
    return formulario_del_diseno(diseno, data, files, guardadas, urls_archivos=urls)
