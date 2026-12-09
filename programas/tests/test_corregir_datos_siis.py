"""Corrección de datos para que un caso pueda informarse a SIIS.

Cada clase fija una de las cuatro correcciones del comando y, sobre todo, lo
que **no** hace: no toca lo que ya está bien, no inventa donde no se le pide, y
escribe en la corrección del caso sin tocar la respuesta del ciudadano.
"""

import csv
import os
import tempfile
from datetime import date, timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from programas.models import AliasLocalidadSiis, LocalidadSiis, ProvinciaSiis
from programas.services.siis import SiisCatalogError
from programas.tests.test_siis_envio import _BaseEnvioTest, _catalogo_falso

TABLA_LOCALIDADES = "localidades_corregidas"
TABLA_RENAPER = "ciudadanos_renaper"

# Un alumno menor el día de la corrida (con una fecha fija deja de serlo al cumplir 18 y el caso cambia de camino).
NACIMIENTO_MENOR = timezone.localdate() - timedelta(days=365 * 10)


def crear_tabla_localidades(*filas):
    """La tabla que carga el organismo desde su planilla: ``(dni, localidad)``."""
    with connection.cursor() as cur:
        cur.execute(f"CREATE TABLE {TABLA_LOCALIDADES} (dni VARCHAR(20), localidad VARCHAR(200))")
        for dni, localidad in filas:
            cur.execute(f"INSERT INTO {TABLA_LOCALIDADES} (dni, localidad) VALUES (%s, %s)", [dni, localidad])


def crear_tabla_renaper(*filas):
    """El volcado de RENAPER, con las columnas que el comando lee."""
    with connection.cursor() as cur:
        cur.execute(f"CREATE TABLE {TABLA_RENAPER} (dni_consultado VARCHAR(20), fecha_nacimiento DATE, _ok INT)")
        for dni, fecha, ok in filas:
            cur.execute(
                f"INSERT INTO {TABLA_RENAPER} (dni_consultado, fecha_nacimiento, _ok) VALUES (%s, %s, %s)",
                [dni, fecha, ok],
            )


class _BaseCorreccionTest(_BaseEnvioTest):
    def setUp(self):
        super().setUp()
        self.provincia = ProvinciaSiis.objects.create(siis_id=1, nombre="CHACO", clave="chaco")
        self.resistencia = LocalidadSiis.objects.create(
            siis_id=1, provincia=self.provincia, nombre="RESISTENCIA", clave="resistencia"
        )
        self.machagai = LocalidadSiis.objects.create(
            siis_id=44, provincia=self.provincia, nombre="MACHAGAI", clave="machagai"
        )

    def correr(self, *args, **opciones):
        salida = StringIO()
        call_command("corregir_datos_siis", *args, stdout=salida, **opciones)
        return salida.getvalue()

    def correcciones(self):
        self.formulario.refresh_from_db()
        return self.formulario.datos_siis or {}

    def responder(self, destino, valor, texto=None):
        """Deja una respuesta del caso apuntando a un destino SIIS.

        El requisito se crea con el alcance del segmento porque
        ``respuestas_por_destino`` solo mira los que alcanzan al formulario.
        """
        from programas.models import RequisitoNativo

        requisito = RequisitoNativo.objects.filter(destino_siis=destino, segmento=self.segmento).first()
        if requisito is None:
            requisito = RequisitoNativo.objects.create(
                texto=texto or destino, tipo="STRING", destino_siis=destino, segmento=self.segmento
            )
        data = dict(self.formulario.data or {})
        data["requisitos"] = {**(data.get("requisitos") or {}), str(requisito.pk): valor}
        self.formulario.data = data
        self.formulario.save(update_fields=["data"])
        return requisito


class TablaFaltanteTests(_BaseCorreccionTest):
    def test_sin_la_tabla_de_localidades_no_corre(self):
        """Mejor cortar que correr a medias: el operador creería que ya está."""
        with self.assertRaises(CommandError) as ctx:
            self.correr()

        self.assertIn(TABLA_LOCALIDADES, str(ctx.exception))

    def test_sin_la_tabla_puede_correr_igual_si_se_pide_solo_lo_otro(self):
        self.correr("--sin-localidades", "--barrio-generico", "Sin especificar")


class EnsayoTests(_BaseCorreccionTest):
    def test_sin_aplicar_no_escribe_nada(self):
        crear_tabla_localidades((self.ciudadano.dni, "Machagai"))

        salida = self.correr()

        self.assertIn("ENSAYO", salida)
        self.assertEqual(self.correcciones(), {})


