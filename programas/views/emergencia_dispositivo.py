"""E6 · «Emergencia · Llegadas»: la guardia del dispositivo recibe a la familia desde el backoffice.

Es el mismo guion que la app (03 §3 y §8): buscar por DNI → aceptar o rechazar la derivación
→ confirmar a cada persona con su ficha y su cama → «Familia alojada» o cerrar con
diferencia; y, sin derivación, ingresar igual o avisar a la mesa.

Las vistas **no tienen reglas de la etapa**. Cada acción llama a la función de
``programas/services/emergencia_alojar.py`` —la misma que usa la API (RU-1, RU-2)— y traduce
lo que contesta:

* :class:`EstadoCambio` → la pantalla quedó vieja (otra guardia, la mesa o el cron se
  adelantaron). Es el 409 de la API; acá se vuelve a la pantalla que corresponde al estado
  nuevo con el mensaje del servicio (RU-20).
* ``ValidationError`` → el mensaje del servicio, en su campo si la pantalla es un formulario.
* ``PermissionDenied`` → no se atrapa (403). No debería llegar: el alcance ya se exigió acá.

Quién entra (plan C2, Cambio 432)
---------------------------------

* Sin ``dispositivo.admitir`` en **ningún** lado del programa Dispositivos → **403**.
* Con la capacidad pero sin alcance sobre **este** dispositivo, o con un id que no existe →
  **404**, el mismo. Y lo mismo para una derivación o un caso de **otro** dispositivo
  pedidos por id dentro de uno propio: se buscan **siempre** filtrados por
  ``self.dispositivo``, así que no existen (RU-9).

El estado del recorrido es el del caso, no la sesión: no hay nada que una segunda pestaña
pueda pisar, y cada paso se abre por su URL. Salvo el borrador de la ficha, por persona, que
vive en la sesión (Cambio 546).
"""

import uuid
from collections import Counter
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from core.rbac import puede
from programas.api.throttles import rechazo_para_mostrar
from programas.forms_emergencia import aviso_identidad_a_revisar
from programas.forms_emergencia_dispositivo import (
    BuscarFamiliaForm,
    CancelarIngresoForm,
    DiferenciaForm,
    FamiliaAlojadaForm,
    FichaIntegranteForm,
    Formulario1DispositivoForm,
    RechazarDerivacionForm,
)
from programas.mixins_dispositivos import dispositivo_operable_o_404
from programas.models import CasoEmergencia, Derivacion, Dispositivo, IntegranteGrupo
from programas.respuestas_personas import responder_consulta_de_identidad
from programas.selectors import emergencia_alojar as selectores
from programas.selectors import emergencia_llegadas as pantalla
from programas.services import emergencia_alojar as servicio
from programas.services.dispositivos import puede_en_programa_dispositivos, q_edificios_en_alcance
from programas.services.edificio_operativo import pantalla_de_origen
from programas.services.emergencia import CasoAbiertoDeLaFamilia, EstadoCambio

CAP_ADMITIR = "dispositivo.admitir"
CAP_VER_CIUDADANO = "ciudadano.ver"

Estado = CasoEmergencia.Estado

TEMPLATES = "programas/emergencia/dispositivo/"

#: Filas por página de cada lista de «Llegadas» (derivaciones por recibir, ingresos en curso).
LLEGADAS_POR_PAGINA = 25

SIN_ALCANCE_PARA_INGRESAR_IGUAL = (
    "Ingresar a una familia sin derivación lo puede hacer quien tiene a cargo la institución o alguno de sus "
    "edificios. Avisale a la mesa para que la derive."
)


def _errores_de(form):
    return " ".join(dict.fromkeys(error for errores in form.errors.values() for error in errores))


def _mensajes(error):
    return " ".join(error.messages)


