"""La lista de exclusión ``siis_enviar``: quién NO se manda a SIIS.

El nombre dice «enviar» y la semántica es la contraria —lo eligió el PM—, así
que acá se fija lo único que importa: quien figura en esa tabla no llega a SIIS
por ningún camino. Ni como candidato nuevo, ni drenando la tabla intermedia,
ni aunque lo hayan agregado a la lista después de quedar guardado.

Y la confirmación: un alta en SIIS no se deshace desde acá, así que el total a
mandar tiene que pasar por los ojos de alguien antes de salir.
"""

from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import override_settings
from django.urls import reverse

from legajos.models import Ciudadano
from programas.models import AltaIntermediaSIIS, EnvioSIIS, Formulario, ListaEspera
from programas.services import proceso_masivo
from programas.services.siis_envio import (
    CODIGO_EXCLUIDO,
    MENSAJE_EXCLUIDO,
    Catalogos,
    enviar_beneficiario_a_siis,
    guardar_en_tabla_intermedia,
    mensaje_envio,
    sincronizar_tabla_intermedia,
)
from programas.tests.test_siis_envio import _catalogo_falso, _ConPayloadCompleto

TABLA = proceso_masivo.TABLA_SIIS_ENVIAR


def crear_tabla_siis_enviar(*dnis):
    """La tabla que carga el PM: una sola columna ``dni``."""
    with connection.cursor() as cur:
        cur.execute(f"CREATE TABLE {TABLA} (dni VARCHAR(20))")
        for dni in dnis:
            cur.execute(f"INSERT INTO {TABLA} (dni) VALUES (%s)", [str(dni)])


def _catalogos_falsos():
    return Catalogos(cargar=_catalogo_falso)


def _alta_ok(payload):
    return {"success": True, "siis_id": 999, "data": {"ok": True}}


class _BaseExclusionTest(_ConPayloadCompleto):
    def setUp(self):
        super().setUp()
        self.formulario.estado = Formulario.Estado.APROBADO
        self.formulario.save(update_fields=["estado"])

    def candidatos(self):
        return set(proceso_masivo.candidatos(filtrar_materias=False).values_list("pk", flat=True))


class LecturaDeLaTablaTests(_BaseExclusionTest):
    def test_sin_la_tabla_no_excluye_a_nadie(self):
        """Es una lista opcional: faltar deja todo como antes de que existiera."""
        self.assertEqual(proceso_masivo.dnis_a_no_enviar(), set())
        self.assertIn(self.formulario.pk, self.candidatos())

    def test_la_tabla_vacia_tampoco(self):
        crear_tabla_siis_enviar()

        self.assertEqual(proceso_masivo.dnis_a_no_enviar(), set())
        self.assertIn(self.formulario.pk, self.candidatos())

    def test_cruza_aunque_el_dni_venga_con_ceros_adelante(self):
        """La planilla sale de Excel, que se los come; la base puede tenerlos."""
        crear_tabla_siis_enviar(f"0{self.ciudadano.dni}")

        self.assertNotIn(self.formulario.pk, self.candidatos())

    def test_el_conteo_de_personas_no_cuenta_las_variantes(self):
        """``dnis_a_no_enviar`` devuelve hasta tres formas del mismo documento."""
        crear_tabla_siis_enviar("20301234", "7654321")

        self.assertEqual(len(proceso_masivo.dnis_crudos_a_no_enviar()), 2)
        self.assertGreater(len(proceso_masivo.dnis_a_no_enviar()), 2)


