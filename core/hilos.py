"""Trabajo en segundo plano dentro del mismo proceso, sin cola de tareas."""

import threading

from django.db import connection


def en_un_hilo(funcion):
    """Corre ``funcion`` en un hilo aparte. Si el proceso se recicla, se corta: quien la lanza tiene que poder retomarla."""

    def correr():
        try:
            funcion()
        finally:
            # Django abre una conexión por hilo; sin esto queda colgada.
            connection.close()

    threading.Thread(target=correr, daemon=True).start()
