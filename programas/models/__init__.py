import decimal
import json
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from core.models import TimeStamped
from core.rutas_media import (
    PREFIJO_ADJUNTO_BECAS as _PREFIJO_ADJUNTO_BECAS,  # con `_`: no son contrato de este módulo (RED-46)
)
from core.rutas_media import (
    PREFIJO_PADRON_BECAS as _PREFIJO_PADRON_BECAS,
)
from core.rutas_media import (
    nombre_opaco,
    ruta_adjunto_bitacora,
    ruta_adjunto_emergencia,
    ruta_formulario_dispositivo,
    ruta_formulario_estadia,
    ruta_foto_inspeccion,
    ruta_remito_entrega,
)
from core.validators import validar_adjunto, validar_foto
from legajos.models import Ciudadano
from programas.validadores import validar_condicion_json


def ruta_adjunto_becas(instance, filename):
    """Nombre no adivinable para los adjuntos del formulario (seguridad, 26/08/2026).

    Django conservaba el nombre original, así que el primero que subía ``dni.jpg``
    quedaba en una ruta que se adivina con un diccionario de cien entradas. Con un
    UUID el nombre deja de ser enumerable; el archivo original no aporta nada, la
    trazabilidad la da el ``AdjuntoFormulario``.

    El prefijo sale de ``core.archivos`` porque es lo que ``media_protegida`` usa
    para saber de quién es el archivo (SEC-09 etapa 2).
    """
    return f"{_PREFIJO_ADJUNTO_BECAS}{timezone.now():%Y/%m}/{nombre_opaco(filename)}"


def ruta_padron_becas(instance, filename):
    """Ídem para el Excel del padrón, que es la lista de habilitados completa."""
    return f"{_PREFIJO_PADRON_BECAS}{nombre_opaco(filename)}"


class PausableMixin(models.Model):
    pausado = models.BooleanField(default=False, db_index=True, verbose_name="Pausado")
    pausa_motivo = models.TextField(blank=True, default="", verbose_name="Motivo de la pausa")
    pausado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Pausado por",
    )
    pausado_en = models.DateTimeField(null=True, blank=True, verbose_name="Fecha de pausa")

    class Meta:
        abstract = True

    @property
    def pausa_efectiva(self):
        return self if self.pausado else None


class NoEliminadosManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(eliminado_en__isnull=True)


class EliminableMixin(models.Model):
    """Borrado lógico de la estructura de Becas (programa, segmento, subsegmento,
    convocatoria y relevamiento).

    ``objects`` es el manager por defecto y **no** devuelve lo eliminado: así lo
    eliminado desaparece de todas las pantallas, de la API de campo, del portal y de
    los procesos sin tocar cada consulta, y los managers de relación inversos
    (``programa.segmentos``) heredan el mismo filtro. ``todos`` ve también lo
    eliminado; lo usan las validaciones de unicidad, porque la fila sigue en la base.

    Ojo: el filtro del manager **no** viaja en los joins (``Count("segmentos")``,
    ``filter(segmentos__…)``); ahí hay que filtrar ``eliminado_en`` a mano. El borrado
    en cascada y sus reglas viven en ``programas.services.eliminacion``.
    """

    eliminado_en = models.DateTimeField(null=True, blank=True, db_index=True, verbose_name="Eliminado el")
    eliminado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Eliminado por",
    )

    objects = NoEliminadosManager()
    todos = models.Manager()

    class Meta:
        abstract = True

    @property
    def eliminado(self):
        return self.eliminado_en is not None


class RegistroPausa(TimeStamped):
    class Accion(models.TextChoices):
        PAUSAR = "PAUSAR", "Pausar"
        REANUDAR = "REANUDAR", "Reanudar"

    tipo_entidad = models.CharField(max_length=30, db_index=True, verbose_name="Tipo de elemento")
    objeto_id = models.PositiveBigIntegerField(db_index=True, verbose_name="ID del elemento")
    objeto_nombre = models.CharField(max_length=255, verbose_name="Elemento")
    accion = models.CharField(max_length=10, choices=Accion.choices, verbose_name="Acción")
    motivo = models.TextField(verbose_name="Motivo")
    usuario = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="registros_pausa",
        verbose_name="Usuario",
    )

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "Registro de pausa"
        verbose_name_plural = "Registros de pausa"


class Programa(TimeStamped):
    """Catálogo de programas sociales del sistema."""

    class TipoPrograma(models.TextChoices):
        ACOMPANAMIENTO_SOCIAL = "ACOMPANAMIENTO_SOCIAL", "Acompañamiento Social"
        ECONOMICO = "ECONOMICO", "Acompañamiento Económico"
        FAMILIAR = "FAMILIAR", "Acompañamiento Familiar"
        REDUCCION_DANOS = "REDUCCION_DANOS", "Reducción de Daños"
        REINSERCION_SOCIAL = "REINSERCION_SOCIAL", "Reinserción Social"
        CAPACITACION_COMUNITARIA = "CAPACITACION_COMUNITARIA", "Capacitación Comunitaria"
        BECAS = "BECAS", "Becas"
        DISPOSITIVOS = "DISPOSITIVOS", "Dispositivos"
        EMERGENCIA = "EMERGENCIA", "Emergencia"

    class Naturaleza(models.TextChoices):
        UN_SOLO_ACTO = "UN_SOLO_ACTO", "Un solo acto"
        PERSISTENTE = "PERSISTENTE", "Persistente"

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", "Borrador"
        ACTIVO = "ACTIVO", "Activo"
        SUSPENDIDO = "SUSPENDIDO", "Suspendido"
        INACTIVO = "INACTIVO", "Inactivo"

    codigo = models.CharField(max_length=50, unique=True, db_index=True, verbose_name="Código")
    nombre = models.CharField(max_length=200, unique=True, verbose_name="Nombre")
    tipo = models.CharField(max_length=50, blank=True, verbose_name="Tipo")
    descripcion = models.TextField(blank=True, verbose_name="Descripción")

    naturaleza = models.CharField(
        max_length=20,
        choices=Naturaleza.choices,
        null=True,
        blank=True,
        verbose_name="Naturaleza",
    )
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.BORRADOR,
        db_index=True,
        verbose_name="Estado",
    )
    tiene_turnos = models.BooleanField(default=False, verbose_name="Tiene turnos")
    cupo_maximo = models.PositiveIntegerField(null=True, blank=True, verbose_name="Cupo máximo")
    tiene_lista_espera = models.BooleanField(default=False, verbose_name="Tiene lista de espera")
    umbral_disponibilidad_verde = models.PositiveSmallIntegerField(
        default=20,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Disponibilidad mínima para semáforo verde (%)",
    )
    dias_actualizacion_verde = models.PositiveSmallIntegerField(
        default=15,
        validators=[MinValueValidator(0), MaxValueValidator(365)],
        verbose_name="Días máximos de actualización para verde",
    )
    dias_actualizacion_amarillo = models.PositiveSmallIntegerField(
        default=30,
        validators=[MinValueValidator(0), MaxValueValidator(365)],
        verbose_name="Días máximos de actualización para amarillo",
    )
    umbral_completitud_amarillo = models.PositiveSmallIntegerField(
        default=70,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Completitud desde la que el semáforo es amarillo (%)",
    )
    umbral_completitud_verde = models.PositiveSmallIntegerField(
        default=90,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Completitud desde la que el semáforo es verde (%)",
    )

    icono = models.CharField(
        max_length=50,
        default="folder",
        verbose_name="Ícono",
        help_text="Nombre del ícono (ej: people, assessment, school)",
    )
    color = models.CharField(
        max_length=20,
        default="#6366f1",
        verbose_name="Color",
        help_text="Color hex para la UI (ej: #6366f1)",
    )
    orden = models.PositiveIntegerField(
        default=0,
        verbose_name="Orden",
        help_text="Orden de visualización en solapas (menor = primero)",
    )

    subsecretaria = models.ForeignKey(
        "core.Subsecretaria",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Subsecretaría",
    )

    class Meta:
        verbose_name = "Programa"
        verbose_name_plural = "Programas"
        ordering = ["orden", "nombre"]
        indexes = [
            models.Index(fields=["estado", "orden"]),
        ]

    def __str__(self):
        return self.nombre

    def clean(self):
        super().clean()
        if self.dias_actualizacion_verde >= self.dias_actualizacion_amarillo:
            raise ValidationError({"dias_actualizacion_amarillo": "El umbral amarillo debe ser mayor que el verde."})
        if self.umbral_completitud_amarillo >= self.umbral_completitud_verde:
            raise ValidationError({"umbral_completitud_verde": "El umbral verde debe ser mayor que el amarillo."})


class InscripcionPrograma(TimeStamped):
    """Registro de un ciudadano en un programa social."""

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ACTIVO = "ACTIVO", "Activo"
        EN_SEGUIMIENTO = "EN_SEGUIMIENTO", "En Seguimiento"
        SUSPENDIDO = "SUSPENDIDO", "Suspendido"
        CERRADO = "CERRADO", "Cerrado"
        DADO_DE_BAJA = "DADO_DE_BAJA", "Dado de Baja"

    class ViaIngreso(models.TextChoices):
        DIRECTO = "DIRECTO", "Ingreso Directo"
        DERIVACION_INTERNA = "DERIVACION_INTERNA", "Derivación Interna"
        DERIVACION_EXTERNA = "DERIVACION_EXTERNA", "Derivación Externa"
        ESPONTANEO = "ESPONTANEO", "Espontáneo"

    ciudadano = models.ForeignKey(
        Ciudadano,
        on_delete=models.CASCADE,
        related_name="inscripciones_programas",
    )
    programa = models.ForeignKey(
        Programa,
        on_delete=models.PROTECT,
        related_name="inscripciones",
    )

    codigo = models.CharField(max_length=100, unique=True, editable=False, db_index=True)
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_index=True,
    )
    via_ingreso = models.CharField(
        max_length=30,
        choices=ViaIngreso.choices,
        default=ViaIngreso.DIRECTO,
    )
    # BEC-18: `auto_now_add` guarda `datetime.date.today()`, que es la fecha del
    # **proceso**. Los contenedores no definen `TZ`, así que corren en UTC y entre las
    # 21:00 y las 24:00 de Chaco escriben el día siguiente: la fila nace con fecha de
    # mañana y ningún contador que pregunte por «hoy» la encuentra. `default=` se
    # evalúa con el mismo `TIME_ZONE` del proyecto que usan las consultas.
    fecha_inscripcion = models.DateField(default=timezone.localdate, editable=False, db_index=True)
    fecha_inicio = models.DateField(null=True, blank=True)
    fecha_cierre = models.DateField(null=True, blank=True, db_index=True)

    responsable = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="programas_responsable",
    )

    legajo_id = models.UUIDField(null=True, blank=True)

    notas = models.TextField(blank=True)
    motivo_cierre = models.TextField(blank=True)

    class Meta:
        verbose_name = "Inscripción a Programa"
        verbose_name_plural = "Inscripciones a Programas"
        unique_together = [["ciudadano", "programa"]]
        ordering = ["-fecha_inscripcion"]
        indexes = [
            models.Index(fields=["ciudadano", "estado"]),
            models.Index(fields=["programa", "estado"]),
            models.Index(fields=["estado", "fecha_inscripcion"]),
        ]

    def __str__(self):
        return f"{self.ciudadano.nombre_completo} - {self.programa.nombre}"

    def save(self, *args, **kwargs):
        if not self.codigo:
            from datetime import datetime

            self.codigo = f"{self.programa.codigo}-{datetime.now().strftime('%Y%m%d')}-{self.ciudadano.dni}"
        super().save(*args, **kwargs)

    @property
    def esta_activo(self):
        return self.estado in ["ACTIVO", "EN_SEGUIMIENTO"]


class DerivacionPrograma(TimeStamped):
    """Derivación de un ciudadano entre programas."""

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ACEPTADA = "ACEPTADA", "Aceptada"
        RECHAZADA = "RECHAZADA", "Rechazada"
        CANCELADA = "CANCELADA", "Cancelada"

    class Urgencia(models.TextChoices):
        BAJA = "BAJA", "Baja"
        MEDIA = "MEDIA", "Media"
        ALTA = "ALTA", "Alta"

    ciudadano = models.ForeignKey(
        Ciudadano,
        on_delete=models.CASCADE,
        related_name="derivaciones_programas",
    )
    programa_origen = models.ForeignKey(
        Programa,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derivaciones_origen",
    )
    inscripcion_origen = models.ForeignKey(
        InscripcionPrograma,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derivaciones_realizadas",
    )
    programa_destino = models.ForeignKey(
        Programa,
        on_delete=models.PROTECT,
        related_name="derivaciones_destino",
    )

    motivo = models.TextField()
    urgencia = models.CharField(
        max_length=20,
        choices=Urgencia.choices,
        default=Urgencia.MEDIA,
        db_index=True,
    )
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_index=True,
    )

    derivado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="derivaciones_programas_realizadas",
    )

    respuesta = models.TextField(blank=True)
    fecha_respuesta = models.DateTimeField(null=True, blank=True)
    respondido_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derivaciones_programas_respondidas",
    )
    inscripcion_creada = models.OneToOneField(
        InscripcionPrograma,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derivacion_origen",
    )

    class Meta:
        verbose_name = "Derivación entre Programas"
        verbose_name_plural = "Derivaciones entre Programas"
        ordering = ["-creado"]
        indexes = [
            models.Index(fields=["ciudadano", "estado"]),
            models.Index(fields=["programa_destino", "estado"]),
            models.Index(fields=["estado", "urgencia"]),
        ]

    def __str__(self):
        origen = self.programa_origen.nombre if self.programa_origen else "Espontáneo"
        return f"{self.ciudadano.nombre_completo}: {origen} → {self.programa_destino.nombre}"

    def aceptar(self, usuario, responsable=None):
        from django.db import transaction
        from django.utils import timezone

        from ..services.inscripciones import activar_inscripcion

        with transaction.atomic():
            self.refresh_from_db()
            if self.estado != "PENDIENTE":
                raise ValueError("Esta derivación ya fue procesada")

            # Una inscripción CERRADA, DADA DE BAJA o SUSPENDIDA ocupa la fila del
            # `unique_together`: `create` reventaba contra el índice (LEG-02). La
            # reactivación y el alta pasan por el mismo servicio.
            inscripcion = activar_inscripcion(
                self.ciudadano,
                self.programa_destino,
                via="DERIVACION_INTERNA" if self.programa_origen else "DERIVACION_EXTERNA",
                usuario=responsable or usuario,
                notas=(
                    f"Derivado desde: {self.programa_origen.nombre if self.programa_origen else 'Espontáneo'}"
                    f"\nMotivo: {self.motivo}"
                ),
            )
            self.estado = "ACEPTADA"
            self.fecha_respuesta = timezone.now()
            self.respondido_por = usuario
            self.inscripcion_creada = inscripcion
            self.save()
            return inscripcion

    def rechazar(self, usuario, motivo_rechazo):
        from django.utils import timezone

        if self.estado != "PENDIENTE":
            raise ValueError("Solo se pueden rechazar derivaciones pendientes")
        self.estado = "RECHAZADA"
        self.respuesta = motivo_rechazo
        self.fecha_respuesta = timezone.now()
        self.respondido_por = usuario
        self.save()


# ===========================================================================
# Programa Dispositivos (épica #127 / análisis #128)
# ===========================================================================


class TipoDispositivo(TimeStamped):
    """Catálogo de tipos de institución del Programa Dispositivos."""

    codigo = models.CharField(max_length=50, unique=True, db_index=True, verbose_name="Código")
    nombre = models.CharField(max_length=200, unique=True, verbose_name="Nombre")
    descripcion = models.TextField(blank=True, verbose_name="Descripción")
    maneja_camas = models.BooleanField(default=False, verbose_name="Maneja camas")
    # Reemplaza a `maneja_camas` en la v2: aquel es un si/no y acá hay tres tipos de
    # plaza. Vacío —o nulo, que es lo que ve el código viejo tras un rollback— quiere
    # decir «sin restricción declarada», no «no admite ninguna».
    tipos_plaza_admitidos = models.JSONField(
        default=list,
        blank=True,
        null=True,
        verbose_name="Tipos de plaza que admite",
    )
    plaza_obligatoria_al_ingresar = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name="Exige asignar una plaza al ingresar",
    )
    umbral_ocupacion_amarillo = models.PositiveSmallIntegerField(
        default=50,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Ocupación desde la que el semáforo es amarillo (%)",
    )
    umbral_ocupacion_rojo = models.PositiveSmallIntegerField(
        default=80,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Ocupación desde la que el semáforo es rojo (%)",
    )
    # RN-009-13: los dispositivos de protección no se dibujan en mapas ni se nombran en
    # listados por distancia o tensión; sus camas siguen sumando en los totales.
    ubicacion_reservada = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name="Ubicación reservada",
        help_text=(
            "Sus dispositivos no se muestran en mapas ni en listados por distancia o tensión. "
            "Sus camas siguen sumando en los totales."
        ),
    )
    # Análisis 010 (RN-010-01): independiente de `maneja_plazas`. `NOT NULL` con `DEFAULT` real en la base
    # (como `ubicacion_reservada`): el código viejo da de alta tipos sin conocerla.
    maneja_stock = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name="Lleva stock de insumos",
        help_text=(
            "Sus instituciones llevan stock por edificio: lo recibido de la mesa, ingresos, entregas a "
            "personas, traspasos y ajustes."
        ),
    )
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Tipo de dispositivo"
        verbose_name_plural = "Tipos de dispositivo"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    @property
    def tipos_de_plaza(self):
        """Los tipos de plaza que el tipo admite. Lista vacía = sin restricción."""

        valores = self.tipos_plaza_admitidos
        if not isinstance(valores, list):
            return []
        return [valor for valor in valores if isinstance(valor, str)]

    @property
    def maneja_plazas(self):
        """¿Las instituciones de este tipo tienen sectores y plazas, y el ingreso asigna una?"""

        return bool(self.plaza_obligatoria_al_ingresar or self.tipos_de_plaza)

    def admite_tipo_de_plaza(self, tipo):
        tipos = self.tipos_de_plaza
        return not tipos or tipo in tipos

    def clean(self):
        super().clean()
        if self.umbral_ocupacion_amarillo >= self.umbral_ocupacion_rojo:
            raise ValidationError({"umbral_ocupacion_rojo": "El umbral rojo debe ser mayor que el amarillo."})
        desconocidos = sorted(set(self.tipos_de_plaza) - set(Plaza.Tipo.values))
        if desconocidos:
            raise ValidationError({"tipos_plaza_admitidos": f"Tipos de plaza desconocidos: {', '.join(desconocidos)}."})


class Dispositivo(TimeStamped):
    """Legajo institucional de un dispositivo del Ministerio."""

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", "Borrador"
        PENDIENTE_VALIDACION = "PENDIENTE_VALIDACION", "Pendiente de validación"
        ACTIVO = "ACTIVO", "Activo"
        OBSERVADO = "OBSERVADO", "Observado"
        RECHAZADO = "RECHAZADO", "Rechazado"
        INACTIVO = "INACTIVO", "Inactivo"
        CERRADO = "CERRADO", "Cerrado"

    class Categoria(models.TextChoices):
        PUBLICO_ESTATAL = "PUBLICO_ESTATAL", "Público / Estatal"
        PRIVADO = "PRIVADO", "Privado"
        ONG = "ONG", "ONG"
        RELIGIOSO = "RELIGIOSO", "Religioso"

    class TitularidadInmueble(models.TextChoices):
        ESTADO_PROVINCIAL = "ESTADO_PROVINCIAL", "Estado provincial"
        MUNICIPIO = "MUNICIPIO", "Municipio"
        RELIGIOSA = "RELIGIOSA", "Iglesia o congregación religiosa"
        ONG = "ONG", "ONG o asociación civil"
        PARTICULAR = "PARTICULAR", "Particular (alquiler o préstamo)"
        OTRO = "OTRO", "Otro"

    class DependenciaGestion(models.TextChoices):
        MINISTERIO = "MINISTERIO", "Ministerio"
        MUNICIPIO = "MUNICIPIO", "Municipio"
        ONG = "ONG", "ONG o asociación civil"
        RELIGIOSA = "RELIGIOSA", "Iglesia o congregación religiosa"
        OTRO = "OTRO", "Otro"

    tipo = models.ForeignKey(
        TipoDispositivo,
        on_delete=models.PROTECT,
        related_name="dispositivos",
        verbose_name="Tipo de dispositivo",
    )
    codigo = models.CharField(max_length=100, unique=True, db_index=True, verbose_name="Código institucional")
    nombre = models.CharField(max_length=200, db_index=True, verbose_name="Nombre")
    # Encuadre (P3). Las columnas nacen nullable (contrato de migraciones: el código de la
    # release anterior no las conoce); `null=True` en un CharField es a propósito, para
    # distinguir «sin dato» de un valor, y la vista lo trata igual que el vacío.
    categoria = models.CharField(
        max_length=20, choices=Categoria.choices, null=True, blank=True, verbose_name="Categoría"
    )
    area_ministerio = models.ForeignKey(
        "core.Subsecretaria",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="dispositivos",
        verbose_name="Área del Ministerio",
    )
    titularidad_inmueble = models.CharField(
        max_length=20,
        choices=TitularidadInmueble.choices,
        null=True,
        blank=True,
        verbose_name="Titularidad del inmueble",
    )
    dependencia_gestion = models.CharField(
        max_length=20,
        choices=DependenciaGestion.choices,
        null=True,
        blank=True,
        verbose_name="Dependencia de la gestión",
    )
    domicilio = models.CharField(max_length=240, blank=True, verbose_name="Domicilio")
    localidad = models.CharField(max_length=120, blank=True, db_index=True, verbose_name="Localidad")
    latitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    responsable_nombre = models.CharField(max_length=200, blank=True, verbose_name="Responsable")
    responsable_documento = models.CharField(max_length=20, blank=True, verbose_name="DNI/CUIT del responsable")
    contacto_telefono = models.CharField(max_length=40, blank=True, verbose_name="Teléfono")
    contacto_email = models.EmailField(blank=True, verbose_name="Email")
    horarios = models.TextField(blank=True, verbose_name="Días y horarios")
    fuente_padron = models.CharField(max_length=240, blank=True, verbose_name="Fuente del padrón")
    fecha_padron = models.DateField(null=True, blank=True, verbose_name="Fecha de referencia del padrón")
    responsable_padron = models.CharField(max_length=200, blank=True, verbose_name="Responsable de la carga del padrón")
    camas_totales = models.PositiveIntegerField(default=0, verbose_name="Camas/plazas totales")
    estado = models.CharField(
        max_length=30,
        choices=Estado.choices,
        default=Estado.BORRADOR,
        db_index=True,
        verbose_name="Estado",
    )

    class Meta:
        verbose_name = "Dispositivo"
        verbose_name_plural = "Dispositivos"
        ordering = ["nombre"]
        indexes = [
            models.Index(fields=["tipo", "estado"]),
            models.Index(fields=["nombre", "estado"]),
            models.Index(fields=["nombre", "localidad"]),
        ]

    def __str__(self):
        return f"{self.codigo} · {self.nombre}"


class HorarioDispositivo(TimeStamped):
    """Una franja de atención del dispositivo: un día de la semana, desde y hasta (P3).

    Un día puede tener varias franjas («lunes 9 a 12 y 13 a 18»). Que no se superpongan y
    que el inicio sea anterior al fin **no** lo dice el esquema: lo sostiene
    `programas.services.horarios_dispositivo`, que reemplaza el conjunto entero dentro del
    guardado del legajo. `Dispositivo.horarios` queda como el resumen en texto de estas
    franjas, que es lo que leen P4 y el padrón.
    """

    class Dia(models.IntegerChoices):
        LUNES = 1, "Lunes"
        MARTES = 2, "Martes"
        MIERCOLES = 3, "Miércoles"
        JUEVES = 4, "Jueves"
        VIERNES = 5, "Viernes"
        SABADO = 6, "Sábado"
        DOMINGO = 7, "Domingo"

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.CASCADE,
        related_name="franjas_horarias",
        verbose_name="Dispositivo",
    )
    dia = models.PositiveSmallIntegerField(choices=Dia.choices, verbose_name="Día")
    hora_desde = models.TimeField(verbose_name="Desde")
    hora_hasta = models.TimeField(verbose_name="Hasta")

    class Meta:
        verbose_name = "Franja horaria del dispositivo"
        verbose_name_plural = "Franjas horarias del dispositivo"
        # Por `dispositivo_id`: ver el comentario del ordering de Sector.
        ordering = ["dispositivo_id", "dia", "hora_desde"]

    def __str__(self):
        return f"{self.get_dia_display()} {self.hora_desde:%H:%M}–{self.hora_hasta:%H:%M}"


class AsignacionDispositivo(TimeStamped):
    """Alcance fino de un rol sobre un dispositivo concreto (vía vieja, retirada).

    Ya no se lee ni se escribe desde esta release: el alcance lo da el Equipo
    (``MiembroEquipoDispositivo``). El modelo y la tabla quedan hasta el DeleteModel de dos
    releases después (expand/contract).
    """

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.CASCADE,
        related_name="asignaciones_roles",
        verbose_name="Dispositivo",
    )
    rol = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="asignaciones_dispositivos",
        verbose_name="Rol",
    )
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Asignación a dispositivo"
        verbose_name_plural = "Asignaciones a dispositivos"
        ordering = ["dispositivo", "rol"]
        constraints = [
            models.UniqueConstraint(
                fields=["dispositivo", "rol"],
                name="asignacion_dispositivo_unica_por_rol",
            )
        ]

    def __str__(self):
        return f"{self.rol} → {self.dispositivo}"


class MiembroEquipoDispositivo(TimeStamped):
    """Una persona del Equipo de un dispositivo, con el rol con el que trabaja ahí (Cambio 410).

    Es el alcance fino por **persona**: varias filas por dispositivo, y una misma persona puede
    estar con roles distintos en dispositivos distintos. La baja es ``activo=False`` (volver a
    sumarla reactiva la fila). ``es_responsable`` marca a quienes arman el Equipo.

    ``alcance`` y ``edificios`` (alcance por edificio, PR 1: solo los datos, ninguna regla los lee todavía):
    ``alcance`` NULL equivale a ``INSTITUCION`` (todas las filas existentes) y ``edificios`` solo
    tiene sentido con ``EDIFICIOS``. ``tipo_contratacion`` es del puesto (la fila), no del perfil de la
    persona; NULL se muestra como «Sin dato».
    """

    class Alcance(models.TextChoices):
        INSTITUCION = "INSTITUCION", "Toda la institución"
        EDIFICIOS = "EDIFICIOS", "Edificios"

    class TipoContratacion(models.TextChoices):
        BECADO = "BECADO", "Becado"
        LOCACION = "LOCACION", "Contrato de locación"
        SERVICIO = "SERVICIO", "Contrato de servicio"
        PLANTA_PERMANENTE = "PLANTA_PERMANENTE", "Planta permanente"

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.CASCADE,
        related_name="equipo",
        verbose_name="Dispositivo",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="equipos_dispositivos",
        verbose_name="Persona",
    )
    rol = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="miembros_equipo_dispositivos",
        verbose_name="Rol",
    )
    es_responsable = models.BooleanField(default=False, verbose_name="Es responsable")
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")
    alcance = models.CharField(max_length=12, choices=Alcance.choices, null=True, blank=True, verbose_name="Alcance")
    edificios = models.ManyToManyField("Edificio", blank=True, related_name="miembros_equipo", verbose_name="Edificios")
    tipo_contratacion = models.CharField(
        max_length=20, choices=TipoContratacion.choices, null=True, blank=True, verbose_name="Tipo de contratación"
    )

    class Meta:
        verbose_name = "Miembro del equipo de un dispositivo"
        verbose_name_plural = "Miembros del equipo de dispositivos"
        ordering = ["dispositivo", "usuario", "rol"]
        constraints = [
            # No condicional: MySQL/MariaDB no soportan las condicionales.
            models.UniqueConstraint(
                fields=["dispositivo", "usuario", "rol"],
                name="miembro_equipo_dispositivo_unico",
            )
        ]

    def __str__(self):
        return f"{self.usuario} · {self.rol} → {self.dispositivo}"


class TrazaDispositivoQuerySet(models.QuerySet):
    """Evita vías masivas de mutación para una auditoría solo-aditiva."""

    def update(self, **kwargs):
        raise ValidationError("Las trazas de dispositivos son inmutables.")

    def delete(self):
        raise ValidationError("Las trazas de dispositivos no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de dispositivos son inmutables.")


class TrazaDispositivoManager(models.Manager.from_queryset(TrazaDispositivoQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de dispositivos son inmutables.")

    def registrar(
        self, dispositivo, usuario, accion, *, estado_anterior="", estado_nuevo="", detalle="", edificio_id=None
    ):
        """La única forma de escribir una traza: aditiva e inmutable. ``edificio_id`` atribuye la traza al edificio (Cambio 573)."""

        return self.create(
            dispositivo=dispositivo,
            usuario=usuario,
            accion=accion,
            estado_anterior=estado_anterior,
            estado_nuevo=estado_nuevo,
            detalle=detalle,
            edificio_id=edificio_id,
        )


class TrazaDispositivo(models.Model):
    """Historial inmutable de altas, cambios y validaciones del dispositivo."""

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="trazas",
        verbose_name="Dispositivo",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trazas_dispositivos",
        verbose_name="Usuario",
    )
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")
    accion = models.CharField(max_length=40, verbose_name="Acción")
    estado_anterior = models.CharField(max_length=30, blank=True, verbose_name="Estado anterior")
    estado_nuevo = models.CharField(max_length=30, blank=True, verbose_name="Estado nuevo")
    detalle = models.TextField(blank=True, verbose_name="Detalle")
    # El edificio del sector de la plaza o del sector en el momento del evento (Cambio 573): atribuye la traza sin
    # depender del nombre del sector. NULL en las anteriores (se atribuyen por el texto) y en las que no son de edificio.
    edificio = models.ForeignKey(
        "Edificio",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trazas_dispositivo",
        verbose_name="Edificio",
    )
    objects = TrazaDispositivoManager()

    class Meta:
        verbose_name = "Traza de dispositivo"
        verbose_name_plural = "Trazas de dispositivos"
        ordering = ["creado_en", "id"]
        indexes = [
            # El feed del historial cuenta y filtra por dispositivo y acción (Cambio 573): sin esto, full scan.
            models.Index(fields=["dispositivo", "accion"], name="traza_disp_dispositivo_accion"),
        ]
        base_manager_name = "objects"
        default_manager_name = "objects"

    def __str__(self):
        return f"{self.dispositivo} · {self.accion}"

    @property
    def detalle_legible(self):
        """Presenta cambios de campos sin exponer el JSON de auditoría."""

        try:
            cambios = json.loads(self.detalle)
        except (TypeError, json.JSONDecodeError):
            return self.detalle
        if not isinstance(cambios, dict):
            return self.detalle
        return " · ".join(
            f"{campo}: {valores.get('anterior', '—')} → {valores.get('nuevo', '—')}"
            for campo, valores in cambios.items()
            if isinstance(valores, dict)
        )

    @staticmethod
    def _estado_legible(estado):
        if not estado:
            return "—"
        try:
            return Dispositivo.Estado(estado).label
        except ValueError:
            return estado

    @property
    def estado_anterior_legible(self):
        return self._estado_legible(self.estado_anterior)

    @property
    def estado_nuevo_legible(self):
        return self._estado_legible(self.estado_nuevo)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Las trazas de dispositivos son inmutables.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Las trazas de dispositivos no se eliminan.")


class Edificio(TimeStamped):
    """El inmueble donde funcionan una o más instituciones (MVP v2, etapa 1).

    Es la unidad del **relevamiento edilicio**: un predio compartido se releva una vez y
    el resultado lo ven todas las instituciones que lo ocupan (decisión del PM del
    08/10/2026). Por eso la relación con `Dispositivo` es de varios a varios: el predio
    relevado en Resistencia aloja al parador, al geriátrico y a Sotai, y una misma
    institución puede ocupar más de un inmueble.

    Lo que **no** entra acá, porque es de la Versión 2 completa y no del MVP: tenencia,
    servicios, estado físico y plano.
    """

    codigo = models.CharField(max_length=50, unique=True, verbose_name="Código del edificio")
    nombre = models.CharField(max_length=200, db_index=True, verbose_name="Nombre")
    # Domicilio normalizado: `Dispositivo.domicilio` es una sola línea libre, que no se
    # puede buscar ni comparar entre instituciones del mismo predio. Acá cada parte va en
    # su campo.
    calle = models.CharField(max_length=160, blank=True, verbose_name="Calle")
    numero = models.CharField(max_length=20, blank=True, verbose_name="Número")
    piso_departamento = models.CharField(max_length=40, blank=True, verbose_name="Piso/Departamento")
    localidad = models.CharField(max_length=120, blank=True, db_index=True, verbose_name="Localidad")
    provincia = models.CharField(max_length=120, blank=True, default="Chaco", verbose_name="Provincia")
    codigo_postal = models.CharField(max_length=10, blank=True, verbose_name="Código postal")
    latitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="Latitud")
    longitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="Longitud")
    activo = models.BooleanField(default=True, verbose_name="Activo")
    # Varios a varios sin modelo intermedio: el vínculo no tiene atributos propios. Todo
    # lo que se podría colgar de él —tenencia, servicios, relevamiento— es del edificio,
    # no del par (edificio, institución).
    dispositivos = models.ManyToManyField(
        Dispositivo,
        blank=True,
        related_name="edificios",
        verbose_name="Instituciones que lo ocupan",
    )

    class Meta:
        verbose_name = "Edificio"
        verbose_name_plural = "Edificios"
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.codigo} · {self.nombre}"

    @property
    def domicilio_completo(self):
        """El domicilio normalizado en una línea, salteando las partes vacías."""

        calle_y_numero = " ".join(parte for parte in (self.calle, self.numero) if parte)
        partes = (calle_y_numero, self.piso_departamento, self.localidad, self.provincia)
        return " · ".join(parte for parte in partes if parte)


