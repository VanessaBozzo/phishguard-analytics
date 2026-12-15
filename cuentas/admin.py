from django.contrib import admin

from .models import Area, EventoAuditoria, Habilitacion, Permiso, Rol, RolPermiso, Usuario


@admin.register(Area)
class AreaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'activa')
    list_filter = ('activa',)
    search_fields = ('nombre',)


@admin.register(Usuario)
class UsuarioAdmin(admin.ModelAdmin):
    list_display = ('email', 'nombre', 'rol_principal', 'area', 'identidad_verificada', 'is_active')
    list_filter = ('rol_principal', 'area', 'identidad_verificada', 'is_active')
    search_fields = ('email', 'nombre')


@admin.register(Rol)
class RolAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'descripcion')


@admin.register(Permiso)
class PermisoAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'descripcion')
    search_fields = ('codigo',)


@admin.register(RolPermiso)
class RolPermisoAdmin(admin.ModelAdmin):
    list_display = ('rol', 'permiso')
    list_filter = ('rol',)


@admin.register(Habilitacion)
class HabilitacionAdmin(admin.ModelAdmin):
    list_display = ('usuario', 'rol', 'autorizador', 'inicio', 'fin', 'fecha_revocacion')
    list_filter = ('rol', 'fecha_revocacion')
    search_fields = ('usuario__email', 'motivo')


@admin.register(EventoAuditoria)
class EventoAuditoriaAdmin(admin.ModelAdmin):
    list_display = ('fecha', 'accion', 'tipo_entidad', 'id_entidad_ref', 'actor')
    list_filter = ('accion', 'tipo_entidad')
    search_fields = ('id_entidad_ref', 'detalle_tecnico')
