from django import forms
from django.contrib.auth.models import Group, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.utils.text import slugify

from core import rbac
from core.dni import validar_dni_ingresado
from users.services.correo import MENSAJE_CAMPO_SIN_CORREO


def _normalize_groups_data(data):
    """
    Permite aceptar tanto 'groups' como 'groups[]' cuando el formulario se envía desde JS.
    Algunos frontends serializan listas como 'field[]', lo que hacía que Django ignorara el campo.
    """
    if not data:
        return data

    try:
        has_groups_key = "groups" in data
    except TypeError:
        return data

    if has_groups_key or "groups[]" not in data:
        return data

    if hasattr(data, "getlist") and hasattr(data, "setlist"):
        mutable_data = data.copy()
        mutable_data.setlist("groups", mutable_data.getlist("groups[]"))
        try:
            del mutable_data["groups[]"]
        except KeyError:
            pass
        return mutable_data

    mutable_data = data.copy()
    raw_value = mutable_data.pop("groups[]", [])
    if isinstance(raw_value, (list, tuple)):
        values = list(raw_value)
    else:
        values = [raw_value]
    mutable_data["groups"] = values
    return mutable_data


def _normalize_groups_args(args, kwargs):
    if args:
        first = _normalize_groups_data(args[0])
        if first is not args[0]:
            args = (first, *args[1:])
    elif kwargs.get("data") is not None:
        kwargs["data"] = _normalize_groups_data(kwargs["data"])
    return args, kwargs


_INPUT_ABM = "nodo-field"


def _agregar_campos_perfil_usuario(form):
    # RED-48: el DNI del usuario de backoffice también es un DNI. Era la **novena**
    # regla del repo —6 a 8 dígitos, escrita como regex, que es por donde el ratchet de
    # `len()` no la veía— y pasa a la única (`core.dni.dni_valido`). Sigue siendo
    # opcional (`required=False`): el Cambio 5 permite usuarios sin DNI. La
    # normalización y la regla de largo viven en `_validar_dni_perfil_usuario`, que es
    # el único lugar que puede comparar con lo que la fila ya tiene guardado.
    form.fields["dni"] = forms.CharField(
        required=False,
        label="DNI",
        widget=forms.TextInput(attrs={"class": _INPUT_ABM, "placeholder": "Ingrese el DNI", "inputmode": "numeric"}),
    )
    form.fields["telefono"] = forms.CharField(
        required=False,
        max_length=30,
        label="Teléfono",
        widget=forms.TextInput(attrs={"class": _INPUT_ABM, "placeholder": "Ingrese el teléfono", "type": "tel"}),
    )
    form.fields["institucion"] = forms.CharField(
        required=False,
        max_length=255,
        label="Institución",
        widget=forms.TextInput(attrs={"class": _INPUT_ABM, "placeholder": "Ingrese la institución"}),
    )
    form.fields["observacion"] = forms.CharField(
        required=False,
        label="Observación",
        widget=forms.Textarea(attrs={"class": _INPUT_ABM, "placeholder": "Ingrese una observación", "rows": 3}),
    )

    if form.instance and form.instance.pk:
        perfil = getattr(form.instance, "profile", None)
        if perfil is not None:
            for campo in ("dni", "telefono", "institucion", "observacion"):
                form.fields[campo].initial = getattr(perfil, campo, "") or ""


CAMPOS_PERFIL = ("dni", "telefono", "institucion", "observacion")


def _cargar_segmentos_del_territorial(form):
    """Precarga el selector múltiple y arma los segmentos que el operador solo ve.

    ``initial`` = los segmentos del territorial dentro del alcance del operador
    (las opciones del campo). ``segmentos_ajenos`` = los que quedan fuera (de otro
    gestor, o inactivos): se muestran en solo lectura y el escritor los conserva.
    """
    from programas.models import Segmento

    propios = list(form.instance.segmentos_territoriales.order_by("pk").values_list("segmento_id", flat=True))
    en_alcance = set(form.fields["segmentos_territoriales"].queryset.values_list("pk", flat=True))
    form.fields["segmentos_territoriales"].initial = [pk for pk in propios if pk in en_alcance]
    ajenos = [pk for pk in propios if pk not in en_alcance]
    form.segmentos_ajenos = list(Segmento.objects.filter(pk__in=ajenos).order_by("nombre")) if ajenos else []


