# ==============================================================================
# 1. IMPORTACIONES DE AUTENTICACIÓN, AUTORIZACIÓN Y MODELOS DE CUENTAS
# ==============================================================================
from functools import wraps

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_POST

from .forms import FormularioAltaTrabajador, FormularioSuplencia, LoginForm
from .models import EventoAuditoria, Habilitacion, Usuario


def _registrar_evento_auditoria(actor, accion, tipo_entidad, id_entidad_ref, detalle_tecnico=''):
    """Registra un evento de auditoría sin exponer contraseñas ni contenido sensible."""
    actor_valido = actor if getattr(actor, 'is_authenticated', False) else None
    EventoAuditoria.objects.create(
        actor=actor_valido,
        accion=accion,
        tipo_entidad=tipo_entidad,
        id_entidad_ref=str(id_entidad_ref),
        detalle_tecnico=detalle_tecnico,
    )


def _tiene_suplencia_analista(usuario):
    """Indica si el usuario posee rol vigente de Analista sin tenerlo como rol principal."""
    if not usuario or not getattr(usuario, 'is_authenticated', False):
        return False
    if not usuario.is_active or not getattr(usuario, 'identidad_verificada', False):
        return False
    return (
        getattr(usuario, 'rol_principal', None) != Usuario.ROL_ANALISTA
        and usuario.tiene_rol_vigente(Usuario.ROL_ANALISTA)
    )


# ==============================================================================
# 2. ENRUTAMIENTO INICIAL POR PERFIL, REVOCACIÓN POR VENCIMIENTO Y RBAC (RNF01)
# ==============================================================================
def revocar_habilitaciones_vencidas(referencia_temporal=None):
    """Revoca automáticamente suplencias/habilitaciones cuyo plazo fin ya venció."""
    ahora = referencia_temporal or timezone.now()
    vencidas = Habilitacion.objects.filter(
        fecha_revocacion__isnull=True,
        fin__isnull=False,
        fin__lt=ahora,
    )
    cantidad = vencidas.count()
    if cantidad:
        for hab in vencidas.select_related('usuario', 'rol'):
            hab.fecha_revocacion = ahora
            hab.save(update_fields=['fecha_revocacion'])
            _registrar_evento_auditoria(
                actor=None,
                accion='SUPLENCIA_VENCIDA_REVOCADA',
                tipo_entidad='Habilitacion',
                id_entidad_ref=hab.pk,
                detalle_tecnico=(
                    f'usuario_id={hab.usuario_id}; rol={hab.rol.nombre}; '
                    f'vencimiento={hab.fin.isoformat() if hab.fin else "N/A"}'
                ),
            )
    return cantidad


def obtener_ruta_inicial(usuario):
    """Determina la ruta de inicio según el perfil activo del usuario (CU01)."""
    revocar_habilitaciones_vencidas()
    if usuario.tiene_rol_vigente(Usuario.ROL_SUPERADMIN):
        candidatas = ['cuentas:administracion', 'cuentas:inicio']
    elif usuario.tiene_rol_vigente(Usuario.ROL_GERENCIA):
        candidatas = ['casos:indicadores', 'cuentas:inicio']
    elif usuario.tiene_rol_vigente(Usuario.ROL_ANALISTA):
        candidatas = ['casos:bandeja_casos', 'cuentas:inicio']
    else:
        candidatas = ['casos:crear_reporte', 'cuentas:inicio']

    for nombre_url in candidatas:
        try:
            return reverse(nombre_url)
        except NoReverseMatch:
            continue
    return '/'


def requiere_rol(*roles_permitidos):
    """Decorador de autorización estricta en servidor por rol o suplencia vigente (RNF01)."""
    def decorador(vista_func):
        @wraps(vista_func)
        @login_required
        @cache_control(no_cache=True, must_revalidate=True, no_store=True)
        def _wrapped_view(request, *args, **kwargs):
            revocar_habilitaciones_vencidas()
            usuario = request.user
            if not usuario.is_active or not usuario.identidad_verificada:
                logout(request)
                messages.error(request, 'Tu cuenta no se encuentra habilitada. Contacta a Soporte TI.')
                return redirect('cuentas:login')

            autorizado = any(usuario.tiene_rol_vigente(rol) for rol in roles_permitidos)
            if not autorizado:
                raise PermissionDenied('No tienes permiso para realizar esta acción.')

            return vista_func(request, *args, **kwargs)
        return _wrapped_view
    return decorador


