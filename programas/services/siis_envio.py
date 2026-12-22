"""Alta de beneficiarios aprobados en la tabla intermedia de SIIS.

Módulo puro: arma el payload de los 30 campos del manual M2M v4.2 a partir del
ciudadano, las respuestas del formulario marcadas con un ``destino_siis`` y las
correcciones del coordinador (``Formulario.datos_siis``). Lo que no se puede
resolver queda en ``faltantes`` y el envío no se hace; cada intento deja un
:class:`~programas.models.EnvioSIIS`.
"""

import re
import unicodedata
from datetime import date

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.dni import dni_valido
from core.edad import MAYORIA_DE_EDAD, edad_en_anios
from programas.models import EnvioSIIS, Formulario, PreguntaGlobal
from programas.services.dashboard_becas import respuesta_de
from programas.services.marca_de_oficio import CODIGO_ERROR as CODIGO_ALTA_DE_OFICIO
from programas.services.marca_de_oficio import es_alta_de_oficio
from programas.services.padron import normalizar_dni
from programas.services.respuestas import campos_de
from programas.services.siis import (
    CODIGO_AMBIENTE_NO_PRD,
    MENSAJE_AMBIENTE_NO_PRD,
    RESULTADO_INCIERTO,
    RESULTADO_NO_ENVIADO,
    RESULTADO_OK,
    RESULTADO_RECHAZADO,
    CatalogoSinCopiaLocal,
    SiisCatalogError,
    cargar_beneficiario,
    catalogo,
    catalogo_local,
)

TDOC_DNI = 1
BARRIO_MINIMO = 4
LARGO_TEXTO = 50
LARGO_CELULAR = 10

# Cambio 89: convención para el domicilio sin altura.
#
# SIIS exige un entero en ``nro_actual`` y el 38% de los casos relevados no lo
# tiene: la gente contestó «S/N», «0», «Planta Urbana» o directamente el nombre
# de la calle sin número. Sin esto, 2.405 personas no se pueden informar.
#
# Es una decisión del PM, tomada sabiendo el costo: cuando no hay altura **no
# viaja tampoco el nombre de la calle**, aunque el relevamiento lo tenga. Se
# eligió que los dos campos vayan juntos para que en SIIS quede claro que el
# domicilio es aproximado, en vez de una calle real con una altura inventada.
CALLE_SIN_NUMERO = "Planta urbana sin número"
ALTURA_SIN_NUMERO = 1
_PESOS_CUIL = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
_PALABRAS_DIRECCION = {"piso", "dpto", "depto", "dto", "departamento", "de", "y", "casa", "mz", "mza", "manzana"}
_FRASE_PISO_DPTO = r"\b(?:piso|dpto|depto|dto|departamento)\.?\s*([A-Za-z0-9]{1,3})\b"


class CatalogoNoDisponible(Exception):
    """SIIS no devolvió un catálogo: el envío se reintenta, no se corrige."""


class CopiaDeCatalogoFaltante(CatalogoNoDisponible):
    """La copia local del catálogo todavía no existe: **no se tocó la red**.

    Se reintenta igual que el resto, pero lo que hay que hacer es otra cosa
    —correr ``sincronizar_programas_siis`` o esperar al CronJob de las 04:00—,
    así que lleva su propio ``codigo_error`` y su propio mensaje.
    """


#: ``EnvioSIIS.codigo_error`` de un envío que no salió porque falta la copia.
CODIGO_SIN_COPIA_CATALOGO = "CATALOGO_SIN_COPIA"


# ---------------------------------------------------------------------------
# CUIL
# ---------------------------------------------------------------------------
def _verificador(prefijo, dni):
    base = f"{prefijo:02d}{dni}"
    suma = sum(int(c) * p for c, p in zip(base, _PESOS_CUIL))
    return 11 - (suma % 11)


def calcular_cuil(dni, sexo):
    """``(prefijo, dígito)`` con el algoritmo estándar de módulo 11.

    Prefijo 20 (M) / 27 (F). Si el verificador da 10, el prefijo pasa a 23 y el
    dígito es 9 (M) o 4 (F); si da 11, el dígito es 0.
    """
    dni = re.sub(r"\D", "", str(dni or "")).zfill(8)[-8:]
    es_mujer = str(sexo or "").upper() == "F"
    prefijo = 27 if es_mujer else 20
    digito = _verificador(prefijo, dni)
    if digito == 11:
        digito = 0
    elif digito == 10:
        prefijo = 23
        digito = 4 if es_mujer else 9
    return prefijo, digito


#: Los prefijos que la AFIP asigna: 20, 23, 24 y 27 a personas humanas; 30, 33 y
#: 34 a personas jurídicas. Cualquier otro no es un CUIL/CUIT que exista.
PREFIJOS_CUIL = frozenset({20, 23, 24, 27, 30, 33, 34})


def cuil_valido(cuil):
    """``True`` si ``cuil`` es un CUIL/CUIT que puede existir: 11 dígitos, prefijo
    de :data:`PREFIJOS_CUIL` y verificador que cierra por módulo 11.

    El verificador sale de :func:`_verificador`, el mismo que usa
    :func:`calcular_cuil`, para no tener dos copias del algoritmo. El caso
    especial de la AFIP —si con 20/27 el verificador da 10, el CUIL emitido es
    ``23-…-9`` (M) o ``23-…-4`` (F)— no necesita rama propia: el peso del ``23``
    (2·5 + 3·4 = 22) es múltiplo de 11, así que el módulo 11 con prefijo 23 da
    justo 9 o 4 en esos documentos. ``CuilValidoTests`` lo fija contra
    ``calcular_cuil``. Un verificador que da 10 con el prefijo respondido no
    corresponde a ningún CUIL emitido: no es válido.
    """
    digitos = _digitos(cuil)
    if len(digitos) != 11:
        return False
    prefijo = int(digitos[:2])
    if prefijo not in PREFIJOS_CUIL:
        return False
    esperado = _verificador(prefijo, digitos[2:10])
    if esperado == 11:
        esperado = 0
    return esperado == int(digitos[10])


#: Los dos campos del catálogo que traen un CUIL **emitido**, no deducido: los
#: completa ``completar_casos_renaper`` cruzando contra ``ciudadanos_renaper``, y
#: también se pueden responder a mano. Se buscan por su texto normalizado, igual
#: que ese comando, para no depender del id del requisito (hoy ``rn-26`` y
#: ``rn-29``, pero el catálogo lo edita el PM desde la pantalla).
#: Literales y no ``clave_nombre("Cuit Alumno")``: el normalizador se define más
#: abajo en el módulo. Que los dos textos sigan normalizando a esto lo fija
#: ``CuilRealDelCasoTests.test_los_textos_del_catalogo_normalizan_a_las_claves``.
TEXTO_CUIL_TITULAR = "cuit alumno"
TEXTO_CUIL_APODERADO = "cuil apoderado"


def _cuil_respondido(formulario, texto_normalizado):
    """Los dígitos del CUIL que el caso respondió en ese campo, o ``""``.

    Se lee de la **foto** del caso (``definicion``), que es donde vive el texto
    de cada campo, y no del catálogo de hoy: así no hay una consulta por caso en
    el masivo, y vale la misma regla que ``respuestas_por_destino`` —lo que la
    persona respondió se interpreta con el diseño que respondió (G1-08)—. Un caso
    sin foto no aporta nada y se sigue calculando, que es lo que se hacía para
    todos.
    """
    definicion = formulario.definicion if isinstance(formulario.definicion, dict) else None
    if not definicion:
        return ""
    for item in campos_de(definicion):
        if clave_nombre(item.get("texto")) != texto_normalizado:
            continue
        clave = item.get("clave") or ""
        valor = (formulario.respuestas or {}).get(clave)
        if valor in (None, "", []):
            # Un caso anterior a la migración de respuestas solo tiene ``data``.
            valor = _primer_valor(formulario, _clave_data(clave, _pk_de_clave(clave)))
        return _digitos(valor)
    return ""


def _pk_de_clave(clave):
    """El pk que lleva una clave ``pg-12`` / ``rn-26``, o ``None``."""
    sufijo = str(clave or "").split("-", 1)[-1]
    return int(sufijo) if sufijo.isdigit() else None


#: Lo que dice :func:`evaluar_cuil_respondido` de un CUIL respondido. Solo el
#: primero se usa en el alta; los otros tres dejan el calculado.
CUIL_USABLE = "usable"
CUIL_SIN_DATO = "sin CUIL"
CUIL_DE_OTRO_DOCUMENTO = "de otro documento"
CUIL_INVALIDO = "respondido inválido"


def evaluar_cuil_respondido(respondido, dni):
    """Si el CUIL respondido se puede mandar a SIIS en lugar del calculado (D-G11).

    La regla única del alta (:func:`cuil_del_caso`) y de la medición
    (``medir_cuil_respondido``), para que las dos cuenten lo mismo:

    * :data:`CUIL_SIN_DATO` — no son 11 dígitos;
    * :data:`CUIL_DE_OTRO_DOCUMENTO` — los 8 centrales no son el DNI del caso;
    * :data:`CUIL_INVALIDO` — es de ese DNI pero el prefijo no existe o el
      verificador no cierra (:func:`cuil_valido`);
    * :data:`CUIL_USABLE` — es de ese DNI y es un CUIL válido.
    """
    respondido = _digitos(respondido)
    if len(respondido) != 11:
        return CUIL_SIN_DATO
    if respondido[2:10] != _digitos(dni).zfill(8)[-8:]:
        return CUIL_DE_OTRO_DOCUMENTO
    if not cuil_valido(respondido):
        return CUIL_INVALIDO
    return CUIL_USABLE


