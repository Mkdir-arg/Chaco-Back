"""Solapa «Entregas de insumos» del legajo (Cambio 629, issue #1440): lo que la persona recibió del stock.

Decisiones del PM (07/12/2026), que fijan estos tests:

1. **Alcance por institución**: quien mira nombra institución, edificio y observación solo de las entregas hechas en
   un par (institución, edificio) dentro de su alcance de ``stock.ver``; el resto figura como «Otra institución».
2. **Ubicación reservada**: la entrega se muestra, pero el lugar dice «Ubicación reservada» aunque haya alcance, y sin
   observación. Nunca se nombra.
3. Va como **solapa** del legajo. La ve quien abre el legajo (``ciudadano.ver``) y tiene alguna capacidad de stock.

Mutaciones verificadas (romper la regla pone rojo el test que se nombra; ver el cuerpo del PR):

* nombrar siempre el lugar en ``services.stock_legajo.entregas_del_legajo`` (``visible = True``) →
  ``test_entrega_en_otra_institucion_figura_sin_lugar_ni_observacion``;
* sacar el ``reservada`` (mostrar el nombre aunque haya alcance) →
  ``test_ubicacion_reservada_dentro_del_alcance_no_se_nombra`` y
  ``test_la_ubicacion_reservada_no_deja_ni_su_observacion``;
* sacar el ``Exists`` del edificio reservado (``edificio_reservado`` en ``selectors.stock.entregas_de_persona``) →
  ``test_institucion_comun_en_edificio_compartido_con_una_reservada_no_nombra_el_edificio``.
"""

from django.contrib.auth.models import User
from django.db import connection
from django.test import tag
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from programas.models import Dispositivo, Edificio, TipoDispositivo
from programas.selectors import stock as selectores
from programas.tests.base_stock import BaseEntrega

OTRA = "Otra institución"
RESERVADA = "Ubicación reservada"


class BaseLegajoEntregas(BaseEntrega):
    """Una persona que recibió insumos en la institución A (edificio ``self.edificio``), con observación."""

    def setUp(self):
        super().setUp()
        self.url = reverse("legajos:ciudadano_detalle", args=[self.persona.pk])
        self._sembrar(self.colchon, 500)
        self._sembrar(self.frazada, 500)
        self.lector = self._usuario_con("lector", ("stock.ver", "ciudadano.ver"))

    def _html(self, usuario, pagina=None):
        self.client.force_login(usuario)
        parametros = {"entregas_page": pagina} if pagina else {}
        respuesta = self.client.get(self.url, parametros)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def _entrega_en_b(self, observacion="Obs privada de B"):
        guardia_b = self._usuario_con(
            "guardia_b", ("stock.ver", "stock.entregar", "ciudadano.ver"), dispositivo=self.disp_b
        )
        self._sembrar(self.colchon, 50, edificio=self.edificio_b, dispositivo=self.disp_b)
        return self._entregar(guardia_b, dispositivo=self.disp_b, edificio=self.edificio_b, observacion=observacion)

    def _reservada(self):
        """Una institución de tipo con la ubicación reservada, con su edificio, su guardia y un lector de su Equipo."""

        tipo = TipoDispositivo.objects.create(
            codigo="PROTEGIDO", nombre="Refugio protegido", maneja_stock=True, ubicacion_reservada=True
        )
        reservada = Dispositivo.objects.create(
            tipo=tipo,
            codigo="R-1",
            nombre="Refugio Secreto",
            localidad="Barrio Escondido",
            estado=Dispositivo.Estado.ACTIVO,
        )
        edificio = Edificio.objects.create(codigo="ED-R1", nombre="Casa Escondida")
        edificio.dispositivos.add(reservada)
        self._sembrar(self.colchon, 20, edificio=edificio, dispositivo=reservada)
        guardia = self._usuario_con(
            "guardia_r", ("stock.ver", "stock.entregar", "ciudadano.ver"), dispositivo=reservada
        )
        return reservada, edificio, guardia