def _aviso_no_dueno(territorial):
    """Texto del aviso cuando el operador no es el dueño del territorial compartido."""
    from programas.models import AsignacionTerritorial

    dueno = (
        AsignacionTerritorial.objects.filter(territorial=territorial, segmento__eliminado_en__isnull=True)
        .select_related("segmento")
        .order_by("pk")
        .first()
    )
    nombre = dueno.segmento.nombre if dueno else "su segmento"
    return (
        "Este territorial también trabaja en otros segmentos; sus datos los administra "
        f"el coordinador de {nombre} o el administrador del programa."
    )


#: Lo que dice el ABM cuando el DNI ya es de otro usuario. El alta rápida del territorial
#: lo reconoce para mandar a la persona al buscador.
MENSAJE_DNI_DUPLICADO = "Ya existe un usuario registrado con este DNI."


def _dni_guardado_del_perfil(instancia):
    """El DNI que la fila ya tiene, o ``None`` si es un alta o no hay perfil.

    Se lee de la base y no de `instancia.profile`: la relación puede venir cacheada de
    antes de que el perfil existiera, y entonces el legacy no se reconocería.
    """
    from users.models import Profile

    if not (instancia and instancia.pk):
        return None
    return Profile.objects.filter(user=instancia).values_list("dni", flat=True).first()


def _validar_dni_perfil_usuario(form):
    """Normaliza el DNI del perfil, lo valida y comprueba que no esté repetido.

    **Normalizar es obligatorio, no cosmético** (RED-48, ronda 3): `Profile.dni` es un
    `CharField(max_length=8)`, así que guardar `12.345.678` crudo —diez caracteres—
    muere en MariaDB y MySQL con un `DataError (1406, "Data too long for column 'dni'")`,
    que es un **500**. En SQLite el `max_length` no se aplica y no se ve; lo mide
    `users/tests/test_dni_usuario_motor_real.py` contra los dos motores.

    La regla de largo se exige **solo si el DNI cambia o es un alta**, igual que en
    `CiudadanoForm.clean_dni`: exigirla siempre dejaba inmodificable a cualquier usuario
    con un DNI legacy de 6 dígitos —no se podía ni cambiarle el rol ni el correo—.
    """
    from users.models import Profile

    crudo = form.cleaned_data.get("dni")
    dni = None
    anterior = _dni_guardado_del_perfil(form.instance)
    # Opcional: sin nada escrito no se juzga. «abc» ya no se guarda como «sin DNI» en silencio (#1441).
    if str(crudo or "").strip():
        try:
            dni = validar_dni_ingresado(crudo, anterior=anterior) or None
        except ValidationError as error:
            # Inválido: se informa ese error y no se busca un duplicado de un número que nadie escribió.
            form.add_error("dni", error)
            form.cleaned_data["dni"] = None
            return
    duplicado = Profile.objects.filter(dni=dni) if dni else Profile.objects.none()
    if form.instance and form.instance.pk:
        duplicado = duplicado.exclude(user=form.instance)
    if duplicado.exists():
        form.add_error("dni", MENSAJE_DNI_DUPLICADO)
    form.cleaned_data["dni"] = dni


def _agregar_campo_segmento_territorial(form, operador=None):
    """Suma el campo ``segmentos_territoriales`` (Becas) al form del ABM.

    Es obligatorio (al menos uno, sobre el conjunto final) cuando el usuario tiene
    tildado un rol que otorga ``becas.campo``. Se agrega en runtime para no importar
    ``programas`` al cargar el módulo. El alcance lo fija
    ``segmentos_asignables_territorial``: un gestor elige entre los segmentos que
    gestiona; un admin de programa, entre todos los activos.
    """
    from programas.services.autorizacion import grupos_territoriales_becas, segmentos_asignables_territorial

    form.fields["segmentos_territoriales"] = forms.ModelMultipleChoiceField(
        queryset=segmentos_asignables_territorial(operador),
        required=False,
        label="Segmentos asignados (Becas)",
        widget=forms.CheckboxSelectMultiple,
        help_text="Define de qué segmentos recibe relevamientos el territorial.",
    )
    form.segmentos_ajenos = []
    form.grupos_territoriales_ids = [str(pk) for pk in grupos_territoriales_becas().values_list("id", flat=True)]


