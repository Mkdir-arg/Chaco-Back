import re
import unicodedata

from django.db.models import Q

from ..models import DerivacionPrograma, InscripcionPrograma, Programa
from .inscripciones import activar_inscripcion


class SolapasService:
    """Solapas dinámicas del legajo ciudadano basadas en inscripciones a programas."""

    SOLAPAS_ESTATICAS = [
        {"id": "resumen", "nombre": "Resumen", "icono": "gauge-high", "orden": 0, "estatica": True},
        # «Conversaciones» (orden 860) se retiró con G1-01 fase 2: la app está apagada
        # y su panel en `ciudadano_detail.html` se fue con ella.
        {"id": "derivaciones", "nombre": "Derivaciones", "icono": "share-nodes", "orden": 870, "estatica": True},
        {"id": "alertas", "nombre": "Alertas", "icono": "bell", "orden": 880, "estatica": True},
        {
            "id": "linea_tiempo",
            "nombre": "Línea de tiempo",
            "icono": "clock-rotate-left",
            "orden": 950,
            "estatica": True,
        },
        # «Red Familiar» se retiró con LEG-03 (default D-L03 = B): su API nunca estuvo
        # montada —404 en cada carga del legajo— y, montada tal cual, listaba los
        # vínculos de todos los ciudadanos. El modelo `VinculoFamiliar` sigue vivo:
        # alimenta la línea de tiempo y la actividad reciente.
        {"id": "archivos", "nombre": "Archivos", "icono": "folder-open", "orden": 999, "estatica": True},
    ]

    SOLAPA_ENTREGAS_INSUMOS = {
        "id": "entregas_insumos",
        "nombre": "Entregas de insumos",
        "icono": "boxes-stacked",
        "orden": 890,
        "estatica": True,
    }

    @classmethod
    def obtener_solapas_ciudadano(cls, ciudadano, resumen_becas=None, alertas_activas=None, user=None):
        solapas = [dict(s) for s in cls.SOLAPAS_ESTATICAS]

        # Por el manager relacionado: deja cada fila apuntando al ciudadano que ya está en
        # memoria, así ``InscripcionPrograma.__str__`` no vuelve a leerlo de la base al
        # renderizar la solapa.
        inscripciones_activas = (
            ciudadano.inscripciones_programas.filter(estado__in=["ACTIVO", "EN_SEGUIMIENTO"])
            .select_related("programa", "responsable")
            .order_by("programa__orden")
        )

        for inscripcion in inscripciones_activas:
            programa = inscripcion.programa
            tipo_normalizado = cls._normalizar_tipo_programa(programa.tipo)
            # Dispositivos no sale de la inscripción: su solapa es la trayectoria de estadías
            # (`_obtener_solapa_dispositivos`) y existe aunque la inscripción ya no esté
            # vigente. Acá se saltea para que no aparezca dos veces.
            if tipo_normalizado == "DISPOSITIVOS":
                continue
            url_name = cls._obtener_url_programa(tipo_normalizado)
            url_params = {"ciudadano_id": ciudadano.id, "inscripcion_id": inscripcion.id}
            solapas.append(
                {
                    "id": f"programa_{tipo_normalizado}",
                    "nombre": programa.nombre,
                    "icono": programa.icono or "star",
                    "color": programa.color,
                    "url_name": url_name,
                    "url_params": url_params,
                    "url": None,
                    "orden": 100 + programa.orden,
                    "estatica": False,
                    "programa": programa,
                    "inscripcion": inscripcion,
                    "badge": cls._obtener_badge_programa(inscripcion),
                    "contenido_embebido": False,
                }
            )

        badges = cls.obtener_badges_ciudadano(ciudadano, alertas_activas=alertas_activas)
        solapas_final = []
        for s in solapas:
            if s["id"] in badges and "badge" not in s:
                s = {**s, "badge": badges[s["id"]]}
            solapas_final.append(s)

        solapa_becas = cls._obtener_solapa_becas(ciudadano, resumen_becas=resumen_becas)
        if solapa_becas:
            solapas_final.append(solapa_becas)

        solapa_dispositivos = cls._obtener_solapa_dispositivos(ciudadano, user)
        if solapa_dispositivos:
            solapas_final.append(solapa_dispositivos)

        # «Entregas de insumos» (Cambio 629): solo para quien tiene alguna capacidad de stock. Sin ``user`` no se
        # ofrece. Es estática (el panel lo dibuja `ciudadano_detail.html`), así que no entra en `solapas_programas`.
        from .stock_legajo import ve_entregas_de_insumos

        if ve_entregas_de_insumos(user):
            solapas_final.append(dict(cls.SOLAPA_ENTREGAS_INSUMOS))

        solapas_final.sort(key=lambda x: x["orden"])
        return solapas_final

    @classmethod
    def obtener_programas_activos(cls, ciudadano):
        return (
            InscripcionPrograma.objects.filter(
                ciudadano=ciudadano,
                estado__in=["ACTIVO", "EN_SEGUIMIENTO"],
            )
            .select_related("programa")
            .order_by("programa__orden")
        )

    @classmethod
    def obtener_programas_disponibles_derivacion(cls, ciudadano, programa_origen=None):
        programas_inscritos = InscripcionPrograma.objects.filter(
            ciudadano=ciudadano,
            estado__in=["ACTIVO", "EN_SEGUIMIENTO"],
        ).values_list("programa_id", flat=True)

        qs = Programa.objects.filter(estado="ACTIVO").exclude(id__in=programas_inscritos)
        if programa_origen:
            qs = qs.exclude(id=programa_origen.id)
        return qs.order_by("orden", "nombre")

    @classmethod
    def tiene_derivaciones_pendientes(cls, ciudadano, programa=None):
        query = Q(ciudadano=ciudadano, estado="PENDIENTE")
        if programa:
            query &= Q(programa_destino=programa)
        return DerivacionPrograma.objects.filter(query).exists()

    @classmethod
    def obtener_derivaciones_pendientes(cls, ciudadano):
        return (
            DerivacionPrograma.objects.filter(ciudadano=ciudadano, estado="PENDIENTE")
            .select_related("programa_origen", "programa_destino", "derivado_por")
            .order_by("-creado")
        )

    @classmethod
    def obtener_badges_ciudadano(cls, ciudadano, alertas_activas=None):
        badges = {}

        # Con ``alertas_activas`` (el queryset que la pantalla va a listar igual), ``len()``
        # lo materializa y evita el COUNT sobre las mismas filas. Sin él, todo sigue igual.
        alertas_count = (
            len(alertas_activas) if alertas_activas is not None else ciudadano.alertas.filter(activa=True).count()
        )
        if alertas_count:
            badges["alertas"] = {"tipo": "numero", "valor": alertas_count, "color_hex": "#EF4444"}

        derivaciones_count = ciudadano.derivaciones_programas.filter(estado="PENDIENTE").count()
        if derivaciones_count:
            badges["derivaciones"] = {"tipo": "numero", "valor": derivaciones_count, "color_hex": "#F97316"}

        # G1-01 fase 2: acá se contaban los mensajes sin leer del ciudadano para el
        # badge de la solapa «Conversaciones». Se fue con la solapa.

        return badges

    @classmethod
    def crear_inscripcion_directa(cls, ciudadano, programa, responsable, notas=""):
        existe = InscripcionPrograma.objects.filter(
            ciudadano=ciudadano,
            programa=programa,
            estado__in=["ACTIVO", "EN_SEGUIMIENTO"],
        ).exists()
        if existe:
            raise ValueError(f"El ciudadano ya tiene una inscripción activa en {programa.nombre}")
        # Con una inscripción previa no activa la fila ya existe (`unique_together`):
        # se revive en vez de crear otra, que daba `IntegrityError` (LEG-02).
        return activar_inscripcion(ciudadano, programa, via="DIRECTO", usuario=responsable, notas=notas)

    @classmethod
    def obtener_historial_programas(cls, ciudadano):
        return (
            InscripcionPrograma.objects.filter(ciudadano=ciudadano)
            .select_related("programa", "responsable")
            .order_by("-fecha_inscripcion")
        )

    @classmethod
    def cerrar_inscripcion(cls, inscripcion, motivo_cierre, usuario):
        from django.utils import timezone

        if inscripcion.estado == "CERRADO":
            raise ValueError("La inscripción ya está cerrada")
        inscripcion.estado = "CERRADO"
        inscripcion.fecha_cierre = timezone.localdate()
        inscripcion.motivo_cierre = motivo_cierre
        nota_cierre = (
            f"\n\n[{timezone.now().strftime('%d/%m/%Y %H:%M')}] "
            f"Cerrado por {usuario.get_full_name() or usuario.username}\n"
            f"Motivo: {motivo_cierre}"
        )
        inscripcion.notas += nota_cierre
        inscripcion.save()

    @classmethod
    def _obtener_url_programa(cls, tipo_programa):
        url_map = {
            "ACOMPANAMIENTO_SOCIAL": "legajos:programa_detalle",
            "ECONOMICO": "programas:economico_detalle",
            "FAMILIAR": "programas:familiar_detalle",
        }
        return url_map.get(tipo_programa, "legajos:programa_detalle")

    @classmethod
    def _normalizar_tipo_programa(cls, tipo_programa):
        valor = (tipo_programa or "").upper().strip()
        ascii_valor = unicodedata.normalize("NFKD", valor).encode("ascii", "ignore").decode("ascii")
        ascii_valor = re.sub(r"[^A-Z0-9]+", "_", ascii_valor).strip("_")
        return ascii_valor or "PROGRAMA"

    @classmethod
    def _obtener_solapa_dispositivos(cls, ciudadano, user):
        """Solapa «Dispositivos»: la trayectoria de estadías de la persona (P16 del mockup).

        Se ofrece cuando la persona **tiene alguna estadía** —abierta o cerrada— y quien
        mira es del programa. No depende de que esté alojada hoy ni de que su inscripción
        siga vigente: la historia no se va cuando la persona egresa.

        «Ser del programa» es la capacidad `dispositivo.ver` con alcance a Dispositivos,
        nunca el nombre de un grupo; además hace falta `ciudadano.ver`, como en la pantalla. Sin ``user`` no se ofrece: es el default seguro.
        No filtra por el alcance fino del dispositivo (decisión §4.11 de la propuesta v2).

        Navega a la pantalla propia (`url`) y no embebe: así el legajo, que tiene
        presupuesto de consultas, paga un solo COUNT.
        """
        from django.urls import reverse

        from core import rbac

        from ..selectors.trayectoria import resumen_de_estadias
        from .dispositivos import CAP_VER, programa_dispositivos, puede_en_programa_dispositivos

        if user is None or not (puede_en_programa_dispositivos(user, CAP_VER) and rbac.puede(user, "ciudadano.ver")):
            return None
        total, abiertas = resumen_de_estadias(ciudadano)
        if not total:
            return None
        programa = programa_dispositivos(user)
        return {
            "id": "programa_DISPOSITIVOS",
            "nombre": programa.nombre,
            "icono": programa.icono or "bed",
            "color": programa.color,
            "url": reverse("legajos:dispositivos_ciudadano", args=[ciudadano.pk]),
            "orden": 100 + programa.orden,
            "estatica": False,
            # El título es lo que dice el bloque «Programas activos» del legajo: sin él quedaba
            # vacío y, con solo estadías cerradas, parecía que el programa seguía activo.
            "badge": {
                "tipo": "numero",
                "valor": total,
                "color_hex": "var(--bg-brand)",
                "title": "Alojada" if abiertas else "Sin estadía activa",
            },
            # Sin panel dedicado en el legajo: el contenido vive en su pantalla.
            "contenido_embebido": True,
        }

    @classmethod
    def _obtener_solapa_becas(cls, ciudadano, resumen_becas=None):
        """Genera la solapa dinámica 'Becas' si el ciudadano tiene formularios (issue #80).

        Sin 'url': se renderiza embebida en el legajo (tab-becas), igual que Resumen
        o Derivaciones, en vez de redirigir a la página standalone.
        """
        if resumen_becas is None:
            from programas.models import Formulario, ListaEspera
            from programas.services.cupo import estado_relevante_becas

            formularios_qs = Formulario.objects.filter(ciudadano=ciudadano)
            filas = set(formularios_qs.values_list("estado", "relevamiento__convocatoria__ocupa_cupo"))
            if not filas:
                return None
            # Análisis #1509: los casos de una convocatoria informativa no se resuelven.
            estados = {estado for estado, ocupa_cupo in filas if ocupa_cupo}

            en_espera = ListaEspera.objects.filter(formulario__ciudadano=ciudadano, promovido=False).exists()
            texto, color = estado_relevante_becas(
                estados, en_espera, respondio_informativa=any(not ocupa_cupo for _, ocupa_cupo in filas)
            )
        else:
            if not resumen_becas["formularios"]:
                return None
            texto = resumen_becas["estado_texto"]
            color = resumen_becas["estado_color"]
        color_hex = {
            "success": "var(--text-fg-success)",
            "warning": "var(--text-fg-warning)",
            "danger": "var(--text-fg-danger)",
            "gray": "var(--text-body-subtle)",
        }[color]
        badge = {"tipo": "punto", "color_hex": color_hex, "title": texto}

        return {
            "id": "becas",
            "nombre": "Becas",
            "icono": "graduation-cap",
            "orden": 200,
            "estatica": False,
            "badge": badge,
            # Contenido dedicado (_resumen_ciudadano.html): el template la excluye
            # del loop genérico de solapas de programa.
            "contenido_embebido": True,
        }

    @classmethod
    def obtener_resumen_becas_ciudadano(cls, ciudadano, user=None):
        """Datos del resumen de Becas de un ciudadano (issue #80).

        Reusado por la vista standalone (programas.views.solapas_becas) y por la tab
        embebida "Becas" del legajo (legajos.selectors.ciudadanos.build_ciudadano_detail_context).

        BEC-23 (D-B23): el legajo es transversal, así que la solapa muestra los casos
        de cualquier segmento —no solo los del alcance de quien mira— pero **oculta los
        del link público** a quien no tiene RN-P13, que es la única regla de visibilidad
        que Becas define sobre el caso en sí. Sin ``user`` se asume que no la tiene: esto
        lo consume también una vista sin request a mano y el default seguro es ocultar.

        La capacidad se evalúa **sin acotar al Programa Becas** a propósito: resolverlo
        acá agrega una lectura de ``Programa`` a una pantalla transversal cuyo
        presupuesto de consultas no tolera duplicadas (``legajo_detalle`` en
        ``scripts/perf_budgets.json``). Acotarlo es parte del barrido de SEC-06/SEC-07.
        """
        from programas.models import Formulario
        from programas.services.autorizacion import sin_formularios_publicos_si_no_puede
        from programas.services.cupo import estado_relevante_becas

        # Por el manager relacionado: deja el ciudadano ya apuntado en cada fila, así
        # ``Formulario.__str__`` (que lo interpola) no lo relee. Y sin los dos JSON, que
        # ninguna de las dos pantallas que consumen este resumen abre.
        formularios = list(
            sin_formularios_publicos_si_no_puede(
                ciudadano.formularios_becas.select_related(
                    "relevamiento__convocatoria__segmento",
                    "relevamiento__convocatoria__subsegmento",
                ),
                user,
            )
            .defer("data", "datos_identificacion")
            .prefetch_related("lista_espera")
            .order_by("-creado")
        )

        # Anotar cada formulario con en_espera_activa usando el prefetch (sin queries extra)
        for f in formularios:
            f.en_espera_activa = any(not le.promovido for le in f.lista_espera.all())

        if formularios:
            # Análisis #1509: los casos de una convocatoria informativa no se resuelven.
            estados = {f.estado for f in formularios if f.relevamiento.convocatoria.ocupa_cupo}
            en_espera = any(f.en_espera_activa for f in formularios)
            informativa = any(f.relevamiento.convocatoria.es_informativa for f in formularios)
            estado_texto, estado_color = estado_relevante_becas(estados, en_espera, respondio_informativa=informativa)
        else:
            estado_texto, estado_color = "—", "gray"

        # Stat cards basadas en formulario más reciente
        formulario_reciente = formularios[0] if formularios else None
        segmento_nombre = formulario_reciente.relevamiento.convocatoria.segmento.nombre if formulario_reciente else "—"
        fecha_envio = formulario_reciente.creado if formulario_reciente else None

        return {
            "formularios": formularios,
            "estado_texto": estado_texto,
            "estado_color": estado_color,
            "segmento_nombre": segmento_nombre,
            "fecha_envio": fecha_envio,
            "Formulario": Formulario,  # para acceder a Estado choices en template
        }

    @classmethod
    def _obtener_badge_programa(cls, inscripcion):
        from django.utils import timezone

        if inscripcion.estado == "PENDIENTE":
            return {"tipo": "punto", "color_hex": "#F59E0B", "title": "Inscripción pendiente"}

        modificado = getattr(inscripcion, "modificado", None)
        if inscripcion.estado == "EN_SEGUIMIENTO" and modificado:
            dias = (timezone.now() - modificado).days
            if dias > 30:
                return {
                    "tipo": "punto",
                    "color_hex": "#F97316",
                    "title": f"Sin actividad hace {dias} días",
                }
        return None
