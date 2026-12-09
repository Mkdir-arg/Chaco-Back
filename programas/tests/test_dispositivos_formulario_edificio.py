"""Formulario «Crear edificio» del tipo de la institución (Cambio 625, PR 1): modelo, guardado y regla del *."""

from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from core.views.media import _archivo_de_formulario_dispositivo
from programas.forms_dispositivos import formulario_edificio_para
from programas.models import (
    AdjuntoRespuestaAlta,
    AdjuntoRespuestaAltaEdificio,
    Edificio,
    MomentoFormulario,
    RespuestasAltaDispositivo,
    RespuestasAltaEdificio,
    TipoDispositivo,
)
from programas.services import constructor
from programas.services.edificios import crear_edificio, desvincular_edificio, editar_edificio, vincular_edificio
from programas.services.formularios_tipo import (
    SE_COMPLETA_EN,
    crear_formulario,
    momentos_libres,
    puede_eliminar_formulario,
)
from programas.tests.test_dispositivos_formulario_alta import _Base

PDF = b"%PDF-1.4\n%prueba\n"


def _pdfs_en_media():
    return sorted(str(p) for p in Path(settings.MEDIA_ROOT).rglob("*.pdf"))


class MomentoTests(_Base):
    def test_el_tipo_puede_configurar_crear_edificio(self):
        self.assertIn("crear_edificio", dict(momentos_libres(["crear_dispositivo"])))
        self.assertEqual(SE_COMPLETA_EN[MomentoFormulario.CREAR_EDIFICIO], "Alta y edición de edificio")
        diseno = crear_formulario(self.tipo, MomentoFormulario.CREAR_EDIFICIO, self.admin)
        self.assertEqual(diseno.momento, "crear_edificio")
        self.assertFalse(RespuestasAltaEdificio.objects.exists())


class _BaseEdificio(_Base):
    """El tipo Albergue pide «Crear edificio»: superficie (número, obligatorio), ¿tiene rampa?
    (Sí/No, obligatorio), plano de evacuación (archivo, obligatorio solo si hay rampa)."""

    def setUp(self):
        super().setUp()
        self.diseno_ed = crear_formulario(self.tipo, MomentoFormulario.CREAR_EDIFICIO, self.admin)
        grupo = self._grupo(self.diseno_ed, "Inmueble")
        self.superficie = self._campo(self.diseno_ed, grupo, "Superficie cubierta", "INT", obligatorio=True)
        self.rampa = self._campo(
            self.diseno_ed, grupo, "¿Tiene rampa?", "SELECTOR", obligatorio=True, opciones=["Sí", "No"]
        )
        self.plano = self._campo(self.diseno_ed, grupo, "Plano de evacuación", "ARCHIVO", obligatorio=True)
        self._mutar(
            self.diseno_ed,
            lambda: constructor.poner_condicion(
                self.plano, {"modo": "todas", "reglas": [{"fuente": self.rampa.clave, "op": "es", "valor": "Sí"}]}
            ),
        )
        self.a = self.parador

    def _form(self, dispositivo, edificio=None, respuestas=None, archivos=None):
        data = {f"formulario-{item.clave}": valor for item, valor in (respuestas or {}).items()}
        data["formulario_tipo_diseno"] = str(self.diseno_ed.pk)
        files = {f"formulario-{item.clave}": archivo for item, archivo in (archivos or {}).items()}
        return formulario_edificio_para(dispositivo, edificio, data=data, files=files)

    def _crear(self, codigo="ED-NUEVO", **kwargs):
        return crear_edificio(
            dispositivo=self.a, usuario=self.admin, codigo=codigo, nombre=f"Edificio {codigo}", **kwargs
        )

    def _codigo(self, error):
        return error.error_dict["__all__"][0].code


