from .models import Notificacion


def notificaciones_contexto(request):
    """Entrega la cantidad de notificaciones internas no leídas del usuario autenticado."""
    usuario = getattr(request, 'user', None)
    if not usuario or not getattr(usuario, 'is_authenticated', False):
        return {'notificaciones_no_leidas': 0}

    if not getattr(usuario, 'is_active', False) or not getattr(usuario, 'identidad_verificada', False):
        return {'notificaciones_no_leidas': 0}

    total = Notificacion.objects.filter(
        destinatario=usuario,
        canal=Notificacion.CANAL_INTERNO,
        leida=False,
    ).count()
    return {'notificaciones_no_leidas': total}