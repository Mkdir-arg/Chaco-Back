"""Guardas del generador: ninguna carpeta que se borra toca el repo, y la base es la SQLite de captura."""

import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]


def error_si_toca_repo(ruta: Path, opcion: str) -> str | None:
    """Mensaje de error si `ruta` (ya resuelta) es el repo, está dentro de él o lo contiene; si no, None."""
    if ruta.is_relative_to(RAIZ) or RAIZ.is_relative_to(ruta):
        return f"{opcion} no puede ser el repo, estar dentro de él ni contenerlo: {ruta}"
    return None


def exigir_sqlite_de_captura() -> None:
    """Corta si Django no quedó apuntando a la SQLite de CAPTURA_DB (llamar después de django.setup())."""
    from django.conf import settings

    base = settings.DATABASES["default"]
    esperada = os.environ.get("CAPTURA_DB")
    if not (esperada and base["ENGINE"].endswith("sqlite3") and str(base["NAME"]) == esperada):
        sys.exit(
            f"La base no es la SQLite de captura ({base['ENGINE']} {base.get('NAME')}): "
            "correr con regenerar.py, que fija DJANGO_SETTINGS_MODULE=settings_captura y CAPTURA_DB."
        )
