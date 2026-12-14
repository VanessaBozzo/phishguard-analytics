# ==============================================================================
# 1. IMPORTACIONES DE ENRUTAMIENTO Y VISTAS DE CASOS
# ==============================================================================
from django.urls import path

from . import views, views_indicadores

app_name = 'casos'


# ==============================================================================
# 2. RUTAS DE REPORTE, BANDEJA, DETALLE, ASIGNACIÓN, ANTECEDENTES Y CIERRE
# ==============================================================================
urlpatterns = [
    path('reportar/', views.crear_reporte, name='crear_reporte'),
    path('', views.bandeja_casos, name='bandeja_casos'),
    path('<int:pk>/', views.detalle_caso, name='detalle_caso'),
    path('<int:pk>/asignar/', views.tomar_o_transferir_caso, name='tomar_o_transferir_caso'),
    path('<int:pk>/solicitar-antecedentes/', views.solicitar_antecedentes, name='solicitar_antecedentes'),
    path('<int:pk>/aportar-antecedente/', views.aportar_antecedente, name='aportar_antecedente'),
    path('<int:pk>/resolver/', views.resolver_caso, name='resolver_caso'),
    path('<int:pk>/nueva-revision/', views.solicitar_nueva_revision, name='solicitar_nueva_revision'),
    path('<int:pk>/reintentar-analisis/', views.reintentar_analisis, name='reintentar_analisis'),
    path('indicadores/', views_indicadores.panel_indicadores, name='indicadores'),
    path('indicadores/exportar/csv/', views_indicadores.exportar_indicadores_csv, name='exportar_indicadores_csv'),
    path('indicadores/exportar/pdf/', views_indicadores.exportar_indicadores_pdf, name='exportar_indicadores_pdf'),
]