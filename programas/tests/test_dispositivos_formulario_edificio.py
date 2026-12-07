"""Formulario «Crear edificio» del tipo de la institución (Cambio 625, PR 1): modelo, guardado y regla del *."""

from programas.models import MomentoFormulario, RespuestasAltaEdificio
from programas.services.formularios_tipo import SE_COMPLETA_EN, crear_formulario, momentos_libres
from programas.tests.test_dispositivos_formulario_alta import _Base


class MomentoTests(_Base):
    def test_el_tipo_puede_configurar_crear_edificio(self):
        self.assertIn("crear_edificio", dict(momentos_libres(["crear_dispositivo"])))
        self.assertEqual(SE_COMPLETA_EN[MomentoFormulario.CREAR_EDIFICIO], "Alta y edición de edificio")
        diseno = crear_formulario(self.tipo, MomentoFormulario.CREAR_EDIFICIO, self.admin)
        self.assertEqual(diseno.momento, "crear_edificio")
        self.assertFalse(RespuestasAltaEdificio.objects.exists())