class GuardadoTests(_BaseEdificio):
    def test_sin_formulario_en_el_tipo_el_alta_sigue_como_antes(self):
        self.diseno_ed.delete()  # sin respuestas todavía: se puede borrar
        edificio = self._crear()
        self.assertFalse(RespuestasAltaEdificio.objects.filter(edificio=edificio).exists())

    def test_si_el_tipo_lo_pide_y_no_viene_no_se_crea(self):
        with self.assertRaises(ValidationError) as cm:
            self._crear()
        self.assertEqual(self._codigo(cm.exception), "formulario_edificio_falta")
        self.assertFalse(Edificio.objects.filter(codigo="ED-NUEVO").exists())

    def test_obligatorio_vacio_no_crea_ni_deja_el_archivo(self):
        """Mutación: sin el chequeo de `faltantes()` en el servicio, el edificio se crea."""
        antes = _pdfs_en_media()
        pdf = SimpleUploadedFile("plano.pdf", PDF, content_type="application/pdf")
        form = self._form(self.a, respuestas={self.rampa: "Sí"}, archivos={self.plano: pdf})  # falta superficie
        with self.assertRaises(ValidationError) as cm:
            self._crear(formulario=form)
        self.assertEqual(self._codigo(cm.exception), "formulario_edificio_incompleto")
        self.assertFalse(Edificio.objects.filter(codigo="ED-NUEVO").exists())
        self.assertFalse(AdjuntoRespuestaAltaEdificio.objects.exists())
        self.assertEqual(_pdfs_en_media(), antes)

    def test_obligatorio_oculto_por_condicion_no_frena(self):
        form = self._form(self.a, respuestas={self.superficie: "120", self.rampa: "No"})
        edificio = self._crear(formulario=form)
        fila = RespuestasAltaEdificio.objects.get(edificio=edificio, dispositivo=self.a)
        self.assertEqual(fila.respuestas[self.superficie.clave], 120)
        self.assertEqual(fila.version, self.diseno_ed.version)

    def test_un_formulario_con_respuestas_no_se_borra(self):
        self._crear(formulario=self._form(self.a, respuestas={self.superficie: "80", self.rampa: "No"}))
        self.assertFalse(puede_eliminar_formulario(self.diseno_ed))


class PorInstitucionTests(_BaseEdificio):
    def setUp(self):
        super().setUp()
        self.hogar = TipoDispositivo.objects.create(codigo="HOGAR", nombre="Hogar")
        self.diseno_hogar = crear_formulario(self.hogar, MomentoFormulario.CREAR_EDIFICIO, self.admin)
        self.talleres = self._campo(
            self.diseno_hogar, self._grupo(self.diseno_hogar, "Talleres"), "Aulas", "INT", obligatorio=True
        )
        self.b = self.geriatrico
        self.b.tipo = self.hogar
        self.b.save(update_fields=["tipo"])
        self.edificio = self._crear(
            formulario=self._form(self.a, respuestas={self.superficie: "100", self.rampa: "No"})
        )

    def _form_b(self, edificio=None, aulas=None):
        data = {"formulario_tipo_diseno": str(self.diseno_hogar.pk)}
        if aulas is not None:
            data[f"formulario-{self.talleres.clave}"] = aulas
        return formulario_edificio_para(self.b, edificio, data=data, files={})

    def test_vincular_exige_el_formulario_del_tipo_de_quien_se_suma(self):
        with self.assertRaises(ValidationError):
            vincular_edificio(edificio=self.edificio, dispositivo=self.b, usuario=self.admin)
        self.assertFalse(self.edificio.dispositivos.filter(pk=self.b.pk).exists())

    def test_lo_de_b_no_toca_lo_de_a(self):
        antes = RespuestasAltaEdificio.objects.get(edificio=self.edificio, dispositivo=self.a).respuestas
        vincular_edificio(
            edificio=self.edificio, dispositivo=self.b, usuario=self.admin, formulario=self._form_b(aulas="3")
        )
        self.assertEqual(
            RespuestasAltaEdificio.objects.get(edificio=self.edificio, dispositivo=self.a).respuestas, antes
        )
        fila_b = RespuestasAltaEdificio.objects.get(edificio=self.edificio, dispositivo=self.b)
        self.assertEqual(fila_b.diseno, self.diseno_hogar)
        self.assertEqual(fila_b.respuestas, {self.talleres.clave: 3})

    def test_desvincular_conserva_y_volver_a_vincular_precarga(self):
        vincular_edificio(
            edificio=self.edificio, dispositivo=self.b, usuario=self.admin, formulario=self._form_b(aulas="3")
        )
        desvincular_edificio(edificio=self.edificio, dispositivo=self.b, usuario=self.admin)
        self.assertTrue(RespuestasAltaEdificio.objects.filter(edificio=self.edificio, dispositivo=self.b).exists())
        precargado = formulario_edificio_para(self.b, self.edificio)
        self.assertEqual(precargado.initial[self.talleres.clave], 3)

    def test_editar_un_edificio_viejo_exige_el_formulario(self):
        """Mutación: sin `_guardar_formulario_edificio` en `editar_edificio`, la edición pasa."""
        viejo = Edificio.objects.create(codigo="ED-VIEJO", nombre="Viejo")
        viejo.dispositivos.add(self.a)
        with self.assertRaises(ValidationError) as cm:
            editar_edificio(edificio=viejo, dispositivo=self.a, usuario=self.admin, codigo="ED-VIEJO", nombre="Viejo 2")
        self.assertEqual(self._codigo(cm.exception), "formulario_edificio_falta")
        viejo.refresh_from_db()
        self.assertEqual(viejo.nombre, "Viejo")
        editar_edificio(
            edificio=viejo,
            dispositivo=self.a,
            usuario=self.admin,
            codigo="ED-VIEJO",
            nombre="Viejo 2",
            formulario=self._form(self.a, viejo, respuestas={self.superficie: "50", self.rampa: "No"}),
        )
        self.assertTrue(RespuestasAltaEdificio.objects.filter(edificio=viejo, dispositivo=self.a).exists())

    def test_editar_precarga_lo_que_respondio_esa_institucion(self):
        form = formulario_edificio_para(self.a, self.edificio)
        self.assertEqual(form.initial[self.superficie.clave], 100)