def _validar_segmento_territorial(form):
    """Regla del ABM: rol territorial tildado → al menos un segmento.

    Se calcula sobre el conjunto FINAL: las asignaciones que quedan fuera del
    alcance del operador (otros gestores, segmentos inactivos) se conservan, más
    lo que elige. Sin rol territorial el campo se descarta (el servicio conserva
    la asignación existente solo si el usuario mantiene el rol por fuera del
    alcance del operador; si lo pierde, la borra).
    """
    cleaned = form.cleaned_data
    ids = set(getattr(form, "grupos_territoriales_ids", []))
    es_territorial = any(str(g.id) in ids for g in (cleaned.get("groups") or []))
    elegidos = list(cleaned.get("segmentos_territoriales") or [])
    conservadas = False
    if es_territorial and form.instance and form.instance.pk and "segmentos_territoriales" in form.fields:
        conservadas = form.instance.segmentos_territoriales.exclude(
            segmento__in=form.fields["segmentos_territoriales"].queryset.values("pk")
        ).exists()
    if es_territorial and not elegidos and not conservadas:
        form.add_error(
            "segmentos_territoriales",
            "Seleccioná al menos un segmento: es obligatorio para el rol territorial.",
        )
    if not es_territorial:
        cleaned["segmentos_territoriales"] = []
    # Lo que le pasa el form al escritor: ``None`` = no tocar las asignaciones (el
    # rol territorial no está tildado); lista, aunque sea vacía = el operador
    # decidió, y el escritor aplica la diferencia sobre SU alcance (vaciar la lista
    # con asignaciones ajenas conservadas quita solo las suyas).
    cleaned["segmentos_territoriales_elegidos"] = elegidos if es_territorial else None
    return cleaned


def _agregar_campos_jerarquia_becas(form):
    from programas.services.autorizacion import (
        grupos_referentes_becas,
        usuarios_coordinadores_becas,
    )

    form.fields["coordinador_referente"] = forms.ModelChoiceField(
        queryset=usuarios_coordinadores_becas(),
        required=False,
        label="Coordinador del Referente",
        empty_label="Seleccioná…",
        widget=forms.Select(attrs={"class": _INPUT_ABM}),
    )
    from users.presentation import etiqueta_usuario

    form.fields["coordinador_referente"].queryset = form.fields["coordinador_referente"].queryset.select_related(
        "profile"
    )
    form.fields["coordinador_referente"].label_from_instance = etiqueta_usuario
    form.grupos_referentes_ids = set(grupos_referentes_becas().values_list("id", flat=True))


def _validar_jerarquia_becas(form):
    cleaned = form.cleaned_data
    grupos = {g.id for g in (cleaned.get("groups") or [])}
    es_referente = bool(grupos & getattr(form, "grupos_referentes_ids", set()))
    if es_referente and not cleaned.get("coordinador_referente"):
        form.add_error("coordinador_referente", "Seleccioná el Coordinador del Referente.")
    if not es_referente:
        cleaned["coordinador_referente"] = None
    return cleaned


def _validar_clave_tipeada(form):
    """G1b-08: la clave que tipea un operador pasa por los mismos validadores.

    `AUTH_PASSWORD_VALIDATORS` se aplicaba en el cambio de clave del propio
    usuario y en el alta masiva por CSV, pero no acá: por el ABM entraba
    `123` sin una sola objeción. Vacío = «no cambiar», así que no valida nada.
    """
    clave = form.cleaned_data.get("password")
    if not clave:
        return
    try:
        validate_password(clave, form.instance)
    except ValidationError as exc:
        form.add_error("password", exc)


def _validar_correo_de_entrega(form, *, exigir_clave=True, grupos=None):
    """Cómo le llega la clave a quien se está dando de alta (G1b-08 + D-26).

    Para un usuario de **backoffice** hay dos vías y el formulario elige una: con
    correo, la clave la genera el sistema y viaja en el mensaje (RN-C1); sin
    correo, la tipea el operador y se la entrega por otro canal, y como la conoce
    vale un solo ingreso (`_marcar_cambio_obligatorio`).

    Para un usuario **de campo** esa segunda vía no existe. «Vale un solo ingreso»
    se apoya en que el backoffice le pida cambiarla al entrar, y a él el backoffice
    no le pide nada: el login web lo rechaza (``territorial_mobile_only``).
    Desde el Cambio 407 el login de token de la app sí cobra ``debe_cambiar_contrasena``
    (403 hasta cambiar la clave), pero el cambio se hace por el enlace: la clave que
    tipeó el operador no le serviría de nada, y D-26 (b) la reemplaza por el link de reseteo. El link viaja por correo, así que acá
    el correo es obligatorio: es la única forma de entregarle una clave que después
    el operador no conozca.

    ``exigir_clave`` y ``grupos`` existen para la **edición**: ahí la segunda regla
    no aplica —la cuenta ya tiene clave y el campo vacío significa «no la cambies»—
    y los roles con los que queda no son solo los tildados
    (ver `_validar_correo_de_entrega_al_editar`).
    """
    if form.cleaned_data.get("email"):
        return
    if grupos is None:
        grupos = form.cleaned_data.get("groups") or []
    if rbac.roles_solo_campo(grupos):
        form.add_error("email", MENSAJE_CAMPO_SIN_CORREO)
        return
    if not exigir_clave:
        return
    # Sin correo no hay forma de entregarle una clave generada: la tiene que
    # poner el operador acá.
    if not form.cleaned_data.get("password"):
        form.add_error(
            "password",
            "Sin correo informado, la contraseña es obligatoria: el sistema no puede enviársela.",
        )


