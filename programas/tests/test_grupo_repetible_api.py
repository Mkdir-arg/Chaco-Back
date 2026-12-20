"""Grupo repetible en la API de la app de campo (#1496, épica #1491, análisis #1492).

El alta de Becas con filas en ``respuestas``, el archivo de una celda (``fila``), lo que se
rechaza (forma imposible) y lo que se observa (G1-05: un 400 corta la cola offline), y el
relevamiento edilicio de Dispositivos.
"""

from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse

from programas.models import AdjuntoFormulario, Formulario, ItemDiseno, PreguntaGlobal, Relevamiento, TipoCampo
from programas.services.campo import ADJUNTO_SIN_FILA, PREFIJO_ADJUNTO_OBSERVADO
from programas.services.diseno import obtener_o_crear_diseno
from programas.services.validacion_relevamiento import avisos_de_archivos_obligatorios, clave_de_adjunto
from programas.tests.test_app_de_campo import _CampoBase
from programas.tests.test_grupo_repetible import FILA_A, FILA_B, _campo


class _ConLoop(_CampoBase):
    """Un diseño con el loop «Integrantes»: nombre (propio) y la foto del DNI (pregunta del catálogo)."""

    def setUp(self):
        super().setUp()
        self.dni = PreguntaGlobal.objects.create(texto="Foto del DNI del integrante", tipo=TipoCampo.ARCHIVO, orden=950)
        diseno, _ = obtener_o_crear_diseno(self.rel.convocatoria)
        # El apoderado no es lo que se prueba acá: el grupo se pide solo en el link.
        ItemDiseno.objects.filter(diseno=diseno, clave="g-apoderado").update(canal="link")
        self.rel.estado = Relevamiento.Estado.EN_CURSO
        self.rel.save(update_fields=["estado", "modificado"])
        self.loop = ItemDiseno.objects.create(
            diseno=diseno,
            tipo=ItemDiseno.Tipo.GRUPO,
            clave="g-integrantes",
            etiqueta="Integrantes",
            orden=950,
            repeticion={"etiqueta_fila": "Integrante", "texto_boton": ""},
        )
        ItemDiseno.objects.filter(diseno=diseno, pregunta=self.dni).update(padre=self.loop)
        ItemDiseno.objects.create(
            diseno=diseno,
            tipo=ItemDiseno.Tipo.CAMPO,
            clave="cp-nombre",
            padre=self.loop,
            orden=0,
            propio={"texto": "Nombre", "tipo": TipoCampo.STRING, "obligatorio": True},
        )

    def _alta(self, filas):
        resp = self.client.post(self.url, self._payload(respuestas={"g-integrantes": filas}), format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        return Formulario.objects.get(pk=resp.data["id"])

    def _subir(self, formulario, **datos):
        url = reverse("becas_api:formulario-adjuntos", args=[formulario.pk])
        return self.client.post(url, {"archivo": SimpleUploadedFile("dni.jpg", b"datos"), **datos}, format="multipart")


class AltaConFilasTests(_ConLoop):
    def test_las_filas_se_guardan_y_lo_que_falta_se_observa(self):
        formulario = self._alta([{"_fila": FILA_A, "cp-nombre": "Ana"}, {"_fila": FILA_B}])
        self.assertEqual(
            formulario.respuestas["g-integrantes"], [{"_fila": FILA_A, "cp-nombre": "Ana"}, {"_fila": FILA_B}]
        )
        self.assertIn("Falta la respuesta obligatoria «Nombre (Integrante 2)».", formulario.observaciones_carga)
        self.assertNotIn("g-integrantes", (formulario.data or {}).get("globales", {}))

    def test_mas_filas_que_el_tope_entran_observadas(self):
        filas = [{"_fila": str(uuid4()), "cp-nombre": "X"} for _ in range(55)]
        formulario = self._alta(filas)
        self.assertEqual(len(formulario.respuestas["g-integrantes"]), 55)
        self.assertIn("el máximo es 50", formulario.observaciones_carga)


class ArchivoDeUnaFilaTests(_ConLoop):
    def test_el_archivo_de_una_celda_queda_atado_a_su_fila(self):
        formulario = self._alta([{"_fila": FILA_A, "cp-nombre": "Ana"}, {"_fila": FILA_B, "cp-nombre": "Luis"}])
        resp = self._subir(formulario, clave=f"pg-{self.dni.pk}", fila=FILA_B)
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.json()["fila"], FILA_B)
        adjunto = AdjuntoFormulario.objects.get(formulario=formulario)
        self.assertEqual((adjunto.pregunta_global_id, adjunto.fila), (self.dni.pk, FILA_B))
        formulario.refresh_from_db()
        self.assertNotIn(PREFIJO_ADJUNTO_OBSERVADO, formulario.observaciones_carga or "")

        # El reintento de la cola reemplaza el de esa fila; otra fila es otro adjunto.
        self._subir(formulario, clave=f"pg-{self.dni.pk}", fila=FILA_B)
        self._subir(formulario, clave=f"pg-{self.dni.pk}", fila=FILA_A)
        self.assertEqual(
            sorted(AdjuntoFormulario.objects.filter(formulario=formulario).values_list("fila", flat=True)),
            sorted([FILA_A, FILA_B]),
        )

    def test_una_fila_que_el_caso_no_tiene_entra_observada(self):
        formulario = self._alta([{"_fila": FILA_A, "cp-nombre": "Ana"}])
        resp = self._subir(formulario, clave=f"pg-{self.dni.pk}", fila=FILA_B)
        self.assertEqual(resp.status_code, 201, resp.data)
        formulario.refresh_from_db()
        self.assertIn(ADJUNTO_SIN_FILA.format(campo=self.dni.texto), formulario.observaciones_carga)

    def test_la_forma_imposible_se_rechaza(self):
        formulario = self._alta([{"_fila": FILA_A, "cp-nombre": "Ana"}])
        por_pk = self._subir(formulario, pregunta_global=self.dni.pk, fila=FILA_A)
        self.assertEqual(por_pk.status_code, 400, "una celda se sube con su clave")
        sin_fila = self._subir(formulario, clave=f"pg-{self.dni.pk}")
        self.assertEqual(sin_fila.status_code, 400, "el campo del loop sin fila no tiene dónde colgarse")
        mal = self._subir(formulario, clave=f"pg-{self.dni.pk}", fila="no-es-uuid")
        self.assertEqual(mal.status_code, 400)

    def test_el_adjunto_de_una_fila_no_pasa_por_el_del_campo_suelto(self):
        from programas.services.respuestas import _adjuntos_del_caso

        formulario = self._alta([{"_fila": FILA_A, "cp-nombre": "Ana"}])
        self._subir(formulario, clave=f"pg-{self.dni.pk}", fila=FILA_A)
        self.assertEqual(_adjuntos_del_caso(formulario)[0], {})


class AvisosDelRelevamientoTests(SimpleTestCase):
    def test_un_archivo_de_la_fila_1_no_tapa_el_que_falta_en_la_fila_2(self):
        foto = {
            "items": [
                {
                    "tipo_item": "grupo",
                    "clave": "g-hogar",
                    "titulo": "Integrantes",
                    "repetible": {"etiqueta_fila": "Integrante"},
                    "items": [
                        _campo("cp-nombre", "Nombre"),
                        _campo("cp-dni", "DNI", tipo="ARCHIVO", obligatorio=True),
                    ],
                }
            ]
        }
        respuestas = {"g-hogar": [{"_fila": FILA_A, "cp-nombre": "Ana"}, {"_fila": FILA_B, "cp-nombre": "Luis"}]}
        avisos = avisos_de_archivos_obligatorios(foto, respuestas, adjuntadas={clave_de_adjunto("cp-dni", FILA_A)})
        self.assertEqual(avisos, ["Falta adjuntar «DNI (Integrante 2)», que es obligatorio."])
