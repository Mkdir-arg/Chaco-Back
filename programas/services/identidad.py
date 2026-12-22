"""Identificación de la persona en cascada (Cambio 57).

Antes la identidad salía solo de Base de Personas del Chaco («Gran Base»). Con
la fuente caída todo entraba sin validar y nada se podía aprobar. Ahora el
orden es **padrón de la convocatoria → Base de Personas (si está activa) →
manual**, el mismo para el link público y para la app de campo, y siempre en
el servidor.

El padrón se consulta **primero, siempre**: no es un plan B que se activa
cuando la Gran Base se cae. Si la persona figura con nombre y apellido queda
validada por padrón y la Gran Base solo suma: la confirma y, si difiere,
manda ella (RN-6). ``PERSONAS_API_ACTIVA=false`` no cambia el resultado de
quien está en el padrón; le saca la espera del timeout a una API que no
responde y evita el error en el log.

«Fallecido» solo puede venir de la Gran Base (RN-9): el padrón no lo sabe.
"""

from __future__ import annotations

import unicodedata
from datetime import date
from http import HTTPStatus

from django.conf import settings
from django.utils.dateparse import parse_date

from programas.models import Formulario
from programas.services.padron import (
    datos_de_fila,
    fila_padron,
    identidad_del_caso,
    normalizar_dni,
    normalizar_sexo,
    objetivo_con_identidad,
)
from programas.services.personas import consultar_persona

ORIGEN_PADRON = "padron"
ORIGEN_PERSONAS = "personas"
ORIGEN_LEGAJO = "legajo"
ORIGEN_MANUAL = "manual"
#: Los dos orígenes que acreditan identidad: el resto es lo que la persona dijo.
ORIGENES_ACREDITADOS = (ORIGEN_PADRON, ORIGEN_PERSONAS)

CAMPOS_COMPARADOS = ("nombre", "apellido", "fecha_nacimiento")

#: Clave de ``Formulario.datos_siis`` con la identidad acreditada de un caso cuyo
#: legajo ya existía y dice otra cosa (SIIS-08). Empieza con ``_`` porque el
#: resto de las claves de ``datos_siis`` son campos del payload y esta no lo es:
#: ``armar_payload`` nunca la lee como una corrección.
CLAVE_IDENTIDAD_ACREDITADA = "_identidad_acreditada"


def texto_comparable(valor):
    """Sin acentos, sin mayúsculas y con un solo espacio: «Peréz» == «PEREZ»."""
    plano = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode().casefold()
    return " ".join(plano.split())


def _fecha_comparable(valor):
    if isinstance(valor, date):
        return valor
    return parse_date(str(valor or "").strip()[:10])


def diferencias_con_el_legajo(ciudadano, acreditada):
    """``{campo: (lo del legajo, lo acreditado)}`` de lo que no coincide (SIIS-08).

    Solo compara los campos donde **los dos** tienen valor: que el legajo no
    tenga fecha de nacimiento no es un conflicto de identidad, es un dato que
    falta, y el payload ya lo reclama por su cuenta.
    """
    acreditada = acreditada if isinstance(acreditada, dict) else {}
    diferencias = {}
    for campo in CAMPOS_COMPARADOS:
        del_legajo = getattr(ciudadano, campo, None)
        acreditado = acreditada.get(campo)
        if campo == "fecha_nacimiento":
            del_legajo, acreditado = _fecha_comparable(del_legajo), _fecha_comparable(acreditado)
            iguales = del_legajo == acreditado
        else:
            iguales = texto_comparable(del_legajo) == texto_comparable(acreditado)
        if not del_legajo or not acreditado:
            continue
        if not iguales:
            diferencias[campo] = (str(del_legajo), str(acreditado))
    return diferencias