def _validar_correo_de_entrega_al_editar(form):
    """La misma puerta de D-26 (b), pero en la edición y solo sobre la transición.

    El alta ya no deja crear un usuario de campo sin correo, y sin esto la edición
    seguía siendo el camino de atrás: se daba de alta un usuario **mixto** sin
    correo (legítimo: tiene otra capacidad, así que el backoffice le va a pedir
    cambiar la clave al entrar) y después se lo editaba destildándole el rol que no
    era de campo. Quedaba exactamente el estado que D-26 cerró —solo-campo, sin
    correo, con la clave que tipeó el operador y vigente para siempre—, pero por la
    otra pantalla.

    Se mira la **transición**, no el estado final: los territoriales sin correo que
    ya existen —los que se crearon antes de este cambio— se tienen que poder seguir
    editando, o quedarían congelados hasta que alguien les cargue un correo. Lo que
    se rechaza es *llegar* a solo-campo sin correo desde una cuenta que no lo
    estaba.

    Y los roles con los que la cuenta **queda** no son los tildados: se calculan
    como los calcula el guardado (`UsuariosAdminService._sync_related_data`), porque
    un admin de programa no ve ni toca los roles fuera de su alcance y mirar solo lo
    tildado leería como «de campo» a un usuario que conserva un rol de otro programa.
    """
    instancia = form.instance
    if instancia is None or not instancia.pk:
        _validar_correo_de_entrega(form, exigir_clave=False)
        return
    actuales = list(instancia.groups.all())
    resultantes, _alcance = _roles_resultantes(form)
    if not instancia.email and rbac.roles_solo_campo(actuales):
        # Ya estaba así: la edición sin tocar la clave tiene que poder guardarse. Pero si el operador
        # tipea una clave, la conoce, y a un usuario de campo la clave solo se le entrega por enlace
        # (Cambio 407, decisión del PM 30/10/2026): sin correo no hay forma de dársela. Se mira con
        # qué roles **queda**: una promoción a backoffice en el mismo guardado ya no es de campo.
        if (
            form.cleaned_data.get("password")
            and not form.cleaned_data.get("email")
            and rbac.roles_solo_campo(resultantes)
        ):
            form.add_error("email", MENSAJE_CAMPO_SIN_CORREO)
        return
    _validar_correo_de_entrega(form, exigir_clave=False, grupos=resultantes)


def _roles_resultantes(form):
    """``(roles con los que la cuenta queda al guardar, alcance del operador)``.

    Se calculan como los calcula el guardado (`UsuariosAdminService._sync_related_data`):
    un operador no global solo toca los roles de su alcance, y los demás que el usuario
    ya tenía se conservan aunque no los vea. ``alcance`` es ``None`` para el admin
    global (o sin operador), que reemplaza el conjunto entero. Se memoiza en el form:
    lo piden dos validaciones y ``alcance_roles_ids`` consulta.
    """
    if hasattr(form, "_roles_resultantes_memo"):
        return form._roles_resultantes_memo
    from users.selectors.usuarios import alcance_roles_ids

    operador = getattr(form, "operador", None)
    alcance = alcance_roles_ids(operador) if operador is not None else None
    seleccionados = list(form.cleaned_data.get("groups") or [])
    instancia = form.instance
    if alcance is None:
        resultantes = seleccionados
    elif instancia is not None and instancia.pk:
        actuales = list(instancia.groups.all())
        resultantes = [g for g in actuales if g.id not in alcance] + [g for g in seleccionados if g.id in alcance]
    else:
        resultantes = [g for g in seleccionados if g.id in alcance]
    form._roles_resultantes_memo = (resultantes, alcance)
    return form._roles_resultantes_memo


def _validar_roles_becas_sin_pisarse(form):
    """Cambio 333: los roles de un usuario no se pisan en su alcance de Becas.

    Se valida el conjunto **final** —incluidos los roles que el operador no ve y que
    el guardado conserva—, así que combinar uno visible con uno oculto tampoco pasa.
    Un usuario que ya tenía el conflicto queda marcado al editarlo hasta resolverlo.
    """
    from programas.services.autorizacion import errores_roles_becas_que_se_pisan

    if "groups" in form.errors:
        return
    resultantes, alcance = _roles_resultantes(form)
    for error in errores_roles_becas_que_se_pisan(resultantes, visibles=alcance):
        form.add_error("groups", error)