class NoLlegaPorNingunCaminoTests(_BaseExclusionTest):
    def setUp(self):
        super().setUp()
        crear_tabla_siis_enviar(self.ciudadano.dni)

    def test_deja_de_ser_candidato(self):
        self.assertNotIn(self.formulario.pk, self.candidatos())

    def test_tampoco_entra_a_la_tabla_intermedia(self):
        """La tabla local es la antesala de SIIS: dejarlo ahí sería dejarlo en camino."""
        pendientes = proceso_masivo.candidatos(
            filtrar_materias=False, destino=proceso_masivo.DESTINO_TABLA
        ).values_list("pk", flat=True)

        self.assertNotIn(self.formulario.pk, set(pendientes))

    def test_el_que_ya_estaba_guardado_no_se_sincroniza(self):
        """Lo agregaron a la lista después de quedar guardado: igual no sale."""
        with connection.cursor() as cur:
            cur.execute(f"DELETE FROM {TABLA}")
        guardar_en_tabla_intermedia(self.formulario, self.user, catalogos=self.cat)
        with connection.cursor() as cur:
            cur.execute(f"INSERT INTO {TABLA} (dni) VALUES (%s)", [str(self.ciudadano.dni)])

        with patch("programas.services.siis_envio.cargar_beneficiario") as api:
            cuenta = sincronizar_tabla_intermedia(self.user)

        api.assert_not_called()
        self.assertEqual(cuenta["excluidas"], 1)
        self.assertFalse(AltaIntermediaSIIS.objects.get().sincronizado)
        self.assertFalse(EnvioSIIS.objects.exists())

    def test_el_que_no_esta_en_la_lista_sigue_saliendo(self):
        """La exclusión tiene que ser quirúrgica, no frenar la corrida entera."""
        with connection.cursor() as cur:
            cur.execute(f"DELETE FROM {TABLA}")
            cur.execute(f"INSERT INTO {TABLA} (dni) VALUES ('99999999')")
        guardar_en_tabla_intermedia(self.formulario, self.user, catalogos=self.cat)

        with patch("programas.services.siis_envio.cargar_beneficiario", _alta_ok):
            cuenta = sincronizar_tabla_intermedia(self.user)

        self.assertEqual(cuenta["altas"], 1)
        self.assertEqual(cuenta["excluidas"], 0)


@override_settings(SIIS_API_CLIENT_ID="id-de-prueba", SIIS_API_CLIENT_SECRET="secreto-de-prueba")
class ConfirmacionTests(_BaseExclusionTest):
    def correr(self, *args, responde=None):
        salida = StringIO()
        with patch("programas.management.commands.procesar_casos_siis.Catalogos", _catalogos_falsos):
            with patch("programas.management.commands.procesar_casos_siis.sys.stdin") as entrada:
                entrada.isatty.return_value = responde is not None
                with patch("builtins.input", return_value=responde or ""):
                    call_command(
                        "procesar_casos_siis",
                        "--sin-filtro-materias",
                        "--solo-enviar",
                        *args,
                        stdout=salida,
                        stderr=salida,
                    )
        return salida.getvalue()

    def test_dice_cuantos_va_a_enviar_y_pregunta(self):
        with patch("programas.services.siis_envio.cargar_beneficiario", _alta_ok):
            salida = self.correr("--aplicar", "--usuario", self.user.username, responde="y")

        self.assertIn("Esta corrida puede mandar a SIIS", salida)
        self.assertIn("caso(s) nuevos como máximo", salida)
        self.assertTrue(EnvioSIIS.objects.filter(estado=EnvioSIIS.Estado.ENVIADO).exists())

    def test_si_contesta_que_no_no_manda_nada(self):
        with patch("programas.services.siis_envio.cargar_beneficiario") as api:
            salida = self.correr("--aplicar", "--usuario", self.user.username, responde="n")

        api.assert_not_called()
        self.assertIn("Cancelado", salida)
        self.assertFalse(EnvioSIIS.objects.exists())

    def test_enter_vacio_es_que_no(self):
        """El default tiene que ser no mandar: lo que entra a SIIS no se saca."""
        with patch("programas.services.siis_envio.cargar_beneficiario") as api:
            self.correr("--aplicar", "--usuario", self.user.username, responde="")

        api.assert_not_called()

    def test_con_si_no_pregunta(self):
        with patch("programas.services.siis_envio.cargar_beneficiario", _alta_ok):
            salida = self.correr("--si", "--aplicar", "--usuario", self.user.username, responde=None)

        self.assertIn("no se pregunta", salida)
        self.assertTrue(EnvioSIIS.objects.filter(estado=EnvioSIIS.Estado.ENVIADO).exists())

    def test_sin_terminal_y_sin_si_corta(self):
        """Un cron no puede contestar: que la pregunta no desaparezca ahí."""
        with self.assertRaises(CommandError) as ctx:
            self.correr("--aplicar", "--usuario", self.user.username, responde=None)

        self.assertIn("--si", str(ctx.exception))
        self.assertFalse(EnvioSIIS.objects.exists())

    def test_guardar_en_la_tabla_no_pregunta(self):
        """Es reversible: la pregunta es para lo que no se puede deshacer."""
        salida = self.correr("--destino", "tabla", "--aplicar", "--usuario", self.user.username, responde=None)

        self.assertNotIn("¿Querés enviar?", salida)
        self.assertEqual(AltaIntermediaSIIS.objects.count(), 1)

    def test_informa_la_lista_aunque_este_vacia(self):
        """«No se excluyó a nadie» tiene que ser una afirmación, no un silencio."""
        salida = self.correr("--destino", "tabla", "--aplicar", "--usuario", self.user.username, responde=None)

        self.assertIn("vacía o inexistente", salida)

    def test_informa_cuantos_excluye(self):
        crear_tabla_siis_enviar("11111111", "22222222")

        salida = self.correr("--destino", "tabla", "--aplicar", "--usuario", self.user.username, responde=None)

        self.assertIn("2 DNI que NO se mandan a SIIS", salida)


