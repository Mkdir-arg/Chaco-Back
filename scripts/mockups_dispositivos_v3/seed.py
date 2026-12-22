"""Siembra una red ficticia de Dispositivos (DNI 1234567x/7654321x, Calle Falsa) en la base SQLite de captura."""
# ruff: noqa: E402

from datetime import datetime, time, timedelta
from unittest import mock

import django

django.setup()
from _guardas import exigir_sqlite_de_captura

exigir_sqlite_de_captura()
from django.conf import settings
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from core import rbac
from legajos.models import Ciudadano
from programas.models import (
    Dispositivo,
    Edificio,
    EntradaBitacora,
    InspeccionEdificio,
    MiembroEquipoDispositivo,
    MomentoFormulario,
    MotivoEgreso,
    Plaza,
    Programa,
    ReservaPlaza,
    Sector,
    TipoDispositivo,
)
from programas.services import bitacora as bit
from programas.services import constructor, formularios_tipo
from programas.services import estadias as est
from programas.services import inspecciones as insp
from users.models import Capacidad, RolMeta

NOW = timezone.make_aware(datetime(2026, 12, 2, 16, 20))


def at(days=0, h=16, m=0):
    d = (NOW + timedelta(days=days)).date()
    return timezone.make_aware(datetime.combine(d, time(h, m)))


def clock(t=NOW):
    return mock.patch("django.utils.timezone.now", return_value=t)


su = User.objects.create_superuser("coordinadora", "coord@example.com", "x", first_name="Marina", last_name="Quiroga")
programa, _ = Programa.objects.get_or_create(
    codigo="DISPOSITIVOS", defaults={"nombre": "Dispositivos", "tipo": Programa.TipoPrograma.DISPOSITIVOS}
)

t_cis = TipoDispositivo.objects.create(
    codigo="CIS",
    nombre="Centro Integrador Social",
    descripcion="Atención territorial y alojamiento transitorio.",
    tipos_plaza_admitidos=["CUPO", "CAMA"],
    plaza_obligatoria_al_ingresar=True,
    maneja_stock=True,
)
t_par = TipoDispositivo.objects.create(
    codigo="PARADOR",
    nombre="Parador nocturno",
    descripcion="Alojamiento nocturno para personas en situación de calle.",
    tipos_plaza_admitidos=["CAMA"],
    plaza_obligatoria_al_ingresar=True,
    maneja_stock=True,
)
t_hog = TipoDispositivo.objects.create(
    codigo="HOGAR",
    nombre="Hogar de protección",
    descripcion="Convivencia de larga estadía.",
    tipos_plaza_admitidos=["CAMA"],
    plaza_obligatoria_al_ingresar=True,
)
t_upi = TipoDispositivo.objects.create(
    codigo="UPI",
    nombre="Unidad de Protección Integral",
    descripcion="Cuidado de niñas, niños y adolescentes.",
    tipos_plaza_admitidos=["CAMA"],
    plaza_obligatoria_al_ingresar=True,
)


def disp(tipo, cod, nombre, loc, dom, resp, tel, cat="PUBLICO_ESTATAL"):
    return Dispositivo.objects.create(
        tipo=tipo,
        codigo=cod,
        nombre=nombre,
        localidad=loc,
        domicilio=dom,
        categoria=cat,
        titularidad_inmueble="ESTADO_PROVINCIAL",
        dependencia_gestion="MINISTERIO",
        responsable_nombre=resp,
        responsable_documento="12345670",
        contacto_telefono=tel,
        contacto_email=f"{cod.lower()}@example.com",
        horarios="Todos los días, 24 h",
        estado=Dispositivo.Estado.ACTIVO,
        fuente_padron="Padrón demo",
    )


cis = disp(t_cis, "CIS-003", "CIS N.º 3", "Resistencia", "Calle Falsa 123", "Laura Benítez", "362 4000001")
par = disp(
    t_par, "PAR-001", "Parador Nocturno Resistencia", "Resistencia", "Calle Falsa 456", "Ricardo Sosa", "362 4000002"
)
hog = disp(t_hog, "HOG-002", "Hogar Mírame", "Vedia", "Calle Falsa 789", "Silvia Acosta", "362 4000003", cat="ONG")
upi = disp(t_upi, "UPI-001", "UPI Centro", "Resistencia", "Calle Falsa 456", "Gustavo Ríos", "362 4000004")


