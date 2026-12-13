from django.urls import path

from . import views

app_name = 'notificaciones'

urlpatterns = [
    path('', views.lista_notificaciones, name='lista'),
    path('<int:pk>/leida/', views.marcar_notificacion_leida, name='marcar_leida'),
    path('marcar-todas-leidas/', views.marcar_todas_leidas, name='marcar_todas_leidas'),
    path('<int:pk>/reintentar-correo/', views.reintentar_correo_view, name='reintentar_correo'),
]