class AlcanceDeLasEntregasTests(BaseLegajoEntregas):
    def test_entrega_en_mi_alcance_muestra_institucion_edificio_y_observacion(self):
        self._entregar(lineas={self.frazada.pk: 2}, observacion="Entrega en mano")

        respuesta = self._html(self.lector)

        self.assertContains(respuesta, 'id="tab-btn-entregas_insumos"')
        self.assertContains(respuesta, f"{self.disp.nombre} · {self.edificio.nombre}")
        self.assertContains(respuesta, "Frazada stock: 2 · unidad")
        self.assertContains(respuesta, "Entrega en mano")

    def test_entrega_en_otra_institucion_figura_sin_lugar_ni_observacion(self):
        self._entrega_en_b()

        respuesta = self._html(self.lector)

        filas = respuesta.context["entregas_insumos"].object_list
        self.assertEqual([fila["lugar"] for fila in filas], [OTRA])
        self.assertEqual([fila["observacion"] for fila in filas], [""])
        self.assertContains(respuesta, OTRA)
        for dato in (self.disp_b.nombre, self.edificio_b.nombre, "Obs privada de B"):
            self.assertNotContains(respuesta, dato)

    def test_mezcla_de_alcance_nombra_solo_lo_propio(self):
        self._entregar(observacion="La mía")
        self._entrega_en_b()

        filas = self._html(self.lector).context["entregas_insumos"].object_list

        propio = f"{self.disp.nombre} · {self.edificio.nombre}"
        self.assertEqual(sorted(fila["lugar"] for fila in filas), sorted([OTRA, propio]))

    def test_alcance_por_edificio_no_nombra_el_otro_edificio_de_la_misma_institucion(self):
        self._sembrar(self.colchon, 5, edificio=self.otro_edificio)
        self._entregar(edificio=self.otro_edificio, observacion="En el otro edificio")
        limitado = self._con_alcance_de_edificios("limitado", ("stock.ver", "ciudadano.ver"), [self.edificio])

        filas = self._html(limitado).context["entregas_insumos"].object_list

        self.assertEqual([fila["lugar"] for fila in filas], [OTRA])
        self.assertEqual([fila["observacion"] for fila in filas], [""])

    def test_ver_todos_nombra_todo_lo_de_la_red(self):
        self._entrega_en_b(observacion="Visible para la red")
        rol = self._rol("Lector de red", ("dispositivo.ver", "dispositivo.ver_todos", "stock.ver", "ciudadano.ver"))
        usuario = self._fresco(self._usuario("lector_red", rol))

        filas = self._html(usuario).context["entregas_insumos"].object_list

        self.assertEqual([fila["lugar"] for fila in filas], [f"{self.disp_b.nombre} · {self.edificio_b.nombre}"])
        self.assertEqual([fila["observacion"] for fila in filas], ["Visible para la red"])

    def _con_alcance_de_edificios(self, nombre, capacidades, edificios):
        from programas.models import MiembroEquipoDispositivo

        rol = self._rol(f"Rol {nombre}", ("dispositivo.ver", *capacidades))
        usuario = self._usuario(nombre, rol)
        miembro = MiembroEquipoDispositivo.objects.create(
            dispositivo=self.disp, usuario=usuario, rol=rol, alcance=MiembroEquipoDispositivo.Alcance.EDIFICIOS
        )
        miembro.edificios.set(edificios)
        return self._fresco(usuario)