def cuil_del_caso(formulario, dni, sexo, texto_campo):
    """``(prefijo, dígito)``: el CUIL **real** del caso si es verificable, o el calculado.

    G1-11 / **D-G11**. El alta calculaba siempre el CUIL por módulo 11 (Cambio
    80), y el módulo 11 no distingue los prefijos que la AFIP asigna por fuera de
    la regla: un ``23-…`` o un ``27-…`` emitido de verdad viajaba a SIIS como
    ``20-…``, y el alta en SIIS no tiene baja. El default registrado de D-G11 es
    preferir el real **cuando coincide con el DNI y es un CUIL válido**, que es
    lo que acá se verifica (:func:`evaluar_cuil_respondido`): los 8 dígitos
    centrales del CUIL respondido tienen que ser el documento de esa misma
    persona, el prefijo uno de los que asigna la AFIP y el verificador tiene que
    cerrar por módulo 11. Un CUIL de otro, mal tipeado, con el verificador roto,
    con un prefijo imposible o incompleto no entra: ahí se sigue calculando, que
    es exactamente lo que se hacía antes.

    Medir cuántos casos difieren es trabajo de datos y se hace con
    ``manage.py medir_cuil_respondido`` (solo lectura) contra la base del
    ambiente; el comportamiento no depende de esa medición.
    """
    respondido = _cuil_respondido(formulario, texto_campo)
    if evaluar_cuil_respondido(respondido, dni) == CUIL_USABLE:
        return int(respondido[:2]), int(respondido[10])
    return calcular_cuil(dni, sexo)


# ---------------------------------------------------------------------------
# Dirección
# ---------------------------------------------------------------------------
def parsear_direccion(texto):
    """Separa «Calle y altura (piso, dpto)» en ``calle``, ``nro``, ``piso`` y ``dpto``.

    El número es el último grupo de dígitos fuera de paréntesis; lo que hay
    entre paréntesis o después del número se interpreta como piso (dígitos) y
    departamento (una o dos letras). ``S/N`` deja ``nro`` en ``None``: SIIS exige
    un entero y no se inventa.
    """
    texto = " ".join(str(texto or "").split())
    extra = " ".join(re.findall(r"\(([^)]*)\)", texto))
    base = re.sub(r"\([^)]*\)", " ", texto)
    # «piso 3», «dpto A», «depto. 2B»: van al extra antes de buscar la altura,
    # si no el último número sería el piso y no la altura.
    frases = re.findall(_FRASE_PISO_DPTO, base, re.IGNORECASE)
    if frases:
        extra = f"{extra} {' '.join(frases)}".strip()
        base = re.sub(_FRASE_PISO_DPTO, " ", base, flags=re.IGNORECASE)
    sin_numero = re.search(r"\bS\s*/\s*N\b", base, re.IGNORECASE)
    if sin_numero:
        base = base[: sin_numero.start()]
    base = " ".join(base.split()).strip(" ,-")
    calle, nro = base, None
    if not sin_numero:
        m = re.match(r"^(?P<calle>.*?)(?:^|[\s,]+)(?P<nro>\d{1,6})(?P<cola>\D*)$", base)
        if m and m.group("calle").strip(" ,-"):
            calle = m.group("calle").strip(" ,-")
            nro = int(m.group("nro"))
            extra = f"{extra} {m.group('cola')}".strip()
    piso = dpto = None
    if extra:
        m_piso = re.search(r"\d{1,3}", extra)
        piso = int(m_piso.group()) if m_piso else None
        for token in re.split(r"[\s,;/.-]+", extra):
            if re.fullmatch(r"[A-Za-z]{1,2}", token) and token.lower() not in _PALABRAS_DIRECCION:
                dpto = token.upper()
                break
    return {"calle": calle[:LARGO_TEXTO], "nro": nro, "piso": piso, "dpto": dpto}


# ---------------------------------------------------------------------------
# Catálogos
# ---------------------------------------------------------------------------
def clave_nombre(texto):
    """Clave de comparación: sin acentos, sin «/a», minúsculas, un solo espacio."""
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().casefold()
    t = re.sub(r"/[ao]s?\b", "", t)
    # «Casada» y «Casado/a» tienen que coincidir: se neutraliza la última vocal de género.
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    return t


def _clave_sin_genero(clave):
    return re.sub(r"\b(\w+?)[ao]\b", r"\1", clave)


#: Las cuatro formas en que el catálogo de SIIS dice de qué provincia es un ítem.
CLAVES_PROVINCIA = ("id_provincia", "provincia_id", "provincia", "prov_id")


def provincia_de(item):
    """Id de provincia de un ítem del catálogo, o ``None`` si no lo declara.

    SIIS-18: era un método privado de :class:`Catalogos` y el resto del código
    reimplementaba el mismo criterio con menos claves. El select dependiente de
    la revisión miraba dos de las cuatro y, encima, daba por buena la localidad
    cuando ninguna estaba (``or provincia``): el modal ofrecía localidades de
    cualquier provincia y la validación cruzada del form las dejaba pasar. Esa
    localidad viaja a SIIS adentro de un alta que no tiene baja.
    """
    if not isinstance(item, dict):
        return None
    for clave in CLAVES_PROVINCIA:
        valor = item.get(clave)
        if isinstance(valor, dict):
            valor = valor.get("id")
        try:
            return int(valor)
        except (TypeError, ValueError):
            continue
    return None


