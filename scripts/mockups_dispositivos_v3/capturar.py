"""Captura las pantallas con el test Client (reloj fijo 02/12/2026 16:20): raw/<nombre>.html y manifiesto.json en CAPTURA_DIR."""
# ruff: noqa: E402

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from unittest import mock

import django

django.setup()
from django.test.utils import setup_test_environment

setup_test_environment()
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from legajos.models import Ciudadano
from programas.models import (
    Dispositivo,
    Edificio,
    EntradaBitacora,
    Estadia,
    InspeccionEdificio,
    Plaza,
    Sector,
    TipoDispositivo,
)

SC = Path(os.environ["CAPTURA_DIR"])
RAW = SC / "raw"
RAW.mkdir(exist_ok=True)
NOW = timezone.make_aware(datetime(2026, 12, 2, 16, 20))

cis = Dispositivo.objects.get(codigo="CIS-003")
par = Dispositivo.objects.get(codigo="PAR-001")
e_cis = Edificio.objects.get(codigo="EDF-001")
e_par = Edificio.objects.get(codigo="EDF-002")
t_cis = TipoDispositivo.objects.get(codigo="CIS")
ana = Estadia.objects.get(ciudadano__nombre="Ana", dispositivo=cis)
juan = Estadia.objects.get(ciudadano__nombre="Juan", dispositivo=cis)
nora = Ciudadano.objects.get(nombre="Nora")
hugo_per = Ciudadano.objects.get(nombre="Hugo")
sofia_per = Ciudadano.objects.get(nombre="Sofía")
plaza_libre = Plaza.objects.get(sector__dispositivo=cis, codigo="V-05")
plaza_res = Plaza.objects.get(sector__dispositivo=cis, codigo="V-04")
sec_v = Sector.objects.get(dispositivo=cis, nombre="Varones")
entrada = EntradaBitacora.objects.filter(dispositivo=cis, tipo="INCIDENTE").first()
insp_real = InspeccionEdificio.objects.filter(estado="REALIZADA").first()
insp_asig = InspeccionEdificio.objects.filter(estado="ASIGNADA").first()
from users.models import User as _U  # noqa
from django.contrib.auth.models import Group

rol_op = Group.objects.get(name="Dispositivos — Operador")