class UbicacionReservadaTests(BaseLegajoEntregas):
    def test_ubicacion_reservada_dentro_del_alcance_no_se_nombra(self):
        reservada, edificio, guardia = self._reservada()
        self._entregar(guardia, dispositivo=reservada, edificio=edificio, lineas={self.colchon.pk: 3})

        respuesta = self._html(guardia)  # es de su Equipo: tiene alcance sobre el par

        filas = respuesta.context["entregas_insumos"].object_list
        self.assertEqual([fila["lugar"] for fila in filas], [RESERVADA])
        # La entrega se muestra: fecha e insumos con su cantidad.
        self.assertContains(respuesta, "Colchón stock: 3 · unidad")
        self.assertContains(respuesta, RESERVADA)
        for dato in (reservada.nombre, reservada.localidad, edificio.nombre, reservada.codigo):
            self.assertNotContains(respuesta, dato)

    def test_la_ubicacion_reservada_no_deja_ni_su_observacion(self):
        reservada, edificio, guardia = self._reservada()
        self._entregar(
            guardia, dispositivo=reservada, edificio=edificio, observacion="Se la llevó el refugio de Barrio Escondido"
        )

        respuesta = self._html(guardia)

        self.assertEqual([fila["observacion"] for fila in respuesta.context["entregas_insumos"].object_list], [""])
        self.assertNotContains(respuesta, "Barrio Escondido")

    def test_ubicacion_reservada_fuera_del_alcance_dice_otra_institucion(self):
        reservada, edificio, guardia = self._reservada()
        self._entregar(guardia, dispositivo=reservada, edificio=edificio)

        respuesta = self._html(self.lector)

        filas = respuesta.context["entregas_insumos"].object_list
        self.assertEqual([fila["lugar"] for fila in filas], [OTRA])
        self.assertNotContains(respuesta, RESERVADA)
        self.assertNotContains(respuesta, reservada.nombre)

    def test_institucion_comun_en_edificio_compartido_con_una_reservada_no_nombra_el_edificio(self):
        # Cambio 526: la reserva es del edificio. Una institución común que lo comparte con una reservada no lo nombra.
        reservada, _edificio, _guardia = self._reservada()
        self.edificio.dispositivos.add(reservada)
        self._entregar(observacion="Se entregó en el edificio compartido")

        respuesta = self._html(self.lector)  # su Equipo es la institución común: tiene alcance sobre el par

        filas = respuesta.context["entregas_insumos"].object_list
        self.assertEqual([fila["lugar"] for fila in filas], [RESERVADA])
        self.assertEqual([fila["observacion"] for fila in filas], [""])
        for dato in (self.disp.nombre, self.edificio.nombre, "edificio compartido"):
            self.assertNotContains(respuesta, dato)


class QuienVeLaSolapaTests(BaseLegajoEntregas):
    def test_sin_capacidad_de_stock_no_hay_solapa(self):
        self._entregar()
        sin_stock = self._usuario_con("sin_stock", ("ciudadano.ver",))

        respuesta = self._html(sin_stock)

        self.assertNotContains(respuesta, 'id="tab-btn-entregas_insumos"')
        self.assertNotContains(respuesta, 'id="tab-entregas_insumos"')
        self.assertNotIn("entregas_insumos", respuesta.context)
        self.assertNotIn("entregas_insumos", [solapa["id"] for solapa in respuesta.context["solapas"]])

    def test_sin_ciudadano_ver_no_se_abre_el_legajo(self):
        solo_stock = User.objects.create_user("solo_stock", password="x")
        self.client.force_login(solo_stock)

        respuesta = self.client.get(self.url)

        self.assertNotEqual(respuesta.status_code, 200)

    def test_cualquier_capacidad_de_stock_abre_la_solapa(self):
        for capacidad in ("stock.entregar", "stock.ingresar", "stock.ajustar"):
            with self.subTest(capacidad):
                usuario = self._usuario_con(f"solo_{capacidad}", (capacidad, "ciudadano.ver"))
                self.assertContains(self._html(usuario), 'id="tab-btn-entregas_insumos"')

    def test_con_capacidad_de_stock_pero_sin_stock_ver_nada_se_nombra(self):
        self._entregar(observacion="Reservado a stock.ver")
        entrega_sin_ver = self._usuario_con("entrega_sin_ver", ("stock.entregar", "ciudadano.ver"))

        filas = self._html(entrega_sin_ver).context["entregas_insumos"].object_list

        self.assertEqual([fila["lugar"] for fila in filas], [OTRA])
        self.assertEqual([fila["observacion"] for fila in filas], [""])

    def test_el_superusuario_ve_la_solapa_y_nombra_todo(self):
        self._entrega_en_b()
        admin = User.objects.create_superuser("admin_entregas", password="x")

        filas = self._html(admin).context["entregas_insumos"].object_list

        self.assertEqual([fila["lugar"] for fila in filas], [f"{self.disp_b.nombre} · {self.edificio_b.nombre}"])