def sexo_protegido(formulario):
    """¿El sexo del legajo ya no se puede editar a mano desde este caso? (B-SEG-02)

    El legajo es uno solo para todos los casos de la persona, así que vale la regla
    más estricta: alcanza con que **alguno** tenga la identidad validada, sea del
    segmento que sea. Un legajo sin sexo se puede completar siempre. Si el caso no tiene
    legajo vale lo mismo para el sexo declarado.

    Usa ``persona_validada`` si el caso ya lo trae anotado (:func:`casos_validados_de`).
    """
    if not identidad_del_caso(formulario)[1]:
        return False
    if formulario.validado_renaper:
        return True
    if not formulario.ciudadano_id:
        return False
    anotado = getattr(formulario, "persona_validada", None)
    return anotado if anotado is not None else casos_validados_de(formulario.ciudadano_id).exists()


def casos_validados_de(ciudadano_id):
    """Los casos de la persona con la identidad validada. Acepta un ``OuterRef``."""
    return Formulario.objects.filter(ciudadano_id=ciudadano_id, validado_renaper=True)


def gran_base_activa():
    """¿Se consulta Base de Personas? Apagada por configuración cuando el
    servicio no responde (``PERSONAS_API_ACTIVA``)."""
    return bool(getattr(settings, "PERSONAS_API_ACTIVA", True))


_SIN_BUSCAR = object()


def identificar(objetivo, dni, sexo, fila=_SIN_BUSCAR):
    """Resuelve la identidad de ``dni`` + ``sexo`` contra el padrón efectivo de
    ``objetivo`` (un relevamiento o una convocatoria, Cambio 74) y la Gran Base.

    ``fila``: la fila del padrón efectivo si quien llama ya la buscó (el paso 1
    del link la necesita antes, para saber si el documento está habilitado);
    ``None`` vale como «buscada y no está». Sin el argumento se busca acá.

    Devuelve un dict con:

    - ``origen``: ``"padron"`` | ``"personas"`` | ``"manual"``.
    - ``validado``: True si hay nombre y apellido de una fuente confiable.
    - ``datos``: ``{nombre, apellido, fecha_nacimiento (ISO), localidad_id,
      localidad_texto}`` o ``None``.
    - ``fallecido``: True si la Gran Base informó fallecimiento (corta el flujo).
    - ``error``: mensaje de la Gran Base cuando no pudo responder.
    - ``diferencias``: ``{campo: (padron, gran_base)}`` cuando ambas fuentes
      tenían datos y no coinciden (para la traza).

    ``objetivo`` puede ser ``None`` (consulta sin padrón: solo Gran Base).
    """
    dni, sexo = normalizar_dni(dni), normalizar_sexo(sexo)
    resultado = {
        "origen": ORIGEN_MANUAL,
        "validado": False,
        "datos": None,
        "fallecido": False,
        "error": "",
        # True cuando la Gran Base respondió bien pero el DNI no está en la
        # fuente: no es una falla del servicio, es una persona que no figura.
        "no_encontrado": False,
        "diferencias": {},
    }
    if not dni or not sexo:
        return resultado

    if fila is _SIN_BUSCAR:
        fila = fila_padron(objetivo, dni, sexo) if objetivo is not None else None
    if fila is not None and fila.tiene_identidad:
        resultado.update(origen=ORIGEN_PADRON, validado=True, datos=datos_de_fila(fila))

    if not gran_base_activa():
        return resultado

    respuesta = consultar_persona(dni, sexo)
    if respuesta.get("fallecido"):
        resultado["fallecido"] = True
        return resultado
    if not respuesta.get("success"):
        # Con padrón, la persona ya quedó validada: el error solo se informa.
        resultado["error"] = respuesta.get("error") or ""
        resultado["no_encontrado"] = bool(respuesta.get("not_found"))
        return resultado

    datos = respuesta.get("data") or {}
    if not (datos.get("nombre") and datos.get("apellido")):
        return resultado

    oficiales = {
        "nombre": datos.get("nombre") or "",
        "apellido": datos.get("apellido") or "",
        "fecha_nacimiento": datos.get("fecha_nacimiento") or "",
        "localidad_id": None,
        "localidad_texto": "",
    }
    if resultado["datos"]:
        del_padron = resultado["datos"]
        resultado["diferencias"] = {
            campo: (del_padron.get(campo) or "", oficiales[campo])
            for campo in CAMPOS_COMPARADOS
            if oficiales[campo] and str(del_padron.get(campo) or "") != str(oficiales[campo])
        }
        # La Gran Base no trae localidad: se conserva la del padrón.
        oficiales["localidad_id"] = del_padron.get("localidad_id")
        oficiales["localidad_texto"] = del_padron.get("localidad_texto") or ""
        if not oficiales["fecha_nacimiento"]:
            oficiales["fecha_nacimiento"] = del_padron.get("fecha_nacimiento") or ""
    resultado.update(origen=ORIGEN_PERSONAS, validado=True, datos=oficiales)
    return resultado


