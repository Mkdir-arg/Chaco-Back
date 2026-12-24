"""Asistente de ingreso de una persona a un dispositivo (MVP v2, etapa 2 · #690 · P6).

Una URL por paso, con el estado en sesión (arquetipo Wizard):

1. **Persona** — búsqueda por DNI en el Legajo Ciudadano, sin pedir el sexo. Si no está, se pide
   el sexo (un solo campo) y con él se consulta el Registro de Personas (RENAPER). Acá se avisa si
   ya está alojada en la red. Si el Registro no la encuentra o no responde, se ofrece el alta
   mínima (nombre, apellido, nacimiento y género).
2. **Plaza** — solo si el tipo del dispositivo maneja plazas. Tocar una plaza en el mapa
   la marca; recién «Continuar» la guarda. Si el asistente se abrió desde «Ingresar persona» del
   mapa de Sectores y plazas (`?plaza=<id>` en el paso 1), esa plaza llega marcada.
3. **Confirmar** — resumen y escritura. Si el tipo del dispositivo tiene un formulario vigente de
   «Ingreso», se pide acá, en su propia tarjeta: se valida antes de escribir (un obligatorio visible
   vacío frena el ingreso) y se guarda en la misma transacción que la estadía.

Solo el paso final escribe. Y como entre el paso 2 y el 3 otro operador puede tomar la
plaza, el paso final **no confía en lo que se eligió antes**: delega en
:func:`programas.services.ingreso.confirmar_ingreso`, que revalida y toma la plaza
bloqueando su fila, y si falla vuelve al paso de la plaza con el error.

**Lo que se escribe es lo que la pantalla mostró.** Las pestañas de un mismo navegador
comparten la sesión: si en otra pestaña se elige otra persona u otra plaza, la sesión
cambia y la primera pestaña sigue mostrando lo de antes. Por eso los formularios de los
pasos 2 y 3 devuelven, en campos ocultos, qué persona y qué plaza mostraban
(:meth:`IngresoBaseView.mostrado`), y la vista los compara con la sesión antes de
guardar o de escribir: si no coinciden, no se toca nada y se vuelve a mostrar el paso con
lo que hay ahora y un aviso. El progreso se guarda **por dispositivo**, así que abrir el
asistente de otro dispositivo no pisa el de este.
"""

import hashlib
import json

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from core.archivos import archivos_atomicos
from core.edad import edad_en_anios, fecha_o_none
from core.rbac import puede
from legajos.models import Ciudadano
from programas.forms_dinamicos import formulario_de_momento_para
from programas.forms_ingreso import IngresoAltaMinimaForm, IngresoConfirmarForm, IngresoPersonaForm, IngresoSexoForm
from programas.mixins_dispositivos import dispositivo_operable_o_404
from programas.models import Dispositivo, MomentoFormulario, Plaza
from programas.services.bitacora import turno_vigente
from programas.services.dispositivos import puede_en_programa_dispositivos, q_edificios_en_alcance
from programas.services.edificio_operativo import pantalla_de_origen
from programas.services.estadias import (
    CAP_ADMITIR,
    CAP_VER_CIUDADANO,
    AlojamientoEnLaRed,
    verificar_alojamiento_en_red,
)
from programas.services.formulario_app import FormularioDeLaApp
from programas.services.ingreso import (
    buscar_ciudadano_por_dni,
    buscar_en_registro_de_personas,
    ingresar_con_formulario,
    maneja_plazas,
    plaza_reservada_de,
    plazas_para_ingresar,
    reservas_en_otros_dispositivos,
)
from programas.services.ocupacion import (
    LEYENDA_PLAZAS,
    NIVEL_CRITICA,
    ocupacion_de_plazas,
    tension_de_ocupacion,
)
from programas.urls_seguras import con_parametro

#: Una sola clave de sesión con un estado por dispositivo: `{"<pk>": {...}}`.
CLAVE_SESION = "ingreso_asistente"
#: La plaza desde la que se abrió el asistente («Ingresar persona» del mapa de plazas).
CLAVE_PLAZA_SUGERIDA = "plaza_sugerida"
#: Dar de alta en el legajo a la persona que no está: el asistente lo ofrece solo a quien puede.
CAP_CREAR_CIUDADANO = "ciudadano.crear"

AVISO_OTRA_PESTANA = (
    "Mientras esta pantalla estaba abierta, el ingreso cambió en otra pestaña. "
    "Revisá lo que se muestra ahora antes de seguir."
)


