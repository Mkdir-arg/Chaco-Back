#!/usr/bin/env python
"""Prepara lo que se copia al GitLab de ECOM y frena si nombra herramientas internas.

Cambio 677. Las copias del back y de la app llevaban a ECOM el historial de GitHub y, en
la app, también los archivos internos. Desde ahora cada copia es **un solo commit** sobre
la punta de la rama de ECOM: el árbol sale de la fuente sin los archivos internos, y el
historial de GitHub no viaja. Como desciende de la punta, entra sin forzar.

    python scripts/espejo_ecom.py arbol --repo <repo> --fuente <sha>
    python scripts/espejo_ecom.py commit --repo <clon de la rama de ECOM> \
        --fuente-repo <repo> --fuente <sha> --padre <sha> --mensaje "merge: …"
    python scripts/espejo_ecom.py revisar --dir <árbol del release>

- ``arbol`` imprime el árbol filtrado: es lo que se compara contra el de ``ecom/test``
  antes de ir a producción.
- ``commit`` crea el commit en el clon y lo imprime. **No pushea nada.**
- ``revisar`` mira un directorio ya exportado; lo usa ``publish-main.yml``.

Sale con 1, nombrando cada archivo, si después de filtrar queda alguna mención.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PATRON = re.compile(rb"claude|anthropic", re.IGNORECASE)


class Freno(Exception):
    """Algo impide preparar la copia; el mensaje es para quien opera."""


def git(repo, *args, entrada=None, indice=None):
    entorno = {**os.environ, **({"GIT_INDEX_FILE": str(indice)} if indice else {})}
    corrida = subprocess.run(["git", "-C", str(repo), *args], input=entrada, capture_output=True, env=entorno)
    if corrida.returncode:
        raise Freno(f"git {args[0]}: {corrida.stderr.decode('utf-8', 'replace').strip()}")
    return corrida.stdout


def nombra(contenido):
    return bool(PATRON.search(contenido))


def arbol_limpio(repo, fuente):
    """El árbol de ``fuente`` sin las rutas internas; frena si un archivo que queda las nombra."""
    with tempfile.TemporaryDirectory() as carpeta:
        indice = Path(carpeta) / "index"
        git(repo, "read-tree", f"{fuente}^{{tree}}", indice=indice)
        rutas = git(repo, "ls-files", "-z", indice=indice).split(b"\0")
        internas = [ruta for ruta in rutas if nombra(ruta)]
        if internas:
            git(
                repo,
                "update-index",
                "-z",
                "--index-info",
                entrada=b"".join(b"0 " + b"0" * 40 + b"\t" + ruta + b"\0" for ruta in internas),
                indice=indice,
            )
        arbol = git(repo, "write-tree", indice=indice).decode().strip()

    # `git grep` sale con 1 cuando no encuentra nada, que acá es lo bueno.
    corrida = subprocess.run(
        ["git", "-C", str(repo), "grep", "-l", "-a", "-i", "-E", PATRON.pattern.decode(), arbol],
        capture_output=True,
    )
    if corrida.returncode not in (0, 1):
        raise Freno(f"git grep: {corrida.stderr.decode('utf-8', 'replace').strip()}")
    if corrida.stdout:
        archivos = [linea.split(":", 1)[1] for linea in corrida.stdout.decode("utf-8", "replace").splitlines()]
        raise Freno("estos archivos nombran herramientas internas: " + ", ".join(archivos))
    return arbol


def crear_commit(repo, fuente_repo, fuente, padre, mensaje):
    """Un commit sobre ``padre`` con el árbol limpio de ``fuente``. ``None`` si no hay nada que copiar."""
    git(repo, "fetch", "--quiet", str(Path(fuente_repo).resolve()), fuente)
    arbol = arbol_limpio(repo, fuente)
    if arbol == git(repo, "rev-parse", f"{padre}^{{tree}}").decode().strip():
        return None
    commit = git(repo, "commit-tree", arbol, "-p", padre, "-m", mensaje).decode().strip()
    # Mensaje, autor y committer: lo que se ve en el historial de ECOM.
    if nombra(git(repo, "cat-file", "commit", commit)):
        raise Freno("el mensaje o el autor del commit nombra herramientas internas")
    return commit


def revisar_directorio(directorio):
    raiz = Path(directorio)
    if not raiz.is_dir():
        raise Freno(f"no existe el directorio {directorio}")
    hallazgos = []
    for ruta in sorted(raiz.rglob("*")):
        relativa = ruta.relative_to(raiz).as_posix()
        if nombra(relativa.encode()) or (ruta.is_file() and nombra(ruta.read_bytes())):
            hallazgos.append(relativa)
    return hallazgos


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modos = parser.add_subparsers(dest="modo", required=True)
    modo_arbol = modos.add_parser("arbol")
    modo_commit = modos.add_parser("commit")
    for modo in (modo_arbol, modo_commit):
        modo.add_argument("--repo", required=True)
        modo.add_argument("--fuente", required=True)
    for opcion in ("--fuente-repo", "--padre", "--mensaje"):
        modo_commit.add_argument(opcion, required=True)
    modos.add_parser("revisar").add_argument("--dir", required=True)
    args = parser.parse_args(argv)

    try:
        if args.modo == "arbol":
            print(arbol_limpio(args.repo, args.fuente))
        elif args.modo == "commit":
            commit = crear_commit(args.repo, args.fuente_repo, args.fuente, args.padre, args.mensaje)
            if commit:
                print(commit)
            else:  # stdout queda solo para el SHA: es lo que se pushea.
                print("al día: el árbol ya es el mismo, no hay nada que copiar", file=sys.stderr)
        else:
            hallazgos = revisar_directorio(args.dir)
            for ruta in hallazgos:
                print(f"::error::{ruta} nombra herramientas internas y viajaría a ECOM")
            return 1 if hallazgos else 0
    except Freno as freno:
        print(f"FRENO: {freno}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
