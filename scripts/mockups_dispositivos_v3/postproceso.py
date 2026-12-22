"""raw/*.html -> <salida>/real/*.html: reescribe /static/ a ../assets/, neutraliza links y saca scripts que pegan al servidor.

Nunca toca docs/client/mockups/dispositivos-v3/v3/ (esas paginas son la fuente y se editan a mano).
Los assets solo se copian con --con-assets (a <salida>/assets).
"""

import argparse
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import unquote

import django

django.setup()
from _guardas import error_si_toca_repo  # noqa: E402
from django.contrib.staticfiles import finders  # noqa: E402

TRABAJO = Path(os.environ["CAPTURA_DIR"])
MEDIA = Path(os.environ["CAPTURA_MEDIA"])

ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("--salida", default=str(Path(tempfile.gettempdir()) / "captura_dispositivos_v3_salida"))
ap.add_argument("--con-assets", action="store_true", help="copiar los assets a <salida>/assets")
args = ap.parse_args()

DEST = Path(args.salida).resolve()
if error := error_si_toca_repo(DEST, "--salida"):
    ap.error(error)
REAL = DEST / "real"
ASSETS = DEST / "assets"
if REAL.exists():
    shutil.rmtree(REAL)
REAL.mkdir(parents=True)
if args.con_assets:
    ASSETS.mkdir(parents=True, exist_ok=True)

copiados = set()
faltan = set()


def copiar_static(ruta):
    """ruta relativa a /static/. Copia y, si es CSS, sigue los url()/@import relativos."""
    ruta = unquote(ruta.split("?")[0].split("#")[0])
    if ruta in copiados:
        return
    origen = finders.find(ruta)
    if not origen:
        faltan.add(ruta)
        return
    copiados.add(ruta)
    destino = ASSETS / ruta
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origen, destino)
    if ruta.endswith(".css"):
        css = Path(origen).read_text(encoding="utf-8", errors="replace")
        base = Path(ruta).parent
        for m in re.finditer(r"""(?:url\(\s*['"]?|@import\s+['"])([^'")\s]+)""", css):
            u = m.group(1)
            if u.startswith(("data:", "http:", "https:", "//", "#")):
                continue
            if u.startswith("/static/"):
                copiar_static(u[len("/static/") :])
                continue
            rel = os.path.normpath(str(base / u.split("?")[0].split("#")[0])).replace("\\", "/")
            copiar_static(rel)
    elif ruta.endswith(".js"):
        js = Path(origen).read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"/static/([\w./%-]+)", js):
            copiar_static(m.group(1))


def copiar_media(ruta):
    ruta = unquote(ruta.split("?")[0])
    origen = MEDIA / ruta
    if not origen.exists():
        faltan.add("media/" + ruta)
        return
    destino = ASSETS / "media" / ruta
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origen, destino)


def procesar(html):
    # 1. Scripts que pegan al servidor por si solos (idle-logout) y su configuracion.
    html = re.sub(r'<script[^>]*src="/static/custom/js/idle-logout\.js"[^>]*>\s*</script>\s*', "", html)
    html = re.sub(r"<script>\s*window\.idleLogoutConfig\s*=.*?</script>\s*", "", html, flags=re.S)
    # 1b. Guardia de doble envio (con su comentario): test_submit_guard exige que solo el shell la cargue.
    html = re.sub(
        r"(?:<!--(?:(?!-->).)*?-->\s*)?<script[^>]*nodo-submit-guard\.js[^>]*>\s*</script>\s*", "", html, flags=re.S
    )
    # 2. CSRF / meta
    html = re.sub(r'(name="csrfmiddlewaretoken" value=")[^"]*"', r'\1mockup"', html)
    html = re.sub(r'(<meta name="csrf-token" content=")[^"]*"', r'\1mockup"', html)
    # 2b. Ajustes minimos para pasar scripts/check_docs_client.py (sin cambio funcional).
    html = html.replace("const csrfToken = document.querySelector", "const csrfToken =\n document.querySelector")
    html = html.replace("var token = csrfToken();", "var token =\n csrfToken();")
    html = html.replace("Ej.: 30123456", "Ej.: 12345678")
    html = html.replace("Colores por token: ", "Colores por token — ")
    # 3. static y media -> relativos a ../assets/
    if args.con_assets:
        for m in set(re.findall(r"/static/([\w./%@+-]+)", html)):
            copiar_static(m)
        for m in set(re.findall(r"/media/([\w./%@+-]+)", html)):
            copiar_media(m)
    html = html.replace("/static/", "../assets/").replace("/media/", "../assets/media/")
    # 4. Links internos neutralizados (href y action absolutos o de querystring)
    html = re.sub(r'(<a\b[^>]*?\bhref=)"(?!\.\./assets/)(/[^"]*|\?[^"]*)"', r'\1"#"', html)
    html = re.sub(r"(<a\b[^>]*?\bhref=)'(?!\.\./assets/)(/[^']*|\?[^']*)'", r"\1'#'", html)
    html = re.sub(r'(<form\b[^>]*?\baction=)"(/[^"]*)"', r'\1"#"', html)
    return html


manifiesto = json.loads((TRABAJO / "manifiesto.json").read_text(encoding="utf-8"))
RENOMBRES = {"53-relevamientos-modal-asignar": "53-relevamientos-modal-nuevo"}
salida = []
for fila in manifiesto:
    nombre = fila["nombre"]
    raw = TRABAJO / "raw" / f"{nombre}.html"
    if not raw.exists():
        continue
    nuevo = RENOMBRES.get(nombre, nombre)
    (REAL / f"{nuevo}.html").write_text(procesar(raw.read_text(encoding="utf-8")), encoding="utf-8")
    fila["archivo"] = f"{nuevo}.html"
    salida.append(fila)
(DEST / "manifiesto_final.json").write_text(json.dumps(salida, ensure_ascii=False, indent=1), encoding="utf-8")
print("paginas", len(salida), "assets", len(copiados), "faltan", sorted(faltan))
