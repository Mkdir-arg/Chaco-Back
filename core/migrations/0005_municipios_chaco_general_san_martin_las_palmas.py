"""Cambio 634 · General San Martín y Las Palmas (Chaco) vuelven a la provincia del Chaco.

El catálogo geográfico traía dos municipios del Chaco cargados en otra provincia: 23
localidades de General José de San Martín estaban dentro del municipio «General San
Martín» de **Buenos Aires** y 6 de Las Palmas dentro de «Las Palmas» de **Córdoba**. No se
podían elegir dentro del Chaco y ``cargar_ubicaciones_localidades`` (Cambio 498) no las
conciliaba.

Es una migración de **datos**, sin cambio de esquema. Ubica todo por **nombre**, no por pk
(los pk difieren entre ambientes), y es idempotente (RED-58): solo mueve lo que todavía
está en el municipio de origen, así que un reintento o una base nueva (cuyo fixture ya
nace bien) no hacen nada. Si en el destino ya existe una localidad con el mismo nombre,
no se mueve y queda anotado en la salida.

``legajos.Ciudadano`` guarda la terna provincia/municipio/localidad: los ciudadanos cuya
localidad se mueve arrastran municipio y provincia al destino.

Las demás localidades de esos dos municipios (Villa Ballester, José León Suárez…, «El
Potrero» en Córdoba) no están en el CSV del Chaco y se quedan donde están.
"""

from django.db import migrations

#: (provincia de origen, municipio) + nombres de las localidades del Chaco; el destino es DESTINO.
MOVIMIENTOS = (
    (
        "Buenos Aires",
        "General San Martín",
        (
            "General José de San Martín",
            "Buena Vista",
            "Campo Araoz",
            "Campo Blanco",
            "Campo Pitteri",
            "Campo Roffo",
            "Colonia La Aurora",
            "Colonia Oeste",
            "Colonia Winter",
            "Costa Guaycurú",
            "El Correntoso",
            "El Fiscalito",
            "El Lunar",
            "La Palmira",
            "Laguna Lobo",
            "Legua 131",
            "Lote 92",
            "Paraje San Antonio",
            "Puerto El Zapallar",
            "Puesto Expedición",
            "Siete Árboles",
            "Tres Banderas",
            "Zapallar Norte",
        ),
    ),
    (
        "Córdoba",
        "Las Palmas",
        ("Las Palmas", "Cancha Larga", "El Palmar", "Limita", "Mongay", "Puerto Las Palmas"),
    ),
)
DESTINO = "Chaco"


def _provincia(apps, nombre):
    return apps.get_model("core", "Provincia").objects.filter(nombre=nombre).first()


def _municipio(apps, nombre, provincia):
    return apps.get_model("core", "Municipio").objects.filter(nombre=nombre, provincia=provincia).first()


def _mover(Localidad, Ciudadano, localidades, desde, hacia, provincia_hacia, etiqueta):
    """Pasa cada localidad de `desde` a `hacia`, con los ciudadanos que apuntaban a `desde`.

    El choque de nombre se consulta a la base y no en Python: el unique_together
    (nombre, municipio) de MySQL/MariaDB es insensible a mayúsculas y tildes.
    """
    for localidad in localidades:
        if Localidad.objects.filter(municipio=hacia, nombre=localidad.nombre).exists():
            print(f"  [core.0005] «{localidad.nombre}» ya existe en {etiqueta}: no se mueve.")
            continue
        localidad.municipio = hacia
        localidad.save(update_fields=["municipio"])
        Ciudadano.objects.filter(localidad=localidad, municipio=desde).update(
            municipio=hacia, provincia=provincia_hacia
        )


def mover_al_chaco(apps, schema_editor):
    Municipio = apps.get_model("core", "Municipio")
    Localidad = apps.get_model("core", "Localidad")
    Ciudadano = apps.get_model("legajos", "Ciudadano")
    chaco = _provincia(apps, DESTINO)
    if chaco is None:
        return
    for nombre_provincia, nombre_municipio, nombres in MOVIMIENTOS:
        origen = _municipio(apps, nombre_municipio, _provincia(apps, nombre_provincia))
        if origen is None:
            continue
        a_mover = list(Localidad.objects.filter(municipio=origen, nombre__in=nombres))
        if not a_mover:
            continue
        destino, _ = Municipio.objects.get_or_create(nombre=nombre_municipio, provincia=chaco)
        _mover(Localidad, Ciudadano, a_mover, origen, destino, chaco, f"{nombre_municipio} (Chaco)")


def devolver_a_origen(apps, schema_editor):
    Municipio = apps.get_model("core", "Municipio")
    Localidad = apps.get_model("core", "Localidad")
    Ciudadano = apps.get_model("legajos", "Ciudadano")
    chaco = _provincia(apps, DESTINO)
    if chaco is None:
        return
    for nombre_provincia, nombre_municipio, nombres in MOVIMIENTOS:
        provincia_origen = _provincia(apps, nombre_provincia)
        destino = _municipio(apps, nombre_municipio, chaco)
        if provincia_origen is None or destino is None:
            continue
        origen, _ = Municipio.objects.get_or_create(nombre=nombre_municipio, provincia=provincia_origen)
        a_devolver = list(Localidad.objects.filter(municipio=destino, nombre__in=nombres))
        _mover(
            Localidad,
            Ciudadano,
            a_devolver,
            destino,
            origen,
            provincia_origen,
            f"{nombre_municipio} ({nombre_provincia})",
        )
        # El municipio del Chaco se borra solo si quedó vacío y nadie lo referencia.
        if (
            not Localidad.objects.filter(municipio=destino).exists()
            and not Ciudadano.objects.filter(municipio=destino).exists()
        ):
            destino.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0004_ubicacion_localidad"),
        ("legajos", "0012_ciudadano_coordenadas"),
    ]

    operations = [
        migrations.RunPython(mover_al_chaco, devolver_a_origen),
    ]