def _validar_al_menos_un_rol(form):
    """G1b-05: un operador no global no deja la cuenta activa y sin ningún rol.

    Destildar el único rol era el camino natural de «sacar a alguien del
    programa», y dejaba una cuenta **viva** —el login sigue siendo válido y
    `/inicio/` contesta 200— que además **desaparecía** del listado del admin que
    la dejó así, porque ese listado filtra por rol de sus programas: ni
    reactivarla ni desactivarla.

    El admin global no queda alcanzado: a él la cuenta sin roles no se le
    esconde, y es quien tiene que poder dejarla en ese estado si hace falta.
    """
    operador = getattr(form, "operador", None)
    if operador is None or operador.is_superuser or rbac.puede(operador, "usuario.administrar"):
        return
    seleccionados = list(form.cleaned_data.get("groups") or [])
    if seleccionados:
        return
    # En la edición, el guardado es acotado: los roles de fuera del alcance del
    # operador quedan intactos y la cuenta no queda huérfana.
    if form.instance and form.instance.pk:
        alcance = set(_roles_asignables_queryset(operador).values_list("id", flat=True))
        if form.instance.groups.exclude(id__in=alcance).exists():
            return
    form.add_error(
        "groups",
        "Seleccioná al menos un rol: una cuenta sin roles queda activa y fuera de tu listado. "
        "Para sacarle el acceso, desactivá el usuario.",
    )


MENSAJE_ROLES_PROPIOS = "No podés cambiar tus propios roles."
MENSAJE_ROL_ADMINISTRADOR = "Solo un Administrador puede asignar o quitar el rol Administrador."
AYUDA_ROLES_PROPIOS = "Tus roles los cambia otro administrador."


def _rechazar_roles(form, mensaje):
    """Rechaza el guardado: error en el campo y mensaje para el toast (lo emite la vista)."""
    form.rechazo_roles = mensaje
    form._errors.pop("groups", None)  # sin el «opción inválida» de Django encima
    form.add_error("groups", mensaje)


def _validar_roles_sensibles(form):
    """#1114: nadie se cambia sus roles y el Administrador no lo reparte cualquiera.

    Se mira lo que **llegó en el POST**, no lo que quedó en ``cleaned_data``: un campo
    deshabilitado ignora el POST y el combo recortado lo rechaza como opción inválida, y en
    los dos casos el operador no se enteraría de por qué. El servicio hace valer lo mismo
    aunque este formulario no se use.
    """
    operador = getattr(form, "operador", None)
    if operador is None or not hasattr(form.data, "getlist"):
        return
    from users.selectors.usuarios import puede_repartir_administrador, rol_administrador, roles_propios_bloqueados

    enviados = {str(valor) for valor in form.data.getlist(form.add_prefix("groups")) if valor}
    instancia = form.instance if form.instance and form.instance.pk else None
    if instancia is not None and roles_propios_bloqueados(operador, instancia):
        actuales = {str(pk) for pk in instancia.groups.values_list("id", flat=True)}
        if enviados and enviados != actuales:
            _rechazar_roles(form, MENSAJE_ROLES_PROPIOS)
        return
    if enviados and not puede_repartir_administrador(operador):
        administrador = rol_administrador()
        if administrador is not None and str(administrador.pk) in enviados:
            _rechazar_roles(form, MENSAJE_ROL_ADMINISTRADOR)


def _capacidades_prefetcheadas(group):
    """Códigos de capacidad del rol usando los permisos ya traídos por el prefetch."""
    codenames = {p.codename for p in group.permissions.all()}
    return [c for c in rbac.codigos_de_capacidad() if rbac.codename_de(c) in codenames]