class Catalogos:
    """Resuelve nombres a ids de los catálogos maestros. ``cargar`` se inyecta en tests.

    **Memo de instancia (PERF-01).** Una misma instancia resuelve miles de casos —la
    corrida masiva y los comandos crean una sola— y las respuestas son las mismas para
    todos: el catálogo no cambia mientras dura la corrida. Sin memo, cada
    :func:`armar_payload` eran 6 consultas (2 de destinos, 2 de ``ProvinciaSiis``, 2 de
    ``LocalidadSiis``; 8 con alias cargados), o sea 45-60 mil para los 7.496 candidatos
    medidos, y esas consultas se gastaban **antes** del primer latido de la corrida.

    Lo que se memoriza es la respuesta de la base por clave, incluido el ``None``: «esta
    localidad no matchea» es una respuesta tan cara como la otra, y era la del 38 % de
    los casos. El precio es que una equivalencia cargada a mano mientras la corrida
    está en vuelo no se ve hasta la corrida siguiente; la alternativa —releer el
    catálogo por caso— es lo que la ficha vino a sacar.
    """

    def __init__(self, cargar=catalogo):
        self._cargar = cargar
        self._cache = {}
        #: ``{nombre_catalogo: {clave: [items]}}``: el índice del catálogo por clave de
        #: comparación, armado una vez. ``_buscar`` recorría la lista entera por llamada.
        self._indices = {}
        #: ``{clave: siis_id | None}`` de :meth:`provincia_id`.
        self._prov = {}
        #: ``{(clave, provincia_id): siis_id | None}`` de :meth:`localidad_id`.
        self._loc = {}
        #: ``{(segmento_id, subsegmento_id, programa_id): [marcados]}``: los campos con
        #: destino SIIS del catálogo de hoy, que son los mismos para todos los casos de
        #: esa combinación (los ve :func:`respuestas_por_destino`).
        self._destinos = {}

    @classmethod
    def sin_red(cls):
        """Los mismos catálogos, leídos de la copia local: no abre conexiones.

        Es el que usan las vistas del backoffice. Dentro de un request no se
        puede ir a buscar un catálogo a SIIS: la cadena de «Aprobar» ya gasta los
        55 s que deja nginx (``core.integraciones.CADENAS``) y tres GET con la
        caché fría la llevaban a 100, o sea a un 504 **con el alta posiblemente
        hecha del otro lado**. Fuera del request —masivo, comandos— se sigue
        usando el de siempre, que es además el que mantiene la copia al día.
        """
        return cls(cargar=catalogo_local)

    def _items(self, nombre):
        if nombre not in self._cache:
            try:
                self._cache[nombre] = list(self._cargar(nombre))
            except CatalogoSinCopiaLocal as exc:
                raise CopiaDeCatalogoFaltante(str(exc)) from exc
            except SiisCatalogError as exc:
                raise CatalogoNoDisponible(str(exc)) from exc
        return self._cache[nombre]

    #: Nombre histórico: lo usa el resto de esta clase. La definición es una
    #: sola y pública (SIIS-18).
    _provincia_de = staticmethod(provincia_de)

    def _indice(self, nombre_catalogo, sin_genero):
        """``{clave: [items]}`` del catálogo, armado una vez por instancia.

        ``_buscar`` normalizaba el nombre de **cada** ítem del catálogo en cada llamada:
        con 30 campos por caso y catálogos de miles de localidades, eso era el grueso
        del Python que medía el cProfile de PERF-01.
        """
        memo_id = (nombre_catalogo, sin_genero)
        if memo_id not in self._indices:
            memo = {}
            # ``_items`` puede levantar (catálogo caído, copia local faltante): el índice
            # se guarda recién cuando se armó entero, así que el reintento vuelve a pedirlo.
            for item in self._items(nombre_catalogo):
                clave = clave_nombre(item["nombre"])
                if sin_genero:
                    clave = _clave_sin_genero(clave)
                memo.setdefault(clave, []).append(item)
            self._indices[memo_id] = memo
        return self._indices[memo_id]

    def _buscar(self, nombre_catalogo, texto, filtro=None, sin_genero=False):
        clave = clave_nombre(texto)
        if not clave:
            return None
        if sin_genero:
            clave = _clave_sin_genero(clave)
        candidatos = self._indice(nombre_catalogo, sin_genero).get(clave, [])
        if filtro is not None:
            candidatos = [i for i in candidatos if filtro(i)]
        return candidatos[0]["id"] if len(candidatos) == 1 else None

    def provincia_id(self, nombre):
        """Cambio 85: primero el catálogo propio; la API queda de respaldo.

        El catálogo local es el que el organismo nos pasó y es el que manda: la
        API devolvía sin coincidencia nombres que sí están en su padrón.
        """
        from programas.models import ProvinciaSiis

        clave = clave_nombre(nombre)
        if not clave:
            return None
        if clave in self._prov:
            return self._prov[clave]
        propia = ProvinciaSiis.objects.filter(clave=clave).values_list("siis_id", flat=True)[:2]
        resuelta = propia[0] if len(propia) == 1 else self._buscar("provincias", nombre)
        self._prov[clave] = resuelta
        return resuelta

    def localidad_id(self, nombre, provincia_id=None):
        """Acotada a la provincia cuando se conoce; sin provincia, solo si el nombre es único.

        Orden (Cambio 85): equivalencia cargada → catálogo propio → API. La
        equivalencia va primero y gana incluso si el nombre existiera tal cual en
        el catálogo, porque es una decisión tomada a mano para ese texto.
        """
        clave = clave_nombre(nombre)
        if not clave:
            return None
        memo_id = (clave, None if provincia_id is None else int(provincia_id))
        if memo_id not in self._loc:
            self._loc[memo_id] = self._resolver_localidad(nombre, clave, memo_id[1])
        return self._loc[memo_id]

    def _resolver_localidad(self, nombre, clave, provincia_id):
        """El cuerpo de :meth:`localidad_id`, sin el memo. El orden no cambia."""
        from programas.models import AliasLocalidadSiis, LocalidadSiis

        if provincia_id is not None:
            alias = (
                AliasLocalidadSiis.objects.filter(provincia__siis_id=provincia_id, clave=clave)
                .select_related("localidad")
                .first()
            )
            if alias is not None:
                # Sin destino es una decisión registrada: se revisó y no hay
                # equivalencia. Devolver ``None`` acá evita que la API invente una.
                return alias.localidad.siis_id if alias.localidad_id else None
            propias = LocalidadSiis.objects.filter(provincia__siis_id=provincia_id, clave=clave).values_list(
                "siis_id", flat=True
            )[:2]
            if len(propias) == 1:
                return propias[0]
            if len(propias) > 1:
                # Ambigua en el catálogo propio: que la resuelva una equivalencia,
                # no la API con otro criterio.
                return None
            return self._buscar("localidades", nombre, lambda i: self._provincia_de(i) in (None, provincia_id))
        propias = LocalidadSiis.objects.filter(clave=clave).values_list("siis_id", flat=True)[:2]
        if len(propias) == 1:
            return propias[0]
        return self._buscar("localidades", nombre)

    def estado_civil_id(self, nombre):
        """Contra la API, como provincias y localidades, pero acá los ids sí son los de SIIS.

        Se verificó el 01/10/2026 contra la tabla del manual M2M v4.2 (1 =
        Soltero/a, 2 = Casado/a, 5 = Conviviente), porque este es el mismo
        endpoint ``/catalogos/*`` que para localidades devuelve posiciones de
        lista en vez de ids. Lo que la API contesta acá coincide con el manual
        en los tres valores que el manual documenta, así que no hace falta un
        catálogo propio de respaldo.

        Lo que sí falta en SIIS es **Separado/a**: el relevamiento lo ofrece,
        no tiene equivalente en el catálogo y el caso queda sin poder enviarse
        (``est_civil`` es obligatorio). Son pocos y se destraban cargando la
        corrección a mano en ``datos_siis``.
        """
        return self._buscar("estados-civiles", nombre, sin_genero=True)

    def destinos_del_catalogo(self, formulario):
        """Los campos con destino SIIS del catálogo de hoy para ese caso, memorizados.

        La respuesta depende solo de ``(segmento, subsegmento, programa)`` —es la
        combinación que arma el ``alcance`` de :func:`_destinos_del_catalogo`—, no del
        caso: todos los casos de una convocatoria comparten las dos consultas. Eran 2
        por caso de los 6 que medía PERF-01.
        """
        convocatoria = formulario.relevamiento.convocatoria
        memo_id = (convocatoria.segmento_id, convocatoria.subsegmento_id, convocatoria.segmento.programa_id)
        if memo_id not in self._destinos:
            self._destinos[memo_id] = _destinos_del_catalogo(formulario)
        return self._destinos[memo_id]

    def nombre_de(self, nombre_catalogo, item_id):
        for item in self._items(nombre_catalogo):
            if item["id"] == item_id:
                return item["nombre"]
        return ""


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------
def _texto_mayus(valor):
    return " ".join(str(valor or "").split()).upper()[:LARGO_TEXTO]


# Alias de la función canónica del padrón (RED-47): la copia propia convertía
# un DNI float o Decimal en un número con un 0 de más, y lo que viaja a SIIS es
# un alta sin baja.
_digitos = normalizar_dni


def normalizar_celular(valor):
    """El celular en los 10 dígitos que admite SIIS, o ``""`` si no se puede.

    SIIS lo guarda en una columna numérica de 10 dígitos: con el 54 o el 9
    adelante el SQL Server responde *Arithmetic overflow* y el alta vuelve como
    ``ERROR_BD_LEGACY`` (503), igual que una caída. Se sacan los prefijos que se
    reconocen sin adivinar (54, 9 de móvil, 0 de larga distancia). Si todavía
    sobra --un 15 intercalado, un dígito de más-- no viaja: es opcional, y un
    número adivinado es peor que ninguno.
    """
    digitos = _digitos(valor)
    for prefijo in ("54", "9", "0"):
        if len(digitos) > LARGO_CELULAR and digitos.startswith(prefijo):
            digitos = digitos[len(prefijo) :]
    return digitos if len(digitos) <= LARGO_CELULAR else ""


def _con_valor(valor):
    return valor is not None and str(valor).strip() != ""


def _altura_valida(valor):
    """¿Es una altura de puerta de verdad?

    Un 0 no lo es: es «sin número» escrito con un dígito. ``_con_valor`` lo da
    por bueno --para el resto del payload el 0 sí es un valor legítimo-- y por
    eso «SAN MARTIN 0» salía con ``nro_actual: 0``, que SIIS recibe y guarda
    como una altura real. Acá se lo trata como falta de altura, igual que «S/N».
    """
    if not _con_valor(valor):
        return False
    try:
        return int(valor) > 0
    except (TypeError, ValueError):
        return False


def _primer_valor(formulario, clave):
    valores = [str(v).strip() for v in respuesta_de(formulario.data, clave) if str(v or "").strip()]
    return valores[0] if valores else None


# G1-10 · Entre dos campos marcados con el mismo destino gana el más específico,
# no el de mayor ``orden``. Antes se recorrían los requisitos por ``orden`` y el
# último pisaba al anterior, así que un requisito del programa con orden 9 le
# ganaba al del subsegmento con orden 1: el payload llevaba el dato general
# habiendo uno particular de ese subsegmento. El orden sigue desempatando
# **dentro** del mismo nivel.
NIVEL_DESTINO = {"global": 0, "programa": 1, "segmento": 2, "subsegmento": 3}
_NIVEL_DESCONOCIDO = 0


def _clave_data(clave_item, pk):
    """La clave con la que ``respuesta_de`` lee ``Formulario.data``.

    La foto identifica los campos como ``pg-<pk>`` / ``rn-<pk>`` (Cambio 58) y
    ``data`` sigue siendo ``{"globales": {pk: …}, "requisitos": {pk: …}}``. Un
    campo propio del constructor (``cp-…``) no tiene lugar en ``data`` y tampoco
    puede tener destino: devuelve ``None``.
    """
    if pk is None:
        return None
    if str(clave_item or "").startswith("pg-"):
        return f"global:{pk}"
    if str(clave_item or "").startswith("rn-"):
        return f"requisito:{pk}"
    return None


def _destinos_de_la_foto(formulario):
    """``[(nivel, orden, pk, clave_data, destino)]`` según la foto del caso, o
    ``None`` si el caso no tiene una foto que declare sus destinos."""
    definicion = formulario.definicion if isinstance(formulario.definicion, dict) else None
    if definicion is None or "destinos_siis" not in definicion:
        return None
    marcados = []
    for entrada in definicion.get("destinos_siis") or []:
        if not isinstance(entrada, dict) or not entrada.get("destino"):
            continue
        pk = entrada.get("id")
        clave = _clave_data(entrada.get("clave"), pk)
        if clave is None:
            continue
        nivel = NIVEL_DESTINO.get(entrada.get("alcance") or "", _NIVEL_DESCONOCIDO)
        marcados.append((nivel, entrada.get("orden") or 0, pk, clave, entrada["destino"]))
    return marcados


