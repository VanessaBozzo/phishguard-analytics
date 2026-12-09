# ==============================================================================
# 1. IMPORTACIONES DE ENRUTAMIENTO DEL MÓDULO CUENTAS
# ==============================================================================
from django.urls import path

from . import views


# ==============================================================================
# 2. RUTAS DE AUTENTICACIÓN, ATERRIZAJE Y ADMINISTRACIÓN DE CUENTAS (KAN-40 / KAN-41)
# ==============================================================================
app_name = 'cuentas'

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('inicio/', views.inicio_view, name='inicio'),
    path('administracion/', views.administracion_view, name='administracion'),
    path(
        'usuarios/<int:usuario_id>/alternar/',
        views.alternar_activacion_usuario_view,
        name='alternar_activacion_usuario',
    ),
    path(
        'suplencias/<int:habilitacion_id>/revocar/',
        views.revocar_suplencia_view,
        name='revocar_suplencia',
    ),
]