def _roles_asignables_queryset(operador=None):
    """Roles asignables a usuarios del backoffice: activos y NO de categoría Portal.

    El marcador ``Ciudadanos`` (identidad del portal) no es un rol de backoffice:
    asignárselo a un operador lo expulsaría al portal y rompería su sesión.

    Si ``operador`` es un **admin de programa** (no global), se acota a los roles
    de los programas que administra; un admin global (o sin operador) ve todos.
    """
    qs = Group.objects.filter(meta__activo=True).exclude(meta__categoria=rbac.CATEGORIA_PORTAL).order_by("name")
    if operador is None:
        return qs
    if operador.is_superuser or rbac.puede(operador, "usuario.administrar"):
        from users.selectors.usuarios import puede_repartir_administrador

        # #1114: el Administrador lo reparte solo el superusuario o quien ya lo tiene.
        if puede_repartir_administrador(operador):
            return qs
        return qs.exclude(meta__clave=rbac.CLAVE_ROL_ADMINISTRADOR)
    from users.selectors.usuarios import es_gestor_territorial

    if es_gestor_territorial(operador):
        from programas.services.autorizacion import grupos_territoriales_becas

        return qs.filter(pk__in=grupos_territoriales_becas())
    # Es el combo de Roles del ABM de Usuarios: lo acota quién administra los
    # USUARIOS del programa, no quién administra sus roles.
    from users.selectors.roles import programas_administrables_usuarios

    candidatos = qs.filter(meta__programa__in=programas_administrables_usuarios(operador))
    # G1b-02: un rol es un paquete de capacidades. Los que otorgan la administración del
    # programa —o la del sistema— quedan fuera del combo: si no, asignarse el rol de al
    # lado era la forma corta de darse lo que el ABM de Roles no deja tildar.
    permitidos = {
        group.pk
        for group in candidatos.select_related("meta", "meta__programa").prefetch_related("permissions")
        if rbac.puede_asignar_capacidades(
            getattr(getattr(group, "meta", None), "programa", None),
            _capacidades_prefetcheadas(group),
        )
    }
    return qs.filter(pk__in=permitidos)


_SIN_CATEGORIA = "Sin categoría"
_SIN_PROGRAMA = "Sin programa"


def _ambito_de(meta):
    """Solapa a la que pertenece un rol.

    Un rol de alcance ``Programa`` va a la solapa de **su programa**; el resto, a la de la
    etiqueta de su alcance («Global»).
    """
    categoria = getattr(meta, "categoria", "") or _SIN_CATEGORIA
    if categoria != rbac.CATEGORIA_PROGRAMA:
        return rbac.ETIQUETAS_CATEGORIA.get(categoria, categoria)
    return getattr(getattr(meta, "programa", None), "nombre", "") or _SIN_PROGRAMA


def _orden_de_ambitos(ambitos):
    """«Global» primero, después los programas alfabéticos, y los huérfanos al final."""
    canonicas = [rbac.ETIQUETAS_CATEGORIA[rbac.CATEGORIA_BACKOFFICE]]
    colas = (_SIN_CATEGORIA, _SIN_PROGRAMA)
    orden = [a for a in canonicas if a in ambitos]
    orden += sorted(a for a in ambitos if a not in canonicas and a not in colas)
    orden += [a for a in colas if a in ambitos]
    return orden


def _ids_unicos(labels):
    """``{label: id}`` con el slug del label, desambiguando choques (ej. "Ñachec"/"Nachec")."""
    ids, usados = {}, set()
    for label in labels:
        base = slugify(label) or "otros"
        candidato, n = base, 2
        while candidato in usados:
            candidato, n = f"{base}-{n}", n + 1
        usados.add(candidato)
        ids[label] = candidato
    return ids


class RolesPorAmbitoMixin:
    """Expone los roles asignables agrupados por ámbito para el panel del ABM.

    El campo sigue siendo ``groups`` (``ModelMultipleChoiceField``): el panel
    renderiza checkboxes ``name="groups"`` y la validación no cambia. El árbol se
    arma en el render (no en ``__init__``) para reflejar lo tildado en un POST
    inválido y no pagar la query cuando el form no se muestra.
    """

    def mensaje_roles_se_pisan(self):
        """Texto del aviso del selector: el mismo que el error del servidor (Cambio 333)."""
        from programas.services.autorizacion import MENSAJE_ROLES_SE_PISAN

        return MENSAJE_ROLES_SE_PISAN

    def _roles_seleccionados_ids(self):
        """Ids (str) tildados: del POST si está bound, del initial si no."""
        valor = self["groups"].value() or []
        if not isinstance(valor, (list, tuple, set)):
            valor = [valor]
        return {str(getattr(v, "pk", v)) for v in valor}

    def roles_por_ambito(self):
        """``[{"id", "label", "total", "roles": [...]}]``, una solapa por ámbito.

        Un ámbito es el alcance global (solapa «Global») o un **programa**
        (Becas, Dispositivos, …). Los roles de categoría ``Programa`` se listan en la
        solapa de su programa, no en una solapa "Programa" con tarjetas adentro: así
        cada solapa es un nivel único y "Becas" no aparece dos veces (ver
        :func:`_ambito_de`). Cada solapa trae su lista plana de roles ordenada por
        nombre.
        """
        from programas.services.autorizacion import alcances_becas_de_roles

        seleccionados = self._roles_seleccionados_ids()
        territoriales = set(getattr(self, "grupos_territoriales_ids", []))
        roles = list(self.fields["groups"].queryset.select_related("meta", "meta__programa"))
        # Cambio 333: el tipo de alcance en Becas viaja en la opción para que el
        # selector frene en el momento la combinación que el servidor rechaza.
        alcances = alcances_becas_de_roles(roles)

        por_ambito = {}
        for grupo in sorted(roles, key=lambda g: g.name.lower()):
            meta = getattr(grupo, "meta", None)
            por_ambito.setdefault(_ambito_de(meta), []).append(
                {
                    "id": str(grupo.pk),
                    "input_id": f"rol-{grupo.pk}",
                    "nombre": grupo.name,
                    "descripcion": getattr(meta, "descripcion", "") or "",
                    "checked": str(grupo.pk) in seleccionados,
                    "inactivo": meta is not None and not meta.activo,
                    "territorial": str(grupo.pk) in territoriales,
                    "alcance_becas": alcances.get(grupo.pk, ""),
                }
            )

        orden = _orden_de_ambitos(por_ambito)
        ids = _ids_unicos(orden)
        return [
            {
                "id": ids[ambito],
                "label": ambito,
                "total": len(por_ambito[ambito]),
                "roles": por_ambito[ambito],
            }
            for ambito in orden
        ]