# ==============================================================================
# 3. VISTAS DE AUTENTICACIÓN Y ATERRIZAJE (KAN-39 / RF01) — CONSERVADAS
# ==============================================================================
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def login_view(request):
    """Vista UI01: Inicio de sesión institucional (RF01, HU01-CA1)."""
    revocar_habilitaciones_vencidas()
    if request.user.is_authenticated:
        if request.user.is_active and request.user.identidad_verificada:
            return redirect(obtener_ruta_inicial(request.user))
        logout(request)

    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            password = form.cleaned_data['password']

            usuario_existente = Usuario.objects.filter(email__iexact=email).first()
            if usuario_existente and (not usuario_existente.is_active or not usuario_existente.identidad_verificada):
                messages.error(
                    request,
                    'Credenciales incorrectas o cuenta no habilitada. Inténtalo nuevamente o contacta a Soporte TI.',
                )
            else:
                usuario = authenticate(request, username=email, password=password)
                if usuario is not None and usuario.is_active and usuario.identidad_verificada:
                    login(request, usuario)
                    next_url = request.POST.get('next') or request.GET.get('next')
                    if next_url and next_url.startswith('/') and not next_url.startswith('//'):
                        return redirect(next_url)
                    return redirect(obtener_ruta_inicial(usuario))

                messages.error(
                    request,
                    'Credenciales incorrectas. Inténtalo nuevamente o contacta a Soporte.',
                )
    else:
        form = LoginForm()

    return render(
        request,
        'cuentas/login.html',
        {
            'form': form,
            'next': request.GET.get('next', ''),
        },
    )


@require_POST
def logout_view(request):
    """Cierre de sesión seguro en servidor (RF01, HU01-CA3)."""
    logout(request)
    messages.info(request, 'Has cerrado sesión correctamente.')
    return redirect('cuentas:login')


@login_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def inicio_view(request):
    """Vista de aterrizaje autenticada mientras se integran las vistas UI02-UI08."""
    revocar_habilitaciones_vencidas()
    return render(
        request,
        'cuentas/inicio.html',
        {
            'suplencia_analista': _tiene_suplencia_analista(request.user),
        },
    )


# ==============================================================================
# 4. VISTAS DE ALTA PREVIA, ACTIVACIÓN Y SUPLENCIAS (KAN-40 / KAN-41 / RF02 / RF15)
# ==============================================================================
@requiere_rol(Usuario.ROL_SUPERADMIN)
def administracion_view(request):
    """Permite a Superadmin registrar altas previas, suplencias y consultar cuentas."""
    form = FormularioAltaTrabajador()
    form_suplencia = FormularioSuplencia()

    if request.method == 'POST':
        accion = request.POST.get('accion', 'alta_trabajador')

        if accion == 'registrar_suplencia':
            form_suplencia = FormularioSuplencia(request.POST)
            if form_suplencia.is_valid():
                try:
                    with transaction.atomic():
                        habilitacion = Habilitacion(
                            usuario=form_suplencia.cleaned_data['usuario'],
                            rol=form_suplencia.cleaned_data['rol'],
                            autorizador=request.user,
                            motivo=form_suplencia.cleaned_data['motivo'],
                            referencia_autorizacion=form_suplencia.cleaned_data['referencia_autorizacion'].strip(),
                            inicio=form_suplencia.cleaned_data['inicio'],
                            fin=form_suplencia.cleaned_data['fin'],
                        )
                        habilitacion.save()
                        _registrar_evento_auditoria(
                            actor=request.user,
                            accion='SUPLENCIA_REGISTRADA',
                            tipo_entidad='Habilitacion',
                            id_entidad_ref=habilitacion.pk,
                            detalle_tecnico=(
                                f'usuario_id={habilitacion.usuario_id}; rol={habilitacion.rol.nombre}; '
                                f'ref={habilitacion.referencia_autorizacion or "N/A"}'
                            ),
                        )
                except ValidationError as exc:
                    form_suplencia.add_error(None, '; '.join(exc.messages))
                else:
                    messages.success(
                        request,
                        f'Suplencia registrada para {habilitacion.usuario.nombre} con rol {habilitacion.rol.nombre}.',
                    )
                    return redirect('cuentas:administracion')
        else:
            form = FormularioAltaTrabajador(request.POST)
            if form.is_valid():
                try:
                    with transaction.atomic():
                        password = form.cleaned_data.get('password')
                        nuevo_usuario = Usuario.objects.create_user(
                            email=form.cleaned_data['email'],
                            nombre=form.cleaned_data['nombre'].strip(),
                            password=password if password else None,
                            area=form.cleaned_data['area'],
                            rol_principal=form.cleaned_data['rol_principal'],
                            identidad_verificada=form.cleaned_data['identidad_verificada'],
                            is_active=form.cleaned_data['is_active'],
                        )
                        if not password:
                            nuevo_usuario.set_unusable_password()
                            nuevo_usuario.save(update_fields=['password'])

                        _registrar_evento_auditoria(
                            actor=request.user,
                            accion='CUENTA_CREADA',
                            tipo_entidad='Usuario',
                            id_entidad_ref=nuevo_usuario.pk,
                            detalle_tecnico=(
                                f'rol_principal={nuevo_usuario.rol_principal}; '
                                f'area_id={nuevo_usuario.area_id or "N/A"}; '
                                f'is_active={nuevo_usuario.is_active}; '
                                f'identidad_verificada={nuevo_usuario.identidad_verificada}'
                            ),
                        )
                except ValidationError as exc:
                    form.add_error(None, '; '.join(exc.messages))
                else:
                    messages.success(
                        request,
                        f'Cuenta registrada para {nuevo_usuario.nombre} ({nuevo_usuario.email}).',
                    )
                    return redirect('cuentas:administracion')

    usuarios = Usuario.objects.select_related('area').order_by('nombre')
    habilitaciones = Habilitacion.objects.select_related('usuario', 'rol', 'autorizador').order_by('-inicio')
    return render(
        request,
        'cuentas/administracion.html',
        {
            'form': form,
            'form_suplencia': form_suplencia,
            'usuarios': usuarios,
            'habilitaciones': habilitaciones,
        },
    )