class FechaDelApoderadoTests(_BaseCorreccionTest):
    def setUp(self):
        super().setUp()
        crear_tabla_localidades()
        self.ciudadano.fecha_nacimiento = NACIMIENTO_MENOR
        self.ciudadano.save(update_fields=["fecha_nacimiento"])
        self.formulario.apoderado_dni = self.ciudadano.dni
        self.formulario.apoderado_fecha_nacimiento = NACIMIENTO_MENOR
        self.formulario.save()

    def test_corrige_la_fecha_del_apoderado_que_es_el_propio_alumno(self):
        salida = self.correr("--fecha-apoderado", "1990-01-01", "--aplicar")

        self.assertEqual(self.correcciones()["fecha_nacim_apoderado"], "1990-01-01")
        self.assertIn("apoderado con el DNI del propio alumno", salida)

    def test_no_toca_el_legajo_del_apoderado(self):
        """La corrección viaja a SIIS; lo que declaró la persona queda intacto."""
        self.correr("--fecha-apoderado", "1990-01-01", "--aplicar")

        self.formulario.refresh_from_db()
        self.assertEqual(self.formulario.apoderado_fecha_nacimiento, NACIMIENTO_MENOR)

    def test_sin_la_opcion_no_corrige_ninguna_fecha(self):
        salida = self.correr("--aplicar")

        self.assertNotIn("fecha_nacim_apoderado", self.correcciones())
        self.assertIn("Sin --fecha-apoderado", salida)

    def test_una_fecha_que_no_llega_a_18_se_rechaza_antes_de_escribir(self):
        """Con esa fecha SIIS rechazaría igual: mejor decirlo que hacer el trabajo dos veces."""
        reciente = (timezone.localdate() - timedelta(days=365)).isoformat()

        with self.assertRaises(CommandError) as ctx:
            self.correr("--fecha-apoderado", reciente, "--aplicar")

        self.assertIn("18", str(ctx.exception))

    def test_al_apoderado_mayor_de_edad_no_lo_toca(self):
        self.formulario.apoderado_dni = "25999888"
        self.formulario.apoderado_fecha_nacimiento = date(1980, 2, 2)
        self.formulario.save()

        self.correr("--fecha-apoderado", "1990-01-01", "--aplicar")

        self.assertNotIn("fecha_nacim_apoderado", self.correcciones())


class LocalidadTests(_BaseCorreccionTest):
    def _responder(self, texto_localidad, texto_provincia="Chaco"):
        """Deja el caso con la localidad y la provincia declaradas."""
        self.responder("prov_actual", texto_provincia, texto="Provincia")
        self.responder("loc_actual", texto_localidad, texto="Localidad")

    def test_toma_la_localidad_de_la_planilla_cuando_la_declarada_no_cruza(self):
        self._responder("Machagay del sur")
        crear_tabla_localidades((self.ciudadano.dni, "Machagai"))

        self.correr("--aplicar")

        self.assertEqual(self.correcciones()["loc_actual"], 44)

    def test_la_que_ya_cruza_no_se_toca_aunque_este_en_la_planilla(self):
        self._responder("Resistencia")
        crear_tabla_localidades((self.ciudadano.dni, "Machagai"))

        salida = self.correr("--aplicar")

        self.assertNotIn("loc_actual", self.correcciones())
        self.assertIn("localidad que ya cruzaba", salida)

    def test_le_saca_el_nombre_de_la_provincia_pegado_al_final(self):
        """«Barranqueras chaco» es la localidad bien escrita más texto de más."""
        self._responder("Resistencia chaco")
        crear_tabla_localidades()

        self.correr("--aplicar")

        self.assertEqual(self.correcciones()["loc_actual"], 1)

    def test_no_inventa_cuando_no_hay_de_donde(self):
        self._responder("Un lugar que no existe")
        crear_tabla_localidades()

        salida = self.correr("--aplicar")

        self.assertEqual(self.correcciones(), {})
        self.assertIn("no cruza y su DNI no está en la planilla", salida)