def identificar_en_legajo(dni):
    """Los datos de identidad del legajo registrado con ese DNI, o ``None``.

    Es la parte de legajos de la consulta de Emergencia. Usa la regla única de
    :func:`programas.services.ingreso.buscar_ciudadano_por_dni` —la misma que usa
    ``crear_caso`` para el responsable—: cuenta el legajo **activo o no y con
    cualquier género** (Cambio 486). Si la consulta lo ocultara, la app ofrecería
    cargar a mano un nombre que el alta después descartaría, porque el DNI es único.
    """
    from programas.services.ingreso import buscar_ciudadano_por_dni

    dni = normalizar_dni(dni)
    if not dni:
        return None
    ciudadano = buscar_ciudadano_por_dni(dni)
    if ciudadano is None:
        return None
    return {
        "nombre": ciudadano.nombre,
        "apellido": ciudadano.apellido,
        "fecha_nacimiento": ciudadano.fecha_nacimiento.isoformat() if ciudadano.fecha_nacimiento else "",
        "localidad_id": ciudadano.localidad_id,
        "localidad_texto": ciudadano.localidad.nombre if ciudadano.localidad_id else "",
        # Solo F y M mapean limpio al contrato; «X» (no binario) o vacío no se inventa.
        "sexo": ciudadano.genero if ciudadano.genero in ("F", "M") else "",
    }


def _respuesta_del_legajo(del_legajo):
    """El 200 de una persona encontrada en los legajos: el mismo cuerpo con sexo y sin sexo."""
    return {"success": True, "origen": ORIGEN_LEGAJO, "data": del_legajo, "datos_api": {}}, HTTPStatus.OK


def _consulta_solo_en_legajos(dni):
    """La consulta de Emergencia sin sexo: solo el legajo con ese DNI, nunca Base de Personas."""
    del_legajo = identificar_en_legajo(dni)
    if del_legajo is None:
        return (
            {"success": False, "no_en_legajo": True, "error": "No figura en los legajos de DATAÑACH."},
            HTTPStatus.NOT_FOUND,
        )
    del_legajo.update(dni=dni)
    return _respuesta_del_legajo(del_legajo)