pk = cis.pk
D = "dispositivos:"
PAGES = [
    # nombre, url, descripcion, template (vacío = se detecta)
    ("01-instituciones-listado", reverse(D + "lista"), "Listado de instituciones (dispositivos)"),
    ("02-institucion-datos", reverse(D + "detalle", args=[pk]), "Detalle de la institución, solapa Datos"),
    (
        "03-institucion-estadias",
        reverse(D + "detalle", args=[pk]) + "?tab=estadias",
        "Detalle de la institución, solapa Estadías (alojados)",
    ),
    (
        "04-institucion-equipo",
        reverse(D + "detalle", args=[pk]) + "?tab=equipo",
        "Detalle de la institución, solapa Equipo",
    ),
    (
        "05-institucion-historial",
        reverse(D + "detalle", args=[pk]) + "?tab=historial",
        "Detalle de la institución, solapa Historial",
    ),
    ("06-institucion-editar", reverse(D + "editar", args=[pk]), "Edición del legajo de la institución"),
    ("07-institucion-nueva", reverse(D + "crear"), "Alta de una institución"),
    ("08-ingreso-paso1-persona", reverse(D + "ingreso_persona", args=[pk]), "Asistente de ingreso, paso 1: persona"),
    ("11-estadia-ficha", reverse(D + "estadia_detalle", args=[pk, ana.pk]), "Detalle de una estadía, solapa Ficha"),
    (
        "12-estadia-movimientos",
        reverse(D + "estadia_detalle", args=[pk, juan.pk]) + "?tab=movimientos",
        "Detalle de una estadía, solapa Movimientos (con cambio de plaza)",
    ),
    (
        "13-estadia-novedades",
        reverse(D + "estadia_detalle", args=[pk, ana.pk]) + "?tab=novedades",
        "Detalle de una estadía, solapa Novedades",
    ),
    (
        "14-estadias-modal-egreso",
        reverse(D + "detalle", args=[pk]) + f"?tab=estadias&egreso={ana.pk}",
        "Solapa Estadías con el modal de egreso abierto (si lo abre por querystring)",
    ),
    (
        "15-estadias-modal-cambio-plaza",
        reverse(D + "detalle", args=[pk]) + f"?tab=estadias&cambio={ana.pk}",
        "Solapa Estadías con el modal de cambio de plaza abierto",
    ),
    ("20-bitacora-turno", reverse(D + "bitacora", args=[pk]), "Bitácora del turno en curso"),
    (
        "21-bitacora-modal-novedad",
        reverse(D + "bitacora", args=[pk]) + "?novedad=1",
        "Bitácora con el modal «Nueva novedad» abierto",
    ),
    (
        "22-bitacora-modal-turnos",
        reverse(D + "bitacora", args=[pk]) + "?turnos=1",
        "Bitácora con el modal de configuración de turnos",
    ),
    (
        "23-bitacora-entrada",
        reverse(D + "bitacora_entrada", args=[pk, entrada.pk]),
        "Detalle de una novedad de la bitácora",
    ),
    ("24-bitacora-dia-anterior", reverse(D + "bitacora", args=[pk]) + "?fecha=2026-12-01", "Bitácora del día anterior"),
    ("30-sectores-plazas", reverse(D + "sectores", args=[pk]), "Sectores y plazas (mapa de plazas) de la institución"),
    (
        "31-sectores-modal-plaza",
        reverse(D + "sectores", args=[pk]) + f"?plaza={plaza_libre.pk}",
        "Mapa de plazas con el modal de acciones de una plaza libre",
    ),
    (
        "32-sectores-modal-plaza-reservada",
        reverse(D + "sectores", args=[pk]) + f"?plaza={plaza_res.pk}",
        "Mapa de plazas con el modal de una plaza reservada",
    ),
    (
        "33-sectores-modal-editar-sector",
        reverse(D + "sectores", args=[pk]) + f"?sector={sec_v.pk}",
        "Sectores y plazas con el modal de editar sector",
    ),
    (
        "34-sectores-inactivos",
        reverse(D + "sectores", args=[pk]) + "?inactivos=1",
        "Sectores y plazas con los inactivos",
    ),
    ("40-edificios-listado", reverse(D + "edificios"), "Listado de edificios"),
    ("41-edificio-detalle", reverse(D + "edificio_detalle", args=[e_cis.pk]), "Detalle (ficha) de un edificio"),
    (
        "42-edificio-operativo-sectores",
        reverse(D + "edificio_operativo", args=[pk, e_cis.pk]),
        "Página operativa del edificio dentro de la institución, solapa Sectores",
    ),
    (
        "43-edificio-operativo-estadias",
        reverse(D + "edificio_operativo", args=[pk, e_cis.pk]) + "?tab=estadias",
        "Página operativa del edificio, solapa Estadías",
    ),
    (
        "44-edificio-operativo-kits",
        reverse(D + "edificio_operativo", args=[pk, e_cis.pk]) + "?tab=kits",
        "Página operativa del edificio, solapa Kits",
    ),
    (
        "45-edificio-operativo-stock",
        reverse(D + "edificio_operativo", args=[pk, e_cis.pk]) + "?tab=stock",
        "Página operativa del edificio, solapa Stock",
    ),
    (
        "46-edificio-operativo-equipo",
        reverse(D + "edificio_operativo", args=[pk, e_cis.pk]) + "?tab=equipo",
        "Página operativa del edificio, solapa Equipo",
    ),
    (
        "47-edificio-operativo-edilicio",
        reverse(D + "edificio_operativo", args=[pk, e_cis.pk]) + "?tab=edilicio",
        "Página operativa del edificio, solapa Edilicio",
    ),
    (
        "48-edificio-operativo-historial",
        reverse(D + "edificio_operativo", args=[pk, e_cis.pk]) + "?tab=historial",
        "Página operativa del edificio, solapa Historial",
    ),
    (
        "49-stock-movimientos",
        reverse(D + "stock_movimientos", args=[pk, e_cis.pk]),
        "Movimientos de stock del edificio",
    ),
    ("50-relevamientos-listado", reverse(D + "relevamientos"), "Listado de relevamientos edilicios"),
    (
        "51-relevamiento-informe",
        reverse(D + "relevamiento_informe", args=[insp_real.pk]),
        "Informe de un relevamiento realizado (criticidad, fotos)",
    ),
    (
        "53-relevamientos-modal-asignar",
        reverse(D + "relevamientos") + "?nuevo=1",
        "Listado de relevamientos con el modal «Nuevo relevamiento» abierto",
    ),
    (
        "54-relevamientos-modal-reasignar",
        reverse(D + "relevamientos") + f"?reasignar={insp_asig.pk}",
        "Listado de relevamientos con el modal de reasignar",
    ),
    (
        "55-relevamientos-modal-cancelar",
        reverse(D + "relevamientos") + f"?cancelar={insp_asig.pk}",
        "Listado de relevamientos con el modal de cancelar",
    ),
    (
        "56-emergencia-llegadas",
        reverse(D + "emergencia_llegadas", args=[pk]),
        "Llegadas de Emergencia a la guardia del dispositivo",
    ),
    ("60-config-tipos", reverse(D + "tipos"), "Configuración: tipos de dispositivo"),
    (
        "61-config-tipo-detalle",
        reverse(D + "tipo_detalle", args=[t_cis.pk]),
        "Configuración: detalle de un tipo (formularios por momento)",
    ),
    ("62-config-tipo-nuevo", reverse(D + "tipo_crear"), "Configuración: alta de un tipo"),
    ("63-config-tipo-editar", reverse(D + "tipo_editar", args=[t_cis.pk]), "Configuración: edición de un tipo (modal)"),
    (
        "64-config-formulario-ingreso",
        reverse(D + "formulario_editor", args=[t_cis.pk, "ingreso"]),
        "Configurador del formulario de Ingreso del tipo",
    ),
    (
        "65-config-formulario-egreso",
        reverse(D + "formulario_editor", args=[t_cis.pk, "egreso"]),
        "Configurador del formulario de Egreso del tipo",
    ),
    (
        "66-config-formulario-relevamiento",
        reverse(D + "formulario_editor", args=[t_cis.pk, "relevamiento"]),
        "Configurador del formulario de Relevamiento",
    ),
    ("70-dashboard-inicio", reverse("core:inicio"), "Dashboard / inicio del backoffice"),
    ("71-roles-listado", reverse("users:roles"), "ABM de Roles: listado"),
    ("72-rol-detalle", reverse("users:rol_detalle", args=[rol_op.pk]), "ABM de Roles: detalle de un rol"),
    ("73-rol-editar", reverse("users:rol_editar", args=[rol_op.pk]), "ABM de Roles: edición (árbol de capacidades)"),
    ("74-rol-crear", reverse("users:rol_crear"), "ABM de Roles: alta"),
    ("75-ciudadano-detalle", reverse("legajos:ciudadano_detalle", args=[ana.ciudadano_id]), "Legajo del ciudadano"),
    (
        "76-ciudadano-dispositivos",
        reverse("legajos:dispositivos_ciudadano", args=[ana.ciudadano_id]),
        "Legajo del ciudadano: solapa Dispositivos (trayectoria)",
    ),
    (
        "77-ciudadano-dispositivos-egresada",
        reverse("legajos:dispositivos_ciudadano", args=[sofia_per.pk]),
        "Solapa Dispositivos de una persona con estadía egresada",
    ),
]