class Sector(TimeStamped):
    """La organización operativa de la institución: una habitación, un pabellón, un servicio o un turno.

    Cuelga del **dispositivo** —el edificio es el inmueble, el sector es cómo la institución
    ordena su capacidad adentro— y además **se ubica en uno de los edificios que ese
    dispositivo ocupa** (`edificio`, Cambio 429). Dos instituciones del mismo predio tienen
    sectores propios: el sector es del dispositivo, el edificio solo dice dónde está.

    `capacidad` es la cifra **declarada** —la que dice el legajo—, no la real: la
    capacidad operativa sale de contar las plazas y la deriva el servicio único de
    cálculo. Tenerlas separadas es lo que permite ver dónde el papel y el mapa no
    coinciden.
    """

    class Tipo(models.TextChoices):
        HABITACION = "HABITACION", "Habitación"
        PABELLON = "PABELLON", "Pabellón"
        SERVICIO = "SERVICIO", "Servicio"
        TURNO = "TURNO", "Turno"
        OTRO = "OTRO", "Otro"

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="sectores",
        verbose_name="Dispositivo",
    )
    # Nulo en la base (contrato de migraciones: la release vieja sigue dando de alta sectores sin
    # edificio) y obligatorio en el alta, que lo exige `programas.services.plazas`. Sale de los
    # edificios vinculados al dispositivo: un sector no puede estar en un inmueble que la
    # institución no ocupa. Un sector anterior al campo queda sin edificio hasta que un
    # administrador lo asigne (Cambio 429).
    edificio = models.ForeignKey(
        "Edificio",
        on_delete=models.PROTECT,
        related_name="sectores",
        null=True,
        blank=True,
        verbose_name="Edificio",
    )
    nombre = models.CharField(max_length=120, verbose_name="Nombre")
    tipo = models.CharField(
        max_length=20,
        choices=Tipo.choices,
        default=Tipo.OTRO,
        verbose_name="Tipo de sector",
    )
    perfil = models.CharField(max_length=120, blank=True, verbose_name="Perfil de la población")
    capacidad = models.PositiveIntegerField(default=0, verbose_name="Capacidad declarada")
    condiciones_uso = models.TextField(blank=True, verbose_name="Condiciones de uso")
    activo = models.BooleanField(default=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Sector"
        verbose_name_plural = "Sectores"
        # Por `dispositivo_id`, no por `dispositivo`: ordenar por la FK hace que Django
        # use el `Meta.ordering` del modelo relacionado y encadene JOINs (Plaza ->
        # Sector -> Dispositivo), con lo que cada listado paga dos JOIN de mas y termina
        # ordenado por el nombre del dispositivo, que nadie pidio.
        ordering = ["dispositivo_id", "nombre"]
        # El nombre es unico solo entre los sectores ACTIVOS del dispositivo: uno dado de baja libera
        # el suyo. MySQL y MariaDB no tienen UNIQUE condicional (Django descarta la `condition` en
        # silencio y SQLite si la crea), asi que la regla vive en `programas.services.plazas`
        # (`_exigir_nombre_libre`), bajo el bloqueo de la fila del dispositivo.
        indexes = [models.Index(fields=["dispositivo", "activo"])]

    def __str__(self):
        return f"{self.dispositivo.codigo} · {self.nombre}"


class PlazaActivaManager(models.Manager):
    """El manager por defecto de `Plaza`: solo las plazas activas (Cambio 479).

    Una plaza dada de baja no existe para la operación —mapa, censo, ingreso, reservas,
    Emergencia—, así que se la saca en el manager y no en cada consulta: una lectura que se
    olvidara del filtro la volvería a ofrecer para alojar. Lo que sí la necesita (la unicidad
    del código, la lista de bajas, la reactivación, el admin) usa `Plaza.todas`. Las relaciones
    hacia la plaza (`estadia.plaza`, `movimiento.plaza_origen`) van por el manager base, que no
    filtra: la historia sigue viendo la plaza dada de baja.
    """

    def get_queryset(self):
        return super().get_queryset().filter(activa=True)


class Plaza(TimeStamped):
    """La unidad de capacidad dentro del sector: una cama, un cupo o un turno.

    **El estado que se guarda es el operativo —en servicio o fuera de servicio con su
    motivo—, que es lo único que alguien decide.** La ocupación no se tipea: ocupada,
    reservada y prestada se derivan de las estadías y sus movimientos, y las calcula el
    servicio único de cálculo de la etapa 1 (F5 del mockup: «todo lo numérico es
    derivado»). Guardar acá un estado «OCUPADA» sería un segundo origen de verdad, que se
    desincroniza con el primer egreso que falle a mitad de camino.
    """

    class Tipo(models.TextChoices):
        CAMA = "CAMA", "Cama"
        CUPO = "CUPO", "Cupo"
        TURNO = "TURNO", "Turno"

    class Estado(models.TextChoices):
        OPERATIVA = "OPERATIVA", "Operativa"
        FUERA_SERVICIO = "FUERA_SERVICIO", "Fuera de servicio"

    sector = models.ForeignKey(
        Sector,
        on_delete=models.PROTECT,
        related_name="plazas",
        verbose_name="Sector",
    )
    codigo = models.CharField(max_length=50, verbose_name="Código")
    tipo = models.CharField(
        max_length=10,
        choices=Tipo.choices,
        default=Tipo.CAMA,
        verbose_name="Tipo de plaza",
    )
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.OPERATIVA,
        verbose_name="Estado operativo",
    )
    motivo_fuera_servicio = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="Motivo del fuera de servicio",
    )
    # Baja lógica (Cambio 479): la plaza desmantelada sale del mapa y del total sin perder su
    # historia. Con estadías y movimientos que la apuntan con `PROTECT`, borrarla no es opción.
    activa = models.BooleanField(default=True, db_default=True, verbose_name="Activa")

    objects = PlazaActivaManager()
    todas = models.Manager()

    class Meta:
        verbose_name = "Plaza"
        verbose_name_plural = "Plazas"
        # Por `sector_id`: ver el comentario del ordering de Sector.
        ordering = ["sector_id", "codigo"]
        constraints = [
            models.UniqueConstraint(fields=["sector", "codigo"], name="plaza_codigo_unico_por_sector"),
            models.CheckConstraint(
                condition=~models.Q(estado="FUERA_SERVICIO") | ~models.Q(motivo_fuera_servicio=""),
                name="plaza_fuera_de_servicio_con_motivo",
            ),
        ]
        indexes = [models.Index(fields=["sector", "estado"])]

    def __str__(self):
        return f"{self.sector} · {self.codigo}"

    @property
    def operativa(self):
        return self.estado == self.Estado.OPERATIVA

    def clean(self):
        super().clean()
        if self.estado == self.Estado.FUERA_SERVICIO and not self.motivo_fuera_servicio.strip():
            raise ValidationError({"motivo_fuera_servicio": "Sacar una plaza de servicio exige un motivo."})
        tipo_dispositivo = self.sector.dispositivo.tipo if self.sector_id else None
        if tipo_dispositivo is not None and not tipo_dispositivo.admite_tipo_de_plaza(self.tipo):
            raise ValidationError(
                {"tipo": f"El tipo «{tipo_dispositivo.nombre}» no admite plazas de tipo {self.get_tipo_display()}."}
            )


class MotivoEgreso(TimeStamped):
    """Catálogo de motivos de egreso de una estadía (MVP v2, etapa 2 · #691).

    Lo administra el Ministerio desde el admin de Django: ampliar la lista, renombrar un
    motivo o darlo de baja no toca código. Los motivos **no se borran**: una estadía
    egresada los apunta con `PROTECT` y el historial no puede perder su razón, así que
    sacar uno de circulación es `activo=False`. Las opciones concretas las define el
    Ministerio; la migración solo siembra las que el mockup nombra.
    """

    codigo = models.SlugField(max_length=50, unique=True, verbose_name="Código")
    nombre = models.CharField(max_length=200, unique=True, verbose_name="Nombre")
    orden = models.PositiveSmallIntegerField(default=0, verbose_name="Orden")
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Motivo de egreso"
        verbose_name_plural = "Motivos de egreso"
        ordering = ["orden", "nombre"]

    def __str__(self):
        return self.nombre


class EstadiaQuerySet(models.QuerySet):
    """Las dos preguntas que el resto del circuito le hace a la estadía."""

    def activas(self):
        return self.filter(estado=Estadia.Estado.ACTIVA)

    def de_la_red(self, clave_alojamiento):
        """La estadía abierta de una persona, mire quien mire. Ver `Estadia.clave_alojamiento`."""

        return self.filter(clave_alojamiento=clave_alojamiento)


class Estadia(TimeStamped):
    """La permanencia de una persona en un dispositivo (MVP v2, etapa 2 · #689).

    Reemplaza el circuito de estadías de la versión 1. Guarda lo que alguien decide
    —quién, dónde, en qué plaza, desde cuándo y hasta cuándo— y nada derivado:
    las cifras de ocupación las calcula `programas.services.ocupacion`, que es el único origen.

    La clave de alojamiento
    -----------------------

    `clave_alojamiento` es el mecanismo que permite preguntar si una persona ya está
    alojada **en cualquier dispositivo de la red**, no solo en el que se está cargando
    (criterio DIS-02 del mapeo del mockup). Vale `CIU-<id del ciudadano>` mientras la
    estadía está abierta y **`NULL` apenas egresa**, con un `UniqueConstraint` **sin
    `condition`** encima.

    Por qué así y no con un constraint condicional, que es lo que se escribiría primero:
    `UniqueConstraint(fields=["ciudadano"], condition=Q(estado="ACTIVA"))` **Django lo
    ignora en MySQL y en MariaDB**, los dos motores del proyecto. No falla, no avisa:
    `BaseDatabaseSchemaEditor._create_unique_sql` devuelve `None` cuando hay `condition`
    y `features.supports_partial_indexes` es `False`, que es el caso de MySQL. El
    constraint pasa los tests en SQLite —que sí soporta índices parciales— y **no existe
    en producción**. Con una columna anulable y un UNIQUE común la garantía es real en
    los tres motores, porque los tres tratan los `NULL` como distintos entre sí: todas
    las estadías cerradas conviven y solo puede haber una abierta por persona.

    Es un dato, no una consulta: el motor rechaza el segundo alojamiento aunque dos
    operadores de dos instituciones distintas lo intenten en el mismo milisegundo, sin
    que ninguno pueda ver al otro.

    La exclusión por plaza, en cambio, **no** tiene constraint: sale de bloquear la fila
    de la plaza con `select_for_update()` dentro de `transaction.atomic()`, y la hace
    `programas.services.estadias`. Es la misma regla por el mismo motivo, resuelta donde
    la base no llega: «una estadía activa por plaza» también se escribiría con
    `condition=` y tampoco existiría.
    """

    class Estado(models.TextChoices):
        ACTIVA = "ACTIVA", "Activa"
        EGRESADA = "EGRESADA", "Egresada"

    #: Prefijo de la clave: la columna no es un número de ciudadano, es una clave opaca.
    PREFIJO_CLAVE = "CIU"

    ciudadano = models.ForeignKey(
        Ciudadano,
        on_delete=models.PROTECT,
        related_name="estadias",
        verbose_name="Persona",
    )
    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="estadias",
        verbose_name="Dispositivo",
    )
    # Anulable porque hay tipos que no manejan plaza identificable: la exigencia la pone
    # `TipoDispositivo.plaza_obligatoria_al_ingresar`, no el esquema.
    plaza = models.ForeignKey(
        Plaza,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="estadias",
        verbose_name="Plaza",
    )
    fecha_ingreso = models.DateTimeField(verbose_name="Fecha de ingreso")
    fecha_egreso = models.DateTimeField(null=True, blank=True, verbose_name="Fecha de egreso")
    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.ACTIVA,
        verbose_name="Estado",
    )
    # `editable=False`: la deriva el servicio de ingreso y la suelta el de egreso. Que un
    # formulario la pudiera tipear convertiría la garantía de la red en un campo más.
    clave_alojamiento = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        editable=False,
        verbose_name="Clave de alojamiento",
    )
    # El motivo es `motivo`, tomado del catálogo. Este texto conserva el nombre de la
    # columna para no renombrar sobre una tabla que otra rama ya crea, pero lo que guarda
    # son las observaciones libres que acompañan al egreso.
    motivo_egreso = models.TextField(blank=True, verbose_name="Observaciones del egreso")
    motivo = models.ForeignKey(
        MotivoEgreso,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="estadias",
        verbose_name="Motivo del egreso",
    )
    destino_egreso = models.CharField(
        max_length=200,
        blank=True,
        default="",
        db_default="",
        verbose_name="Destino del egreso",
    )
    pertenencias_devueltas = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name="Pertenencias devueltas y firmadas",
    )
    ingresada_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="estadias_ingresadas",
        verbose_name="Registró el ingreso",
    )
    egresada_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="estadias_egresadas",
        verbose_name="Registró el egreso",
    )

    objects = EstadiaQuerySet.as_manager()

    class Meta:
        verbose_name = "Estadía"
        verbose_name_plural = "Estadías"
        ordering = ["-fecha_ingreso", "-id"]
        constraints = [
            # Sin `condition=`, a propósito: ver el docstring de la clase. Esta es la
            # única garantía de la verificación en toda la red que existe de verdad en
            # MySQL y en MariaDB.
            models.UniqueConstraint(fields=["clave_alojamiento"], name="estadia_clave_alojamiento_unica"),
            models.CheckConstraint(
                condition=models.Q(fecha_egreso__isnull=True) | models.Q(fecha_egreso__gte=models.F("fecha_ingreso")),
                name="estadia_egreso_no_anterior_al_ingreso",
            ),
            # Lo que mantiene honesta a la clave: abierta ⇒ con clave y sin egreso;
            # cerrada ⇒ con egreso y sin clave. Sin esto, soltar la clave sin cerrar la
            # estadía dejaría a la persona alojada e invisible para la red.
            models.CheckConstraint(
                condition=models.Q(estado="ACTIVA", fecha_egreso__isnull=True, clave_alojamiento__isnull=False)
                | models.Q(estado="EGRESADA", fecha_egreso__isnull=False, clave_alojamiento__isnull=True),
                name="estadia_estado_coherente_con_la_clave",
            ),
        ]
        indexes = [
            models.Index(fields=["dispositivo", "estado"]),
            models.Index(fields=["ciudadano", "estado"]),
            # El que usa el servicio de ocupación para contar las ocupadas por sector.
            models.Index(fields=["plaza", "estado"]),
            # El ritmo de ingresos y egresos de las últimas 6 h (E8; el tablero de Dispositivos mide
            # sus 14 días con las mismas columnas): `fecha_ingreso >= x OR fecha_egreso >= x`.
            models.Index(fields=["fecha_ingreso"], name="estadia_fecha_ingreso_idx"),
            models.Index(fields=["fecha_egreso"], name="estadia_fecha_egreso_idx"),
        ]

    def __str__(self):
        return f"{self.ciudadano.nombre_completo} · {self.dispositivo.nombre}"

    @classmethod
    def clave_para(cls, ciudadano):
        """La clave de alojamiento de una persona. Única función que la arma."""

        pk = getattr(ciudadano, "pk", ciudadano)
        if pk is None:
            raise ValueError("Una persona sin guardar no tiene clave de alojamiento.")
        return f"{cls.PREFIJO_CLAVE}-{pk}"

    @property
    def activa(self):
        return self.estado == self.Estado.ACTIVA

    def permanencia(self, momento=None):
        """Cuánto lleva —o llevó— la persona alojada. **Se calcula, no se carga** (#694).

        Va del ingreso al egreso, o hasta `momento` (por omisión, ahora) si la estadía
        sigue abierta. Sale de las mismas dos fechas que escriben los movimientos de
        ingreso y de egreso —los servicios los graban con esos instantes exactos—, así
        que la permanencia y la línea de tiempo no pueden decir cosas distintas.
        """

        hasta = self.fecha_egreso or momento or timezone.now()
        return hasta - self.fecha_ingreso

    def dias_de_permanencia(self, momento=None):
        """Días **de calendario** en la hora local: del 03/09 a las 19:40 al 08/09 son 5.

        Se cuenta en Python con `localtime`, nunca con un `Trunc*` en la base: sobre un
        `DateTimeField` Django lo traduce a `CONVERT_TZ`, y en ECOM —sin tablas de zona
        horaria— devuelve `NULL` y rompe solo en producción.
        """

        hasta = self.fecha_egreso or momento or timezone.now()
        return (timezone.localtime(hasta).date() - timezone.localtime(self.fecha_ingreso).date()).days

    def clean(self):
        super().clean()
        if self.fecha_ingreso and self.fecha_egreso and self.fecha_egreso < self.fecha_ingreso:
            raise ValidationError({"fecha_egreso": "El egreso no puede ser anterior al ingreso."})
        if self.activa:
            if self.fecha_egreso:
                raise ValidationError({"fecha_egreso": "Una estadía activa no tiene fecha de egreso."})
            if not self.clave_alojamiento:
                raise ValidationError({"clave_alojamiento": "Una estadía activa necesita su clave de alojamiento."})
        else:
            if not self.fecha_egreso:
                raise ValidationError({"fecha_egreso": "Una estadía cerrada necesita su fecha de egreso."})
            if self.clave_alojamiento:
                raise ValidationError({"clave_alojamiento": "Una estadía cerrada suelta la clave de alojamiento."})
        if self.ciudadano_id and self.clave_alojamiento:
            if self.clave_alojamiento != self.clave_para(self.ciudadano_id):
                raise ValidationError({"clave_alojamiento": "La clave no corresponde a la persona de la estadía."})
        if self.plaza_id:
            if self.dispositivo_id and self.plaza.sector.dispositivo_id != self.dispositivo_id:
                raise ValidationError({"plaza": "La plaza tiene que ser del dispositivo de la estadía."})
            if self.activa and self.plaza.estado == Plaza.Estado.FUERA_SERVICIO:
                raise ValidationError({"plaza": "No se puede alojar en una plaza fuera de servicio."})
        elif self.activa and self.dispositivo_id and self.dispositivo.tipo.plaza_obligatoria_al_ingresar:
            raise ValidationError({"plaza": "Este tipo de dispositivo exige asignar una plaza al ingresar."})


class ReservaPlazaQuerySet(models.QuerySet):
    def vigentes(self, momento=None):
        """Las que sacan la plaza de la disponibilidad: ni futuras, ni vencidas, ni resueltas.

        La vigencia se evalúa **por tiempo**, no por un estado que alguien tenga que ir a
        apagar: una reserva con `hasta` pasado deja de contar sola, sin cron. La
        comparación es de instante contra instante y **no lleva ningún `Trunc*`**, que
        sobre un `DateTimeField` Django traduce a `CONVERT_TZ` y en ECOM —sin tablas de
        zona horaria— devuelve `NULL` y rompe solo en producción.
        """

        momento = momento or timezone.now()
        return self.filter(estado=ReservaPlaza.Estado.VIGENTE, desde__lte=momento).filter(
            models.Q(hasta__isnull=True) | models.Q(hasta__gte=momento)
        )

    def abiertas(self):
        """Las **sin resolver**: ``VIGENTE``, venzan o no. ¿Queda algo que liberar?

        No depende del vencimiento: una reserva con el ``hasta`` pasado que nadie liberó sigue
        abierta. Es el caso de la alerta «Préstamo vencido sin liberar» de P4: la plaza ya
        cuenta como disponible y la reserva sigue ahí, así que el mapa necesita esta lectura y
        no la de `vigentes()`.
        """

        return self.filter(estado=ReservaPlaza.Estado.VIGENTE)

    def que_toman(self, momento=None):
        """Las que toman la plaza **desde ahora**: las abiertas que todavía no terminaron.

        No es `vigentes()`: esa mira un instante (¿cuenta hoy en el mapa?) y descarta las que
        todavía no empezaron. Acá la pregunta es «¿puedo dar esta plaza?», un intervalo que
        arranca ahora y no termina: una reserva con `desde` dentro de una hora no cuenta hoy,
        pero si se aloja a alguien encima, al llegar su `desde` la plaza queda ocupada **y**
        reservada (MAJOR 2 de la revisión de #802). Solo la libera haber **terminado**:
        resuelta o con `hasta` pasado.
        """

        momento = momento or timezone.now()
        return self.abiertas().filter(models.Q(hasta__isnull=True) | models.Q(hasta__gte=momento))


class ReservaPlaza(TimeStamped):
    """Una plaza tomada sin que haya nadie alojado todavía (MVP v2, etapa 2 · #689).

    Es la entidad que faltaba para que el mapa de plazas pueda derivar sus cinco estados:
    sin ella, **RESERVADA** —la plaza que se guarda para el primero de la lista de
    espera— y **PRESTADA** —la cesión de 12 o 24 h— no tienen de dónde salir, y el
    servicio de ocupación se queda con un hueco.

    No es una estadía y no se la puede modelar como tal: no hay nadie adentro, y el
    préstamo ni siquiera termina en un alojamiento en esta institución.

    La exclusión con la estadía —que una plaza no esté ocupada y reservada a la vez— la
    sostiene `programas.services.estadias` bloqueando la fila de la plaza, no un
    constraint: ver el docstring de `Estadia`.
    """

    class Tipo(models.TextChoices):
        RESERVA = "RESERVA", "Reserva"
        PRESTAMO = "PRESTAMO", "Préstamo"

    class Estado(models.TextChoices):
        VIGENTE = "VIGENTE", "Vigente"
        CONSUMIDA = "CONSUMIDA", "Consumida"
        LIBERADA = "LIBERADA", "Liberada"

    plaza = models.ForeignKey(
        Plaza,
        on_delete=models.PROTECT,
        related_name="reservas",
        verbose_name="Plaza",
    )
    ciudadano = models.ForeignKey(
        Ciudadano,
        on_delete=models.PROTECT,
        related_name="reservas_de_plaza",
        verbose_name="Persona",
    )
    tipo = models.CharField(
        max_length=10,
        choices=Tipo.choices,
        default=Tipo.RESERVA,
        verbose_name="Tipo",
    )
    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.VIGENTE,
        verbose_name="Estado",
    )
    desde = models.DateTimeField(verbose_name="Desde")
    # Anulable solo para la reserva: un préstamo sin vencimiento es una plaza perdida, y
    # el constraint de abajo lo impide.
    hasta = models.DateTimeField(null=True, blank=True, verbose_name="Hasta")
    motivo = models.CharField(max_length=200, blank=True, verbose_name="Motivo")
    creada_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reservas_de_plaza",
        verbose_name="Registró la reserva",
    )
    # Reserva «de derivación» (Emergencia): una de las N camas que el dispositivo guardó para
    # la familia de un caso al aceptar su derivación. Con valor, la reserva **no es de la
    # persona** aunque `ciudadano` lleve al responsable del grupo: queda afuera de los caminos
    # «de la persona» (una reserva por persona, la que el ingreso consume o libera) y solo la
    # consume `reservas_derivacion.consumir_reserva_de_derivacion`. Ver
    # `programas.services.reservas_derivacion`. En `NULL` —todas las anteriores— es una reserva común.
    # No lleva índice compuesto: ver el comentario en `Meta.indexes`.
    derivacion = models.ForeignKey(
        "Derivacion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reservas",
        verbose_name="Derivación de Emergencia",
    )

    objects = ReservaPlazaQuerySet.as_manager()

    class Meta:
        verbose_name = "Reserva de plaza"
        verbose_name_plural = "Reservas de plaza"
        ordering = ["-desde", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(hasta__isnull=True) | models.Q(hasta__gt=models.F("desde")),
                name="reserva_plaza_hasta_posterior_a_desde",
            ),
            models.CheckConstraint(
                condition=models.Q(tipo="RESERVA") | models.Q(hasta__isnull=False),
                name="reserva_plaza_prestamo_con_vencimiento",
            ),
        ]
        indexes = [
            # El que usa el servicio de ocupación para contar las reservadas por sector.
            models.Index(fields=["plaza", "estado"]),
            models.Index(fields=["ciudadano", "estado"]),
            # **Sin** `(derivacion, estado)`, a propósito. Con `derivacion_id` a la izquierda
            # InnoDB lo adoptaría como índice de la FK (y borraría el implícito), y entonces
            # cada `UPDATE` de `estado` —liberar, consumir— revalidaría la FK con un lock
            # compartido sobre la fila de la **derivación**, después de la plaza y la reserva:
            # al revés del orden global de Emergencia (derivación → plazas → reservas). Liberar
            # desde el mapa una cama de una familia se cruzaría con la mesa que cancela esa
            # derivación (`ERROR 1213`). El índice implícito de la FK, de una sola columna,
            # alcanza: una derivación tiene un puñado de reservas. Lo fija
            # `test_dispositivos_reservas_derivacion.IndiceDeLaDerivacionTests`.
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} · {self.plaza}"

    def vigente(self, momento=None):
        momento = momento or timezone.now()
        if self.estado != self.Estado.VIGENTE or self.desde > momento:
            return False
        return self.hasta is None or self.hasta >= momento

    def clean(self):
        super().clean()
        if self.desde and self.hasta and self.hasta <= self.desde:
            raise ValidationError({"hasta": "El vencimiento tiene que ser posterior al inicio."})
        if self.tipo == self.Tipo.PRESTAMO and not self.hasta:
            raise ValidationError({"hasta": "Un préstamo necesita su vencimiento."})
        if self.plaza_id and self.plaza.estado == Plaza.Estado.FUERA_SERVICIO:
            raise ValidationError({"plaza": "No se puede reservar una plaza fuera de servicio."})


class MovimientoEstadiaQuerySet(models.QuerySet):
    """Solo aditivo, como `TrazaDispositivoQuerySet`: un movimiento no se corrige ni se borra."""

    def update(self, **kwargs):
        raise ValidationError("Los movimientos de una estadía son inmutables.")

    def delete(self):
        raise ValidationError("Los movimientos de una estadía no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Los movimientos de una estadía son inmutables.")

    def linea_de_tiempo(self):
        """En el orden en que pasaron. El `id` desempata dos movimientos del mismo instante."""

        return self.order_by("momento", "id")


class MovimientoEstadiaManager(models.Manager.from_queryset(MovimientoEstadiaQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Los movimientos de una estadía son inmutables.")


class MovimientoEstadia(TimeStamped):
    """Lo que le pasa a la persona mientras está alojada (MVP v2, etapa 3 · #694).

    Es la **traza por estadía** que el mapeo del mockup pedía para la línea de tiempo de
    P7 (`TrazaDispositivo` es del dispositivo, no de la persona): ingreso, cambio de
    sector o de plaza, cambio de estado y egreso, cada uno con su momento, su
    responsable y su motivo. **Inmutable**, como `TrazaDispositivo`: corregir un
    movimiento sería reescribir la historia de alguien.

    Un solo lugar
    -------------

    Los escriben únicamente los servicios de `programas.services.estadias`
    —`ingresar_persona`, `cambiar_plaza` y `egresar_persona`—, en la misma transacción
    que el cambio que registran, a través de `programas.services.movimientos`. Los de
    ingreso y egreso llevan **exactamente** `Estadia.fecha_ingreso` y
    `Estadia.fecha_egreso` como `momento`: por eso la permanencia, que se calcula de esas
    dos fechas, coincide con la línea de tiempo.

    El turno, a la espera de `Turno` (#695)
    ---------------------------------------

    No hay columna de turno. El turno es una franja horaria **configurable por
    dispositivo** (task 30), así que el de un movimiento se **deriva** de
    `(dispositivo, momento)`: no se guarda un segundo dato que pueda contradecir al
    primero, ni quedan movimientos sin turno por haberse cargado antes de que existiera
    la configuración. Por eso el movimiento lleva su propio `dispositivo` —que es el de
    la estadía y no cambia: un traslado a otra institución es otra estadía— con el
    índice `(dispositivo, momento)`, que es la consulta del censo por turno (task 31).
    Si el día de mañana el turno tuviera que congelarse —que un cambio en los horarios no
    mueva movimientos viejos de turno—, entra como FK anulable a `Turno`, sin tocar nada
    de esto.
    """

    class Tipo(models.TextChoices):
        INGRESO = "INGRESO", "Ingreso"
        CAMBIO_SECTOR = "CAMBIO_SECTOR", "Cambio de sector"
        CAMBIO_PLAZA = "CAMBIO_PLAZA", "Cambio de plaza"
        CAMBIO_ESTADO = "CAMBIO_ESTADO", "Cambio de estado"
        EGRESO = "EGRESO", "Egreso"

    #: Los dos tipos que mueven a la persona de plaza: llevan plaza de destino distinta del origen.
    TIPOS_DE_CAMBIO_DE_PLAZA = (Tipo.CAMBIO_SECTOR, Tipo.CAMBIO_PLAZA)

    estadia = models.ForeignKey(
        Estadia,
        on_delete=models.PROTECT,
        related_name="movimientos",
        verbose_name="Estadía",
    )
    # Es el de la estadía y no cambia nunca. Va repetido para el censo por turno, que
    # pregunta por dispositivo y franja horaria sin pasar por la estadía.
    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="movimientos_de_estadias",
        verbose_name="Dispositivo",
    )
    tipo = models.CharField(max_length=20, choices=Tipo.choices, verbose_name="Tipo de movimiento")
    #: Cuándo pasó, que no es cuándo se cargó (`creado`): un ingreso se puede registrar tarde.
    momento = models.DateTimeField(verbose_name="Momento")
    # Anulable solo por los movimientos que la migración reconstruye de estadías cargadas
    # sin responsable. Los servicios lo exigen siempre: sin usuario no hay permiso que mirar.
    responsable = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movimientos_de_estadias",
        verbose_name="Responsable",
    )
    motivo = models.TextField(blank=True, verbose_name="Motivo")
    plaza_origen = models.ForeignKey(
        Plaza,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movimientos_salientes",
        verbose_name="Plaza de origen",
    )
    plaza_destino = models.ForeignKey(
        Plaza,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movimientos_entrantes",
        verbose_name="Plaza de destino",
    )
    estado_anterior = models.CharField(max_length=10, blank=True, verbose_name="Estado anterior")
    estado_nuevo = models.CharField(max_length=10, blank=True, verbose_name="Estado nuevo")

    objects = MovimientoEstadiaManager()

    class Meta:
        verbose_name = "Movimiento de estadía"
        verbose_name_plural = "Movimientos de estadías"
        ordering = ["momento", "id"]
        base_manager_name = "objects"
        default_manager_name = "objects"
        constraints = [
            # Un cambio de sector o de plaza va a alguna plaza, y a otra.
            models.CheckConstraint(
                condition=~models.Q(tipo__in=["CAMBIO_SECTOR", "CAMBIO_PLAZA"])
                | (models.Q(plaza_destino__isnull=False) & ~models.Q(plaza_origen=models.F("plaza_destino"))),
                name="movimiento_estadia_cambio_a_otra_plaza",
            ),
        ]
        indexes = [
            # La línea de tiempo de la estadía (P7).
            models.Index(fields=["estadia", "momento"]),
            # El censo por turno: movimientos de un dispositivo en una franja horaria.
            models.Index(fields=["dispositivo", "momento"]),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} · estadía {self.estadia_id}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Los movimientos de una estadía son inmutables.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Los movimientos de una estadía no se eliminan.")


class Turno(TimeStamped):
    """Un turno de trabajo del dispositivo, con su horario (MVP v2, etapa 3 · #695).

    Lo configura cada institución: el CIS N.º 3 trabaja Mañana 06-14, Tarde 14-22 y Noche
    22-06, y otra puede tener dos turnos de doce horas o una sola guardia.

    **El turno nocturno cruza la medianoche** y se declara tal cual: `hora_hasta` menor
    que `hora_desde`. Un turno con las dos horas iguales es una guardia de 24 h. Qué
    turno rige en un momento dado y a qué **fecha operativa** pertenece —la Noche que
    empieza el lunes es del lunes aunque sea martes 03:00— lo resuelve un solo lugar:
    `programas.services.bitacora.turno_vigente`.

    Que dos turnos activos del mismo dispositivo no se superpongan **no** lo dice el
    esquema —es una regla sobre intervalos circulares que ningún constraint expresa— y la
    sostiene el servicio que los da de alta, bloqueando la fila del dispositivo.
    """

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="turnos",
        verbose_name="Dispositivo",
    )
    nombre = models.CharField(max_length=60, verbose_name="Nombre")
    hora_desde = models.TimeField(verbose_name="Desde")
    hora_hasta = models.TimeField(verbose_name="Hasta")
    orden = models.PositiveSmallIntegerField(default=0, verbose_name="Orden")
    activo = models.BooleanField(default=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Turno"
        verbose_name_plural = "Turnos"
        # Por `dispositivo_id`: ver el comentario del ordering de Sector.
        ordering = ["dispositivo_id", "orden", "hora_desde"]
        constraints = [
            models.UniqueConstraint(fields=["dispositivo", "nombre"], name="turno_nombre_unico_por_dispositivo"),
        ]

    def __str__(self):
        return f"{self.nombre} · {self.hora_desde:%H:%M}–{self.hora_hasta:%H:%M}"

    @property
    def cruza_medianoche(self):
        """El nocturno (22-06) y la guardia de 24 h terminan al día siguiente de empezar."""

        return self.hora_hasta <= self.hora_desde

    def ventana(self, fecha_operativa):
        """El intervalo `[inicio, fin)` del turno de esa fecha operativa, en hora local con zona."""

        zona = timezone.get_current_timezone()
        inicio = timezone.make_aware(datetime.combine(fecha_operativa, self.hora_desde), zona)
        dia_fin = fecha_operativa + timedelta(days=1) if self.cruza_medianoche else fecha_operativa
        fin = timezone.make_aware(datetime.combine(dia_fin, self.hora_hasta), zona)
        return inicio, fin


class AdjuntoBitacora(TimeStamped):
    """Un archivo de la bitácora del turno: el acta del incidente, la foto del daño.

    Cuelga del **dispositivo** y no de una entrada: las versiones de una entrada lo
    comparten (`EntradaBitacora.adjuntos` es varios a varios), así que corregir el texto
    no obliga a volver a subir el acta, y la versión anterior conserva los archivos que
    tenía. El dispositivo es además lo que `core.views.media` mira para decidir quién
    lo baja.
    """

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="adjuntos_bitacora",
        verbose_name="Dispositivo",
    )
    archivo = models.FileField(upload_to=ruta_adjunto_bitacora, validators=[validar_adjunto], verbose_name="Archivo")
    nombre_original = models.CharField(max_length=255, blank=True, verbose_name="Nombre original")
    subido_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="adjuntos_bitacora",
        verbose_name="Subido por",
    )

    class Meta:
        verbose_name = "Adjunto de bitácora"
        verbose_name_plural = "Adjuntos de bitácora"
        ordering = ["creado", "id"]

    def __str__(self):
        return self.nombre_original or self.archivo.name


class EntradaBitacoraQuerySet(models.QuerySet):
    """Las entradas **no se pisan**: ni `update`, ni `delete`, ni `bulk_update` en masa.

    Corregir es agregar una versión (`programas.services.bitacora.corregir_entrada`).
    """

    def update(self, **kwargs):
        raise ValidationError("Las entradas de bitácora no se modifican: se corrigen con una versión nueva.")

    def delete(self):
        raise ValidationError("Las entradas de bitácora no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las entradas de bitácora no se modifican: se corrigen con una versión nueva.")

    def vigentes(self):
        """La última versión de cada entrada: las que nadie corrigió todavía."""

        return self.filter(correccion__isnull=True)


