# ==============================================================================
# 1. IMPORTACIONES DE SERVICIOS DE NOTIFICACIÓN, CORREO Y AUDITORÍA
# ==============================================================================
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from cuentas.models import EventoAuditoria, Habilitacion, Usuario

from .models import Notificacion

User = get_user_model()


def _registrar_evento_notificacion(actor, accion, id_entidad_ref, detalle_tecnico=''):
    """Registra eventos de notificación en auditoría sin exponer contenido sensible."""
    actor_valido = actor if getattr(actor, 'is_authenticated', False) else None
    EventoAuditoria.objects.create(
        actor=actor_valido,
        accion=accion,
        tipo_entidad='Notificacion',
        id_entidad_ref=str(id_entidad_ref),
        detalle_tecnico=detalle_tecnico,
    )


def _sanitizar_texto_breve(texto, limite=180):
    """Limpia saltos de línea y evita incluir URLs o bloques largos del correo reportado."""
    limpio = ' '.join(str(texto or '').split())
    sin_urls = []
    for token in limpio.split(' '):
        if token.lower().startswith(('http://', 'https://', 'www.')):
            sin_urls.append('[enlace omitido]')
        else:
            sin_urls.append(token)
    resultado = ' '.join(sin_urls).strip()
    if len(resultado) > limite:
        return f'{resultado[:limite - 3]}...'
    return resultado


def _enviar_correo_simple(destinatario_email, asunto, cuerpo):
    """Intenta enviar un correo breve usando la configuración de correo activa y retorna (ok, error)."""
    if not destinatario_email:
        return False, 'Destinatario sin correo electrónico registrado.'

    remitente = (
        getattr(settings, 'DEFAULT_FROM_EMAIL', '')
        or getattr(settings, 'EMAIL_HOST_USER', '')
        or 'no-reply@phishguard.local'
    )

    try:
        conexion = get_connection(fail_silently=False)
        mensaje = EmailMessage(
            subject=asunto,
            body=cuerpo,
            from_email=remitente,
            to=[destinatario_email],
            connection=conexion,
        )
        enviados = mensaje.send(fail_silently=False)
        if enviados < 1:
            return False, 'El backend de correo no confirmó envíos aceptados.'
        return True, ''
    except Exception as exc:
        return False, str(exc)


def obtener_destinatarios_analistas_activos(excluir_usuario_id=None):
    """Retorna usuarios activos y verificados con rol principal o suplencia vigente de Analista."""
    ahora = timezone.now()
    suplencias_ids = Habilitacion.objects.filter(
        rol__nombre=Usuario.ROL_ANALISTA,
        fecha_revocacion__isnull=True,
        inicio__lte=ahora,
    ).filter(
        Q(fin__isnull=True) | Q(fin__gte=ahora)
    ).values_list('usuario_id', flat=True)

    qs = (
        User.objects.filter(is_active=True, identidad_verificada=True)
        .filter(
            Q(rol_principal=Usuario.ROL_ANALISTA)
            | Q(pk__in=suplencias_ids)
        )
        .distinct()
    )
    if excluir_usuario_id:
        qs = qs.exclude(pk=excluir_usuario_id)
    return qs


def emitir_notificacion(
    destinatario,
    titulo,
    mensaje,
    caso=None,
    url_destino='',
    enviar_correo=False,
    actor=None,
):
    """Crea un aviso interno persistente y, si aplica, registra y despacha aviso breve por correo."""
    if not destinatario or not getattr(destinatario, 'is_active', False):
        return None

    titulo_limpio = _sanitizar_texto_breve(titulo, limite=150)
    mensaje_limpio = _sanitizar_texto_breve(mensaje, limite=400)

    with transaction.atomic():
        aviso_interno = Notificacion.objects.create(
            destinatario=destinatario,
            caso=caso,
            canal=Notificacion.CANAL_INTERNO,
            titulo=titulo_limpio,
            mensaje=mensaje_limpio,
            url_destino=url_destino or '',
            leida=False,
            estado_envio=Notificacion.ESTADO_ENVIO_ENVIADO,
        )

        aviso_correo = None
        if enviar_correo and getattr(destinatario, 'email', ''):
            aviso_correo = Notificacion.objects.create(
                destinatario=destinatario,
                caso=caso,
                canal=Notificacion.CANAL_CORREO,
                titulo=titulo_limpio,
                mensaje=mensaje_limpio,
                url_destino=url_destino or '',
                leida=True,
                estado_envio=Notificacion.ESTADO_ENVIO_PENDIENTE,
            )
            ok, error = _enviar_correo_simple(
                destinatario_email=destinatario.email,
                asunto=f'[PhishGuard Analytics] {titulo_limpio}',
                cuerpo=(
                    f'{mensaje_limpio}\n\n'
                    'Aviso generado automáticamente sin contenido sensible ni enlaces activos.'
                ),
            )
            aviso_correo.registrar_intento_envio(exitoso=ok, error_detalle=error)
            _registrar_evento_notificacion(
                actor=actor,
                accion='CORREO_NOTIFICACION_ENVIADO' if ok else 'CORREO_NOTIFICACION_FALLIDO',
                id_entidad_ref=aviso_correo.pk,
                detalle_tecnico=(
                    f'destinatario_id={destinatario.pk}; caso_id={caso.pk if caso else "None"}; '
                    f'intentos={aviso_correo.intentos}; estado={aviso_correo.estado_envio}'
                ),
            )

    return aviso_interno


def reintentar_notificacion_correo(notificacion, actor=None):
    """Reintenta el envío de una notificación de correo fallida o pendiente sin duplicar avisos."""
    if not isinstance(notificacion, Notificacion):
        return False

    if notificacion.canal != Notificacion.CANAL_CORREO:
        return False

    if notificacion.estado_envio == Notificacion.ESTADO_ENVIO_ENVIADO:
        return True

    ok, error = _enviar_correo_simple(
        destinatario_email=getattr(notificacion.destinatario, 'email', ''),
        asunto=f'[PhishGuard Analytics] {notificacion.titulo}',
        cuerpo=(
            f'{notificacion.mensaje}\n\n'
            'Reintento de aviso automático sin contenido sensible ni enlaces activos.'
        ),
    )
    notificacion.registrar_intento_envio(exitoso=ok, error_detalle=error)
    _registrar_evento_notificacion(
        actor=actor,
        accion='CORREO_NOTIFICACION_REINTENTO_OK' if ok else 'CORREO_NOTIFICACION_REINTENTO_ERROR',
        id_entidad_ref=notificacion.pk,
        detalle_tecnico=(
            f'destinatario_id={notificacion.destinatario_id}; intentos={notificacion.intentos}; '
            f'estado={notificacion.estado_envio}'
        ),
    )
    return ok