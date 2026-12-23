"""URLs del backoffice del Programa Becas (namespace ``becas``)."""

from django.urls import path

from programas.views import configuracion as cfg
from programas.views import cupo as cpo
from programas.views import dashboard_becas as dsh
from programas.views import diseno as dis
from programas.views import edicion_respuestas as ers
from programas.views import eliminacion as eli
from programas.views import importaciones as imp
from programas.views import inicio_becas as ini
from programas.views import pausas as pau
from programas.views import proceso_masivo as masivo
from programas.views import relevamientos as rel
from programas.views import reportes_becas as rpt
from programas.views import revision as rev
from programas.views import solapas_becas as sb

app_name = "becas"

urlpatterns = [
    # `/becas/` daba 404 a todo usuario de backoffice: faltaba la raíz del módulo
    # (#521). Redirige al primer listado que el usuario puede ver.
    path("", ini.inicio, name="inicio"),
    path("reportes/", rpt.ReportesHubView.as_view(), name="reportes"),
    path("reportes/<str:reporte>/", rpt.ReporteBecasView.as_view(), name="reporte_detalle"),
    path("reportes/<str:reporte>/export/<str:formato>/", rpt.ReporteBecasExportView.as_view(), name="reporte_exportar"),
    path("pausas/<str:tipo>/<int:pk>/", pau.gestionar_pausa, name="gestionar_pausa"),
    # --- Configuración: Programas (SIIS) ---
    path("config/programas/", cfg.ProgramaSiisListView.as_view(), name="programas"),
    path("config/programas/nuevo/", cfg.ProgramaSiisCreateView.as_view(), name="programa_crear"),
    path("config/programas/<int:pk>/", cfg.ProgramaSiisDetailView.as_view(), name="programa_detalle"),
    path("config/programas/<int:pk>/eliminar/", eli.programa_eliminar, name="programa_eliminar"),
    path(
        "config/programas/<int:pk>/identificadores-siis/",
        cfg.programa_identificadores_siis,
        name="programa_identificadores_siis",
    ),
    # Proceso masivo a SIIS: no se enlaza desde ningun lado a proposito. Lo que
    # lo protege es la capacidad becas.programa.proceso_masivo, no el silencio.
    path(
        "config/programas/<int:pk>/proceso-masivo/",
        masivo.ProcesoMasivoView.as_view(),
        name="proceso_masivo",
    ),
    path(
        "config/programas/<int:pk>/proceso-masivo/lanzar/",
        masivo.proceso_masivo_lanzar,
        name="proceso_masivo_lanzar",
    ),
    path(
        "config/programas/<int:pk>/proceso-masivo/frenar/",
        masivo.proceso_masivo_frenar,
        name="proceso_masivo_frenar",
    ),
    # --- Solapa Dashboard del programa (análisis #366) ---
    path("config/programas/<int:pk>/dashboard/datos/", dsh.programa_dashboard_datos, name="programa_dashboard_datos"),
    path(
        "config/programas/<int:pk>/dashboard/export/<str:formato>/",
        dsh.programa_dashboard_exportar,
        name="programa_dashboard_exportar",
    ),
    path(
        # El `<str:formato>` reemplaza al `xlsx/` fijo de antes (PERF-03): la URL vieja
        # sigue resolviendo al mismo archivo, así que un favorito guardado no se rompe.
        "config/programas/<int:pk>/dashboard/respuestas/<int:convocatoria_pk>/<str:formato>/",
        dsh.programa_dashboard_respuestas,
        name="programa_dashboard_respuestas",
    ),
    path(
        "config/programas/<int:programa_pk>/requisitos/nuevo/",
        cfg.requisito_programa_crear,
        name="requisito_programa_crear",
    ),
    # --- Configuración: Segmentos ---
    path("config/segmentos/", cfg.SegmentoListView.as_view(), name="segmentos"),
    path("config/segmentos/nuevo/", cfg.SegmentoCreateView.as_view(), name="segmento_crear"),
    path("config/segmentos/<int:pk>/", cfg.SegmentoDetailView.as_view(), name="segmento_detalle"),
    path("config/segmentos/<int:pk>/editar/", cfg.SegmentoUpdateView.as_view(), name="segmento_editar"),
    path("config/segmentos/<int:pk>/toggle/", cfg.segmento_toggle_activo, name="segmento_toggle"),
    path("config/segmentos/<int:pk>/eliminar/", eli.segmento_eliminar, name="segmento_eliminar"),
    # --- Subsegmentos ---
    path("config/segmentos/<int:segmento_pk>/subsegmentos/nuevo/", cfg.subsegmento_crear, name="subsegmento_crear"),
    path(
        "config/segmentos/<int:pk>/subsegmentos-json/",
        cfg.segmento_subsegmentos_json,
        name="segmento_subsegmentos_json",
    ),
    path("config/subsegmentos/<int:pk>/", cfg.SubsegmentoDetailView.as_view(), name="subsegmento_detalle"),
    path("config/subsegmentos/<int:pk>/editar/", cfg.subsegmento_editar, name="subsegmento_editar"),
    path("config/subsegmentos/<int:pk>/eliminar/", cfg.subsegmento_eliminar, name="subsegmento_eliminar"),
    # --- Coordinadores ---
    path(
        "config/segmentos/<int:segmento_pk>/coordinadores/asignar/", cfg.coordinador_asignar, name="coordinador_asignar"
    ),
    path("config/coordinadores/<int:pk>/desasignar/", cfg.coordinador_desasignar, name="coordinador_desasignar"),
    # --- Requisitos nativos ---
    path("config/segmentos/<int:segmento_pk>/requisitos/nuevo/", cfg.requisito_crear, name="requisito_crear"),
    path("config/requisitos/<int:pk>/editar/", cfg.requisito_editar, name="requisito_editar"),
    path("config/requisitos/<int:pk>/eliminar/", cfg.requisito_eliminar, name="requisito_eliminar"),
    path(
        "config/requisitos/reordenar/<str:nivel>/<int:pk>/",
        cfg.requisitos_reordenar,
        name="requisitos_reordenar",
    ),
    path("config/requisitos/", cfg.RequisitosSegmentoView.as_view(), name="requisitos_segmento"),
    # --- Preguntas globales (cuestionario social) ---
    path("config/preguntas/", cfg.PreguntaGlobalListView.as_view(), name="preguntas"),
    path("config/preguntas/nueva/", cfg.PreguntaGlobalCreateView.as_view(), name="pregunta_crear"),
    path("config/preguntas/<int:pk>/editar/", cfg.PreguntaGlobalUpdateView.as_view(), name="pregunta_editar"),
    path("config/preguntas/<int:pk>/toggle/", cfg.pregunta_toggle_activo, name="pregunta_toggle"),
    path("config/preguntas/<int:pk>/eliminar/", cfg.pregunta_eliminar, name="pregunta_eliminar"),
    path("config/preguntas/reordenar/", cfg.preguntas_reordenar, name="preguntas_reordenar"),
    path("config/grupos/nuevo/", cfg.grupo_crear, name="grupo_crear"),
    path("config/grupos/<int:pk>/editar/", cfg.grupo_editar, name="grupo_editar"),
    path("config/grupos/<int:pk>/eliminar/", cfg.grupo_eliminar, name="grupo_eliminar"),
    # --- Convocatorias ---
    path("convocatorias/", rel.ConvocatoriaListView.as_view(), name="convocatorias"),
    path("convocatorias/nueva/", rel.ConvocatoriaCreateView.as_view(), name="convocatoria_crear"),
    path("convocatorias/<int:pk>/", rel.ConvocatoriaDetailView.as_view(), name="convocatoria_detalle"),
    path("convocatorias/<int:pk>/editar/", rel.ConvocatoriaUpdateView.as_view(), name="convocatoria_editar"),
    path("convocatorias/<int:pk>/toggle/", rel.convocatoria_toggle_activo, name="convocatoria_toggle"),
    path("convocatorias/<int:pk>/reactivar/", rel.convocatoria_reactivar, name="convocatoria_reactivar"),
    path("convocatorias/<int:pk>/eliminar/", eli.convocatoria_eliminar, name="convocatoria_eliminar"),
    path(
        "convocatorias/<int:pk>/export/beneficiarios/",
        rel.convocatoria_export_beneficiarios,
        name="convocatoria_export_beneficiarios",
    ),
    path(
        "convocatorias/<int:pk>/export/relevamientos/",
        rel.convocatoria_export_relevamientos,
        name="convocatoria_export_relevamientos",
    ),
    path(
        "convocatorias/<int:pk>/export/lista-espera/",
        rel.convocatoria_export_lista_espera,
        name="convocatoria_export_lista_espera",
    ),
    # --- Relevamientos ---
    path("relevamientos/", rel.RelevamientoListView.as_view(), name="relevamientos"),
    path("relevamientos/nuevo/", rel.RelevamientoCreateView.as_view(), name="relevamiento_crear"),
    path("relevamientos/<int:pk>/", rel.RelevamientoDetailView.as_view(), name="relevamiento_detalle"),
    path("relevamientos/<int:pk>/finalizar/", rel.relevamiento_finalizar, name="relevamiento_finalizar"),
    path("relevamientos/<int:pk>/reabrir/", rel.relevamiento_reabrir, name="relevamiento_reabrir"),
    path("relevamientos/<int:pk>/eliminar/", eli.relevamiento_eliminar, name="relevamiento_eliminar"),
    path("relevamientos/<int:pk>/reasignar/", rel.relevamiento_reasignar, name="relevamiento_reasignar"),
    # Cambio 57: el padrón es de la convocatoria (lo usan los dos canales).
    path("convocatorias/<int:pk>/padron/", rel.convocatoria_padron, name="convocatoria_padron"),
    path(
        "relevamientos/<int:pk>/importacion/plantilla/",
        imp.relevamiento_importacion_plantilla,
        name="relevamiento_importacion_plantilla",
    ),
    path("relevamientos/<int:pk>/importacion/", imp.relevamiento_importar, name="relevamiento_importar"),
    path(
        "relevamientos/<int:pk>/importacion/estado/",
        imp.relevamiento_importacion_estado,
        name="relevamiento_importacion_estado",
    ),
    path(
        "relevamientos/<int:pk>/importacion/<int:importacion_pk>/confirmar/",
        imp.relevamiento_importacion_confirmar,
        name="relevamiento_importacion_confirmar",
    ),
    path(
        "relevamientos/<int:pk>/importacion/<int:importacion_pk>/reanudar/",
        imp.relevamiento_importacion_reanudar,
        name="relevamiento_importacion_reanudar",
    ),
    path("relevamientos/<int:pk>/padron/", rel.relevamiento_padron, name="relevamiento_padron"),
    path("relevamientos/<int:pk>/padron/quitar/", rel.relevamiento_padron_quitar, name="relevamiento_padron_quitar"),
    # Constructor del formulario de la convocatoria (Cambio 58, fase 3).
    path(
        "convocatorias/<int:pk>/formulario/", dis.ConvocatoriaFormularioView.as_view(), name="convocatoria_formulario"
    ),
    path("convocatorias/<int:pk>/formulario/mover/", dis.formulario_mover, name="formulario_mover"),
    path("convocatorias/<int:pk>/formulario/grupo/", dis.formulario_grupo_crear, name="formulario_grupo_crear"),
    path("convocatorias/<int:pk>/formulario/texto/", dis.formulario_texto_crear, name="formulario_texto_crear"),
    path(
        "convocatorias/<int:pk>/formulario/campo-propio/", dis.formulario_propio_crear, name="formulario_propio_crear"
    ),
    path("convocatorias/<int:pk>/formulario/restablecer/", dis.formulario_restablecer, name="formulario_restablecer"),
    path(
        "convocatorias/<int:pk>/formulario/<str:clave>/editar/",
        dis.formulario_item_editar,
        name="formulario_item_editar",
    ),
    path(
        "convocatorias/<int:pk>/formulario/<str:clave>/condicion/",
        dis.formulario_condicion,
        name="formulario_condicion",
    ),
    path(
        "convocatorias/<int:pk>/formulario/<str:clave>/eliminar/",
        dis.formulario_item_eliminar,
        name="formulario_item_eliminar",
    ),
    path(
        "convocatorias/<int:pk>/padron/plantilla/",
        rel.convocatoria_padron_plantilla,
        name="convocatoria_padron_plantilla",
    ),
    path("relevamientos/<int:pk>/reprogramar/", rel.relevamiento_reprogramar, name="relevamiento_reprogramar"),
    path("relevamientos/<int:pk>/cupo/", rel.relevamiento_modificar_cupo, name="relevamiento_modificar_cupo"),
    # --- Revisión de casos ---
    path("revision/", rev.RevisionPersonasListView.as_view(), name="revision"),
    path("revision/renaper/pendientes/", rev.RenaperPendientesListView.as_view(), name="renaper_pendientes"),
    path("revision/relevamiento/<int:relevamiento_pk>/", rev.revision_formularios, name="revision_formularios"),
    path("revision/relevamiento/<int:pk>/terminar/", rev.relevamiento_terminar, name="revision_terminar"),
    path("revision/formulario/<int:pk>/", rev.formulario_detalle, name="formulario_detalle"),
    path("revision/formulario/<int:pk>/respuestas/", ers.formulario_respuestas, name="formulario_respuestas"),
    path("revision/formulario/<int:pk>/validar-sis/", rev.formulario_validar_sis, name="formulario_validar_sis"),
    path("revision/formulario/<int:pk>/aprobar/", rev.formulario_aprobar, name="formulario_aprobar"),
    path(
        "revision/formulario/<int:pk>/resolver-duplicado/",
        rev.formulario_resolver_duplicado,
        name="formulario_resolver_duplicado",
    ),
    path("revision/formulario/<int:pk>/rechazar/", rev.formulario_rechazar, name="formulario_rechazar"),
    path(
        "revision/formulario/<int:pk>/reenviar-aviso/",
        rev.formulario_reenviar_aviso,
        name="formulario_reenviar_aviso",
    ),
    path(
        "revision/formulario/<int:pk>/actualizar-genero/",
        rev.formulario_actualizar_genero,
        name="formulario_actualizar_genero",
    ),
    path(
        "revision/formulario/<int:pk>/revalidar-renaper/",
        rev.formulario_revalidar_renaper,
        name="formulario_revalidar_renaper",
    ),
    path(
        "revision/formulario/<int:pk>/forzar-identidad/",
        rev.formulario_forzar_identidad,
        name="formulario_forzar_identidad",
    ),
    path(
        "revision/formulario/<int:pk>/validar-padron/",
        rev.formulario_validar_padron,
        name="formulario_validar_padron",
    ),
    # --- Alta del beneficiario en SIIS (tabla intermedia) ---
    path("revision/formulario/<int:pk>/enviar-siis/", rev.formulario_enviar_siis, name="formulario_enviar_siis"),
    path("revision/formulario/<int:pk>/datos-siis/", rev.formulario_datos_siis, name="formulario_datos_siis"),
    path("revision/siis/localidades/", rev.siis_localidades_json, name="siis_localidades"),
    path("revision/siis/funciones/", rev.siis_funciones_json, name="siis_funciones"),
    # --- Cupo y lista de espera (#78) ---
    path("cupo/segmento/<int:pk>/", cpo.CupoSegmentoDetailView.as_view(), name="cupo_segmento"),
    path("cupo/beneficiario/<int:pk>/baja/", cpo.dar_baja_beneficiario_view, name="beneficiario_dar_baja"),
    path("cupo/lista-espera/<int:pk>/promover/", cpo.promover_lista_espera_view, name="lista_espera_promover"),
    path("cupo/formulario/<int:pk>/agregar-espera/", cpo.agregar_lista_espera_view, name="formulario_agregar_espera"),
    # --- Solapa Becas en legajo (#80) ---
    path("becas/ciudadano/<int:pk>/", sb.becas_ciudadano_detalle, name="becas_ciudadano_detalle"),
]
