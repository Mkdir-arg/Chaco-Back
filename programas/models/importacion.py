"""Importación de personas por Excel a un relevamiento de Becas (análisis #1470, task #1471).

Una fila por archivo subido: quién lo subió, en qué quedó la validación y cuánto avanzó el alta de los casos.
Es lo que va a leer el detalle del relevamiento para mostrar el historial y el avance. La escribe
``services/validacion_importacion.py``. ``FilaImportacion`` guarda cada persona ya leída mientras espera el alta.

Va en un módulo aparte para no inflar ``models/__init__.py``, como ``stock.py``; la FK al relevamiento es por nombre.
"""

from django.contrib.auth.models import User
from django.db import models

from core.models import TimeStamped
from core.rutas_media import ruta_importacion_becas


class ImportacionRelevamiento(TimeStamped):
    """Un Excel de personas subido a un relevamiento, con su validación y su avance.

    Una sola ``EN_CURSO`` por relevamiento (RF-10). La garantía es ``clave_en_curso``, el mismo mecanismo que
    ``Estadia.clave_alojamiento``: vale el id del relevamiento mientras la importación corre y ``NULL`` en los
    demás estados, con un UNIQUE común encima. Un ``UniqueConstraint(condition=...)`` no sirve: MySQL y MariaDB
    lo descartan en silencio y la regla existiría solo en SQLite.

    Una importación interrumpida (el pod se recicló) sigue ``EN_CURSO`` y sigue bloqueando a otra, a propósito:
    una vez confirmada no se cancela, se **reanuda** la misma fila (RF-9, G-6).
    """

    class Estado(models.TextChoices):
        VALIDANDO = "VALIDANDO", "Validando"
        CON_ERRORES = "CON_ERRORES", "Con errores"
        LISTA = "LISTA", "Lista para importar"
        EN_CURSO = "EN_CURSO", "En curso"
        TERMINADA = "TERMINADA", "Terminada"

    relevamiento = models.ForeignKey(
        "programas.Relevamiento", on_delete=models.PROTECT, related_name="importaciones", verbose_name="Relevamiento"
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="importaciones_relevamiento",
        verbose_name="Importó",
    )
    # Datos personales: nombre opaco y regla propia en ``core.views.media``. Puede quedar vacío porque el Excel
    # de un intento con errores se descarta al terminar la validación (G-5).
    archivo = models.FileField(upload_to=ruta_importacion_becas, blank=True, verbose_name="Archivo")
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.VALIDANDO, verbose_name="Estado")
    # La mantiene ``save()``; un ``update(estado=...)`` que la olvide choca con la restricción de abajo.
    clave_en_curso = models.PositiveBigIntegerField(
        null=True, blank=True, editable=False, verbose_name="Clave de importación en curso"
    )
    latido = models.DateTimeField(null=True, blank=True, verbose_name="Última señal de vida")
    total_filas = models.PositiveIntegerField(default=0, verbose_name="Total de filas")
    procesadas = models.PositiveIntegerField(default=0, verbose_name="Filas procesadas")
    cupo_ampliado = models.PositiveIntegerField(default=0, verbose_name="Lugares que se sumaron al cupo")
    errores = models.JSONField(default=list, blank=True, verbose_name="Errores")
    advertencias = models.JSONField(default=list, blank=True, verbose_name="Advertencias")
    terminada_en = models.DateTimeField(null=True, blank=True, verbose_name="Terminada el")

    class Meta:
        verbose_name = "Importación a un relevamiento"
        verbose_name_plural = "Importaciones a relevamientos"
        ordering = ["-creado", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["clave_en_curso"], name="importacion_una_en_curso"),
            # El ``isnull=False`` no sobra: con la clave en NULL la comparación da NULL, y un CHECK que da NULL pasa.
            models.CheckConstraint(
                condition=models.Q(
                    estado="EN_CURSO", clave_en_curso__isnull=False, clave_en_curso=models.F("relevamiento_id")
                )
                | (~models.Q(estado="EN_CURSO") & models.Q(clave_en_curso__isnull=True)),
                name="importacion_clave_coherente",
            ),
        ]

    def __str__(self):
        return f"Importación {self.pk} · {self.get_estado_display()} · {self.procesadas}/{self.total_filas}"

    def save(self, *args, **kwargs):
        self.clave_en_curso = self.relevamiento_id if self.estado == self.Estado.EN_CURSO else None
        campos = kwargs.get("update_fields")
        if campos is not None and "estado" in campos:
            kwargs["update_fields"] = {*campos, "clave_en_curso"}
        super().save(*args, **kwargs)


class FilaImportacion(TimeStamped):
    """Una persona del Excel ya validada, a la espera de que se cree su caso (#1473).

    La identidad se consulta a Base de Personas al validar, fuera de cualquier lock, y se guarda acá para que el
    alta no salga a la red (E-2). Va en una tabla y no en un JSON de la importación para que el alta lea de a
    lotes y para que el historial no cargue los datos de todas las personas.

    ``formulario`` es el caso que se creó con ella, en la misma transacción: al reanudar, las que lo tienen no se
    vuelven a crear.

    Se borra al terminar, después de mandar el comprobante, o cuando otra subida reemplaza a una sin confirmar:
    son datos personales, sin uso después.
    """

    importacion = models.ForeignKey(
        ImportacionRelevamiento, on_delete=models.CASCADE, related_name="filas", verbose_name="Importación"
    )
    numero = models.PositiveIntegerField(verbose_name="Fila del Excel")
    datos = models.JSONField(verbose_name="Datos leídos")
    identidad = models.JSONField(verbose_name="Identidad resuelta")
    observaciones = models.JSONField(default=list, blank=True, verbose_name="Observaciones de la lectura")
    formulario = models.ForeignKey(
        "programas.Formulario",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="filas_importacion",
        verbose_name="Caso creado",
    )

    class Meta:
        verbose_name = "Fila de una importación"
        verbose_name_plural = "Filas de una importación"
        ordering = ["importacion", "numero"]
        constraints = [
            models.UniqueConstraint(fields=["importacion", "numero"], name="importacion_fila_unica"),
        ]

    def __str__(self):
        return f"Fila {self.numero} de la importación {self.importacion_id}"
