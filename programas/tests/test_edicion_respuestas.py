"""Editar las respuestas de un caso desde el detalle (#1476)."""

from datetime import date
from io import StringIO

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Localidad, Municipio, Provincia
from legajos.models import Ciudadano
from programas.management.commands.seed_becas import ROL_COORDINADOR_REGIONAL
from programas.models import AdjuntoFormulario, Convocatoria, Formulario, ListaEspera, Relevamiento, Segmento
from programas.services.campo import revisar_carga
from programas.services.respuestas import huella_definicion, legacy_desde_respuestas

F1, F2 = "5b0f6a34-4b7c-4c55-9b7e-0d5a3a1f0001", "5b0f6a34-4b7c-4c55-9b7e-0d5a3a1f0002"


def campo(clave, texto, tipo="STRING", **extra):
    return {
        "tipo_item": "campo",
        "clave": clave,
        "id": int(clave[3:]) if clave.startswith("pg-") else None,
        "texto": texto,
        "tipo": tipo,
        "obligatorio": False,
        "opciones": [],
        "origen": "pregunta",
        "condicion": None,
        **extra,
    }


def grupo(clave, titulo, items, **extra):
    return {"clave": clave, "tipo": "grupo", "titulo": titulo, "condicion": None, "items": items, **extra}


def si(fuente, operador, valor):
    return {"modo": "todas", "reglas": [{"fuente": fuente, "op": operador, "valor": valor}]}


FOTO = {
    "version": 1,
    "canal": "app",
    "destinos_siis": [],
    "items": [
        grupo(
            "g-titular",
            "Titular",
            [
                campo("lg-fecha", "Fecha de nacimiento", "DATE", origen="legajo", vinculo="fecha_nacimiento"),
                campo("lg-tel", "Celular", origen="legajo", vinculo="telefono", obligatorio=True),
            ],
        ),
        grupo(
            "g-1",
            "Estudios",
            [
                campo("pg-1", "Escuela", obligatorio=True),
                campo("pg-2", "¿Trabaja?", "SELECTOR", opciones=["Sí", "No"]),
                campo("pg-3", "Horas por semana", "INT", condicion=si("pg-2", "es", "Sí")),
                campo("pg-4", "Constancia", "ARCHIVO"),
                campo("pg-5", "Turnos", "SELECTOR_MULTIPLE", opciones=["Mañana", "Tarde"]),
            ],
        ),
        grupo(
            "g-hogar",
            "Hogar",
            [campo("cp-nombre", "Nombre"), campo("cp-dni", "Foto del DNI", "ARCHIVO")],
            repetible={"etiqueta_fila": "Integrante"},
        ),
    ],
}


class EdicionDeRespuestasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_becas", stdout=StringIO())
        cls.revisor = User.objects.create_superuser("revisor", password="x")
        segmento = Segmento.objects.create(nombre="Segmento", cupo_maximo=100)
        convocatoria = Convocatoria.objects.create(
            nombre="Convocatoria", segmento=segmento, fecha_inicio="2026-01-01", fecha_fin="2026-12-31"
        )
        cls.relevamiento = Relevamiento.objects.create(
            convocatoria=convocatoria,
            territorial=User.objects.create_user("territorial"),
            fecha_asignada=timezone.now(),
        )

    def setUp(self):
        self.client.force_login(self.revisor)

    def _caso(self, respuestas=None, foto=FOTO, **extra):
        persona = Ciudadano.objects.create(
            dni="30111222", nombre="Ana", apellido="Gómez", telefono="111", fecha_nacimiento=date(1990, 1, 1)
        )
        caso = Formulario.objects.create(
            **{
                "relevamiento": self.relevamiento,
                "ciudadano": persona,
                "celular": "111",
                "definicion": foto,
                "respuestas": {"lg-fecha": "1990-01-01", "lg-tel": "111"} | (respuestas or {}),
                "created_by": self.revisor,
                **extra,
            }
        )
        caso.observaciones_carga = revisar_carga(caso).texto or None
        caso.data, _ = legacy_desde_respuestas(caso.respuestas, foto)
        caso.save(update_fields=["observaciones_carga", "data"])
        return caso

    def _url(self, caso):
        return reverse("becas:formulario_respuestas", args=[caso.pk])

    def _editar(self, caso, **datos):
        """El POST del navegador: lo que ya estaba más lo que cambia; ``None`` saca el campo."""
        guardadas = caso.respuestas
        envio = {"version": huella_definicion(guardadas), "g-hogar__filas": ""}
        for clave in ("pg-1", "pg-2", "pg-3", "pg-5"):
            if clave in guardadas:
                envio[clave] = guardadas[clave]
        filas = guardadas.get("g-hogar") or []
        envio["g-hogar__filas"] = ",".join(fila["_fila"] for fila in filas)
        envio |= {f"cp-nombre__{fila['_fila']}": fila.get("cp-nombre", "") for fila in filas}
        envio |= {clave.replace("pg_", "pg-"): valor for clave, valor in datos.items()}
        respuesta = self.client.post(self._url(caso), {k: v for k, v in envio.items() if v is not None})
        caso.refresh_from_db()
        return respuesta

    def _trazas(self, caso):
        return sorted(caso.trazas.values_list("campo", "valor_anterior", "valor_nuevo"))

    def test_completar_una_respuesta_faltante(self):
        """CA-11."""
        caso = self._caso()
        self.assertIn("Falta la respuesta obligatoria «Escuela»", caso.observaciones_carga)

        self.assertRedirects(self._editar(caso, pg_1="EES 42"), reverse("becas:formulario_detalle", args=[caso.pk]))

        self.assertEqual(caso.respuestas["pg-1"], "EES 42")
        self.assertEqual(caso.data["globales"], {"1": "EES 42"})
        self.assertIsNone(caso.observaciones_carga)
        self.assertEqual(self._trazas(caso), [("Escuela", "", "EES 42")])
        self.assertEqual(caso.trazas.get().editado_por, self.revisor)

    def test_en_lista_de_espera_se_edita(self):
        """CA-11c."""
        caso = self._caso()
        ListaEspera.objects.create(formulario=caso, segmento=self.relevamiento.convocatoria.segmento, posicion=1)
        self._editar(caso, pg_1="EES 42")
        self.assertEqual(caso.respuestas["pg-1"], "EES 42")

    def test_un_caso_resuelto_no_se_edita(self):
        """CA-12: ni por la pantalla ni por POST directo."""
        caso = self._caso({"pg-1": "EES 1"})
        for estado in (Formulario.Estado.APROBADO, Formulario.Estado.RECHAZADO, Formulario.Estado.BAJA):
            with self.subTest(estado=estado):
                Formulario.objects.filter(pk=caso.pk).update(estado=estado)
                caso.refresh_from_db()
                detalle = reverse("becas:formulario_detalle", args=[caso.pk])
                self.assertNotContains(self.client.get(detalle), "Editar respuestas")
                self.assertRedirects(self.client.get(self._url(caso)), detalle)
                self.assertRedirects(self._editar(caso, pg_1="Otra"), detalle)
                self.assertEqual(caso.respuestas["pg-1"], "EES 1")
                self.assertFalse(caso.trazas.exists())

    def test_sin_la_capacidad_no_entra(self):
        caso = self._caso()
        solo_ve = User.objects.create_user("solo-ve")
        solo_ve.groups.add(Group.objects.get(name=ROL_COORDINADOR_REGIONAL))
        self.client.force_login(solo_ve)
        self.assertNotEqual(self.client.get(self._url(caso)).status_code, 200)
        self._editar(caso, pg_1="x")
        self.assertNotIn("pg-1", caso.respuestas)

    def test_la_pantalla_muestra_lo_respondido_y_no_ofrece_lo_que_no_se_edita(self):
        caso = self._caso({"pg-1": "EES 1", "pg-5": ["Tarde"]})
        detalle = self.client.get(reverse("becas:formulario_detalle", args=[caso.pk]))
        self.assertContains(detalle, self._url(caso))

        respuesta = self.client.get(self._url(caso))

        self.assertContains(respuesta, 'value="EES 1"')
        nombres = set(respuesta.context["form"].fields)
        self.assertFalse({"lg-fecha", "lg-tel", "pg-4"} & nombres)
        self.assertFalse(any(nombre.startswith("cp-dni") for nombre in nombres))

    def test_guardar_sin_cambios_no_escribe_nada(self):
        caso = self._caso({"pg-1": "EES 1", "pg-2": "Sí", "pg-3": "20", "pg-5": ["Tarde"]})
        modificado = caso.modificado
        self._editar(caso)
        self.assertEqual(caso.modificado, modificado)
        self.assertFalse(caso.trazas.exists())

    def test_lo_que_se_oculta_se_descarta_y_queda_en_la_traza(self):
        caso = self._caso({"pg-1": "EES 1", "pg-2": "Sí", "pg-3": 20})
        self._editar(caso, pg_2="No", pg_3=None)
        self.assertNotIn("pg-3", caso.respuestas)
        self.assertIsNone(caso.observaciones_carga)
        self.assertEqual(self._trazas(caso), [("Horas por semana", "20", ""), ("¿Trabaja?", "Sí", "No")])

    def test_un_valor_que_no_cierra_se_conserva_si_no_se_corrige(self):
        caso = self._caso({"pg-1": "EES 1", "pg-2": "Sí", "pg-3": "veinte"})
        self.assertContains(self.client.get(self._url(caso)), "Llegó «veinte»")

        self._editar(caso, pg_1="EES 2", pg_3="")
        self.assertEqual(caso.respuestas["pg-3"], "veinte")
        self.assertIn("esperaba un número", caso.observaciones_carga)

        self._editar(caso, pg_3="20")
        self.assertEqual(caso.respuestas["pg-3"], 20)
        self.assertIsNone(caso.observaciones_carga)

    def test_un_valor_invalido_vuelve_con_error(self):
        caso = self._caso({"pg-1": "EES 1", "pg-2": "Sí", "pg-3": 20})
        respuesta = self._editar(caso, pg_3="muchas")
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("pg-3", respuesta.context["form"].errors)
        self.assertEqual(caso.respuestas["pg-3"], 20)

    def test_si_otra_persona_guardo_antes_no_se_pisa(self):
        caso = self._caso({"pg-1": "EES 1"})
        respuesta = self._editar(caso, version="vieja", pg_1="EES 2")
        self.assertContains(respuesta, "cambiaron mientras esta pantalla estaba abierta")
        self.assertEqual(caso.respuestas["pg-1"], "EES 1")

    def test_las_condiciones_van_a_la_fecha_en_que_respondio(self):
        """Quien respondió con 17 y ya cumplió 18 conserva lo que se le pidió por ser menor."""
        hoy = timezone.localdate()
        foto = FOTO | {
            "items": [
                FOTO["items"][0],
                grupo("g-menor", "Menores", [campo("pg-1", "Tutor", condicion=si("lg-fecha", "edad_menor", 18))]),
            ]
        }
        nacio = hoy.replace(year=hoy.year - 18, day=1)
        caso = self._caso(
            {"lg-fecha": nacio.isoformat(), "pg-1": "Marta"},
            foto=foto,
            capturado_en=timezone.now() - timezone.timedelta(days=90),
        )
        # El navegador podría no mandar un campo que escondió: tampoco así se pierde.
        self._editar(caso, pg_1=None)
        self.assertEqual(caso.respuestas["pg-1"], "Marta")

    def test_una_opcion_que_ya_no_existe_se_conserva_si_no_se_tocan_las_demas(self):
        caso = self._caso({"pg-1": "EES 1", "pg-5": ["Tarde", "Noche"]})
        self.assertContains(self.client.get(self._url(caso)), "Llegó «Tarde, Noche»")

        self._editar(caso, pg_1="EES 2", pg_5=["Tarde"])
        self.assertEqual((caso.respuestas["pg-1"], caso.respuestas["pg-5"]), ("EES 2", ["Tarde", "Noche"]))

        self._editar(caso, pg_5=["Mañana"])
        self.assertEqual(caso.respuestas["pg-5"], ["Mañana"])

    def test_una_fecha_que_el_control_no_muestra_se_conserva(self):
        foto = FOTO | {"items": [grupo("g-1", "Datos", [campo("pg-1", "Escuela"), campo("pg-2", "Ingreso", "DATE")])]}
        caso = self._caso({"pg-1": "EES 1", "pg-2": "31/12/2020"}, foto=foto)
        self._editar(caso, pg_1="EES 2", pg_2="")
        self.assertEqual(caso.respuestas["pg-2"], "31/12/2020")
        self._editar(caso, pg_2="2020-12-30")
        self.assertEqual(caso.respuestas["pg-2"], "2020-12-30")

    def test_un_grupo_de_solo_archivos_no_se_ofrece_ni_se_pierde(self):
        foto = FOTO | {
            "items": [
                grupo("g-1", "Datos", [campo("pg-1", "Escuela")]),
                grupo("g-docs", "Documentos", [campo("cp-doc", "Documento", "ARCHIVO")], repetible={}),
            ]
        }
        filas = [{"_fila": F1, "cp-doc": "a.jpg"}, {"_fila": F2, "cp-doc": "b.jpg"}]
        caso = self._caso({"pg-1": "EES 1", "g-docs": filas}, foto=foto)
        AdjuntoFormulario.objects.create(formulario=caso, clave="cp-doc", fila=F1, archivo=ContentFile(b"x", "a.jpg"))
        self.assertNotContains(self.client.get(self._url(caso)), "g-docs__filas")

        self._editar(caso, pg_1="EES 2")

        self.assertEqual((caso.respuestas["pg-1"], caso.respuestas["g-docs"]), ("EES 2", filas))
        self.assertEqual(self._trazas(caso), [("Escuela", "EES 1", "EES 2")])

    def test_una_fila_que_solo_tiene_un_archivo_no_cuenta_como_quitada(self):
        for fila in ({"_fila": F1}, {"_fila": F1, "cp-dni": "dni.jpg"}, {"_fila": F1, "cp-nombre": ""}):
            with self.subTest(fila=fila):
                caso = self._caso({"pg-1": "EES 1", "g-hogar": [fila]})
                AdjuntoFormulario.objects.create(
                    formulario=caso, clave="cp-dni", fila=F1, archivo=ContentFile(b"x", "d.jpg")
                )
                self._editar(caso, pg_1="EES 2")
                self.assertEqual(caso.respuestas["pg-1"], "EES 2")
                self.assertEqual([f["_fila"] for f in caso.respuestas["g-hogar"]], [F1])
                caso.delete()
                Ciudadano.objects.all().delete()

    def test_ocultar_un_grupo_con_archivos_dice_por_que_no_se_guarda(self):
        hogar = FOTO["items"][2] | {"condicion": si("pg-2", "es", "Sí")}
        foto = FOTO | {"items": [*FOTO["items"][:2], hogar]}
        caso = self._caso({"pg-1": "E", "pg-2": "Sí", "g-hogar": [{"_fila": F1, "cp-nombre": "Eva"}]}, foto=foto)
        AdjuntoFormulario.objects.create(formulario=caso, clave="cp-dni", fila=F1, archivo=ContentFile(b"x", "d.jpg"))
        respuesta = self._editar(caso, pg_2="No")
        self.assertContains(respuesta, "se oculta «Hogar», que tiene archivos adjuntos")
        self.assertEqual(caso.respuestas["pg-2"], "Sí")

    def test_editar_otra_respuesta_no_cambia_la_fecha_de_la_firma(self):
        foto = FOTO | {"items": [grupo("g-1", "Datos", [campo("pg-1", "Escuela"), campo("cp-fi", "Firma", "FIRMA")])]}
        firmantes = (
            {"nombre": "Ana Gómez", "dni": "30111222", "firmado": "2026-12-01T15:20:00-03:00"},
            {"nombre": "Ana Gómez", "dni": "1", "firmado": "2026-12-01T15:20:00-03:00"},  # con observación
        )
        for firmante in firmantes:
            with self.subTest(firmante=firmante):
                caso = self._caso({"pg-1": "E"}, foto=foto)
                caso.respuestas["cp-fi"] = firmante
                caso.save(update_fields=["respuestas"])
                self._editar(caso)
                self.assertEqual((self._trazas(caso), caso.respuestas["cp-fi"]), ([], firmante))
                self._editar(caso, pg_1="E2")
                self.assertEqual(self._trazas(caso), [("Escuela", "E", "E2")])
                self.assertEqual(caso.respuestas["cp-fi"], firmante)
                caso.delete()
                Ciudadano.objects.all().delete()

    def test_una_lista_en_una_pregunta_de_una_sola_respuesta_se_conserva(self):
        # «Sí» y «No» están entre las opciones: el selector marcaría una de las dos y la mandaría.
        for tipo, guardada in (
            ("STRING", ["a", "b"]),
            ("STRING", {"x": 1}),
            ("SELECTOR", ["Sí", "No"]),
            ("SELECTOR", ["Sí"]),
            ("DATE", ["2020-01-01"]),
            ("DATE", 20200101),
        ):
            with self.subTest(tipo=tipo, guardada=guardada):
                extra = {"opciones": ["Sí", "No"]} if tipo == "SELECTOR" else {}
                otra = campo("pg-8", "Otra", tipo, **extra)
                foto = FOTO | {"items": [grupo("g-1", "Datos", [campo("pg-1", "Escuela"), otra])]}
                caso = self._caso({"pg-1": "E"}, foto=foto)
                caso.respuestas["pg-8"] = guardada
                caso.save(update_fields=["respuestas"])
                form = self.client.get(self._url(caso)).context["form"]
                if isinstance(guardada, (list, dict)):
                    self.assertFalse(form["pg-8"].value())
                self.assertIn("no es una respuesta válida", form.fields["pg-8"].help_text)
                self._editar(caso, pg_1="E2", pg_8="")
                self.assertEqual((caso.respuestas["pg-8"], self._trazas(caso)), (guardada, [("Escuela", "E", "E2")]))
                caso.delete()
                Ciudadano.objects.all().delete()

    def test_ocultar_una_firma_deja_en_la_traza_quien_firmo(self):
        firma = campo("cp-fi", "Firma", "FIRMA", condicion=si("pg-2", "es", "Sí"))
        trabaja = campo("pg-2", "¿Trabaja?", "SELECTOR", opciones=["Sí", "No"])
        foto = FOTO | {"items": [grupo("g-1", "Datos", [trabaja, firma])]}
        firmante = {"nombre": "Ana Gómez", "dni": "30111222", "firmado": "2026-12-01T15:20:00-03:00"}
        caso = self._caso({"pg-2": "Sí"}, foto=foto)
        caso.respuestas["cp-fi"] = firmante
        caso.save(update_fields=["respuestas"])
        self._editar(caso, pg_2="No")
        self.assertIn(("Firma", "Ana Gómez · DNI 30111222 · 01/12/2026 15:20", ""), self._trazas(caso))

    def test_editar_no_borra_ni_agrega_observaciones_que_no_salen_de_las_respuestas(self):
        sexo = "El sexo de la persona llegó como «Z» y no es un valor conocido: quedó sin cargar."
        descarte = "Se descartó la respuesta a «Horas por semana»: no correspondía pedirla."
        Segmento.objects.update(requiere_gps=True)
        caso = self._caso({"pg-1": "EES 1"})
        Formulario.objects.filter(pk=caso.pk).update(observaciones_carga=f"{sexo}\n{descarte}")
        caso.refresh_from_db()

        self._editar(caso, pg_1="EES 2")
        self.assertEqual(set(caso.observaciones_carga.splitlines()), {sexo, descarte})
        self._corregir_contacto(caso, celular="222")
        self.assertEqual(set(caso.observaciones_carga.splitlines()), {sexo, descarte})

        Ciudadano.objects.filter(pk=caso.ciudadano_id).update(genero="F")
        self._editar(caso, pg_1="EES 3")
        self.assertEqual(caso.observaciones_carga, descarte)

    def test_lo_que_depende_de_una_respuesta_que_no_se_puede_mostrar_se_conserva(self):
        """El navegador la ve vacía, esconde lo que depende de ella y no lo manda."""
        completa = si("pg-2", "completo", "")
        trabaja = campo("pg-2", "¿Trabaja?", "SELECTOR", opciones=["Sí", "No"])
        turnos = campo("pg-5", "Turnos", "SELECTOR_MULTIPLE", opciones=["Mañana", "Tarde"], condicion=completa)
        hogar = FOTO["items"][2] | {"condicion": completa}
        foto = FOTO | {"items": [grupo("g-1", "Datos", [campo("pg-1", "Escuela"), trabaja, turnos]), hogar]}
        filas = [{"_fila": F1, "cp-nombre": "Eva"}]
        caso = self._caso({"pg-1": "E", "pg-2": "Quizás", "pg-5": ["Tarde"], "g-hogar": filas}, foto=foto)
        self.assertEqual(caso.respuestas["g-hogar"], filas)

        self._editar(caso, **{"pg-1": "E2", "pg-2": "", "pg-5": None, "g-hogar__filas": None})

        self.assertEqual(self._trazas(caso), [("Escuela", "E", "E2")])
        self.assertEqual(
            [caso.respuestas.get(clave) for clave in ("pg-2", "pg-5", "g-hogar")], ["Quizás", ["Tarde"], filas]
        )

    def test_lo_que_depende_de_un_grupo_que_no_se_ofrece_se_conserva(self):
        docs = grupo("g-docs", "Documentos", [campo("cp-doc", "Documento", "ARCHIVO")], repetible={})
        con_docs = si("g-docs", "ge", 1)
        turnos = campo("pg-5", "Turnos", "SELECTOR_MULTIPLE", opciones=["Mañana", "Tarde"], condicion=con_docs)
        datos = grupo("g-1", "Datos", [campo("pg-1", "Escuela"), turnos])
        foto = FOTO | {"items": [docs, datos, FOTO["items"][2] | {"condicion": con_docs}]}
        guardadas = {
            "pg-1": "E",
            "pg-5": ["Tarde"],
            "g-docs": [{"_fila": F1, "cp-doc": "a.jpg"}],
            "g-hogar": [{"_fila": F2, "cp-nombre": "Eva"}],
        }
        caso = self._caso(guardadas, foto=foto)

        self._editar(caso, **{"pg-1": "E2", "pg-5": None, "g-hogar__filas": None})

        self.assertEqual(self._trazas(caso), [("Escuela", "E", "E2")])

    def test_lo_que_depende_de_que_un_grupo_no_tenga_filas_se_conserva(self):
        motivo = campo("pg-6", "Motivo", condicion=si("g-hogar", "eq", 0))
        datos = grupo("g-1", "Datos", [campo("pg-1", "Escuela"), motivo])
        caso = self._caso({"pg-1": "E", "pg-6": "Vive solo"}, foto=FOTO | {"items": [FOTO["items"][2], datos]})
        self.assertContains(self.client.get(self._url(caso)), 'name="g-hogar__filas" value=""')
        self._editar(caso, **{"pg-1": "E2", "pg-6": "Vive solo", "g-hogar__filas": ""})
        self.assertEqual(self._trazas(caso), [("Escuela", "E", "E2")])

    def test_un_selector_multiple_en_otro_orden_no_cuenta_como_cambio(self):
        caso = self._caso({"pg-1": "E", "pg-5": ["Tarde", "Mañana"]})
        self._editar(caso, pg_1="E2", pg_5=["Mañana", "Tarde"])
        self.assertEqual(self._trazas(caso), [("Escuela", "E", "E2")])

    def test_un_numero_mal_cargado_se_puede_corregir_y_vaciar(self):
        for guardada, enviado, queda in (("veinte", "0", 0), ("20.5", "", None), ("20.5", "21", 21), ("05", "", None)):
            with self.subTest(guardada=guardada, enviado=enviado):
                caso = self._caso({"pg-1": "E", "pg-2": "Sí", "pg-3": guardada})
                self._editar(caso, pg_3=enviado)
                self.assertEqual(caso.respuestas.get("pg-3"), queda)
                caso.delete()
                Ciudadano.objects.all().delete()

    def test_corregir_algo_que_depende_de_un_numero_mal_cargado(self):
        horas = campo("pg-3", "Horas", "INT")
        turnos = campo(
            "pg-5", "Turnos", "SELECTOR_MULTIPLE", opciones=["Mañana", "Tarde"], condicion=si("pg-3", "ge", 18)
        )
        foto = FOTO | {"items": [grupo("g-1", "Datos", [horas, turnos])]}
        caso = self._caso({"pg-3": "20.5", "pg-5": ["Tarde"]}, foto=foto)
        self._editar(caso, pg_5=["Mañana"])
        self.assertEqual((caso.respuestas["pg-3"], caso.respuestas["pg-5"]), ("20.5", ["Mañana"]))

    def test_despues_de_un_rechazo_lo_escondido_sigue_estando(self):
        hogar = FOTO["items"][2] | {"condicion": si("pg-2", "es", "Sí")}
        optativas = campo(
            "pg-7", "Días", "SELECTOR_MULTIPLE", opciones=["Lunes", "Martes"], condicion=si("pg-2", "es", "Sí")
        )
        foto = FOTO | {"items": [*FOTO["items"][:2], grupo("g-2", "Más", [optativas]), hogar]}
        fila = {"_fila": F1, "cp-nombre": "Eva"}
        guardadas = {"pg-1": "E", "pg-2": "Sí", "pg-3": 20, "pg-7": ["Martes"], "g-hogar": [fila]}
        caso = self._caso(guardadas, foto=foto)
        AdjuntoFormulario.objects.create(formulario=caso, clave="cp-dni", fila=F1, archivo=ContentFile(b"x", "d.jpg"))
        escondidos = {"pg-3": None, "g-hogar__filas": None, f"cp-nombre__{F1}": None}
        respuesta = self._editar(caso, pg_2="No", **escondidos)
        form = respuesta.context["form"]
        self.assertEqual((form["pg-3"].value(), form[f"cp-nombre__{F1}"].value()), ("20", "Eva"))
        self.assertEqual(form["pg-7"].value(), ["Martes"])

    def test_un_numero_que_el_control_no_devuelve_igual_se_conserva(self):
        for guardada, reenvio in ((" 20 ", ""), ("20.5", "20.5"), ([20], ""), (["20"], "")):
            with self.subTest(guardada=guardada):
                caso = self._caso({"pg-1": "E", "pg-2": "Sí", "pg-3": guardada})
                self._editar(caso, pg_1="E2", pg_3=reenvio)
                self.assertEqual((caso.respuestas["pg-1"], caso.respuestas["pg-3"]), ("E2", guardada))
                caso.delete()
                Ciudadano.objects.all().delete()

    def test_filas_con_el_mismo_identificador_quedan_como_llegaron(self):
        filas = [{"_fila": F1, "cp-nombre": "A", "cp-dni": "a.jpg"}, {"_fila": F1, "cp-nombre": "B", "cp-dni": "b.jpg"}]
        caso = self._caso({"pg-1": "E"})
        Formulario.objects.filter(pk=caso.pk).update(respuestas=caso.respuestas | {"g-hogar": filas})
        caso.refresh_from_db()
        self._editar(caso, pg_1="E2")
        self.assertEqual((caso.respuestas["pg-1"], caso.respuestas["g-hogar"]), ("E2", filas))

    def test_filas_con_traza_por_celda_y_su_archivo_intacto(self):
        filas = [{"_fila": F1, "cp-nombre": "Luis", "cp-dni": "dni.jpg"}, {"_fila": F2, "cp-nombre": "Eva"}]
        caso = self._caso({"pg-1": "EES 1", "g-hogar": filas})
        AdjuntoFormulario.objects.create(formulario=caso, clave="cp-dni", fila=F1, archivo=ContentFile(b"x", "d.jpg"))

        self._editar(caso, **{f"cp-nombre__{F1}": "Luisa", "g-hogar__filas": F1})

        self.assertEqual(caso.respuestas["g-hogar"], [{"_fila": F1, "cp-nombre": "Luisa", "cp-dni": "dni.jpg"}])
        self.assertEqual(
            self._trazas(caso), [("Nombre (Integrante 1)", "Luis", "Luisa"), ("Nombre (Integrante 2)", "Eva", "")]
        )
        respuesta = self._editar(caso, **{"g-hogar__filas": ""})
        self.assertContains(respuesta, "tiene un archivo adjunto y no se puede quitar")
        self.assertEqual(len(caso.respuestas["g-hogar"]), 1)

    def test_filas_mal_armadas_se_conservan_sin_ofrecerlas(self):
        filas = [{"cp-nombre": "Luis"}, {"cp-nombre": "Eva"}]
        caso = self._caso({"pg-1": "EES 1"})
        caso.respuestas["g-hogar"] = filas
        caso.save(update_fields=["respuestas"])
        self.assertNotContains(self.client.get(self._url(caso)), "g-hogar__filas")
        self.client.post(self._url(caso), {"version": huella_definicion(caso.respuestas), "pg-1": "EES 2"})
        caso.refresh_from_db()
        self.assertEqual((caso.respuestas["pg-1"], caso.respuestas["g-hogar"]), ("EES 2", filas))

    def test_un_grupo_que_no_es_una_lista_de_filas_no_rompe_la_pantalla(self):
        for guardado in ("texto", ["a"], {"x": 1}, 7):
            with self.subTest(guardado=guardado):
                caso = self._caso({"pg-1": "E"})
                caso.respuestas["g-hogar"] = guardado
                caso.save(update_fields=["respuestas"])
                self.assertEqual(self.client.get(self._url(caso)).status_code, 200)
                envio = {"version": huella_definicion(caso.respuestas), "pg-1": "E2", "g-hogar__filas": ""}
                self.assertEqual(self.client.post(self._url(caso), envio).status_code, 302)
                caso.refresh_from_db()
                self.assertEqual(caso.respuestas["pg-1"], "E2")
                caso.delete()
                Ciudadano.objects.all().delete()

    def test_provincia_y_localidad_salen_del_catalogo(self):
        chaco = Provincia.objects.create(nombre="Chaco")
        municipio = Municipio.objects.create(nombre="San Fernando", provincia=chaco)
        Localidad.objects.create(nombre="Resistencia", municipio=municipio)
        foto = FOTO | {
            "items": [
                FOTO["items"][0],
                grupo(
                    "g-1",
                    "Domicilio",
                    [
                        campo("pg-1", "Provincia", "SELECTOR", fuente_opciones="provincia"),
                        campo("pg-2", "Localidad", "SELECTOR", fuente_opciones="localidad", depende_de="pg-1"),
                    ],
                ),
            ]
        }
        caso = self._caso({"pg-1": "Chaco", "pg-2": "resistencia"}, foto=foto)
        self.assertContains(self.client.get(self._url(caso)), "catalogos-geo")
        self._editar(caso, pg_2="Resistencia")
        self.assertEqual(caso.respuestas["pg-2"], "Resistencia")
        self.assertIsNone(caso.observaciones_carga)

        # Una provincia que llegó como lista no rompe la pantalla.
        Formulario.objects.filter(pk=caso.pk).update(respuestas=caso.respuestas | {"pg-1": ["Chaco"]})
        self.assertEqual(self.client.get(self._url(caso)).status_code, 200)
        Formulario.objects.filter(pk=caso.pk).update(respuestas=caso.respuestas)

        # Una localidad de otra provincia: el navegador no la ofrece y manda el control vacío.
        formosa = Provincia.objects.create(nombre="Formosa")
        Localidad.objects.create(
            nombre="Clorinda", municipio=Municipio.objects.create(nombre="Pilcomayo", provincia=formosa)
        )
        cache.clear()
        caso.respuestas["pg-2"] = "Clorinda"
        caso.save(update_fields=["respuestas"])
        self.assertContains(self.client.get(self._url(caso)), "Llegó «Clorinda»")
        self._editar(caso, pg_2="")
        self.assertEqual(caso.respuestas["pg-2"], "Clorinda")
        self._editar(caso, pg_1="Formosa", pg_2="")
        self.assertNotIn("pg-2", caso.respuestas)

        # Con la provincia escondida se ofrecen todas: la localidad se muestra bien y se puede vaciar.
        foto["items"][1]["items"][0]["condicion"] = si("lg-tel", "es", "nunca")
        caso.definicion, caso.respuestas = foto, {"lg-tel": "111", "pg-2": "Clorinda"}
        caso.save(update_fields=["definicion", "respuestas"])
        self.assertNotContains(self.client.get(self._url(caso)), "Llegó «")
        self._editar(caso, pg_2="")
        self.assertNotIn("pg-2", caso.respuestas)

    # --- Contacto y apoderado -------------------------------------------------
    def _corregir_contacto(self, caso, **datos):
        envio = {"celular": caso.celular, "email_contacto": caso.email_contacto} | datos
        self.client.post(reverse("becas:formulario_detalle", args=[caso.pk]), envio)
        caso.refresh_from_db()

    def test_corregir_el_celular_cambia_la_ficha(self):
        """CA-11b."""
        caso = self._caso({"pg-1": "EES 1"})
        self._corregir_contacto(caso, celular="3624555666")
        self.assertEqual(caso.ciudadano.telefono, "3624555666")
        self.assertEqual(self._trazas(caso), [("Celular", "111", "3624555666")])

    def test_completar_el_celular_saca_la_observacion(self):
        caso = self._caso({"pg-1": "EES 1", "lg-tel": ""}, celular="")
        self.assertIn("«Celular»", caso.observaciones_carga)
        self._corregir_contacto(caso, celular="222")
        self.assertIsNone(caso.observaciones_carga)

    def test_la_ficha_no_cambia_desde_un_caso_resuelto_ni_del_link_sin_aprobar(self):
        caso = self._caso({"pg-1": "EES 1"}, estado=Formulario.Estado.APROBADO)
        self._corregir_contacto(caso, celular="222")
        self.assertEqual((caso.celular, caso.ciudadano.telefono), ("222", "111"))

        Relevamiento.objects.filter(pk=self.relevamiento.pk).update(tipo=Relevamiento.Tipo.PUBLICO, territorial=None)
        Formulario.objects.filter(pk=caso.pk).update(estado=Formulario.Estado.ENVIADO, created_by=None)
        self._corregir_contacto(caso, celular="333")
        self.assertEqual((caso.celular, caso.ciudadano.telefono), ("333", "111"))

    def test_corregir_al_apoderado_cambia_su_ficha_salvo_identidad_validada(self):
        tutor = Ciudadano.objects.create(dni="20111222", nombre="Jose", apellido="Gómez", genero="M")
        datos = {
            "apoderado_nombre": "Jose",
            "apoderado_apellido": "Gómez",
            "apoderado_dni": tutor.dni,
            "apoderado_genero": "M",
            "apoderado_fecha_nacimiento": date(1970, 1, 1),
        }
        caso = self._caso({"pg-1": "EES 1"}, apoderado_ciudadano=tutor, **datos)
        self._corregir_contacto(caso, **datos | {"apoderado_nombre": "José"})
        tutor.refresh_from_db()
        self.assertEqual(tutor.nombre, "José")

        Formulario.objects.create(relevamiento=self.relevamiento, ciudadano=tutor, validado_renaper=True)
        self._corregir_contacto(caso, **datos | {"apoderado_nombre": "Pepe"})
        tutor.refresh_from_db()
        self.assertEqual((caso.apoderado_nombre, tutor.nombre), ("Pepe", "José"))