def _destinos_del_catalogo(formulario):
    """Lo mismo que :func:`_destinos_de_la_foto`, leyendo el catálogo de hoy.

    Es el camino de los casos anteriores a G1-08, que no guardaron sus destinos:
    no hay otra fuente para ellos. Para los nuevos **no se usa**, justamente
    porque el catálogo de hoy no es el que la persona respondió.
    """
    from django.db.models import Q

    from programas.models import RequisitoNativo

    marcados = [
        (NIVEL_DESTINO["global"], orden, pk, f"global:{pk}", destino)
        for pk, destino, orden in PreguntaGlobal.objects.filter(activo=True)
        .exclude(destino_siis="")
        .values_list("pk", "destino_siis", "orden")
    ]
    convocatoria = formulario.relevamiento.convocatoria
    segmento = convocatoria.segmento
    alcance = Q(segmento_id=segmento.pk, subsegmento__isnull=True)
    if convocatoria.subsegmento_id:
        alcance |= Q(subsegmento_id=convocatoria.subsegmento_id)
    if segmento.programa_id:
        alcance |= Q(programa_id=segmento.programa_id)
    requisitos = (
        RequisitoNativo.objects.filter(alcance)
        .exclude(destino_siis="")
        .values_list("pk", "destino_siis", "orden", "subsegmento_id", "segmento_id")
    )
    for pk, destino, orden, subsegmento_id, segmento_id in requisitos:
        if subsegmento_id:
            nivel = NIVEL_DESTINO["subsegmento"]
        elif segmento_id:
            nivel = NIVEL_DESTINO["segmento"]
        else:
            nivel = NIVEL_DESTINO["programa"]
        marcados.append((nivel, orden, pk, f"requisito:{pk}", destino))
    return marcados


def respuestas_por_destino(formulario, catalogos=None):
    """``{destino: texto}`` con la primera respuesta no vacía de cada campo marcado.

    **De dónde sale el mapeo (G1-08).** De la foto del caso cuando la tiene: el
    Cambio 58 (D3) guardó la definición que la persona respondió justamente para
    que un caso viejo no se reinterprete con el diseño de hoy, y el destino SIIS
    de cada campo es parte de esa interpretación. Leerlo del catálogo vivo hacía
    que desactivar «Calle y altura» —para reemplazarla por otra pregunta— mandara
    a SIIS, de golpe y sin un solo error, «Planta urbana sin número» con altura 1
    para todos los casos aprobados que todavía no se habían informado; y el alta
    en SIIS no tiene baja. Los casos anteriores a este cambio no guardaron sus
    destinos: para ellos el catálogo de hoy sigue siendo la única fuente.

    **Quién gana cuando dos campos apuntan al mismo destino (G1-10).** El más
    específico: subsegmento > segmento > programa > pregunta general (Cambio 80:
    el requisito es el dato particular de ese segmento). Dentro del mismo nivel
    desempata ``orden`` y después el id.

    ``catalogos`` es opcional y no cambia el resultado: con él, el camino del catálogo
    vivo —el de los casos anteriores a G1-08— sale del memo de la instancia en vez de
    consultar ``PreguntaGlobal`` y ``RequisitoNativo`` por caso (PERF-01).
    """
    marcados = _destinos_de_la_foto(formulario)
    if marcados is None:
        marcados = (
            _destinos_del_catalogo(formulario) if catalogos is None else catalogos.destinos_del_catalogo(formulario)
        )
    resultado = {}
    # Se aplican del más general al más específico: el último pisa al anterior.
    for _nivel, _orden, _pk, clave, destino in sorted(marcados, key=lambda m: m[:3]):
        valor = _primer_valor(formulario, clave)
        if valor is not None:
            resultado[destino] = valor
    return resultado


def _apoderado(formulario, faltantes, correcciones=None, hoy=None, dni_titular=None):
    """Los 7 campos condicionales del manual (sección 4): solo para menores de 18.

    ``correcciones`` es el ``datos_siis`` del caso, igual que en el resto del
    payload: lo que el coordinador cargó a mano gana sobre lo que trae el
    legajo. Hasta el 30/09/2026 el apoderado era el único bloque que no las
    miraba, así que una fecha mal cargada no se podía corregir para SIIS sin
    tocar el legajo de la persona.

    Las tres reglas que prevalida (SIIS-12) son las tres que SIIS ya nos venía
    rechazando: el Cambio 98 midió 265 rechazos por apoderado menor de 18 o con
    fecha futura y 448 casos con el propio alumno cargado como apoderado. Se
    corrigieron esos datos, no el payload, así que el caso siguiente volvía a
    gastar un alta —que SIIS no tiene cómo dar de baja— para enterarse de algo
    que se ve con la fecha en la mano. Se valida **después** de aplicar las
    correcciones: lo que viaja es lo corregido, y es lo que tiene que pasar el
    control.
    """
    correcciones = correcciones or {}
    hoy = hoy or timezone.localdate()
    if formulario.apoderado_ciudadano_id:
        a = formulario.apoderado_ciudadano
        dni, nombre, apellido, sexo, nacimiento = a.dni, a.nombre, a.apellido, a.genero, a.fecha_nacimiento
    else:
        dni, nombre, apellido = formulario.apoderado_dni, formulario.apoderado_nombre, formulario.apoderado_apellido
        sexo, nacimiento = formulario.apoderado_genero, formulario.apoderado_fecha_nacimiento
    dni = _primero_con_valor(correcciones.get("dni_apoderado"), dni)
    nombre = _primero_con_valor(correcciones.get("nombre_apoderado"), nombre)
    apellido = _primero_con_valor(correcciones.get("apellido_apoderado"), apellido)
    sexo = _primero_con_valor(correcciones.get("sexo_apoderado"), sexo)
    nacimiento = _fecha_corregida(correcciones.get("fecha_nacim_apoderado")) or nacimiento
    datos = {}
    dni = _digitos(dni)
    if not dni:
        faltantes["dni_apoderado"] = "La persona es menor de 18 años y el caso no tiene apoderado con DNI."
        return datos
    datos["dni_apoderado"] = int(dni)
    if dni_titular and dni == _digitos(dni_titular):
        faltantes["dni_apoderado"] = "El apoderado no puede ser el propio titular."
    if apellido:
        datos["apellido_apoderado"] = _texto_mayus(apellido)
    else:
        faltantes["apellido_apoderado"] = "Falta el apellido del apoderado."
    if nombre:
        datos["nombre_apoderado"] = _texto_mayus(nombre)
    else:
        faltantes["nombre_apoderado"] = "Falta el nombre del apoderado."
    sexo = str(sexo or "").upper()
    if sexo in ("F", "M"):
        datos["sexo_apoderado"] = sexo
        datos["cuil_pref_apoderado"], datos["cuil_dig_apoderado"] = cuil_del_caso(
            formulario, dni, sexo, TEXTO_CUIL_APODERADO
        )
    else:
        faltantes["sexo_apoderado"] = "El sexo del apoderado debe ser F o M."
    if not nacimiento:
        faltantes["fecha_nacim_apoderado"] = "Falta la fecha de nacimiento del apoderado."
    elif nacimiento > hoy:
        faltantes["fecha_nacim_apoderado"] = "La fecha de nacimiento del apoderado es futura."
    elif edad_en_anios(nacimiento, hoy) < MAYORIA_DE_EDAD:
        faltantes["fecha_nacim_apoderado"] = "El apoderado debe ser mayor de 18 años."
    else:
        datos["fecha_nacim_apoderado"] = nacimiento.isoformat()
    return datos


def _resolver_catalogo(correcciones, respuestas, campo, resolver):
    """Prioridad: corrección del coordinador → respuesta del relevamiento resuelta en el catálogo."""
    valor = correcciones.get(campo)
    if _con_valor(valor):
        return int(valor)
    if respuestas.get(campo):
        return resolver(respuestas[campo])
    return None


def _primero_con_valor(*valores):
    """El primero que no sea ``None`` ni cadena vacía. El 0 es un valor válido."""
    for valor in valores:
        if _con_valor(valor):
            return valor
    return None


def _fecha_corregida(valor):
    """La fecha de una corrección, que viaja como texto ISO en ``datos_siis``.

    Devuelve ``None`` si no hay valor o si no se puede leer: una corrección
    ilegible no puede pisar el dato del legajo en silencio.
    """
    if isinstance(valor, date):
        return valor
    if not _con_valor(valor):
        return None
    try:
        return date.fromisoformat(str(valor).strip()[:10])
    except ValueError:
        return None


_NOMBRE_ORIGEN = {"padron": "el padrón de la convocatoria", "personas": "Base de Personas"}
_ETIQUETA_IDENTIDAD = {"nombre": "nombre", "apellido": "apellido", "fecha_nacimiento": "fecha de nacimiento"}