class IdDeLocalidadPorProvinciaTests(_BaseCorreccionTest):
    """El id de localidad se repite entre provincias: el 1 son 28 localidades.

    Quedarse con el id y buscar su provincia después con ``filter(siis_id=...)``
    devuelve la primera por orden alfabético de provincia —para el 1, ASUNCION
    (PARAGUAY)— y el par resultante existe en el padrón, así que SIIS lo acepta
    sin devolver error. Es la misma clase de fallo silencioso que dejó 4.139
    personas en la localidad equivocada el 01/10/2026.
    """

    def setUp(self):
        super().setUp()
        crear_tabla_localidades()
        # La misma Resistencia en otra provincia, como en el padrón real.
        otra = ProvinciaSiis.objects.create(siis_id=89, nombre="ASUNCION (PARAGUAY)", clave="asuncion (paraguay)")
        LocalidadSiis.objects.create(siis_id=1, provincia=otra, nombre="ASUNCION", clave="asuncion")

    def test_el_nacimiento_heredado_se_queda_en_la_provincia_del_domicilio(self):
        self.responder("prov_actual", "Chaco", texto="Provincia")
        self.responder("loc_actual", "Resistencia", texto="Localidad")
        self.responder("prov_nacim", "", texto="Provincia Nacimiento")
        self.responder("loc_nacim", "Sin Informar", texto="Localidad de nacimiento")

        self.correr("--heredar-nacimiento", "--aplicar")

        correcciones = self.correcciones()
        self.assertEqual(correcciones["loc_nacim"], 1)
        self.assertEqual(correcciones["prov_nacim"], 1, "heredó la provincia de Asunción en vez de Chaco")

    def test_un_nombre_que_existe_en_dos_provincias_no_se_resuelve_a_ciegas(self):
        """Sin saber la provincia, un nombre repetido no alcanza para decidir."""
        otra = ProvinciaSiis.objects.get(siis_id=89)
        LocalidadSiis.objects.create(siis_id=7, provincia=otra, nombre="MACHAGAI", clave="machagai")
        self.responder("prov_actual", "Provincia que no existe", texto="Provincia")
        self.responder("loc_actual", "Machagai", texto="Localidad")

        self.correr("--aplicar")

        self.assertNotIn("loc_actual", self.correcciones())


class BarrioTests(_BaseCorreccionTest):
    def setUp(self):
        super().setUp()
        crear_tabla_localidades()

    def _barrio(self, valor):
        self.responder("barrio_actual", valor, texto="Barrio")

    def test_un_barrio_corto_con_nombre_real_conserva_el_nombre(self):
        self._barrio("Sur")

        self.correr("--barrio-generico", "Sin especificar", "--aplicar")

        self.assertEqual(self.correcciones()["barrio_actual"], "Barrio Sur")

    def test_un_marcador_de_sin_dato_va_al_generico(self):
        self._barrio("-")

        self.correr("--barrio-generico", "Sin especificar", "--aplicar")

        self.assertEqual(self.correcciones()["barrio_actual"], "Sin especificar")

    def test_un_generico_demasiado_corto_se_rechaza(self):
        """SIIS pide 4 caracteres: un genérico de 2 no arregla nada."""
        with self.assertRaises(CommandError):
            self.correr("--barrio-generico", "NN", "--aplicar")


class FechaDeNacimientoTests(_BaseCorreccionTest):
    def setUp(self):
        super().setUp()
        crear_tabla_localidades()

    def test_corrige_la_fecha_futura_con_renaper(self):
        futura = timezone.localdate() + timedelta(days=30)
        self.ciudadano.fecha_nacimiento = futura
        self.ciudadano.save(update_fields=["fecha_nacimiento"])
        crear_tabla_renaper((self.ciudadano.dni, "2008-04-11", 1))

        salida = self.correr("--fecha-nacimiento-renaper", "--aplicar")

        self.ciudadano.refresh_from_db()
        self.assertEqual(self.ciudadano.fecha_nacimiento, date(2008, 4, 11))
        self.assertIn("fecha de nacimiento futura corregida", salida)

    def test_no_pisa_una_fecha_plausible(self):
        """Solo lo imposible: una fecha creíble no se toca ni con RENAPER en contra."""
        crear_tabla_renaper((self.ciudadano.dni, "2008-04-11", 1))

        self.correr("--fecha-nacimiento-renaper", "--aplicar")

        self.ciudadano.refresh_from_db()
        self.assertEqual(self.ciudadano.fecha_nacimiento, date(1995, 6, 15))

    def test_sin_fila_en_renaper_no_inventa(self):
        futura = timezone.localdate() + timedelta(days=30)
        self.ciudadano.fecha_nacimiento = futura
        self.ciudadano.save(update_fields=["fecha_nacimiento"])
        crear_tabla_renaper(("99999999", "2008-04-11", 1))

        salida = self.correr("--fecha-nacimiento-renaper", "--aplicar")

        self.ciudadano.refresh_from_db()
        self.assertEqual(self.ciudadano.fecha_nacimiento, futura)
        self.assertIn("RENAPER no puede corregir", salida)


