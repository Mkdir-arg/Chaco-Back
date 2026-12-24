"""Cambio 677: lo que se copia al GitLab de ECOM no nombra herramientas internas.

No toca la red: arma repositorios de git en una carpeta temporal.
"""

import importlib.util
import io
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml
from django.conf import settings
from django.test import SimpleTestCase

RAIZ = Path(settings.BASE_DIR)
_spec = importlib.util.spec_from_file_location("espejo_ecom", RAIZ / "scripts" / "espejo_ecom.py")
espejo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(espejo)


@unittest.skipUnless(shutil.which("git"), "hace falta git")
class CopiaTests(SimpleTestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.base = Path(carpeta.name)
        self.fuente = self._repo("fuente")
        self.ecom = self._repo("ecom")
        self.padre = self._commit(self.ecom, {"app.js": "viejo"}, "build de ellos")

    def _git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout

    def _repo(self, nombre):
        repo = self.base / nombre
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        self._git(repo, "config", "user.name", "Operador")
        self._git(repo, "config", "user.email", "operador@example.com")
        return repo

    def _commit(self, repo, archivos, mensaje):
        for ruta, texto in archivos.items():
            (repo / ruta).parent.mkdir(parents=True, exist_ok=True)
            (repo / ruta).write_text(texto, encoding="utf-8")
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", mensaje)
        return self._git(repo, "rev-parse", "HEAD").strip()

    def _copiar(self, sha, mensaje="merge: alinear test"):
        return espejo.crear_commit(self.ecom, self.fuente, sha, self.padre, mensaje)

    def test_no_viajan_los_archivos_internos_ni_el_historial(self):
        self._commit(self.fuente, {"app.js": "a"}, "feat\n\nCo-Authored-By: Claude <x@anthropic.com>")
        sha = self._commit(
            self.fuente, {"app.js": "nuevo", "CLAUDE.md": "reglas", ".claude/año.json": "{}"}, "Merge claude/rama"
        )

        commit = self._copiar(sha)

        self.assertEqual(self._git(self.ecom, "ls-tree", "-r", "--name-only", commit).split(), ["app.js"])
        self.assertEqual(self._git(self.ecom, "show", f"{commit}:app.js"), "nuevo")
        self.assertEqual(self._git(self.ecom, "rev-list", f"{self.padre}..{commit}").split(), [commit])
        self.assertEqual(self._git(self.ecom, "rev-parse", f"{commit}^").strip(), self.padre)

    def test_una_mencion_en_un_archivo_frena_y_dice_cual(self):
        sha = self._commit(self.fuente, {"src/menu.js": "// lo hizo Claude"}, "feat")

        with self.assertRaisesRegex(espejo.Freno, "src/menu.js"):
            self._copiar(sha)

    def test_una_mencion_en_el_mensaje_o_en_el_autor_frena(self):
        sha = self._commit(self.fuente, {"app.js": "nuevo"}, "feat")

        with self.assertRaises(espejo.Freno):
            self._copiar(sha, "merge: rama claude/x")
        self._git(self.ecom, "config", "user.name", "Claude")
        with self.assertRaises(espejo.Freno):
            self._copiar(sha)

    def test_sin_cambios_no_crea_un_commit(self):
        sha = self._commit(self.fuente, {"app.js": "viejo", "CLAUDE.md": "reglas"}, "docs")

        self.assertIsNone(self._copiar(sha))
        args = ["commit", "--repo", str(self.ecom), "--fuente-repo", str(self.fuente), "--fuente", sha]
        with redirect_stdout(io.StringIO()) as salida, redirect_stderr(io.StringIO()):
            espejo.main([*args, "--padre", self.padre, "--mensaje", "merge"])
        self.assertEqual(salida.getvalue(), "")

    def test_el_arbol_de_produccion_se_compara_con_el_de_testing(self):
        """La copia a `main` exige el árbol que se probó en `test`."""
        sha = self._commit(self.fuente, {"app.js": "nuevo", "CLAUDE.md": "reglas"}, "feat")

        commit = self._copiar(sha)

        self.assertEqual(
            espejo.arbol_limpio(self.fuente, sha), self._git(self.ecom, "rev-parse", f"{commit}^{{tree}}").strip()
        )


class RecetasDeCopiaTests(SimpleTestCase):
    def test_ninguna_receta_pushea_sin_comprobar_el_commit(self):
        """Con `$merge` vacío, `push origin ${merge}:refs/heads/x` borra la rama de ECOM."""
        recetas = [*sorted((RAIZ / ".claude/commands").glob("pushGitLabecom*.md")), RAIZ / "docs/internal/branching.md"]
        # El push va adentro del `if` y en la misma línea: un `throw` en la anterior no lo frena si se
        # pega de a una. Las comillas importan: sin ellas, una salida vacía no se compara como texto.
        protegido = re.compile(
            r"""if \((\$LASTEXITCODE -eq 0 -and )?"\$merge" -match '\^\[0-9a-f\]\{40\}\$'\) \{ """
            r"""git -C \S+ push origin \$\{merge\}:refs/heads/(test|main) \} else \{ throw """
        )
        pushes = 0
        for receta in recetas:
            for linea in receta.read_text(encoding="utf-8").splitlines():
                if "push origin ${merge}:" in linea:
                    pushes += 1
                    self.assertRegex(linea.strip(), protegido, receta.name)
        self.assertEqual(pushes, 5)


@unittest.skipUnless(shutil.which("git") and (RAIZ / ".git").exists(), "hace falta el repositorio de git")
class ReleaseSinMencionesTests(SimpleTestCase):
    def test_el_release_no_nombra_herramientas_internas(self):
        """El fallo tiene que aparecer en el PR y no después del merge, en `Publish main`."""
        paquete = subprocess.run(["git", "archive", "HEAD"], cwd=RAIZ, check=True, capture_output=True).stdout
        with tempfile.TemporaryDirectory() as carpeta:
            with tarfile.open(fileobj=io.BytesIO(paquete)) as tar:
                tar.extractall(carpeta, filter="data")
            hallazgos = espejo.revisar_directorio(carpeta)

        self.assertEqual(hallazgos, [], "sacá la mención o marcá el archivo export-ignore en .gitattributes")

    def test_publish_main_lo_revisa_antes_de_publicar(self):
        flujo = yaml.safe_load((RAIZ / ".github/workflows/publish-main.yml").read_text(encoding="utf-8"))
        nombres = [paso.get("name") for paso in flujo["jobs"]["publish"]["steps"]]

        self.assertLess(
            nombres.index("Sin menciones a herramientas internas en el release"),
            nombres.index("Publicar snapshot en main"),
        )