usuario = User.objects.get(username="coordinadora")
cliente = Client(SERVER_NAME="localhost")
cliente.force_login(usuario)
solo = sys.argv[1:]
manifiesto = []
with mock.patch("django.utils.timezone.now", return_value=NOW):
    for fila in PAGES:
        nombre, url, desc = fila
        if solo and nombre not in solo:
            continue
        try:
            r = cliente.get(url, follow=False)
        except Exception as ex:  # noqa: BLE001
            print(f"EXC  {nombre} {url} {ex!r}")
            manifiesto.append(dict(nombre=nombre, url=url, desc=desc, status="EXC", error=repr(ex)))
            continue
        tpl = ""
        if getattr(r, "templates", None):
            tpl = [t.name for t in r.templates if t.name][0]
        extra = r.get("Location", "")
        print(f"{r.status_code}  {nombre}  {url}  {tpl} {extra}")
        manifiesto.append(dict(nombre=nombre, url=url, desc=desc, status=r.status_code, template=tpl, location=extra))
        if r.status_code == 200:
            (RAW / f"{nombre}.html").write_bytes(r.content)

import re


def ocultos(r):
    h = r.content.decode()
    return {
        n: v
        for n, v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', h)
        if n != "csrfmiddlewaretoken"
    }


def guardar(nombre, url, desc, r):
    tpl = [t.name for t in r.templates if t.name][0] if getattr(r, "templates", None) else ""
    print(f"{r.status_code}  {nombre}  {url}  {tpl}")
    manifiesto.append(dict(nombre=nombre, url=url, desc=desc, status=r.status_code, template=tpl))
    if r.status_code == 200:
        (RAW / f"{nombre}.html").write_bytes(r.content)


with mock.patch("django.utils.timezone.now", return_value=NOW):
    u1 = reverse(D + "ingreso_persona", args=[pk])
    u2 = reverse(D + "ingreso_plaza", args=[pk])
    u3 = reverse(D + "ingreso_confirmar", args=[pk])
    r = cliente.post(u1, {"dni": sofia_per.dni})
    print("wizard paso1 post", r.status_code, r.get("Location", ""))
    if r.status_code == 200:
        oc = ocultos(r)
        guardar(
            "09-ingreso-paso1b-sexo", u1, "Asistente de ingreso, paso 1 con la persona encontrada o que pide el sexo", r
        )
        if "accion" in oc:
            r = cliente.post(u1, {**oc, "sexo": "F"})
            print("wizard sexo post", r.status_code, r.get("Location", ""))
    r = cliente.get(u2)
    guardar("10-ingreso-paso2-plaza", u2, "Asistente de ingreso, paso 2: elegir plaza en el mapa", r)
    r = cliente.get(f"{u2}?elegir={plaza_libre.pk}")
    if r.status_code == 200:
        guardar(
            "10b-ingreso-paso2-plaza-elegida",
            f"{u2}?elegir={plaza_libre.pk}",
            "Asistente de ingreso, paso 2 con una plaza elegida (continuar)",
            r,
        )
        r = cliente.post(u2, ocultos(r))
    r = cliente.get(u3)
    guardar(
        "10c-ingreso-paso3-confirmar",
        u3,
        "Asistente de ingreso, paso 3: confirmar y completar el formulario de ingreso",
        r,
    )

(SC / "manifiesto.json").write_text(json.dumps(manifiesto, ensure_ascii=False, indent=1), encoding="utf-8")