class IdempotenciaTests(_BaseCorreccionTest):
    def test_correrlo_dos_veces_no_cambia_nada_la_segunda(self):
        crear_tabla_localidades()
        self.ciudadano.fecha_nacimiento = NACIMIENTO_MENOR
        self.ciudadano.save(update_fields=["fecha_nacimiento"])
        self.formulario.apoderado_dni = self.ciudadano.dni
        self.formulario.apoderado_fecha_nacimiento = NACIMIENTO_MENOR
        self.formulario.save()

        self.correr("--fecha-apoderado", "1990-01-01", "--aplicar")
        primero = self.correcciones()
        salida = self.correr("--fecha-apoderado", "1980-01-01", "--aplicar")

        self.assertEqual(self.correcciones(), primero)
        self.assertIn("apoderado ya corregido antes", salida)


class NoTocaLosYaInformadosTests(_BaseCorreccionTest):
    def test_un_caso_con_alta_en_siis_queda_fuera(self):
        """Ya está en SIIS: corregirlo acá no cambiaría nada allá y confunde."""
        from programas.models import EnvioSIIS

        crear_tabla_localidades((self.ciudadano.dni, "Machagai"))
        EnvioSIIS.objects.create(
            formulario=self.formulario, estado=EnvioSIIS.Estado.ENVIADO, documento=self.ciudadano.dni, siis_id=5
        )

        salida = self.correr("--aplicar")

        self.assertEqual(self.correcciones(), {})
        self.assertIn("No hay casos pendientes", salida)