def responder_consulta_de_persona(entrada, relevamientos_de=None, buscar_en_legajos=False):
    """La consulta de identidad de la app de campo: valida, identifica y devuelve ``(cuerpo, status)``.

    No conoce HTTP ni DRF: quien llama arma la respuesta. ``entrada`` es el serializer de la consulta ya construido
    con los datos y sin validar (``ConsultaPersonaSerializer``, o ``ConsultaPersonaEmergenciaSerializer`` si el sexo
    puede faltar); acá se valida, para que el 400 sea el mismo en todas las puertas.

    La comparten ``POST /api/becas/personas/consultar/`` y
    ``POST /api/emergencia/personas/consultar/`` (hallazgo H2 del plan de Emergencia), más «Buscar
    persona» del backoffice (Cambio 649): mismo cuerpo, mismos códigos y el mismo :func:`identificar`. Lo único que
    cambia es **contra qué padrones** se busca antes de salir a Base de Personas:

    * ``relevamientos_de(relevamiento_id)`` devuelve los relevamientos cuyo padrón se mira
      (Becas: los del territorial).
    * Sin ``relevamientos_de`` no hay padrón: se consulta solo Base de Personas (Emergencia,
      que no tiene convocatorias). Un ``relevamiento`` que venga en el cuerpo se ignora.

    * ``buscar_en_legajos`` (solo Emergencia): si hay un legajo registrado con ese DNI
      (activo o no, de cualquier género), responde **el legajo** (``origen: "legajo"``),
      aunque Base de Personas la haya encontrado con otros datos: es la persona de la que
      ``crear_caso`` va a colgar el caso (Cambio 486). Una persona que Base de Personas
      informa fallecida sigue siendo 404. Becas no lo activa y no cambia.

      Con ``buscar_en_legajos`` el sexo además **puede faltar** (Cambio 522): sin sexo se busca
      **solo en legajos**, sin llamar a Base de Personas: 200 con el legajo o 404
      ``no_en_legajo``. Con sexo F/M sigue pasando por Base de Personas (fallecida, 502), pero
      cuando responde el legajo el ``sexo`` de la respuesta es **siempre el del legajo**, nunca el
      de la consulta (#1301). Un sexo inválido sigue siendo 400.

    El permiso y el throttle son de cada vista; acá no se decide quién puede preguntar.
    """
    if not entrada.is_valid():
        # El cuerpo del 400 es el de siempre: la app en producción lee `error`,
        # no el diccionario de campos que devolvería `raise_exception=True`. En Emergencia el
        # texto también nombra el sexo aunque ahí sea opcional: se deja igual a propósito para
        # no cambiarle el contrato a la app publicada (contrato-app-emergencia.md §4).
        return {"success": False, "error": "DNI y sexo (F o M) son requeridos."}, HTTPStatus.BAD_REQUEST
    dni = entrada.validated_data["dni"]
    sexo = entrada.validated_data.get("sexo", "")

    if buscar_en_legajos and not sexo:
        return _consulta_solo_en_legajos(dni)

    # Cascada del Cambio 57 en el servidor: padrón de la convocatoria → Base de
    # Personas (si está activa) → manual. Mismo contrato de respuesta que antes;
    # se suma ``origen`` para que la app lo repita en ``datos_identificacion``.
    relevamientos = relevamientos_de(entrada.validated_data.get("relevamiento")) if relevamientos_de else []
    # El padrón efectivo se mira para todos los relevamientos vigentes de una
    # vez; la Gran Base se consulta una sola vez (no depende del relevamiento).
    elegido = objetivo_con_identidad(relevamientos, dni, sexo) or (relevamientos[0] if relevamientos else None)
    resultado = identificar(elegido, dni, sexo)

    if resultado["fallecido"]:
        return (
            {"success": False, "fallecido": True, "error": "Base de Personas informa que la persona falleció."},
            HTTPStatus.NOT_FOUND,
        )
    if buscar_en_legajos:
        del_legajo = identificar_en_legajo(dni)
        if del_legajo is not None:
            # El sexo es el del legajo, venga o no `sexo` en la consulta (#1301).
            del_legajo.update(dni=dni)
            return _respuesta_del_legajo(del_legajo)
    if not resultado["validado"]:
        if resultado["error"] and not resultado["no_encontrado"]:
            # La Gran Base falló (no "no la encontró"): 502, como antes.
            return {"success": False, "error": resultado["error"]}, HTTPStatus.BAD_GATEWAY
        return (
            {
                "success": False,
                "error": resultado["error"]
                or "La persona no figura con datos en el padrón y Base de Personas no pudo validarla.",
            },
            HTTPStatus.NOT_FOUND,
        )

    datos = dict(resultado["datos"] or {})
    datos.update(dni=dni, sexo=sexo)
    return {"success": True, "origen": resultado["origen"], "data": datos, "datos_api": {}}, HTTPStatus.OK
