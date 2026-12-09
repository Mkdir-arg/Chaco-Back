"""Alta y edición de la capacidad instalada: edificio, sectores y plazas (carril C5 · P5 y P19).

Las acciones que P5 ofrece en su encabezado («Nuevo sector», «+ Agregar plazas») y en el
de cada sector («Editar sector»), más el edificio de la sección «Edificios» de P4/P19.
Todas mutan, así que son **solo POST con CSRF**; los modales que las disparan los abre un
parámetro GET sobre la pantalla que ya existe y los arma el servidor, que es la variante
del arquetipo Modal que P21 sentó y P5 ya usa para las acciones de una plaza. Los de las dos
altas de P5 son la excepción: no dependen de un registro, llegan con la pantalla y los abre
el botón.

Reparto de responsabilidades: la capacidad en el programa la exige el mixin; el alcance al
dispositivo, una compuerta acá, **antes** de mirar el sector, el edificio o el formulario
—si no, quien no opera el dispositivo recibiría 404 con un id inexistente y otra cosa con
uno ajeno, y podría distinguirlos—; y la regla de fondo vuelve a exigirla el servicio, que
relee con la fila bloqueada.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View

from programas.forms_dispositivos import (
    AgregarPlazasForm,
    EdificioForm,
    PlazaForm,
    SectorForm,
    VincularEdificioForm,
    formulario_edificio_para,
)
from programas.mixins_dispositivos import DispositivoProgramaPermissionMixin
from programas.models import Edificio, Plaza, Sector
from programas.selectors.capacidad_dispositivo import edificios_vinculables
from programas.services.dispositivos import dispositivos_en_alcance, q_edificios_en_alcance
from programas.services.edificios import (
    CAP_EDITAR,
    crear_edificio,
    desvincular_edificio,
    editar_edificio,
    vincular_edificio,
)
from programas.services.plazas import (
    agregar_plazas,
    crear_sector,
    dar_de_baja_plaza,
    editar_plaza,
    editar_sector,
    reactivar_plaza,
    reactivar_sector,
)
from programas.services.sectores_plazas import url_vuelta_a_sectores
from programas.views.ajax_utils import ajax_redirect, errores_del_servicio, is_ajax, rechazar

#: Adónde vuelve cada familia de acciones. Las de sectores y plazas, al mapa (P5); las del
#: edificio, al detalle abierto en su solapa (P4/P19). Se arman con `reverse`: ningún
#: parámetro que llegue en el POST puede mandar al usuario afuera.
SOLAPA_INFRAESTRUCTURA = "infraestructura"


def _id_de_seleccion(valor):
    if not (valor.isascii() and valor.isdecimal()):
        raise Http404
    return int(valor)


def url_solapa_infraestructura(dispositivo_pk):
    return f"{reverse('dispositivos:detalle', args=[dispositivo_pk])}?tab={SOLAPA_INFRAESTRUCTURA}"


class _AccionDeCapacidadView(DispositivoProgramaPermissionMixin, View):
    """Base de las acciones de configuración: alcance, formulario, servicio y vuelta.

    Las subclases ponen el formulario (`construir_form`), qué hace el servicio (`ejecutar`)
    y el mensaje de éxito; todo lo demás —el 404 fuera de alcance, el 400 con los errores del
    modal, el toast y el redirect— es el mismo para las siete.
    """

    capacidad_requerida = CAP_EDITAR
    http_method_names = ["post"]

    def volver(self, dispositivo):
        raise NotImplementedError

    def construir_form(self, request, dispositivo):
        """El formulario ya acotado al dispositivo, o ``None`` si la acción no pide datos."""

        return None

    def errores_adicionales(self):
        """Los errores de lo que no es el formulario principal (``{campo: [mensajes]}``), para que salgan juntos."""

        return {}

    def ejecutar(self, request, dispositivo, datos):
        raise NotImplementedError

    def mensaje(self, resultado):
        raise NotImplementedError

    def post(self, request, pk, **kwargs):
        dispositivo = get_object_or_404(
            dispositivos_en_alcance(request.user, self.capacidad_requerida).select_related("tipo"), pk=pk
        )
        volver = self.volver(dispositivo)

        form = self.construir_form(request, dispositivo)
        errores = dict(form.errors) if form is not None and not form.is_valid() else {}
        errores.update(self.errores_adicionales())
        if errores:
            return rechazar(request, errores, volver)
        try:
            resultado = self.ejecutar(request, dispositivo, form.cleaned_data if form else {})
        except PermissionDenied:
            if is_ajax(request):
                return JsonResponse({"ok": False, "message": "No tenés alcance sobre este dispositivo."}, status=403)
            raise
        except ValidationError as error:
            return rechazar(request, errores_del_servicio(error, form), volver)

        texto = self.mensaje(resultado)
        if is_ajax(request):
            return ajax_redirect(request, volver, texto)
        messages.success(request, texto)
        return redirect(volver)


# --------------------------------------------------------------------------- #
# Sectores y plazas (P5)
# --------------------------------------------------------------------------- #


class _AccionDeSectorView(_AccionDeCapacidadView):
    def volver(self, dispositivo):
        """La solapa «Sectores y plazas», con el filtro «Edificio» que traía el formulario."""

        return url_vuelta_a_sectores(self.request, dispositivo)


def _q_sectores(usuario):
    """Los sectores de los edificios que ``usuario`` alcanza con ``dispositivo.editar`` (RN4)."""

    return q_edificios_en_alcance(usuario, CAP_EDITAR, "dispositivo_id", "edificio_id")


def _q_plazas(usuario):
    return q_edificios_en_alcance(usuario, CAP_EDITAR, "sector__dispositivo_id", "sector__edificio_id")


def sector_del_dispositivo(dispositivo, sector_pk, usuario):
    """El sector, solo si es de ese dispositivo **y** de un edificio alcanzado: ajeno e inexistente dan el mismo 404."""

    return get_object_or_404(Sector.objects.filter(_q_sectores(usuario)), pk=sector_pk, dispositivo=dispositivo)


class SectorCrearView(_AccionDeSectorView):
    """«Nuevo sector» del encabezado de P5."""

    def construir_form(self, request, dispositivo):
        return SectorForm(request.POST, dispositivo=dispositivo)

    def ejecutar(self, request, dispositivo, datos):
        return crear_sector(dispositivo=dispositivo, usuario=request.user, **datos)

    def mensaje(self, resultado):
        return f"Sector {resultado.nombre} creado."


class SectorEditarView(_AccionDeSectorView):
    """«Editar sector» del encabezado de cada sector de P5, incluida su baja.

    La baja no tiene acción propia: es el switch «Sector activo» del mismo formulario,
    porque es un estado del sector y no otra cosa. Quien la intenta con plazas tomadas
    recibe el motivo en ese campo, que es donde la decisión se toma.
    """

    def construir_form(self, request, dispositivo):
        self.sector = sector_del_dispositivo(dispositivo, self.kwargs["sector_pk"], request.user)
        return SectorForm(request.POST, dispositivo=dispositivo, sector=self.sector)

    def ejecutar(self, request, dispositivo, datos):
        return editar_sector(sector=self.sector, usuario=request.user, **datos)

    def mensaje(self, resultado):
        if not resultado.activo:
            return f"Sector {resultado.nombre} dado de baja."
        return f"Sector {resultado.nombre} actualizado."


class SectorReactivarView(_AccionDeSectorView):
    """«Reactivar» de un sector dado de baja (filtro «sectores inactivos» de P5).

    Mismo permiso y alcance que la edición (`dispositivo.editar`, 404 fuera de alcance). Sin
    formulario: el servicio bloquea si ya hay un sector activo con ese nombre.
    """

    def ejecutar(self, request, dispositivo, datos):
        return reactivar_sector(
            sector=sector_del_dispositivo(dispositivo, self.kwargs["sector_pk"], request.user), usuario=request.user
        )

    def mensaje(self, resultado):
        return f"Sector {resultado.nombre} reactivado."


class PlazasAgregarView(_AccionDeSectorView):
    """«+ Agregar plazas» del encabezado de P5: el lote, con su sector elegido en el modal."""

    def construir_form(self, request, dispositivo):
        if request.POST.get("sector"):
            get_object_or_404(
                Sector.objects.filter(_q_sectores(request.user)),
                pk=_id_de_seleccion(request.POST["sector"]),
                dispositivo=dispositivo,
                activo=True,
            )
        return AgregarPlazasForm(
            request.POST,
            dispositivo=dispositivo,
            sectores=Sector.objects.filter(dispositivo=dispositivo, activo=True).filter(_q_sectores(request.user)),
        )

    def ejecutar(self, request, dispositivo, datos):
        return agregar_plazas(
            sector=datos["sector"],
            usuario=request.user,
            cantidad=datos["cantidad"],
            tipo=datos["tipo"],
            prefijo=datos["prefijo"],
        )

    def mensaje(self, resultado):
        return f"{len(resultado)} plaza{'s' if len(resultado) > 1 else ''} agregada{'s' if len(resultado) > 1 else ''}."


class PlazaEditarView(_AccionDeSectorView):
    def construir_form(self, request, dispositivo):
        self.plaza = get_object_or_404(
            Plaza.objects.select_related("sector__dispositivo__tipo").filter(_q_plazas(request.user)),
            pk=self.kwargs["plaza_pk"],
            sector__dispositivo=dispositivo,
        )
        return PlazaForm(request.POST, dispositivo=dispositivo, plaza=self.plaza)

    def ejecutar(self, request, dispositivo, datos):
        return editar_plaza(plaza=self.plaza, usuario=request.user, **datos)

    def mensaje(self, resultado):
        return f"Plaza {resultado.codigo} actualizada."


class PlazaBajaView(_AccionDeSectorView):
    """«Dar de baja» del modal de una plaza (Cambio 479): sin formulario, la confirmación es el modal.

    Una plaza ajena, inexistente o ya dada de baja da el mismo 404. La plaza tomada la rechaza el
    servicio, con el motivo en el modal.
    """

    def ejecutar(self, request, dispositivo, datos):
        plaza = get_object_or_404(
            Plaza.objects.select_related("sector__dispositivo").filter(_q_plazas(request.user)),
            pk=self.kwargs["plaza_pk"],
            sector__dispositivo=dispositivo,
        )
        return dar_de_baja_plaza(plaza=plaza, usuario=request.user)

    def mensaje(self, resultado):
        return f"Plaza {resultado.codigo} dada de baja."


class PlazaReactivarView(_AccionDeSectorView):
    """«Reactivar» de una plaza dada de baja (filtro «Ver inactivos» de P5). Solo POST, sin formulario."""

    def ejecutar(self, request, dispositivo, datos):
        plaza = get_object_or_404(
            Plaza.todas.select_related("sector__dispositivo").filter(_q_plazas(request.user)),
            pk=self.kwargs["plaza_pk"],
            sector__dispositivo=dispositivo,
            activa=False,
        )
        return reactivar_plaza(plaza=plaza, usuario=request.user)

    def mensaje(self, resultado):
        return f"Plaza {resultado.codigo} reactivada."


# --------------------------------------------------------------------------- #
# Edificio (sección «Edificios» de P4 · P19)
# --------------------------------------------------------------------------- #


class _AccionDeEdificioView(_AccionDeCapacidadView):
    def volver(self, dispositivo):
        return url_solapa_infraestructura(dispositivo.pk)


class _ConFormularioDeEdificioView(_AccionDeEdificioView):
    """Alta y edición del edificio con el formulario «Crear edificio» del tipo de la institución (Cambio 625).

    Los errores de los datos del edificio y los del formulario salen **juntos**, cada uno en su
    campo, y antes de escribir; el servicio vuelve a exigirlo (``formulario_edificio_*``). Sin
    formulario vigente en el tipo no cambia nada.
    """

    #: El edificio cuyas respuestas se precargan: ninguno en el alta.
    edificio = None

    formulario = None

    def construir_form(self, request, dispositivo):
        self.formulario = formulario_edificio_para(dispositivo, self.edificio, request.POST, request.FILES)
        return self.formulario_de_datos(request)

    def errores_adicionales(self):
        if self.formulario is None:
            return {}
        if self.formulario.is_valid() and self.formulario.faltantes():
            self.formulario.marcar_faltantes()
        return dict(self.formulario.errors)

    def formulario_de_datos(self, request):
        raise NotImplementedError


class EdificioCrearView(_ConFormularioDeEdificioView):
    """Alta del inmueble desde la institución que lo ocupa: nace vinculado a ella."""

    def formulario_de_datos(self, request):
        return EdificioForm(request.POST)

    def ejecutar(self, request, dispositivo, datos):
        return crear_edificio(dispositivo=dispositivo, usuario=request.user, formulario=self.formulario, **datos)

    def mensaje(self, resultado):
        return f"Edificio {resultado.nombre} cargado."


class EdificioEditarView(_ConFormularioDeEdificioView):
    """Corrección de los datos del inmueble. Si el predio es compartido, la ven las dos instituciones."""

    def construir_form(self, request, dispositivo):
        self.edificio = get_object_or_404(Edificio, pk=self.kwargs["edificio_pk"], dispositivos=dispositivo)
        return super().construir_form(request, dispositivo)

    def formulario_de_datos(self, request):
        return EdificioForm(request.POST, edificio=self.edificio)

    def ejecutar(self, request, dispositivo, datos):
        return editar_edificio(
            edificio=self.edificio, dispositivo=dispositivo, usuario=request.user, formulario=self.formulario, **datos
        )

    def mensaje(self, resultado):
        return f"Edificio {resultado.nombre} actualizado."


class EdificioVincularView(_AccionDeEdificioView):
    """Predio compartido: declarar que esta institución ocupa un edificio que ya existe."""

    def construir_form(self, request, dispositivo):
        edificios = edificios_vinculables(request.user, dispositivo)
        if request.POST.get("edificio"):
            get_object_or_404(edificios, pk=_id_de_seleccion(request.POST["edificio"]))
        return VincularEdificioForm(request.POST, edificios=edificios)

    def ejecutar(self, request, dispositivo, datos):
        return vincular_edificio(edificio=datos["edificio"], dispositivo=dispositivo, usuario=request.user)

    def mensaje(self, resultado):
        return f"Edificio {resultado.nombre} vinculado a esta institución."


class EdificioDesvincularView(_AccionDeEdificioView):
    """Deshace el vínculo. No borra el edificio ni sus relevamientos: son del inmueble."""

    def ejecutar(self, request, dispositivo, datos):
        edificio = get_object_or_404(Edificio, pk=self.kwargs["edificio_pk"], dispositivos=dispositivo)
        return desvincular_edificio(edificio=edificio, dispositivo=dispositivo, usuario=request.user)

    def mensaje(self, resultado):
        return f"Edificio {resultado.nombre} desvinculado de esta institución."