class CorreccionManualEnElMedioTests(_BaseCorreccionTest):
    """G3-06: el comando leía el lote, calculaba, y escribía el JSON **entero**.

    Entre esas dos cosas pasan segundos: lo que el coordinador guarde desde la
    ficha en esa ventana —o lo que escriba el masivo— se perdía sin dejar rastro.
    Desde #513 no es una ventana manual: el paso 5 de `correr_alta_siis` corre
    `corregir_datos_siis --aplicar` en cada corrida.

    El patch de `_corregir_localidad` es la forma de ponerse **dentro** de esa
    ventana: corre después de la lectura del lote y antes del `bulk_update`.
    """

    def setUp(self):
        super().setUp()
        self.responder("prov_actual", "Chaco", texto="Provincia")
        self.responder("loc_actual", "Machagay del sur", texto="Localidad")
        crear_tabla_localidades((self.ciudadano.dni, "Machagai"))

    def guardar_desde_la_ficha(self, datos):
        """Simula el POST del modal «Completar datos para SIIS» en el medio."""
        from programas.management.commands.corregir_datos_siis import Command
        from programas.models import Formulario

        original = Command._corregir_localidad

        def en_el_medio(comando, caso, *args, **kwargs):
            resultado = original(comando, caso, *args, **kwargs)
            Formulario.objects.filter(pk=self.formulario.pk).update(
                datos_siis={**(Formulario.objects.get(pk=self.formulario.pk).datos_siis or {}), **datos}
            )
            return resultado

        return patch.object(Command, "_corregir_localidad", en_el_medio)

    def test_la_correccion_manual_de_otro_campo_sobrevive(self):
        with self.guardar_desde_la_ficha({"barrio_actual": "Barrio Sur"}):
            self.correr("--aplicar")

        correcciones = self.correcciones()
        self.assertEqual(correcciones["barrio_actual"], "Barrio Sur")
        self.assertEqual(correcciones["loc_actual"], 44)

    def test_la_correccion_manual_del_mismo_campo_gana(self):
        """Quien miró el caso sabe más que la planilla, y además lo hizo después."""
        with self.guardar_desde_la_ficha({"loc_actual": 1}):
            salida = self.correr("--aplicar")

        self.assertEqual(self.correcciones()["loc_actual"], 1)
        self.assertIn("corrección más nueva", salida)

    def reservar_al_tomar_el_candado(self):
        """Crea el ``EnvioSIIS`` en el instante en que el comando pide el candado.

        Es la ventana exacta que abría leer los envíos vigentes **antes** del
        ``select_for_update``: ``siis_envio._reservar`` bloquea la fila del
        ``Formulario`` y recién después crea el ``EnvioSIIS``, así que una reserva
        que arranca ahí no estaba en la lectura previa.

        En SQLite el candado es un no-op, así que lo que este test fija no es el
        bloqueo —eso lo da el motor— sino el **orden de las dos consultas**, que
        es lo único que el código puede garantizar y lo que cierra la ventana en
        MariaDB. Se proxea el manager de ``Formulario`` y no el método del
        `Manager` base para no tocar el de todos los modelos.
        """
        from programas.models import EnvioSIIS, Formulario

        prueba = self

        class ManagerQueReserva:
            disparado = False

            def __init__(self, real):
                self._real = real

            def __getattr__(self, nombre):
                return getattr(self._real, nombre)

            def select_for_update(self, *args, **kwargs):
                if not ManagerQueReserva.disparado:
                    ManagerQueReserva.disparado = True
                    EnvioSIIS.objects.create(
                        formulario=prueba.formulario,
                        estado=EnvioSIIS.Estado.EN_PROCESO,
                        documento=prueba.ciudadano.dni,
                    )
                return self._real.select_for_update(*args, **kwargs)

        return patch.object(Formulario, "objects", ManagerQueReserva(Formulario.objects))

    def test_una_reserva_que_entra_con_el_candado_tambien_frena_la_escritura(self):
        """Los envíos vigentes se leen **después** de tomar el candado.

        Al revés, el comando le reescribe el `datos_siis` a un caso cuyo payload
        ya salió para SIIS, y SIIS no tiene baja.
        """
        with self.reservar_al_tomar_el_candado():
            salida = self.correr("--aplicar")

        self.assertEqual(self.correcciones(), {})
        self.assertEqual(self.formulario.trazas.count(), 0)
        self.assertIn("envío a SIIS vigente", salida)

    def test_un_caso_tomado_por_un_envio_en_vuelo_no_se_toca(self):
        """Mientras hay un alta en vuelo, el payload ya se armó: cambiarle los
        datos ahora solo logra que la base y SIIS digan cosas distintas."""
        from programas.models import EnvioSIIS

        EnvioSIIS.objects.create(
            formulario=self.formulario, estado=EnvioSIIS.Estado.EN_PROCESO, documento=self.ciudadano.dni
        )

        salida = self.correr("--aplicar")

        self.assertEqual(self.correcciones(), {})
        self.assertIn("envío a SIIS vigente", salida)

    def test_deja_una_traza_por_caso_con_el_usuario_que_lo_corrio(self):
        from django.contrib.auth.models import User

        usuario = User.objects.create_user("operador_siis", password="x")

        self.correr("--aplicar", "--usuario", "operador_siis")

        trazas = list(self.formulario.trazas.all())
        self.assertEqual(len(trazas), 1)
        self.assertEqual(trazas[0].editado_por, usuario)
        self.assertIn("corregir_datos_siis", trazas[0].campo)
        self.assertIn("loc_actual", trazas[0].valor_nuevo)

    def test_sin_usuario_la_traza_queda_sin_autor_pero_queda(self):
        self.correr("--aplicar")

        self.assertEqual(self.formulario.trazas.count(), 1)
        self.assertIsNone(self.formulario.trazas.first().editado_por)

    def test_el_ensayo_no_deja_traza(self):
        self.correr()

        self.assertEqual(self.formulario.trazas.count(), 0)

    def test_un_usuario_inexistente_corta_antes_de_escribir(self):
        with self.assertRaisesMessage(CommandError, "No existe el usuario «fulano»"):
            self.correr("--aplicar", "--usuario", "fulano")

        self.assertEqual(self.correcciones(), {})


class AliasDeLocalidadTests(_BaseCorreccionTest):
    def test_la_equivalencia_cargada_resuelve_el_texto(self):
        AliasLocalidadSiis.objects.create(
            provincia=self.provincia, clave="machagay", localidad=self.machagai, texto="Machagay"
        )
        crear_tabla_localidades((self.ciudadano.dni, "Machagay"))
        self.responder("prov_actual", "Chaco", texto="Provincia")
        self.responder("loc_actual", "No existe", texto="Localidad")

        self.correr("--aplicar")

        self.assertEqual(self.correcciones()["loc_actual"], 44)