def _chequear_identidad_acreditada(ciudadano, correcciones, faltantes):
    """SIIS-08: no se informa a SIIS un legajo que contradice la identidad validada.

    El caso llegó validado por padrón o por Base de Personas y encontró un legajo
    que ya existía con otro nombre: ``resolver_ciudadano_offline`` guardó la
    identidad acreditada en ``datos_siis`` en vez de pisar el legajo (D-S08,
    opción mínima). Acá se vuelve a comparar contra el legajo **de ahora**, no
    contra una marca vieja: si alguien ya corrigió el legajo, el caso sale sin
    que nadie tenga que acordarse de destrabarlo.
    """
    from programas.services.identidad import CLAVE_IDENTIDAD_ACREDITADA, diferencias_con_el_legajo

    acreditada = correcciones.get(CLAVE_IDENTIDAD_ACREDITADA)
    if not isinstance(acreditada, dict):
        return
    diferencias = diferencias_con_el_legajo(ciudadano, acreditada)
    if not diferencias:
        return
    fuente = _NOMBRE_ORIGEN.get(acreditada.get("origen"), "la fuente que lo validó")
    detalle = "; ".join(
        f"{_ETIQUETA_IDENTIDAD[campo]}: el legajo dice «{del_legajo}» y {fuente} «{acreditado}»"
        for campo, (del_legajo, acreditado) in diferencias.items()
    )
    faltantes["identidad"] = (
        f"El legajo no coincide con la identidad validada ({detalle}). "
        "Corregí el legajo de la persona antes de informarlo a SIIS."
    )


def armar_payload(formulario, catalogos=None, hoy=None):
    """``(payload, faltantes)``: el payload solo se manda si ``faltantes`` está vacío.

    Lanza :class:`CatalogoNoDisponible` si SIIS no devuelve un catálogo (error
    técnico, reintentable), a diferencia de un dato que no matchea (faltante).
    Los nombres de campo son **exactamente** los del manual; no se inventan.
    """
    catalogos = catalogos or Catalogos()
    hoy = hoy or timezone.localdate()
    faltantes = {}
    payload = {"tdoc": TDOC_DNI}
    ciudadano = formulario.ciudadano if formulario.ciudadano_id else None
    segmento = formulario.relevamiento.convocatoria.segmento
    programa = segmento.programa
    respuestas = respuestas_por_destino(formulario, catalogos=catalogos)
    correcciones = formulario.datos_siis if isinstance(formulario.datos_siis, dict) else {}

    # --- Persona ---
    dni = _digitos(ciudadano.dni if ciudadano else "")
    # RED-48: la misma regla de largo que los formularios. El `len(dni) <= 10` que
    # había acá dejaba pasar a SIIS —que no tiene baja— un DNI de un dígito o de
    # nueve, justo lo que las seis puertas de entrada rechazan. Un caso con un DNI
    # así queda frenado acá, con su motivo, en vez de llegar al alta.
    if dni_valido(dni):
        payload["dni"] = int(dni)
    else:
        faltantes["dni"] = "El caso no tiene un ciudadano con DNI válido."
    if ciudadano and ciudadano.apellido:
        payload["apellido"] = _texto_mayus(ciudadano.apellido)
    else:
        faltantes["apellido"] = "Falta el apellido."
    if ciudadano and ciudadano.nombre:
        payload["nombre"] = _texto_mayus(ciudadano.nombre)
    else:
        faltantes["nombre"] = "Falta el nombre."
    sexo = str(ciudadano.genero if ciudadano else "").upper()
    if sexo in ("F", "M"):
        payload["sexo"] = sexo
        if dni:
            payload["cuil_pref"], payload["cuil_dig"] = cuil_del_caso(formulario, dni, sexo, TEXTO_CUIL_TITULAR)
    else:
        faltantes["sexo"] = "SIIS solo admite sexo F o M; corregilo en la sección de género del caso."
    nacimiento = ciudadano.fecha_nacimiento if ciudadano else None
    if nacimiento and nacimiento <= hoy:
        payload["fecha_nacim"] = nacimiento.isoformat()
    else:
        faltantes["fecha_nacim"] = "Falta la fecha de nacimiento o es futura."
    if ciudadano is not None:
        _chequear_identidad_acreditada(ciudadano, correcciones, faltantes)

    # --- Estado civil ---
    est_civil = _resolver_catalogo(correcciones, respuestas, "est_civil", catalogos.estado_civil_id)
    if est_civil is not None:
        payload["est_civil"] = est_civil
    else:
        faltantes["est_civil"] = (
            "No se pudo determinar el estado civil (sin pregunta marcada o sin coincidencia en el catálogo)."
        )

    # --- Domicilio actual ---
    prov_actual = _resolver_catalogo(correcciones, respuestas, "prov_actual", catalogos.provincia_id)
    if prov_actual is not None:
        payload["prov_actual"] = prov_actual
    else:
        faltantes["prov_actual"] = "No se pudo determinar la provincia del domicilio."
    loc_actual = _resolver_catalogo(
        correcciones, respuestas, "loc_actual", lambda nombre: catalogos.localidad_id(nombre, prov_actual)
    )
    if loc_actual is not None:
        payload["loc_actual"] = loc_actual
    else:
        faltantes["loc_actual"] = "La localidad no coincide con el catálogo de SIIS: elegila de la lista."

    barrio = correcciones.get("barrio_actual") or respuestas.get("barrio_actual") or ""
    barrio = " ".join(str(barrio).split())
    if barrio.isdigit():
        barrio = f"Barrio {barrio}"
    if len(barrio) >= BARRIO_MINIMO:
        payload["barrio_actual"] = barrio[:LARGO_TEXTO]
    else:
        faltantes["barrio_actual"] = "El barrio debe tener al menos 4 caracteres."

    direccion = parsear_direccion(respuestas.get("calle_altura", ""))
    calle = correcciones.get("calle_actual") or direccion["calle"]
    nro = correcciones.get("nro_actual", direccion["nro"])
    if not _altura_valida(nro) and not _con_valor(correcciones.get("calle_actual")):
        # Sin altura, el domicilio viaja como aproximado (Cambio 89). La
        # corrección del coordinador queda afuera de la regla: si alguien se
        # tomó el trabajo de escribir la calle a mano, esa gana.
        calle, nro = CALLE_SIN_NUMERO, ALTURA_SIN_NUMERO
    elif not _altura_valida(nro):
        nro = ALTURA_SIN_NUMERO
    if calle:
        payload["calle_actual"] = str(calle)[:LARGO_TEXTO]
    else:
        faltantes["calle_actual"] = "Falta la calle del domicilio."
    payload["nro_actual"] = int(nro)
    piso = correcciones.get("piso_actual", direccion["piso"])
    if _con_valor(piso):
        payload["piso_actual"] = int(piso)
    dpto = correcciones.get("dpto_actual", direccion["dpto"])
    if dpto:
        payload["dpto_actual"] = str(dpto).strip().upper()[:2]

    # --- Nacimiento ---
    prov_nacim = _resolver_catalogo(correcciones, respuestas, "prov_nacim", catalogos.provincia_id)
    if prov_nacim is not None:
        payload["prov_nacim"] = prov_nacim
    else:
        faltantes["prov_nacim"] = "Falta la provincia de nacimiento."
    loc_nacim = _resolver_catalogo(
        correcciones, respuestas, "loc_nacim", lambda nombre: catalogos.localidad_id(nombre, prov_nacim)
    )
    if loc_nacim is not None:
        payload["loc_nacim"] = loc_nacim
    else:
        faltantes["loc_nacim"] = "Falta la localidad de nacimiento."

    # --- Contacto (opcionales) ---
    celular = normalizar_celular(formulario.celular)
    if celular:
        payload["celular"] = int(celular)
    if formulario.email_contacto:
        payload["correo_electron"] = str(formulario.email_contacto).strip()[:LARGO_TEXTO]

    # --- Programa ---
    # Los tres ids salen del programa vinculado, pero la corrección del caso los
    # pisa: un programa mal configurado no puede dejar a la persona sin salida.
    for campo, valor_segmento, valor_programa, motivo in (
        (
            # El plan es uno solo por programa: no se carga por segmento. El
            # valor efectivo ya contempla el override del programa (Cambio 82).
            "id_plan_soc",
            None,
            programa.siis_id_plan_soc_efectivo if programa else None,
            "El segmento no tiene un programa SIIS configurado.",
        ),
        (
            "jurid",
            segmento.siis_jurid,
            programa.siis_jurid_efectivo if programa else None,
            "No hay jurisdicción: cargala en el segmento o en el programa.",
        ),
        (
            "id_fun_x_plan",
            segmento.siis_id_fun_x_plan,
            programa.siis_funcion_id if programa else None,
            "No hay función por plan: cargala en el segmento o configurala en el programa.",
        ),
    ):
        # Cambio 82: manda la corrección del caso; después lo cargado a mano en
        # el segmento; y recién al final lo que trae el programa vinculado.
        try:
            payload[campo] = int(_primero_con_valor(correcciones.get(campo), valor_segmento, valor_programa))
        except (TypeError, ValueError):
            faltantes[campo] = f"{motivo} También podés completarlo en «Completar datos para SIIS»."

    # --- Apoderado (condicional: menor de 18 a la fecha del envío) ---
    if nacimiento and edad_en_anios(nacimiento, hoy) < MAYORIA_DE_EDAD:
        payload.update(_apoderado(formulario, faltantes, correcciones, hoy, ciudadano.dni if ciudadano else None))

    return payload, faltantes


# ---------------------------------------------------------------------------
# Servicio
# ---------------------------------------------------------------------------
# Los dos destinos posibles del alta. «tabla» no llama a la API: deja el payload
# en la tabla intermedia de este lado para revisarlo, o para que el organismo lo
# levante con un proceso propio.
DESTINO_SIIS = "siis"
DESTINO_TABLA = "tabla"
DESTINOS = (DESTINO_SIIS, DESTINO_TABLA)