def edi(cod, nombre, calle, num, loc, lat, lon, disps):
    e = Edificio.objects.create(
        codigo=cod, nombre=nombre, calle=calle, numero=num, localidad=loc, latitud=lat, longitud=lon
    )
    e.dispositivos.set(disps)
    return e


e_cis = edi("EDF-001", "Edificio CIS N.º 3", "Calle Falsa", "123", "Resistencia", "-27.451100", "-58.986700", [cis])
e_par = edi(
    "EDF-002", "Predio Calle Falsa 456", "Calle Falsa", "456", "Resistencia", "-27.460200", "-58.978100", [par, upi]
)
e_hog = edi("EDF-003", "Casona Mírame", "Calle Falsa", "789", "Vedia", "-27.095000", "-59.100000", [hog])


def perm(c):
    return Permission.objects.get(
        codename=rbac.codename_de(c), content_type=ContentType.objects.get_for_model(Capacidad)
    )


rol_op = Group.objects.create(name="Dispositivos — Operador")
RolMeta.objects.create(
    grupo=rol_op, categoria=rbac.CATEGORIA_PROGRAMA, programa=programa, activo=True, descripcion="Opera la institución"
)
rol_op.permissions.add(
    *[
        perm(c)
        for c in (
            "dispositivo.ver",
            "dispositivo.admitir",
            "dispositivo.egresar",
            "dispositivo.editar",
            "dispositivo.bitacora",
            "ciudadano.ver",
        )
    ]
)
op = User.objects.create_user("lmendez", "lm@example.com", "x", first_name="Lucía", last_name="Méndez")
op.groups.add(rol_op)
for d in (cis, par, hog, upi):
    MiembroEquipoDispositivo.objects.create(dispositivo=d, usuario=op, rol=rol_op)
from programas.management.commands.seed_dispositivos import asegurar_roles_dispositivos  # noqa: E402

rol_ag, _ = asegurar_roles_dispositivos()
agente = User.objects.create_user("pfernandez", "pf@example.com", "x", first_name="Pablo", last_name="Fernández")
agente.groups.add(rol_ag)

for d in (cis, par, hog, upi):
    for o, (n, a, b) in enumerate((("Mañana", 6, 14), ("Tarde", 14, 22), ("Noche", 22, 6)), 1):
        bit.crear_turno(dispositivo=d, usuario=su, nombre=n, hora_desde=time(a), hora_hasta=time(b), orden=o)


def sector(d, e, nombre, tipo, perfil, cap, tp, codigos):
    s = Sector.objects.create(dispositivo=d, edificio=e, nombre=nombre, tipo=tipo, perfil=perfil, capacidad=cap)
    return s, [Plaza.objects.create(sector=s, codigo=c, tipo=tp) for c in codigos]


s_cis_v, p_cis_v = sector(
    cis, e_cis, "Varones", "HABITACION", "Adultos varones", 6, "CAMA", [f"V-0{i}" for i in range(1, 7)]
)
s_cis_m, p_cis_m = sector(
    cis, e_cis, "Mujeres y familias", "HABITACION", "Mujeres y familias", 4, "CAMA", [f"M-0{i}" for i in range(1, 5)]
)
s_cis_c, p_cis_c = sector(
    cis, e_cis, "Cupos de contención", "SERVICIO", "Atención de día", 4, "CUPO", [f"C-0{i}" for i in range(1, 5)]
)
s_par, p_par = sector(par, e_par, "Salón general", "PABELLON", "Adultos", 8, "CAMA", [f"G-0{i}" for i in range(1, 9)])
s_hog, p_hog = sector(
    hog, e_hog, "Planta alta", "HABITACION", "Adultos mayores", 4, "CAMA", [f"H-0{i}" for i in range(1, 5)]
)
s_upi, p_upi = sector(
    upi, e_par, "Ala norte", "HABITACION", "Adolescentes", 4, "CAMA", [f"U-0{i}" for i in range(1, 5)]
)