@patch("programas.management.commands.corregir_datos_siis.catalogo", _catalogo_falso)
class EstadoCivilSinEquivalenteTests(_BaseCorreccionTest):
    """«Separado/a»: el relevamiento lo ofrece y el catálogo de SIIS no lo tiene.

    Sin reemplazo el caso no se intenta siquiera, porque ``est_civil`` es
    obligatorio y un faltante lo deja afuera del universo de enviables: no
    aparece entre los rechazados, que es donde uno iría a buscarlo.
    """

    def setUp(self):
        super().setUp()
        crear_tabla_localidades()

    def test_el_declarado_que_siis_no_tiene_queda_con_el_de_reemplazo(self):
        self.responder("est_civil", "Separado/a", texto="Estado civil")

        salida = self.correr("--sin-localidades", "--estado-civil-sin-equivalente", "Soltero/a", "--aplicar")

        self.assertEqual(self.correcciones()["est_civil"], 1)
        self.assertIn("Separado/a", salida)

    def test_no_toca_la_respuesta_del_ciudadano(self):
        requisito = self.responder("est_civil", "Separado/a", texto="Estado civil")

        self.correr("--sin-localidades", "--estado-civil-sin-equivalente", "Soltero/a", "--aplicar")

        self.formulario.refresh_from_db()
        self.assertEqual(self.formulario.data["requisitos"][str(requisito.pk)], "Separado/a")

    def test_el_que_si_cruza_no_se_pisa(self):
        self.responder("est_civil", "Casado/a", texto="Estado civil")

        self.correr("--sin-localidades", "--estado-civil-sin-equivalente", "Soltero/a", "--aplicar")

        self.assertNotIn("est_civil", self.correcciones())

    def test_la_respuesta_vacia_no_se_completa(self):
        """Ahí el dato no está: ponerle uno sería inventarlo, no corregirlo."""
        self.responder("est_civil", "", texto="Estado civil")

        self.correr("--sin-localidades", "--estado-civil-sin-equivalente", "Soltero/a", "--aplicar")

        self.assertNotIn("est_civil", self.correcciones())

    def test_sin_la_opcion_no_corrige_ninguno(self):
        self.responder("est_civil", "Separado/a", texto="Estado civil")

        self.correr("--sin-localidades", "--aplicar")

        self.assertNotIn("est_civil", self.correcciones())

    def test_la_correccion_previa_no_se_pisa(self):
        self.responder("est_civil", "Separado/a", texto="Estado civil")
        self.formulario.datos_siis = {"est_civil": 5}
        self.formulario.save(update_fields=["datos_siis"])

        self.correr("--sin-localidades", "--estado-civil-sin-equivalente", "Soltero/a", "--aplicar")

        self.assertEqual(self.correcciones()["est_civil"], 5)

    def test_un_reemplazo_que_siis_tampoco_tiene_corta_antes_de_escribir(self):
        self.responder("est_civil", "Separado/a", texto="Estado civil")

        with self.assertRaises(CommandError) as ctx:
            self.correr("--sin-localidades", "--estado-civil-sin-equivalente", "Amancebado", "--aplicar")

        self.assertIn("Amancebado", str(ctx.exception))
        self.assertEqual(self.correcciones(), {})


class EstadoCivilSinCatalogoTests(_BaseCorreccionTest):
    def test_con_la_api_caida_dice_que_es_la_api_y_no_el_estado_civil(self):
        """``_catalogo_que_se_rinde`` se traga el error: sin esto diría que el
        estado civil no existe, que es la pista equivocada."""
        crear_tabla_localidades()
        self.responder("est_civil", "Separado/a", texto="Estado civil")

        def falla(nombre):
            raise SiisCatalogError("sin credenciales")

        with patch("programas.management.commands.corregir_datos_siis.catalogo", falla):
            with self.assertRaises(CommandError) as ctx:
                self.correr("--sin-localidades", "--estado-civil-sin-equivalente", "Soltero/a", "--aplicar")

        self.assertIn("catálogo de estados civiles", str(ctx.exception))
        self.assertIn("sin credenciales", str(ctx.exception))