class UserCreationForm(RolesPorAmbitoMixin, forms.ModelForm):
    # Con correo informado la clave la genera el sistema y viaja en el mensaje
    # (RN-C1 del análisis #236), así que este campo queda solo para el usuario sin
    # correo, que sigue recibiendo su clave por otra vía (RN-C3).
    password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "class": "nodo-field",
                "placeholder": "Solo si el usuario no tiene correo",
            }
        ),
        label="Contraseña",
        required=False,
        help_text=(
            "Con correo informado no hace falta: el sistema genera una clave provisoria y se la envía al usuario."
        ),
    )
    groups = forms.ModelMultipleChoiceField(
        queryset=_roles_asignables_queryset(),
        required=False,
        widget=forms.SelectMultiple(
            attrs={
                "class": "nodo-field",
                "id": "id_groups",
                "size": "4",
            }
        ),
        label="Roles",
    )

    class Meta:
        model = User
        fields = [
            "username",
            "email",
            "password",
            "groups",
            "last_name",
            "first_name",
        ]
        widgets = {
            "username": forms.TextInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el nombre de usuario",
                }
            ),
            "email": forms.EmailInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el email",
                }
            ),
            "first_name": forms.TextInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el nombre",
                }
            ),
            "last_name": forms.TextInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el apellido",
                }
            ),
        }

    def __init__(self, *args, operador=None, roles_acotados=None, **kwargs):
        """``roles_acotados``: queryset de roles que **reemplaza** al del operador.

        Lo pasa el alta de agentes de Dispositivos (``inspeccion.agente.crear``): quien la tiene
        no administra los usuarios de ningún programa, así que la regla general le daría un combo
        vacío, y ensancharla le abriría roles de más. Con esto el único rol asignable es el que
        la vista resolvió por clave; el resto de las reglas del formulario no cambia.
        """
        args, kwargs = _normalize_groups_args(args, kwargs)
        super().__init__(*args, **kwargs)
        self.operador = operador
        if roles_acotados is not None:
            self.fields["groups"].queryset = roles_acotados
        else:
            self.fields["groups"].queryset = _roles_asignables_queryset(operador)
        _agregar_campos_perfil_usuario(self)
        _agregar_campo_segmento_territorial(self, operador)
        _agregar_campos_jerarquia_becas(self)

    def clean(self):
        super().clean()
        _validar_dni_perfil_usuario(self)
        _validar_segmento_territorial(self)
        _validar_clave_tipeada(self)
        _validar_roles_sensibles(self)
        _validar_al_menos_un_rol(self)
        _validar_roles_becas_sin_pisarse(self)
        _validar_correo_de_entrega(self)
        return _validar_jerarquia_becas(self)