# Las columnas de ``AltaIntermediaSIIS`` que son campos del payload. El orden es
# el del manual M2M; las fechas se guardan como ``date`` y vuelven en ISO.
CAMPOS_TABLA = (
    "tdoc", "dni", "cuil_pref", "cuil_dig", "apellido", "nombre", "sexo", "est_civil",
    "fecha_nacim", "prov_nacim", "loc_nacim", "celular", "correo_electron",
    "prov_actual", "loc_actual", "barrio_actual", "calle_actual", "nro_actual",
    "piso_actual", "dpto_actual", "id_plan_soc", "jurid", "id_fun_x_plan",
    "dni_apoderado", "cuil_pref_apoderado", "cuil_dig_apoderado", "apellido_apoderado",
    "nombre_apoderado", "sexo_apoderado", "fecha_nacim_apoderado",
)  # fmt: skip
CAMPOS_FECHA = ("fecha_nacim", "fecha_nacim_apoderado")


def _base_envio(formulario, solicitado_por):
    """Los datos de auditoría del ``EnvioSIIS``, sin el payload."""
    programa = formulario.relevamiento.convocatoria.segmento.programa
    return {
        "formulario": formulario,
        "id_programa": programa.siis_id_plan_soc_efectivo if programa else None,
        "id_funcion": programa.siis_funcion_id if programa else None,
        "documento": str(formulario.ciudadano.dni if formulario.ciudadano_id else "")[:20],
        "solicitado_por": solicitado_por,
    }


#: ``EnvioSIIS.codigo_error`` de un intento que frenó la lista de exclusión.
CODIGO_EXCLUIDO = "EXCLUIDO_POR_LISTA"
MENSAJE_EXCLUIDO = "La persona está en la lista de exclusión de SIIS: no se informa el alta."


class CasoYaInformado(Exception):
    """El caso ya tiene un envío vigente: no hay nada que mandar.

    Lleva el ``EnvioSIIS`` que lo ocupa, para que quien llama lo muestre.
    """

    def __init__(self, envio):
        self.envio = envio
        super().__init__(f"El caso #{envio.formulario_id} ya tiene un envío vigente ({envio.estado}).")


# SIIS-02 · Cómo se cierra un intento según lo que contestó SIIS.
# ``vigente`` queda en True cuando el caso sigue ocupado: o hay alta, o no
# sabemos si la hay. ``None`` libera el caso para un reintento.
CIERRE_POR_RESULTADO = {
    RESULTADO_OK: (EnvioSIIS.Estado.ENVIADO, True),
    RESULTADO_NO_ENVIADO: (EnvioSIIS.Estado.ERROR, None),
    RESULTADO_RECHAZADO: (EnvioSIIS.Estado.RECHAZADO, None),
    RESULTADO_INCIERTO: (EnvioSIIS.Estado.INCIERTO, True),
}


def _estado_final(resultado):
    """``(estado, vigente)`` del cierre de un intento."""
    if resultado.get("success"):
        return CIERRE_POR_RESULTADO[RESULTADO_OK]
    clave = resultado.get("resultado")
    if clave in CIERRE_POR_RESULTADO:
        return CIERRE_POR_RESULTADO[clave]
    # Un cliente viejo (o un mock de test) sin ``resultado``: se cae al criterio
    # anterior, que es el conservador salvo para los reintentables declarados.
    return CIERRE_POR_RESULTADO[RESULTADO_NO_ENVIADO if resultado.get("reintentable") else RESULTADO_RECHAZADO]


def _estados_validos(exigir_aprobado, estados_permitidos):
    if estados_permitidos:
        return set(estados_permitidos)
    if exigir_aprobado:
        return {Formulario.Estado.APROBADO}
    return None


def _reservar(formulario, base, payload, faltantes, *, exigir_aprobado=True, estados_permitidos=None):
    """Toma el caso para este intento y devuelve el ``EnvioSIIS`` ``EN_PROCESO``.

    Es el corazón de SIIS-01. Dura milisegundos y **no hay ningún HTTP adentro**:
    con el ``read_timeout`` de 10 s de la base de ECOM, mantener el lock de una
    fila mientras se espera a SIIS (hasta 40 s) mata al segundo request.

    Tres capas, porque ninguna alcanza sola:

    1. ``select_for_update`` sobre la fila del **caso**: serializa a los dos
       candidatos y, de paso, relee el estado (SIIS-04: un caso que pasó a BAJA
       entre que se hidrató y su turno no se informa).
    2. la relectura de ``vigente`` ya con el lock tomado: en READ COMMITTED el
       segundo en entrar ve lo que el primero commiteó.
    3. el índice único, para lo que el lock no cubre (dos pods, un caso que
       cambió de fila, una corrida vieja).

    Lanza :class:`CasoYaInformado` si el caso está ocupado y ``ValueError`` si su
    estado no habilita el envío. Devuelve un ``EnvioSIIS`` ya cerrado
    (``INCOMPLETO`` / ``RECHAZADO`` por duplicado local o por la lista de
    exclusión) cuando no hay nada que mandar, o uno ``EN_PROCESO`` cuando sí.

    La lista ``siis_enviar`` se mira acá porque es la única puerta por la que
    pasan todas las vías de alta: los selectores también la aplican, pero una vía
    nueva que se olvide de filtrar igual no manda a nadie de la lista.
    """
    validos = _estados_validos(exigir_aprobado, estados_permitidos)
    with transaction.atomic():
        estado = (
            Formulario.objects.select_for_update().filter(pk=formulario.pk).values_list("estado", flat=True).first()
        )
        if estado is None:
            raise ValueError("El caso ya no existe.")
        if validos is not None and estado not in validos:
            raise ValueError("Solo se informan a SIIS los casos aprobados.")
        if formulario.relevamiento.convocatoria.es_informativa:
            # Análisis #1509 (RN-I3): una convocatoria informativa no informa altas.
            raise ValueError("Los casos de una convocatoria informativa no se informan a SIIS.")
        vigente = EnvioSIIS.objects.filter(formulario_id=formulario.pk, vigente=True).first()
        if vigente is not None:
            raise CasoYaInformado(vigente)
        if es_alta_de_oficio(formulario.pk):
            return _cerrado_por_alta_de_oficio(base)
        if _esta_en_la_lista_de_exclusion(base["documento"]):
            return _cerrado_por_exclusion(base)
        if faltantes:
            return EnvioSIIS.objects.create(
                estado=EnvioSIIS.Estado.INCOMPLETO,
                codigo_error="DATOS_INCOMPLETOS",
                detalles=faltantes,
                payload=payload,
                resuelto_en=timezone.now(),
                **base,
            )
        duplicado = _duplicado_local(formulario, base)
        if duplicado is not None:
            return duplicado
        try:
            # Savepoint propio: un IntegrityError envenena la transacción, y acá
            # adentro puede haber una externa (la vista que aprueba, por ejemplo).
            with transaction.atomic():
                return EnvioSIIS.objects.create(estado=EnvioSIIS.Estado.EN_PROCESO, payload=payload, **base)
        except IntegrityError:
            # Perdió una de las dos carreras. Cuál lo dice la base, no el error:
            # el texto del `IntegrityError` depende del motor.
            otro = EnvioSIIS.objects.filter(formulario_id=formulario.pk, vigente=True).first()
            if otro is not None:
                raise CasoYaInformado(otro) from None
            duplicado = _duplicado_local(formulario, base)
            if duplicado is not None:
                return duplicado
            raise


def _cerrado_por_alta_de_oficio(base):
    """El caso es un alta de oficio: la persona ya figura en SIIS y la API no
    deduplica. Intento cerrado **sin llamar a SIIS**, con el patrón de
    ``DUPLICADO_LOCAL``: ``RECHAZADO`` sin ``vigente``, que no se reintenta."""
    return EnvioSIIS.objects.create(
        estado=EnvioSIIS.Estado.RECHAZADO,
        codigo_error=CODIGO_ALTA_DE_OFICIO,
        detalles={"_": ["Alta de oficio: la persona ya figura en SIIS, no se vuelve a dar de alta."]},
        resuelto_en=timezone.now(),
        **base,
    )


def _esta_en_la_lista_de_exclusion(documento):
    """¿El DNI figura en ``siis_enviar``? Misma lectura que el proceso masivo."""
    from programas.services.proceso_masivo import dnis_a_no_enviar

    return _digitos(documento) in dnis_a_no_enviar()


def _cerrado_por_exclusion(base):
    """La persona está en la lista «no enviar»: intento cerrado **sin llamar a
    SIIS**, igual que el alta de oficio. No queda ``vigente``, así que si después
    sale de la lista el caso se puede informar."""
    return EnvioSIIS.objects.create(
        estado=EnvioSIIS.Estado.RECHAZADO,
        codigo_error=CODIGO_EXCLUIDO,
        detalles={"_": [MENSAJE_EXCLUIDO]},
        resuelto_en=timezone.now(),
        **base,
    )