class IngresoBaseView(LoginRequiredMixin, View):
    """Gate común: capacidad `dispositivo.admitir` **con alcance** y dispositivo activo.

    La verificación de la red (`verificar_alojamiento_en_red`) no exige capacidad por sí
    misma: el gate vive acá y corre antes de cualquier paso, así nada de lo que devuelve
    llega a quien no puede admitir en este dispositivo.
    """

    paso = 0

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        # Sin la capacidad es 403, con cualquier id; con ella, sin alcance sobre este dispositivo es 404.
        if not puede_en_programa_dispositivos(request.user, CAP_ADMITIR):
            raise PermissionDenied
        self.dispositivo = dispositivo_operable_o_404(
            request, kwargs["pk"], CAP_ADMITIR, Dispositivo.objects.select_related("tipo")
        )
        if not puede(request.user, CAP_VER_CIUDADANO):
            raise PermissionDenied
        if self.dispositivo.estado != Dispositivo.Estado.ACTIVO:
            messages.error(request, "Solo se puede alojar en un dispositivo activo.")
            return redirect("dispositivos:detalle", pk=self.dispositivo.pk)
        self.usa_plazas = maneja_plazas(self.dispositivo)
        self.edificio_pedido = request.GET.get("edificio", "")
        self.url_origen, self.nombre_origen = pantalla_de_origen(request.user, self.dispositivo, self.edificio_pedido)
        # Un `?edificio=` que no vale no sigue viajando por el asistente.
        if self.url_origen == reverse("dispositivos:detalle", args=[self.dispositivo.pk]):
            self.edificio_pedido = ""
        return super().dispatch(request, *args, **kwargs)

    # ----- Sesión -----------------------------------------------------------------------

    def _todos(self):
        """Los asistentes en curso de esta sesión, uno por dispositivo."""

        todos = self.request.session.get(CLAVE_SESION)
        # Una sesión con la forma anterior (un solo asistente, con `dispositivo` adentro)
        # se descarta: era de un único dispositivo y se vuelve a empezar.
        if not isinstance(todos, dict) or "dispositivo" in todos:
            return {}
        return todos

    def estado(self):
        return dict(self._todos().get(str(self.dispositivo.pk)) or {})

    def guardar(self, estado):
        todos = self._todos()
        todos[str(self.dispositivo.pk)] = estado
        self.request.session[CLAVE_SESION] = todos

    def limpiar(self):
        todos = self._todos()
        todos.pop(str(self.dispositivo.pk), None)
        self.request.session[CLAVE_SESION] = todos

    # ----- Lo que la pantalla mostró ----------------------------------------------------

    @staticmethod
    def huella_persona(estado):
        """Quién es la persona del asistente, en un texto que viaja en un campo oculto.

        Con legajo, su id. Sin legajo, la persona es lo que respondió el Registro de
        Personas, que se consulta por DNI **y** sexo: el mismo DNI con otro sexo puede ser
        otra persona. Por eso la huella lleva el sexo consultado y un resumen de los datos
        que se van a dar de alta, no solo el DNI. La persona cargada a mano lleva el sexo
        con que se consultó el Registro antes de caer al alta mínima.
        """

        if estado.get("ciudadano_id"):
            return f"legajo:{estado['ciudadano_id']}"
        # Prefijo propio por origen: una persona cargada a mano y una del Registro con el mismo
        # DNI no son la misma persona para la pantalla.
        for origen, prefijo in (("renaper", "registro"), ("manual", "manual")):
            datos = estado.get(origen)
            if datos:
                resumen = hashlib.sha256(json.dumps(datos, sort_keys=True, default=str).encode()).hexdigest()[:16]
                return f"{prefijo}:{datos.get('dni') or ''}:{estado.get('sexo') or ''}:{resumen}"
        return ""

    @staticmethod
    def hay_persona(estado):
        """¿El asistente ya tiene a quién alojar? `sin_registro` todavía no es una persona."""

        return bool(estado.get("ciudadano_id") or estado.get("renaper") or estado.get("manual"))

    @staticmethod
    def huella_pide_sexo(pide_sexo):
        """Qué consulta pedía completar la pantalla: el DNI que todavía espera su sexo."""

        return f"pide_sexo:{pide_sexo.get('dni') or ''}"

    @staticmethod
    def huella_sin_registro(sin_registro):
        """Qué alta mínima mostraba la pantalla: el DNI y el sexo que se consultaron."""

        return f"sin_registro:{sin_registro.get('dni') or ''}:{sin_registro.get('sexo') or ''}"

    def mostrado(self, estado, plaza_id=None):
        """Los ocultos de un form: la persona y la plaza que la pantalla está mostrando."""

        return {"persona": self.huella_persona(estado), "plaza": "" if plaza_id is None else str(plaza_id)}

    def misma_persona(self, estado):
        """¿El POST viene de una pantalla que mostraba a la persona que hoy está en la sesión?"""

        huella = self.huella_persona(estado)
        return bool(huella) and self.request.POST.get("persona") == huella

    # ----- Contexto común ---------------------------------------------------------------

    def urls(self):
        """Los pasos y adónde se vuelve. El edificio de origen viaja en la URL, no en la sesión: así no queda pegado
        al próximo ingreso que se abra desde la institución."""

        pk = self.dispositivo.pk
        origen = f"?edificio={self.edificio_pedido}" if self.edificio_pedido else ""
        return {
            "persona": reverse("dispositivos:ingreso_persona", args=[pk]) + origen,
            "plaza": reverse("dispositivos:ingreso_plaza", args=[pk]) + origen,
            "confirmar": reverse("dispositivos:ingreso_confirmar", args=[pk]) + origen,
            "origen": self.url_origen,
        }

    def eyebrow(self):
        """«CIS N.º 3 · turno Tarde · 08/09/2026 16:48», como el eyebrow de P6.

        El turno sale de `turno_vigente` —la única cuenta del turno del sistema— y de la
        lista de turnos del dispositivo, en una consulta. Si el momento cae en un hueco
        sin turno, o el dispositivo todavía no tiene turnos configurados, el eyebrow va
        sin turno: no se inventa uno.
        """

        ahora = timezone.now()
        situado = turno_vigente(self.dispositivo, ahora)
        turno = f" · turno {situado.turno.nombre}" if situado is not None else ""
        return f"{self.dispositivo.nombre}{turno} · {timezone.localtime(ahora):%d/%m/%Y %H:%M}"

    def contexto(self, paso_actual):
        urls = self.urls()
        pasos = [{"etiqueta": "Persona", "url": urls["persona"]}]
        if self.usa_plazas:
            pasos.append({"etiqueta": "Plaza", "url": urls["plaza"]})
        pasos.append({"etiqueta": "Confirmar", "url": urls["confirmar"]})
        return {
            "dispositivo": self.dispositivo,
            "nombre_origen": self.nombre_origen,
            "eyebrow": self.eyebrow(),
            "urls": urls,
            "pasos": pasos,
            "paso_actual": paso_actual,
            "total_pasos": len(pasos),
            "bajada": pasos[paso_actual - 1]["etiqueta"],
        }

    def resumen_persona(self, estado):
        """Lo que se muestra de la persona, venga del legajo o del Registro de Personas.

        `None` si no hay persona, o si el legajo que se eligió ya no existe.
        """

        if estado.get("ciudadano_id"):
            ciudadano = Ciudadano.objects.filter(pk=estado["ciudadano_id"]).first()
            if ciudadano is None:
                return None
            return {
                "nombre": ciudadano.nombre_completo,
                "dni": ciudadano.dni,
                "nacimiento": _nacimiento(ciudadano.fecha_nacimiento),
                "genero": ciudadano.get_genero_display(),
                "obra_social": ciudadano.obra_social,
                "domicilio": ciudadano.domicilio,
                "origen": "Legajo Ciudadano",
                "en_legajo": True,
                "legajo_url": reverse("legajos:ciudadano_detalle", args=[ciudadano.pk]),
                "ciudadano": ciudadano,
                "nota": "Estos datos vienen del Legajo Ciudadano y no se vuelven a preguntar. Si están mal, se corrigen allí.",
            }
        datos = estado.get("renaper")
        if datos:
            return {
                "nombre": f"{datos.get('nombre') or ''} {datos.get('apellido') or ''}".strip(),
                "dni": datos["dni"],
                "nacimiento": _nacimiento(datos.get("fecha_nacimiento")),
                "genero": dict(Ciudadano.Genero.choices).get(datos.get("genero") or "", ""),
                "obra_social": "",
                "domicilio": datos.get("domicilio") or "",
                "origen": "Registro de Personas",
                "en_legajo": False,
                "legajo_url": "",
                "nota": "Estos datos vienen del Registro de Personas. Al confirmar, la persona se da de alta en el Legajo Ciudadano.",
            }
        manual = estado.get("manual")
        if manual:
            return {
                "nombre": f"{manual.get('nombre') or ''} {manual.get('apellido') or ''}".strip(),
                "dni": manual["dni"],
                "nacimiento": _nacimiento(manual.get("fecha_nacimiento")),
                "genero": dict(Ciudadano.Genero.choices).get(manual.get("genero") or "", ""),
                "obra_social": "",
                "domicilio": "",
                "origen": "Carga manual",
                "en_legajo": False,
                "manual": True,
                "legajo_url": "",
                "nota": "La persona no está en el Legajo Ciudadano y el Registro de Personas no la encontró o no se pudo consultar. Al confirmar, se da de alta en el Legajo Ciudadano con los datos cargados a mano, sin validar.",
            }
        return None

    def volver_al_inicio(self, mensaje):
        """El legajo elegido ya no existe: se descarta el progreso y se vuelve a buscar."""

        self.limpiar()
        messages.error(self.request, mensaje)
        return redirect(self.urls()["persona"])