class NombreDeLaTablaTests(_BaseExclusionTest):
    """El PM la crea a mano y el nombre no coincide por accidente.

    La de testing se creó como ``SiisEnviar``; buscar ``siis_enviar`` no la
    encontraba --no es la capitalización, es el guion bajo-- y la lista salía
    vacía sin un solo error. Para algo cuyo trabajo es frenar envíos, ese
    silencio es la peor forma posible de fallar.
    """

    def _tabla(self, nombre, columna="DNI"):
        with connection.cursor() as cur:
            cur.execute(f"CREATE TABLE {nombre} ({columna} INT)")
            cur.execute(f"INSERT INTO {nombre} ({columna}) VALUES (%s)", [int(self.ciudadano.dni)])

    def test_la_encuentra_como_SiisEnviar(self):
        self._tabla("SiisEnviar")

        self.assertEqual(proceso_masivo.dnis_crudos_a_no_enviar(), {str(int(self.ciudadano.dni))})
        self.assertNotIn(self.formulario.pk, self.candidatos())

    def test_la_encuentra_como_siis_enviar(self):
        self._tabla("siis_enviar")

        self.assertNotIn(self.formulario.pk, self.candidatos())

    def test_una_tabla_con_otro_nombre_no_cuenta(self):
        """Mejor no excluir a nadie que excluir por una tabla que no es la lista."""
        self._tabla("otra_lista_cualquiera")

        self.assertEqual(proceso_masivo.dnis_crudos_a_no_enviar(), set())
        self.assertIn(self.formulario.pk, self.candidatos())


@override_settings(SIIS_API_CLIENT_ID="id-de-prueba", SIIS_API_CLIENT_SECRET="secreto-de-prueba")
class ConfirmarAntesDeDrenarTests(_BaseExclusionTest):
    """La pregunta tiene que ir ANTES de vaciar la tabla intermedia.

    El drenaje manda a SIIS y mandar no se deshace. Con la pregunta al final
    --como salió la primera versión-- contestar «no» cancelaba los casos nuevos
    pero las altas guardadas ya habían salido: en testing eran 1.295 contra la
    API de producción. Se detectó el 06/10/2026 antes de correrlo.
    """

    def correr(self, responde):
        salida = StringIO()
        guardar_en_tabla_intermedia(self.formulario, self.user, catalogos=self.cat)
        with patch("programas.management.commands.procesar_casos_siis.sys.stdin") as entrada:
            entrada.isatty.return_value = True
            with patch("builtins.input", return_value=responde):
                call_command(
                    "procesar_casos_siis",
                    "--sin-filtro-materias",
                    "--solo-enviar",
                    "--destino",
                    "siis",
                    "--aplicar",
                    "--usuario",
                    self.user.username,
                    stdout=salida,
                    stderr=salida,
                )
        return salida.getvalue()

    def test_contestar_que_no_tampoco_drena_la_tabla(self):
        with patch("programas.services.siis_envio.cargar_beneficiario") as api:
            salida = self.correr("n")

        api.assert_not_called()
        self.assertIn("Cancelado", salida)
        self.assertFalse(AltaIntermediaSIIS.objects.get().sincronizado)
        self.assertFalse(EnvioSIIS.objects.exists())

    def test_la_pregunta_dice_cuantas_guardadas_van_primero(self):
        """El número de la tabla intermedia es exacto y es el que más importa."""
        with patch("programas.services.siis_envio.cargar_beneficiario") as api:
            salida = self.correr("n")

        api.assert_not_called()
        self.assertIn("1 alta(s) guardada(s) en la tabla intermedia (salen primero)", salida)

    def test_contestar_que_si_drena(self):
        with patch("programas.services.siis_envio.cargar_beneficiario", _alta_ok):
            self.correr("y")

        self.assertTrue(AltaIntermediaSIIS.objects.get().sincronizado)

    def test_las_excluidas_no_se_cuentan_en_la_pregunta(self):
        """Si la lista las frena, no son altas que vayan a salir."""
        with connection.cursor() as cur:
            cur.execute(f"CREATE TABLE {TABLA} (dni VARCHAR(20))")
            cur.execute(f"INSERT INTO {TABLA} (dni) VALUES (%s)", [str(self.ciudadano.dni)])

        with patch("programas.services.siis_envio.cargar_beneficiario") as api:
            salida = self.correr("n")

        api.assert_not_called()
        self.assertIn("0 alta(s) guardada(s) en la tabla intermedia", salida)