class CustomUserChangeForm(RolesPorAmbitoMixin, forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "class": "nodo-field",
                "placeholder": "Dejar en blanco para no cambiar",
            }
        ),
        label="Contraseña (dejar en blanco para no cambiarla)",
        required=False,
    )
    groups = forms.ModelMultipleChoiceField(
        queryset=_roles_asignables_queryset(),
        required=False,
        widget=forms.SelectMultiple(
            attrs={
                "class": "nodo-field",
                "id": "id_groups_edit",
                "size": "4",
            }
        ),
        label="Roles",
    )

    class Meta:
        model = User
        fields = [
            "username",
            "email",
            "password",
            "groups",
            "last_name",
            "first_name",
        ]
        widgets = {
            "username": forms.TextInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el nombre de usuario",
                }
            ),
            "email": forms.EmailInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el email",
                }
            ),
            "first_name": forms.TextInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el nombre",
                }
            ),
            "last_name": forms.TextInput(
                attrs={
                    "class": "nodo-field",
                    "placeholder": "Ingrese el apellido",
                }
            ),
        }

    def __init__(self, *args, operador=None, **kwargs):
        args, kwargs = _normalize_groups_args(args, kwargs)
        super().__init__(*args, **kwargs)
        self.operador = operador
        from users.selectors.usuarios import puede_repartir_administrador, roles_propios_bloqueados

        es_global = operador is None or operador.is_superuser or rbac.puede(operador, "usuario.administrar")
        asignables = _roles_asignables_queryset(operador)
        # Admin global: incluye los roles ya asignados (aunque estén inactivos)
        # para no perder asignaciones al editar. Admin de programa: NO se unen los
        # roles fuera de su alcance (no debe verlos ni tocarlos); igual se
        # preservan en el guardado scoped del servicio.
        if es_global and self.instance and self.instance.pk:
            propios = self.instance.groups.all()
            if not puede_repartir_administrador(operador):
                # #1114: el Administrador de otro no aparece en el combo; el servicio lo preserva.
                propios = propios.exclude(meta__clave=rbac.CLAVE_ROL_ADMINISTRADOR)
            asignables = (asignables | propios).distinct()
        self.roles_solo_lectura = False
        if self.instance and self.instance.pk and roles_propios_bloqueados(operador, self.instance):
            # #1114: en su propia ficha los roles se ven pero no se tocan. Deshabilitado, Django
            # ignora el POST; el servicio y `_validar_roles_sensibles` lo hacen valer igual.
            asignables = Group.objects.filter(
                pk__in=list(asignables.values_list("pk", flat=True))
                + list(self.instance.groups.values_list("pk", flat=True))
            ).order_by("name")
            self.roles_solo_lectura = True
            self.fields["groups"].disabled = True
            self.fields["groups"].help_text = AYUDA_ROLES_PROPIOS
        self.fields["groups"].queryset = asignables
        self._original_password_hash = self.instance.password
        self.fields["password"].initial = ""
        # SEC-03: si el usuario tiene roles fuera del alcance del operador, sus
        # credenciales no se tocan desde acá (los roles en alcance sí). Deshabilitar
        # el campo hace que Django ignore lo que venga en el POST y use el valor
        # actual, así el bloqueo no depende de que el navegador respete el atributo.
        from users.selectors.usuarios import puede_gestionar_credenciales

        self.credenciales_editables = puede_gestionar_credenciales(operador, self.instance)
        if not self.credenciales_editables:
            aviso = "Solo lo puede cambiar quien administre todos los roles de este usuario."
            for nombre in ("username", "email", "password"):
                self.fields[nombre].disabled = True
                self.fields[nombre].help_text = aviso
        _agregar_campos_perfil_usuario(self)
        _agregar_campo_segmento_territorial(self, operador)
        _agregar_campos_jerarquia_becas(self)
        if self.instance and self.instance.pk:
            _cargar_segmentos_del_territorial(self)
            # Territorial compartido cuyo dueño es de otro gestor: solo edita SUS
            # segmentos. El servicio lo hace valer igual (no depende de este form);
            # deshabilitar los campos evita que el POST los pise y los muestra fijos.
            from users.selectors.usuarios import solo_gestiona_segmentos

            self.solo_segmentos = solo_gestiona_segmentos(operador, self.instance)
            self.aviso_no_dueno = ""
            if self.solo_segmentos:
                # El aviso lo dibuja el template una sola vez: sin repetir el texto
                # como ayuda de cada campo deshabilitado.
                self.aviso_no_dueno = _aviso_no_dueno(self.instance)
                for nombre in ("username", "email", "password", "first_name", "last_name", "groups") + CAMPOS_PERFIL:
                    self.fields[nombre].disabled = True
                    self.fields[nombre].help_text = ""
            try:
                referente = self.instance.asignacion_referente
                self.fields["coordinador_referente"].initial = referente.coordinador_id
            except ObjectDoesNotExist:
                pass

    def clean(self):
        super().clean()
        _validar_dni_perfil_usuario(self)
        _validar_segmento_territorial(self)
        _validar_clave_tipeada(self)
        _validar_roles_sensibles(self)
        _validar_al_menos_un_rol(self)
        _validar_roles_becas_sin_pisarse(self)
        _validar_correo_de_entrega_al_editar(self)
        return _validar_jerarquia_becas(self)
