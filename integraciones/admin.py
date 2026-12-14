from django.contrib import admin

from .models import EstadisticaAnonima, ExcepcionConservacion, OperacionRespaldo


@admin.register(ExcepcionConservacion)
class ExcepcionConservacionAdmin(admin.ModelAdmin):
    list_display = ('caso', 'autorizador', 'inicio', 'fecha_revision', 'fin')
    list_filter = ('fin',)
    search_fields = ('caso__codigo', 'motivo')


@admin.register(OperacionRespaldo)
class OperacionRespaldoAdmin(admin.ModelAdmin):
    list_display = ('tipo', 'resultado', 'ejecutor', 'inicio', 'termino', 'referencia_copia')
    list_filter = ('tipo', 'resultado')
    search_fields = ('referencia_copia', 'incidencia')


@admin.register(EstadisticaAnonima)
class EstadisticaAnonimaAdmin(admin.ModelAdmin):
    list_display = ('periodo', 'categoria_indicador', 'fecha_generacion')
    list_filter = ('periodo', 'categoria_indicador')