class EntradaBitacoraManager(models.Manager.from_queryset(EntradaBitacoraQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las entradas de bitácora no se modifican: se corrigen con una versión nueva.")


class EntradaBitacora(TimeStamped):
    """Una novedad del turno (MVP v2, etapa 3 · #695). Reemplaza al parte diario.

    El parte diario era una fila por turno que el turno siguiente **sobrescribía**. Acá
    cada novedad es una fila y **nada se pisa**:

    * **Corregir es agregar.** La corrección es una fila nueva con `version` + 1 que
      apunta a la que corrige (`version_anterior`) y a la primera de la cadena
      (`entrada_original`). La anterior queda como estaba y se sigue viendo; el texto
      nunca se actualiza. El manager no ofrece `update` ni `delete`, y `save()` sobre
      una fila ya guardada falla.
    * **Dos operadores no se pisan.** `version_anterior` es uno a uno: una versión se
      corrige **una sola vez**, y la segunda corrección simultánea de la misma versión la
      rechaza la base —un `UNIQUE` común sobre una columna anulable, que existe en los
      tres motores—. El servicio además bloquea la entrada original con
      `select_for_update()`, así que el segundo espera, ve la corrección del primero y
      recibe un error que lo dice, en vez de un `IntegrityError`. `UNIQUE
      (entrada_original, version)` es la misma garantía dicha por el número de versión.
      Ninguno de los dos es un `UniqueConstraint(condition=...)`, que en MySQL y en
      MariaDB **no existe** (ver el docstring de `Estadia`).

    La **fecha operativa** se guarda y no se deriva al leer: es la del turno, no la del
    reloj —la Noche que empieza el lunes es del lunes aunque la novedad sea del martes
    03:00— y la calcula `turno_vigente` en hora local. Guardarla permite filtrar el día
    por un `DateField`, sin ningún `Trunc*` sobre `momento`, que en ECOM se vuelve
    `CONVERT_TZ` y da `NULL`.
    """

    class Tipo(models.TextChoices):
        # Las que carga el operador: «Tipos de novedad de bitácora» del mockup P14.
        GENERAL = "GENERAL", "General"
        INCIDENTE = "INCIDENTE", "Incidente"
        VISITA = "VISITA", "Visita"
        SALUD = "SALUD", "Salud"
        ALIMENTOS = "ALIMENTOS", "Alimentos"
        LIMPIEZA = "LIMPIEZA", "Limpieza"
        MANTENIMIENTO = "MANTENIMIENTO", "Mantenimiento"
        # Las que genera el sistema desde la estadía y el pase (P10: «automática»).
        INGRESO = "INGRESO", "Ingreso"
        EGRESO = "EGRESO", "Egreso"
        MOVIMIENTO = "MOVIMIENTO", "Movimiento"
        PERMISO = "PERMISO", "Permiso"
        PASE = "PASE", "Pase de guardia"

    class Origen(models.TextChoices):
        MANUAL = "MANUAL", "Manual"
        AUTOMATICA = "AUTOMATICA", "Automática"

    #: Los tipos que solo puede escribir el sistema: un operador que cargara un
    #: «Ingreso» a mano tendría una novedad que no corresponde a ninguna estadía.
    TIPOS_AUTOMATICOS = frozenset({"INGRESO", "EGRESO", "MOVIMIENTO", "PERMISO", "PASE"})

    #: Tono del badge del tipo, para la pieza `_entradas_bitacora.html`. Vive acá, con el
    #: enum del que es tabla de traducción, y no en el servicio que arma la pantalla de la
    #: bitácora: la solapa Novedades del detalle de la estadía dibuja las mismas entradas y
    #: necesita el mismo tono, y un selector no tiene por qué importar de un service para
    #: conseguirlo. Un tipo sin fila cae en el gris de la pieza.
    TONO_POR_TIPO = {
        Tipo.INCIDENTE: "danger",
        Tipo.SALUD: "warning",
        Tipo.VISITA: "info",
        Tipo.INGRESO: "success",
        Tipo.MOVIMIENTO: "info",
        Tipo.PERMISO: "warning",
        Tipo.PASE: "brand",
    }

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="entradas_bitacora",
        verbose_name="Dispositivo",
    )
    turno = models.ForeignKey(
        Turno,
        on_delete=models.PROTECT,
        related_name="entradas",
        verbose_name="Turno",
    )
    # El edificio de la novedad (Cambio 523): con alcance Edificios solo se ven las de sus edificios. NULL (las
    # anteriores, o las de un sector sin edificio) solo las ve quien tiene toda la institución.
    edificio = models.ForeignKey(
        "Edificio",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="entradas_bitacora",
        verbose_name="Edificio",
    )
    fecha_operativa = models.DateField(verbose_name="Fecha operativa")
    momento = models.DateTimeField(verbose_name="Fecha y hora")
    responsable = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="entradas_bitacora",
        verbose_name="Responsable",
    )
    tipo = models.CharField(max_length=20, choices=Tipo.choices, verbose_name="Tipo")
    origen = models.CharField(
        max_length=12,
        choices=Origen.choices,
        default=Origen.MANUAL,
        verbose_name="Origen",
    )
    # El movimiento que generó la novedad automática, y **uno a uno**: un ingreso, un
    # egreso o un cambio de plaza dejan UNA entrada y no dos. No es una comodidad de
    # lectura: es la garantía de que un reintento —el doble clic, el POST repetido, el
    # servicio llamado dos veces— no duplique la novedad en la bitácora del turno. Es un
    # UNIQUE común sobre una columna anulable (las manuales van en NULL y los NULL no
    # chocan), que existe en MySQL y en MariaDB; un `UniqueConstraint(condition=...)` no.
    movimiento = models.OneToOneField(
        MovimientoEstadia,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="entrada_bitacora",
        verbose_name="Movimiento que la generó",
    )
    texto = models.TextField(verbose_name="Texto")
    # Las estadías y no las personas sueltas: la persona involucrada en una novedad del
    # turno es alguien alojado en **este** dispositivo, y la estadía lo dice —y lo
    # acota— sin otra consulta. Lleva a la persona (`estadia.ciudadano`) y deja la
    # novedad colgando de la estadía para su línea de tiempo.
    personas = models.ManyToManyField(
        Estadia,
        blank=True,
        related_name="entradas_bitacora",
        verbose_name="Personas involucradas",
    )
    adjuntos = models.ManyToManyField(
        AdjuntoBitacora,
        blank=True,
        related_name="entradas",
        verbose_name="Adjuntos",
    )
    version = models.PositiveSmallIntegerField(default=1, verbose_name="Versión")
    entrada_original = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="correcciones",
        verbose_name="Entrada original",
    )
    version_anterior = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="correccion",
        verbose_name="Versión que corrige",
    )
    motivo_correccion = models.CharField(max_length=255, blank=True, verbose_name="Motivo de la corrección")

    objects = EntradaBitacoraManager()

    class Meta:
        verbose_name = "Entrada de bitácora"
        verbose_name_plural = "Entradas de bitácora"
        ordering = ["momento", "id"]
        base_manager_name = "objects"
        default_manager_name = "objects"
        constraints = [
            # Sin `condition=`: la versión 1 lleva `entrada_original` en NULL y los NULL no
            # chocan entre sí; desde la 2, el par es único en los tres motores.
            models.UniqueConstraint(fields=["entrada_original", "version"], name="entrada_bitacora_version_unica"),
            models.CheckConstraint(
                condition=models.Q(version=1, entrada_original__isnull=True, version_anterior__isnull=True)
                | models.Q(version__gt=1, entrada_original__isnull=False, version_anterior__isnull=False),
                name="entrada_bitacora_cadena_de_versiones",
            ),
            models.CheckConstraint(condition=~models.Q(texto=""), name="entrada_bitacora_con_texto"),
        ]
        indexes = [
            # El de la pantalla del turno y del censo: un dispositivo, un día, un turno.
            models.Index(fields=["dispositivo", "fecha_operativa", "turno"]),
        ]

    def __str__(self):
        return (
            f"{self.dispositivo.codigo} · {self.fecha_operativa:%d/%m/%Y} · {self.get_tipo_display()} v{self.version}"
        )

    @property
    def raiz_id(self):
        """La primera versión de la cadena: la propia fila si es la versión 1."""

        return self.entrada_original_id or self.pk

    def versiones(self):
        """Todas las versiones de la cadena, de la primera a la última. Ninguna se pierde."""

        raiz = self.raiz_id
        return EntradaBitacora.objects.filter(models.Q(pk=raiz) | models.Q(entrada_original_id=raiz)).order_by(
            "version"
        )

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Las entradas de bitácora no se modifican: se corrigen con una versión nueva.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Las entradas de bitácora no se eliminan.")

    def clean(self):
        super().clean()
        if not (self.texto or "").strip():
            raise ValidationError({"texto": "La novedad necesita un texto."})
        if self.origen == self.Origen.MANUAL and self.tipo in self.TIPOS_AUTOMATICOS:
            raise ValidationError({"tipo": "Ese tipo de novedad lo genera el sistema, no se carga a mano."})
        if self.origen == self.Origen.MANUAL and self.movimiento_id:
            raise ValidationError({"movimiento": "Solo una novedad automática cuelga de un movimiento de estadía."})
        if self.turno_id and self.dispositivo_id and self.turno.dispositivo_id != self.dispositivo_id:
            raise ValidationError({"turno": "El turno tiene que ser del dispositivo de la entrada."})


def _relaciones_de_la_entrada_inmutables(sender, instance, action, reverse, **kwargs):
    """Una versión ya guardada no cambia sus personas ni sus adjuntos.

    Es la misma regla que el texto —corregir es agregar una versión— aplicada a las dos
    relaciones varios a varios, que `save()` no ve. Solo las escribe
    `programas.services.bitacora` mientras crea la versión, con la marca
    `_relaciones_abiertas` puesta sobre esa instancia. Desde el otro lado
    (`estadia.entradas_bitacora.add(...)`) no hay marca posible: siempre falla.
    """

    if action not in ("pre_add", "pre_remove", "pre_clear"):
        return
    if not reverse and getattr(instance, "_relaciones_abiertas", False):
        return
    raise ValidationError(
        "Las personas y los adjuntos de una entrada de bitácora no se cambian: se corrige con una versión nueva."
    )


for _through in (EntradaBitacora.personas.through, EntradaBitacora.adjuntos.through):
    models.signals.m2m_changed.connect(
        _relaciones_de_la_entrada_inmutables,
        sender=_through,
        dispatch_uid=f"entrada_bitacora_inmutable_{_through._meta.model_name}",
    )


class InspeccionEdificio(TimeStamped):
    """Un relevamiento edilicio: la tarea que el coordinador asigna y el agente carga (MVP v2, etapa 4 · #700).

    En pantalla se llama **«Relevamiento»**, que es el vocabulario del cliente; en el
    código no, porque `Relevamiento` ya es el modelo de Becas con sus capacidades.

    **Cuelga del edificio, no del sector ni del dispositivo** (decisión del PM del
    08/10/2026): un predio compartido —el parador, el geriátrico y Sotai en el mismo
    inmueble de Resistencia— se releva una vez y el resultado lo ven todas las
    instituciones que lo ocupan, por `Edificio.dispositivos`.

    El circuito lo maneja `programas.services.inspecciones`: el coordinador crea y
    asigna (elige el edificio y el agente; el agente no elige qué relevar), puede
    reasignar o cancelar mientras está en curso, y el agente asignado registra el
    resultado —criticidad, observaciones y fotos—.

    **Escala de criticidad y estados son defaults a confirmar con el Ministerio.** Están
    como `TextChoices` para que cambiarlos sea tocar la lista, no el modelo: los
    constraints de abajo no enumeran valores, solo exigen que el relevamiento realizado
    tenga **alguna** criticidad. «Vencido», «por vencer» y «al día» del mockup (P21) no
    son estados: se derivan de `fecha_vencimiento` y de la última realizada.
    """

    class Estado(models.TextChoices):
        ASIGNADA = "ASIGNADA", "Asignado · en campo"
        REALIZADA = "REALIZADA", "Completado"
        CANCELADA = "CANCELADA", "Cancelado"

    class Criticidad(models.TextChoices):
        # Tres niveles, uno por color del semáforo (task 40). El mockup muestra el estado
        # físico como Bueno / Regular; la escala real la define el Ministerio.
        BAJA = "BAJA", "Baja · en buen estado"
        MEDIA = "MEDIA", "Media · estado regular"
        ALTA = "ALTA", "Alta · requiere intervención"

    edificio = models.ForeignKey(
        Edificio,
        on_delete=models.PROTECT,
        related_name="inspecciones",
        verbose_name="Edificio",
    )
    estado = models.CharField(
        max_length=12,
        choices=Estado.choices,
        default=Estado.ASIGNADA,
        verbose_name="Estado",
    )
    criticidad = models.CharField(
        max_length=12,
        choices=Criticidad.choices,
        blank=True,
        verbose_name="Criticidad",
    )
    observaciones = models.TextField(blank=True, verbose_name="Observaciones")
    indicaciones = models.TextField(blank=True, verbose_name="Indicaciones para el agente")
    asignado_a = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="inspecciones_asignadas",
        verbose_name="Agente asignado",
    )
    creado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="inspecciones_creadas",
        verbose_name="Creado por",
    )
    fecha_vencimiento = models.DateField(verbose_name="Vence")
    realizada_en = models.DateTimeField(null=True, blank=True, verbose_name="Fecha de realización")
    realizada_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Realizado por",
    )
    motivo_cancelacion = models.CharField(max_length=200, blank=True, verbose_name="Motivo de la cancelación")
    revisado_en = models.DateTimeField(null=True, blank=True, verbose_name="Fecha de revisión")
    revisado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Revisado por",
    )
    # App sin conexión (task 39): el identificador que el celular generó para el envío del
    # resultado. Reenviar el mismo es idempotente; otro sobre un relevamiento ya realizado es
    # un conflicto. La columna es `char(36)` en MySQL/MariaDB (programas.0093).
    uuid_resultado = models.UUIDField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Identificador del envío del resultado (app)",
    )
    # El formulario «Relevamiento» del tipo que se fijó al asignar (D1). Dice **cuál** formulario
    # corresponde y no congela la versión: se sirve siempre la vigente y la foto de la definición
    # se saca al recibir el resultado (D4). Nulo si el tipo no tiene ese formulario (D3).
    diseno = models.ForeignKey(
        "DisenoFormulario",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Formulario del relevamiento",
    )
    # Quienes lo tuvieron asignado antes de una reasignación: a ellos la app les contesta
    # «se reasignó» (409) en vez del 404 de lo ajeno, que no dice si existe.
    agentes_anteriores = models.ManyToManyField(
        User,
        blank=True,
        related_name="+",
        verbose_name="Agentes asignados antes",
    )

    class Meta:
        verbose_name = "Relevamiento edilicio"
        verbose_name_plural = "Relevamientos edilicios"
        ordering = ["-fecha_vencimiento", "-id"]
        constraints = [
            # Lo realizado tiene resultado, fecha y autor; lo que no, no tiene criticidad.
            # Sin enumerar la escala: cambiarla no tiene que tocar la base.
            models.CheckConstraint(
                condition=~models.Q(estado="REALIZADA")
                | (
                    ~models.Q(criticidad="")
                    & models.Q(realizada_en__isnull=False)
                    & models.Q(realizada_por__isnull=False)
                ),
                name="inspeccion_realizada_con_resultado",
            ),
            models.CheckConstraint(
                condition=models.Q(estado="REALIZADA") | models.Q(criticidad=""),
                name="inspeccion_sin_realizar_sin_criticidad",
            ),
            models.CheckConstraint(
                condition=~models.Q(estado="CANCELADA") | ~models.Q(motivo_cancelacion=""),
                name="inspeccion_cancelada_con_motivo",
            ),
        ]
        indexes = [
            # «La última realizada de cada edificio» (semáforo de la task 40) y la solapa P19.
            models.Index(fields=["edificio", "estado", "realizada_en"]),
            # «Mis tareas» del agente en la app.
            models.Index(fields=["asignado_a", "estado"]),
        ]

    def __str__(self):
        return f"Relevamiento {self.pk} · {self.edificio}"

    @property
    def en_curso(self):
        return self.estado == self.Estado.ASIGNADA

    def vencida(self, hoy=None):
        """En curso y con el vencimiento pasado. No es un estado: se deriva."""

        hoy = hoy or timezone.localdate()
        return self.en_curso and self.fecha_vencimiento < hoy


class FotoInspeccionQuerySet(models.QuerySet):
    """Sin vías masivas de mutación: la galería es aditiva, igual que `TrazaDispositivoQuerySet`."""

    def update(self, **kwargs):
        raise ValidationError("Las fotos de un relevamiento no se reemplazan: se agrega una nueva.")

    def delete(self):
        raise ValidationError("Las fotos de un relevamiento no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las fotos de un relevamiento no se reemplazan: se agrega una nueva.")


class FotoInspeccionManager(models.Manager.from_queryset(FotoInspeccionQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las fotos de un relevamiento no se reemplazan: se agrega una nueva.")


class FotoInspeccion(TimeStamped):
    """Una foto de evidencia de un relevamiento edilicio.

    **Cada carga es una fila nueva y ninguna pisa a otra**: la galería de la solapa
    Infraestructura (P19, task 37) muestra la línea de tiempo de las tandas, y comparar dos
    fechas solo sirve si la anterior sigue ahí. Por eso la fila es inmutable, como
    `TrazaDispositivo`.

    El archivo vive detrás de login con nombre opaco (`core.rutas_media`) y lo sirve
    `core.views.media` con la misma regla de alcance que la inspección.
    """

    inspeccion = models.ForeignKey(
        InspeccionEdificio,
        on_delete=models.PROTECT,
        related_name="fotos",
        verbose_name="Relevamiento",
    )
    archivo = models.FileField(upload_to=ruta_foto_inspeccion, validators=[validar_foto], verbose_name="Foto")
    descripcion = models.CharField(max_length=120, blank=True, verbose_name="Descripción")
    cargada_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="Cargada por",
    )
    # App sin conexión (task 39): el identificador que el celular generó para esta foto.
    # Reenviarla devuelve la misma fila. Único sobre columna anulable (no un
    # `UniqueConstraint` condicional, que MySQL/MariaDB no tienen); `char(36)` por MariaDB.
    uuid_cliente = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Identificador de la foto (app)",
    )

    objects = FotoInspeccionManager()

    class Meta:
        verbose_name = "Foto de relevamiento edilicio"
        verbose_name_plural = "Fotos de relevamientos edilicios"
        ordering = ["creado", "id"]

    def __str__(self):
        return f"Foto {self.pk} · relevamiento {self.inspeccion_id}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Las fotos de un relevamiento no se reemplazan: se agrega una nueva.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Las fotos de un relevamiento no se eliminan.")


class TrazaInspeccionQuerySet(models.QuerySet):
    """Solo aditiva, como `TrazaDispositivoQuerySet`: lo que pasó con un relevamiento no se reescribe."""

    def update(self, **kwargs):
        raise ValidationError("Las trazas de un relevamiento son inmutables.")

    def delete(self):
        raise ValidationError("Las trazas de un relevamiento no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de un relevamiento son inmutables.")


class TrazaInspeccionManager(models.Manager.from_queryset(TrazaInspeccionQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de un relevamiento son inmutables.")


class TrazaInspeccion(models.Model):
    """Qué pasó con un relevamiento edilicio, quién y cuándo (MVP v2, etapa 3 · #699).

    `InspeccionEdificio` guarda el estado de hoy: reasignar pisa al agente anterior y
    cancelar no dice quién lo hizo. Esta traza es la auditoría que faltaba, una fila por
    cada acción de `programas.services.inspecciones` —asignar, reasignar, cancelar,
    registrar el resultado y sumar una foto—, en la misma transacción que el cambio.

    Cuelga del relevamiento y no del dispositivo: el relevamiento es del edificio, y el
    historial de cada institución que lo ocupa la lee por `Edificio.dispositivos`. El
    `detalle` se escribe legible al momento de la acción (edificio, agente, vencimiento,
    criticidad), así que la línea no cambia si después se renombra algo.
    """

    class Accion(models.TextChoices):
        ASIGNADA = "ASIGNADA", "Relevamiento edilicio asignado"
        REASIGNADA = "REASIGNADA", "Relevamiento edilicio reasignado"
        CANCELADA = "CANCELADA", "Relevamiento edilicio cancelado"
        REALIZADA = "REALIZADA", "Resultado del relevamiento edilicio"
        FOTO = "FOTO", "Foto sumada a un relevamiento edilicio"
        ADJUNTO = "ADJUNTO", "Archivo del formulario sumado a un relevamiento edilicio"
        REVISADA = "REVISADA", "Relevamiento edilicio revisado"

    inspeccion = models.ForeignKey(
        InspeccionEdificio,
        on_delete=models.PROTECT,
        related_name="trazas",
        verbose_name="Relevamiento",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Usuario",
    )
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")
    accion = models.CharField(max_length=20, choices=Accion.choices, verbose_name="Acción")
    detalle = models.TextField(blank=True, verbose_name="Detalle")

    objects = TrazaInspeccionManager()

    class Meta:
        verbose_name = "Traza de relevamiento edilicio"
        verbose_name_plural = "Trazas de relevamientos edilicios"
        ordering = ["creado_en", "id"]
        base_manager_name = "objects"
        default_manager_name = "objects"
        indexes = [models.Index(fields=["inspeccion", "creado_en"])]

    def __str__(self):
        return f"{self.get_accion_display()} · relevamiento {self.inspeccion_id}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Las trazas de un relevamiento son inmutables.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Las trazas de un relevamiento no se eliminan.")


# ===========================================================================
# Programa Becas (épica #69 / análisis #70)
# ---------------------------------------------------------------------------
# Modelos propios del Programa Becas. Viven junto a los modelos genéricos de
# programas (`Programa`, `InscripcionPrograma`, `DerivacionPrograma`) pero son
# independientes: NO tienen FK al modelo genérico `Programa`. La instancia
# genérica `Programa(codigo="BECAS")` solo se usa para anclar el alcance del
# RBAC (roles de categoría "Programa") y la futura solapa del legajo.
# ===========================================================================


class TipoCampo(models.TextChoices):
    """Tipo de campo de una pregunta global o requisito nativo."""

    STRING = "STRING", "Texto"
    INT = "INT", "Número entero"
    SELECTOR = "SELECTOR", "Selector (una opción)"
    SELECTOR_MULTIPLE = "SELECTOR_MULTIPLE", "Selector múltiple"
    DATE = "DATE", "Fecha"
    ARCHIVO = "ARCHIVO", "Archivo adjunto"
    FIRMA = "FIRMA", "Firma"

    @classmethod
    def selectores(cls):
        """Los tipos que ofrecen opciones para elegir."""
        return (cls.SELECTOR, cls.SELECTOR_MULTIPLE)

    @classmethod
    def con_adjunto(cls):
        """Los tipos cuya respuesta es un archivo que viaja aparte de los datos (Cambio 480).

        La firma es una imagen PNG del trazo: se sube, guarda, reemplaza y muestra como un
        archivo adjunto. Es la **única** regla para decidirlo; preguntar ``tipo == "ARCHIVO"``
        en otro lado dejaría la firma afuera en esa pantalla sin que nada falle.
        """
        return (cls.ARCHIVO, cls.FIRMA)


class PresentacionCampo(models.TextChoices):
    """Cómo se le muestra al ciudadano un campo de tipo selector (Cambio 56).

    Es solo presentación: no cambia el dato guardado ni las opciones válidas, y
    los tipos que no son selector la ignoran (se normaliza a ``LISTA``). Con
    listas largas —nivel educativo, localidades— la lista completa obliga a
    barrer decenas de opciones; el buscador filtra al tipear y deja lo elegido
    a la vista en píldoras.
    """

    LISTA = "LISTA", "Lista de opciones"
    BUSCADOR = "BUSCADOR", "Buscador con píldoras"


class CanalFormulario(models.TextChoices):
    """En qué canal se pide un requisito o un grupo (Cambio 58, D14).

    Hay preguntas que solo tienen sentido con el territorial adelante (foto del
    DNI físico) o solo en el link. Vive donde vive el obligatorio: en el
    catálogo para los requisitos, en el diseño para los campos propios.
    """

    AMBOS = "ambos", "Ambos canales"
    APP = "app", "Solo app de campo"
    LINK = "link", "Solo link público"

    @classmethod
    def del_relevamiento(cls, relevamiento):
        return cls.LINK if relevamiento.es_publico else cls.APP


class OrigenRequisito(models.TextChoices):
    """De dónde sale y a dónde va la respuesta de un requisito general (Cambio 58, RN-4).

    - ``PREGUNTA``: lo de siempre, la respuesta va al caso.
    - ``LEGAJO``: vinculado a un campo del ciudadano que se inscribe; el tipo y
      las opciones los dicta el legajo, la respuesta se vuelca a la ficha.
    - ``PERSONA_VINCULADA``: campo de otra persona (el apoderado), resuelta por
      DNI a su propio legajo.
    """

    PREGUNTA = "pregunta", "Pregunta"
    LEGAJO = "legajo", "Campo del legajo de la persona"
    PERSONA_VINCULADA = "persona_vinculada", "Campo del apoderado (persona vinculada)"


# Campos del legajo que un requisito general puede vincular. El tipo y las
# opciones salen de acá, no del operador (RN-4). ``identidad`` marca los que
# vienen precargados y en solo lectura cuando la identidad está validada, no
# se desactivan y no se pueden hacer opcionales; ``solo_lectura`` los que la
# persona nunca edita (el DNI es la identificación del paso 1).
VINCULOS_LEGAJO = {
    "nombre": {"etiqueta": "Nombre", "tipo": TipoCampo.STRING, "opciones": None, "identidad": True},
    "apellido": {"etiqueta": "Apellido", "tipo": TipoCampo.STRING, "opciones": None, "identidad": True},
    "dni": {"etiqueta": "DNI", "tipo": TipoCampo.STRING, "opciones": None, "identidad": True, "solo_lectura": True},
    "fecha_nacimiento": {
        "etiqueta": "Fecha de nacimiento",
        "tipo": TipoCampo.DATE,
        "opciones": None,
        "identidad": True,
    },
    "genero": {"etiqueta": "Sexo", "tipo": TipoCampo.SELECTOR, "opciones": ["F", "M"], "identidad": True},
    "telefono": {"etiqueta": "Celular", "tipo": TipoCampo.STRING, "opciones": None},
    "email": {"etiqueta": "Correo electrónico", "tipo": TipoCampo.STRING, "opciones": None},
}


class CatalogoSiisLocal(TimeStamped):
    """Lo último que SIIS devolvió para un catálogo maestro, guardado de este lado.

    **Por qué una tabla y no la caché (SIIS-09, ronda 2).** ``armar_payload``
    resuelve estado civil, provincia y localidad contra los catálogos de SIIS, y
    los pedía por HTTP cuando la caché estaba fría. Eso pasa dentro del request
    de «Aprobar», que ya encadena token + compatibilidad + alta + correo: 55 s de
    los 55 que aguanta nginx (``core.integraciones.CADENAS``). Tres GET más eran
    45 s que no entran en ningún presupuesto, así que la llamada tenía que salir
    del request, no declararse.

    La caché sola no alcanza para sacarla: es Redis **solo** en ``prd``
    (``settings.py``), y en el resto de los ambientes es LocMem por proceso, que
    se vacía con cada reciclado de worker de gunicorn (``--max-requests 1000``).
    Una tabla la comparten todos los procesos, sobrevive a los reinicios y no
    depende de que haya Redis. La caché se conserva arriba, con su TTL de un día,
    para no ir a la base en cada caso del masivo.

    La escribe cualquier lectura exitosa del catálogo (comandos, masivo,
    pantallas de configuración) y, todas las noches, el CronJob de
    ``sincronizar_programas_siis``. El request solo lee.
    """

    nombre = models.CharField(max_length=40, unique=True, verbose_name="Catálogo")
    items = models.JSONField(default=list, verbose_name="Ítems normalizados")

    class Meta:
        verbose_name = "Catálogo maestro de SIIS"
        verbose_name_plural = "Catálogos maestros de SIIS"
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre} ({len(self.items or [])} ítems)"


class ProvinciaSiis(TimeStamped):
    """Provincia del catálogo de SIIS, con **su** id y **su** nombre.

    Cambio 85: el catálogo vive acá y no se pide a la API. Medido contra los
    6.395 casos de testing, el servicio no devolvía localidades que el organismo
    sí tiene en su padrón —«Juan José Castelli», provincia 1, localidad 64, daba
    sin coincidencia—, así que depender de él dejaba casos sin poder informar por
    un problema que no era del dato.

    No reemplaza a ``core.Provincia``: esa es la geografía del sistema (legajos,
    portal) y tiene otra granularidad. Esta tabla es el espejo del catálogo
    externo, y existe para traducir un nombre a los ids que SIIS espera.
    """

    siis_id = models.PositiveIntegerField(unique=True, verbose_name="Id. en SIIS")
    nombre = models.CharField(max_length=200, verbose_name="Nombre en SIIS")
    # ``clave_nombre`` del nombre: sin acentos, minúsculas, un solo espacio. Es
    # por lo que se busca, y se guarda para que el cruce sea un índice y no un
    # recorrido de la tabla entera por cada caso.
    clave = models.CharField(max_length=200, db_index=True, verbose_name="Clave de búsqueda")

    class Meta:
        verbose_name = "Provincia de SIIS"
        verbose_name_plural = "Provincias de SIIS"
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre} (#{self.siis_id})"


class LocalidadSiis(TimeStamped):
    """Localidad del catálogo de SIIS.

    El id **no es único**: viene numerado dentro de cada provincia (1/1 es
    Resistencia y 2/1 es Corrientes Capital), igual que lo espera el payload,
    que manda ``prov_actual`` y ``loc_actual`` juntos.
    """

    provincia = models.ForeignKey(ProvinciaSiis, on_delete=models.CASCADE, related_name="localidades")
    siis_id = models.PositiveIntegerField(verbose_name="Id. en SIIS (dentro de la provincia)")
    nombre = models.CharField(max_length=200, verbose_name="Nombre en SIIS")
    clave = models.CharField(max_length=200, db_index=True, verbose_name="Clave de búsqueda")

    class Meta:
        verbose_name = "Localidad de SIIS"
        verbose_name_plural = "Localidades de SIIS"
        ordering = ["provincia__nombre", "nombre"]
        constraints = [
            models.UniqueConstraint(fields=["provincia", "siis_id"], name="uniq_localidad_siis_provincia_id")
        ]

    def __str__(self):
        return f"{self.nombre} ({self.provincia.nombre} #{self.siis_id})"


class AliasLocalidadSiis(TimeStamped):
    """Cómo se escribió una localidad en el relevamiento y a cuál de SIIS equivale.

    El territorial escribe a mano y el catálogo exige el nombre exacto: «Sáenz
    Peña» es «PRESIDENCIA ROQUE SAENZ PEÑA» y «Castelli» es «JUAN JOSE
    CASTELLI». En vez de reescribir la respuesta del ciudadano —que es el dato
    que se relevó— se traduce al momento de armar el payload.

    ``localidad`` vacía marca la equivalencia como **pendiente de decisión**:
    sirve para dejar anotado que alguien ya miró ese nombre y que todavía no hay
    respuesta, sin que el sistema invente una. Es el caso de «San Fernando» o
    «Comandante Fernández», que son departamentos y no localidades: elegirles
    una cabecera es una decisión del organismo, no del código.
    """

    provincia = models.ForeignKey(ProvinciaSiis, on_delete=models.CASCADE, related_name="alias_localidades")
    clave = models.CharField(max_length=200, db_index=True, verbose_name="Clave del texto cargado")
    texto = models.CharField(max_length=200, verbose_name="Tal como se cargó")
    localidad = models.ForeignKey(
        LocalidadSiis,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="alias",
        verbose_name="Localidad de SIIS equivalente",
        help_text="Vacío: se revisó y no hay equivalencia; el caso se corrige a mano.",
    )
    nota = models.CharField(max_length=300, blank=True, default="", verbose_name="Por qué")

    class Meta:
        verbose_name = "Equivalencia de localidad"
        verbose_name_plural = "Equivalencias de localidad"
        ordering = ["provincia__nombre", "texto"]
        constraints = [models.UniqueConstraint(fields=["provincia", "clave"], name="uniq_alias_localidad_provincia")]

    def __str__(self):
        destino = self.localidad.nombre if self.localidad_id else "sin equivalencia"
        return f"{self.texto} → {destino}"


def _entero_o_none(valor):
    """Entero de un dato del catálogo de SIIS, que puede venir como texto o vacío."""
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


class ProgramaSiis(EliminableMixin, PausableMixin, TimeStamped):
    """Programa del catálogo SIIS: nivel superior de Becas.

    Programa (SIIS) → Segmento → Subsegmento. El nombre se toma tal cual del
    catálogo y el detalle se congela al vincular: es la referencia contra la
    que se compara el estado que después informa SIIS. Un programa que deja de
    estar vigente —o se pausa a mano— bloquea en cascada todos sus segmentos.

    Un programa puede no validar con SIIS (``siis_programa_id`` nulo, ver
    ``valida_siis``): el nombre es el que se escribió a mano, no se copia nada
    de SIIS y sus casos se revisan sin la consulta de compatibilidad.
    """

    class EstadoSiis(models.TextChoices):
        ACTIVO = "ACTIVO", "Activo"
        INACTIVO = "INACTIVO", "Inactivo"
        DESCONOCIDO = "DESCONOCIDO", "Desconocido"

    # Estados de SIIS que dejan el programa (y sus segmentos) fuera de operación.
    ESTADOS_SIIS_BLOQUEANTES = (EstadoSiis.INACTIVO, EstadoSiis.DESCONOCIDO)

    nombre = models.CharField(max_length=200, verbose_name="Nombre")
    # Nulo = el programa no valida con SIIS. UNIQUE admite varios NULL en MySQL,
    # MariaDB y SQLite.
    siis_programa_id = models.PositiveIntegerField(
        unique=True, null=True, blank=True, verbose_name="ID de programa SIIS"
    )
    # Foto del programa al momento de vincularlo: es la referencia contra la que
    # se compara después, y lo que muestra el detalle informativo.
    siis_programa_datos = models.JSONField(default=dict, blank=True, verbose_name="Detalle del programa SIIS")
    siis_programa_estado = models.CharField(
        max_length=20,
        blank=True,
        default="",
        db_index=True,
        choices=EstadoSiis.choices,
        verbose_name="Estado actual del programa en SIIS",
    )
    siis_vinculado_en = models.DateTimeField(null=True, blank=True, verbose_name="Programa SIIS vinculado el")
    siis_verificado_en = models.DateTimeField(null=True, blank=True, verbose_name="Última verificación con SIIS")
    # --- Identificadores del alta de beneficiarios (Cambio 82) ---
    # Los tres viajan en el payload de alta. El default de cada uno lo trae la
    # API —``siis_programa_id`` y ``siis_programa_datos`` son la foto del
    # catálogo al vincular—, pero los tres se pueden pisar a mano: si SIIS no
    # reconoce el programa, el catálogo no da ninguna salida y la convocatoria
    # queda sin poder informar a nadie. Pisar uno no es gratis: la pantalla lo
    # marca con una alerta y las propiedades ``*_pisado`` son las que la
    # alimentan.
    #
    # ``siis_id_plan_soc`` es un *override* aparte y no el propio
    # ``siis_programa_id`` a propósito: ese sigue siendo la clave contra la que
    # ``sincronizar_programas_siis`` busca en el catálogo. Escribirle un id que
    # el catálogo no tiene lo dejaría en DESCONOCIDO y bloquearía el programa
    # entero junto con sus segmentos.
    siis_id_plan_soc = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Id. de plan social en SIIS",
        help_text="Viaja como «id_plan_soc». Vacío, se usa el id del programa que trajo la API.",
    )
    siis_jurid = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Id. de jurisdicción en SIIS",
        help_text="Viaja como «jurid». Vacío, se usa la que informó SIIS al vincular el programa.",
    )
    # Función/nivel dentro del programa, del catálogo
    # ``GET /api/v1/auth/catalogos/funciones?id_programa=``. Viaja en
    # ``id_fun_x_plan``; sin ella el envío queda incompleto.
    siis_funcion_id = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="Función SIIS para el alta de beneficiarios"
    )
    siis_funcion_nombre = models.CharField(
        max_length=200, blank=True, default="", verbose_name="Nombre de la función SIIS"
    )

    class Meta:
        verbose_name = "Programa SIIS"
        verbose_name_plural = "Programas SIIS"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    @property
    def valida_siis(self):
        """¿El programa se vincula con SIIS? Única fuente de la regla."""
        return self.siis_programa_id is not None

    @property
    def siis_programa_nombre(self):
        return (self.siis_programa_datos or {}).get("nombre") or self.nombre

    @property
    def siis_id_plan_soc_efectivo(self):
        """Id de plan social que realmente viaja a SIIS: el pisado o el de la API."""
        return self.siis_id_plan_soc or self.siis_programa_id

    @property
    def siis_id_plan_soc_pisado(self):
        """¿Se está mandando un plan distinto del que trajo la API?"""
        return bool(self.siis_id_plan_soc) and self.siis_id_plan_soc != self.siis_programa_id

    @property
    def siis_jurid_api(self):
        """Jurisdicción según la foto del catálogo; ``None`` si SIIS no la informó."""
        return _entero_o_none((self.siis_programa_datos or {}).get("jurisdiccion_id"))

    @property
    def siis_jurid_efectivo(self):
        return self.siis_jurid or self.siis_jurid_api

    @property
    def siis_jurid_pisado(self):
        api = self.siis_jurid_api
        return bool(self.siis_jurid) and api is not None and self.siis_jurid != api

    @property
    def siis_bloqueado(self):
        """¿SIIS dejó de tener vigente el programa?"""
        if not self.valida_siis:
            return False
        return self.siis_programa_estado in self.ESTADOS_SIIS_BLOQUEANTES

    @property
    def siis_motivo_bloqueo(self):
        if not self.valida_siis or not self.siis_bloqueado:
            return ""
        referencia = self.siis_programa_nombre or f"#{self.siis_programa_id}"
        if self.siis_programa_estado == self.EstadoSiis.INACTIVO:
            return f"El programa «{referencia}» pasó a INACTIVO en SIIS."
        return f"SIIS ya no informa el programa «{referencia}»."

    @property
    def pausa_efectiva(self):
        """Solo la pausa manual.

        El estado en SIIS (``siis_bloqueado``) ya no pausa nada: es informativo y
        frena únicamente el alta en SIIS / el proceso masivo (decisión del PM,
        21-oct-2026).
        """
        return self if self.pausado else None