@require_POST
@requiere_rol(Usuario.ROL_SUPERADMIN)
def alternar_activacion_usuario_view(request, usuario_id):
    """Activa/verifica o desactiva una cuenta institucional existente (RF02 / HU11)."""
    objetivo = get_object_or_404(Usuario, pk=usuario_id)
    if objetivo.pk == request.user.pk:
        messages.error(request, 'No puedes desactivar tu propia cuenta de Superadmin.')
        return redirect('cuentas:administracion')

    nuevo_estado = not (objetivo.is_active and objetivo.identidad_verificada)
    with transaction.atomic():
        objetivo.is_active = nuevo_estado
        objetivo.identidad_verificada = nuevo_estado
        objetivo.save(update_fields=['is_active', 'identidad_verificada'])
        _registrar_evento_auditoria(
            actor=request.user,
            accion='CUENTA_ACTIVADA' if nuevo_estado else 'CUENTA_DESACTIVADA',
            tipo_entidad='Usuario',
            id_entidad_ref=objetivo.pk,
            detalle_tecnico=(
                f'is_active={objetivo.is_active}; '
                f'identidad_verificada={objetivo.identidad_verificada}'
            ),
        )

    estado_texto = 'activada y verificada' if nuevo_estado else 'desactivada'
    messages.success(request, f'Cuenta de {objetivo.nombre} {estado_texto}.')
    return redirect('cuentas:administracion')


@require_POST
@requiere_rol(Usuario.ROL_SUPERADMIN)
def revocar_suplencia_view(request, habilitacion_id):
    """Revoca manualmente una suplencia o habilitación vigente antes de su vencimiento (RF15)."""
    habilitacion = get_object_or_404(Habilitacion, pk=habilitacion_id)
    if habilitacion.fecha_revocacion is not None:
        messages.info(request, 'Esta suplencia ya se encontraba revocada.')
        return redirect('cuentas:administracion')

    with transaction.atomic():
        habilitacion.revocar()
        _registrar_evento_auditoria(
            actor=request.user,
            accion='SUPLENCIA_REVOCADA',
            tipo_entidad='Habilitacion',
            id_entidad_ref=habilitacion.pk,
            detalle_tecnico=(
                f'usuario_id={habilitacion.usuario_id}; rol={habilitacion.rol.nombre}'
            ),
        )

    messages.success(
        request,
        f'Suplencia de {habilitacion.usuario.nombre} ({habilitacion.rol.nombre}) revocada.',
    )
    return redirect('cuentas:administracion')