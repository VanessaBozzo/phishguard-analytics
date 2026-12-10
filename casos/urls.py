# ==============================================================================
# 1. IMPORTACIONES DE ENRUTAMIENTO Y VISTAS DEL MÓDULO CASOS
# ==============================================================================
from django.urls import path

from . import views

app_name = 'casos'


# ==============================================================================
# 2. PATRONES DE URL DE REPORTE, BANDEJA, DETALLE, ANTECEDENTES Y RESOLUCIÓN
# ==============================================================================
urlpatterns = [
    path('', views.bandeja_casos, name='bandeja_casos'),
    path('nuevo/', views.crear_reporte, name='crear_reporte'),
    path('<int:pk>/', views.detalle_caso, name='detalle_caso'),
    path('<int:pk>/solicitar-antecedente/', views.solicitar_antecedente, name='solicitar_antecedente'),
    path('<int:pk>/aportar-antecedente/', views.aportar_antecedente, name='aportar_antecedente'),
    path('<int:pk>/resolver/', views.resolver_caso, name='resolver_caso'),
]