mot_alta, _ = MotivoEgreso.objects.get_or_create(codigo="alta", defaults={"nombre": "Alta", "orden": 1})
MotivoEgreso.objects.get_or_create(codigo="traslado", defaults={"nombre": "Traslado a otra institución", "orden": 2})
MotivoEgreso.objects.get_or_create(codigo="abandono", defaults={"nombre": "Abandono", "orden": 3})
MotivoEgreso.objects.get_or_create(codigo="revinculacion", defaults={"nombre": "Revinculación familiar", "orden": 4})

nombres = [
    ("Ana", "Gómez", "12345671"),
    ("Juan", "Pérez", "12345672"),
    ("Marta", "Domínguez", "12345673"),
    ("Luis", "Ibarra", "12345674"),
    ("Rosa", "Villalba", "12345675"),
    ("Carlos", "Medina", "12345676"),
    ("Elena", "Rojas", "12345677"),
    ("Diego", "Fernández", "12345678"),
    ("Sofía", "Aguirre", "12345679"),
    ("Mateo", "Cabrera", "76543211"),
    ("Nora", "Paz", "76543212"),
    ("Hugo", "Luna", "76543213"),
    ("Pedro", "Sosa", "76543214"),
]
P = {n: Ciudadano.objects.create(dni=d, nombre=n, apellido=a) for n, a, d in nombres}


def ingresar(p, d, plaza, t):
    with clock(t):
        return est.ingresar_persona(ciudadano=P[p], dispositivo=d, usuario=su, plaza=plaza, fecha_ingreso=t)


e1 = ingresar("Ana", cis, p_cis_m[0], at(-9, 10))
e2 = ingresar("Juan", cis, p_cis_v[0], at(-6, 19))
e3 = ingresar("Luis", cis, p_cis_v[1], at(-3, 21))
e4 = ingresar("Marta", cis, p_cis_m[1], at(-1, 15))
e5 = ingresar("Carlos", par, p_par[0], at(-4, 20))
e6 = ingresar("Diego", par, p_par[1], at(-2, 20))
e7 = ingresar("Hugo", par, p_par[2], at(0, 8))
e8 = ingresar("Elena", hog, p_hog[0], at(-40, 11))
e9 = ingresar("Rosa", hog, p_hog[1], at(-20, 12))
e10 = ingresar("Mateo", upi, p_upi[0], at(-12, 17))
ing = ingresar("Sofía", cis, p_cis_c[0], at(-5, 10))
with clock(at(-1, 9)):
    est.egresar_persona(
        estadia=ing,
        usuario=su,
        fecha_egreso=at(-1, 9),
        motivo="Vuelve con su familia.",
        motivo_egreso=mot_alta,
        destino="Domicilio familiar",
        pertenencias_devueltas=True,
    )
with clock(at(0, 12)):
    est.cambiar_plaza(
        estadia=e2, plaza=p_cis_v[2], usuario=su, motivo="Cambio por cercanía al baño.", momento=at(0, 12)
    )
with clock(NOW):
    est.reservar_plaza(
        plaza=p_cis_v[3], ciudadano=P["Nora"], usuario=su, motivo="Lista de espera: primera en el orden."
    )
    est.reservar_plaza(
        plaza=p_par[3],
        ciudadano=P["Pedro"],
        usuario=su,
        tipo=ReservaPlaza.Tipo.PRESTAMO,
        hasta=NOW + timedelta(hours=12),
        motivo="Préstamo desde el CIS N.º 3.",
    )
    est.sacar_plaza_de_servicio(plaza=p_par[7], usuario=su, motivo="Cama rota, espera reparación.")
    est.sacar_plaza_de_servicio(plaza=p_cis_m[3], usuario=su, motivo="Humedad en la pared.")

T = EntradaBitacora.Tipo