class Segmento(EliminableMixin, PausableMixin, TimeStamped):
    """Sub-modalidad de la beca con cupo y requisitos nativos propios (§6.2).

    Pertenece a un programa SIIS (Programa → Segmento → Subsegmento). El nombre
    es local: lo pone el operador, ya no se toma del catálogo.
    """

    # Nulo solo por datos históricos anteriores al nivel Programa; el alta lo
    # exige siempre (blank=False) y el vínculo con SIIS vive en el programa.
    programa = models.ForeignKey(
        ProgramaSiis,
        on_delete=models.PROTECT,
        null=True,
        blank=False,
        related_name="segmentos",
        verbose_name="Programa",
    )
    nombre = models.CharField(max_length=200, verbose_name="Nombre")
    descripcion = models.TextField(blank=True, verbose_name="Descripción")
    cupo_maximo = models.PositiveIntegerField(verbose_name="Cupo máximo")
    requiere_gps = models.BooleanField(
        default=False,
        verbose_name="Requiere geolocalización GPS",
        help_text="Si está activo, el formulario del territorial pide lat/lng.",
    )
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")
    # Cambio 82: la jurisdicción y la función que el alta de beneficiarios manda
    # a SIIS, cargadas a mano por segmento. Antes salían solo del programa
    # vinculado (Cambio 73) y eso dejaba sin salida a una convocatoria cuyo
    # programa el servicio no reconoce: no había dónde corregirlas y el catálogo
    # de funciones venía vacío. Vacías, siguen saliendo del programa.
    #
    # El identificador del plan (``id_plan_soc``) **no** está acá a propósito:
    # es uno solo por programa, así que se pisa allá (``ProgramaSiis``), donde
    # además se puede contrastar contra el id que trajo la API y avisar cuando
    # difiere. Repetirlo por segmento solo multiplicaría dónde mirar.
    siis_jurid = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Id. de jurisdicción en SIIS",
        help_text="Viaja como «jurid». Vacío, se usa la jurisdicción que informó SIIS al vincular el programa.",
    )
    siis_id_fun_x_plan = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Id. de función por plan en SIIS",
        help_text="Viaja como «id_fun_x_plan». Vacío, se usa la función configurada en el programa.",
    )

    class Meta:
        verbose_name = "Segmento"
        verbose_name_plural = "Segmentos"
        ordering = ["nombre"]
        constraints = [models.UniqueConstraint(fields=["programa", "nombre"], name="uniq_segmento_programa_nombre")]

    def __str__(self):
        return self.nombre

    MENSAJE_NOMBRE_DE_ELIMINADO = "Ya hay un segmento eliminado con este nombre en el programa. Usá otro nombre."

    @classmethod
    def nombre_de_eliminado(cls, programa_id, nombre, excluir_pk=None):
        """¿``nombre`` lo ocupa un segmento **eliminado** del programa?

        ``uniq_segmento_programa_nombre`` cuenta también las filas eliminadas, que el
        manager por defecto no ve: sin esta pregunta el alta o el renombre pasaban la
        validación y morían en un ``IntegrityError`` (500). La aplica solo
        ``validate_constraints``, que los dos forms de segmento ya corren al validar.
        """
        if not programa_id or not nombre:
            return False
        return (
            cls.todos.filter(programa_id=programa_id, nombre=nombre, eliminado_en__isnull=False)
            .exclude(pk=excluir_pk)
            .exists()
        )

    def validate_constraints(self, exclude=None):
        super().validate_constraints(exclude=exclude)
        if exclude and "nombre" in exclude:
            return
        # ``programa`` puede venir en ``exclude`` (el form de edición no lo trae) y la
        # instancia igual lo tiene: se mira la instancia, no el form.
        if self.nombre_de_eliminado(self.programa_id, self.nombre, excluir_pk=self.pk):
            raise ValidationError({"nombre": self.MENSAJE_NOMBRE_DE_ELIMINADO})

    def clean(self):
        super().clean()
        if not self.pk:
            return
        # El subsegmento es local: ya no espeja un segmento SIIS, así que cambiar
        # el programa SIIS del segmento no invalida los subsegmentos existentes.
        distribuido = self.subsegmentos.aggregate(t=models.Sum("cupo_maximo"))["t"] or 0
        if self.cupo_maximo is not None and self.cupo_maximo < distribuido:
            raise ValidationError(
                {"cupo_maximo": f"El cupo no puede ser menor que los {distribuido} ya distribuidos en subsegmentos."}
            )
        # BEC-07: los lugares ocupados se **cuentan**, no se leen de `CupoSegmento`.
        # `cupo_ocupado` es una columna que nadie mantiene (`get_cupo_stats` cuenta
        # los APROBADO en vivo justamente por eso, #72): quedaba en 0 y dejaba bajar
        # el cupo máximo por debajo de los beneficiarios reales. A partir de ahí el
        # cupo disponible es negativo, toda aprobación cae en lista de espera y nadie
        # entiende por qué. El import es local para no cerrar el ciclo
        # `models` → `services.cupo` → `models`.
        from programas.services.cupo import get_cupo_stats

        ocupado = get_cupo_stats(self)["cupo_ocupado"]
        if self.cupo_maximo is not None and self.cupo_maximo < ocupado:
            raise ValidationError(
                {
                    "cupo_maximo": (
                        f"El cupo no puede ser menor que los {ocupado} beneficiarios ya aprobados "
                        f"en este segmento. Para reducirlo, primero hay que dar de baja los que sobren."
                    )
                }
            )

    @property
    def pausa_efectiva(self):
        """Pausa manual propia o, si no, la que baja del programa (manual o SIIS)."""
        if self.pausado:
            return self
        return self.programa.pausa_efectiva if self.programa_id else None

    @property
    def tiene_subsegmentos(self):
        return self.subsegmentos.exists()

    @property
    def cupo_distribuido(self):
        """Suma de cupos de los subsegmentos (0 si no tiene)."""
        return self.subsegmentos.aggregate(t=models.Sum("cupo_maximo"))["t"] or 0

    @property
    def cupo_sin_distribuir(self):
        """Cupo del segmento aún no repartido entre sus subsegmentos.

        **No** son los lugares libres: eso es ``get_cupo_stats(segmento)["cupo_disponible"]``
        (RED-49). Un segmento de 10 con 7 repartidos y 6 aprobados tiene 3 sin
        distribuir y 4 libres. Esta property la miran la pantalla de configuración
        del segmento y el alta de subsegmentos; la de cupo mira la otra.
        """
        return self.cupo_maximo - self.cupo_distribuido

    @property
    def cupo_maximo_efectivo(self):
        """Cupo total del segmento (referencia para CupoSegmento)."""
        return self.cupo_maximo


class Subsegmento(EliminableMixin, PausableMixin, TimeStamped):
    """Nivel opcional dentro de un segmento, con cupo propio (RN-35/40).

    **`cupo_maximo` es una referencia de distribución, no un tope duro** (BEC-05,
    decisión D-B05 del cliente). Lo único que valida es RN-40: la suma de los
    subsegmentos no puede pasarse del cupo del segmento (`Segmento.clean`). Quien
    decide si un caso se aprueba o cae en lista de espera es
    `services.cupo.get_cupo_stats`, que cuenta **por segmento**: un subsegmento
    puede terminar con más aprobados que su cupo mientras al segmento le quede
    lugar, y eso es lo esperado.

    Si alguna vez pasa a ser tope duro, el cambio no es poner una validación en el
    alta: hay que contar los APROBADO de las convocatorias del subsegmento y
    devolver `min(disponible_segmento, disponible_subsegmento)` bajo el mismo lock
    del segmento, o dos aprobaciones en paralelo se lo saltean igual.
    """

    segmento = models.ForeignKey(
        Segmento,
        on_delete=models.CASCADE,
        related_name="subsegmentos",
        verbose_name="Segmento",
    )
    nombre = models.CharField(max_length=200, verbose_name="Nombre")
    descripcion = models.TextField(blank=True, verbose_name="Descripción")
    cupo_maximo = models.PositiveIntegerField(verbose_name="Cupo máximo")
    # Un solo referente por subsegmento: asignarlo reemplaza al anterior. Un
    # mismo Coordinador Regional puede tener varios subsegmentos a cargo.
    referente = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="subsegmentos_a_cargo",
        verbose_name="Referente asignado",
    )

    class Meta:
        verbose_name = "Subsegmento"
        verbose_name_plural = "Subsegmentos"
        ordering = ["segmento", "nombre"]
        unique_together = [["segmento", "nombre"]]

    def __str__(self):
        return f"{self.segmento.nombre} / {self.nombre}"

    @property
    def pausa_efectiva(self):
        return self if self.pausado else self.segmento.pausa_efectiva

    def clean(self):
        """RN-40: sum(hermanos.cupo_maximo) + nuevo_cupo <= segmento.cupo_maximo."""
        super().clean()
        if self.segmento_id and self.cupo_maximo is not None:
            hermanos = Subsegmento.objects.filter(segmento_id=self.segmento_id)
            if self.pk:
                hermanos = hermanos.exclude(pk=self.pk)
            suma = hermanos.aggregate(t=models.Sum("cupo_maximo"))["t"] or 0
            tope = self.segmento.cupo_maximo
            if suma + self.cupo_maximo > tope:
                disponible = max(tope - suma, 0)
                raise ValidationError(
                    f"El cupo del subsegmento ({self.cupo_maximo}) más los existentes "
                    f"({suma}) supera el cupo del segmento ({tope}). "
                    f"Máximo disponible: {disponible}."
                )


class CupoSegmento(TimeStamped):
    """Contador de cupo ocupado por segmento. La ocupación efectiva (post-SIIS)
    queda fuera del alcance de esta versión; el modelo es la estructura base."""

    segmento = models.OneToOneField(
        Segmento,
        on_delete=models.CASCADE,
        related_name="cupo",
        verbose_name="Segmento",
    )
    cupo_ocupado = models.PositiveIntegerField(default=0, verbose_name="Cupo ocupado")

    class Meta:
        verbose_name = "Cupo de Segmento"
        verbose_name_plural = "Cupos de Segmentos"
        constraints = [
            models.CheckConstraint(
                check=models.Q(cupo_ocupado__gte=0),
                name="cupo_segmento_ocupado_no_negativo",
            ),
        ]

    def __str__(self):
        return f"{self.segmento.nombre}: {self.cupo_ocupado}/{self.cupo_maximo_efectivo}"

    @property
    def cupo_maximo_efectivo(self):
        return self.segmento.cupo_maximo_efectivo

    def clean(self):
        super().clean()
        if self.segmento_id and self.cupo_ocupado > self.cupo_maximo_efectivo:
            raise ValidationError(
                f"El cupo ocupado ({self.cupo_ocupado}) no puede superar el cupo "
                f"máximo del segmento ({self.cupo_maximo_efectivo})."
            )


class Convocatoria(EliminableMixin, PausableMixin, TimeStamped):
    """Agrupador dentro del programa; apunta a un segmento (requerido) y a un
    subsegmento opcional de ese segmento (RN-30)."""

    nombre = models.CharField(max_length=200, verbose_name="Nombre")
    segmento = models.ForeignKey(
        Segmento,
        on_delete=models.PROTECT,
        related_name="convocatorias",
        verbose_name="Segmento",
    )
    subsegmento = models.ForeignKey(
        Subsegmento,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="convocatorias",
        verbose_name="Subsegmento",
    )
    fecha_inicio = models.DateField(verbose_name="Fecha de inicio")
    fecha_fin = models.DateField(verbose_name="Fecha de fin")
    descripcion = models.TextField(blank=True, verbose_name="Descripción")
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")
    # Trazabilidad del cierre automático por vencimiento (procesar_vencimientos).
    # Distingue la baja por fecha de la desactivación manual y guarda el cuándo.
    cerrada_automaticamente = models.BooleanField(
        default=False,
        verbose_name="Cerrada por vencimiento",
        help_text="La cerró el proceso de vencimientos al pasar la fecha de fin (no una baja manual).",
    )
    cerrada_el = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Fecha de cierre automático",
    )
    # Excel original del padrón de habilitados (Cambio 57): uno por
    # convocatoria, lo usan todos sus relevamientos de los dos canales. Las
    # filas parseadas viven en PadronHabilitado; el archivo es trazabilidad.
    padron_archivo = models.FileField(
        upload_to=ruta_padron_becas,
        null=True,
        blank=True,
        verbose_name="Padrón de habilitados (archivo)",
    )
    # Convocatoria informativa (análisis #1509): sin tildar, la convocatoria solo
    # recaba información. Sus casos nunca se aprueban, no entran en lista de espera,
    # no van a SIIS y no cuentan como pendientes. Se fija con el primer inscripto.
    ocupa_cupo = models.BooleanField(
        default=True,
        db_default=True,
        verbose_name="Otorga beneficio (ocupa cupo)",
        help_text="Destildalo si la convocatoria solo recaba información: sus casos no se aprueban ni ocupan cupo.",
    )

    class Meta:
        verbose_name = "Convocatoria"
        verbose_name_plural = "Convocatorias"
        ordering = ["-fecha_inicio", "nombre"]

    def __str__(self):
        return self.nombre

    @property
    def pausa_efectiva(self):
        if self.pausado:
            return self
        if self.segmento.pausa_efectiva:
            return self.segmento.pausa_efectiva
        return self.subsegmento.pausa_efectiva if self.subsegmento_id else None

    def clean(self):
        """El subsegmento (si se indica) pertenece al segmento, las fechas van en
        orden (BEC-20) y el alcance no se mueve con relevamientos hechos (BEC-06), ni
        «Otorga beneficio» con inscriptos."""
        super().clean()
        if self.subsegmento_id and self.segmento_id:
            if self.subsegmento.segmento_id != self.segmento_id:
                raise ValidationError({"subsegmento": "El subsegmento debe pertenecer al segmento seleccionado."})
        if self.fecha_inicio and self.fecha_fin and self.fecha_fin < self.fecha_inicio:
            raise ValidationError({"fecha_fin": "La fecha de fin no puede ser anterior a la de inicio."})
        self._validar_alcance_congelado()

    #: Los campos cuyo cambio hay que detectar sin releer la fila (BEC-06).
    CAMPOS_DE_ALCANCE = ("segmento_id", "subsegmento_id", "ocupa_cupo")
    OCUPA_CUPO_CONGELADO = "No se puede cambiar si otorga beneficio: la convocatoria ya tiene inscriptos."

    @property
    def es_informativa(self):
        """No otorga beneficio: solo recaba información (análisis #1509)."""
        return not self.ocupa_cupo

    @classmethod
    def from_db(cls, db, field_names, values):
        """Guarda el alcance con el que salió de la base, para comparar sin consultar.

        Releer la fila en cada `clean()` cuesta una consulta en **toda** edición de
        convocatoria, incluidas las que no tocan el alcance; con la foto de la carga
        la comparación es en memoria y solo se paga el `exists()` de relevamientos
        cuando el alcance de verdad cambió.
        """
        instancia = super().from_db(db, field_names, values)
        if all(campo in field_names for campo in cls.CAMPOS_DE_ALCANCE):
            instancia._alcance_original = tuple(getattr(instancia, campo) for campo in cls.CAMPOS_DE_ALCANCE)
        return instancia

    def inscriptos_por_relevamiento(self):
        """Un booleano por relevamiento: si ya tiene inscriptos. Lista vacía = sin relevamientos.

        Cuenta cualquier caso, en el estado que esté, y la importación ya confirmada: no se
        cancela y va a crear los suyos. Una sola consulta responde las dos preguntas del
        congelado (¿hay relevamientos?, ¿hay inscriptos?).
        """
        casos = Formulario.objects.filter(relevamiento=models.OuterRef("pk"))
        importando = ImportacionRelevamiento.objects.filter(
            relevamiento=models.OuterRef("pk"), estado=ImportacionRelevamiento.Estado.EN_CURSO
        )
        return list(
            self.relevamientos.order_by()
            .annotate(con_inscriptos=models.Q(models.Exists(casos)) | models.Q(models.Exists(importando)))
            .values_list("con_inscriptos", flat=True)
        )

    def _validar_alcance_congelado(self):
        """BEC-06: con relevamientos cargados, el segmento y el subsegmento quedan fijos.
        «Otorga beneficio» se fija después, recién con el primer inscripto.

        El formulario ya los deshabilita; esto cubre al admin de Django y a
        cualquier escritura que pase por `full_clean`. Cambiarlos libera el cupo
        ocupado en el segmento viejo, se pasa del nuevo, cambia los requisitos y
        el programa SIIS de casos que quizá ya se informaron, y deja las entradas
        de `ListaEspera` apuntando al segmento anterior.
        """
        anterior = getattr(self, "_alcance_original", None)
        if not self.pk or anterior is None:
            return
        actual = tuple(getattr(self, campo) for campo in self.CAMPOS_DE_ALCANCE)
        if anterior == actual:
            return
        inscriptos = self.inscriptos_por_relevamiento()
        if inscriptos and anterior[:2] != actual[:2]:
            raise ValidationError(
                {
                    "segmento": (
                        "No se puede cambiar el segmento ni el subsegmento de una convocatoria que ya "
                        "tiene relevamientos: habría que mover también el cupo y la lista de espera."
                    )
                }
            )
        # Con casos cargados, pasar a informativa dejaría aprobados y lista de espera
        # huérfanos, y al revés casos sin resolver.
        if any(inscriptos) and anterior[2] != actual[2]:
            raise ValidationError({"ocupa_cupo": self.OCUPA_CUPO_CONGELADO})

    @property
    def esta_vencida(self):
        """Vencida = la fecha de fin ya pasó (el corte usa el 'hoy' de la zona
        horaria del proyecto, igual que ``Relevamiento.esta_vencido``)."""
        from django.utils import timezone

        return self.fecha_fin is not None and self.fecha_fin < timezone.localdate()


class Relevamiento(EliminableMixin, PausableMixin, TimeStamped):
    """Campaña de campo asignada a un territorial, o formulario público con
    link de inscripción (análisis #289). Nombre auto-generado.

    Los públicos no tienen territorial ni zona, nacen EN_CURSO y reciben un
    ``token_publico`` no adivinable que arma el link del portal. La API de
    campo no los expone (su queryset filtra por territorial)."""

    def _normalizar_franja(self):
        zona = timezone.get_current_timezone()
        if isinstance(self.fecha_asignada, date) and not isinstance(self.fecha_asignada, datetime):
            self.fecha_asignada = timezone.make_aware(datetime.combine(self.fecha_asignada, time.min), zona)
        if isinstance(self.fecha_hasta, date) and not isinstance(self.fecha_hasta, datetime):
            self.fecha_hasta = timezone.make_aware(datetime.combine(self.fecha_hasta, time(23, 59, 59)), zona)

    class Estado(models.TextChoices):
        ASIGNADO = "ASIGNADO", "Asignado"
        EN_CURSO = "EN_CURSO", "En curso"
        FINALIZANDO = "FINALIZANDO", "Finalizando (sync)"
        FINALIZADO = "FINALIZADO", "Finalizado"
        EN_REVISION = "EN_REVISION", "En revisión"
        TERMINADO = "TERMINADO", "Terminado"

    class Tipo(models.TextChoices):
        TERRITORIAL = "TERRITORIAL", "Territorial"
        PUBLICO = "PUBLICO", "Formulario público"

    nombre = models.CharField(max_length=100, editable=False, verbose_name="Nombre")
    numero = models.PositiveIntegerField(editable=False, verbose_name="Número dentro de la convocatoria")
    convocatoria = models.ForeignKey(
        Convocatoria,
        on_delete=models.PROTECT,
        related_name="relevamientos",
        verbose_name="Convocatoria",
    )
    tipo = models.CharField(
        max_length=20,
        choices=Tipo.choices,
        default=Tipo.TERRITORIAL,
        db_index=True,
        verbose_name="Tipo",
    )
    territorial = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="relevamientos_asignados",
        verbose_name="Territorial",
    )
    # Link público (solo tipo PUBLICO): nunca se expone el pk en la URL.
    token_publico = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Token del link público",
    )
    # Cambio 74: padrón PROPIO de este relevamiento (Excel original, para
    # trazabilidad). Con filas propias en PadronHabilitado, este relevamiento
    # no hereda el padrón de la convocatoria.
    padron_archivo = models.FileField(
        upload_to=ruta_padron_becas,
        null=True,
        blank=True,
        verbose_name="Padrón propio (Excel)",
    )
    # Un único interruptor para todo el correo que le llega a la persona por
    # este relevamiento: el comprobante de inscripción (solo link público) y
    # los avisos de resolución del Cambio 44, que aplican también al canal
    # territorial. Dos toggles serían el mismo hecho duplicado.
    confirmar_por_email = models.BooleanField(
        default=False,
        verbose_name="Avisar por correo a la persona",
        help_text=(
            "Avisa por correo cuando se resuelve el formulario: aprobado, en lista de espera o "
            "rechazado. En los relevamientos con link público, además manda el comprobante al "
            "inscribirse."
        ),
    )
    # El padrón de habilitados vive en la convocatoria desde el Cambio 57
    # (antes era por relevamiento público): ``relevamiento.convocatoria.padron``.
    # Se conserva el nombre técnico histórico para evitar romper integraciones;
    # funcionalmente representa el inicio del período.
    fecha_asignada = models.DateTimeField(verbose_name="Fecha y hora desde")
    fecha_hasta = models.DateTimeField(verbose_name="Fecha y hora hasta")
    # blank=True desde #290: los públicos no llevan zona; para los territoriales
    # la exige clean() (y el form del backoffice).
    zona = models.CharField(max_length=200, blank=True, verbose_name="Zona")
    cupo_maximo = models.PositiveIntegerField(
        default=100,
        validators=[MinValueValidator(1)],
        verbose_name="Cupo de personas",
        help_text="Cantidad máxima de personas que pueden cargarse en este relevamiento.",
    )
    observaciones = models.TextField(blank=True, verbose_name="Observaciones")
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.ASIGNADO,
        db_index=True,
        verbose_name="Estado",
    )
    fecha_finalizado = models.DateTimeField(null=True, blank=True, verbose_name="Fecha de finalización")
    # Traza del cierre por vencimiento (procesar_vencimientos, regla becas.relevamiento):
    # solo la sella el cron al pasarlo a EN_REVISION por fecha; cualquier salida de ese
    # estado (volver a campo, terminar) la limpia. Equivale a `Convocatoria.cerrada_el`.
    cerrado_automaticamente_en = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Cierre automático por vencimiento",
    )

    class Meta:
        verbose_name = "Relevamiento"
        verbose_name_plural = "Relevamientos"
        ordering = ["-fecha_asignada", "nombre"]
        indexes = [
            models.Index(fields=["estado", "fecha_asignada", "fecha_hasta"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["convocatoria", "numero"], name="uniq_relevamiento_numero_convocatoria"),
            # Coherencia tipo/territorial: un territorial siempre tiene operador
            # asignado; un público nunca (RN-P1/P2 del análisis #289).
            models.CheckConstraint(
                check=(
                    models.Q(tipo="TERRITORIAL", territorial__isnull=False)
                    | models.Q(tipo="PUBLICO", territorial__isnull=True)
                ),
                name="relevamiento_tipo_territorial_coherente",
            ),
        ]

    def __str__(self):
        return self.nombre

    @property
    def es_publico(self):
        return self.tipo == self.Tipo.PUBLICO

    @property
    def url_publica(self):
        """Ruta del link de inscripción (paso 1 del portal, #293)."""
        if not self.token_publico:
            return ""
        from django.urls import reverse

        return reverse("portal:inscripcion_paso1", kwargs={"token": self.token_publico})

    @property
    def pausa_efectiva(self):
        return self if self.pausado else self.convocatoria.pausa_efectiva

    def clean(self):
        super().clean()
        self._normalizar_franja()
        if self.tipo == self.Tipo.TERRITORIAL:
            if not self.territorial_id:
                raise ValidationError({"territorial": "Un relevamiento territorial requiere un territorial asignado."})
            if not self.zona:
                raise ValidationError({"zona": "Un relevamiento territorial requiere una zona."})
        elif self.territorial_id:
            raise ValidationError({"territorial": "Un relevamiento de formulario público no lleva territorial."})
        if self.pk and self.cupo_maximo is not None:
            utilizados = self.lugares_ocupados
            if self.cupo_maximo < utilizados:
                raise ValidationError(
                    {"cupo_maximo": f"El cupo no puede ser menor que las {utilizados} {self.rotulo_lugares_ocupados}."}
                )
        if not self.convocatoria_id or self.fecha_asignada is None or self.fecha_hasta is None:
            return
        convocatoria = self.convocatoria
        errores = {}
        if self.fecha_hasta < self.fecha_asignada:
            errores["fecha_hasta"] = "La fecha hasta no puede ser anterior a la fecha desde."
        fecha_desde = timezone.localtime(self.fecha_asignada).date()
        fecha_hasta = timezone.localtime(self.fecha_hasta).date()
        if not convocatoria.fecha_inicio <= fecha_desde <= convocatoria.fecha_fin:
            inicio = convocatoria.fecha_inicio.strftime("%d/%m/%Y")
            fin = convocatoria.fecha_fin.strftime("%d/%m/%Y")
            errores["fecha_asignada"] = (
                f"La fecha desde debe estar comprendida dentro del período de la convocatoria ({inicio} - {fin})."
            )
        if not convocatoria.fecha_inicio <= fecha_hasta <= convocatoria.fecha_fin:
            inicio = convocatoria.fecha_inicio.strftime("%d/%m/%Y")
            fin = convocatoria.fecha_fin.strftime("%d/%m/%Y")
            errores["fecha_hasta"] = (
                f"La fecha hasta debe estar comprendida dentro del período de la convocatoria ({inicio} - {fin})."
            )
        if errores:
            raise ValidationError(errores)

    # BEC-25: acá estaba `proximo_nombre()`, que componía el nombre del próximo
    # relevamiento. Sus dos únicos llamadores lo dejaban en el contexto de
    # `ConvocatoriaDetailView` y `RelevamientoListView` **sin convocatoria** —o sea
    # «Relevamiento NNN» a secas, no el nombre que el alta iba a usar— y ningún
    # template lo imprimía. El nombre real lo arma `save()` con `proximo_numero()`
    # y `nombre_para()`, que siguen acá.

    @classmethod
    def nombre_para(cls, convocatoria, numero):
        nombre = f"Relevamiento {numero:03d}"
        if convocatoria is not None:
            nombre = f"{nombre} · {convocatoria.nombre}"
        return nombre[: cls._meta.get_field("nombre").max_length]

    @classmethod
    def proximo_numero(cls, convocatoria=None):
        # ``todos``: el número de un relevamiento eliminado sigue ocupado en la base
        # (``uniq_relevamiento_numero_convocatoria``).
        qs = cls.todos.filter(convocatoria=convocatoria) if convocatoria else cls.todos.none()
        return (qs.aggregate(m=models.Max("numero"))["m"] or 0) + 1

    def save(self, *args, **kwargs):
        self._normalizar_franja()
        if self.fecha_asignada and self.fecha_hasta is None:
            dia = timezone.localtime(self.fecha_asignada).date()
            self.fecha_hasta = timezone.make_aware(
                datetime.combine(dia, time(23, 59, 59)), timezone.get_current_timezone()
            )
        if self.tipo == self.Tipo.PUBLICO and not self.token_publico:
            # Un público siempre tiene link, también si cambió de tipo por admin.
            self.token_publico = uuid.uuid4()
        if self._state.adding and self.tipo == self.Tipo.PUBLICO and self.estado == self.Estado.ASIGNADO:
            # No hay territorial que lo inicie: nace operativo.
            self.estado = self.Estado.EN_CURSO
        if self._state.adding and not self.numero:
            with transaction.atomic():
                Convocatoria.objects.select_for_update().get(pk=self.convocatoria_id)
                self.numero = self.proximo_numero(self.convocatoria_id)
                self.nombre = self.nombre_para(self.convocatoria, self.numero)
                return super().save(*args, **kwargs)
        if not self.nombre:
            self.nombre = self.nombre_para(self.convocatoria, self.numero)
        return super().save(*args, **kwargs)

    @classmethod
    def asignaciones_solapadas(cls, *, territorial, fecha=None, fecha_desde=None, fecha_hasta=None, excluir_pk=None):
        """Relevamientos del territorial cuyo período se superpone.

        Es una consulta informativa: el negocio permite confirmar y conservar
        el solapamiento, por lo que no corresponde una restricción de base.
        """
        fecha_desde = fecha_desde or fecha
        fecha_hasta = fecha_hasta or fecha_desde
        qs = cls.objects.filter(
            territorial=territorial,
            fecha_asignada__lte=fecha_hasta,
            fecha_hasta__gte=fecha_desde,
        )
        if excluir_pk is not None:
            qs = qs.exclude(pk=excluir_pk)
        return qs.order_by("zona", "pk")

    @property
    def segmento(self):
        return self.convocatoria.segmento

    @property
    def cupo_utilizado(self):
        anotado = getattr(self, "formularios_count", None)
        return anotado if anotado is not None else self.formularios.count()

    @property
    def lugares_ocupados(self):
        """Los casos que cuentan contra ``cupo_maximo`` (B-SEG-03).

        En el link público un caso **rechazado** libera su lugar: cualquiera puede
        inscribir documentos ajenos o inventados, y rechazarlos tiene que devolver el
        cupo. En un territorial cuentan todos: el tope mide el trabajo de campo.

        Los rechazados van en otra consulta, por el índice ``(relevamiento, estado)``:
        ``cupo_utilizado`` sigue contando solo por relevamiento (PERF-12).
        """
        return self._sin_rechazados(self.cupo_utilizado)

    def _sin_rechazados(self, total):
        if not self.es_publico:
            return total
        return total - self.formularios.filter(estado=Formulario.Estado.RECHAZADO).count()

    @property
    def rotulo_lugares_ocupados(self):
        if self.es_publico:
            return "inscripciones que ocupan lugar (las rechazadas no cuentan)"
        return "personas ya relevadas"

    @property
    def cupos_libres_del_relevamiento(self):
        """Lo que le queda **a este relevamiento** de su propio tope de casos.

        Tercera acepción de «cupo disponible» (RED-49): no es el cupo del segmento ni
        los lugares libres de ``get_cupo_stats``. La app de campo lo lee como
        ``cupo_disponible`` —el nombre del campo de la API no cambia—, pero acá adentro
        se llama por lo que es.
        """
        return max(self.cupo_maximo - self.lugares_ocupados, 0)

    @property
    def cupo_completo(self):
        # Con lugar de sobra alcanza el conteo barato: es lo que paga cada visita al link.
        total = self.cupo_utilizado
        return total >= self.cupo_maximo and self._sin_rechazados(total) >= self.cupo_maximo

    def habilitado_en(self, momento):
        if isinstance(momento, date) and not isinstance(momento, datetime):
            momento = timezone.make_aware(datetime.combine(momento, time.min), timezone.get_current_timezone())
        return bool(
            not self.pausa_efectiva
            and self.fecha_asignada
            and self.fecha_hasta
            and self.fecha_asignada <= momento <= self.fecha_hasta
        )

    @property
    def esta_vencido(self):
        """Vencido = sigue abierto en campo y la fecha hasta ya pasó."""
        from django.utils import timezone

        return (
            self.estado in (self.Estado.ASIGNADO, self.Estado.EN_CURSO)
            and self.fecha_hasta is not None
            and self.fecha_hasta < timezone.now()
        )


#: Los 29 caracteres que ``str.strip()`` saca, escritos a mano para poder
#: mandárselos al motor. **No se usa ``\s`` ni ``[[:space:]]``**: MariaDB compila
#: el lookup ``regex`` como ``REGEXP BINARY`` con PCRE, donde las dos clases son
#: **ASCII**, así que un nombre de un solo NBSP (``\xa0``) o de un espacio ideográfico
#: quedaba *dentro* de :meth:`PadronHabilitadoQuerySet.con_identidad` mientras
#: ``tiene_identidad`` decía ``False`` —medido contra ``mariadb:10.11``—. Con la clase
#: literal los tres motores (PCRE en MariaDB, ICU en MySQL 8, ``re`` en SQLite)
#: contestan lo mismo que ``strip()``, y sin falsos positivos: lo fija
#: ``IdentidadDelPadronMotorRealTests``, y que la lista no se desfase de ``str.isspace()``
#: lo fija ``test_la_clase_cubre_exactamente_lo_que_saca_strip``.
#: Ninguno de los 29 es especial dentro de una clase de regex (``]``, ``^``, ``-``, ``\``).
CARACTERES_SIN_TEXTO = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f\x20"  # tab, LF, VT, FF, CR, los cuatro separadores ASCII y el espacio
    "\x85\xa0\u1680"  # NEL, NBSP, OGHAM SPACE MARK
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"  # EN QUAD … HAIR SPACE
    "\u2028\u2029\u202f\u205f\u3000"  # separadores de línea y párrafo, NNBSP, MMSP, IDEOGRAPHIC SPACE
)

#: Nombre o apellido que no aportan identidad: vacío o solo espacios. RED-77: la
#: RN-2 del Cambio 57 estaba escrita **cuatro** veces —la property ``tiene_identidad``,
#: con ``strip()``, y un ``.exclude(nombre="").exclude(apellido="")`` repetido en los
#: dos cruces masivos, en el diagnóstico y en el contador de la convocatoria, sin
#: ``strip()``—, y no coincidían: una fila con ``nombre="  "`` (cargada por admin,
#: fixture o migración) la validaba el cruce automático y la rechazaba el botón manual
#: de la revisión.
SIN_TEXTO_REGEX = f"^[{CARACTERES_SIN_TEXTO}]*$"