class ExportarSinCruceTests(_BaseCorreccionTest):
    """``--exportar-sin-cruce``: el listado para que el organismo complete la localidad."""

    def setUp(self):
        super().setUp()
        self.directorio = tempfile.TemporaryDirectory()
        self.addCleanup(self.directorio.cleanup)
        self.ruta = os.path.join(self.directorio.name, "sin_cruce.csv")

    def _declarar(self, localidad):
        self.responder("prov_actual", "Chaco", texto="Provincia")
        self.responder("loc_actual", localidad, texto="Localidad")

    def _filas(self):
        with open(self.ruta, newline="", encoding="utf-8-sig") as archivo:
            return list(csv.DictReader(archivo))

    def test_una_fila_por_caso_que_no_cruza_con_la_columna_para_completar(self):
        self._declarar("Un lugar que no existe")
        crear_tabla_localidades((self.ciudadano.dni, "Otro lugar inexistente"))

        self.correr("--exportar-sin-cruce", self.ruta)

        filas = self._filas()
        self.assertEqual(len(filas), 1)
        fila = filas[0]
        self.assertEqual(fila["caso_pk"], str(self.formulario.pk))
        self.assertEqual(fila["dni"], str(self.ciudadano.dni))
        self.assertEqual(fila["localidad_declarada"], "Un lugar que no existe")
        self.assertEqual(fila["texto_planilla"], "Otro lugar inexistente")
        self.assertEqual(fila["motivo"], "loc_planilla_no_cruza")
        self.assertEqual(fila["localidad_siis"], "")

    def test_el_caso_sin_dato_en_la_planilla_sale_con_su_motivo(self):
        self._declarar("Un lugar que no existe")
        crear_tabla_localidades()

        self.correr("--exportar-sin-cruce", self.ruta)

        filas = self._filas()
        self.assertEqual([f["motivo"] for f in filas], ["loc_sin_dato_en_planilla"])
        self.assertEqual(filas[0]["texto_planilla"], "")

    def test_el_caso_que_cruza_no_sale(self):
        self._declarar("Resistencia")
        crear_tabla_localidades()

        self.correr("--exportar-sin-cruce", self.ruta)

        self.assertEqual(self._filas(), [])

    def test_el_caso_que_la_planilla_resuelve_no_sale(self):
        self._declarar("Machagay del sur")
        crear_tabla_localidades((self.ciudadano.dni, "Machagai"))

        self.correr("--exportar-sin-cruce", self.ruta)

        self.assertEqual(self._filas(), [])

    def test_en_ensayo_exporta_y_no_toca_la_base(self):
        self._declarar("Un lugar que no existe")
        crear_tabla_localidades()

        salida = self.correr("--exportar-sin-cruce", self.ruta)

        self.assertIn("ENSAYO", salida)
        self.assertEqual(len(self._filas()), 1)
        self.assertEqual(self.correcciones(), {})

    def test_el_texto_libre_que_parece_formula_sale_neutralizado(self):
        self._declarar('=HYPERLINK("x")')
        crear_tabla_localidades((self.ciudadano.dni, "+cmd|calc"))

        self.correr("--exportar-sin-cruce", self.ruta)

        fila = self._filas()[0]
        self.assertEqual(fila["localidad_declarada"], '\'=HYPERLINK("x")')
        self.assertEqual(fila["texto_planilla"], "'+cmd|calc")

    def test_con_sin_localidades_no_hay_nada_que_listar(self):
        crear_tabla_localidades()
        with self.assertRaises(CommandError):
            self.correr("--exportar-sin-cruce", self.ruta, "--sin-localidades")

    def test_el_archivo_lleva_bom_para_excel(self):
        self._declarar("Un lugar que no existe")
        crear_tabla_localidades()

        self.correr("--exportar-sin-cruce", self.ruta)

        with open(self.ruta, "rb") as archivo:
            self.assertTrue(archivo.read().startswith(b"\xef\xbb\xbf"))

    def test_con_guion_manda_el_csv_a_stdout_y_el_log_a_stderr(self):
        self._declarar("Un lugar que no existe")
        crear_tabla_localidades()
        salida, errores = StringIO(), StringIO()

        call_command("corregir_datos_siis", "--exportar-sin-cruce", "-", stdout=salida, stderr=errores)

        filas = list(csv.DictReader(StringIO(salida.getvalue().lstrip("﻿"))))
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["localidad_declarada"], "Un lugar que no existe")
        self.assertIn("ENSAYO", errores.getvalue())
        self.assertNotIn("ENSAYO", salida.getvalue())