class ArchivoTests(_BaseEdificio):
    def _edificio_con_plano(self):
        pdf = SimpleUploadedFile("plano.pdf", PDF, content_type="application/pdf")
        form = self._form(self.a, respuestas={self.superficie: "90", self.rampa: "Sí"}, archivos={self.plano: pdf})
        edificio = self._crear(formulario=form)
        return edificio, AdjuntoRespuestaAltaEdificio.objects.get(respuestas__edificio=edificio).archivo.name

    def test_el_archivo_lo_ve_la_institucion_que_respondio_y_nadie_mas(self):
        """Mutación: sin la rama de `AdjuntoRespuestaAltaEdificio`, la dueña recibe None (404)."""
        edificio, ruta = self._edificio_con_plano()
        self.assertTrue(_archivo_de_formulario_dispositivo(self.personal_parador, ruta))
        self.assertIsNone(_archivo_de_formulario_dispositivo(self.operador_geriatrico, ruta))
        # Con el predio compartido, la otra institución sigue sin verlo: la regla es por quien respondió.
        edificio.dispositivos.add(self.geriatrico)
        self.assertIsNone(_archivo_de_formulario_dispositivo(self.operador_geriatrico, ruta))

    def test_quien_solo_edita_a_la_duena_tambien_lo_abre(self):
        """Mutación: sin la segunda llamada con `dispositivo.editar`, este usuario recibe None."""
        edificio, ruta = self._edificio_con_plano()
        editor = self._usuario("editor_parador", ("dispositivo.editar",), [self.parador])
        self.assertTrue(_archivo_de_formulario_dispositivo(editor, ruta))
        editor_ajeno = self._usuario("editor_geriatrico", ("dispositivo.editar",), [self.geriatrico])
        edificio.dispositivos.add(self.geriatrico)
        self.assertIsNone(_archivo_de_formulario_dispositivo(editor_ajeno, ruta))

    def test_el_archivo_del_alta_de_la_institucion_tambien_se_abre_con_editar(self):
        respuestas = RespuestasAltaDispositivo.objects.create(
            dispositivo=self.a, diseno=self.diseno, respuestas={}, definicion={}
        )
        pdf = SimpleUploadedFile("habilitacion.pdf", PDF, content_type="application/pdf")
        adjunto = AdjuntoRespuestaAlta(respuestas=respuestas, clave="x", archivo=pdf)
        adjunto.save()
        editor = self._usuario("editor_parador_alta", ("dispositivo.editar",), [self.parador])
        self.assertTrue(_archivo_de_formulario_dispositivo(editor, adjunto.archivo.name))
        ajeno = self._usuario("editor_ger_alta", ("dispositivo.editar",), [self.geriatrico])
        self.assertIsNone(_archivo_de_formulario_dispositivo(ajeno, adjunto.archivo.name))
