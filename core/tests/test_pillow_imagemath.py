"""Nadie usa `PIL.ImageMath`: es la precondición de la excepción de CVE-2026-137940.

Pillow 13.0.0 no tiene parche para «ImageMath integer division and modulo can trigger a hardware
exception» (GHSA-rr9w-vmjp-9cg9). La excepción de `security/excepciones.toml` se sostiene en que el
módulo no se usa ni se carga. Estas pruebas la hacen verificable: si alguien lo importa, o si el
arranque de Django lo termina cargando, fallan y obligan a resolver la vulnerabilidad antes.
"""

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

RAIZ = Path(settings.BASE_DIR)
ESTE_ARCHIVO = Path(__file__).resolve()
DIRECTORIOS_EXCLUIDOS = {"node_modules", "site-packages", "__pycache__", ".git"}
# Con SyntaxError no hay AST: se cae a buscar el nombre en el texto.
PATRON_TEXTO = re.compile(r"\bImageMath\b")


def _excluido(nombre):
    return nombre in DIRECTORIOS_EXCLUIDOS or nombre.startswith(".venv") or nombre.startswith("venv")


def _archivos_py():
    for carpeta, subcarpetas, archivos in os.walk(RAIZ):
        relativa = Path(carpeta).relative_to(RAIZ).as_posix()
        subcarpetas[:] = [
            d for d in subcarpetas if not _excluido(d) and f"{relativa}/{d}".lstrip("./") != ".claude/worktrees"
        ]
        for nombre in archivos:
            if nombre.endswith(".py"):
                ruta = Path(carpeta) / nombre
                if ruta.resolve() != ESTE_ARCHIVO:
                    yield ruta


def _usos_en(codigo):
    """Números de línea donde el código importa, referencia o carga por nombre `ImageMath`."""
    try:
        arbol = ast.parse(codigo)
    except SyntaxError:
        return [n for n, linea in enumerate(codigo.splitlines(), start=1) if PATRON_TEXTO.search(linea)]
    lineas = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            if any("ImageMath" in alias.name for alias in nodo.names):
                lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.ImportFrom):
            if "ImageMath" in (nodo.module or "") or any(alias.name == "ImageMath" for alias in nodo.names):
                lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.Attribute) and nodo.attr == "ImageMath":
            lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.Name) and nodo.id == "ImageMath":
            lineas.add(nodo.lineno)
        elif isinstance(nodo, ast.Constant) and isinstance(nodo.value, str) and "ImageMath" in nodo.value:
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
        ]
        for codigo in casos:
            with self.subTest(codigo=codigo):
                self.assertTrue(_usos_en(codigo))
        self.assertFalse(_usos_en("# ImageMath en un comentario\nfrom PIL import Image\n"))

    def test_el_repo_no_importa_imagemath(self):
        usos = []
        for ruta in _archivos_py():
            try:
                codigo = ruta.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if "ImageMath" not in codigo:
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
        # Un proceso limpio evita que otros tests oculten lo que carga el arranque real.
        codigo = """
import json
import os
import sys
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
import daphne.server
import channels.layers
from PIL import Image
print(json.dumps({"imagemath_cargado": any(n == "PIL.ImageMath" or n.startswith("PIL.ImageMath.") for n in sys.modules)}))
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
        self.assertFalse(
            datos["imagemath_cargado"],
            "PIL.ImageMath se carga al arrancar Django (CVE-2026-137940): la excepción de "
            "security/excepciones.toml ya no se sostiene.",
        )