def q_con_identidad():
    """El ``Q`` de la RN-2, para reusar la **misma** regla en un ``filter``, en un
    ``Count(filter=…)`` o en cualquier otra expresión (RED-77).

    Es el equivalente de :attr:`PadronHabilitado.tiene_identidad` para la base:
    los dos tienen que decir lo mismo fila por fila.
    """
    return ~models.Q(nombre__regex=SIN_TEXTO_REGEX) & ~models.Q(apellido__regex=SIN_TEXTO_REGEX)


class PadronHabilitadoQuerySet(models.QuerySet):
    def con_identidad(self):
        """Las filas que cumplen RN-2: nombre **y** apellido con algo más que
        espacios. Es la misma regla que :attr:`PadronHabilitado.tiene_identidad`
        —y el único lugar donde se escribe para un queryset (RED-77)."""
        return self.filter(q_con_identidad())


class PadronHabilitado(TimeStamped):
    """Entrada del padrón de habilitados de una convocatoria (RN-P14, Cambio 57).

    Dos funciones: **lista blanca** del paso 1 del link (si la convocatoria
    tiene padrón, solo avanza quien figura con DNI **y** sexo coincidentes) y,
    desde el Cambio 57, **fuente de identidad**: si la fila trae nombre y
    apellido, la persona queda validada por padrón y sus datos se precargan,
    sin depender de Base de Personas. Se puebla parseando el Excel al
    cargar/reemplazar el padrón (``programas.services.padron``); el chequeo por
    request es una consulta indexada, nunca una lectura del archivo.
    """

    class Sexo(models.TextChoices):
        FEMENINO = "F", "Femenino"
        MASCULINO = "M", "Masculino"

    convocatoria = models.ForeignKey(
        Convocatoria,
        on_delete=models.CASCADE,
        related_name="padron",
        verbose_name="Convocatoria",
    )
    # Cambio 74: con valor, la fila pertenece SOLO a ese relevamiento (padron
    # propio, pisa al de la convocatoria); en NULL, es el padron de la
    # convocatoria y lo heredan los relevamientos sin padron propio.
    relevamiento = models.ForeignKey(
        "Relevamiento",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="padron_propio",
        verbose_name="Relevamiento (padron propio)",
    )
    dni = models.CharField(max_length=20, verbose_name="DNI")
    sexo = models.CharField(max_length=1, choices=Sexo.choices, verbose_name="Sexo")
    # Identidad (opcional por fila). Con nombre y apellido la fila valida;
    # fecha y localidad completan el legajo pero no condicionan.
    nombre = models.CharField(max_length=120, blank=True, verbose_name="Nombre")
    apellido = models.CharField(max_length=120, blank=True, verbose_name="Apellido")
    fecha_nacimiento = models.DateField(null=True, blank=True, verbose_name="Fecha de nacimiento")
    localidad = models.ForeignKey(
        "core.Localidad",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Localidad",
    )
    # Lo que decía el Excel, reconocida o no contra el catálogo.
    localidad_texto = models.CharField(max_length=120, blank=True, verbose_name="Localidad (texto del Excel)")

    objects = PadronHabilitadoQuerySet.as_manager()

    class Meta:
        verbose_name = "Habilitado del padrón"
        verbose_name_plural = "Habilitados del padrón"
        constraints = [
            # MySQL trata los NULL como distintos: la unicidad del nivel
            # convocatoria (relevamiento NULL) la garantiza la carga (reemplazo
            # total + dedupe del parser); la del nivel relevamiento, la base.
            models.UniqueConstraint(fields=["convocatoria", "relevamiento", "dni"], name="uniq_padron_dni_alcance"),
        ]
        indexes = [
            models.Index(fields=["convocatoria", "dni", "sexo"], name="programas_padron_conv_dni_idx"),
            models.Index(fields=["relevamiento", "dni", "sexo"], name="programas_padron_rel_dni_idx"),
        ]

    def __str__(self):
        return f"{self.dni} ({self.sexo})"

    @property
    def tiene_identidad(self):
        """RN-2 del Cambio 57: valida solo con nombre **y** apellido.

        El equivalente para un queryset es
        :meth:`PadronHabilitadoQuerySet.con_identidad`; los dos tienen que decir
        lo mismo fila por fila (RED-77).
        """
        return bool(self.nombre.strip() and self.apellido.strip())


class GrupoRequisito(TimeStamped):
    """Grupo de requisitos generales (Cambio 58, RN-3). Es lo que la persona ve
    como sección con título; en el constructor es el contenedor de los campos.

    Los protegidos (Datos personales, Contacto, Apoderado) vienen sembrados por
    ``seed_becas``: se renombran, ordenan y condicionan, pero no se borran.
    ``condicion_defecto`` es la condición con la que el grupo entra a cada
    diseño nuevo (el Apoderado nace con «edad < 18», la regla de hoy).
    """

    clave = models.SlugField(max_length=60, unique=True, verbose_name="Clave")
    nombre = models.CharField(max_length=120, verbose_name="Nombre")
    subtitulo = models.CharField(max_length=240, blank=True, verbose_name="Subtítulo")
    orden = models.PositiveIntegerField(default=0, verbose_name="Orden")
    protegido = models.BooleanField(default=False, verbose_name="Protegido")
    # RED-40: la forma del JSON la valida el modelo. Un operador que el motor no
    # conoce no falla al evaluar: devuelve False, y el grupo condicionado queda
    # escondido para siempre sin que nadie se entere.
    condicion_defecto = models.JSONField(
        null=True,
        blank=True,
        validators=[validar_condicion_json],
        verbose_name="Condición por defecto",
    )
    canal = models.CharField(
        max_length=10,
        choices=CanalFormulario.choices,
        default=CanalFormulario.AMBOS,
        verbose_name="Se pide en",
    )

    class Meta:
        verbose_name = "Grupo de requisitos"
        verbose_name_plural = "Grupos de requisitos"
        ordering = ["orden", "id"]

    def __str__(self):
        return self.nombre

    def save(self, *args, **kwargs):
        if not self.clave:
            self.clave = f"grupo-{uuid.uuid4().hex[:8]}"
        super().save(*args, **kwargs)


class PreguntaGlobal(TimeStamped):
    """Requisito general: aplica a todos los formularios. Desde el Cambio 58 se
    agrupa y puede ser una pregunta (respuesta al caso), un campo del legajo de
    la persona o un campo del apoderado. Los adjuntos obligatorios fijos se
    modelan como tipo ARCHIVO."""

    texto = models.CharField(max_length=500, verbose_name="Texto")
    tipo = models.CharField(max_length=20, choices=TipoCampo.choices, verbose_name="Tipo de campo")
    grupo = models.ForeignKey(
        GrupoRequisito,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preguntas",
        verbose_name="Grupo",
    )
    origen = models.CharField(
        max_length=20,
        choices=OrigenRequisito.choices,
        default=OrigenRequisito.PREGUNTA,
        verbose_name="Origen",
    )
    # Nombre del campo del legajo (o del apoderado) al que está vinculado; vacío
    # para las preguntas. Con ``origen`` identifica a los protegidos.
    vinculo = models.CharField(max_length=60, blank=True, verbose_name="Campo vinculado")
    protegido = models.BooleanField(default=False, verbose_name="Protegido")
    canal = models.CharField(
        max_length=10,
        choices=CanalFormulario.choices,
        default=CanalFormulario.AMBOS,
        verbose_name="Se pide en",
    )
    opciones = models.JSONField(
        null=True,
        blank=True,
        verbose_name="Opciones",
        help_text="Lista de strings; solo para SELECTOR / SELECTOR_MULTIPLE.",
    )
    presentacion = models.CharField(
        max_length=20,
        choices=PresentacionCampo.choices,
        default=PresentacionCampo.LISTA,
        blank=True,
        verbose_name="Presentación",
        help_text="Solo para Selector / Selector múltiple: cómo elige la persona entre las opciones.",
    )
    activo = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Activo",
        help_text="Si está inactivo no aparece en el formulario.",
    )
    orden = models.PositiveIntegerField(default=0, verbose_name="Orden")
    obligatorio = models.BooleanField(default=True, verbose_name="Obligatorio")

    class DestinoSiis(models.TextChoices):
        """Campo del alta de beneficiarios en SIIS que alimenta la respuesta.

        Las preguntas del constructor no tienen semántica: solo texto y tipo. Este
        rol es lo que permite armar el payload sin depender del texto de la
        pregunta. Los valores son los nombres de campo del manual v4.2, salvo
        ``calle_altura``, que se parte en calle/número/piso/dpto.
        """

        PROVINCIA_ACTUAL = "prov_actual", "Provincia del domicilio"
        LOCALIDAD_ACTUAL = "loc_actual", "Localidad del domicilio"
        BARRIO = "barrio_actual", "Barrio"
        CALLE_ALTURA = "calle_altura", "Calle y altura (piso, dpto)"
        ESTADO_CIVIL = "est_civil", "Estado civil"
        PROVINCIA_NACIMIENTO = "prov_nacim", "Provincia de nacimiento"
        LOCALIDAD_NACIMIENTO = "loc_nacim", "Localidad de nacimiento"

    destino_siis = models.CharField(
        max_length=20,
        choices=DestinoSiis.choices,
        blank=True,
        default="",
        db_index=True,
        verbose_name="Este dato alimenta a SIIS como",
        help_text=(
            "Con qué campo del alta de beneficiarios en SIIS se corresponde la respuesta. "
            "Una sola pregunta activa por destino."
        ),
    )

    class FuenteOpciones(models.TextChoices):
        """Catálogo de ``core`` del que salen las opciones de un SELECTOR
        (Cambio 418). Con fuente no se guardan opciones fijas: el catálogo
        geográfico tiene 8779 localidades y no entra en un JSON por pregunta."""

        PROVINCIA = "provincia", "Provincia (catálogo)"
        LOCALIDAD = "localidad", "Localidad (catálogo, según la provincia elegida)"

    fuente_opciones = models.CharField(
        max_length=20,
        choices=FuenteOpciones.choices,
        null=True,
        blank=True,
        verbose_name="Opciones del catálogo",
        help_text="Si se indica, las opciones salen del catálogo geográfico y no se cargan a mano.",
    )
    depende_de = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dependientes",
        verbose_name="Depende de",
        help_text="Solo para Localidad: la pregunta de Provincia que la filtra.",
    )

    class Meta:
        verbose_name = "Pregunta global"
        verbose_name_plural = "Preguntas globales"
        ordering = ["orden", "id"]

    def __str__(self):
        return self.texto

    def save(self, *args, **kwargs):
        # RN-3 del Cambio 58: todo campo vive en un grupo. Sin uno explícito va
        # al Cuestionario social (si el seed ya lo creó).
        if self.grupo_id is None:
            self.grupo = GrupoRequisito.objects.filter(clave="cuestionario").first()
        super().save(*args, **kwargs)

    @property
    def es_pregunta(self):
        return self.origen == OrigenRequisito.PREGUNTA

    @property
    def vinculo_info(self):
        return {} if self.es_pregunta else VINCULOS_LEGAJO.get(self.vinculo, {})

    @property
    def es_identidad(self):
        """Los campos de identidad de la persona (no del apoderado): no se
        desactivan ni se hacen opcionales (D12)."""
        return self.origen == OrigenRequisito.LEGAJO and bool(self.vinculo_info.get("identidad"))

    @property
    def solo_lectura(self):
        return bool(self.vinculo_info.get("solo_lectura"))


class RequisitoNativo(TimeStamped):
    """Requisito configurable de un programa, segmento o subsegmento. Genera un
    campo obligatorio en el formulario del territorial (RN-32).

    Ancla en exactamente un nivel: ``programa`` (lo heredan todos sus
    segmentos), ``segmento`` (con ``subsegmento`` nulo) o ``subsegmento``.
    """

    texto = models.CharField(max_length=500, verbose_name="Texto")
    tipo = models.CharField(max_length=20, choices=TipoCampo.choices, verbose_name="Tipo de campo")
    opciones = models.JSONField(
        null=True,
        blank=True,
        verbose_name="Opciones",
        help_text="Lista de strings; solo para SELECTOR / SELECTOR_MULTIPLE.",
    )
    presentacion = models.CharField(
        max_length=20,
        choices=PresentacionCampo.choices,
        default=PresentacionCampo.LISTA,
        blank=True,
        verbose_name="Presentación",
        help_text="Solo para Selector / Selector múltiple: cómo elige la persona entre las opciones.",
    )
    canal = models.CharField(
        max_length=10,
        choices=CanalFormulario.choices,
        default=CanalFormulario.AMBOS,
        verbose_name="Se pide en",
    )
    programa = models.ForeignKey(
        ProgramaSiis,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="requisitos",
        verbose_name="Programa",
        help_text="Si se indica, el requisito es del programa y lo heredan todos sus segmentos.",
    )
    segmento = models.ForeignKey(
        Segmento,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="requisitos",
        verbose_name="Segmento",
    )
    subsegmento = models.ForeignKey(
        Subsegmento,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="requisitos",
        verbose_name="Subsegmento",
        help_text="Si es nulo, el requisito es del segmento; si no, del subsegmento.",
    )
    orden = models.PositiveIntegerField(default=0, verbose_name="Orden")
    obligatorio = models.BooleanField(default=True, verbose_name="Obligatorio")
    # Cambio 80: el alta de beneficiarios en SIIS (Cambio 73) tomaba domicilio,
    # estado civil y lugar de nacimiento solo de preguntas generales marcadas
    # con un destino. En el catálogo real esos datos son requisitos del
    # segmento, así que el marcador vive también acá, con la misma lista.
    destino_siis = models.CharField(
        max_length=20,
        choices=PreguntaGlobal.DestinoSiis.choices,
        blank=True,
        default="",
        db_index=True,
        verbose_name="Este dato alimenta a SIIS como",
        help_text=(
            "Con qué campo del alta de beneficiarios en SIIS se corresponde la respuesta. "
            "Un solo requisito por destino dentro del mismo programa, segmento o subsegmento."
        ),
    )

    class Meta:
        verbose_name = "Requisito nativo"
        verbose_name_plural = "Requisitos nativos"
        ordering = ["orden", "id"]

    def __str__(self):
        if self.subsegmento_id:
            destino = self.subsegmento.nombre
        elif self.segmento_id:
            destino = self.segmento.nombre
        else:
            destino = self.programa.nombre if self.programa_id else "—"
        return f"{destino}: {self.texto}"

    def clean(self):
        """Un solo ancla: programa, segmento o subsegmento (dentro de su segmento)."""
        super().clean()
        if self.programa_id and (self.segmento_id or self.subsegmento_id):
            raise ValidationError("Un requisito de programa no puede apuntar además a un segmento o subsegmento.")
        if not self.programa_id and not self.segmento_id:
            raise ValidationError("El requisito debe pertenecer a un programa o a un segmento.")
        if self.subsegmento_id and self.segmento_id:
            if self.subsegmento.segmento_id != self.segmento_id:
                raise ValidationError({"subsegmento": "El subsegmento debe pertenecer al segmento seleccionado."})


class AsignacionCoordinador(TimeStamped):
    """Asignación de un coordinador a un segmento (alcance fino del rol)."""

    segmento = models.ForeignKey(
        Segmento,
        on_delete=models.CASCADE,
        related_name="asignaciones_coordinador",
        verbose_name="Segmento",
    )
    coordinador = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="segmentos_coordinados",
        verbose_name="Coordinador",
    )
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")
    fecha_asignacion = models.DateField(default=timezone.localdate, editable=False, verbose_name="Fecha de asignación")

    class Meta:
        verbose_name = "Asignación de coordinador"
        verbose_name_plural = "Asignaciones de coordinadores"
        unique_together = [["segmento", "coordinador"]]
        ordering = ["segmento", "coordinador"]

    def __str__(self):
        return f"{self.coordinador} → {self.segmento.nombre}"


class AsignacionReferente(TimeStamped):
    """Un Referente depende de un Coordinador del segmento."""

    referente = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="asignacion_referente", verbose_name="Referente"
    )
    coordinador = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="referentes_asignados", verbose_name="Coordinador"
    )
    fecha_asignacion = models.DateField(default=timezone.localdate, editable=False, verbose_name="Fecha de asignación")

    class Meta:
        verbose_name = "Asignación de referente"
        verbose_name_plural = "Asignaciones de referentes"
        ordering = ["coordinador", "referente"]

    def __str__(self):
        return f"{self.referente} → {self.coordinador}"


class AsignacionTerritorial(TimeStamped):
    """Asignación de un territorial a un segmento (un territorial puede tener varios).

    Se crea/edita desde el ABM de Usuarios (obligatoria al asignar un rol con
    capacidad ``becas.campo``); el detalle del segmento solo la muestra. Acota
    qué territoriales pueden recibir relevamientos de cada convocatoria (el
    relevamiento hereda el segmento de su convocatoria).

    Segmento dueño: de los segmentos de un territorial, el de la asignación más
    antigua (menor pk). Solo el gestor del segmento dueño administra la cuenta
    (credenciales, datos personales, roles); cualquier gestor con alguno de sus
    segmentos lo ve y agrega o quita los suyos.
    """

    segmento = models.ForeignKey(
        Segmento,
        on_delete=models.CASCADE,
        related_name="asignaciones_territorial",
        verbose_name="Segmento",
    )
    territorial = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="segmentos_territoriales",
        verbose_name="Territorial",
    )
    asignado_por = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Asignado por",
    )
    fecha_asignacion = models.DateField(default=timezone.localdate, editable=False, verbose_name="Fecha de asignación")

    class Meta:
        verbose_name = "Asignación de territorial"
        verbose_name_plural = "Asignaciones de territoriales"
        ordering = ["segmento", "territorial"]
        constraints = [
            models.UniqueConstraint(fields=["segmento", "territorial"], name="uniq_asignacion_territorial_segmento"),
        ]

    def __str__(self):
        return f"{self.territorial} → {self.segmento.nombre}"


class Formulario(TimeStamped):
    """Una persona relevada (1 por relevamiento). Llega del territorial y el
    backoffice lo revisa (aprobado/rechazado). Cada formulario ocupa un lugar
    del cupo del relevamiento; en el link público, salvo que esté rechazado
    (``Relevamiento.lugares_ocupados``)."""

    class Estado(models.TextChoices):
        ENVIADO = "ENVIADO", "Enviado"
        APROBADO = "APROBADO", "Aprobado"
        RECHAZADO = "RECHAZADO", "Rechazado"
        BAJA = "BAJA", "Dado de baja"

    relevamiento = models.ForeignKey(
        Relevamiento,
        on_delete=models.CASCADE,
        related_name="formularios",
        verbose_name="Relevamiento",
    )
    numero = models.PositiveIntegerField(editable=False, verbose_name="Número dentro del relevamiento")
    ciudadano = models.ForeignKey(
        Ciudadano,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="formularios_becas",
        verbose_name="Ciudadano",
    )
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.ENVIADO,
        db_index=True,
        verbose_name="Estado",
    )
    client_uuid = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Identificador de captura mobile",
    )
    capturado_en = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Fecha de captura en el dispositivo",
    )
    # G1-04: la captura se hizo dentro del período pero el teléfono recién pudo
    # sincronizarla después de que el relevamiento cerró (la gracia de D-G04).
    # El caso entra igual —tirarlo es tirar trabajo de campo ya hecho— y la
    # revisión lo ve marcado, que es la diferencia con no enterarse nunca.
    # ``db_default`` y no solo ``default``: con el esquema adelantado y el código
    # viejo todavía atendiendo (rolling), el INSERT del ORM anterior omite la
    # columna y MariaDB con STRICT_TRANS_TABLES rechazaría el alta entera.
    sincronizado_tarde = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name="Sincronizado después del cierre del período",
    )
    # G1-16: la versión del diseño que el teléfono tenía delante cuando capturó.
    # La foto de la definición (``definicion``) se guarda recién al sincronizar,
    # que puede ser días después: si alguien editó el formulario en el medio, el
    # caso queda interpretado con un diseño que la persona nunca vio. El dato es
    # **opcional** —la app instalada no lo manda y sigue funcionando igual— y,
    # cuando viene y no coincide, la diferencia queda en ``observaciones_carga``.
    #
    # ``IntegerField`` + validador y **no** ``PositiveIntegerField``: en MySQL 8
    # Django escribe el positivo como ``CHECK (... >= 0)`` y un ``ADD COLUMN`` con
    # CHECK no admite ``ALGORITHM=INSTANT`` (error 1845, medido en ``mysql:8.0``):
    # reescribiría ``programas_formulario`` entera con la tabla bloqueada. El
    # mínimo lo sostienen el validador y el ``min_value`` del serializer.
    version_capturada = models.IntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        verbose_name="Versión del formulario con la que se capturó",
    )
    # G1-05: lo que el servidor encontró mal en una carga de la app y no alcanza
    # para rechazarla (una obligatoria sin responder, un valor fuera de las
    # opciones del campo, el GPS que el segmento pedía). Una línea por
    # observación; nulo = nada que observar. Se escribe solo desde la API de
    # campo y se lee en la revisión.
    observaciones_carga = models.TextField(
        null=True,
        blank=True,
        verbose_name="Observaciones de la carga",
    )
    motivo_rechazo = models.TextField(blank=True, verbose_name="Motivo de rechazo")
    conflicto_duplicado = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Posible DNI duplicado pendiente de revisión",
    )
    conflicto_resuelto = models.BooleanField(default=False, verbose_name="Conflicto de DNI resuelto")
    duplicado_de = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cargas_en_conflicto",
        verbose_name="Formulario previo con el mismo DNI",
    )
    validado_renaper = models.BooleanField(default=False, verbose_name="Validado RENAPER")

    class OrigenValidacion(models.TextChoices):
        """De dónde salió la validación de identidad (Cambio 57). Vacío = sin validar."""

        PERSONAS = "personas", "Base de Personas"
        PADRON = "padron", "Padrón de la convocatoria"
        SCAN = "scan", "Escaneo del DNI"
        FORZADA = "forzada", "Validación manual"

    # Acompaña a ``validado_renaper``: el flag dice *si* está validada y este
    # campo *por quién*. Un caso validado por padrón nunca se lee como si lo
    # hubiera devuelto Base de Personas.
    origen_validacion = models.CharField(
        max_length=10,
        choices=OrigenValidacion.choices,
        blank=True,
        default="",
        verbose_name="Origen de la validación de identidad",
    )
    # Salida de emergencia cuando Base de Personas no puede validar a alguien
    # que sí existe (no está en la fuente, la fuente no responde, el DNI no
    # figura). Sin esto la aprobación queda bloqueada para siempre, porque
    # ``motivo_bloqueo_aprobacion`` exige identidad validada. Se guarda aparte
    # de ``validado_renaper`` para que un validado a mano nunca se confunda con
    # uno que devolvió la fuente: el motivo y el autor quedan además en la traza.
    identidad_forzada = models.BooleanField(
        default=False,
        verbose_name="Identidad validada manualmente",
    )
    identidad_forzada_motivo = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Motivo de la validación manual",
    )

    # Bloque C — Contacto. Desde el Cambio 58 (D9) la obligatoriedad la decide
    # el catálogo (grupo Contacto), no el modelo: pueden quedar vacíos.
    celular = models.CharField(max_length=20, blank=True, verbose_name="Celular")
    email_contacto = models.EmailField(blank=True, verbose_name="Correo electrónico")

    # Bloque D — Apoderado (solo si el ciudadano es menor; RN-22)
    apoderado_nombre = models.CharField(max_length=120, blank=True, verbose_name="Nombre del apoderado")
    apoderado_apellido = models.CharField(max_length=120, blank=True, verbose_name="Apellido del apoderado")
    apoderado_dni = models.CharField(max_length=20, blank=True, db_index=True, verbose_name="DNI del apoderado")
    apoderado_genero = models.CharField(
        max_length=1,
        choices=Ciudadano.Genero.choices,
        blank=True,
        verbose_name="Sexo del apoderado",
    )
    apoderado_fecha_nacimiento = models.DateField(
        null=True, blank=True, verbose_name="Fecha de nacimiento del apoderado"
    )
    apoderado_ciudadano = models.ForeignKey(
        Ciudadano,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="formularios_becas_como_apoderado",
        verbose_name="Ciudadano apoderado",
    )

    # Geolocalización (solo si el segmento lo requiere; §6.2)
    gps_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="GPS latitud")
    gps_lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="GPS longitud")

    # Respuestas dinámicas: {"globales": {pk: valor}, "requisitos": {pk: valor}}
    data = models.JSONField(default=dict, blank=True, verbose_name="Respuestas")
    # Cambio 58 (D3): lo respondido por clave de ítem del diseño (``pg-<pk>``,
    # ``rn-<pk>``, ``cp-…``) y la **foto** de la definición que se respondió
    # (``{version, canal, items}``). Un caso viejo no se reinterpreta con un
    # diseño posterior: la revisión lee la foto. ``data`` y las columnas fijas
    # se siguen escribiendo como puente para la app vieja y los lectores
    # que todavía no migraron.
    respuestas = models.JSONField(default=dict, blank=True, verbose_name="Respuestas por ítem")
    definicion = models.JSONField(null=True, blank=True, verbose_name="Foto de la definición")

    # Identificación offline (cuando ciudadano=null en el sync)
    datos_identificacion = models.JSONField(
        null=True,
        blank=True,
        verbose_name="Datos de identificación (offline)",
        help_text="dni, nombre, apellido, fecha_nacimiento, origen. Se limpia al resolver el ciudadano.",
    )
    # El DNI por el que este caso «es de una persona», copiado a una columna con
    # índice (Cambio 91): el del ciudadano vinculado o, mientras no lo haya, el
    # de ``datos_identificacion``. El chequeo de duplicado por convocatoria lo
    # hacía leyendo la clave del JSON de todos los formularios, sin índice y con
    # el lock del relevamiento tomado. Lo mantiene ``save()``; nunca se edita a mano.
    dni_titular = models.CharField(max_length=20, blank=True, db_index=True, verbose_name="DNI del titular")

    # Correcciones del coordinador para el alta en SIIS (claves = campos de la
    # API: loc_actual, nro_actual, est_civil…). Pisan lo derivado de las
    # respuestas; nunca tocan ``data``, que es lo que la persona declaró.
    datos_siis = models.JSONField(default=dict, blank=True, verbose_name="Datos corregidos para SIIS")

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formularios_becas_creados",
        verbose_name="Creado por",
    )

    class Meta:
        verbose_name = "Formulario"
        verbose_name_plural = "Formularios"
        ordering = ["-creado"]
        indexes = [
            models.Index(fields=["relevamiento", "estado"]),
            # RED-83: acá estaba `Index(fields=["estado"])`, duplicado exacto del que
            # crea `estado = CharField(db_index=True)` más arriba. Dos árboles idénticos
            # sobre la columna más escrita de la tabla más grande (283 MB): se paga en
            # cada alta, en cada cambio de estado de la revisión y en el ALTER.
            # Dashboard del programa (Cambio 64): el recorte es siempre
            # relevamiento IN (...) AND creado BETWEEN ..., y la serie semanal lee
            # solo ``creado`` de esas filas.
            models.Index(fields=["relevamiento", "creado"], name="prog_formulario_rel_creado_idx"),
            # Bandeja de revisión: ordena por ``creado`` descendente sobre toda la
            # tabla y corta en la página. Sin este índice MySQL ordena las 40.000
            # filas antes de recortar (3,7 s medidos); con él hace un recorrido del
            # índice hacia atrás y frena en la página.
            models.Index(fields=["creado"], name="prog_formulario_creado_idx"),
            # Bandeja de RENAPER pendientes: ``validado_renaper = 0`` ordenado por
            # ``creado`` descendente. ``relevamiento`` va tercero para que el selector de
            # territoriales de esa pantalla se resuelva sin bajar a la fila (74 ms -> 9 ms).
            models.Index(fields=["validado_renaper", "creado", "relevamiento"], name="prog_formulario_renaper_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["relevamiento", "numero"], name="uniq_formulario_numero_relevamiento"),
        ]

    def _dni_titular_actual(self):
        """El DNI del ciudadano si ya está vinculado y cargado; si no, el de la
        identificación offline. No consulta la base: un ciudadano asignado por
        id y sin cargar deja el valor que había (el chequeo de duplicado igual
        cubre ese caso preguntando por ``ciudadano__dni``)."""
        if self.ciudadano_id and Formulario.ciudadano.is_cached(self):
            return (self.ciudadano.dni or "")[:20]
        datos = self.datos_identificacion if isinstance(self.datos_identificacion, dict) else None
        if datos and datos.get("dni"):
            return str(datos["dni"])[:20]
        return self.dni_titular

    def save(self, *args, **kwargs):
        dni_titular = self._dni_titular_actual()
        if dni_titular != self.dni_titular:
            self.dni_titular = dni_titular
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and "dni_titular" not in update_fields:
                kwargs["update_fields"] = [*update_fields, "dni_titular"]
        if self._state.adding and not self.numero:
            with transaction.atomic():
                Relevamiento.objects.select_for_update().get(pk=self.relevamiento_id)
                self.numero = (
                    Formulario.objects.filter(relevamiento_id=self.relevamiento_id).aggregate(m=models.Max("numero"))[
                        "m"
                    ]
                    or 0
                ) + 1
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    def __str__(self):
        if self.ciudadano_id:
            return f"Formulario {self.numero} - {self.ciudadano}"
        return f"Formulario {self.numero} (sin ciudadano)"

    @property
    def envio_siis_vigente(self):
        """Último intento de alta en SIIS (o ``None``).

        Es el **último**, no el que bloquea: para «¿se puede mandar este caso?»
        la pregunta es :attr:`envio_siis_activo`, que mira ``vigente``.
        """
        return self.envios_sis.order_by("-creado", "-pk").first()

    @property
    def envio_siis_activo(self):
        """El envío que ocupa el caso (``ENVIADO``, ``EN_PROCESO`` o ``INCIERTO``).

        Mientras exista, ningún camino vuelve a llamar a SIIS por este caso: o ya
        está dado de alta, o hay un POST en vuelo, o no sabemos si llegó. Es uno
        solo por caso, y lo garantiza el índice único de ``EnvioSIIS``.
        """
        return self.envios_sis.filter(vigente=True).first()

    @property
    def informado_a_siis(self):
        return self.envios_sis.filter(estado=EnvioSIIS.Estado.ENVIADO).exists()


class AdjuntoFormulario(TimeStamped):
    """Archivo subido por el territorial para un campo tipo ARCHIVO (pregunta
    global, requisito nativo o campo propio por clave) de un formulario."""

    formulario = models.ForeignKey(
        Formulario,
        on_delete=models.CASCADE,
        related_name="adjuntos",
        verbose_name="Formulario",
    )
    # DAT-01: PROTECT, no CASCADE. Borrar una pregunta general o un requisito desde
    # Configuración se llevaba puestas las filas de ``AdjuntoFormulario`` de **todos**
    # los casos ya cargados, con el archivo quedando huérfano en ``media/``. El
    # revisor abría el caso y veía el documento como *faltante*, no como borrado: ni
    # error ni log. Con PROTECT el catálogo no puede borrar documentos del ciudadano;
    # las dos vistas convierten el ``ProtectedError`` en un aviso con el número de
    # casos afectados. ``ItemDiseno`` **sigue** en CASCADE a propósito: el diseño
    # sigue al catálogo (Cambio 58).
    pregunta_global = models.ForeignKey(
        PreguntaGlobal,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="adjuntos_formulario",
        verbose_name="Pregunta global",
    )
    requisito_nativo = models.ForeignKey(
        RequisitoNativo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="adjuntos_formulario",
        verbose_name="Requisito nativo",
    )
    clave = models.CharField(
        max_length=60, blank=True, default="", db_default="", verbose_name="Clave del campo propio"
    )
    # Grupo repetible (#1493): el ``_fila`` de la respuesta a la que pertenece el archivo
    # cuando el campo está dentro de un loop; vacío para un campo suelto. Es el id estable
    # de la fila, no su posición: quitar otra fila no corre el archivo.
    fila = models.CharField(max_length=36, blank=True, default="", db_default="", verbose_name="Fila del loop")
    archivo = models.FileField(upload_to=ruta_adjunto_becas, verbose_name="Archivo")

    class Meta:
        verbose_name = "Adjunto de formulario"
        verbose_name_plural = "Adjuntos de formulario"
        ordering = ["-creado"]
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(pregunta_global__isnull=False, requisito_nativo__isnull=True, clave="")
                    | models.Q(pregunta_global__isnull=True, requisito_nativo__isnull=False, clave="")
                    | (
                        models.Q(pregunta_global__isnull=True, requisito_nativo__isnull=True)
                        & models.Q(clave__startswith="cp-")
                    )
                ),
                name="adjunto_formulario_una_sola_referencia",
            )
        ]

    def __str__(self):
        campo = self.clave or self.pregunta_global or self.requisito_nativo
        return f"Formulario #{self.formulario_id} · {campo}"


class TracaFormulario(models.Model):
    """Registro inmutable de una edición de campo de un formulario (RN-14/29).
    Solo se agrega, nunca se modifica."""

    formulario = models.ForeignKey(
        Formulario,
        on_delete=models.CASCADE,
        related_name="trazas",
        verbose_name="Formulario",
    )
    editado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="trazas_formulario",
        verbose_name="Editado por",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")
    campo = models.CharField(max_length=200, verbose_name="Campo")
    valor_anterior = models.TextField(blank=True, verbose_name="Valor anterior")
    valor_nuevo = models.TextField(blank=True, verbose_name="Valor nuevo")

    class Meta:
        verbose_name = "Traza de formulario"
        verbose_name_plural = "Trazas de formularios"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.formulario_id} · {self.campo} ({self.created_at:%Y-%m-%d %H:%M})"