@override_settings(SIIS_API_CLIENT_ID="id-de-prueba", SIIS_API_CLIENT_SECRET="secreto-de-prueba")
class DrenajePorPaginasTests(_BaseExclusionTest):
    """El drenaje pide las filas de a páginas, no todas de una.

    Pedir las 4.826 pendientes con su formulario al lado --27 KB de foto cada
    una, sobre una tabla de 283 MB-- no entra en el ``read_timeout`` de 10 s de
    ECOM: murió con «Lost connection to server during query» el 06/10/2026,
    antes de mandar nada. Mismo remedio que ``proceso_masivo.ids_de``.
    """

    def _altas(self, cuantas):
        """``cuantas`` filas pendientes, cada una con su propio caso."""
        for i in range(cuantas):
            ciudadano = Ciudadano.objects.create(
                dni=f"4000000{i}", nombre=f"N{i}", apellido=f"A{i}", fecha_nacimiento=date(2000, 1, 1), genero="M"
            )
            formulario = Formulario.objects.create(
                relevamiento=self.relevamiento, ciudadano=ciudadano, estado=Formulario.Estado.APROBADO
            )
            AltaIntermediaSIIS.objects.create(formulario=formulario, tdoc=1, dni=int(ciudadano.dni))

    @patch("programas.services.siis_envio.PAGINA_DRENAJE", 2)
    def test_drena_mas_filas_que_una_pagina(self):
        self._altas(5)

        with patch("programas.services.siis_envio.cargar_beneficiario", _alta_ok):
            cuenta = sincronizar_tabla_intermedia(self.user)

        self.assertEqual(cuenta["altas"], 5)
        self.assertEqual(AltaIntermediaSIIS.objects.filter(sincronizado=False).count(), 0)

    @patch("programas.services.siis_envio.PAGINA_DRENAJE", 2)
    def test_las_que_quedan_pendientes_no_frenan_el_avance(self):
        """Una excluida sigue en `sincronizado=False`: sin el pk__gt, bucle infinito."""
        self._altas(5)
        with connection.cursor() as cur:
            cur.execute(f"CREATE TABLE {TABLA} (dni VARCHAR(20))")
            cur.execute(f"INSERT INTO {TABLA} (dni) VALUES ('40000000'), ('40000002')")

        with patch("programas.services.siis_envio.cargar_beneficiario", _alta_ok):
            cuenta = sincronizar_tabla_intermedia(self.user)

        self.assertEqual(cuenta["excluidas"], 2)
        self.assertEqual(cuenta["altas"], 3)
        self.assertEqual(AltaIntermediaSIIS.objects.filter(sincronizado=False).count(), 2)

    @patch("programas.services.siis_envio.PAGINA_DRENAJE", 2)
    def test_el_limite_se_respeta_entre_paginas(self):
        self._altas(5)

        with patch("programas.services.siis_envio.cargar_beneficiario", _alta_ok):
            cuenta = sincronizar_tabla_intermedia(self.user, limite=3)

        self.assertEqual(cuenta["altas"], 3)
        self.assertEqual(AltaIntermediaSIIS.objects.filter(sincronizado=False).count(), 2)


