# ==============================================================================
# 1. IMPORTACIONES DE VISTAS DE NOTIFICACIONES, PERMISOS Y SERVICIOS (RF12)
# ==============================================================================
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_POST

from cuentas.models import Usuario

from .models import Notificacion
from .services import reintentar_notificacion_correo


def _tiene_suplencia_analista(usuario):
    """Indica si el usuario opera con rol vigente de Analista sin tenerlo como rol principal."""
    if not usuario or not getattr(usuario, 'is_authenticated', False):
        return False
    if not usuario.is_active or not getattr(usuario, 'identidad_verificada', False):
        return False
    return (
        getattr(usuario, 'rol_principal', None) != Usuario.ROL_ANALISTA
        and usuario.tiene_rol_vigente(Usuario.ROL_ANALISTA)
    )


# ==============================================================================
# 2. VISTAS DE LISTADO, LECTURA Y REINTENTO DE NOTIFICACIONES (HU09 / RF12)
# ==============================================================================
@login_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def lista_notificaciones(request):
    """Muestra únicamente las notificaciones internas del usuario y sus envíos de correo asociados."""
    usuario = request.user
    if not usuario.is_active or not getattr(usuario, 'identidad_verificada', False):
        raise PermissionDenied('Tu cuenta no está habilitada para consultar notificaciones.')

    estado_filtro = (request.GET.get('estado') or '').strip()

    avisos_internos = Notificacion.objects.filter(
        destinatario=usuario,
        canal=Notificacion.CANAL_INTERNO,
    ).select_related('caso')

    if estado_filtro == 'no_leidas':
        avisos_internos = avisos_internos.filter(leida=False)
    elif estado_filtro == 'leidas':
        avisos_internos = avisos_internos.filter(leida=True)

    envios_correo = Notificacion.objects.filter(
        destinatario=usuario,
        canal=Notificacion.CANAL_CORREO,
    ).select_related('caso')[:25]

    total_no_leidas = Notificacion.objects.filter(
        destinatario=usuario,
        canal=Notificacion.CANAL_INTERNO,
        leida=False,
    ).count()

    return render(
        request,
        'notificaciones/lista_notificaciones.html',
        {
            'avisos_internos': avisos_internos,
            'envios_correo': envios_correo,
            'total_no_leidas': total_no_leidas,
            'estado_filtro': estado_filtro,
            'suplencia_analista': _tiene_suplencia_analista(usuario),
        },
    )


@require_POST
@login_required
def marcar_notificacion_leida(request, pk):
    """Marca como leída una notificación interna perteneciente al usuario autenticado."""
    notificacion = get_object_or_404(
        Notificacion,
        pk=pk,
        destinatario=request.user,
        canal=Notificacion.CANAL_INTERNO,
    )
    notificacion.marcar_leida()

    ir_a_destino = request.POST.get('abrir_destino') == '1'
    if ir_a_destino and notificacion.url_destino and notificacion.url_destino.startswith('/'):
        return redirect(notificacion.url_destino)

    return redirect('notificaciones:lista')


@require_POST
@login_required
def marcar_todas_leidas(request):
    """Marca como leídas todas las notificaciones internas pendientes del usuario."""
    pendientes = Notificacion.objects.filter(
        destinatario=request.user,
        canal=Notificacion.CANAL_INTERNO,
        leida=False,
    )
    for aviso in pendientes:
        aviso.marcar_leida()

    messages.success(request, 'Todas las notificaciones internas fueron marcadas como leídas.')
    return redirect('notificaciones:lista')


@require_POST
@login_required
def reintentar_correo_view(request, pk):
    """Reintenta el envío de un aviso por correo fallido o pendiente sin duplicar registros."""
    es_superadmin = request.user.tiene_rol_vigente(Usuario.ROL_SUPERADMIN)
    if es_superadmin:
        notificacion = get_object_or_404(
            Notificacion,
            pk=pk,
            canal=Notificacion.CANAL_CORREO,
        )
    else:
        notificacion = get_object_or_404(
            Notificacion,
            pk=pk,
            destinatario=request.user,
            canal=Notificacion.CANAL_CORREO,
        )

    if notificacion.estado_envio == Notificacion.ESTADO_ENVIO_ENVIADO:
        messages.info(request, 'Este aviso por correo ya figura como enviado.')
        return redirect('notificaciones:lista')

    ok = reintentar_notificacion_correo(notificacion, actor=request.user)
    if ok:
        messages.success(request, 'Reintento de correo completado correctamente.')
    else:
        messages.error(
            request,
            f'El reintento de correo volvió a fallar (intentos: {notificacion.intentos}).',
        )

    return redirect('notificaciones:lista')