class GuardiaView(LoginRequiredMixin, View):
    """Gate común de E6: ``dispositivo.admitir`` **con alcance** sobre el dispositivo de la URL."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        # Sin la capacidad es 403, con cualquier id; con ella, sin alcance sobre este dispositivo es 404.
        if not puede_en_programa_dispositivos(request.user, CAP_ADMITIR):
            raise PermissionDenied
        self.dispositivo = dispositivo_operable_o_404(
            request, kwargs["pk"], CAP_ADMITIR, Dispositivo.objects.select_related("tipo")
        )
        previo = self.preparar(request, **kwargs)
        if previo is not None:
            return previo
        return super().dispatch(request, *args, **kwargs)

    def preparar(self, request, **kwargs):
        """Lo que la vista necesita además del dispositivo. Devuelve una respuesta para cortar."""

        return None

    def url(self, nombre, *args, **parametros):
        url = reverse(f"dispositivos:emergencia_{nombre}", args=[self.dispositivo.pk, *args])
        consulta = urlencode({clave: valor for clave, valor in parametros.items() if valor not in (None, "")})
        return f"{url}?{consulta}" if consulta else url

    def contexto(self, paso, caso=None, **extra):
        url_integrantes = self.url("integrantes", caso.pk) if caso is not None else None
        return {
            "dispositivo": self.dispositivo,
            "caso": caso,
            "url_dispositivo": reverse("dispositivos:detalle", args=[self.dispositivo.pk]),
            "url_llegadas": self.url("llegadas"),
            "url_integrantes": url_integrantes,
            **pantalla.pasos(paso, self.url("llegadas"), url_integrantes),
            **extra,
        }


# ---------------------------------------------------------------------------
# Paso 1 · Buscar a la familia, y la derivación (M2-1, M2-2, M2-6)
# ---------------------------------------------------------------------------


class LlegadasView(GuardiaView):
    """El buscador por DNI, su resultado y lo que el dispositivo tiene por recibir."""

    def _tarjeta(self, derivacion, ahora):
        tarjeta = pantalla.tarjeta_de_derivacion(derivacion, ahora)
        if tarjeta["pendiente"]:
            tarjeta["url_aceptar"] = self.url("aceptar", derivacion.pk)
            tarjeta["url_rechazar"] = self.url("rechazar", derivacion.pk)
        else:
            tarjeta["url_integrantes"] = self.url("integrantes", derivacion.caso_id)
        return tarjeta

    def _derivacion_pedida(self, pk):
        """La derivación vigente de **este** dispositivo que la lista pidió ver, o ``None``."""

        if not str(pk).isdecimal():
            return None
        return (
            Derivacion.objects.en_curso()
            .filter(
                q_edificios_en_alcance(self.request.user, "dispositivo.admitir", "dispositivo_id", "edificio_id"),
                pk=pk,
                dispositivo=self.dispositivo,
            )
            .select_related("caso__grupo__responsable", "derivada_por")
            .first()
        )

    def get(self, request, pk):
        ahora = timezone.now()
        buscado = "dni" in request.GET
        # Las sugerencias piden lo mismo que el endpoint: `ciudadano.ver` (ver `PersonasSugeridasView`).
        url_sugerencias = (
            reverse("dispositivos:personas_buscar", args=[self.dispositivo.pk])
            if puede(request.user, CAP_VER_CIUDADANO)
            else None
        )
        form = BuscarFamiliaForm(request.GET if buscado else None, url_sugerencias=url_sugerencias)
        resultado = tarjeta = None
        if buscado and form.is_valid():
            try:
                resultado = servicio.buscar_por_dni(
                    dispositivo=self.dispositivo, dni=form.cleaned_data["dni"], usuario=request.user
                )
            except ValidationError as error:
                form.add_error("dni", error.message_dict.get("dni", error.messages))
        elif request.GET.get("derivacion"):
            derivacion = self._derivacion_pedida(request.GET["derivacion"])
            if derivacion is None:
                messages.warning(request, "Esa derivación ya no está para recibir. Buscá a la familia de nuevo.")
                return redirect(self.url("llegadas"))
            tarjeta = self._tarjeta(derivacion, ahora)
        if resultado is not None and resultado.resultado == servicio.BUSQUEDA_DERIVACION:
            tarjeta = self._tarjeta(resultado.derivacion, ahora)

        llegadas = selectores.llegadas_del_dispositivo(self.dispositivo, request.user)
        pendientes = Paginator(llegadas["pendientes"], LLEGADAS_POR_PAGINA).get_page(request.GET.get("pendientes_pag"))
        en_curso = Paginator(llegadas["en_curso"], LLEGADAS_POR_PAGINA).get_page(request.GET.get("en_curso_pag"))
        sin_derivacion = resultado is not None and resultado.resultado == servicio.BUSQUEDA_SIN_DERIVACION
        caso_abierto = resultado.caso_abierto if sin_derivacion else None
        origen = pantalla_de_origen(request.user, self.dispositivo, request.GET.get("edificio", ""))
        contexto = self.contexto(
            1,
            url_dispositivo=origen.url,
            nombre_origen=origen.nombre,
            edificio_origen=origen.edificio_id,
            form=form,
            resultado=resultado,
            tarjeta=tarjeta,
            form_rechazo=RechazarDerivacionForm(auto_id="rechazo_%s") if tarjeta and tarjeta["pendiente"] else None,
            sin_derivacion=sin_derivacion,
            alojada=resultado is not None and resultado.resultado == servicio.BUSQUEDA_ALOJADA,
            # Las dos banderas del servicio (hallazgo 4): «Ingresar igual» exige alcance; con Edificios, camas de los suyos.
            alcance_para_ingresar=sin_derivacion and resultado.puede_ingresar_igual,
            puede_ingresar_igual=sin_derivacion and resultado.puede_ingresar_igual and resultado.plazas_libres > 0,
            puede_avisar=sin_derivacion and resultado.puede_avisar_a_la_mesa,
            url_ingreso_directo=self.url("ingreso_directo", dni=resultado.dni) if sin_derivacion else "",
            url_avisar=self.url("avisar", dni=resultado.dni) if sin_derivacion else "",
            # Cambio 579: la familia ya tiene un caso abierto. El modal se abre solo si hay algo que hacer.
            caso_abierto=caso_abierto,
            que_pasa_si_se_ingresa=pantalla.que_pasa_si_se_ingresa(caso_abierto) if caso_abierto else [],
            puede_ingresar_con_caso=sin_derivacion and resultado.puede_ingresar_con_caso,
            puede_avisar_con_caso=sin_derivacion and resultado.puede_avisar_a_la_mesa and caso_abierto is not None,
            modal_caso_abierto=caso_abierto is not None
            and (resultado.puede_ingresar_con_caso or resultado.puede_avisar_a_la_mesa),
            url_ingresar_con_caso=self.url("ingresar_con_caso"),
            url_avisar_con_caso=self.url("avisar_con_caso"),
            pendientes=pantalla.filas_de_llegadas(
                pendientes,
                ahora,
                lambda derivacion: self.url("llegadas", derivacion=derivacion.pk),
                lambda derivacion: self.url("aceptar", derivacion.pk),
            ),
            pendientes_pagina=pendientes,
            en_curso=pantalla.filas_de_llegadas(
                en_curso, ahora, lambda derivacion: self.url("integrantes", derivacion.caso_id)
            ),
            en_curso_pagina=en_curso,
        )
        return render(request, f"{TEMPLATES}llegadas.html", contexto)


class _AccionDeDerivacionView(GuardiaView):
    """Un POST sobre una derivación **de este dispositivo**: la de otro, por id, es un 404."""

    http_method_names = ["post"]

    def preparar(self, request, **kwargs):
        # La guarda de C2/RU-9: se busca filtrada por el dispositivo de la URL.
        self.derivacion = get_object_or_404(
            Derivacion.objects.filter(
                q_edificios_en_alcance(request.user, "dispositivo.admitir", "dispositivo_id", "edificio_id")
            ),
            pk=kwargs["derivacion_pk"],
            dispositivo=self.dispositivo,
        )

    def despues_de_un_cambio(self, cambio):
        if cambio.estado_actual == Estado.INGRESO_EN_CURSO:
            return redirect(self.url("integrantes", self.derivacion.caso_id))
        return redirect(self.url("llegadas"))


class AceptarDerivacionView(_AccionDeDerivacionView):
    def post(self, request, pk, derivacion_pk):
        try:
            resultado = servicio.aceptar_derivacion(derivacion=self.derivacion, usuario=request.user)
        except EstadoCambio as cambio:
            messages.warning(request, cambio.mensaje)
            return self.despues_de_un_cambio(cambio)
        except ValidationError as error:
            messages.error(request, _mensajes(error))
            return redirect(self.url("llegadas", derivacion=self.derivacion.pk))
        if resultado.faltantes:
            messages.warning(request, f"Derivación aceptada. {resultado.mensaje}: podés seguir con las que hay.")
        else:
            messages.success(request, f"Derivación aceptada. {resultado.mensaje}.")
        return redirect(self.url("integrantes", resultado.caso.pk))


class RechazarDerivacionView(_AccionDeDerivacionView):
    def post(self, request, pk, derivacion_pk):
        form = RechazarDerivacionForm(request.POST)
        if not form.is_valid():
            messages.error(request, _errores_de(form))
            return redirect(self.url("llegadas", derivacion=self.derivacion.pk))
        try:
            servicio.rechazar_derivacion(derivacion=self.derivacion, usuario=request.user, **form.cleaned_data)
        except EstadoCambio as cambio:
            messages.warning(request, cambio.mensaje)
            return self.despues_de_un_cambio(cambio)
        except ValidationError as error:
            messages.error(request, _mensajes(error))
            return redirect(self.url("llegadas", derivacion=self.derivacion.pk))
        messages.success(request, "Derivación rechazada. El caso volvió a la mesa con el motivo.")
        return redirect(self.url("llegadas"))


# ---------------------------------------------------------------------------
# Paso 2 · Integrantes, ficha y cama (M2-3, M2-4)
# ---------------------------------------------------------------------------


class _IngresoView(GuardiaView):
    """Una pantalla o una acción sobre el ingreso de un caso **en este dispositivo**.

    El caso se busca por su última derivación hacia ``self.dispositivo``: el de otro
    dispositivo no existe (404). Si el ingreso ya no está como la pantalla lo necesita
    —se canceló, la familia ya está alojada— vuelve a «Llegadas» con el aviso.
    """

    estados = (Estado.INGRESO_EN_CURSO,)

    def preparar(self, request, **kwargs):
        derivacion = (
            Derivacion.objects.filter(
                q_edificios_en_alcance(request.user, "dispositivo.admitir", "dispositivo_id", "edificio_id"),
                caso_id=kwargs["caso_pk"],
                dispositivo=self.dispositivo,
            )
            .select_related("caso__grupo__responsable")
            .order_by("-id")
            .first()
        )
        if derivacion is None:
            raise Http404
        self.derivacion, self.caso = derivacion, derivacion.caso
        if derivacion.estado != Derivacion.Estado.ACEPTADA or self.caso.estado not in self.estados:
            return self.ya_no(request)
        return None

    def ya_no(self, request):
        if self.derivacion.estado == Derivacion.Estado.ACEPTADA and self.caso.estado == Estado.ALOJADO:
            messages.info(request, f"La familia del caso {self.caso.numero} ya figura alojada.")
            return redirect(self.url("integrantes", self.caso.pk))
        if self.derivacion.estado == Derivacion.Estado.PENDIENTE:
            return redirect(self.url("llegadas", derivacion=self.derivacion.pk))
        messages.warning(request, f"El ingreso del caso {self.caso.numero} ya no está en curso en este dispositivo.")
        return redirect(self.url("llegadas"))

    def url_integrantes(self):
        return self.url("integrantes", self.caso.pk)

    def traducir(self, request, accion):
        """Corre ``accion()`` y traduce lo que rechace el servicio. Devuelve ``(resultado, respuesta)``."""

        try:
            return accion(), None
        except EstadoCambio as cambio:
            messages.warning(request, cambio.mensaje)
            destino = self.url_integrantes() if cambio.estado_actual in self.estados else self.url("llegadas")
            if cambio.estado_actual == Estado.ALOJADO:
                destino = self.url_integrantes()
            return None, redirect(destino)
        except ValidationError as error:
            messages.error(request, _mensajes(error))
            return None, redirect(self.url_integrantes())


class IntegrantesView(_IngresoView):
    """M2-3: las N filas de la familia con el contador, y los cierres del ingreso."""

    estados = (Estado.INGRESO_EN_CURSO, Estado.ALOJADO)

    def get(self, request, pk, caso_pk):
        caso = self.caso
        datos = selectores.integrantes_de(caso)
        confirmadas, total = datos["confirmadas"], datos["total_declarado"]
        acciones = servicio.acciones_del_ingreso(
            estado=caso.estado, confirmadas=confirmadas, total=max(total, len(datos["integrantes"]))
        )
        contexto = self.contexto(
            2,
            caso,
            familia=f"Familia {caso.grupo.responsable.apellido}",
            filas=[
                {
                    **fila,
                    "url_quitar": self.url("quitar", caso.pk, fila["n"], id=fila["id"])
                    if fila["puede_quitarse"]
                    else "",
                }
                for fila in pantalla.filas_de_integrantes(datos, lambda n: self.url("ficha", caso.pk, n))
            ],
            confirmadas=confirmadas,
            total=total,
            declaradas=datos["declaradas_al_relevar"],
            en_curso=caso.estado == Estado.INGRESO_EN_CURSO,
            parcial=caso.ingreso_parcial,
            alojamiento=caso.alojamiento,
            diferencia=caso.diferencia,
            fotos=pantalla.fotos_del_caso(caso),
            puede_alojar=acciones["alojar"],
            puede_diferencia=acciones["diferencia"],
            puede_cancelar=acciones["cancelar"],
            puede_agregar=acciones["agregar"],
            url_agregar=self.url("agregar", caso.pk),
            url_alojar=self.url("alojar", caso.pk),
            url_diferencia=self.url("diferencia", caso.pk),
            url_cancelar=self.url("cancelar", caso.pk),
        )
        if contexto["puede_diferencia"]:
            contexto["form_diferencia"] = DiferenciaForm(auto_id="diferencia_%s")
        if contexto["puede_cancelar"]:
            contexto["form_cancelar"] = CancelarIngresoForm(auto_id="cancelar_%s")
        return render(request, f"{TEMPLATES}integrantes.html", contexto)


class AgregarIntegranteView(_IngresoView):
    """RN-3.8: suma una persona que no estaba declarada y abre su ficha."""

    http_method_names = ["post"]

    def post(self, request, pk, caso_pk):
        integrante, respuesta = self.traducir(
            request, lambda: servicio.agregar_integrante(caso=self.caso, usuario=request.user)
        )
        if respuesta is not None:
            return respuesta
        messages.success(
            request, f"Persona {integrante.orden} agregada. La cama se elige entre las libres al confirmarla."
        )
        return redirect(self.url("ficha", self.caso.pk, integrante.orden))


class QuitarIntegranteView(_IngresoView):
    """Deshace «Agregar persona»: quita a quien la guardia sumó por error y todavía no confirmó."""

    http_method_names = ["post"]

    @staticmethod
    def _id_de_la_fila(request):
        """El ``id`` de la fila que la pantalla mostró, en la URL (el modal de confirmación solo manda el token)."""

        valor = request.GET.get("id", "")
        return int(valor) if valor.isdecimal() else None

    def post(self, request, pk, caso_pk, orden):
        quitada, respuesta = self.traducir(
            request,
            lambda: servicio.quitar_integrante(
                caso=self.caso, orden=orden, usuario=request.user, fila_id=self._id_de_la_fila(request)
            ),
        )
        if respuesta is not None:
            return respuesta
        if quitada.ya_estaba:
            messages.info(request, f"La persona {orden} ya estaba quitada.")
        else:
            messages.success(request, f"Persona {orden} quitada. La familia queda en {quitada.total_declarado}.")
        return redirect(self.url_integrantes())


class _IntegranteView(_IngresoView):
    """Una pantalla sobre **una** fila de la familia."""

    estados = (Estado.INGRESO_EN_CURSO, Estado.ALOJADO)

    def preparar(self, request, **kwargs):
        previo = super().preparar(request, **kwargs)
        if previo is not None:
            return previo
        self.integrante = get_object_or_404(
            IntegranteGrupo.objects.select_related("ciudadano", "estadia__plaza__sector"),
            grupo_id=self.caso.grupo_id,
            orden=kwargs["orden"],
        )
        if not self.integrante.confirmada and self.caso.estado != Estado.INGRESO_EN_CURSO:
            messages.warning(request, "El ingreso ya se cerró: esa persona quedó sin confirmar.")
            return redirect(self.url_integrantes())
        return None

    def mapa(self):
        """Lo que contesta ``plazas_para_caso``, una sola vez por petición."""

        if not hasattr(self, "_mapa"):
            self._mapa = selectores.plazas_para_caso(
                self.dispositivo,
                self.caso,
                self.request.user,
                puede_ver_personas=puede(self.request.user, CAP_VER_CIUDADANO),
            )
        return self._mapa

    def cama_pedida(self, valor):
        """La cama que pidió la URL o el formulario si se puede elegir; si no, la sugerida."""

        if valor not in (None, "") and str(valor).isdecimal():
            cama = pantalla.cama_por_id(self.mapa(), int(valor))
            if cama is not None and cama["elegible"]:
                return cama
        sugerida = pantalla.cama_sugerida(self.mapa())
        return pantalla.cama_por_id(self.mapa(), sugerida) if sugerida is not None else None


class ElegirCamaView(_IntegranteView):
    """El mapa de camas en modo emergencia: tocar una cama vuelve a la ficha con esa cama elegida."""

    def get(self, request, pk, caso_pk, orden):
        if self.integrante.confirmada:
            return redirect(self.url("ficha", caso_pk, orden))
        actual = request.GET.get("cama") or ""
        elegida = int(actual) if actual.isdecimal() else None
        sectores = pantalla.mapa_para_elegir(
            self.mapa(), elegida, lambda plaza_id: self.url("ficha", caso_pk, orden, cama=plaza_id)
        )
        contexto = self.contexto(
            2,
            self.caso,
            orden=orden,
            sectores=sectores,
            leyenda=selectores.LEYENDA_PLAZAS_EMERGENCIA,
            hay_elegibles=any(plaza.get("url") for sector in sectores for plaza in sector["plazas"]),
            url_ficha=self.url("ficha", caso_pk, orden, cama=elegida),
        )
        return render(request, f"{TEMPLATES}cama.html", contexto)


def _clave_borrador_ficha(dispositivo_pk, caso_pk, integrante_pk):
    """La clave de sesión del borrador: atada al dispositivo, el caso y la persona, para que no pase a otra ficha."""

    return f"emergencia_borrador_ficha:{dispositivo_pk}:{caso_pk}:{integrante_pk}"


class FichaIntegranteView(_IntegranteView):
    """M2-4: la ficha individual. Sin confirmar, con el mínimo y la cama; confirmada, las secciones que faltan.

    «Elegir cama» es un envío del mismo formulario (``elegir_cama``): lo escrito queda como **borrador en la
    sesión** (sin validar y sin tocar la base) y se precarga al volver del mapa; se borra al confirmar.
    El borrador son solo los valores de los campos de la ficha: nada de archivos, y nunca va a un log.
    """

    @property
    def _clave_borrador(self):
        return _clave_borrador_ficha(self.dispositivo.pk, self.caso.pk, self.integrante.pk)

    def _guardar_borrador(self, request, form):
        """Lo escrito, sin validar: solo los campos de la ficha (no el token, no la cama, no los archivos)."""

        campos = set(form.fields) - {"plaza"}
        # También lo que llegó vacío: un dato que el operador borró no tiene que volver con la precarga.
        request.session[self._clave_borrador] = {
            clave: request.POST.get(clave, "")[: getattr(form.fields[clave], "max_length", None) or 1000]
            for clave in campos
        }

    def _borrador(self, request):
        borrador = request.session.get(self._clave_borrador)
        return borrador if isinstance(borrador, dict) else {}

    def _iniciales(self):
        """La persona 1 arranca con los datos del responsable: es quien suele llegar primero."""

        if self.integrante.orden != 1:
            return {}
        return {
            "parentesco": IntegranteGrupo.Parentesco.JEFE,
            **selectores.datos_del_responsable(self.caso.grupo.responsable, self.caso),
        }

    def _adultos(self):
        """Los adultos confirmados de la familia: lo que puede elegir el selector del adulto responsable."""

        return servicio.adultos_de_la_familia(self.caso.grupo, excluir_orden=self.integrante.orden)

    def _render(self, request, form, cama=None, status=200):
        integrante = self.integrante
        contexto = self.contexto(
            2,
            self.caso,
            orden=integrante.orden,
            titulo=(
                f"Ficha de la persona {integrante.orden}"
                if integrante.confirmada
                else f"Confirmar a la persona {integrante.orden}"
            ),
            form=form,
            confirmada=integrante.confirmada,
            cama=cama,
        )
        if integrante.confirmada:
            cama_actual = integrante.estadia.plaza if integrante.estadia_id and integrante.estadia.plaza_id else None
            contexto.update(
                persona=integrante.ciudadano.apellido_nombre,
                dni=integrante.ciudadano.dni,
                parentesco=integrante.parentesco_otro or integrante.get_parentesco_display(),
                cama_actual=f"{cama_actual.codigo} ({cama_actual.sector.nombre})" if cama_actual else "",
                egresada=integrante.egresado_en is not None,
                ficha_completa=integrante.ficha_completa,
                faltan=servicio.secciones_incompletas(integrante.ficha),
            )
        return render(request, f"{TEMPLATES}ficha.html", contexto, status=status)

    def get(self, request, pk, caso_pk, orden):
        if self.integrante.confirmada:
            return self._render(
                request, FichaIntegranteForm(solo_opcionales=True, ficha=self.integrante.ficha, adultos=self._adultos())
            )
        cama = self.cama_pedida(request.GET.get("cama"))
        form = FichaIntegranteForm(
            initial={**self._iniciales(), **self._borrador(request), "plaza": cama["id"] if cama else None},
            adultos=self._adultos(),
        )
        return self._render(request, form, cama)

    def post(self, request, pk, caso_pk, orden):
        if self.integrante.confirmada:
            if "elegir_cama" in request.POST:
                # Otra guardia la confirmó mientras tanto: no hay cama que elegir y no se escribe nada.
                return redirect(self.url("ficha", caso_pk, orden))
            return self._completar(request)
        form = FichaIntegranteForm(request.POST, adultos=self._adultos())
        cama = self.cama_pedida(request.POST.get("plaza"))
        if "elegir_cama" in request.POST:
            self._guardar_borrador(request, form)
            return redirect(self.url("cama", self.caso.pk, orden, cama=cama["id"] if cama else None))
        if not form.is_valid():
            return self._render(request, form, cama, status=400)
        try:
            integrante = servicio.confirmar_integrante(
                caso=self.caso,
                orden=orden,
                usuario=request.user,
                ficha=form.ficha(),
                # Lo que la pantalla mostró, no lo sugerido: si esa cama ya no se puede, lo dice el servicio.
                plaza=form.cleaned_data.get("plaza"),
            )
        except EstadoCambio as cambio:
            messages.warning(request, cambio.mensaje)
            return redirect(self.url_integrantes())
        except ValidationError as error:
            form.agregar_errores_del_servicio(error)
            return self._render(request, form, cama, status=400)
        request.session.pop(self._clave_borrador, None)
        plaza = integrante.estadia.plaza
        messages.success(
            request,
            f"{integrante.ciudadano.nombre_completo} quedó en la cama {plaza.codigo} ({plaza.sector.nombre}) · "
            f"{integrante.confirmadas} de {integrante.total_declarado} confirmadas.",
        )
        return redirect(self.url_integrantes())

    def _completar(self, request):
        form = FichaIntegranteForm(
            request.POST, solo_opcionales=True, ficha=self.integrante.ficha, adultos=self._adultos()
        )
        if not form.is_valid():
            return self._render(request, form, status=400)
        try:
            integrante = servicio.completar_ficha(
                caso=self.caso, orden=self.integrante.orden, usuario=request.user, ficha=form.ficha()
            )
        except EstadoCambio as cambio:
            messages.warning(request, cambio.mensaje)
            return redirect(self.url("llegadas"))
        except ValidationError as error:
            form.agregar_errores_del_servicio(error)
            return self._render(request, form, status=400)
        estado = "quedó completa" if integrante.ficha_completa else "se guardó; todavía faltan secciones"
        messages.success(request, f"La ficha de la persona {integrante.orden} {estado}.")
        return redirect(self.url_integrantes())


# ---------------------------------------------------------------------------
# Paso 3 · Cerrar el ingreso (M2-5, RN-3.9)
# ---------------------------------------------------------------------------


class FamiliaAlojadaView(_IngresoView):
    """M2-5: la sección 4 del Formulario 1, con las N de N confirmadas."""

    def preparar(self, request, **kwargs):
        previo = super().preparar(request, **kwargs)
        if previo is not None:
            return previo
        self.datos = selectores.integrantes_de(self.caso)
        confirmadas = self.datos["confirmadas"]
        total = max(self.datos["total_declarado"], len(self.datos["integrantes"]))
        if not servicio.acciones_del_ingreso(estado=self.caso.estado, confirmadas=confirmadas, total=total)["alojar"]:
            messages.error(request, servicio.mensaje_faltan_confirmar(total - confirmadas))
            return redirect(self.url_integrantes())
        return None

    def _form(self, data=None):
        sectores = selectores.sectores_del_dispositivo(self.dispositivo)
        # El sector se preselecciona con el de las camas de la familia: el que más se repite.
        de_las_camas = Counter(
            integrante["plaza"]["sector_id"] for integrante in self.datos["integrantes"] if integrante["plaza"]
        ).most_common(1)
        iniciales = {"sector": de_las_camas[0][0] if de_las_camas else None}
        return FamiliaAlojadaForm(data, sectores=sectores, initial=iniciales)

    def _render(self, request, form, status=200):
        caso = self.caso
        contexto = self.contexto(
            3,
            caso,
            form=form,
            resumen={
                "familia": f"Familia {caso.grupo.responsable.apellido}",
                "caso": caso.numero,
                "personas": f"{self.datos['confirmadas']} de {self.datos['total_declarado']} confirmadas",
                "camas": ", ".join(
                    integrante["plaza"]["nombre"] for integrante in self.datos["integrantes"] if integrante["plaza"]
                ),
                "incompletas": self.datos["con_ficha_incompleta"],
            },
        )
        return render(request, f"{TEMPLATES}alojar.html", contexto, status=status)

    def get(self, request, pk, caso_pk):
        return self._render(request, self._form())

    def post(self, request, pk, caso_pk):
        form = self._form(request.POST)
        if not form.is_valid():
            return self._render(request, form, status=400)
        try:
            caso = servicio.alojar_familia(caso=self.caso, usuario=request.user, **form.cleaned_data)
        except EstadoCambio as cambio:
            messages.warning(request, cambio.mensaje)
            return redirect(self.url("llegadas"))
        except ValidationError as error:
            form.agregar_errores_del_servicio(error)
            return self._render(request, form, status=400)
        alojamiento = caso.alojamiento
        donde = " · ".join(parte for parte in (alojamiento["sector"], alojamiento["aula"]) if parte)
        messages.success(
            request,
            f"Familia {self.caso.grupo.responsable.apellido} alojada · {caso.total_alojado} de "
            f"{self.datos['total_declarado']}" + (f" · {donde}" if donde else "") + ". Podés buscar otra familia.",
        )
        return redirect(self.url("llegadas"))


class CerrarConDiferenciaView(_IngresoView):
    """RN-3.9: llegaron menos. Confirmación con motivo (arquetipo Modal)."""

    http_method_names = ["post"]

    def post(self, request, pk, caso_pk):
        form = DiferenciaForm(request.POST)
        if not form.is_valid():
            messages.error(request, _errores_de(form))
            return redirect(self.url_integrantes())
        caso, respuesta = self.traducir(
            request,
            lambda: servicio.cerrar_con_diferencia(caso=self.caso, usuario=request.user, **form.cleaned_data),
        )
        if respuesta is not None:
            return respuesta
        diferencia = caso.diferencia
        messages.success(
            request,
            f"Ingreso cerrado con diferencia: {diferencia['confirmadas']} de {diferencia['declaradas']} personas "
            f"alojadas. Se liberaron {caso.reservas_liberadas} camas reservadas y la mesa ve el motivo.",
        )
        return redirect(self.url("llegadas"))


class CancelarIngresoView(_IngresoView):
    """Sin nadie confirmado: el caso vuelve a la mesa. Confirmación con motivo (arquetipo Modal)."""

    http_method_names = ["post"]

    def post(self, request, pk, caso_pk):
        form = CancelarIngresoForm(request.POST)
        if not form.is_valid():
            messages.error(request, _errores_de(form))
            return redirect(self.url_integrantes())
        _caso, respuesta = self.traducir(
            request, lambda: servicio.cancelar_ingreso(caso=self.caso, usuario=request.user, **form.cleaned_data)
        )
        if respuesta is not None:
            return respuesta
        messages.success(request, "Ingreso cancelado. Las camas quedaron libres y el caso volvió a la mesa.")
        return redirect(self.url("llegadas"))


# ---------------------------------------------------------------------------
# Sin derivación (M2-6). El ingreso directo va al final y en su propia vista a propósito:
# es la decisión 4 del PM, y se tiene que poder sacar sin tocar el resto.
# ---------------------------------------------------------------------------


YA_SE_HABIA_ENVIADO = "Ese formulario ya se había enviado: es el caso {numero}."
INGRESO_SUMADO_AL_CASO = (
    "La familia ya tenía el caso {numero} abierto: el ingreso se sumó a ese caso. Seguí con las fichas."
)
AVISO_SUMADO_AL_CASO = "La familia ya tenía el caso {numero} abierto: el aviso se sumó a ese caso y la mesa lo ve."


def _ya_se_habia_enviado(request, caso):
    """El mismo Formulario 1 llegó dos veces (doble clic, volver atrás y reenviar): no se creó nada nuevo,
    y decirle «Caso N creado» otra vez haría creer que hay dos."""
    if not caso.ya_existia:
        return False
    messages.info(request, YA_SE_HABIA_ENVIADO.format(numero=caso.numero))
    return True


class _Formulario1View(GuardiaView):
    """El Formulario 1 cargado en la puerta del dispositivo. Las subclases dicen qué se hace con él."""

    titulo = ""
    bajada = ""
    accion = ""
    icono = "fa-check"
    sin_alcance = servicio.SIN_ALCANCE

    def _render(self, request, form, status=200):
        contexto = self.contexto(
            1,
            form=form,
            titulo=self.titulo,
            bajada=self.bajada,
            accion=self.accion,
            url_consultar_persona=self.url("consultar_persona"),
        )
        contexto["icono"] = self.icono
        return render(request, f"{TEMPLATES}formulario1.html", contexto, status=status)

    def get(self, request, pk):
        # El identificador del envío nace acá: dos POST de este mismo formulario son un solo caso.
        inicial = {"dni": request.GET.get("dni", ""), "uuid_cliente": uuid.uuid4()}
        return self._render(request, Formulario1DispositivoForm(initial=inicial))

    def post(self, request, pk):
        form = Formulario1DispositivoForm(request.POST, request.FILES)
        if not form.is_valid():
            return self._render(request, form, status=400)
        try:
            caso = self.ejecutar(request, form.datos_formulario1(), form.cleaned_data.get("uuid_cliente"))
        except PermissionDenied:
            # Sin el alcance para esta acción (p. ej. «Ingresar igual» con alcance Edificios): el
            # Formulario 1 no se pierde; queda en pantalla con el motivo.
            form.add_error(None, self.sin_alcance)
            return self._render(request, form, status=403)
        except CasoAbiertoDeLaFamilia as error:
            # La familia ya tiene un caso abierto (Cambio 579): se vuelve a la búsqueda, que abre el modal con
            # sus salidas, en vez de dejar un error en el formulario.
            messages.warning(request, _mensajes(error))
            return redirect(self.url("llegadas", dni=form.cleaned_data.get("dni")))
        except EstadoCambio as cambio:
            # El caso cambió mientras se cargaba el formulario (p. ej. la familia se cerró o la mesa la derivó):
            # la búsqueda vuelve a mostrar cómo está hoy.
            messages.warning(request, cambio.mensaje)
            return redirect(self.url("llegadas", dni=form.cleaned_data.get("dni")))
        except ValidationError as error:
            form.agregar_errores_del_servicio(rechazo_para_mostrar(request, error))
            return self._render(request, form, status=400)
        return self.despues(request, caso)


class ConsultarPersonaGuardiaView(GuardiaView):
    """«Buscar persona» del Formulario 1 de la puerta (issue 1386): la consulta de identidad de la app.

    El gate es el de toda la guardia (``GuardiaView``): ``dispositivo.admitir`` **con alcance** sobre este
    dispositivo —sin la capacidad es 403, sin alcance sobre este dispositivo es 404—. La consulta y su tope son los
    de la mesa (``responder_consulta_de_identidad``): misma función que la API de la app y misma cubeta
    ``personas_campo``. Solo lectura, sin caché.
    """

    http_method_names = ["post"]

    def post(self, request, pk):
        return responder_consulta_de_identidad(request)


class AvisarALaMesaView(_Formulario1View):
    titulo = "Avisar a la mesa"
    bajada = (
        "La familia está en la puerta y no hay una derivación para este dispositivo. El caso llega a la mesa "
        "marcado «En la puerta», y la mesa decide a dónde derivarla."
    )
    accion = "Avisar a la mesa"
    icono = "fa-bullhorn"

    def ejecutar(self, request, datos, uuid_cliente):
        return servicio.avisar_a_la_mesa(
            dispositivo=self.dispositivo, usuario=request.user, datos_formulario1=datos, uuid_cliente=uuid_cliente
        )

    def despues(self, request, caso):
        if _ya_se_habia_enviado(request, caso):
            return redirect(self.url("llegadas"))
        if caso.familia_ya_tenia_caso:
            messages.success(request, AVISO_SUMADO_AL_CASO.format(numero=caso.numero))
            return redirect(self.url("llegadas"))
        messages.success(
            request,
            f"Caso {caso.numero} enviado a la mesa. Cuando lo deriven acá, buscá a la familia de nuevo."
            f"{aviso_identidad_a_revisar(caso)}",
        )
        return redirect(self.url("llegadas"))


class IngresoDirectoView(_Formulario1View):
    titulo = "Ingresar igual"
    bajada = (
        "La familia llegó sin derivación y hay camas libres. El caso nace con el ingreso en curso, sin pasar "
        "por la mesa, y queda marcado como ingreso directo."
    )
    accion = "Crear el caso y seguir con las fichas"
    sin_alcance = SIN_ALCANCE_PARA_INGRESAR_IGUAL

    def preparar(self, request, **kwargs):
        # «Ingresar igual» exige alcance sobre la institución o sus edificios: a quien no lo tiene no se le
        # muestra el formulario para rechazárselo después.
        if request.method == "GET" and not servicio.puede_ingresar_igual(request.user, self.dispositivo):
            messages.warning(request, SIN_ALCANCE_PARA_INGRESAR_IGUAL)
            return redirect(self.url("llegadas"))
        return None

    def ejecutar(self, request, datos, uuid_cliente):
        return servicio.ingreso_directo(
            dispositivo=self.dispositivo, usuario=request.user, datos_formulario1=datos, uuid_cliente=uuid_cliente
        )

    def despues(self, request, caso):
        if _ya_se_habia_enviado(request, caso):
            return redirect(self.url("integrantes", caso.pk))
        if caso.familia_ya_tenia_caso:
            messages.success(request, INGRESO_SUMADO_AL_CASO.format(numero=caso.numero))
            return redirect(self.url("integrantes", caso.pk))
        if caso.faltantes:
            messages.warning(
                request,
                f"Caso {caso.numero} creado. Reservé {caso.reservadas} camas y faltan {caso.faltantes}: "
                "confirmá a las personas que entren y cerrá con diferencia si no alcanza."
                f"{aviso_identidad_a_revisar(caso)}",
            )
        else:
            messages.success(
                request,
                f"Caso {caso.numero} creado. Reservé {caso.reservadas} camas para la familia."
                f"{aviso_identidad_a_revisar(caso)}",
            )
        return redirect(self.url("integrantes", caso.pk))


class _ConCasoAbiertoView(GuardiaView):
    """Las salidas del modal «Esta familia ya tiene un caso abierto» (Cambio 579). Reciben el DNI, no el caso.

    El caso lo resuelve el servicio por el DNI de la familia: un id armado a mano no puede sumar a la guardia
    a un caso ajeno. Cualquier rechazo vuelve a la búsqueda del mismo DNI, que muestra cómo está la familia hoy.
    """

    sin_alcance = servicio.SIN_ALCANCE

    def ejecutar(self, request, dni):
        raise NotImplementedError

    def despues(self, request, caso):
        raise NotImplementedError

    def post(self, request, pk):
        dni = request.POST.get("dni", "")
        try:
            caso = self.ejecutar(request, dni)
        except PermissionDenied:
            messages.error(request, self.sin_alcance)
            return redirect(self.url("llegadas"))
        except EstadoCambio as cambio:
            messages.warning(request, cambio.mensaje)
            return redirect(self.url("llegadas", dni=dni))
        except ValidationError as error:
            messages.warning(request, _mensajes(error))
            return redirect(self.url("llegadas", dni=dni))
        return self.despues(request, caso)


class IngresarConCasoAbiertoView(_ConCasoAbiertoView):
    """«Ingresar con este caso»: el ingreso se suma al caso que la familia ya tenía."""

    sin_alcance = SIN_ALCANCE_PARA_INGRESAR_IGUAL

    def ejecutar(self, request, dni):
        return servicio.ingresar_con_caso_abierto(dispositivo=self.dispositivo, usuario=request.user, dni=dni)

    def despues(self, request, caso):
        messages.success(request, INGRESO_SUMADO_AL_CASO.format(numero=caso.numero))
        return redirect(self.url("integrantes", caso.pk))


class AvisarConCasoAbiertoView(_ConCasoAbiertoView):
    """«Avisar a la mesa» sobre el caso que la familia ya tenía: no se carga otro Formulario 1."""

    def ejecutar(self, request, dni):
        return servicio.avisar_con_caso_abierto(dispositivo=self.dispositivo, usuario=request.user, dni=dni)

    def despues(self, request, caso):
        messages.success(request, AVISO_SUMADO_AL_CASO.format(numero=caso.numero))
        return redirect(self.url("llegadas"))
