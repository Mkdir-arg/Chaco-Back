"""Arma dispositivos-v3/v3/index.html y reescribe los links del doc. Corre desde cualquier carpeta."""

import html
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
RAIZ = REPO / "docs/client/mockups/dispositivos-v3"
V3 = RAIZ / "v3"
DOC = REPO / "docs/client/funcionalidades/propuesta-dispositivos-v3.md"

ETAPAS = {
    1: "Etapa 1 · Ingresos, traslados y permanencia",
    2: "Etapa 2 · Formularios, sensibilidad y bitácora",
    3: "Etapa 3 · Red de instituciones",
    4: "Etapa 4 · Legajo institucional y relevamientos",
    5: "Etapa 5 · Tableros y recordatorios",
    6: "Etapa 6 · Merenderos",
}


def clave(p):
    m = re.match(r"e(\d)-([fp])(\d+)", p.stem)
    return (int(m[1]), m[2] != "f", int(m[3]))


filas = {n: [] for n in ETAPAS}
for p in sorted(V3.glob("e*-*.html"), key=clave):
    s = p.read_text(encoding="utf-8")
    m = re.search(r'class="v3-nota"[^>]*>\s*<strong>(.*?)</strong>\s*(?:—|&mdash;)?\s*(.*?)<a ', s, re.S)
    titulo = re.sub(r"<[^>]+>", "", m[1]).replace("Versión 3 ·", "").strip() if m else p.stem
    desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m[2])).strip(" —.") if m else ""
    filas[clave(p)[0]].append((p.name, html.unescape(titulo), html.unescape(desc)))

bloques = []
for n, nombre in ETAPAS.items():
    items = "".join(
        f'<li><a href="{a}"><strong>{html.escape(t)}</strong></a><span>{html.escape(d)}.</span></li>'
        for a, t, d in filas[n]
    )
    bloques.append(f'<section id="etapa{n}"><h2>{nombre}</h2><ol>{items}</ol></section>')

pagina = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dispositivos Versión 3 · Pantallas</title>
<link href="../assets/vendor/manrope/manrope.css" rel="stylesheet">
<link rel="stylesheet" href="../assets/custom/css/chaco-tokens.css">
<style>
body{{margin:0;font-family:Manrope,sans-serif;background:#f8fafc;color:#0f172a}}
main{{max-width:960px;margin:0 auto;padding:32px 16px 64px}}
h1{{font-size:26px;margin:0 0 8px}} h2{{font-size:18px;margin:32px 0 8px;border-bottom:1px solid #e2e8f0;padding-bottom:6px}}
p.intro{{color:#475569;line-height:1.55}}
ol{{padding-left:20px}} li{{margin:6px 0;line-height:1.45}} li span{{display:block;color:#475569;font-size:14px}}
a{{color:#1d4ed8}} .marca{{outline:2px dashed #d97706;padding:0 4px;border-radius:4px}}
</style></head><body><main>
<h1>Dispositivos · Versión 3 · Pantallas</h1>
<p class="intro">Cada pantalla es una copia de la pantalla que el sistema muestra hoy, con datos de ejemplo, y con lo que agrega la Versión 3 ya incorporado.
Lo nuevo está recuadrado así: <span class="marca">Nuevo v3</span>. Los botones no funcionan: es una maqueta para ver cómo queda. Las pantallas reflejan el diseño del sistema al 02/12/2026.
El análisis de cada punto está en la <a href="../../../funcionalidades/propuesta-dispositivos-v3/">propuesta de la Versión 3</a>.</p>
{"".join(bloques)}
</main></body></html>
"""
(V3 / "index.html").write_text(pagina, encoding="utf-8")

doc = DOC.read_text(encoding="utf-8")
doc2 = re.sub(r"\.\./mockups/dispositivos-v3\.html#([a-z0-9-]+)", r"../mockups/dispositivos-v3/v3/\1.html", doc)
doc2 = doc2.replace("../mockups/dispositivos-v3.html", "../mockups/dispositivos-v3/v3/index.html")
DOC.write_text(doc2, encoding="utf-8")
total = sum(len(v) for v in filas.values())
faltan = sorted(set(re.findall(r"dispositivos-v3/v3/([a-z0-9-]+)\.html", doc2)) - {p.stem for p in V3.glob("*.html")})
print("paginas:", total, "· links rotos:", faltan)