def _duplicado_local(formulario, base):
    """SIIS-05: la misma persona y el mismo plan, informados desde otro caso.

    RN-P5 deduplica por convocatoria y la idempotencia del envío es por caso, así
    que dos casos distintos del mismo DNI en el mismo plan daban dos altas. Es un
    rechazo **local**: no se llama a SIIS (default D-S05, «una sola alta por
    persona y plan»).

    Esta consulta es la que da el mensaje útil —«ya informado en el caso #N»—,
    pero **no** es la que garantiza la regla: entre leerla y escribir hay una
    ventana, y con dos procesos a la vez los dos pasaban. Lo que la garantiza es
    el índice único de ``clave_persona_plan``; acá se vuelve a mirar después del
    ``IntegrityError`` para poder decir con qué caso chocó.
    """
    clave = EnvioSIIS.clave_de(base["documento"], base["id_programa"])
    if clave is None:
        return None
    otro = (
        EnvioSIIS.objects.filter(clave_persona_plan=clave)
        .exclude(formulario_id=formulario.pk)
        .values_list("formulario_id", flat=True)
        .first()
    )
    if otro is None:
        return None
    return EnvioSIIS.objects.create(
        estado=EnvioSIIS.Estado.RECHAZADO,
        codigo_error="DUPLICADO_LOCAL",
        detalles={"_": [f"Ya informado a SIIS en el caso #{otro} con el mismo documento y plan."]},
        resuelto_en=timezone.now(),
        **base,
    )


def _cerrar(envio, resultado):
    """Deja el intento en su estado final. Se cierra **una sola vez**.

    El ``UPDATE`` filtra por ``estado=EN_PROCESO``: si mientras el POST estaba en
    vuelo una conciliación tocó la fila (``conciliar_envios_siis``), no se pisa
    lo que decidió una persona con la respuesta de ECOM en la mano.
    """
    estado, vigente = _estado_final(resultado)
    detalles = resultado.get("detalles") or {}
    if not detalles and resultado.get("error"):
        detalles = {"_": [str(resultado["error"])]}
    EnvioSIIS.objects.filter(pk=envio.pk, estado=EnvioSIIS.Estado.EN_PROCESO).update(
        estado=estado,
        vigente=vigente,
        # Al liberar el caso se libera también el lugar de la persona en el plan.
        clave_persona_plan=envio.clave_persona_plan if vigente else None,
        siis_id=resultado.get("siis_id"),
        codigo_error=str(resultado.get("codigo") or "")[:40],
        detalles=detalles,
        respuesta=resultado.get("data") or {},
        resuelto_en=timezone.now(),
    )
    envio.refresh_from_db()
    # Lo intentó esta llamada: el freno lo cuenta, a diferencia de un envío que
    # ya estaba y se devuelve tal cual.
    envio.recien_intentado = True
    return envio


def enviar_beneficiario_a_siis(
    formulario, solicitado_por, catalogos=None, exigir_aprobado=True, estados_permitidos=None
):
    """Da de alta al beneficiario en SIIS y **siempre** deja un ``EnvioSIIS``.

    Idempotente de verdad (SIIS-01): mientras el caso tenga un envío vigente
    —``ENVIADO``, ``EN_PROCESO`` o ``INCIERTO``— no se vuelve a llamar a la API,
    que no deduplica ni permite dar de baja. Devuelve ese envío vigente.

    Nunca lanza por fallas de red ni de SIIS: eso queda registrado como ``ERROR``
    (reintentable) o ``INCIERTO`` (no reintentable, se concilia). Sí lanza
    ``ValueError`` si el caso no está en un estado que habilite el envío, porque
    eso es un error de programación del que llama.

    ``exigir_aprobado=False`` levanta esa guarda y **solo lo usa el comando de
    alta masiva** (``enviar_casos_siis``), que pide los estados por nombre; con
    ``estados_permitidos`` la relectura bajo lock exige que el estado siga dentro
    de los pedidos (SIIS-04). No es un atajo: informar un caso que nadie revisó,
    o que la provincia rechazó, lo registra como beneficiario en SIIS. La
    revisión desde la pantalla siempre exige APROBADO.

    **No llamarla dentro de una transacción**: el ``EN_PROCESO`` tiene que estar
    commiteado antes del POST para que el segundo candidato lo vea.

    ``ValueError`` también si el programa del caso no valida con SIIS: no tiene
    qué informar y no se reserva nada. Un segmento sin programa no entra acá.
    """
    programa = formulario.relevamiento.convocatoria.segmento.programa
    if programa is not None and not programa.valida_siis:
        raise ValueError("Este programa no valida con SIIS.")
    vigente = formulario.envios_sis.filter(vigente=True).first()
    if vigente is not None:
        # Atajo barato: evita armar el payload (6-8 consultas) de un caso que ya
        # está ocupado. La respuesta firme la da ``_reservar`` bajo el lock.
        return vigente

    base = _base_envio(formulario, solicitado_por)
    if es_alta_de_oficio(formulario.pk):
        # Antes de armar el payload (mismo orden que ``guardar_en_tabla_intermedia``):
        # sin catálogos, armarlo dejaría al caso en ERROR SIN_COPIA_CATALOGO.
        return _cerrado_por_alta_de_oficio(base)
    try:
        payload, faltantes = armar_payload(formulario, catalogos=catalogos)
    except CatalogoNoDisponible as exc:
        return EnvioSIIS.objects.create(
            estado=EnvioSIIS.Estado.ERROR,
            codigo_error=_codigo_de_catalogo(exc),
            detalles={"catalogo": [str(exc)]},
            resuelto_en=timezone.now(),
            **base,
        )
    # El registro audita lo que se mandó de verdad: los ids pueden venir del
    # segmento o de la corrección del caso, no solo del programa (Cambio 82).
    base["id_programa"] = payload.get("id_plan_soc", base["id_programa"])
    base["id_funcion"] = payload.get("id_fun_x_plan", base["id_funcion"])
    return _mandar_a_siis(
        formulario,
        payload,
        faltantes,
        base,
        exigir_aprobado=exigir_aprobado,
        estados_permitidos=estados_permitidos,
    )


def _mandar_a_siis(formulario, payload, faltantes, base, *, exigir_aprobado=True, estados_permitidos=None):
    """Reserva el caso, llama a la API y cierra el intento.

    Aparte porque la sincronización de la tabla intermedia manda un payload que
    ya estaba guardado, en vez de armarlo del caso, y la reserva y el registro
    del intento tienen que ser idénticos en los dos caminos (SIIS-01 y SIIS-04
    cubren también esa séptima vía).
    """
    try:
        envio = _reservar(
            formulario,
            base,
            payload,
            faltantes,
            exigir_aprobado=exigir_aprobado,
            estados_permitidos=estados_permitidos,
        )
    except CasoYaInformado as ocupado:
        return ocupado.envio
    if envio.estado != EnvioSIIS.Estado.EN_PROCESO:
        return envio
    # El HTTP va fuera de toda transacción: el ``EN_PROCESO`` ya está commiteado,
    # así que cualquier otro camino que entre mientras tanto lo ve y se retira.
    return _cerrar(envio, cargar_beneficiario(payload))


def guardar_en_tabla_intermedia(formulario, solicitado_por, catalogos=None, exigir_aprobado=True):
    """Deja el alta en la tabla intermedia de este lado. **No llama a SIIS.**

    Devuelve ``(alta, envio)``: el ``alta`` cuando se guardó, y el ``envio``
    cuando no se pudo --payload incompleto o catálogo caído-- con el mismo
    registro que dejaría un intento real, para que el caso aparezca en los
    resúmenes por el motivo correcto.

    Un caso ya informado a SIIS no se guarda: ya está del otro lado.
    """
    from programas.models import AltaIntermediaSIIS

    if exigir_aprobado and formulario.estado != Formulario.Estado.APROBADO:
        raise ValueError("Solo se informan a SIIS los casos aprobados.")
    if formulario.envios_sis.filter(vigente=True).exists():
        return None, None

    base = _base_envio(formulario, solicitado_por)
    if es_alta_de_oficio(formulario.pk):
        return None, _cerrado_por_alta_de_oficio(base)
    try:
        payload, faltantes = armar_payload(formulario, catalogos=catalogos)
    except CatalogoNoDisponible as exc:
        return None, EnvioSIIS.objects.create(
            estado=EnvioSIIS.Estado.ERROR,
            codigo_error=_codigo_de_catalogo(exc),
            detalles={"catalogo": [str(exc)]},
            resuelto_en=timezone.now(),
            **base,
        )
    base["id_programa"] = payload.get("id_plan_soc", base["id_programa"])
    base["id_funcion"] = payload.get("id_fun_x_plan", base["id_funcion"])
    if faltantes:
        return None, EnvioSIIS.objects.create(
            estado=EnvioSIIS.Estado.INCOMPLETO,
            codigo_error="DATOS_INCOMPLETOS",
            detalles=faltantes,
            payload=payload,
            resuelto_en=timezone.now(),
            **base,
        )

    valores = {campo: payload.get(campo) for campo in CAMPOS_TABLA}
    for campo in CAMPOS_FECHA:
        valores[campo] = _fecha_corregida(valores[campo])
    for campo, valor in valores.items():
        if valor is None and campo in ("apellido", "nombre", "sexo", "celular", "correo_electron",
                                       "barrio_actual", "calle_actual", "dpto_actual",
                                       "apellido_apoderado", "nombre_apoderado", "sexo_apoderado"):  # fmt: skip
            valores[campo] = ""
    valores["sincronizado"] = False
    valores["sincronizado_en"] = None
    valores["envio"] = None
    valores["guardado_por"] = solicitado_por
    alta, _ = AltaIntermediaSIIS.objects.update_or_create(formulario=formulario, defaults=valores)
    return alta, None


