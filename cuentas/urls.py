# ==============================================================================
# 1. IMPORTACIONES DE ENRUTAMIENTO Y VISTAS DE CUENTAS
# ==============================================================================
from django.urls import path

from .views import (
    administracion_view,
    alternar_activacion_usuario_view,
    inicio_view,
    login_view,
    logout_view,
    revocar_suplencia_view,
)


# ==============================================================================
# 2. DEFINICIÓN DE RUTAS DEL MÓDULO CUENTAS (RF01 / RF02 / RF15)
# ==============================================================================
app_name = 'cuentas'

urlpatterns = [
    # Ruta de inicio de sesión institucional (UI01)
    path('login/', login_view, name='login'),
    # Ruta de cierre de sesión autenticado por método POST
    path('logout/', logout_view, name='logout'),
    # Ruta de aterrizaje autenticada para sesiones activas
    path('inicio/', inicio_view, name='inicio'),
    # Panel de administración de cuentas, altas previas y suplencias (Superadmin)
    path('administracion/', administracion_view, name='administracion'),
    # Acción POST para activar/verificar o desactivar una cuenta de usuario
    path('usuarios/<int:usuario_id>/alternar-activacion/', alternar_activacion_usuario_view, name='alternar_activacion_usuario'),
    # Acción POST para revocar manualmente una suplencia vigente antes de su vencimiento
    path('suplencias/<int:habilitacion_id>/revocar/', revocar_suplencia_view, name='revocar_suplencia'),
]