@override_settings(SIIS_API_CLIENT_ID="id-de-prueba", SIIS_API_CLIENT_SECRET="secreto-de-prueba")
class TodasLasViasTests(_BaseExclusionTest):
    """Cambio 659: una persona de la lista no llega a SIIS por **ninguna** vía.

    Cada test pone al lado a otra persona que no está en la lista y comprueba que
    ella sí sale: sin eso, un comando que no manda a nadie también pasaría.
    ``cargar_beneficiario`` va siempre simulado: un alta en SIIS no tiene baja.
    """

    def setUp(self):
        super().setUp()
        self.libre = self._otro_caso("27999888")
        crear_tabla_siis_enviar(self.ciudadano.dni)
        self.api = patch("programas.services.siis_envio.cargar_beneficiario", side_effect=_alta_ok).start()
        for modulo in ("enviar_casos_siis", "reenviar_siis_pendientes", "procesar_casos_siis"):
            patch(f"programas.management.commands.{modulo}.Catalogos", _catalogos_falsos).start()
        patch.object(Catalogos, "sin_red", _catalogos_falsos).start()
        # Aprobar consulta antes la compatibilidad: tampoco esa llamada sale a la red.
        patch(
            "programas.services.validacion_siis.validar_compatibilidad",
            return_value={"success": True, "compatible": True, "data": {}},
        ).start()
        self.addCleanup(patch.stopall)
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])

    def _otro_caso(self, dni):
        ciudadano = Ciudadano.objects.create(
            dni=dni, nombre="Ana", apellido="Gomez", fecha_nacimiento=date(1994, 3, 2), genero="F"
        )
        return Formulario.objects.create(
            relevamiento=self.relevamiento,
            ciudadano=ciudadano,
            celular="3624123457",
            email_contacto="ana@email.com",
            estado=Formulario.Estado.APROBADO,
            validado_renaper=True,
            data=self.formulario.data,
        )

    def _error_tecnico(self, *casos):
        for caso in casos:
            EnvioSIIS.objects.create(
                formulario=caso, estado=EnvioSIIS.Estado.ERROR, codigo_error="ERROR_TECNICO", documento="1"
            )

    def correr(self, comando, *args):
        salida = StringIO()
        call_command(comando, *args, stdout=salida, stderr=salida)
        return salida.getvalue()

    def dnis_mandados(self):
        return [llamada.args[0]["dni"] for llamada in self.api.call_args_list]

    # ── Comandos ────────────────────────────────────────────────────────────

    def test_enviar_casos_siis(self):
        salida = self.correr("enviar_casos_siis", "--sin-filtro-materias", "--aplicar")

        self.assertEqual(self.dnis_mandados(), [27999888])
        self.assertFalse(self.formulario.envios_sis.exists())
        self.assertIn("1 DNI que NO se mandan a SIIS", salida)

    def test_enviar_casos_siis_con_todos_los_flags_que_amplian(self):
        EnvioSIIS.objects.create(formulario=self.formulario, estado=EnvioSIIS.Estado.RECHAZADO, documento="1")

        self.correr(
            "enviar_casos_siis",
            "--sin-filtro-materias",
            "--reintentar-rechazados",
            "--estados",
            "APROBADO,ENVIADO",
            "--si-entiendo",
            "--aplicar",
        )

        self.assertEqual(self.dnis_mandados(), [27999888])

    def test_enviar_casos_siis_en_ensayo_no_lo_cuenta(self):
        salida = self.correr("enviar_casos_siis", "--sin-filtro-materias")

        self.assertIn("A informar: 1 casos", salida)

    def test_reenviar_siis_pendientes(self):
        self._error_tecnico(self.formulario, self.libre)

        salida = self.correr("reenviar_siis_pendientes", "--aplicar")

        self.assertEqual(self.dnis_mandados(), [27999888])
        self.assertEqual(self.formulario.envios_sis.count(), 1)
        self.assertIn("1 DNI que NO se mandan a SIIS", salida)

    def test_reenviar_siis_pendientes_en_ensayo_no_lo_lista(self):
        self._error_tecnico(self.formulario, self.libre)

        salida = self.correr("reenviar_siis_pendientes")

        self.assertNotIn(f"caso #{self.formulario.pk} ", salida)
        self.assertIn(f"caso #{self.libre.pk} ", salida)

    def test_procesar_casos_siis(self):
        self.correr("procesar_casos_siis", "--sin-filtro-materias", "--solo-enviar", "--si", "--aplicar")

        self.assertEqual(self.dnis_mandados(), [27999888])

    def test_proceso_masivo_si_entra_a_la_lista_con_la_corrida_empezada(self):
        cuenta = proceso_masivo.Cuenta()

        for caso in (self.formulario, self.libre):
            proceso_masivo.procesar_caso(caso, self.user, self.cat, cuenta, solo_enviar=True)

        self.assertEqual(self.dnis_mandados(), [27999888])
        self.assertEqual((cuenta.excluidos, cuenta.altas, cuenta.rechazados), (1, 1, 0))

    def test_vaciado_de_la_tabla_intermedia(self):
        for caso in (self.formulario, self.libre):
            guardar_en_tabla_intermedia(caso, self.user, catalogos=self.cat)

        cuenta = sincronizar_tabla_intermedia(self.user)

        self.assertEqual(self.dnis_mandados(), [27999888])
        self.assertEqual((cuenta["excluidas"], cuenta["altas"]), (1, 1))

    def test_vaciado_si_entra_a_la_lista_con_el_drenaje_empezado(self):
        """La primera lectura no lo ve; la de la puerta, sí."""
        guardar_en_tabla_intermedia(self.formulario, self.user, catalogos=self.cat)

        with patch.object(proceso_masivo, "dnis_a_no_enviar", side_effect=[set(), {str(self.ciudadano.dni)}]):
            cuenta = sincronizar_tabla_intermedia(self.user)

        self.api.assert_not_called()
        self.assertEqual((cuenta["excluidas"], cuenta["rechazadas"]), (1, 0))
        self.assertFalse(AltaIntermediaSIIS.objects.get().sincronizado)

    # ── Pantalla ────────────────────────────────────────────────────────────

    def test_boton_enviar_a_siis(self):
        self.client.force_login(self.user)

        for caso in (self.formulario, self.libre):
            respuesta = self.client.post(reverse("becas:formulario_enviar_siis", args=[caso.pk]))
            self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(self.dnis_mandados(), [27999888])
        self.assertEqual(self.formulario.envio_siis_vigente.codigo_error, CODIGO_EXCLUIDO)

    def test_aprobar_desde_la_revision(self):
        Formulario.objects.filter(pk=self.formulario.pk).update(estado=Formulario.Estado.ENVIADO)
        self.client.force_login(self.user)

        with patch("programas.services.cupo.motivo_bloqueo_aprobacion", return_value=None):
            self.client.post(reverse("becas:formulario_aprobar", args=[self.formulario.pk]))

        self.formulario.refresh_from_db()
        self.assertEqual(self.formulario.estado, Formulario.Estado.APROBADO)
        self.api.assert_not_called()
        self.assertEqual(self.formulario.envios_sis.get().codigo_error, CODIGO_EXCLUIDO)

    def test_promover_desde_la_lista_de_espera(self):
        Formulario.objects.filter(pk=self.formulario.pk).update(estado=Formulario.Estado.ENVIADO)
        entrada = ListaEspera.objects.create(formulario=self.formulario, segmento=self.segmento, posicion=1)
        self.client.force_login(self.user)

        with patch("programas.services.cupo.motivo_bloqueo_aprobacion", return_value=None):
            self.client.post(reverse("becas:lista_espera_promover", args=[entrada.pk]))

        self.formulario.refresh_from_db()
        self.assertEqual(self.formulario.estado, Formulario.Estado.APROBADO)
        self.api.assert_not_called()
        self.assertEqual(self.formulario.envios_sis.get().codigo_error, CODIGO_EXCLUIDO)

    # ── La puerta común ─────────────────────────────────────────────────────

    def test_la_puerta_lo_cierra_sin_llamar_a_siis_y_dice_por_que(self):
        envio = enviar_beneficiario_a_siis(self.formulario, self.user, catalogos=self.cat)

        self.api.assert_not_called()
        self.assertEqual(envio.estado, EnvioSIIS.Estado.RECHAZADO)
        self.assertFalse(envio.vigente)
        self.assertEqual(mensaje_envio(envio), ("warning", MENSAJE_EXCLUIDO))

    def test_si_sale_de_la_lista_se_puede_informar(self):
        enviar_beneficiario_a_siis(self.formulario, self.user, catalogos=self.cat)
        with connection.cursor() as cur:
            cur.execute(f"DELETE FROM {TABLA}")

        envio = enviar_beneficiario_a_siis(self.formulario, self.user, catalogos=self.cat)

        self.assertEqual(envio.estado, EnvioSIIS.Estado.ENVIADO)
        self.assertEqual(self.dnis_mandados(), [int(self.ciudadano.dni)])