class ValidacionSIS(models.Model):
    """Intento inmutable de validación de compatibilidad contra SIIS."""

    class Estado(models.TextChoices):
        OK = "OK", "Compatible"
        RECHAZADO = "RECHAZADO", "Incompatible"
        ERROR = "ERROR", "Error técnico"

    formulario = models.ForeignKey(
        Formulario, on_delete=models.CASCADE, related_name="validaciones_sis", verbose_name="Formulario"
    )
    estado = models.CharField(max_length=15, choices=Estado.choices, db_index=True)
    id_programa = models.PositiveIntegerField(null=True, blank=True)
    # SIIS dejó de exponer el nivel "segmento" y de pedir el sexo: ambos quedan
    # solo para no perder el histórico de las validaciones ya registradas.
    id_segmento = models.PositiveIntegerField(null=True, blank=True)
    documento = models.CharField(max_length=20)
    sexo = models.CharField(max_length=1, blank=True, default="")
    id_consulta = models.UUIDField(null=True, blank=True, db_index=True)
    fecha_validacion = models.DateTimeField(null=True, blank=True)
    codigo_motivo = models.CharField(max_length=100, blank=True)
    motivo = models.TextField(blank=True)
    respuesta = models.JSONField(default=dict, blank=True)
    solicitado_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="validaciones_sis_solicitadas"
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Con dos validaciones en el mismo instante (un reintento inmediato, o
        # un test) `-creado` sola no desempata y el orden queda al azar.
        ordering = ["-creado", "-id"]
        verbose_name = "Validación SIIS"
        verbose_name_plural = "Validaciones SIIS"
        indexes = [
            # PERF-19: «la última validación de este caso» es una subconsulta
            # correlacionada --``WHERE formulario_id = ? ORDER BY creado DESC, id DESC
            # LIMIT 1``-- que corre **por fila** del recorte. Con solo el índice de la
            # clave foránea, el motor junta todas las filas del caso y las ordena; con
            # las tres columnas en orden, lee una sola entrada hacia atrás.
            models.Index(fields=["formulario", "creado", "id"], name="idx_validacionsis_ult"),
        ]

    def __str__(self):
        return f"Formulario #{self.formulario_id} · {self.estado}"

    @property
    def motivo_amigable(self):
        etiquetas = {
            "RECHAZADO_PERSONA_INEXISTENTE": "Rechazado. Persona inexistente en el sistema",
            "BENEFICIO_EXISTENTE": "Rechazado. La persona ya posee un beneficio",
            "RECHAZADO_EMPLEO_PUBLICO_DOCENTE": "Rechazado. Incompatibilidad por empleo público docente",
        }
        if not self.codigo_motivo:
            return ""
        return etiquetas.get(self.codigo_motivo, self.codigo_motivo)


class EnvioSIIS(models.Model):
    """Un intento de alta de un beneficiario en la tabla intermedia de SIIS.

    Hermano de :class:`ValidacionSIS`: un registro por intento. Un intento se
    cierra **una sola vez**, en su estado final: nace ``EN_PROCESO`` antes del
    POST y pasa a ``ENVIADO``, ``RECHAZADO``, ``ERROR`` o ``INCIERTO`` cuando
    SIIS contesta (o cuando no se sabe si contestó). Los demás estados nacen
    cerrados y no se vuelven a tocar.

    ``vigente`` es la pieza que impide el alta doble, que es irreversible porque
    SIIS no tiene baja. Vale ``True`` mientras el caso esté **ocupado** —hay un
    alta hecha (``ENVIADO``), una en vuelo (``EN_PROCESO``) o una de resultado
    desconocido (``INCIERTO``)— y ``NULL`` en el resto. Con el índice único
    ``(formulario, vigente)`` el motor admite todos los ``NULL`` que quiera pero
    un solo ``True`` por caso: es la unicidad condicional que MariaDB no da con
    ``UniqueConstraint(condition=…)`` (``supports_partial_indexes = False``).

    ``clave_persona_plan`` hace lo mismo una fila más arriba, pero entre **casos
    distintos** (SIIS-05): vale ``"<documento>:<id_programa>"`` mientras el envío
    esté vigente y ``NULL`` si no. Dos formularios del mismo DNI en el mismo plan
    no pueden tener los dos un envío vigente, y eso lo decide el motor: la
    comprobación en Python es un check-then-act y con dos procesos a la vez
    dejaba pasar las dos altas.
    """

    class Estado(models.TextChoices):
        EN_PROCESO = "EN_PROCESO", "En proceso"
        ENVIADO = "ENVIADO", "Enviado"
        INCOMPLETO = "INCOMPLETO", "Datos incompletos"
        RECHAZADO = "RECHAZADO", "Rechazado por SIIS"
        ERROR = "ERROR", "Error técnico"
        INCIERTO = "INCIERTO", "Resultado incierto"

    #: Estados que ocupan el caso: mientras haya uno, no se vuelve a llamar a SIIS.
    ESTADOS_VIGENTES = (Estado.EN_PROCESO, Estado.ENVIADO, Estado.INCIERTO)

    #: Pasado este tiempo, un ``EN_PROCESO`` dejó de ser «en vuelo» y es un
    #: proceso muerto entre el POST y el registro: se trata como incierto. Dos
    #: llamadas completas (connect 10 s + read 30 s) más margen.
    EN_PROCESO_VENCE = timedelta(minutes=5)

    #: Código con el que ``conciliar_envios_siis --liberar`` deja un envío que
    #: ECOM confirmó que no llegó. No es un intento fallido: no suma al tope de
    #: reintentos (:func:`~programas.services.proceso_masivo.casos_con_errores_agotados`).
    LIBERADO = "INCIERTO_LIBERADO"

    #: Rechazos que decidió Datañach **sin llamar a SIIS** (``siis_envio._reservar``): la
    #: pantalla no puede decir «Rechazado por SIIS» de un alta que SIIS nunca vio.
    CODIGOS_SIN_LLAMAR_A_SIIS = frozenset({"ALTA_DE_OFICIO", "EXCLUIDO_POR_LISTA", "DUPLICADO_LOCAL"})

    #: **No es una columna.** Lo marca el servicio en el objeto que devuelve:
    #: ``True`` si este intento lo hizo esta llamada, ``False`` si lo que volvió
    #: es un envío que ya estaba. Lo usa el freno para no contar como falla de
    #: SIIS un caso que simplemente ya estaba tomado.
    recien_intentado = False

    formulario = models.ForeignKey(
        Formulario, on_delete=models.CASCADE, related_name="envios_sis", verbose_name="Formulario"
    )
    estado = models.CharField(max_length=15, choices=Estado.choices, db_index=True)
    siis_id = models.PositiveIntegerField(null=True, blank=True, verbose_name="ID asignado por SIIS")
    id_programa = models.PositiveIntegerField(null=True, blank=True)
    id_funcion = models.PositiveIntegerField(null=True, blank=True)
    documento = models.CharField(max_length=20)
    # DATOS_INCOMPLETOS (local) o el ``error`` del manual: DATOS_INVALIDOS,
    # UNAUTHORIZED, ERROR_BD_LEGACY, ERROR_INTERNO; ERROR_TECNICO para red/catálogo.
    codigo_error = models.CharField(max_length=40, blank=True, default="")
    # ``{campo: [mensajes]}`` de SIIS (400) o ``{campo: motivo}`` local (INCOMPLETO).
    detalles = models.JSONField(default=dict, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    respuesta = models.JSONField(default=dict, blank=True)
    solicitado_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="envios_sis_solicitados"
    )
    # ``True`` mientras el caso esté ocupado; ``NULL`` si no. Nunca ``False``:
    # el índice único cuenta los ``False`` como iguales entre sí y bloquearía el
    # segundo intento fallido del mismo caso.
    vigente = models.BooleanField(null=True, default=None, editable=False)
    # ``"<documento>:<id_programa>"`` mientras el envío esté vigente, NULL si no
    # (o si falta alguno de los dos: sin DNI o sin plan no hay alta que duplicar).
    clave_persona_plan = models.CharField(max_length=40, null=True, blank=True, editable=False)
    # Cuándo se cerró el intento (cuándo contestó SIIS, o cuándo se concilió).
    resuelto_en = models.DateTimeField(null=True, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        # ``-pk`` desempata dos intentos en el mismo segundo (reintento inmediato).
        ordering = ["-creado", "-pk"]
        verbose_name = "Envío a SIIS"
        verbose_name_plural = "Envíos a SIIS"
        constraints = [
            # Sin ``condition``: MariaDB no crea índices parciales
            # (``supports_partial_indexes = False``). Varios NULL en un índice
            # único son legales en MariaDB, MySQL y SQLite, así que la columna
            # nullable emula el índice parcial sin depender de esa capacidad.
            models.UniqueConstraint(fields=["formulario", "vigente"], name="uniq_enviosiis_vigente_caso"),
            # SIIS-05 entre casos distintos. Misma técnica: la columna vale algo
            # solo mientras el envío esté vigente, así que los NULL no estorban.
            models.UniqueConstraint(fields=["clave_persona_plan"], name="uniq_enviosiis_persona_plan"),
        ]
        indexes = [
            # «¿esta persona ya está informada en este plan?», desde cualquier
            # caso y sin pasar por la clave. Sin el índice es un scan por alta.
            models.Index(fields=["documento", "id_programa"], name="idx_enviosiis_doc_plan"),
            # PERF-19: «el último envío de este caso» es una subconsulta correlacionada
            # --``WHERE formulario_id = ? ORDER BY creado DESC, id DESC LIMIT 1``-- que
            # corre por fila del recorte de candidatos. Con las tres columnas en orden
            # el motor lee una sola entrada hacia atrás en vez de ordenar los intentos.
            models.Index(fields=["formulario", "creado", "id"], name="idx_enviosiis_ultimo"),
        ]

    def __str__(self):
        return f"Formulario #{self.formulario_id} · {self.estado}"

    @staticmethod
    def clave_de(documento, id_programa):
        """``"<documento>:<id_programa>"``, o ``None`` si falta alguno.

        Sin DNI o sin plan no hay alta que duplicar —el payload saldría
        incompleto y no llega a SIIS—, así que esas filas quedan fuera del
        índice único en vez de chocar entre ellas.
        """
        documento = str(documento or "").strip()
        if not documento or id_programa is None:
            return None
        return f"{documento}:{id_programa}"[:40]

    def save(self, *args, **kwargs):
        """``vigente`` y ``clave_persona_plan`` se derivan del estado.

        Son invariantes, no datos aparte. Así ningún camino puede crear un
        ``ENVIADO`` que no ocupe el caso —que sería una puerta abierta al alta
        doble— ni un ``RECHAZADO`` que lo bloquee para siempre. Los cierres por
        ``update()`` escriben los tres campos juntos, por la misma razón.
        """
        self.vigente = True if self.estado in self.ESTADOS_VIGENTES else None
        self.clave_persona_plan = self.clave_de(self.documento, self.id_programa) if self.vigente else None
        if "update_fields" in kwargs and kwargs["update_fields"] is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "vigente", "clave_persona_plan"}
        return super().save(*args, **kwargs)

    @property
    def frenado_sin_llamar(self):
        """El rechazo es una regla de Datañach, no una respuesta de SIIS."""
        return self.estado == self.Estado.RECHAZADO and self.codigo_error in self.CODIGOS_SIN_LLAMAR_A_SIIS

    @property
    def estado_visible(self):
        """El rótulo del estado en pantalla, sin atribuirle a SIIS lo que frenó Datañach."""
        return "No informado" if self.frenado_sin_llamar else self.get_estado_display()

    @property
    def reintentable(self):
        """Solo los errores técnicos se reintentan solos; el resto pide corrección.

        Un ``INCIERTO`` **no** es reintentable a propósito: el POST pudo haber
        llegado. Se libera a mano con ``conciliar_envios_siis`` después de
        preguntarle a ECOM si el beneficiario quedó registrado.
        """
        return self.estado == self.Estado.ERROR

    @property
    def incierto(self):
        """No se sabe si SIIS registró el alta: ``INCIERTO`` o un ``EN_PROCESO`` viejo.

        Un ``EN_PROCESO`` que pasó :attr:`EN_PROCESO_VENCE` no es un POST en
        vuelo: es un proceso que murió entre el POST y el registro (gunicorn
        recicla el worker, el pod se reinicia, Ctrl+C a mitad de una corrida).
        """
        if self.estado == self.Estado.INCIERTO:
            return True
        return (
            self.estado == self.Estado.EN_PROCESO
            and self.creado is not None
            and timezone.now() - self.creado > self.EN_PROCESO_VENCE
        )


class AltaIntermediaSIIS(TimeStamped):
    """El alta de un beneficiario guardada acá en vez de mandada a SIIS.

    Es la misma tabla intermedia que tiene SIIS, pero de este lado: el proceso
    masivo arma el payload igual que siempre y, con ``--destino tabla``, lo
    escribe acá sin llamar a la API. Sirve para las dos cosas que se pidieron:
    revisar una corrida entera antes de que SIIS la vea --lo que hoy se hace a
    ojo con un caso de prueba--, y entregarle los datos al organismo para que
    los levante con un proceso propio.

    **Los campos son columnas de verdad, no un JSON.** Un JSON no se consulta
    desde SQL ni se exporta a una planilla, y el punto de esta tabla es que
    alguien la mire: ``WHERE loc_actual = 9`` tiene que poder escribirse.

    ``sincronizado`` es la pieza que evita que algo se quede acá para siempre.
    Una corrida con ``--destino siis`` **primero vacía esta tabla** --manda todo
    lo que tenga el flag en falso-- y recién después sigue con los casos nuevos.
    Al sincronizar se manda **lo guardado**, no un payload recalculado: es lo
    que se revisó. Si entre medio se corrigieron datos, hay que volver a
    guardarlo con ``--destino tabla`` para regenerarlo.

    Una fila por caso: volver a guardarlo pisa la anterior mientras no esté
    sincronizada.
    """

    formulario = models.OneToOneField(
        Formulario, on_delete=models.CASCADE, related_name="alta_intermedia", verbose_name="Formulario"
    )
    # --- Titular ---
    tdoc = models.PositiveSmallIntegerField(verbose_name="Tipo de documento")
    dni = models.PositiveIntegerField(db_index=True)
    cuil_pref = models.PositiveSmallIntegerField(null=True, blank=True)
    cuil_dig = models.PositiveSmallIntegerField(null=True, blank=True)
    apellido = models.CharField(max_length=50, blank=True, default="")
    nombre = models.CharField(max_length=50, blank=True, default="")
    sexo = models.CharField(max_length=1, blank=True, default="")
    est_civil = models.PositiveSmallIntegerField(null=True, blank=True)
    fecha_nacim = models.DateField(null=True, blank=True)
    prov_nacim = models.PositiveSmallIntegerField(null=True, blank=True)
    loc_nacim = models.PositiveSmallIntegerField(null=True, blank=True)
    celular = models.CharField(max_length=10, blank=True, default="")
    correo_electron = models.CharField(max_length=50, blank=True, default="")
    # --- Domicilio ---
    prov_actual = models.PositiveSmallIntegerField(null=True, blank=True)
    loc_actual = models.PositiveSmallIntegerField(null=True, blank=True)
    barrio_actual = models.CharField(max_length=50, blank=True, default="")
    calle_actual = models.CharField(max_length=50, blank=True, default="")
    nro_actual = models.PositiveIntegerField(null=True, blank=True)
    piso_actual = models.PositiveSmallIntegerField(null=True, blank=True)
    dpto_actual = models.CharField(max_length=50, blank=True, default="")
    # --- Programa ---
    id_plan_soc = models.PositiveIntegerField(null=True, blank=True)
    jurid = models.PositiveIntegerField(null=True, blank=True)
    id_fun_x_plan = models.PositiveIntegerField(null=True, blank=True)
    # --- Apoderado: obligatorio solo si el titular es menor ---
    dni_apoderado = models.PositiveIntegerField(null=True, blank=True)
    cuil_pref_apoderado = models.PositiveSmallIntegerField(null=True, blank=True)
    cuil_dig_apoderado = models.PositiveSmallIntegerField(null=True, blank=True)
    apellido_apoderado = models.CharField(max_length=50, blank=True, default="")
    nombre_apoderado = models.CharField(max_length=50, blank=True, default="")
    sexo_apoderado = models.CharField(max_length=1, blank=True, default="")
    fecha_nacim_apoderado = models.DateField(null=True, blank=True)
    # --- Sincronización ---
    sincronizado = models.BooleanField(default=False, db_index=True, verbose_name="Ya se informó a SIIS desde acá")
    sincronizado_en = models.DateTimeField(null=True, blank=True)
    envio = models.ForeignKey(
        "EnvioSIIS",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="altas_intermedias",
        verbose_name="Envío que la sincronizó",
    )
    guardado_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="altas_intermedias_guardadas"
    )

    class Meta:
        # Nombre legible desde SQL: el organismo la consulta sin pasar por Django.
        db_table = "siis_tabla_intermedia"
        ordering = ["-creado", "-pk"]
        verbose_name = "Alta en la tabla intermedia"
        verbose_name_plural = "Altas en la tabla intermedia"

    def __str__(self):
        marca = "sincronizada" if self.sincronizado else "pendiente"
        return f"Formulario #{self.formulario_id} · DNI {self.dni} · {marca}"


class ListaEspera(TimeStamped):
    """Persona validada-OK sin cupo disponible. La lógica de promoción depende
    de SIIS y queda fuera del alcance de esta versión; el modelo es la base."""

    formulario = models.ForeignKey(
        Formulario,
        on_delete=models.CASCADE,
        related_name="lista_espera",
        verbose_name="Formulario",
    )
    segmento = models.ForeignKey(
        Segmento,
        on_delete=models.CASCADE,
        related_name="lista_espera",
        verbose_name="Segmento",
    )
    posicion = models.PositiveIntegerField(verbose_name="Posición")
    promovido = models.BooleanField(default=False, verbose_name="Promovido")
    fecha_ingreso = models.DateField(default=timezone.localdate, editable=False, verbose_name="Fecha de ingreso")

    class Meta:
        verbose_name = "Lista de espera"
        verbose_name_plural = "Listas de espera"
        ordering = ["segmento", "posicion"]
        indexes = [
            models.Index(fields=["segmento", "promovido"]),
        ]

    def __str__(self):
        return f"{self.segmento.nombre} #{self.posicion}"


# ---------------------------------------------------------------------------
# Diseño del formulario por convocatoria (Cambio 58, RN-1..RN-3)
# ---------------------------------------------------------------------------


class MomentoFormulario(models.TextChoices):
    """En qué momento de la operación de un dispositivo se completa un formulario
    de su tipo (P17). Un tipo tiene a lo sumo uno por momento."""

    CREAR_DISPOSITIVO = "crear_dispositivo", "Crear dispositivo"
    # Lo responde cada institución sobre el edificio que crea, vincula o edita (Cambio 625).
    CREAR_EDIFICIO = "crear_edificio", "Crear edificio"
    INGRESO = "ingreso", "Ingreso de persona"
    ASIGNACION_PLAZA = "asignacion_plaza", "Asignación de plaza"
    NOVEDADES_TURNO = "novedades_turno", "Novedades del turno"
    EGRESO = "egreso", "Egreso"
    TRASLADO = "traslado", "Traslado"
    # El relevamiento edilicio que el territorial completa en la app de campo (Cambio 385).
    RELEVAMIENTO = "relevamiento", "Relevamiento"
    PROPIO = "propio", "Propio"


class DisenoFormulario(TimeStamped):
    """El formulario que ve la persona en una convocatoria: un **orden sobre el
    catálogo vivo** (RN-1) con grupos, textos, condiciones y campos propios.

    Nunca falta un requisito del catálogo ni sobra uno borrado: se genera por
    defecto desde la herencia al abrirlo por primera vez y se reconcilia cada
    vez que se sirve (``programas.services.diseno``). Cada guardado sube
    ``version``; cada caso guarda la foto de la definición que respondió (D3),
    así un caso viejo nunca se reinterpreta con un diseño posterior.

    **Dos dueños, un motor.** El dueño es la convocatoria (Becas) **o** un tipo de
    dispositivo con su ``momento`` (P17), nunca los dos. El de un tipo no hereda
    catálogo: nace vacío y se arma con grupos, textos, campos propios y condiciones.
    """

    convocatoria = models.OneToOneField(
        Convocatoria,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="diseno",
        verbose_name="Convocatoria",
    )
    tipo_dispositivo = models.ForeignKey(
        TipoDispositivo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="formularios",
        verbose_name="Tipo de dispositivo",
    )
    momento = models.CharField(
        max_length=30,
        choices=MomentoFormulario.choices,
        blank=True,
        default="",
        db_default="",
        verbose_name="Momento",
    )
    version = models.PositiveIntegerField(default=1, verbose_name="Versión")
    actualizado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Actualizado por",
    )
    # #339: lo que se borró del catálogo desde la última reconciliación. El ítem se va
    # con CASCADE (DAT-01) antes de que `reconciliar` lo vea, así que la señal
    # `pre_delete` deja acá qué era —{clave, titulo, padre, dependientes}— para que el
    # aviso lo nombre y el grupo automático vacío se limpie. `reconciliar` lo vacía.
    bajas_pendientes = models.JSONField(null=True, blank=True, verbose_name="Bajas del catálogo sin avisar")
    # Solo los formularios de un tipo (P17): uno con respuestas no se borra, se da de baja.
    # Deja de pedirse, lo respondido se sigue mostrando y «Reactivar» lo vuelve tal cual.
    dado_de_baja_en = models.DateTimeField(null=True, blank=True, verbose_name="Dado de baja el")

    class Meta:
        verbose_name = "Diseño de formulario"
        verbose_name_plural = "Diseños de formulario"
        constraints = [
            # Exactamente un dueño; el momento va lleno si y solo si el dueño es el tipo.
            models.CheckConstraint(
                condition=(
                    models.Q(convocatoria__isnull=False, tipo_dispositivo__isnull=True, momento="")
                    | (models.Q(convocatoria__isnull=True, tipo_dispositivo__isnull=False) & ~models.Q(momento=""))
                ),
                name="diseno_un_solo_dueno",
            ),
            # Sin `condition=`, a propósito (no existe en MySQL/MariaDB): los diseños de
            # convocatoria llevan `tipo_dispositivo` NULL y los NULL no chocan entre sí.
            models.UniqueConstraint(fields=["tipo_dispositivo", "momento"], name="uniq_diseno_tipo_momento"),
        ]

    def __str__(self):
        if self.tipo_dispositivo_id:
            return f"{self.get_momento_display()} de {self.tipo_dispositivo} · v{self.version}"
        return f"Formulario de {self.convocatoria} · v{self.version}"

    def tocar(self, usuario=None):
        """Cada guardado del constructor es una versión nueva (D8). El
        incremento va en la base (``F``): dos operadores a la vez no pierden
        una versión."""
        campos = {"version": models.F("version") + 1, "modificado": timezone.now()}
        if usuario is not None:
            campos["actualizado_por"] = usuario
        type(self).objects.filter(pk=self.pk).update(**campos)
        self.refresh_from_db(fields=["version", "actualizado_por", "modificado"])


class ItemDiseno(TimeStamped):
    """Un ítem del diseño: grupo (contenedor con título), campo (del catálogo o
    propio de la convocatoria) o texto (párrafo informativo). RN-2: el
    catálogo es dueño de texto, tipo, opciones, presentación, obligatorio y
    canal del requisito; el diseño es dueño de orden, grupo, condición y una
    etiqueta opcional. Los campos propios (D2) tienen todo acá, en ``propio``.
    """

    class Tipo(models.TextChoices):
        GRUPO = "grupo", "Grupo"
        CAMPO = "campo", "Campo"
        TEXTO = "texto", "Texto"

    diseno = models.ForeignKey(
        DisenoFormulario,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="Diseño",
    )
    tipo = models.CharField(max_length=10, choices=Tipo.choices, verbose_name="Tipo de ítem")
    # Clave estable del ítem: ``g-…`` grupos, ``pg-<pk>`` preguntas generales,
    # ``rn-<pk>`` requisitos, ``cp-…`` campos propios, ``t-…`` textos. Es la
    # clave de la respuesta en el caso y de la fuente en una condición.
    clave = models.CharField(max_length=60, verbose_name="Clave")
    padre = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="hijos",
        verbose_name="Grupo contenedor",
    )
    orden = models.PositiveIntegerField(default=0, verbose_name="Orden")
    # Sobreescribe el texto del catálogo (campos) o es el título (grupos).
    etiqueta = models.CharField(max_length=240, blank=True, verbose_name="Etiqueta")
    subtitulo = models.CharField(max_length=240, blank=True, verbose_name="Subtítulo")
    # Párrafo de los ítems TEXTO (texto plano; los links se detectan al mostrar, D13).
    texto = models.TextField(blank=True, verbose_name="Texto")
    # RED-40: ver la nota de `GrupoRequisito.condicion_defecto`.
    condicion = models.JSONField(
        null=True,
        blank=True,
        validators=[validar_condicion_json],
        verbose_name="Condición",
    )
    # Canal de los grupos y de los campos propios; los del catálogo usan el suyo.
    canal = models.CharField(
        max_length=10,
        choices=CanalFormulario.choices,
        default=CanalFormulario.AMBOS,
        verbose_name="Se pide en",
    )
    pregunta = models.ForeignKey(
        PreguntaGlobal,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Requisito general",
    )
    requisito = models.ForeignKey(
        RequisitoNativo,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Requisito nativo",
    )
    grupo_catalogo = models.ForeignKey(
        GrupoRequisito,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Grupo del catálogo",
    )
    # Campo propio de la convocatoria: {texto, tipo, opciones, presentacion, obligatorio}.
    propio = models.JSONField(null=True, blank=True, verbose_name="Campo propio")
    # Grupo repetible (#1493): ``{etiqueta_fila, texto_boton}`` si el grupo es un loop
    # —la persona responde sus preguntas una vez por fila—; ``None`` para un grupo común.
    # Solo un grupo propio del diseño puede serlo (RN-L3).
    repeticion = models.JSONField(null=True, blank=True, verbose_name="Repetible")

    class Meta:
        verbose_name = "Ítem del diseño"
        verbose_name_plural = "Ítems del diseño"
        ordering = ["orden", "id"]
        constraints = [
            models.UniqueConstraint(fields=["diseno", "clave"], name="uniq_item_diseno_clave"),
        ]
        indexes = [models.Index(fields=["diseno", "padre", "orden"], name="prog_item_diseno_orden_idx")]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.clave}"

    @property
    def es_grupo(self):
        return self.tipo == self.Tipo.GRUPO

    @property
    def es_campo(self):
        return self.tipo == self.Tipo.CAMPO

    @property
    def es_texto(self):
        return self.tipo == self.Tipo.TEXTO

    @property
    def es_propio(self):
        return self.es_campo and self.propio is not None

    @property
    def es_repetible(self):
        return self.es_grupo and isinstance(self.repeticion, dict)

    @property
    def objeto_catalogo(self):
        return self.pregunta if self.pregunta_id else (self.requisito if self.requisito_id else None)

    @property
    def canal_efectivo(self):
        """El canal lo decide el catálogo para sus requisitos (RN-2)."""
        objeto = self.objeto_catalogo
        return objeto.canal if objeto is not None else self.canal

    @property
    def titulo(self):
        """Lo que ve la persona: la etiqueta del diseño o el texto del catálogo."""
        if self.etiqueta:
            return self.etiqueta
        if self.es_grupo:
            return self.grupo_catalogo.nombre if self.grupo_catalogo_id else ""
        objeto = self.objeto_catalogo
        if objeto is not None:
            return objeto.texto
        return (self.propio or {}).get("texto", "")

    def se_pide_en(self, canal):
        """¿Este ítem entra en ``canal``? (``None`` = todos)."""
        if not canal:
            return True
        return self.canal_efectivo in (CanalFormulario.AMBOS, canal)


class RespuestasDeFormulario(TimeStamped):
    """Lo que se respondió en un formulario de un tipo de dispositivo (P17), con la
    **foto** de la definición que se tenía delante y su ``version``, como
    ``Formulario.definicion``/``respuestas`` de Becas: lo respondido nunca se
    reinterpreta con un diseño posterior.

    Abstracta: cada momento tiene su modelo concreto con **su** dueño y su restricción
    única (el alta, por dispositivo; el ingreso, por estadía…). Una sola tabla con una
    FK anulable por momento no podría decir «una por dispositivo» para el alta: en
    MySQL/MariaDB los NULL no chocan en un UNIQUE y la restricción condicional no
    existe. El servicio (`programas.services.respuestas_dispositivo`) trabaja sobre
    cualquiera de ellas.

    ``respuestas`` es ``{clave: valor}``. Al guardar con un diseño nuevo, una clave que
    el diseño ya no tiene **no se borra**: queda en ``respuestas`` y su definición en
    ``anteriores`` (``{clave: {"campo": …, "version": n}}``), para poder leerla.
    """

    diseno = models.ForeignKey(
        DisenoFormulario,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="Formulario",
    )
    definicion = models.JSONField(default=dict, verbose_name="Foto de la definición")
    version = models.PositiveIntegerField(default=1, verbose_name="Versión respondida")
    respuestas = models.JSONField(default=dict, blank=True, verbose_name="Respuestas")
    anteriores = models.JSONField(default=dict, blank=True, verbose_name="Campos de versiones anteriores")
    actualizado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Actualizado por",
    )

    class Meta:
        abstract = True


class RespuestasAltaDispositivo(RespuestasDeFormulario):
    """Las respuestas del formulario «Crear dispositivo» de un dispositivo: una fila
    por (dispositivo, formulario). Cambiar el tipo del dispositivo deja la fila del
    tipo anterior como estaba y abre otra."""

    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.CASCADE,
        related_name="respuestas_alta",
        verbose_name="Dispositivo",
    )

    class Meta:
        verbose_name = "Respuestas del alta de un dispositivo"
        verbose_name_plural = "Respuestas del alta de dispositivos"
        constraints = [
            models.UniqueConstraint(fields=["dispositivo", "diseno"], name="uniq_respuestas_alta_dispositivo_diseno"),
        ]

    def __str__(self):
        return f"Alta de {self.dispositivo_id} · v{self.version}"


class AdjuntoRespuestaAlta(TimeStamped):
    """Un archivo respondido en un campo ARCHIVO del formulario «Crear dispositivo».
    Con varias filas para la misma clave vale la más nueva."""

    respuestas = models.ForeignKey(
        RespuestasAltaDispositivo,
        on_delete=models.CASCADE,
        related_name="adjuntos",
        verbose_name="Respuestas",
    )
    clave = models.CharField(max_length=60, verbose_name="Clave del campo")
    # Grupo repetible (#1493): el ``_fila`` de la respuesta a la que pertenece el archivo
    # cuando el campo está dentro de un loop; vacío para un campo suelto. Es el id estable
    # de la fila, no su posición: quitar otra fila no corre el archivo.
    fila = models.CharField(max_length=36, blank=True, default="", db_default="", verbose_name="Fila del loop")
    archivo = models.FileField(upload_to=ruta_formulario_dispositivo, verbose_name="Archivo")

    class Meta:
        verbose_name = "Archivo del alta de un dispositivo"
        verbose_name_plural = "Archivos del alta de dispositivos"
        ordering = ["-creado", "-id"]

    def __str__(self):
        return f"{self.clave} de {self.respuestas_id}"


class RespuestasAltaEdificio(RespuestasDeFormulario):
    """Lo que una institución respondió en el formulario «Crear edificio» de su tipo sobre un
    edificio: una fila por (edificio, institución, formulario). En un predio compartido cada
    institución tiene la suya (Cambio 625); desvincularse no la borra."""

    edificio = models.ForeignKey(
        Edificio,
        on_delete=models.CASCADE,
        related_name="respuestas_alta",
        verbose_name="Edificio",
    )
    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.CASCADE,
        related_name="respuestas_edificios",
        verbose_name="Institución",
    )

    class Meta:
        verbose_name = "Respuestas del alta de un edificio"
        verbose_name_plural = "Respuestas del alta de edificios"
        constraints = [
            models.UniqueConstraint(
                fields=["edificio", "dispositivo", "diseno"], name="uniq_respuestas_edificio_disp_diseno"
            ),
        ]

    def __str__(self):
        return f"Edificio {self.edificio_id} · institución {self.dispositivo_id} · v{self.version}"


class AdjuntoRespuestaAltaEdificio(TimeStamped):
    """Un archivo respondido en un campo ARCHIVO del formulario «Crear edificio». Con varias
    filas para la misma clave vale la más nueva. Mismo prefijo de `/media/` que el de «Crear
    dispositivo»: la regla de acceso la decide `core.views.media`."""

    respuestas = models.ForeignKey(
        RespuestasAltaEdificio,
        on_delete=models.CASCADE,
        related_name="adjuntos",
        verbose_name="Respuestas",
    )
    clave = models.CharField(max_length=60, verbose_name="Clave del campo")
    # Grupo repetible (#1493): el ``_fila`` de la respuesta a la que pertenece el archivo
    # cuando el campo está dentro de un loop; vacío para un campo suelto. Es el id estable
    # de la fila, no su posición: quitar otra fila no corre el archivo.
    fila = models.CharField(max_length=36, blank=True, default="", db_default="", verbose_name="Fila del loop")
    archivo = models.FileField(upload_to=ruta_formulario_dispositivo, verbose_name="Archivo")

    class Meta:
        verbose_name = "Archivo del alta de un edificio"
        verbose_name_plural = "Archivos del alta de edificios"
        ordering = ["-creado", "-id"]

    def __str__(self):
        return f"{self.clave} de {self.respuestas_id}"


class RespuestasIngresoEstadia(RespuestasDeFormulario):
    """Lo respondido en el formulario «Ingreso» del tipo al alojar a una persona: una fila por
    (estadía, formulario). Se escribe en la transacción del ingreso; la estadía no cambia."""

    estadia = models.ForeignKey(
        Estadia,
        on_delete=models.CASCADE,
        related_name="respuestas_ingreso",
        verbose_name="Estadía",
    )

    class Meta:
        verbose_name = "Respuestas del ingreso de una estadía"
        verbose_name_plural = "Respuestas del ingreso de estadías"
        constraints = [
            models.UniqueConstraint(fields=["estadia", "diseno"], name="uniq_respuestas_ingreso_estadia_diseno"),
        ]

    def __str__(self):
        return f"Ingreso de la estadía {self.estadia_id} · v{self.version}"


class AdjuntoRespuestaIngreso(TimeStamped):
    """Un archivo respondido en un campo ARCHIVO del formulario de ingreso. Con varias filas
    para la misma clave vale la más nueva."""

    respuestas = models.ForeignKey(
        RespuestasIngresoEstadia,
        on_delete=models.CASCADE,
        related_name="adjuntos",
        verbose_name="Respuestas",
    )
    clave = models.CharField(max_length=60, verbose_name="Clave del campo")
    # Grupo repetible (#1493): el ``_fila`` de la respuesta a la que pertenece el archivo
    # cuando el campo está dentro de un loop; vacío para un campo suelto. Es el id estable
    # de la fila, no su posición: quitar otra fila no corre el archivo.
    fila = models.CharField(max_length=36, blank=True, default="", db_default="", verbose_name="Fila del loop")
    archivo = models.FileField(upload_to=ruta_formulario_estadia, verbose_name="Archivo")

    class Meta:
        verbose_name = "Archivo del ingreso de una estadía"
        verbose_name_plural = "Archivos del ingreso de estadías"
        ordering = ["-creado", "-id"]

    def __str__(self):
        return f"{self.clave} de {self.respuestas_id}"


class RespuestasEgresoEstadia(RespuestasDeFormulario):
    """Lo respondido en el formulario «Egreso» del tipo al dar de baja a una persona: una fila
    por (estadía, formulario)."""

    estadia = models.ForeignKey(
        Estadia,
        on_delete=models.CASCADE,
        related_name="respuestas_egreso",
        verbose_name="Estadía",
    )

    class Meta:
        verbose_name = "Respuestas del egreso de una estadía"
        verbose_name_plural = "Respuestas del egreso de estadías"
        constraints = [
            models.UniqueConstraint(fields=["estadia", "diseno"], name="uniq_respuestas_egreso_estadia_diseno"),
        ]

    def __str__(self):
        return f"Egreso de la estadía {self.estadia_id} · v{self.version}"


