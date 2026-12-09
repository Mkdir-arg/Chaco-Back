"""El DNI de ``ConsultaPersonaSerializer`` (#1441): mismo 400 —clave, mensaje y ``code``— para todo lo que no es un DNI escrito."""

from django.test import SimpleTestCase

from programas.api.serializers import ConsultaPersonaEmergenciaSerializer, ConsultaPersonaSerializer


def _errores_de_dni(clase, cuerpo):
    serializer = clase(data=cuerpo)
    assert not serializer.is_valid()
    return {
        campo: [(str(error), error.code) for error in errores]
        for campo, errores in serializer.errors.items()
        if campo == "dni"
    }


class DniConsultaPersonaTests(SimpleTestCase):
    def test_el_dni_vacio_es_blank(self):
        esperado = {"dni": [("Este campo no puede estar en blanco.", "blank")]}
        for cuerpo in (
            {"dni": "", "sexo": "F"},
            {"sexo": "F"},
            {"dni": None, "sexo": "F"},
            {"dni": "...", "sexo": "F"},
        ):
            with self.subTest(cuerpo=cuerpo):
                self.assertEqual(_errores_de_dni(ConsultaPersonaSerializer, cuerpo), esperado)

    def test_el_dni_con_letras_es_el_mismo_error_que_el_vacio(self):
        esperado = _errores_de_dni(ConsultaPersonaSerializer, {"dni": "", "sexo": "F"})
        for clase in (ConsultaPersonaSerializer, ConsultaPersonaEmergenciaSerializer):
            for dni in ("3011122A", "3O111222", "abc"):
                with self.subTest(clase=clase.__name__, dni=dni):
                    self.assertEqual(_errores_de_dni(clase, {"dni": dni, "sexo": "F"}), esperado)

    def test_el_dni_con_letras_no_tapa_el_error_del_sexo(self):
        serializer = ConsultaPersonaSerializer(data={"dni": "3011122A", "sexo": "X"})

        self.assertFalse(serializer.is_valid())
        self.assertEqual(sorted(serializer.errors), ["dni", "sexo"])

    def test_los_separadores_se_normalizan(self):
        for dni in ("30.111.222", "30 111 222", "30-111-222", 30111222):
            with self.subTest(dni=dni):
                serializer = ConsultaPersonaSerializer(data={"dni": dni, "sexo": "f"})

                self.assertTrue(serializer.is_valid(), serializer.errors)
                self.assertEqual(serializer.validated_data["dni"], "30111222")
