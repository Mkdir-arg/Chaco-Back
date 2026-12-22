"""Settings de captura: los del proyecto con SQLite en CAPTURA_DB, sin zeal, con DEBUG apagado y sin claves del .env."""

import os

from config.settings import *  # noqa: F403

INSTALLED_APPS = [a for a in INSTALLED_APPS if a != "zeal"]  # noqa: F405
MIDDLEWARE = [m for m in MIDDLEWARE if "zeal" not in m]  # noqa: F405
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": os.environ["CAPTURA_DB"]}}
ALLOWED_HOSTS = ["*"]
SECURE_SSL_REDIRECT = False
DEBUG = False
MEDIA_ROOT = os.environ.get("CAPTURA_MEDIA")
# Las capturas terminan en docs/client (público): ninguna clave del .env de quien corre el generador.
GOOGLE_MAPS_API_KEY = ""
GOOGLE_MAPS_MAP_ID = ""
RECAPTCHA_SITE_KEY = ""
RECAPTCHA_SECRET_KEY = ""  # nosec B105 - se vacía a propósito, no es una clave
