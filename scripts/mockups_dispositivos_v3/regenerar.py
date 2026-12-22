"""Regenera las capturas crudas: base SQLite temporal, migrate, seed, captura y postproceso.

Uso, desde la raiz del repo:
    .venv312\\Scripts\\python.exe scripts\\mockups_dispositivos_v3\\regenerar.py [--dir DIR] [--salida DIR] [--con-assets]
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from _guardas import error_si_toca_repo

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--dir",
        default=str(Path(tempfile.gettempdir()) / "captura_dispositivos_v3"),
        help="directorio de trabajo (base, raw, media); se borra y recrea",
    )
    ap.add_argument("--salida", help="directorio de salida del postproceso (por defecto <dir>/salida)")
    ap.add_argument("--con-assets", action="store_true", help="copiar tambien los assets a <salida>/assets")
    a = ap.parse_args()
    trabajo = Path(a.dir).resolve()
    salida = Path(a.salida).resolve() if a.salida else trabajo / "salida"
    for ruta, opcion in ((trabajo, "--dir"), (salida, "--salida")):
        if error := error_si_toca_repo(ruta, opcion):
            ap.error(error)
    shutil.rmtree(trabajo, ignore_errors=True)
    (trabajo / "media").mkdir(parents=True)
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "DJANGO_SECRET_KEY": "test-key",  # nosec B105 - clave de la SQLite temporal
        "PYTEST_RUNNING": "1",
        "DJANGO_SYNCDB_PROJECT_APPS": "True",
        "DJANGO_SETTINGS_MODULE": "settings_captura",
        "PYTHONPATH": os.pathsep.join([str(AQUI), str(RAIZ)]),
        "CAPTURA_DIR": str(trabajo),
        "CAPTURA_DB": str(trabajo / "captura.sqlite3"),
        "CAPTURA_MEDIA": str(trabajo / "media"),
    }
    pasos = [
        [str(RAIZ / "manage.py"), "migrate", "--run-syncdb", "-v", "0"],
        [str(AQUI / "seed.py")],
        [str(AQUI / "capturar.py")],
        [str(AQUI / "postproceso.py"), "--salida", str(salida)] + (["--con-assets"] if a.con_assets else []),
    ]
    for paso in pasos:
        subprocess.run([sys.executable, *paso], cwd=RAIZ, env=env, check=True)
    print("Listo. Salida en", salida)


if __name__ == "__main__":
    main()
