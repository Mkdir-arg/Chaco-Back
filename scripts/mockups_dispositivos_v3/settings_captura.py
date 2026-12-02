"""Settings de captura: los del proyecto con SQLite en CAPTURA_DB, sin zeal y con DEBUG apagado."""

import os

from config.settings import *  # noqa: F403

INSTALLED_APPS = [a for a in INSTALLED_APPS if a != "zeal"]  # noqa: F405
MIDDLEWARE = [m for m in MIDDLEWARE if "zeal" not in m]  # noqa: F405
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": os.environ["CAPTURA_DB"]}}
ALLOWED_HOSTS = ["*"]
SECURE_SSL_REDIRECT = False
DEBUG = False
MEDIA_ROOT = os.environ.get("CAPTURA_MEDIA")
