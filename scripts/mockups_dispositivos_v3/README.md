# Mockups de Dispositivos v3: receta de regeneración

Las 45 páginas `docs/client/mockups/dispositivos-v3/v3/*.html` se armaron a partir de capturas
del sistema real (templates y CSS/JS reales, datos ficticios). Esta carpeta regenera esas capturas.
Las páginas v3 son la fuente y se editan a mano: **nada de acá las pisa**.

## Scripts

- `regenerar.py`: corre todo en orden (base SQLite temporal, `migrate`, seed, captura, postproceso).
- `settings_captura.py`: settings del proyecto con SQLite, sin zeal y sin las claves del `.env` (Maps, reCAPTCHA).
- `_guardas.py`: ninguna carpeta que se borra (`--dir`, `--salida`) toca el repo, y seed y captura cortan si la base no es la SQLite de captura.
- `seed.py`: siembra una red ficticia (DNI `1234567x`/`7654321x`, «Calle Falsa 123», correos `example.com`).
- `capturar.py`: pide las 57 pantallas con el test Client, con reloj fijo (02/12/2026 16:20), y guarda `raw/*.html` y `manifiesto.json`.
- `postproceso.py`: reescribe `/static/` a `../assets/`, neutraliza links, saca `idle-logout.js` y `nodo-submit-guard.js`. Escribe en `--salida`, nunca en `v3/`.
- `indice_v3.py`: arma `v3/index.html` y reescribe los links de `propuesta-dispositivos-v3.md` (corre desde cualquier carpeta).

## Regenerar las capturas (PowerShell, desde la raíz del repo)

```powershell
.venv312\Scripts\python.exe scripts\mockups_dispositivos_v3\regenerar.py --dir $env:TEMP\captura_v3 --salida $env:TEMP\captura_v3\salida --con-assets
```

Sin `--dir` y `--salida` usa carpetas temporales. Las capturas quedan en `<salida>/real/*.html`
(y `<salida>/assets` con `--con-assets`; sin esa opción solo se reescriben los links). Usá el venv
`.venv312` (Django 5.2, igual que el CI).

## Armar una página v3 a partir de una captura

1. Copiá la captura a `docs/client/mockups/dispositivos-v3/v3/eN-pM.html`.
2. Agregá `<link rel="stylesheet" href="../assets/v3/v3-nuevo.css">` en el `<head>`.
3. Poné un `div.v3-nota` como primer hijo del `<body>` (título, qué cambia y link a la propuesta).
4. Marcá lo nuevo con la clase `v3-nuevo`. Usá solo clases del sistema de diseño.

## Índice y links del documento

```powershell
.venv312\Scripts\python.exe scripts\mockups_dispositivos_v3\indice_v3.py
```

Genera `v3/index.html` y reescribe los links del doc; imprime las páginas y los links rotos.

## Verificación

```powershell
.venv312\Scripts\python.exe scripts\check_docs_client.py                 # 0 hallazgos
$env:PYTEST_RUNNING = "1"; $env:DJANGO_SYNCDB_PROJECT_APPS = "True"; $env:DJANGO_SECRET_KEY = "test-key"
.venv312\Scripts\python.exe manage.py test core.tests.test_submit_guard
```

El test de la guardia recorre todo `*.html` del repo: por eso el postproceso quita `nodo-submit-guard.js`.