class AdjuntoRespuestaEgreso(TimeStamped):
    """Un archivo respondido en un campo ARCHIVO del formulario de egreso."""

    respuestas = models.ForeignKey(
        RespuestasEgresoEstadia,
        on_delete=models.CASCADE,
        related_name="adjuntos",
        verbose_name="Respuestas",
    )
    clave = models.CharField(max_length=60, verbose_name="Clave del campo")
    # Grupo repetible (#1493): el ``_fila`` de la respuesta a la que pertenece el archivo
    # cuando el campo está dentro de un loop; vacío para un campo suelto. Es el id estable
    # de la fila, no su posición: quitar otra fila no corre el archivo.
    fila = models.CharField(max_length=36, blank=True, default="", db_default="", verbose_name="Fila del loop")
    archivo = models.FileField(upload_to=ruta_formulario_estadia, verbose_name="Archivo")

    class Meta:
        verbose_name = "Archivo del egreso de una estadía"
        verbose_name_plural = "Archivos del egreso de estadías"
        ordering = ["-creado", "-id"]

    def __str__(self):
        return f"{self.clave} de {self.respuestas_id}"


class RespuestasRelevamiento(RespuestasDeFormulario):
    """Lo que el territorial respondió en el formulario «Relevamiento» del tipo (Cambio 385).

    Una fila por relevamiento edilicio, creada **al recibir el resultado** con la foto de la
    definición vigente en ese momento (D4). Complementa —no reemplaza— criticidad,
    observaciones y fotos de `InspeccionEdificio`.

    ``version_capturada`` es la versión con la que la app dice haber capturado (opcional); si
    difiere de ``version`` el diseño cambió en el medio y se acepta con una línea en
    ``observaciones_carga`` (como G1-16 de Becas).
    """

    inspeccion = models.OneToOneField(
        InspeccionEdificio,
        on_delete=models.CASCADE,
        related_name="respuestas_formulario",
        verbose_name="Relevamiento",
    )
    version_capturada = models.PositiveIntegerField(null=True, blank=True, verbose_name="Versión capturada por la app")
    observaciones_carga = models.TextField(blank=True, default="", verbose_name="Observaciones de la carga")

    class Meta:
        verbose_name = "Respuestas de un relevamiento edilicio"
        verbose_name_plural = "Respuestas de relevamientos edilicios"

    def __str__(self):
        return f"Relevamiento {self.inspeccion_id} · v{self.version}"


class AdjuntoRespuestaRelevamiento(TimeStamped):
    """Un archivo respondido en un campo ARCHIVO del formulario «Relevamiento».

    Cuelga del **relevamiento** y no de ``RespuestasRelevamiento``: la app sin conexión puede
    mandar el archivo antes que el resultado, y la fila de respuestas todavía no existe. Con
    varias filas para la misma clave vale la más nueva. ``uuid_cliente`` hace idempotente el
    reenvío; es un ``unique`` sobre una columna anulable (no un ``UniqueConstraint``
    condicional, que MySQL/MariaDB no tienen).
    """

    inspeccion = models.ForeignKey(
        InspeccionEdificio,
        on_delete=models.CASCADE,
        related_name="adjuntos_formulario",
        verbose_name="Relevamiento",
    )
    clave = models.CharField(max_length=60, verbose_name="Clave del campo")
    # Grupo repetible (#1493): el ``_fila`` de la respuesta a la que pertenece el archivo
    # cuando el campo está dentro de un loop; vacío para un campo suelto. Es el id estable
    # de la fila, no su posición: quitar otra fila no corre el archivo.
    fila = models.CharField(max_length=36, blank=True, default="", db_default="", verbose_name="Fila del loop")
    archivo = models.FileField(
        upload_to=ruta_formulario_dispositivo, validators=[validar_adjunto], verbose_name="Archivo"
    )
    cargado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Cargado por",
    )
    uuid_cliente = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Identificador del archivo (app)",
    )

    class Meta:
        verbose_name = "Archivo de un relevamiento edilicio"
        verbose_name_plural = "Archivos de relevamientos edilicios"
        ordering = ["-creado", "-id"]

    def __str__(self):
        return f"{self.clave} de {self.inspeccion_id}"


class CorridaSiis(TimeStamped):
    """Una ejecución masiva del circuito validar → aprobar → informar el alta.

    Es lo que la pantalla lee para mostrar el avance, y lo que impide que se
    lancen dos a la vez. El proceso corre en un hilo del pod; por eso lo que
    importa acá es el **latido**: cuando el pod se recicla no queda nadie para
    escribir que murió, así que la interrupción se deduce de un latido viejo en
    vez de guardarse como estado. Un estado que depende de que lo escriba el
    proceso caído es un estado que nunca se ve.
    """

    class Estado(models.TextChoices):
        EN_CURSO = "EN_CURSO", "En curso"
        TERMINADA = "TERMINADA", "Terminada"
        CANCELADA = "CANCELADA", "Cancelada"
        DETENIDA = "DETENIDA", "Detenida"

    # Sin señal por más de esto, se da por interrumpida. Cinco minutos no es un
    # número redondo: un solo caso son hasta tres llamadas a SIIS —token,
    # compatibilidad y alta—, que desde SIIS-09 tienen un timeout cada una y en
    # el peor caso suman los 55 s del presupuesto de red
    # (``core.integraciones.CADENAS["becas · aprobar un caso"]``; antes de
    # SIIS-09 eran 10 + 30 s cada una, o sea dos minutos justos). Con el umbral
    # en dos minutos, **un** caso lento alcanzaba para que la corrida se
    # declarara muerta a sí misma y la pantalla dejara lanzar otra con el hilo
    # viejo todavía mandando altas (SIIS-03).
    LATIDO_VENCIDO = timedelta(minutes=5)

    programa = models.ForeignKey(ProgramaSiis, on_delete=models.CASCADE, related_name="corridas_siis")
    solicitada_por = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="corridas_siis_solicitadas"
    )
    total_pedido = models.PositiveIntegerField(verbose_name="Casos a procesar")
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.EN_CURSO, db_index=True)
    latido = models.DateTimeField(null=True, blank=True, verbose_name="Última señal de vida")
    cancelacion_pedida = models.BooleanField(default=False, verbose_name="Se pidió frenar")
    finalizada = models.DateTimeField(null=True, blank=True)
    mensaje = models.TextField(blank=True, default="", verbose_name="Por qué terminó")

    mirados = models.PositiveIntegerField(default=0)
    elegidos = models.PositiveIntegerField(default=0)
    aprobados = models.PositiveIntegerField(default=0)
    lista_espera = models.PositiveIntegerField(default=0)
    # Casos que SIIS declaró incompatibles con el programa. En la pantalla del
    # caso eso es una advertencia y decide el revisor (Cambio 81); en una corrida
    # no hay revisor, así que quedan contados y sin tocar (BEC-11).
    #
    # ``db_default`` además de ``default``: el default de Python lo pone Django al
    # armar el INSERT, y entre la migración y el rollout el pod viejo —que no
    # conoce la columna— manda un INSERT sin ella. Con MariaDB y MySQL en
    # STRICT_TRANS_TABLES eso es un ERROR 1364 contra una columna NOT NULL sin
    # default de base; con el DEFAULT 0 escrito en el esquema, entra.
    incompatibles = models.PositiveIntegerField(default=0, db_default=0, verbose_name="Incompatibles según SIIS")
    altas = models.PositiveIntegerField(default=0)
    incompletos = models.PositiveIntegerField(default=0)
    rechazados = models.PositiveIntegerField(default=0)
    errores = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Corrida masiva a SIIS"
        verbose_name_plural = "Corridas masivas a SIIS"
        ordering = ["-creado"]

    def __str__(self):
        return f"{self.programa.nombre} · {self.get_estado_display()} · {self.elegidos}/{self.total_pedido}"

    @property
    def interrumpida(self):
        """¿Dice que corre pero hace rato que no da señales?"""
        if self.estado != self.Estado.EN_CURSO:
            return False
        referencia = self.latido or self.creado
        return timezone.now() - referencia > self.LATIDO_VENCIDO

    @property
    def salteados(self):
        """Candidatos que se miraron y se descartaron por datos faltantes."""
        return max(self.mirados - self.elegidos, 0)

    @property
    def progreso(self):
        """Porcentaje 0-100 para la barra de avance."""
        if not self.total_pedido:
            return 0
        return min(int(self.elegidos * 100 / self.total_pedido), 100)

    @classmethod
    def en_curso(cls):
        """La corrida viva, o ``None``.

        Una interrumpida **no** cuenta: no hay nadie ejecutándola, así que no
        puede bloquear el lanzamiento de otra.
        """
        for corrida in cls.objects.filter(estado=cls.Estado.EN_CURSO).order_by("-creado"):
            if not corrida.interrumpida:
                return corrida
        return None


# ---------------------------------------------------------------------------
# Emergencia · configuración (PR 1 del módulo): SLA de la mesa y catálogo de kits
# ---------------------------------------------------------------------------


class SLAEmergencia(TimeStamped):
    """Parámetros de la mesa de Emergencia. **Una fila por programa** (pantalla «Plazos de atención»).

    Los objetivos son los minutos que tiene cada tramo del caso antes de quedar fuera de
    SLA; el semáforo se calcula al leer, así que cambiarlos mueve el de todos los casos
    abiertos. La vigencia de la derivación y los minutos sin avance, en cambio, solo
    afectan a lo que se crea después (RN-5.5). Cada cambio deja ``TrazaConfiguracion``.

    ``db_default`` además de ``default`` en todas las columnas con valor de fábrica: el
    default de Python lo pone el ORM al armar el INSERT, y con el esquema adelantado y el
    código viejo —lo que deja un rollback— ese INSERT no existe. Con el DEFAULT escrito en
    la base, una fila creada a mano o por un seed viejo nace con los valores acordados.
    """

    VIGENCIA_MINIMA_MIN = 30
    UMBRAL_MINIMO_PCT = 50
    UMBRAL_MAXIMO_PCT = 95

    programa = models.OneToOneField(
        Programa,
        on_delete=models.PROTECT,
        related_name="sla_emergencia",
        verbose_name="Programa",
    )
    nombre_evento = models.CharField(
        max_length=120,
        default="Emergencia",
        db_default="Emergencia",
        verbose_name="Nombre del evento",
        help_text="Se muestra en el tablero y en el encabezado de la bandeja de casos.",
    )
    objetivo_tomar_min = models.PositiveIntegerField(
        default=15,
        db_default=15,
        validators=[MinValueValidator(1)],
        verbose_name="Objetivo para tomar el caso (min)",
        help_text="Minutos desde que entra el caso hasta que un operador lo toma.",
    )
    objetivo_derivar_min = models.PositiveIntegerField(
        default=30,
        db_default=30,
        validators=[MinValueValidator(1)],
        verbose_name="Objetivo para derivar (min)",
        help_text="Minutos desde que se toma el caso hasta que se deriva a un dispositivo.",
    )
    objetivo_aceptar_min = models.PositiveIntegerField(
        default=120,
        db_default=120,
        validators=[MinValueValidator(1)],
        verbose_name="Objetivo para aceptar la derivación (min)",
        help_text="Minutos que tiene el dispositivo para aceptar o rechazar la derivación.",
    )
    objetivo_alojar_min = models.PositiveIntegerField(
        default=60,
        db_default=60,
        validators=[MinValueValidator(1)],
        verbose_name="Objetivo para alojar (min)",
        help_text="Minutos desde que la familia llega al dispositivo hasta que queda alojada.",
    )
    vigencia_derivacion_min = models.PositiveIntegerField(
        default=720,
        db_default=720,
        validators=[MinValueValidator(VIGENCIA_MINIMA_MIN)],
        verbose_name="Vigencia de la derivación (min)",
        help_text="Mínimo 30. Vale para las derivaciones nuevas; las ya creadas conservan su vencimiento.",
    )
    sin_avance_min = models.PositiveIntegerField(
        default=60,
        db_default=60,
        validators=[MinValueValidator(0)],
        verbose_name="Minutos sin avance antes de devolver a la bandeja",
        help_text="Con 0 el caso tomado no vuelve solo a la bandeja.",
    )
    ingreso_sin_movimiento_h = models.PositiveIntegerField(
        default=6,
        db_default=6,
        validators=[MinValueValidator(0)],
        verbose_name="Horas de un ingreso aceptado sin movimiento antes de avisar",
        help_text="La bandeja y la ficha avisan «Aceptado sin movimiento». No vence nada. Con 0 no se avisa.",
    )
    umbral_por_vencer_pct = models.PositiveSmallIntegerField(
        default=80,
        db_default=80,
        validators=[MinValueValidator(UMBRAL_MINIMO_PCT), MaxValueValidator(UMBRAL_MAXIMO_PCT)],
        verbose_name="Umbral «por vencer» (%)",
        help_text="Entre 50 y 95. Porcentaje del objetivo desde el que el caso se marca por vencer.",
    )
    inicio_evento = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Inicio del evento",
        help_text="Desde cuándo se cuenta lo recibido y lo consumido en Abastecimiento. Sin fecha, no se calcula.",
    )

    class Meta:
        verbose_name = "SLA de Emergencia"
        verbose_name_plural = "SLA de Emergencia"

    def __str__(self):
        return f"SLA de {self.nombre_evento}"

    def clean(self):
        super().clean()
        if self.inicio_evento is not None and self.inicio_evento > timezone.now():
            raise ValidationError({"inicio_evento": "El inicio del evento no puede ser una fecha futura."})


class TipoKit(TimeStamped):
    """Ítem del catálogo de kits de Emergencia (RN-4.7).

    **Nunca se borra**: las líneas de las entregas lo referencian. Se desactiva, y deja de
    ofrecerse en las entregas nuevas sin desaparecer de las viejas.
    """

    nombre = models.CharField(max_length=80, unique=True, verbose_name="Nombre")
    unidad = models.CharField(
        max_length=30,
        verbose_name="Unidad",
        help_text="Cómo se cuenta: kit, unidad, bidón…",
    )
    activo = models.BooleanField(default=True, db_default=True, verbose_name="Activo")
    orden = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Orden")

    class ModoRegla(models.TextChoices):
        SIN_REGLA = "", "Sin regla"
        DOTACION = "DOTACION", "Dotación (una vez)"
        REPOSICION = "REPOSICION", "Reposición (cada N días)"

    class PorRegla(models.TextChoices):
        PERSONA = "PERSONA", "Persona"
        FAMILIA = "FAMILIA", "Familia"
        LACTANTE = "LACTANTE", "Lactante"

    # Regla de consumo (análisis 009, RN-009-15): con qué estima la solapa «Abastecimiento»
    # de E8 lo que necesita cada dispositivo. «Sin regla» = el ítem no se calcula. Los cuatro
    # son ``blank=True``: si no, el ``full_clean`` del servicio rechazaría los ítems que ya
    # existen (nacen sin regla) y «Insumos» dejaría de poder editarlos.
    regla_modo = models.CharField(
        max_length=12,
        choices=ModoRegla.choices,
        blank=True,
        default="",
        db_default="",
        verbose_name="Regla de consumo",
        help_text="Dotación: una vez por unidad. Reposición: se consume cada N días.",
    )
    regla_cantidad = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(decimal.Decimal("0.01"))],
        verbose_name="Consumo por unidad",
        help_text="Cuánto consume cada persona, familia o lactante. No es stock. Ej.: 3 raciones por persona cada 1 día.",
    )
    regla_por = models.CharField(
        max_length=10,
        choices=PorRegla.choices,
        blank=True,
        default="",
        db_default="",
        verbose_name="Por",
    )
    regla_cada_dias = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name="Cada (días)",
        help_text="Solo en reposición: cada cuántos días se consume esa cantidad.",
    )

    class Meta:
        verbose_name = "Tipo de kit"
        verbose_name_plural = "Tipos de kit"
        ordering = ["orden", "nombre"]

    def __str__(self):
        return f"{self.nombre} ({self.unidad})"

    def clean(self):
        """La regla completa o vacía (RN-009-15): una regla a medias daría un consumo infinito o cero."""
        super().clean()
        errores = {}
        obligatorio = "Obligatorio con esta regla."
        if self.regla_modo == self.ModoRegla.SIN_REGLA:
            for campo, valor in (
                ("regla_cantidad", self.regla_cantidad),
                ("regla_por", self.regla_por),
                ("regla_cada_dias", self.regla_cada_dias),
            ):
                if valor not in (None, ""):
                    errores[campo] = "Sin regla de consumo, este dato va vacío."
        else:
            if self.regla_cantidad is None:
                errores["regla_cantidad"] = obligatorio
            if not self.regla_por:
                errores["regla_por"] = obligatorio
            if self.regla_modo == self.ModoRegla.REPOSICION and self.regla_cada_dias is None:
                errores["regla_cada_dias"] = "En reposición hay que decir cada cuántos días."
            if self.regla_modo == self.ModoRegla.DOTACION and self.regla_cada_dias is not None:
                errores["regla_cada_dias"] = "La dotación se entrega una vez: va sin días."
        if errores:
            raise ValidationError(errores)

    def delete(self, *args, **kwargs):
        raise ValidationError("Los tipos de kit no se eliminan: se desactivan.")


class TrazaConfiguracionQuerySet(models.QuerySet):
    """Evita vías masivas de mutación para una auditoría solo-aditiva."""

    def update(self, **kwargs):
        raise ValidationError("Las trazas de configuración son inmutables.")

    def delete(self):
        raise ValidationError("Las trazas de configuración no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de configuración son inmutables.")


class TrazaConfiguracionManager(models.Manager.from_queryset(TrazaConfiguracionQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de configuración son inmutables.")


class TrazaConfiguracion(models.Model):
    """Historial inmutable de la configuración de Emergencia («Insumos» y «Plazos de atención»): un cambio por fila.

    Es lo que le permite a la mesa explicar por qué un caso dejó de estar fuera de SLA:
    quién cambió qué, cuándo, y de qué valor a cuál. No hereda ``TimeStamped`` porque una
    fila que no se modifica no tiene ``modificado`` (igual que ``TrazaDispositivo``).
    """

    class Objeto(models.TextChoices):
        SLA = "SLA", "SLA"
        TIPO_KIT = "TIPO_KIT", "Tipo de kit"

    programa = models.ForeignKey(
        Programa,
        on_delete=models.PROTECT,
        related_name="trazas_configuracion",
        verbose_name="Programa",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trazas_configuracion_emergencia",
        verbose_name="Usuario",
    )
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")
    objeto = models.CharField(max_length=20, choices=Objeto.choices, verbose_name="Objeto")
    objeto_id = models.PositiveBigIntegerField(null=True, blank=True, verbose_name="Id del objeto")
    campo = models.CharField(max_length=60, verbose_name="Campo")
    valor_anterior = models.CharField(max_length=255, blank=True, verbose_name="Valor anterior")
    valor_nuevo = models.CharField(max_length=255, blank=True, verbose_name="Valor nuevo")
    objects = TrazaConfiguracionManager()

    class Meta:
        verbose_name = "Traza de configuración de Emergencia"
        verbose_name_plural = "Trazas de configuración de Emergencia"
        ordering = ["creado_en", "id"]
        base_manager_name = "objects"
        default_manager_name = "objects"

    def __str__(self):
        return f"{self.get_objeto_display()} · {self.campo}: {self.valor_anterior or '—'} → {self.valor_nuevo or '—'}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Las trazas de configuración son inmutables.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Las trazas de configuración no se eliminan.")


# ---------------------------------------------------------------------------
# Emergencia · el caso y la mesa (PR 2 del módulo)
# ---------------------------------------------------------------------------


class GrupoFamiliar(TimeStamped):
    """La familia que se evacúa: quién responde y cuántos son, como lo declaró quien relevó.

    Las cantidades son **lo declarado** en el Formulario 1, no personas con nombre: los
    integrantes se vuelven ``IntegranteGrupo`` recién cuando el dispositivo confirma cada
    ficha (etapa 3). ``total_declarado`` lo calcula el servidor (RN-1.2) y es el tamaño del
    grupo para toda la vida del caso: plazas a pedir y fichas a confirmar.

    ``responsable_aparte`` dice cómo se leen las cantidades: con ``True`` son los
    acompañantes y el responsable suma uno más; con ``False`` (los casos anteriores y los
    envíos de una app vieja) el responsable ya está contado adentro.
    """

    class Traslado(models.TextChoices):
        BOMBEROS = "BOMBEROS", "Bomberos"
        EJERCITO = "EJERCITO", "Ejército"
        DEFENSA_CIVIL = "DEFENSA_CIVIL", "Defensa Civil"
        POLICIA = "POLICIA", "Policía"
        MUNICIPIO = "MUNICIPIO", "Municipio"
        AUTOEVACUADO = "AUTOEVACUADO", "Autoevacuado"
        OTRA = "OTRA", "Otra"

    #: Las seis cantidades del paso 2 del Formulario 1, en el orden de la tabla.
    CANTIDADES = ("menores_f", "menores_m", "adultos_f", "adultos_m", "mayores_f", "mayores_m")

    responsable = models.ForeignKey(
        Ciudadano,
        on_delete=models.PROTECT,
        related_name="grupos_emergencia",
        verbose_name="Responsable",
    )
    traslado = models.CharField(max_length=20, choices=Traslado.choices, verbose_name="Fuerza que traslada")
    traslado_otro = models.CharField(max_length=120, blank=True, verbose_name="Otra fuerza que traslada")
    menores_f = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Menores de 16 · femenino")
    menores_m = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Menores de 16 · masculino")
    adultos_f = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Adultos (16 a 59) · femenino")
    adultos_m = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Adultos (16 a 59) · masculino")
    mayores_f = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Mayores (60+) · femenino")
    mayores_m = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Mayores (60+) · masculino")
    dependientes = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Personas con dependencia")
    mayores_dependientes = models.PositiveSmallIntegerField(
        default=0, db_default=0, verbose_name="Mayores dependientes"
    )
    lactantes = models.PositiveSmallIntegerField(default=0, db_default=0, verbose_name="Lactantes")
    total_declarado = models.PositiveSmallIntegerField(verbose_name="Total de personas declarado")
    responsable_aparte = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name="Responsable fuera de las cantidades",
        help_text="Las cantidades son los acompañantes: el total suma al responsable.",
    )

    class Meta:
        verbose_name = "Grupo familiar de Emergencia"
        verbose_name_plural = "Grupos familiares de Emergencia"
        ordering = ["-creado", "-id"]

    def __str__(self):
        personas = "1 persona" if self.total_declarado == 1 else f"{self.total_declarado} personas"
        return f"Familia de {self.responsable.apellido_nombre} · {personas}"

    @property
    def menores(self):
        return self.menores_f + self.menores_m

    @property
    def adultos(self):
        return self.adultos_f + self.adultos_m

    @property
    def mayores(self):
        return self.mayores_f + self.mayores_m

    @classmethod
    def personas_declaradas(cls, cantidades, responsable_aparte):
        """La regla del total (RN-1.2): las seis cantidades, más el responsable si va aparte de ellas."""

        return sum(cantidades[campo] for campo in cls.CANTIDADES) + int(responsable_aparte)

    def suma_de_cantidades(self):
        """Las personas declaradas al relevar: lo que ``total_declarado`` vale al crear el caso."""

        cantidades = {campo: getattr(self, campo) for campo in self.CANTIDADES}
        return self.personas_declaradas(cantidades, self.responsable_aparte)

    @property
    def llegaron_mas(self):
        """¿El dispositivo agregó personas al confirmar (RN-3.8)? «Llegaron 8 sobre 7 declaradas»."""

        return self.total_declarado > self.suma_de_cantidades()


class IntegranteGrupo(TimeStamped):
    """Una persona del grupo, numerada. Se completa cuando el dispositivo confirma su ficha.

    ``ciudadano`` es nulo hasta la confirmación. ``ficha`` es el Formulario 2 con **esquema
    fijo versionado** (decisión 6 del PM): un JSON con la clave ``version`` adentro. El
    validador del mínimo para confirmar llega con la etapa 3; acá solo está el dato.

    «Una persona una sola vez por grupo» es un ``UniqueConstraint`` común sobre
    ``(grupo, ciudadano)``: los ``NULL`` no chocan entre sí en ningún motor del proyecto,
    así que las filas sin confirmar conviven.
    """

    class Parentesco(models.TextChoices):
        JEFE = "JEFE", "Jefe/a de hogar"
        CONYUGE = "CONYUGE", "Cónyuge/pareja"
        HIJO = "HIJO", "Hijo/a"
        OTRO = "OTRO", "Otro"

    grupo = models.ForeignKey(
        GrupoFamiliar,
        on_delete=models.PROTECT,
        related_name="integrantes",
        verbose_name="Grupo familiar",
    )
    orden = models.PositiveSmallIntegerField(verbose_name="N.° dentro del grupo")
    ciudadano = models.ForeignKey(
        Ciudadano,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="integraciones_emergencia",
        verbose_name="Persona",
    )
    parentesco = models.CharField(max_length=10, choices=Parentesco.choices, blank=True, verbose_name="Parentesco")
    parentesco_otro = models.CharField(max_length=80, blank=True, verbose_name="Otro parentesco")
    estadia = models.ForeignKey(
        Estadia,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="integrantes_emergencia",
        verbose_name="Estadía",
    )
    ficha = models.JSONField(default=dict, blank=True, verbose_name="Ficha individual (Formulario 2)")
    ficha_completa = models.BooleanField(default=False, db_default=False, verbose_name="Ficha completa")
    confirmada_en = models.DateTimeField(null=True, blank=True, verbose_name="Confirmada")
    egresado_en = models.DateTimeField(null=True, blank=True, verbose_name="Egreso")

    class Meta:
        verbose_name = "Integrante del grupo familiar"
        verbose_name_plural = "Integrantes del grupo familiar"
        ordering = ["grupo_id", "orden"]
        constraints = [
            models.UniqueConstraint(fields=["grupo", "orden"], name="integrante_orden_unico_por_grupo"),
            # Sin `condition=`: las filas sin persona (NULL) no chocan en MySQL, MariaDB ni SQLite.
            models.UniqueConstraint(fields=["grupo", "ciudadano"], name="integrante_persona_unica_por_grupo"),
        ]
        indexes = [
            # Las personas alojadas de E8 (y A4 de Abastecimiento): `egresado_en IS NULL OR >= x`.
            # Sin él, los egresados de eventos anteriores se recorren enteros (EXPLAIN del Cambio 509).
            models.Index(fields=["egresado_en"], name="integrante_egresado_en_idx"),
        ]

    def __str__(self):
        quien = self.ciudadano.apellido_nombre if self.ciudadano_id else "sin confirmar"
        return f"Integrante {self.orden} · {quien}"

    @property
    def confirmada(self):
        return self.confirmada_en is not None

    @property
    def agregada_en_la_puerta(self):
        """¿La sumó la guardia con «Agregar persona»? Sin columna: las originales son 1 a lo que dijo el Formulario 1.

        ``agregar_integrante`` numera siempre a continuación de la última fila, así que toda fila con ``orden`` mayor
        a ``grupo.suma_de_cantidades()`` es de la puerta y ninguna de las originales lo es. Lee ``self.grupo``.
        """

        return self.orden > self.grupo.suma_de_cantidades()

    @property
    def se_puede_quitar(self):
        """La regla de «Quitar persona»: de la puerta y sin confirmar (sin persona, sin estadía, sin ``confirmada_en``)."""

        return self.agregada_en_la_puerta and not (self.confirmada or self.ciudadano_id or self.estadia_id)


class CasoEmergencia(TimeStamped):
    """Una familia que hay que alojar, desde que se releva hasta que el caso se cierra.

    Lo crea **solo** ``programas.services.emergencia.crear_caso`` y cada cambio de estado
    pasa por ese módulo, que bloquea la fila y deja ``TrazaCaso``.

    Las marcas de tiempo
    --------------------

    ``tomado_en``, ``derivado_en``, ``aceptado_en``, ``alojado_en`` y ``cerrado_en`` **se
    escriben una sola vez**, la primera vez que el caso entra a ese estado (RN-2.9).
    Soltar, reasignar o volver de una derivación cancelada o vencida no las borra: el
    tramo del SLA sigue corriendo desde la primera vez, porque el SLA mide a la familia y
    no al operador. ``marcar`` es la única forma de escribirlas.

    ``relevado_en`` es la única hora que viene del teléfono (cuándo estuvo el agente en el
    lugar, RU-18); ``creado`` es la del servidor al recibir el caso y es desde donde corre
    el tramo «tomar».
    """

    class Origen(models.TextChoices):
        TERRITORIO = "TERRITORIO", "Territorio"
        MESA = "MESA", "Mesa"
        DISPOSITIVO = "DISPOSITIVO", "Ingreso directo"

    class Estado(models.TextChoices):
        NUEVO = "NUEVO", "Nuevo"
        EN_GESTION = "EN_GESTION", "En gestión"
        DERIVADO = "DERIVADO", "Derivado"
        INGRESO_EN_CURSO = "INGRESO_EN_CURSO", "Ingreso en curso"
        ALOJADO = "ALOJADO", "Alojado"
        CERRADO = "CERRADO", "Cerrado"

    class Prioridad(models.TextChoices):
        ALTA = "ALTA", "Alta"
        MEDIA = "MEDIA", "Media"
        BAJA = "BAJA", "Baja"

    class MotivoCierre(models.TextChoices):
        NO_REQUIERE = "NO_REQUIERE", "No requiere alojamiento"
        SIN_CONTACTO = "SIN_CONTACTO", "Sin contacto con la familia"
        ASISTIDO_DOMICILIO = "ASISTIDO_DOMICILIO", "Asistido en domicilio"
        POR_SU_CUENTA = "POR_SU_CUENTA", "Se alojó por su cuenta"
        OTRO = "OTRO", "Otro"
        # No lo elige nadie: lo pone el egreso del último integrante (etapa 3).
        TODOS_EGRESADOS = "TODOS_EGRESADOS", "Todos egresados"

    #: Las marcas del SLA, en el orden en que el caso las va ganando.
    MARCAS = ("tomado_en", "derivado_en", "aceptado_en", "alojado_en", "cerrado_en")
    #: Desde cuántos metros de precisión del GPS la mesa lee «ubicación aproximada» (RN-1.7).
    PRECISION_APROXIMADA_M = 100
    #: Dónde queda, dentro de ``situacion``, lo que escribe la etapa 3 (sin migración). Son
    #: **las** claves: las escriben ``services.emergencia_cierre`` y
    #: ``services.emergencia_sin_derivacion`` y las leen la mesa y la guardia.
    SITUACION_ALOJAMIENTO = "alojamiento"  # sección 4 del Formulario 1 (M2-5)
    SITUACION_DIFERENCIA = "diferencia"  # motivo del cierre con diferencia (RN-3.9)
    SITUACION_EN_LA_PUERTA = "en_la_puerta_de"  # «Avisar a la mesa» (M2-6)
    #: La familia llegó a un dispositivo y la guardia canceló la derivación pendiente a otro (Cambio 579): el caso
    #: ya había sido derivado (``derivado_en`` no se borra), pero vuelve a estar «en la puerta» hasta que la mesa
    #: lo derive de nuevo.
    SITUACION_EN_LA_PUERTA_TRAS_DERIVAR = "en_la_puerta_tras_derivar"
    #: Lo que declaró quien cargó cuando el DNI ya era de otra persona registrada (Cambio 486).
    SITUACION_IDENTIDAD_A_REVISAR = "identidad_a_revisar"
    #: Los ``uuid_cliente`` de los envíos que se **sumaron** a este caso en vez de abrir otro (Cambio 579): un
    #: reenvío del mismo envío no vuelve a ejecutar nada. Lista de ``{"uuid": str, "usuario_id": int}``.
    SITUACION_ENVIOS_SUMADOS = "envios_sumados"
    #: Quién, cuándo y con qué observación la mesa revisó esa identidad (Cambio 486).
    SITUACION_IDENTIDAD_REVISADA = "identidad_revisada"

    numero = models.CharField(max_length=16, unique=True, editable=False, verbose_name="N.° de caso")
    grupo = models.OneToOneField(
        GrupoFamiliar,
        on_delete=models.PROTECT,
        related_name="caso",
        verbose_name="Grupo familiar",
    )
    origen = models.CharField(max_length=12, choices=Origen.choices, verbose_name="Origen")
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.NUEVO,
        db_default=Estado.NUEVO,
        verbose_name="Estado",
    )
    prioridad = models.CharField(max_length=6, choices=Prioridad.choices, verbose_name="Prioridad")
    localidad = models.ForeignKey(
        "core.Localidad",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="casos_emergencia",
        verbose_name="Localidad",
    )
    latitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="Latitud")
    longitud = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="Longitud")
    precision_m = models.PositiveIntegerField(null=True, blank=True, verbose_name="Precisión del GPS (m)")
    direccion = models.CharField(max_length=240, verbose_name="Dirección")
    # El punto del domicilio de la familia (Cambio 520): lo ubica el backoffice con Google a partir de
    # `direccion` y `localidad`. No es `latitud`/`longitud`, que son el GPS del teléfono al relevar. Es el
    # origen de la distancia del panel «Derivar».
    domicilio_latitud = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="Latitud del domicilio"
    )
    domicilio_longitud = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True, verbose_name="Longitud del domicilio"
    )
    necesidades = models.JSONField(default=dict, blank=True, verbose_name="Necesidades")
    situacion = models.JSONField(default=dict, blank=True, verbose_name="Situación")
    tomado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="casos_emergencia_tomados",
        verbose_name="Tomado por",
    )
    relevado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="casos_emergencia_relevados",
        verbose_name="Relevado por",
    )
    relevado_en = models.DateTimeField(verbose_name="Relevado")
    tomado_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="Tomado")
    derivado_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="Derivado")
    aceptado_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="Aceptado")
    alojado_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="Alojado")
    cerrado_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="Cerrado")
    motivo_cierre = models.CharField(
        max_length=20, choices=MotivoCierre.choices, blank=True, verbose_name="Motivo del cierre"
    )
    observacion_cierre = models.TextField(blank=True, verbose_name="Observación del cierre")
    total_alojado = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Personas alojadas")
    # App sin conexión: el identificador que generó el teléfono para este envío. Reenviarlo
    # devuelve el mismo caso (RU-16). Único sobre columna anulable y `char(36)` en
    # MySQL/MariaDB (programas.0119); se busca con `core.db.q_uuid_en_texto`.
    uuid_cliente = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Identificador del envío (app)",
    )

    class Meta:
        verbose_name = "Caso de Emergencia"
        verbose_name_plural = "Casos de Emergencia"
        ordering = ["-creado", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(estado="CERRADO") | models.Q(cerrado_en__isnull=False),
                name="caso_emergencia_cerrado_con_marca",
            ),
        ]
        indexes = [
            # Las solapas de la bandeja y su orden.
            models.Index(fields=["estado", "prioridad"]),
            # «Míos».
            models.Index(fields=["tomado_por", "estado"]),
            # La ventana de RN-5.1 (E1) y la de E8: `~CERRADO OR alojado_en >= x OR cerrado_en >= x`
            # usa *index merge* con estos dos y el de `estado` (EXPLAIN del Cambio 504).
            models.Index(fields=["alojado_en"], name="caso_emerg_alojado_en_idx"),
            models.Index(fields=["cerrado_en"], name="caso_emerg_cerrado_en_idx"),
        ]

    def __str__(self):
        return f"Caso {self.numero}"

    @staticmethod
    def formatear_numero(anio, correlativo):
        """«2026-C-000184»: el año, la serie de casos y el correlativo con seis dígitos."""

        return f"{anio}-C-{correlativo:06d}"

    @property
    def abierto(self):
        return self.estado != self.Estado.CERRADO

    @property
    def con_gps(self):
        return self.latitud is not None and self.longitud is not None

    @property
    def ubicacion_aproximada(self):
        """Con GPS, pero con más de 100 m de error (RN-1.7)."""

        return self.con_gps and self.precision_m is not None and self.precision_m > self.PRECISION_APROXIMADA_M

    @property
    def ingreso_parcial(self):
        """Se alojaron menos personas que las declaradas (cierre con diferencia, etapa 3)."""

        return self.total_alojado is not None and self.total_alojado < self.grupo.total_declarado

    @property
    def en_la_puerta(self):
        """El aviso «En la puerta de X» (M2-6) —``{"dispositivo_id", "dispositivo"}``— o ``None``."""

        return (self.situacion or {}).get(self.SITUACION_EN_LA_PUERTA) or None

    @property
    def esperando_en_la_puerta(self):
        """El dispositivo donde la familia **sigue** esperando (M2-6), o ``""``. Sin consultas.

        «Avisar a la mesa» deja ``en_la_puerta`` en ``situacion`` para siempre; la familia sigue
        en la puerta mientras el caso está abierto y la mesa **nunca** lo derivó: tomarlo no la
        saca, derivarlo sí, y una derivación cancelada no la devuelve **salvo** la que la guardia canceló porque
        la familia llegó a su dispositivo (``en_la_puerta_tras_derivar``, Cambio 579). Es la regla única de la
        marca de E2, el aviso de E3 y el del tablero E1; en SQL, :meth:`q_esperando_en_la_puerta`.
        """

        en_la_puerta = self.en_la_puerta
        if not en_la_puerta or not self.abierto:
            return ""
        if self.derivado_en is not None and not self._en_la_puerta_tras_derivar:
            return ""
        return en_la_puerta.get("dispositivo") or "un dispositivo"

    @property
    def _en_la_puerta_tras_derivar(self):
        """La marca de Cambio 579: vale solo mientras el caso está en la mesa (``NUEVO`` o ``EN_GESTION``)."""

        return bool((self.situacion or {}).get(self.SITUACION_EN_LA_PUERTA_TRAS_DERIVAR)) and self.estado in (
            self.Estado.NUEVO,
            self.Estado.EN_GESTION,
        )

    @classmethod
    def q_esperando_en_la_puerta(cls):
        """El filtro de :attr:`esperando_en_la_puerta` en SQL (``has_key`` anda en SQLite, MySQL y MariaDB)."""

        return ~models.Q(estado=cls.Estado.CERRADO) & (
            models.Q(derivado_en__isnull=True, situacion__has_key=cls.SITUACION_EN_LA_PUERTA)
            | models.Q(
                estado__in=(cls.Estado.NUEVO, cls.Estado.EN_GESTION),
                situacion__has_key=cls.SITUACION_EN_LA_PUERTA,
            )
            & models.Q(situacion__has_key=cls.SITUACION_EN_LA_PUERTA_TRAS_DERIVAR)
        )

    @property
    def identidad_a_revisar(self):
        """``{"nombre", "apellido"}`` tal como los declaró quien cargó, o ``None`` (Cambio 486).

        Nace en ``crear_caso`` cuando el DNI ya era de una persona registrada con otro nombre
        y quien cargaba sostuvo que es otra persona. Queda guardado para siempre: revisarla
        no lo borra.
        """

        return (self.situacion or {}).get(self.SITUACION_IDENTIDAD_A_REVISAR) or None

    @property
    def identidad_revisada(self):
        """``{"por_id", "en", "observacion"}`` de la revisión de la mesa, o ``None``."""

        return (self.situacion or {}).get(self.SITUACION_IDENTIDAD_REVISADA) or None

    @property
    def identidad_pendiente(self):
        """Lo declarado mientras la mesa no lo revisó, o ``None``. Sin consultas.

        Es la regla única de la marca: en SQL, :meth:`q_identidad_pendiente`. No depende del
        estado: un caso cerrado con la identidad sin revisar sigue pendiente.
        """

        if self.identidad_revisada is not None:
            return None
        return self.identidad_a_revisar

    @classmethod
    def q_identidad_pendiente(cls):
        """El filtro de :attr:`identidad_pendiente` en SQL (``has_key`` anda en SQLite, MySQL y MariaDB)."""

        return models.Q(situacion__has_key=cls.SITUACION_IDENTIDAD_A_REVISAR) & ~models.Q(
            situacion__has_key=cls.SITUACION_IDENTIDAD_REVISADA
        )

    @property
    def es_ingreso_directo(self):
        """¿Nació de «Ingresar igual»? Origen dispositivo y **no** un aviso a la mesa (RN-3.10)."""

        return self.origen == self.Origen.DISPOSITIVO and self.SITUACION_EN_LA_PUERTA not in (self.situacion or {})

    @classmethod
    def q_ingreso_directo(cls):
        """El filtro de :attr:`es_ingreso_directo` en SQL (``has_key`` anda en SQLite, MySQL y MariaDB)."""

        return models.Q(origen=cls.Origen.DISPOSITIVO) & ~models.Q(situacion__has_key=cls.SITUACION_EN_LA_PUERTA)

    @classmethod
    def q_en_la_ventana(cls, desde):
        """Los casos de una ventana del tablero: abiertos, o alojados o cerrados desde ``desde``.

        Es la ventana de RN-5.1 (E1) y la de la foto de situación (E8). Con los índices de
        ``alojado_en`` y ``cerrado_en`` (``programas.0128``) y el de ``(estado, prioridad)``, el ``OR``
        usa *index merge* en vez de recorrer la tabla (EXPLAIN de los Cambios 504 y 508).
        """

        return ~models.Q(estado=cls.Estado.CERRADO) | models.Q(alojado_en__gte=desde) | models.Q(cerrado_en__gte=desde)

    @property
    def alojamiento(self):
        """La sección 4 del Formulario 1 que dejó «Familia alojada», o ``None``."""

        return (self.situacion or {}).get(self.SITUACION_ALOJAMIENTO)

    @property
    def diferencia(self):
        """El motivo del cierre con diferencia (RN-3.9), o ``None``."""

        return (self.situacion or {}).get(self.SITUACION_DIFERENCIA)

    @property
    def carpeta_media(self):
        """La carpeta de sus fotos bajo ``emergencia/casos/``: opaca y estable.

        Sale del id y no de ``uuid_cliente``, que los casos cargados por la mesa no tienen.
        """

        if self.pk is None:
            raise ValueError("Un caso sin guardar no tiene carpeta de archivos.")
        return uuid.uuid5(uuid.NAMESPACE_OID, f"chaco.emergencia.caso.{self.pk}").hex

    def marcar(self, marca, momento):
        """Escribe una marca del SLA **solo si todavía no tiene valor** (RN-2.9).

        Devuelve si la escribió. No guarda: el servicio decide el ``update_fields``.
        """

        if marca not in self.MARCAS:
            raise ValueError(f"«{marca}» no es una marca de tiempo del caso.")
        if getattr(self, marca) is not None:
            return False
        setattr(self, marca, momento)
        return True