def _nacimiento(valor):
    """«01/01/2000 · 26 años», o vacío si no hay fecha (o no se entiende)."""

    fecha = fecha_o_none(valor)
    if fecha is None:
        return ""
    edad = edad_en_anios(fecha)
    return f"{fecha:%d/%m/%Y}" + (f" · {edad} años" if edad is not None else "")


class IngresoPersonaView(IngresoBaseView):
    """Paso 1: búsqueda por documento, sexo para el Registro de Personas, alta mínima y aviso de la red."""

    template_name = "programas/dispositivos/ingreso/paso_persona.html"
    paso = 1

    def render_paso(self, request, form, verificacion=None, alta=None, motivo="", sexo=None):
        """`alta` es el `IngresoAltaMinimaForm` cuando el paso ofrece el alta mínima y `sexo`, el
        `IngresoSexoForm` cuando pide el sexo para consultar el Registro de Personas."""

        contexto = self.contexto(1)
        contexto.update({"form": form, "verificacion": verificacion})
        if sexo is not None:
            contexto.update(
                {
                    "sexo_form": sexo,
                    "sexo_persona": self.huella_pide_sexo(self.estado().get("pide_sexo") or {}),
                }
            )
        if alta is not None:
            sin_registro = self.estado().get("sin_registro") or {}
            contexto.update(
                {
                    "alta_form": alta,
                    "alta_aviso": (
                        "No está en el Legajo Ciudadano"
                        + (f". {motivo}" if motivo else " ni en el Registro de Personas.")
                        + " Cargá sus datos para seguir con el ingreso."
                    ),
                    "alta_persona": self.huella_sin_registro(sin_registro),
                }
            )
        return render(request, self.template_name, contexto)

    def _form_buscar(self, *args, **kwargs):
        """El formulario del DNI, con las sugerencias de personas (Cambio 416).

        El gate del asistente (`puede_ingresar_persona`) ya corrió en `dispatch`, y es el mismo del
        endpoint de sugerencias (`puede_ingresar_persona`): quien llega acá puede usarlas.
        """

        url = reverse("dispositivos:personas_buscar", args=[self.dispositivo.pk])
        return IngresoPersonaForm(*args, url_sugerencias=url, **kwargs)

    def _alta_minima_form(self, sin_registro, data=None):
        return IngresoAltaMinimaForm(data, dni=sin_registro["dni"], sexo=sin_registro.get("sexo") or "")

    def _sexo_form(self, pide_sexo, data=None):
        return IngresoSexoForm(data, dni=pide_sexo["dni"])

    def get(self, request, pk):
        pedida = request.GET.get("plaza", "")
        # Solo dígitos ASCII: un superíndice pasa `isdigit()` y rompe `int()` (como `_entero` del mapa).
        if pedida.isascii() and pedida.isdecimal():
            # «Ingresar persona» desde una plaza del mapa: empieza un ingreso nuevo con esa plaza
            # sugerida. Solo la marca en el paso 2 si sigue siendo elegible; no la toma ni la valida acá.
            self.guardar({CLAVE_PLAZA_SUGERIDA: int(pedida)})
            return redirect(self.urls()["persona"])
        estado = self.estado()
        sin_registro = estado.get("sin_registro")
        if sin_registro and puede(request.user, CAP_CREAR_CIUDADANO):
            form = self._form_buscar(initial={"dni": sin_registro["dni"]})
            return self.render_paso(request, form, alta=self._alta_minima_form(sin_registro))
        pide_sexo = estado.get("pide_sexo")
        if pide_sexo and puede(request.user, CAP_CREAR_CIUDADANO):
            form = self._form_buscar(initial={"dni": pide_sexo["dni"]})
            return self.render_paso(request, form, sexo=self._sexo_form(pide_sexo))
        persona = self.resumen_persona(estado)
        form = self._form_buscar(initial={"dni": persona["dni"]} if persona else None)
        return self.render_paso(request, form)

    def _seguir_con(self, request, ciudadano, form):
        """La persona está en el legajo: aviso de la red o paso siguiente, como siempre."""

        verificacion = verificar_alojamiento_en_red(ciudadano, request.user)
        if verificacion.alojada:
            # El aviso llega antes de confirmar: la persona no avanza hasta que se
            # resuelva el egreso o el traslado. Fuera de alcance, solo se sabe que existe.
            return self.render_paso(request, form, verificacion)
        return self._guardar_y_seguir({"ciudadano_id": ciudadano.pk})

    def _con_sugerida(self, nuevo):
        """`nuevo` con la plaza sugerida del mapa, que sobrevive al cambio de persona del paso 1."""

        sugerida = self.estado().get(CLAVE_PLAZA_SUGERIDA)
        if sugerida is not None:
            nuevo[CLAVE_PLAZA_SUGERIDA] = sugerida
        return nuevo

    def _descartar_pendientes(self):
        """Una búsqueda nueva invalida la anterior: si corta con error no queda `sin_registro` ni `pide_sexo`."""

        estado = self.estado()
        descartadas = [estado.pop("sin_registro", None), estado.pop("pide_sexo", None)]
        if any(descartada is not None for descartada in descartadas):
            self.guardar(estado)

    def _guardar_y_seguir(self, nuevo):
        # El paso se guarda recién ahora, con el form válido; lo que dependía de la persona
        # anterior (la plaza) se descarta.
        self.guardar(self._con_sugerida(nuevo))
        return redirect(self.urls()["plaza"] if self.usa_plazas else self.urls()["confirmar"])

    def post(self, request, pk):
        if request.POST.get("accion") == "alta_minima":
            return self._post_alta_minima(request)
        if request.POST.get("accion") == "consultar_registro":
            return self._post_consultar_registro(request)
        # Cada consulta reemplaza a la anterior: DNI inválido o ya alojada cortan con error sin
        # persona nueva en la sesión, y ni el pedido de sexo ni la alta mínima viejos pueden volver.
        self._descartar_pendientes()
        form = self._form_buscar(request.POST)
        if not form.is_valid():
            return self.render_paso(request, form)
        dni = form.cleaned_data["dni"]

        ciudadano = buscar_ciudadano_por_dni(dni)
        if ciudadano is not None:
            return self._seguir_con(request, ciudadano, form)
        if not puede(request.user, CAP_CREAR_CIUDADANO):
            form.add_error("dni", "La persona no está en el Legajo Ciudadano y no tenés permiso para darla de alta.")
            return self.render_paso(request, form)
        # Sin legajo, el buscador no pide el sexo: se lo pide recién ahora, en su propio formulario, porque
        # el Registro de Personas lo exige. La sesión solo recuerda el DNI a la espera; no se consulta nada.
        pide_sexo = {"dni": dni}
        self.guardar(self._con_sugerida({"pide_sexo": pide_sexo}))
        return self.render_paso(request, form, sexo=self._sexo_form(pide_sexo))

    def _abrir_envio(self, request, clave, huella, formulario):
        """Lo común de los dos envíos del paso 1 (`pide_sexo` y `sin_registro`): `(pendiente, buscar, respuesta)`.

        Con `respuesta` no nula, el envío termina ahí: sin lo pendiente en la sesión se vuelve al paso 1; si la
        pantalla mostraba a otra persona (otra pestaña cambió la búsqueda) se vuelve a dibujar sin escribir ni
        consultar nada; y si alguien cargó a la persona al legajo mientras tanto, se sigue con ella sin duplicar.
        `formulario(pendiente)` arma el kwarg de `render_paso` que repite el formulario de ese envío.
        """

        if not puede(request.user, CAP_CREAR_CIUDADANO):
            raise PermissionDenied
        pendiente = self.estado().get(clave)
        if not pendiente:
            return None, None, redirect(self.urls()["persona"])
        dni = pendiente["dni"]
        buscar = self._form_buscar(initial={"dni": dni})
        if request.POST.get("persona") != huella(pendiente):
            messages.warning(request, AVISO_OTRA_PESTANA)
            return None, None, self.render_paso(request, buscar, **formulario(pendiente))
        ciudadano = buscar_ciudadano_por_dni(dni)
        if ciudadano is not None:
            return None, None, self._seguir_con(request, ciudadano, buscar)
        return pendiente, buscar, None

    def _post_consultar_registro(self, request):
        """Envío del sexo: el DNI sale de la sesión, no del POST. Recién acá se consulta el Registro."""

        pide_sexo, buscar, respuesta = self._abrir_envio(
            request, "pide_sexo", self.huella_pide_sexo, lambda pendiente: {"sexo": self._sexo_form(pendiente)}
        )
        if respuesta is not None:
            return respuesta
        dni = pide_sexo["dni"]
        sexo_form = self._sexo_form(pide_sexo, request.POST)
        if not sexo_form.is_valid():
            return self.render_paso(request, buscar, sexo=sexo_form)
        sexo = sexo_form.cleaned_data["sexo"]

        datos, motivo, fallecido = buscar_en_registro_de_personas(dni, sexo)
        if fallecido:
            self._descartar_pendientes()
            buscar = self._form_buscar({"dni": dni})
            buscar.is_valid()
            buscar.add_error("dni", motivo)
            return self.render_paso(request, buscar)
        if datos is None:
            # Ni el legajo ni el Registro la tienen: se ofrece el alta mínima. La sesión
            # solo recuerda qué se consultó; no hay persona elegida ni se escribe nada.
            sin_registro = {"dni": dni, "sexo": sexo}
            self.guardar(self._con_sugerida({"sin_registro": sin_registro}))
            return self.render_paso(request, buscar, alta=self._alta_minima_form(sin_registro), motivo=motivo)
        return self._guardar_y_seguir({"ciudadano_id": None, "renaper": datos, "sexo": sexo})

    def _post_alta_minima(self, request):
        """Envío del formulario chico: el DNI y el sexo salen de la sesión, no del POST."""

        sin_registro, buscar, respuesta = self._abrir_envio(
            request,
            "sin_registro",
            self.huella_sin_registro,
            lambda pendiente: {"alta": self._alta_minima_form(pendiente)},
        )
        if respuesta is not None:
            return respuesta
        dni = sin_registro["dni"]
        sexo = sin_registro.get("sexo") or ""
        alta = self._alta_minima_form(sin_registro, request.POST)
        if not alta.is_valid():
            return self.render_paso(request, buscar, alta=alta)
        datos = alta.cleaned_data
        fecha = datos["fecha_nacimiento"]
        manual = {
            "dni": dni,
            "nombre": datos["nombre"],
            "apellido": datos["apellido"],
            "fecha_nacimiento": fecha.isoformat() if fecha else None,
            "genero": datos["genero"],
        }
        return self._guardar_y_seguir({"ciudadano_id": None, "manual": manual, "sexo": sexo})


