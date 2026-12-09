"""La regla de lo que escribe una persona (#1441): el DNI con letras se rechaza."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from core.dni import (
    MENSAJE_DNI_INVALIDO,
    dni_bien_escrito,
    dni_ingresado_valido,
    dni_valido,
    normalizar_dni,
    validar_dni_ingresado,
)


class DniIngresadoTests(SimpleTestCase):
    def test_con_letras_o_simbolos_se_rechaza(self):
        for valor in (
            "9000141A",
            "3O111222",
            "1234S678",
            "abc",
            "12345678x",
            "12,345,678",
            "+12345678",
            "12345678\u0661",
        ):
            with self.subTest(valor=valor):
                self.assertFalse(dni_bien_escrito(valor))
                self.assertFalse(dni_ingresado_valido(valor))

    def test_normalizar_sigue_borrando_las_letras_en_datos_importados(self):
        self.assertEqual(normalizar_dni("9000141A"), "9000141")
        self.assertTrue(dni_valido("9000141A"))

    def test_separadores_se_aceptan(self):
        for valor in ("12.345.678", "12 345 678", "12-345-678", " 12345678 ", "1234567", "12345678"):
            with self.subTest(valor=valor):
                self.assertTrue(dni_ingresado_valido(valor))

    def test_vacio_none_y_bool_no_son_dni(self):
        for valor in (None, "", "   ", True, False):
            with self.subTest(valor=valor):
                self.assertFalse(dni_bien_escrito(valor))

    def test_numeros_no_son_texto_tipeado(self):
        self.assertTrue(dni_bien_escrito(12345678))
        self.assertTrue(dni_bien_escrito(Decimal("12345678")))
        self.assertTrue(dni_ingresado_valido(12345678))

    def test_el_largo_lo_mide_dni_valido(self):
        self.assertTrue(dni_bien_escrito("123"))
        self.assertFalse(dni_ingresado_valido("123"))
        self.assertFalse(dni_ingresado_valido("123456789"))

    def test_mensaje_nuevo(self):
        self.assertEqual(MENSAJE_DNI_INVALIDO, "Ingresá un DNI de 7 u 8 números (podés escribirlo con o sin puntos).")


class ValidarDniIngresadoTests(SimpleTestCase):
    def test_devuelve_los_digitos(self):
        self.assertEqual(validar_dni_ingresado("12.345.678"), "12345678")

    def test_con_letras_levanta(self):
        with self.assertRaises(ValidationError) as ctx:
            validar_dni_ingresado("9000141A")
        self.assertEqual(ctx.exception.messages, [MENSAJE_DNI_INVALIDO])

    def test_mensaje_propio(self):
        with self.assertRaises(ValidationError) as ctx:
            validar_dni_ingresado("abc", mensaje="otro")
        self.assertEqual(ctx.exception.messages, ["otro"])

    def test_anterior_igual_se_tolera_aunque_sea_raro(self):
        self.assertEqual(validar_dni_ingresado("123456", anterior="123456"), "123456")
        self.assertEqual(validar_dni_ingresado("123.456", anterior="123456"), "123456")

    def test_anterior_vacio_no_tolera_nada(self):
        for anterior in (None, "", "   "):
            with self.subTest(anterior=anterior), self.assertRaises(ValidationError):
                validar_dni_ingresado("abc", anterior=anterior)

    def test_anterior_sin_digitos_igual_se_tolera_tal_cual(self):
        self.assertEqual(validar_dni_ingresado("S/D", anterior="S/D"), "S/D")
        self.assertEqual(validar_dni_ingresado(" S/D ", anterior="S/D"), "S/D")

    def test_anterior_con_letras_igual_se_tolera_con_sus_digitos(self):
        self.assertEqual(validar_dni_ingresado("30111222A", anterior="30111222A"), "30111222")

    def test_anterior_bien_escrito_con_mismos_digitos_se_tolera(self):
        self.assertEqual(validar_dni_ingresado("30.111.222", anterior="30111222"), "30111222")

    def test_anterior_con_una_letra_nueva_se_rechaza(self):
        with self.assertRaises(ValidationError):
            validar_dni_ingresado("30111222A", anterior="30111222")

    def test_anterior_distinto_con_letras_se_rechaza(self):
        with self.assertRaises(ValidationError):
            validar_dni_ingresado("9000141A", anterior="12345678")
