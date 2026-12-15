from django.contrib import admin

from .models import (
    AnalisisPreliminar,
    AporteAntecedente,
    AsignacionCaso,
    Caso,
    EnlaceDetectado,
    Resolucion,
    SolicitudAntecedente,
)


@admin.register(Caso)
class CasoAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'estado', 'prioridad', 'area_reporte', 'autor', 'fecha_recepcion', 'fecha_cierre')
    list_filter = ('estado', 'prioridad', 'area_reporte')
    search_fields = ('codigo', 'asunto', 'remitente', 'autor__email')
    readonly_fields = ('codigo',)


@admin.register(EnlaceDetectado)
class EnlaceDetectadoAdmin(admin.ModelAdmin):
    list_display = ('caso', 'procedencia', 'direccion')
    list_filter = ('procedencia',)
    search_fields = ('caso__codigo', 'direccion')


@admin.register(AnalisisPreliminar)
class AnalisisPreliminarAdmin(admin.ModelAdmin):
    list_display = ('caso', 'origen', 'estado', 'version_modelo_reglas', 'inicio', 'termino')
    list_filter = ('origen', 'estado')
    search_fields = ('caso__codigo', 'version_modelo_reglas', 'incidencia')


@admin.register(AsignacionCaso)
class AsignacionCasoAdmin(admin.ModelAdmin):
    list_display = ('caso', 'responsable', 'autor_cambio', 'inicio', 'fin')
    list_filter = ('fin',)
    search_fields = ('caso__codigo', 'responsable__email')


@admin.register(SolicitudAntecedente)
class SolicitudAntecedenteAdmin(admin.ModelAdmin):
    list_display = ('caso', 'solicitante', 'estado', 'fecha_solicitud', 'fecha_vencimiento')
    list_filter = ('estado',)
    search_fields = ('caso__codigo', 'descripcion')


@admin.register(AporteAntecedente)
class AporteAntecedenteAdmin(admin.ModelAdmin):
    list_display = ('caso', 'autor', 'solicitud', 'fecha')
    search_fields = ('caso__codigo', 'autor__email')


@admin.register(Resolucion)
class ResolucionAdmin(admin.ModelAdmin):
    list_display = ('caso', 'analista', 'conclusion', 'fecha')
    list_filter = ('conclusion',)
    search_fields = ('caso__codigo', 'analista__email')