class DerivacionQuerySet(models.QuerySet):
    def en_curso(self):
        """Las que todavía esperan o están recibiendo a la familia: vigentes **y** con el caso derivado o con el ingreso abierto.

        Una derivación aceptada no vuelve a cambiar de estado después de alojar: queda `ACEPTADA` aunque
        el caso ya esté alojado o cerrado. Lo que dice si sigue en curso es el caso.
        """

        return self.filter(
            estado__in=Derivacion.ESTADOS_VIGENTES,
            caso__estado__in=(CasoEmergencia.Estado.DERIVADO, CasoEmergencia.Estado.INGRESO_EN_CURSO),
        )


class Derivacion(TimeStamped):
    """El pedido de la mesa a un dispositivo para que aloje a la familia de un caso.

    La clave de vigencia
    --------------------

    Un caso tiene **a lo sumo una** derivación pendiente o aceptada (RN-2.6).
    ``clave_vigente`` vale el id del caso mientras la derivación está en uno de esos dos
    estados y ``NULL`` apenas deja de estarlo, con un ``UniqueConstraint`` **sin
    ``condition``** encima: es el patrón de ``Estadia.clave_alojamiento`` y existe por el
    mismo motivo —un constraint condicional Django lo ignora en MySQL y en MariaDB, pasa
    los tests en SQLite y no existe en producción—.

    ``save()`` deriva la clave del estado, así que quien cambie el estado no la puede
    dejar desalineada; un ``update()`` masivo que lo intente choca con el ``CHECK``.

    Derivar **no reserva plazas**: las reserva el dispositivo al aceptar, que es quien
    elige las camas (etapa 3).
    """

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ACEPTADA = "ACEPTADA", "Aceptada"
        RECHAZADA = "RECHAZADA", "Rechazada"
        VENCIDA = "VENCIDA", "Vencida"
        CANCELADA = "CANCELADA", "Cancelada"

    #: Los estados en los que la derivación ocupa el lugar de «la vigente» del caso.
    ESTADOS_VIGENTES = (Estado.PENDIENTE, Estado.ACEPTADA)

    objects = DerivacionQuerySet.as_manager()

    caso = models.ForeignKey(
        CasoEmergencia,
        on_delete=models.PROTECT,
        related_name="derivaciones",
        verbose_name="Caso",
    )
    dispositivo = models.ForeignKey(
        Dispositivo,
        on_delete=models.PROTECT,
        related_name="derivaciones_emergencia",
        verbose_name="Dispositivo",
    )
    # A qué edificio de la institución va la familia (Cambio 520): una institución puede ocupar varios.
    # Nulo en las derivaciones anteriores y en las que se hacen a una institución con camas en sectores
    # que todavía no tienen edificio asignado.
    edificio = models.ForeignKey(
        "Edificio",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="derivaciones_emergencia",
        verbose_name="Edificio",
    )
    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_default=Estado.PENDIENTE,
        verbose_name="Estado",
    )
    plazas_pedidas = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)], verbose_name="Plazas pedidas")
    vence_en = models.DateTimeField(verbose_name="Vence")
    derivada_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="derivaciones_emergencia_hechas",
        verbose_name="Derivada por",
    )
    respondida_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="derivaciones_emergencia_respondidas",
        verbose_name="Respondida por",
    )
    respondida_en = models.DateTimeField(null=True, blank=True, verbose_name="Respondida")
    motivo = models.CharField(max_length=200, blank=True, verbose_name="Motivo")
    observacion = models.TextField(blank=True, verbose_name="Observación")
    # `editable=False`: la deriva `save()` del estado. Ver el docstring de la clase.
    clave_vigente = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Clave de vigencia",
    )

    class Meta:
        verbose_name = "Derivación de Emergencia"
        verbose_name_plural = "Derivaciones de Emergencia"
        ordering = ["-creado", "-id"]
        constraints = [
            # Sin `condition=`, a propósito: es la única garantía de «una vigente por caso»
            # que existe de verdad en MySQL y en MariaDB.
            models.UniqueConstraint(fields=["clave_vigente"], name="derivacion_clave_vigente_unica"),
            # Lo que mantiene honesta a la clave: vigente ⇒ con clave; resuelta ⇒ sin clave.
            models.CheckConstraint(
                condition=models.Q(estado__in=["PENDIENTE", "ACEPTADA"], clave_vigente__isnull=False)
                | models.Q(estado__in=["RECHAZADA", "VENCIDA", "CANCELADA"], clave_vigente__isnull=True),
                name="derivacion_estado_coherente_con_la_clave",
            ),
        ]
        indexes = [
            # Lo que busca la guardia: las derivaciones pendientes de su dispositivo.
            models.Index(fields=["dispositivo", "estado"]),
            # E8 lee por estado sin dispositivo: las pendientes de toda la red y las rechazadas o
            # vencidas creadas desde el inicio de la ventana. El de arriba no sirve para eso
            # (EXPLAIN del Cambio 509: de recorrer la tabla a un `range`).
            models.Index(fields=["estado", "creado"], name="derivacion_estado_creado_idx"),
        ]

    def __str__(self):
        return f"Derivación del caso {self.caso.numero} a {self.dispositivo.nombre}"

    @property
    def vigente(self):
        return self.estado in self.ESTADOS_VIGENTES

    def save(self, *args, **kwargs):
        self.clave_vigente = self.caso_id if self.vigente else None
        campos = kwargs.get("update_fields")
        if campos is not None and "estado" in campos and "clave_vigente" not in campos:
            kwargs["update_fields"] = [*campos, "clave_vigente"]
        return super().save(*args, **kwargs)


class ContactoCaso(TimeStamped):
    """Un contacto de la mesa con la familia. Es un registro manual: no envía nada (RU-21)."""

    class Canal(models.TextChoices):
        LLAMADA = "LLAMADA", "Llamada"
        WHATSAPP = "WHATSAPP", "WhatsApp"
        SMS = "SMS", "SMS"
        PRESENCIAL = "PRESENCIAL", "Presencial"

    class Resultado(models.TextChoices):
        ATENDIO = "ATENDIO", "Atendió"
        NO_ATENDIO = "NO_ATENDIO", "No atendió"
        NUMERO_ERRONEO = "NUMERO_ERRONEO", "Número erróneo"
        OTRO = "OTRO", "Otro"

    caso = models.ForeignKey(
        CasoEmergencia,
        on_delete=models.PROTECT,
        related_name="contactos",
        verbose_name="Caso",
    )
    canal = models.CharField(max_length=12, choices=Canal.choices, verbose_name="Canal")
    resultado = models.CharField(max_length=16, choices=Resultado.choices, verbose_name="Resultado")
    observacion = models.TextField(blank=True, verbose_name="Observación")
    por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="contactos_emergencia",
        verbose_name="Registrado por",
    )
    momento = models.DateTimeField(verbose_name="Momento del contacto")

    class Meta:
        verbose_name = "Contacto con la familia"
        verbose_name_plural = "Contactos con la familia"
        ordering = ["-momento", "-id"]

    def __str__(self):
        return f"{self.get_canal_display()} · {self.get_resultado_display()} · caso {self.caso.numero}"


class AdjuntoCaso(TimeStamped):
    """Una foto del caso: la vivienda o el acceso. A lo sumo una de cada una (RN-1.9).

    Es un dato personal de la familia: vive detrás de login bajo
    ``emergencia/casos/<carpeta opaca del caso>/`` con nombre opaco (``core.rutas_media``) y
    la sirve ``core.views.media`` a quien trabaja en la mesa (RU-17).
    """

    class Tipo(models.TextChoices):
        VIVIENDA = "VIVIENDA", "Foto de la vivienda"
        ACCESO = "ACCESO", "Foto del acceso"

    caso = models.ForeignKey(
        CasoEmergencia,
        on_delete=models.PROTECT,
        related_name="adjuntos",
        verbose_name="Caso",
    )
    archivo = models.FileField(upload_to=ruta_adjunto_emergencia, validators=[validar_foto], verbose_name="Foto")
    tipo = models.CharField(max_length=10, choices=Tipo.choices, verbose_name="Tipo")
    cargado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="Cargado por",
    )

    class Meta:
        verbose_name = "Foto de un caso de Emergencia"
        verbose_name_plural = "Fotos de casos de Emergencia"
        ordering = ["caso_id", "tipo"]
        constraints = [
            models.UniqueConstraint(fields=["caso", "tipo"], name="adjunto_caso_uno_por_tipo"),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} · caso {self.caso.numero}"

    @property
    def carpeta_media(self):
        return self.caso.carpeta_media


class TrazaCasoQuerySet(models.QuerySet):
    """Evita vías masivas de mutación para una auditoría solo-aditiva."""

    def update(self, **kwargs):
        raise ValidationError("Las trazas de un caso son inmutables.")

    def delete(self):
        raise ValidationError("Las trazas de un caso no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de un caso son inmutables.")


class TrazaCasoManager(models.Manager.from_queryset(TrazaCasoQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de un caso son inmutables.")


class TrazaCaso(models.Model):
    """Historial inmutable de un caso de Emergencia: una fila por cada cosa que le pasó (RU-15).

    Es además el reloj de la inactividad: «sin avance» es «sin traza nueva» (RN-2.8). No
    hereda ``TimeStamped`` porque una fila que no se modifica no tiene ``modificado``
    (igual que ``TrazaDispositivo``).

    ``accion`` no lleva ``choices``, como en ``TrazaDispositivo``: las etapas siguientes
    del módulo suman acciones y eso no tiene que costar una migración cada vez. Los
    valores de esta etapa están en ``Accion``.
    """

    class Accion(models.TextChoices):
        CREADO = "CREADO", "Caso creado"
        TOMADO = "TOMADO", "Tomado"
        SOLTADO = "SOLTADO", "Soltado"
        REASIGNADO = "REASIGNADO", "Reasignado"
        PRIORIDAD = "PRIORIDAD", "Cambio de prioridad"
        CONTACTO = "CONTACTO", "Contacto con la familia"
        DERIVADO = "DERIVADO", "Derivado"
        DERIVACION_CANCELADA = "DERIVACION_CANCELADA", "Derivación cancelada"
        CERRADO = "CERRADO", "Cerrado sin alojamiento"
        # Las dos del cron (`procesar_vencimientos`): la traza va sin usuario.
        DERIVACION_VENCIDA = "DERIVACION_VENCIDA", "Derivación vencida"
        DEVUELTO_POR_INACTIVIDAD = "DEVUELTO_POR_INACTIVIDAD", "Devuelto a la bandeja por inactividad"
        # Etapa 3 · alojar (`programas.services.emergencia_alojar`): lo que hace la guardia del dispositivo.
        DERIVACION_ACEPTADA = "DERIVACION_ACEPTADA", "Derivación aceptada"
        DERIVACION_RECHAZADA = "DERIVACION_RECHAZADA", "Derivación rechazada"
        INTEGRANTE_CONFIRMADO = "INTEGRANTE_CONFIRMADO", "Persona confirmada con cama"
        FICHA_ACTUALIZADA = "FICHA_ACTUALIZADA", "Ficha individual actualizada"
        INTEGRANTE_AGREGADO = "INTEGRANTE_AGREGADO", "Persona agregada por el dispositivo"
        INTEGRANTE_QUITADO = "INTEGRANTE_QUITADO", "Persona agregada por error, quitada por el dispositivo"
        ALOJADO = "ALOJADO", "Familia alojada"
        ALOJADO_CON_DIFERENCIA = "ALOJADO_CON_DIFERENCIA", "Ingreso cerrado con diferencia"
        INGRESO_CANCELADO = "INGRESO_CANCELADO", "Ingreso cancelado"
        INGRESO_DIRECTO = "INGRESO_DIRECTO", "Ingreso directo en el dispositivo"
        AVISO_A_LA_MESA = "AVISO_A_LA_MESA", "Aviso a la mesa desde el dispositivo"
        INTEGRANTE_EGRESADO = "INTEGRANTE_EGRESADO", "Egreso de un integrante"
        CERRADO_POR_EGRESO = "CERRADO_POR_EGRESO", "Cerrado: todos egresados"
        # Cambio 579 · una familia, un caso abierto: lo que se suma al caso en vez de abrir otro.
        RELEVAMIENTO_REPETIDO = "RELEVAMIENTO_REPETIDO", "Familia relevada de nuevo en territorio"
        PERSONAS_SUMADAS = "PERSONAS_SUMADAS", "Personas sumadas a la familia alojada"
        CASO_NUEVO_DE_LA_FAMILIA = "CASO_NUEVO_DE_LA_FAMILIA", "La mesa abrió otro caso para la misma familia"
        # Cambio 588 · la supervisión corrige la mesa (sin `choices` en la columna: no hay migración).
        CERRADO_POR_LA_MESA = "CERRADO_POR_LA_MESA", "Cerrado por la mesa: la familia ya no está"
        REABIERTO = "REABIERTO", "Caso reabierto"

    caso = models.ForeignKey(
        CasoEmergencia,
        on_delete=models.PROTECT,
        related_name="trazas",
        verbose_name="Caso",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trazas_casos_emergencia",
        verbose_name="Usuario",
    )
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")
    accion = models.CharField(max_length=40, verbose_name="Acción")
    estado_anterior = models.CharField(max_length=20, blank=True, verbose_name="Estado anterior")
    estado_nuevo = models.CharField(max_length=20, blank=True, verbose_name="Estado nuevo")
    detalle = models.TextField(blank=True, verbose_name="Detalle")
    # RU-13: quien supervisa actúa sobre un caso ajeno sin tomarlo, y queda dicho.
    por_supervisor = models.BooleanField(default=False, db_default=False, verbose_name="Por supervisor")
    objects = TrazaCasoManager()

    class Meta:
        verbose_name = "Traza de caso de Emergencia"
        verbose_name_plural = "Trazas de casos de Emergencia"
        ordering = ["creado_en", "id"]
        base_manager_name = "objects"
        default_manager_name = "objects"

    def __str__(self):
        return f"Caso {self.caso.numero} · {self.accion_legible}"

    @property
    def accion_legible(self):
        try:
            return self.Accion(self.accion).label
        except ValueError:
            return self.accion

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Las trazas de un caso son inmutables.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Las trazas de un caso no se eliminan.")


class NumeradorEmergencia(TimeStamped):
    """El contador de una serie de Emergencia en un año: una fila, un número que solo sube.

    Se usa **siempre** con ``select_for_update()`` (``programas.services.emergencia``):
    quien numera bloquea la fila, suma uno y recién entonces da de alta. Nunca
    ``MAX(numero) + 1``, que con dos altas a la vez reparte el mismo número.
    """

    class Serie(models.TextChoices):
        CASOS = "C", "Casos"
        KITS = "K", "Entregas de kits"

    serie = models.CharField(max_length=1, choices=Serie.choices, verbose_name="Serie")
    anio = models.PositiveSmallIntegerField(verbose_name="Año")
    ultimo = models.PositiveIntegerField(default=0, db_default=0, verbose_name="Último número asignado")

    class Meta:
        verbose_name = "Numerador de Emergencia"
        verbose_name_plural = "Numeradores de Emergencia"
        ordering = ["anio", "serie"]
        constraints = [
            models.UniqueConstraint(fields=["serie", "anio"], name="numerador_emergencia_serie_anio_unico"),
        ]

    def __str__(self):
        return f"Serie {self.serie} · {self.anio}: {self.ultimo}"


class EntregaKit(TimeStamped):
    """Una entrega de insumos de la mesa a un dispositivo: **una entrega, una recepción** (etapa 4).

    Las cantidades son lo que dice un remito. RN-4.6 («no hay stock») quedó **revertida** por el análisis 010
    (RN-010-06): si el tipo de la institución lleva stock, lo recibido se suma al stock de su edificio al recibir
    (``stock.sumar_recepcion_de_kit``); una institución que no lleva stock no se toca. La mesa
    la arma (``PREPARADA``), la marca en camino y el dispositivo confirma qué llegó; lo que
    difiere queda a la vista en cada línea. Toda regla está en ``programas.services.kits``.

    El remito es documentación de la operación del dispositivo: vive detrás de login bajo
    ``emergencia/entregas/<carpeta opaca de la entrega>/`` y lo bajan la mesa y el Equipo
    del dispositivo destino (``core.views.media``, RU-17).
    """

    class Estado(models.TextChoices):
        PREPARADA = "PREPARADA", "Preparada"
        EN_CAMINO = "EN_CAMINO", "En camino"
        RECIBIDA = "RECIBIDA", "Recibida"
        RECIBIDA_CON_DIFERENCIAS = "RECIBIDA_CON_DIFERENCIAS", "Recibida con diferencias"
        CANCELADA = "CANCELADA", "Cancelada"

    class CierreDiferencia(models.TextChoices):
        """Cómo se cerró la diferencia de una recepción (Cambio 586). ``NULL`` = todavía sin cerrar."""

        REPUESTA = "REPUESTA", "Repuesta"
        ACEPTADA = "ACEPTADA", "Aceptada"

    #: Todavía la puede recibir el dispositivo o cancelar la mesa.
    ESTADOS_ABIERTOS = (Estado.PREPARADA, Estado.EN_CAMINO)
    ESTADOS_RECIBIDOS = (Estado.RECIBIDA, Estado.RECIBIDA_CON_DIFERENCIAS)
    #: Desde cuántas horas en camino sin recibir una entrega se considera demorada (Cambio 586). Es la **única**
    #: constante: el aviso a la mesa, el listado y el cálculo de faltante la leen de acá.
    HORAS_PARA_DEMORADA = 48

    numero = models.CharField(max_length=20, unique=True, editable=False, verbose_name="N.° de entrega")
    dispositivo = models.ForeignKey(
        "Dispositivo",
        on_delete=models.PROTECT,
        related_name="entregas_de_kits",
        verbose_name="Dispositivo destino",
    )
    estado = models.CharField(
        max_length=30,
        choices=Estado.choices,
        default=Estado.PREPARADA,
        db_default=Estado.PREPARADA,
        verbose_name="Estado",
    )
    # El edificio del dispositivo al que va la entrega (Cambio 523): con alcance Edificios, solo se ven y se
    # reciben las de sus edificios. NULL (las anteriores, o sin origen) solo lo alcanza quien tiene toda la institución.
    edificio = models.ForeignKey(
        "Edificio",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="entregas_de_kits",
        verbose_name="Edificio destino",
    )
    armada_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="entregas_de_kits_armadas",
        verbose_name="Armada por",
    )
    # Nace con la nota de la mesa para el dispositivo; después de la recepción es donde la
    # mesa anota una corrección, con traza (RN-4.5).
    observacion_mesa = models.TextField(blank=True, verbose_name="Observación de la mesa")
    transporte = models.CharField(max_length=120, blank=True, default="", db_default="", verbose_name="Transporte")
    despachada_en = models.DateTimeField(null=True, blank=True, verbose_name="En camino desde")
    recibida_en = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="Recibida")
    recibida_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="entregas_de_kits_recibidas",
        verbose_name="Recibida por",
    )
    observacion_dispositivo = models.TextField(blank=True, verbose_name="Observación del dispositivo")
    remito = models.FileField(
        upload_to=ruta_remito_entrega,
        validators=[validar_foto],
        blank=True,
        verbose_name="Foto del remito",
    )
    repone_a = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reposiciones",
        verbose_name="Repone a",
    )
    motivo_cancelacion = models.CharField(
        max_length=200, blank=True, default="", db_default="", verbose_name="Motivo de la cancelación"
    )
    # El identificador que generó el teléfono para **esta recepción**: reenviarlo devuelve la
    # misma entrega sin reescribir (RN-4.4, RU-16). Único sobre columna anulable y `char(36)`
    # en MySQL/MariaDB (programas.0121); se busca con `core.db.q_uuid_en_texto`.
    uuid_cliente_recepcion = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Identificador de la recepción (app)",
    )
    # El identificador que nace al abrir «Armar entrega» y viaja oculto hasta «Crear entrega»:
    # volver atrás y reenviar devuelve la misma entrega en vez de armar otra (Cambio 535). Único
    # sobre columna anulable —MySQL y MariaDB admiten varios NULL en un UNIQUE— y `char(36)` en
    # MySQL/MariaDB (programas.0136); se busca con `core.db.q_uuid_en_texto`.
    uuid_cliente = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        verbose_name="Identificador del armado (mesa)",
    )

    # Cierre explícito de la diferencia de una recepción (Cambio 586): repuesta (se armó otra entrega con lo que faltó)
    # o aceptada (con motivo). ``NULL`` mientras no se cierre y en toda entrega sin diferencia. Se escribe solo desde
    # ``programas.services.kits`` con la fila bloqueada: reponer es una sola vez por entrega.
    cierre_diferencia = models.CharField(
        max_length=10,
        choices=CierreDiferencia.choices,
        null=True,
        blank=True,
        editable=False,
        verbose_name="Cierre de la diferencia",
    )
    cierre_diferencia_en = models.DateTimeField(
        null=True, blank=True, editable=False, verbose_name="Diferencia cerrada"
    )
    cierre_diferencia_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="entregas_de_kits_con_diferencia_cerrada",
        verbose_name="Diferencia cerrada por",
    )
    cierre_diferencia_motivo = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        editable=False,
        verbose_name="Motivo de la diferencia aceptada",
    )

    class Meta:
        verbose_name = "Entrega de kits"
        verbose_name_plural = "Entregas de kits"
        ordering = ["-creado", "-id"]
        indexes = [
            # Las pendientes de un dispositivo (M3, recepción web) y las solapas de la mesa.
            models.Index(fields=["dispositivo", "estado"]),
            # La logística de E8: `despachada_en >= x OR estado = EN_CAMINO`. Con los dos, *index merge*
            # en vez de recorrer la tabla (EXPLAIN del Cambio 509).
            models.Index(fields=["despachada_en"], name="entrega_kit_despachada_en_idx"),
            models.Index(fields=["estado"], name="entrega_kit_estado_idx"),
            # Lo recibido desde el inicio del evento (A2 de Abastecimiento, E8): sin él, las recibidas de
            # eventos anteriores se recorren enteras (EXPLAIN del Cambio 510).
            models.Index(fields=["recibida_en"], name="entrega_kit_recibida_en_idx"),
        ]

    def __str__(self):
        return f"Entrega {self.numero}"

    @staticmethod
    def formatear_numero(anio, correlativo):
        """«2026-K-000031»: el año, la serie de kits y el correlativo con seis dígitos."""

        return f"{anio}-K-{correlativo:06d}"

    @property
    def abierta(self):
        return self.estado in self.ESTADOS_ABIERTOS

    @property
    def recibida(self):
        return self.estado in self.ESTADOS_RECIBIDOS

    @property
    def diferencia_sin_cerrar(self):
        """Recibida con diferencias y todavía sin reponer ni aceptar."""

        return self.estado == self.Estado.RECIBIDA_CON_DIFERENCIAS and self.cierre_diferencia is None

    @property
    def carpeta_media(self):
        """La carpeta de su remito bajo ``emergencia/entregas/``: opaca y estable."""

        if self.pk is None:
            raise ValueError("Una entrega sin guardar no tiene carpeta de archivos.")
        return uuid.uuid5(uuid.NAMESPACE_OID, f"chaco.emergencia.entrega.{self.pk}").hex


class LineaEntrega(TimeStamped):
    """Un ítem de una entrega: cuánto salió y cuánto llegó (RN-4.1, RN-4.3).

    ``unidad`` y ``nombre`` se **copian** del catálogo al crear la entrega: si después el catálogo
    cambia la unidad o el nombre del ítem, la entrega vieja no cambia de significado (04 §10).
    Un ítem ya usado en alguna entrega no cambia de nombre ni de unidad (el servicio lo impide);
    ``nombre`` es ``NULL`` solo en lo que se creó antes de que existiera la columna y lo que la
    migración de datos no alcanzó: ahí vale el del ítem.
    ``cantidad_recibida`` es ``NULL`` hasta que el dispositivo confirma la recepción.
    """

    entrega = models.ForeignKey(
        EntregaKit,
        on_delete=models.PROTECT,
        related_name="lineas",
        verbose_name="Entrega",
    )
    item = models.ForeignKey(
        TipoKit,
        on_delete=models.PROTECT,
        related_name="lineas_de_entrega",
        verbose_name="Ítem",
    )
    nombre = models.CharField(
        max_length=80,
        null=True,
        blank=True,
        verbose_name="Nombre del ítem",
        help_text="Cómo se llamaba el ítem cuando salió. Las entregas viejas lo traen de su ítem (``nombre_visible``).",
    )
    unidad = models.CharField(max_length=30, verbose_name="Unidad")
    cantidad_enviada = models.PositiveIntegerField(validators=[MinValueValidator(1)], verbose_name="Cantidad enviada")
    cantidad_recibida = models.PositiveIntegerField(null=True, blank=True, verbose_name="Cantidad recibida")

    class Meta:
        verbose_name = "Línea de entrega de kits"
        verbose_name_plural = "Líneas de entregas de kits"
        ordering = ["entrega_id", "id"]
        constraints = [
            models.UniqueConstraint(fields=["entrega", "item"], name="linea_entrega_item_unico_por_entrega"),
            models.CheckConstraint(condition=models.Q(cantidad_enviada__gte=1), name="linea_entrega_enviada_positiva"),
        ]

    def __str__(self):
        return f"{self.nombre_visible} × {self.cantidad_enviada} · entrega {self.entrega.numero}"

    @property
    def nombre_visible(self):
        """El nombre con el que salió el ítem; sin copia, el del catálogo (``item`` tiene que venir leído)."""

        return self.nombre or self.item.nombre

    @property
    def diferencia(self):
        """``recibida − enviada``, o ``None`` si todavía no se recibió."""

        if self.cantidad_recibida is None:
            return None
        return self.cantidad_recibida - self.cantidad_enviada


class TrazaEntregaQuerySet(models.QuerySet):
    """Evita vías masivas de mutación para una auditoría solo-aditiva."""

    def update(self, **kwargs):
        raise ValidationError("Las trazas de una entrega son inmutables.")

    def delete(self):
        raise ValidationError("Las trazas de una entrega no se eliminan.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de una entrega son inmutables.")


class TrazaEntregaManager(models.Manager.from_queryset(TrazaEntregaQuerySet)):
    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Las trazas de una entrega son inmutables.")


class TrazaEntrega(models.Model):
    """Historial inmutable de una entrega de kits: una fila por cada cosa que le pasó (RN-4.9).

    El mismo esquema que ``TrazaCaso``, en un modelo aparte para no mezclar FKs. No hereda
    ``TimeStamped``: una fila que no se modifica no tiene ``modificado``. ``accion`` va sin
    ``choices`` por el mismo motivo que allá.
    """

    class Accion(models.TextChoices):
        CREADA = "CREADA", "Entrega armada"
        EN_CAMINO = "EN_CAMINO", "Marcada en camino"
        CANCELADA = "CANCELADA", "Cancelada"
        RECIBIDA = "RECIBIDA", "Recibida"
        OBSERVADA = "OBSERVADA", "Observación de la mesa"
        DIFERENCIA_REPUESTA = "DIFERENCIA_REPUESTA", "Diferencia repuesta"
        DIFERENCIA_ACEPTADA = "DIFERENCIA_ACEPTADA", "Diferencia aceptada"
        DIFERENCIA_REABIERTA = "DIFERENCIA_REABIERTA", "Diferencia reabierta"

    entrega = models.ForeignKey(
        EntregaKit,
        on_delete=models.PROTECT,
        related_name="trazas",
        verbose_name="Entrega",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trazas_entregas_de_kits",
        verbose_name="Usuario",
    )
    creado_en = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")
    accion = models.CharField(max_length=40, verbose_name="Acción")
    estado_anterior = models.CharField(max_length=30, blank=True, verbose_name="Estado anterior")
    estado_nuevo = models.CharField(max_length=30, blank=True, verbose_name="Estado nuevo")
    detalle = models.TextField(blank=True, verbose_name="Detalle")
    objects = TrazaEntregaManager()

    class Meta:
        verbose_name = "Traza de entrega de kits"
        verbose_name_plural = "Trazas de entregas de kits"
        ordering = ["creado_en", "id"]
        base_manager_name = "objects"
        default_manager_name = "objects"

    def __str__(self):
        return f"Entrega {self.entrega.numero} · {self.accion_legible}"

    @property
    def accion_legible(self):
        try:
            return self.Accion(self.accion).label
        except ValueError:
            return self.accion

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Las trazas de una entrega son inmutables.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Las trazas de una entrega no se eliminan.")


# Viven en su módulo; se importan al final para que `programas.models` los exponga: importación de personas por Excel
# (análisis #1470) y stock de insumos (análisis 010).
from programas.models.importacion import FilaImportacion, ImportacionRelevamiento  # noqa: E402,F401
from programas.models.stock import MovimientoStock, OperacionStock, SaldoStock  # noqa: E402,F401