def nov(d, t, tipo, texto, personas=()):
    with clock(t):
        return bit.registrar_entrada(dispositivo=d, usuario=op, tipo=tipo, texto=texto, momento=t, personas=personas)


nov(cis, at(-1, 8), T.GENERAL, "Se repone el stock de frazadas y se ordena el depósito.")
nov(cis, at(-1, 16), T.VISITA, "Visita de la trabajadora social del municipio por el caso de Ana Gómez.", [e1])
nov(
    cis,
    at(-1, 23),
    T.INCIDENTE,
    "Discusión en el comedor entre dos personas alojadas, sin lesiones. Se dialogó con ambas.",
    [e2, e3],
)
nov(cis, at(0, 7), T.SALUD, "Luis Ibarra con fiebre; se llama al centro de salud y se registra la indicación.", [e3])
nov(cis, at(0, 9), T.ALIMENTOS, "Llegó la entrega de la mesa de alimentos: 40 viandas y 12 cajas de leche.")
nov(cis, at(0, 14, 30), T.LIMPIEZA, "Desinfección del sector Varones concluida.")
nov(
    cis,
    at(0, 15, 10),
    T.MANTENIMIENTO,
    "Se reporta humedad en la pared del sector Mujeres; la plaza M-04 queda fuera de servicio.",
)
nov(par, at(0, 9), T.GENERAL, "Cierre de la noche sin novedades. Ingresó una persona a las 08:00.", [e7])

for tp in (t_cis, t_par, t_hog, t_upi):
    for mo in (
        MomentoFormulario.CREAR_DISPOSITIVO,
        MomentoFormulario.INGRESO,
        MomentoFormulario.EGRESO,
        MomentoFormulario.RELEVAMIENTO,
    ):
        try:
            f = formularios_tipo.crear_formulario(tp, mo, su)
            if tp is t_cis:
                constructor.crear_grupo(
                    f,
                    {
                        "etiqueta": "Datos complementarios",
                        "subtitulo": "Se completan en este momento",
                        "canal": "AMBOS",
                    },
                )
                g = f.items.first()
                constructor.crear_propio(
                    f, g, {"propio": {"texto": "Observaciones del equipo", "tipo": "STRING"}, "canal": "AMBOS"}
                )
        except Exception as ex:  # noqa: BLE001
            print("form", tp.codigo, mo, repr(ex))

png = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201a52a1f200000000049454e44ae426082"
)
with clock(at(-20, 10)):
    i1 = insp.crear_inspeccion(
        su,
        edificio=e_cis,
        asignado_a=agente,
        fecha_vencimiento=(at(-20) + timedelta(days=60)).date(),
        indicaciones="Revisar instalación eléctrica y baños.",
    )
with clock(at(-15, 11)):
    insp.registrar_resultado(
        agente,
        i1,
        criticidad="MEDIA",
        observaciones="Humedad en el sector de mujeres, tablero eléctrico en regular estado.",
        fotos=[
            (SimpleUploadedFile("f1.png", png, "image/png"), "Humedad en pared"),
            (SimpleUploadedFile("f2.png", png, "image/png"), "Tablero eléctrico"),
        ],
    )
with clock(NOW):
    insp.crear_inspeccion(
        su,
        edificio=e_par,
        asignado_a=agente,
        fecha_vencimiento=(NOW + timedelta(days=12)).date(),
        indicaciones="Relevar salón y sanitarios.",
        tipo=t_par,
    )
with clock(at(-30, 10)):
    i3 = insp.crear_inspeccion(
        su, edificio=e_hog, asignado_a=agente, fecha_vencimiento=(at(-30) + timedelta(days=20)).date()
    )
with clock(at(-25, 10)):
    insp.registrar_resultado(
        agente,
        i3,
        criticidad="ALTA",
        observaciones="Techo con filtraciones, requiere intervención urgente.",
        fotos=[(SimpleUploadedFile("f3.png", png, "image/png"), "Filtración en techo")],
    )
print("OK seed", Dispositivo.objects.count(), EntradaBitacora.objects.count(), InspeccionEdificio.objects.count())
print("MEDIA", settings.MEDIA_ROOT)