class CargarLocalidadesTests(_BaseCorreccionTest):
    """``--cargar-localidades``: del CSV completado a la tabla de localidades corregidas."""

    def setUp(self):
        super().setUp()
        self.directorio = tempfile.TemporaryDirectory()
        self.addCleanup(self.directorio.cleanup)
        self.ruta = os.path.join(self.directorio.name, "completado.csv")

    def _csv(self, *filas, delimiter=",", encoding="utf-8-sig"):
        with open(self.ruta, "w", newline="", encoding=encoding) as archivo:
            escritor = csv.writer(archivo, delimiter=delimiter)
            escritor.writerow(["caso_pk", "dni", "localidad_siis"])
            for dni, localidad in filas:
                escritor.writerow([1, dni, localidad])

    def _tabla(self):
        with connection.cursor() as cur:
            cur.execute(f"SELECT dni, localidad FROM {TABLA_LOCALIDADES} ORDER BY dni")
            return [tuple(f) for f in cur.fetchall()]

    def test_en_seco_por_defecto_no_escribe(self):
        crear_tabla_localidades()
        self._csv(("111", "Machagai"))

        salida = self.correr("--cargar-localidades", self.ruta)

        self.assertEqual(self._tabla(), [])
        self.assertIn("Ensayo", salida)

    def test_con_aplicar_inserta_y_actualiza(self):
        crear_tabla_localidades(("222", "Otra"), ("333", "Machagai"))
        self._csv(("111", "Machagai"), ("222", "Resistencia"), ("333", "Machagai"))

        self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [("111", "Machagai"), ("222", "Resistencia"), ("333", "Machagai")])

    def test_deja_afuera_lo_vacio_lo_inexistente_y_lo_contradictorio(self):
        crear_tabla_localidades()
        self._csv(("111", ""), ("222", "No existe en SIIS"), ("333", "Machagai"), ("333", "Resistencia"))

        self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [])

    def test_lo_cargado_lo_toma_la_correccion(self):
        self.responder("prov_actual", "Chaco", texto="Provincia")
        self.responder("loc_actual", "Un lugar que no existe", texto="Localidad")
        crear_tabla_localidades()
        self._csv((self.ciudadano.dni, "Machagai"))

        self.correr("--cargar-localidades", self.ruta, "--aplicar")
        self.correr("--aplicar")

        self.assertEqual(self.correcciones()["loc_actual"], 44)

    def test_no_se_pueden_pedir_las_dos_cosas_juntas(self):
        crear_tabla_localidades()
        with self.assertRaises(CommandError):
            self.correr("--cargar-localidades", self.ruta, "--exportar-sin-cruce", self.ruta)

    def test_csv_con_punto_y_coma_de_excel_es_ar(self):
        crear_tabla_localidades()
        self._csv(("111", "Machagai"), delimiter=";")

        self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [("111", "Machagai")])

    def test_csv_en_cp1252_con_tildes(self):
        LocalidadSiis.objects.create(siis_id=7, provincia=self.provincia, nombre="SÁENZ PEÑA", clave="saenz pena")
        crear_tabla_localidades()
        self._csv(("111", "Sáenz Peña"), delimiter=";", encoding="cp1252")

        self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [("111", "Sáenz Peña")])

    def test_un_archivo_ilegible_dice_como_guardarlo(self):
        crear_tabla_localidades()
        with open(self.ruta, "wb") as archivo:
            archivo.write(b"dni;localidad_siis\n1;\x81\x8d\x8f\n")

        with self.assertRaises(CommandError) as ctx:
            self.correr("--cargar-localidades", self.ruta)

        self.assertIn("CSV UTF-8", str(ctx.exception))

    def test_acepta_un_alias_con_destino(self):
        AliasLocalidadSiis.objects.create(
            provincia=self.provincia, clave="barrio norte", texto="Barrio Norte", localidad=self.resistencia
        )
        crear_tabla_localidades()
        self._csv(("111", "Barrio Norte"))

        self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [("111", "Barrio Norte")])

    def test_un_alias_sin_destino_no_cuenta_como_equivalencia(self):
        AliasLocalidadSiis.objects.create(
            provincia=self.provincia, clave="barrio norte", texto="Barrio Norte", localidad=None
        )
        crear_tabla_localidades()
        self._csv(("111", "Barrio Norte"))

        self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [])

    def test_un_nombre_repetido_entre_provincias_se_carga_con_aviso(self):
        otra = ProvinciaSiis.objects.create(siis_id=2, nombre="CORRIENTES", clave="corrientes")
        LocalidadSiis.objects.create(siis_id=9, provincia=otra, nombre="RESISTENCIA", clave="resistencia")
        crear_tabla_localidades()
        self._csv(("111", "Resistencia"))

        salida = self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [("111", "Resistencia")])
        self.assertIn("solo cruza si la provincia declarada es la correcta", salida)

    def test_un_alias_que_no_esta_en_el_catalogo_se_carga_con_aviso(self):
        """El alias se busca acotado a la provincia del caso: depende de que sea la correcta."""
        otra = ProvinciaSiis.objects.create(siis_id=2, nombre="CORRIENTES", clave="corrientes")
        AliasLocalidadSiis.objects.create(
            provincia=otra, clave="barrio norte", texto="Barrio Norte", localidad=self.resistencia
        )
        crear_tabla_localidades()
        self._csv(("111", "Barrio Norte"))

        salida = self.correr("--cargar-localidades", self.ruta, "--aplicar")

        self.assertEqual(self._tabla(), [("111", "Barrio Norte")])
        self.assertIn("o la de la equivalencia", salida)

    def test_un_nombre_unico_no_lleva_aviso_de_repetido(self):
        crear_tabla_localidades()
        self._csv(("111", "Machagai"))

        salida = self.correr("--cargar-localidades", self.ruta)

        self.assertNotIn("solo cruza si la provincia", salida)