class IngresoPlazaView(IngresoBaseView):
    """Paso 2: el mapa de plazas. Elegir una plaza **no la reserva**: se toma al confirmar.

    Tocar una plaza del mapa (`?elegir=`) solo la marca en la pantalla y **no escribe la
    sesión**; la guarda «Continuar», que es un POST con la plaza y la persona que la
    pantalla mostraba.
    """

    template_name = "programas/dispositivos/ingreso/paso_plaza.html"
    paso = 2

    def _previo(self, estado):
        """Redirige al paso anterior si falta la persona, o al final si no hay plazas."""

        if not self.hay_persona(estado):
            return redirect(self.urls()["persona"])
        if not self.usa_plazas:
            return redirect(self.urls()["confirmar"])
        return None

    def mapa(self):
        """`(sectores, elegibles)` del dispositivo, calculado una sola vez por petición."""

        if not hasattr(self, "_mapa"):
            self._mapa = plazas_para_ingresar(
                self.dispositivo,
                puede_ver_personas=puede(self.request.user, CAP_VER_CIUDADANO),
                plaza_propia_id=self.plaza_propia(),
                usuario=self.request.user,
            )
        return self._mapa

    def plaza_propia(self):
        """La plaza que la persona tiene reservada o prestada aquí: para ella es elegible y se sugiere."""

        if not hasattr(self, "_plaza_propia"):
            self._plaza_propia = plaza_reservada_de(self.estado().get("ciudadano_id"), self.dispositivo)
        return self._plaza_propia

    def tension(self):
        """Cómo se lee la ocupación del dispositivo, de la fuente única (`services.ocupacion`).

        El mockup avisa en el paso 2 cuando la ocupación es crítica, con los umbrales del
        tipo. No bloquea nada: el ingreso sigue disponible y el aviso lo dice. Son las tres
        consultas fijas del censo, una sola vez por petición —el mapa no las comparte:
        `plazas_para_ingresar` filtra las plazas por el tipo y sus cifras no son el censo—.
        """

        if not hasattr(self, "_tension"):
            conteo = (
                ocupacion_de_plazas(
                    self.dispositivo,
                    q_sectores=q_edificios_en_alcance(self.request.user, CAP_ADMITIR, "dispositivo_id", "edificio_id"),
                )
                .de(self.dispositivo)
                .conteo
            )
            self._tension = tension_de_ocupacion(conteo, tipo=self.dispositivo.tipo)
        return self._tension

    def render_paso(self, request, estado, persona, elegida=None, error="", aviso=""):
        sectores, elegibles = self.mapa()
        tension = self.tension()
        url_plaza = self.urls()["plaza"]
        for item in sectores:
            for plaza in item["plazas"]:
                plaza["seleccionada"] = plaza["pk"] == elegida
                if plaza["pk"] in elegibles:
                    plaza["url"] = con_parametro(url_plaza, "elegir", plaza["pk"])
        contexto = self.contexto(2)
        contexto.update(
            {
                "sectores": sectores,
                "leyenda": LEYENDA_PLAZAS,
                "hay_disponibles": bool(elegibles),
                "plaza_obligatoria": self.dispositivo.tipo.plaza_obligatoria_al_ingresar,
                # Solo cuando hay que avisar: qué es «crítica» lo decide el servicio con los
                # umbrales del tipo, y el texto se arma acá —el template no concatena cifras—.
                "aviso_ocupacion": (
                    f"Ocupación {tension.etiqueta.lower()} ({tension.porcentaje} %)."
                    if tension.nivel == NIVEL_CRITICA
                    else ""
                ),
                "persona": persona,
                "mostrado": self.mostrado(estado, elegida),
                "error": error,
                "aviso": aviso,
            }
        )
        return render(request, self.template_name, contexto)

    def get(self, request, pk):
        estado = self.estado()
        previo = self._previo(estado)
        if previo:
            return previo
        persona = self.resumen_persona(estado)
        if persona is None:
            return self.volver_al_inicio("La persona elegida ya no está en el Legajo Ciudadano. Buscala de nuevo.")
        error = estado.pop("error_plaza", "")
        if error:
            self.guardar(estado)

        _sectores, elegibles = self.mapa()
        pedida = request.GET.get("elegir")
        if pedida:
            if pedida.isdigit() and int(pedida) in elegibles:
                return self.render_paso(request, estado, persona, int(pedida), error)
            return self.render_paso(request, estado, persona, None, "Esa plaza ya no está disponible. Elegí otra.")
        # Al volver desde «Confirmar», la plaza guardada sigue marcada si todavía se puede elegir.
        guardada = estado.get("plaza_id")
        if guardada in elegibles:
            return self.render_paso(request, estado, persona, guardada, error)
        # La plaza desde la que se abrió el asistente en el mapa, si todavía se puede elegir.
        sugerida = estado.get(CLAVE_PLAZA_SUGERIDA)
        if sugerida in elegibles:
            return self.render_paso(request, estado, persona, sugerida, error)
        # Sin plaza elegida, la que la persona ya tenía guardada llega marcada: es la suya.
        propia = self.plaza_propia()
        return self.render_paso(request, estado, persona, propia if propia in elegibles else None, error)

    def post(self, request, pk):
        """«Continuar» con la plaza marcada, o «Continuar sin plaza» si el tipo no la exige."""

        estado = self.estado()
        previo = self._previo(estado)
        if previo:
            return previo
        persona = self.resumen_persona(estado)
        if persona is None:
            return self.volver_al_inicio("La persona elegida ya no está en el Legajo Ciudadano. Buscala de nuevo.")
        if not self.misma_persona(estado):
            return self.render_paso(request, estado, persona, aviso=AVISO_OTRA_PESTANA)

        if request.POST.get("sin_plaza"):
            if self.dispositivo.tipo.plaza_obligatoria_al_ingresar:
                return self.render_paso(
                    request, estado, persona, error="Este tipo de dispositivo exige asignar una plaza al ingresar."
                )
            estado.update({"plaza_id": None, "plaza_decidida": True})
            self.guardar(estado)
            return redirect(self.urls()["confirmar"])

        pedida = request.POST.get("plaza") or ""
        if not pedida:
            return self.render_paso(request, estado, persona, error="Elegí una plaza disponible en el mapa.")
        _sectores, elegibles = self.mapa()
        if not (pedida.isdigit() and int(pedida) in elegibles):
            return self.render_paso(request, estado, persona, error="Esa plaza ya no está disponible. Elegí otra.")
        estado.update({"plaza_id": int(pedida), "plaza_decidida": True})
        self.guardar(estado)
        return redirect(self.urls()["confirmar"])