class ContenidoDeLaSolapaTests(BaseLegajoEntregas):
    def test_sin_entregas_dice_no_recibio_insumos(self):
        respuesta = self._html(self.lector)

        self.assertContains(respuesta, 'id="tab-btn-entregas_insumos"')
        self.assertContains(respuesta, "No recibió insumos.")

    def test_de_la_mas_nueva_a_la_mas_vieja_con_varios_insumos(self):
        self._entregar(lineas={self.colchon.pk: 1}, observacion="primera")
        self._entregar(lineas={self.colchon.pk: 2, self.frazada.pk: 4}, observacion="segunda")

        filas = self._html(self.lector).context["entregas_insumos"].object_list

        self.assertEqual([fila["observacion"] for fila in filas], ["segunda", "primera"])
        self.assertEqual(filas[0]["lineas"], ["Colchón stock: 2 · unidad", "Frazada stock: 4 · unidad"])

    def test_no_se_mezclan_las_entregas_de_otra_persona(self):
        self._entregar(dni="30999888", nombre="Otra", apellido="Persona")
        self._entregar()

        filas = self._html(self.lector).context["entregas_insumos"].object_list

        self.assertEqual(len(filas), 1)

    def test_pagina_sin_cortar_en_silencio(self):
        total = selectores.ENTREGAS_DEL_LEGAJO_POR_PAGINA + 1
        for _ in range(total):
            self._entregar()

        primera = self._html(self.lector)
        segunda = self._html(self.lector, pagina=2)

        self.assertEqual(
            len(primera.context["entregas_insumos"].object_list), selectores.ENTREGAS_DEL_LEGAJO_POR_PAGINA
        )
        self.assertEqual(primera.context["entregas_insumos"].paginator.count, total)
        self.assertContains(primera, "entregas_page=2")
        self.assertContains(primera, "tab=entregas_insumos")
        self.assertEqual(len(segunda.context["entregas_insumos"].object_list), 1)


class SalidaDelHistorialDeLaEntregaTests(BaseLegajoEntregas):
    """Se factorizó la lectura de líneas del historial de la pantalla de entrega: su salida no cambia."""

    def test_historial_de_persona_sigue_devolviendo_lo_mismo(self):
        operacion = self._entregar(lineas={self.colchon.pk: 2, self.frazada.pk: 1})

        historial = selectores.historial_de_persona(self.persona, self.disp)

        self.assertEqual(
            historial,
            [
                {
                    "creado_en": operacion.creado_en,
                    "institucion": self.disp.nombre,
                    "propia": True,
                    "lineas": [
                        {"nombre": "Colchón stock", "unidad": "unidad", "cantidad": 2},
                        {"nombre": "Frazada stock", "unidad": "unidad", "cantidad": 1},
                    ],
                }
            ],
        )


@tag("performance")
class PresupuestoDeLaSolapaTests(BaseLegajoEntregas):
    def _consultas(self, usuario):
        self._html(usuario)  # calienta cachés (programa, capacidades, content types)
        with CaptureQueriesContext(connection) as medidas:
            respuesta = self._html(usuario)
        return len(medidas), respuesta

    def _entregas(self, cuantas):
        self._sembrar(self.colchon, 500, edificio=self.edificio_b, dispositivo=self.disp_b)
        if not hasattr(self, "guardia_b"):
            self.guardia_b = self._usuario_con(
                "guardia_b", ("stock.ver", "stock.entregar", "ciudadano.ver"), dispositivo=self.disp_b
            )
        guardia_b = self.guardia_b
        for vuelta in range(cuantas):
            self._entregar(lineas={self.colchon.pk: 1, self.frazada.pk: 1})
            self._entregar(guardia_b, dispositivo=self.disp_b, edificio=self.edificio_b, observacion=f"b{vuelta}")

    def test_cuesta_lo_mismo_con_una_entrega_que_con_una_pagina_llena(self):
        self._entregas(1)
        con_pocas, _ = self._consultas(self.lector)
        self._entregas(9)  # 20 entregas: una página llena, de dos instituciones y dos insumos cada una
        con_muchas, respuesta = self._consultas(self.lector)

        self.assertEqual(len(respuesta.context["entregas_insumos"].object_list), 20)
        self.assertEqual(con_muchas, con_pocas)

    def test_cuesta_lo_mismo_con_mas_de_una_pagina(self):
        self._entregas(10)
        una_pagina, _ = self._consultas(self.lector)
        self._entregas(10)
        varias, respuesta = self._consultas(self.lector)

        self.assertGreater(respuesta.context["entregas_insumos"].paginator.num_pages, 1)
        self.assertEqual(varias, una_pagina)

    def test_la_solapa_suma_pocas_consultas_a_la_ficha(self):
        self._entregas(3)
        con_solapa, _ = self._consultas(self.lector)
        sin_solapa, _ = self._consultas(self._usuario_con("sin_stock", ("ciudadano.ver",)))

        # conteo + página + insumos + pares en alcance
        self.assertLessEqual(con_solapa - sin_solapa, 6, f"con solapa {con_solapa}, sin solapa {sin_solapa}")
