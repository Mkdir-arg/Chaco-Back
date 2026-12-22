"""Nadie usa `PIL.ImageMath`: es la precondición de la excepción de CVE-2026-137940.

Pillow 13.0.0 no tiene parche para «ImageMath integer division and modulo can trigger a hardware
exception» (GHSA-rr9w-vmjp-9cg9). La excepción de `security/excepciones.toml` se sostiene en que el
módulo no se usa ni se carga. Estas pruebas la hacen verificable: si alguien lo importa, o si el
arranque de Django lo termina cargando, fallan y obligan a resolver la vulnerabilidad antes.
"""

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

RAIZ = Path(settings.BASE_DIR)
ESTE_ARCHIVO = Path(__file__).resolve()
# Con SyntaxError no hay AST: se cae a buscar el nombre en el texto.
PATRON_TEXTO = re.compile(r"\b_?[Ii]mage[Mm]ath\b")
# `PIL.ImageMath` y `PIL._imagingmath`, la extensión C con la división vulnerable.
NOMBRES = ("ImageMath", "_imagingmath")


def _contiene(texto):
    return any(nombre in texto for nombre in NOMBRES)


def _archivos_py_versionados():
    """Los `.py` que git versiona (patrón de `test_higiene_fuentes`): sin worktrees ni venvs."""
    salida = subprocess.run(["git", "ls-files", "-z", "*.py"], cwd=RAIZ, capture_output=True, check=True)
    return [RAIZ / nombre for nombre in salida.stdout.decode("utf-8").split("\0") if nombre]


def _usos_en(codigo):
    """Números de línea donde el código importa, referencia o carga por nombre `ImageMath`."""
    try:
        arbol = ast.parse(codigo)
    except SyntaxError:
        return [n for n, linea in enumerate(codigo.splitlines(), start=1) if PATRON_TEXTO.search(linea)]
    lineas = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            if any(_contiene(alias.name) for alias in nodo.names):
                lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.ImportFrom):
            if _contiene(nodo.module or "") or any(alias.name in NOMBRES for alias in nodo.names):
                lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.Attribute) and nodo.attr in NOMBRES:
            lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.Name) and nodo.id in NOMBRES:
            lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.Constant) and isinstance(nodo.value, str) and _contiene(nodo.value):
            # importlib.import_module("PIL.ImageMath"), __import__("PIL.ImageMath"), etc.
            lineas.add(nodo.lineno)
    return sorted(lineas)


class PillowImageMathTests(SimpleTestCase):
    def test_el_detector_encuentra_cada_forma_de_usarlo(self):
        casos = [
            "from PIL import ImageMath\n",
            "import PIL.ImageMath\n",
            "from PIL.ImageMath import eval\n",
            "import PIL\nPIL.ImageMath.eval('a', a=1)\n",
            "import importlib\nimportlib.import_module('PIL.ImageMath')\n",
            "__import__('PIL.ImageMath')\n",
            "from PIL import _imagingmath\n",
            "import PIL._imagingmath\n",
            "from PIL._imagingmath import abs_I\n",
            "import PIL\nPIL._imagingmath.abs_I\n",
            "importlib.import_module('PIL._imagingmath')\n",
        ]
        for codigo in casos:
            with self.subTest(codigo=codigo):
                self.assertTrue(_usos_en(codigo))
        self.assertFalse(_usos_en("# ImageMath en un comentario\nfrom PIL import Image\n"))

    def test_hay_archivos_py_versionados(self):
        """Control del andamio: con `git ls-files` vacío el test de abajo pasaría sin mirar nada."""
        self.assertGreater(len(_archivos_py_versionados()), 100)

    def test_el_repo_no_importa_imagemath(self):
        usos = []
        for ruta in _archivos_py_versionados():
            if ruta.resolve() == ESTE_ARCHIVO or not ruta.exists():
                continue
            try:
                codigo = ruta.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if not _contiene(codigo):
                continue
            usos.extend(f"{ruta.relative_to(RAIZ).as_posix()}:{n}" for n in _usos_en(codigo))
        self.assertEqual(
            usos,
            [],
            "Se usa PIL.ImageMath, vulnerable en Pillow 13.0.0 (CVE-2026-137940, GHSA-rr9w-vmjp-9cg9). "
            "La excepción de security/excepciones.toml existe solo porque nadie lo importa: "
            "sacá el uso o resolvé la vulnerabilidad. Usos: " + ", ".join(usos),
        )

    def test_el_arranque_de_django_no_carga_imagemath(self):
        # Un proceso limpio evita que otros tests oculten lo que carga el arranque real: settings, apps,
        # el árbol de URLs (importa todas las vistas) y la aplicación ASGI.
        codigo = """
import json
import os
import sys
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.urls import get_resolver
get_resolver().url_patterns
import config.asgi
import daphne.server
import channels.layers
from PIL import Image
prohibidos = ("PIL.ImageMath", "PIL._imagingmath")
print(json.dumps({"cargados": sorted(n for n in sys.modules if n in prohibidos or n.startswith(prohibidos[0] + "."))}))
"""
        resultado = subprocess.run(
            [sys.executable, "-c", codigo],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
            cwd=RAIZ,
        )
        datos = json.loads(resultado.stdout.strip().splitlines()[-1])
        self.assertEqual(
            datos["cargados"],
            [],
            "PIL.ImageMath o PIL._imagingmath se cargan al arrancar Django (CVE-2026-137940): la excepción de "
            "security/excepciones.toml ya no se sostiene.",
        )