def _unir_con_y(nombres):
    """«A», «A y B», «A, B y C»."""

    nombres = list(nombres)
    if len(nombres) <= 1:
        return "".join(nombres)
    return ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _aviso_reserva_en_otro_dispositivo(nombres, fuera_de_alcance):
    """El texto del aviso de «Confirmar»: la reserva en otro dispositivo se libera al confirmar (Cambio 412)."""

    if not nombres and not fuera_de_alcance:
        return ""
    if nombres and not fuera_de_alcance:
        donde = "en " + _unir_con_y(nombres)
        plural = len(nombres) > 1
    else:
        donde = "en otro dispositivo de la red"
        plural = False
        if nombres:
            donde = "en " + ", ".join(nombres) + " y en otro dispositivo de la red"
            plural = True
    if plural:
        return f"Tiene reservas vigentes {donde}: al confirmar el ingreso se liberan."
    return f"Tiene una reserva vigente {donde}: al confirmar el ingreso se libera."


class IngresoConfirmarView(IngresoBaseView):
    """Paso final: resumen, aviso de la red y escritura con la plaza revalidada y bloqueada."""

    template_name = "programas/dispositivos/ingreso/paso_confirmar.html"

    def _previo(self, estado):
        if not self.hay_persona(estado):
            return redirect(self.urls()["persona"])
        if self.usa_plazas and not estado.get("plaza_decidida"):
            return redirect(self.urls()["plaza"])
        return None

    def _formulario(self, estado, data=None, files=None):
        """El formulario de «Ingreso» del tipo, o ``None`` si no pide ninguno. Lo no-archivo que quedó de
        un intento que rebotó al paso de la plaza vuelve precargado (``estado["formulario"]``)."""

        return formulario_de_momento_para(
            self.dispositivo.tipo_id,
            MomentoFormulario.INGRESO,
            data,
            files,
            guardadas=estado.get("formulario"),
        )

    def render_paso(self, request, estado, persona, form, aviso="", formulario=None):
        ciudadano = persona.get("ciudadano")
        verificacion = verificar_alojamiento_en_red(ciudadano, request.user) if ciudadano else None
        plaza = None
        if estado.get("plaza_id"):
            plaza = Plaza.objects.select_related("sector").filter(pk=estado["plaza_id"]).first()
        contexto = self.contexto(3 if self.usa_plazas else 2)
        nombres, fuera = reservas_en_otros_dispositivos(estado.get("ciudadano_id"), self.dispositivo, request.user)
        contexto.update(
            {
                "aviso_reserva": _aviso_reserva_en_otro_dispositivo(nombres, fuera),
                "form": form,
                "resumen": {"persona": persona, "plaza": plaza},
                "mostrado": self.mostrado(estado, estado.get("plaza_id")),
                "verificacion": verificacion,
                "aviso": aviso,
                "url_anterior": self.urls()["plaza" if self.usa_plazas else "persona"],
            }
        )
        if formulario is not None:
            contexto.update(
                {
                    "formulario_tipo": formulario,
                    "formulario_titulo": "Formulario de ingreso",
                    "formulario_nota": (
                        f"Lo pide el tipo «{formulario.diseno.tipo_dispositivo.nombre}». "
                        "Los campos con * son obligatorios para confirmar el ingreso."
                    ),
                }
            )
        return render(request, self.template_name, contexto)

    def get(self, request, pk):
        estado = self.estado()
        previo = self._previo(estado)
        if previo:
            return previo
        persona = self.resumen_persona(estado)
        if persona is None:
            return self.volver_al_inicio("La persona elegida ya no está en el Legajo Ciudadano. Buscala de nuevo.")
        return self.render_paso(request, estado, persona, IngresoConfirmarForm(), formulario=self._formulario(estado))

    def _es_lo_mostrado(self, estado):
        """¿Persona y plaza del POST son las de la sesión? Si falta alguna, no."""

        plaza = self.request.POST.get("plaza")
        if plaza is None:
            return False
        esperada = "" if estado.get("plaza_id") is None else str(estado["plaza_id"])
        return self.misma_persona(estado) and plaza == esperada

    def post(self, request, pk):
        estado = self.estado()
        previo = self._previo(estado)
        if previo:
            return previo
        persona = self.resumen_persona(estado)
        if persona is None:
            return self.volver_al_inicio("La persona elegida ya no está en el Legajo Ciudadano. Buscala de nuevo.")
        if estado.get("manual") and not puede(request.user, CAP_CREAR_CIUDADANO):
            # El alta se escribe recién acá: la capacidad se vuelve a comprobar.
            raise PermissionDenied
        form = IngresoConfirmarForm(request.POST)
        if not self._es_lo_mostrado(estado):
            # Otra pestaña cambió la persona o la plaza: no se escribe nada y se vuelve a
            # mostrar el resumen con lo que hay ahora, que es lo único que se puede confirmar.
            return self.render_paso(
                request,
                estado,
                persona,
                IngresoConfirmarForm(),
                AVISO_OTRA_PESTANA,
                formulario=self._formulario(estado),
            )
        formulario = self._formulario(estado, request.POST, request.FILES)
        # Las dos partes se validan siempre, para mostrar todos los errores juntos. Los obligatorios
        # del formulario del tipo bloquean el ingreso: antes de llamar al servicio no se escribe nada.
        valido = form.is_valid()
        if formulario is not None:
            valido = not formulario.errores_completos() and valido
        if not valido:
            return self.render_paso(request, estado, persona, form, formulario=formulario)

        try:
            estadia = self._confirmar(request, estado, form, formulario)
        except AlojamientoEnLaRed as error:
            form.add_error(None, error.verificacion.mensaje)
            return self.render_paso(request, estado, persona, form, formulario=formulario)
        except Ciudadano.DoesNotExist:
            return self.volver_al_inicio("La persona elegida ya no está en el Legajo Ciudadano. Buscala de nuevo.")
        except Plaza.DoesNotExist:
            return self._volver_a_la_plaza(estado, "La plaza elegida ya no existe. Elegí otra.", formulario)
        except ValidationError as error:
            errores = getattr(error, "message_dict", None) or {"__all__": error.messages}
            if "plaza" in errores or "reserva" in errores:
                # Otro operador la tomó (o la sacaron de servicio, o la reserva dejó de
                # valer) desde que se eligió: se vuelve al paso que la eligió, con el
                # motivo, y no se reintenta solo.
                return self._volver_a_la_plaza(
                    estado, " ".join(errores.get("plaza", []) + errores.get("reserva", [])), formulario
                )
            for campo, mensajes in errores.items():
                for mensaje in mensajes:
                    form.add_error(campo if campo in form.fields else None, mensaje)
            return self.render_paso(request, estado, persona, form, formulario=formulario)

        self.limpiar()
        messages.success(request, f"{estadia.ciudadano.nombre_completo} ingresó a {self.dispositivo.nombre}.")
        return redirect(self.url_origen)

    @archivos_atomicos
    def _confirmar(self, request, estado, form, formulario):
        """El ingreso y, si el tipo lo pide, sus respuestas: **una** transacción. El servicio de siempre
        no cambia; si guardar las respuestas falla se deshace también la estadía (y el alta del legajo), y
        `archivos_atomicos` borra el archivo que ya se hubiera escrito."""

        return ingresar_con_formulario(
            dispositivo=self.dispositivo,
            usuario=request.user,
            ciudadano_id=estado.get("ciudadano_id"),
            datos_renaper=estado.get("renaper"),
            datos_manual=estado.get("manual"),
            plaza_id=estado.get("plaza_id"),
            fecha_ingreso=form.cleaned_data["fecha_ingreso"],
            formulario=(
                FormularioDeLaApp(formulario.diseno, formulario.foto, formulario.respuestas(), formulario.archivos())
                if formulario is not None
                else None
            ),
        )

    def _volver_a_la_plaza(self, estado, mensaje, formulario=None):
        if formulario is not None:
            # Lo no-archivo se conserva para cuando vuelva a «Confirmar»; el archivo se vuelve a elegir.
            estado["formulario"] = formulario.respuestas_sin_archivos()
        estado.pop("plaza_id", None)
        estado.pop("plaza_decidida", None)
        estado["error_plaza"] = mensaje
        self.guardar(estado)
        return redirect(self.urls()["plaza"])