def payload_de(alta):
    """El payload tal como se guardó, listo para mandar. Los vacíos no viajan."""
    payload = {}
    for campo in CAMPOS_TABLA:
        valor = getattr(alta, campo)
        if valor is None or valor == "":
            continue
        payload[campo] = valor.isoformat() if campo in CAMPOS_FECHA else valor
    return payload


# Filas por página al drenar. El join con ``programas_formulario`` arrastra la
# foto del caso --27 KB cada una-- y pedir las 4.826 pendientes de una no entra
# en el ``read_timeout`` de 10 s de ECOM: muere con «Lost connection to server
# during query» antes de mandar nada. Mismo remedio que ``proceso_masivo.ids_de``
# (Cambio 106).
PAGINA_DRENAJE = 200


def _pendientes_por_paginas(modelo, limite=None, pagina=PAGINA_DRENAJE):
    """Las altas sin sincronizar, de a páginas por rango de pk.

    Se relee en cada vuelta en vez de materializar todo: las filas que el bucle
    ya marcó salen solas del filtro, y las que quedaron pendientes --excluidas,
    rechazadas-- se saltean por el ``pk__gt``. Así ninguna consulta pide más de
    ``pagina`` filas con su formulario al lado.
    """
    entregadas = 0
    ultimo = 0
    while True:
        if limite and entregadas >= limite:
            return
        cuantas = min(pagina, limite - entregadas) if limite else pagina
        tramo = list(
            modelo.objects.filter(sincronizado=False, pk__gt=ultimo)
            .select_related("formulario__ciudadano", "formulario__relevamiento__convocatoria__segmento__programa")
            .order_by("pk")[:cuantas]
        )
        if not tramo:
            return
        for alta in tramo:
            entregadas += 1
            yield alta
        ultimo = tramo[-1].pk


def sincronizar_tabla_intermedia(solicitado_por, limite=None, al_terminar=None, cortar_si=None):
    """Manda a SIIS lo que quedó pendiente en la tabla intermedia local.

    Es lo que evita que un alta se quede guardada acá para siempre: una corrida
    con destino SIIS vacía esto **antes** de seguir con los casos nuevos.

    Se manda el payload **tal como se guardó**, no uno recalculado: es lo que se
    revisó. Si entre medio se corrigieron datos, hay que volver a guardarlo con
    ``--destino tabla`` para regenerarlo.

    Antes de mandar cada fila se vuelve a mirar la lista de exclusión
    ``siis_enviar``: alguien pudo entrar a la lista **después** de quedar
    guardado acá, y el punto de la lista es que esa persona no llegue a SIIS.
    Esas filas se cuentan como ``excluidas`` y quedan pendientes, sin tocar.

    Devuelve ``{"altas": n, "rechazadas": n, "errores": n, "no_aprobables": n,
    "excluidas": n, "inciertos": n, "vigentes": n}``. ``inciertos`` son los envíos
    que quedaron ``INCIERTO`` o ``EN_PROCESO`` en esta pasada (no se sabe si el alta
    llegó) y ``vigentes`` las filas cuyo caso ya tenía un envío vigente por otro
    camino: se cierran sin mandar, y quien dosifica el drenaje tiene que verlas
    para no leer «0 pendientes» donde hay un alta por conciliar.
    ``al_terminar`` se llama con cada ``(alta, envio)`` para informar el avance.
    ``cortar_si(envio) -> bool`` es opcional: si devuelve ``True`` para un envío
    recién intentado, deja de pedir filas (el drenaje con freno no sigue golpeando
    a SIIS dentro del mismo lote). Sin él, se recorren todas.

    El estado del caso se **relee bajo lock** antes de mandar (SIIS-04): una fila
    guardada hace días puede corresponder a un caso que desde entonces pasó a
    BAJA, y el payload guardado no lo sabe. Esos casos se cuentan aparte y la
    fila queda pendiente: que una persona decida si se regenera o se descarta.
    """
    from programas.models import AltaIntermediaSIIS
    from programas.services.proceso_masivo import dnis_a_no_enviar

    cuenta = {
        "altas": 0,
        "rechazadas": 0,
        "errores": 0,
        "no_aprobables": 0,
        "excluidas": 0,
        "inciertos": 0,
        "vigentes": 0,
    }
    no_enviar = dnis_a_no_enviar()
    for alta in _pendientes_por_paginas(AltaIntermediaSIIS, limite):
        formulario = alta.formulario
        if no_enviar and _digitos(alta.dni) in no_enviar:
            cuenta["excluidas"] += 1
            continue
        if formulario.envios_sis.filter(vigente=True).exists():
            # Alguien lo mandó por otro camino: la fila ya no tiene nada que hacer.
            alta.sincronizado = True
            alta.sincronizado_en = timezone.now()
            alta.save(update_fields=["sincronizado", "sincronizado_en", "modificado"])
            cuenta["vigentes"] += 1
            continue
        try:
            envio = _mandar_a_siis(formulario, payload_de(alta), {}, _base_envio(formulario, solicitado_por))
        except ValueError:
            cuenta["no_aprobables"] += 1
            continue
        if envio.estado == EnvioSIIS.Estado.ENVIADO:
            alta.sincronizado = True
            alta.sincronizado_en = timezone.now()
            alta.envio = envio
            alta.save(update_fields=["sincronizado", "sincronizado_en", "envio", "modificado"])
            cuenta["altas"] += 1
        elif envio.codigo_error == CODIGO_EXCLUIDO:
            # Entró a la lista con el drenaje ya empezado.
            cuenta["excluidas"] += 1
        elif envio.estado == EnvioSIIS.Estado.RECHAZADO:
            cuenta["rechazadas"] += 1
        elif envio.estado in (EnvioSIIS.Estado.INCIERTO, EnvioSIIS.Estado.EN_PROCESO):
            cuenta["inciertos"] += 1
        else:
            cuenta["errores"] += 1
        if al_terminar is not None:
            al_terminar(alta, envio)
        if cortar_si is not None and cortar_si(envio):
            break
    return cuenta


def _codigo_de_catalogo(exc):
    """``codigo_error`` del envío que no salió por un catálogo."""
    return CODIGO_SIN_COPIA_CATALOGO if isinstance(exc, CopiaDeCatalogoFaltante) else "ERROR_TECNICO"


def mensaje_envio(envio):
    """``(nivel, texto)`` para el toast de la vista; ``nivel`` es un método de ``messages``."""
    if envio.estado == EnvioSIIS.Estado.ENVIADO:
        sufijo = f" (ID {envio.siis_id})" if envio.siis_id else ""
        return "success", f"Informado a SIIS{sufijo}."
    if envio.estado == EnvioSIIS.Estado.EN_PROCESO and not envio.incierto:
        desde = timezone.localtime(envio.creado).strftime("%H:%M") if envio.creado else "recién"
        return "info", f"El alta ya se está informando a SIIS (desde {desde}). Recargá en un minuto."
    if envio.estado == EnvioSIIS.Estado.INCIERTO or envio.estado == EnvioSIIS.Estado.EN_PROCESO:
        return (
            "warning",
            "No sabemos si SIIS registró el alta: no se reenvía hasta verificarlo con SIIS.",
        )
    if envio.estado == EnvioSIIS.Estado.RECHAZADO and envio.codigo_error == CODIGO_ALTA_DE_OFICIO:
        return "warning", "Alta de oficio: la persona ya figura en SIIS, no se vuelve a dar de alta."
    if envio.estado == EnvioSIIS.Estado.RECHAZADO and envio.codigo_error == CODIGO_EXCLUIDO:
        return "warning", MENSAJE_EXCLUIDO
    if envio.estado == EnvioSIIS.Estado.RECHAZADO and envio.codigo_error == "DUPLICADO_LOCAL":
        return (
            "warning",
            "Esta persona ya fue informada a SIIS en otro caso del mismo plan: no se vuelve a dar de alta.",
        )
    if envio.estado == EnvioSIIS.Estado.INCOMPLETO:
        cantidad = len(envio.detalles or {})
        return "warning", f"El envío a SIIS quedó pendiente: faltan {cantidad} dato(s). Completalos desde el caso."
    if envio.estado == EnvioSIIS.Estado.RECHAZADO:
        return "warning", "SIIS rechazó el alta del beneficiario: revisá los datos señalados y reenviá."
    if envio.codigo_error == CODIGO_SIN_COPIA_CATALOGO:
        # Es lo contrario de «SIIS no respondió»: no se consultó a SIIS. El texto
        # de abajo mandaba a revisar un servicio externo que nadie tocó, y lo que
        # hay que hacer es bajar la copia de los catálogos a esta base.
        return (
            "warning",
            "Faltan los catálogos de SIIS en la base: corré «sincronizar_programas_siis» o esperá al "
            "proceso de las 04:00, y reintentá. No se informó nada a SIIS.",
        )
    if envio.codigo_error == CODIGO_AMBIENTE_NO_PRD:
        # #569: tampoco se consultó a SIIS. Decir «no respondió» mandaría a revisar
        # un servicio que nadie tocó; lo que está mal es la variable del ambiente.
        return "error", MENSAJE_AMBIENTE_NO_PRD
    return "error", "SIIS no respondió correctamente; el envío quedó registrado para reintentar."
