# ==============================================================================
# 1. IMPORTACIONES DE AUTENTICACIÓN, AUTORIZACIÓN Y MODELOS DE CUENTAS
# ==============================================================================
from functools import wraps

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_POST

from .forms import FormularioAltaTrabajador, LoginForm
from .models import Usuario


# ==============================================================================
# 2. ENRUTAMIENTO INICIAL POR PERFIL Y DECORADOR DE AUTORIZACIÓN (RNF01)
# ==============================================================================
def obtener_ruta_inicial(usuario):
    """Determina la ruta de inicio según el perfil activo del usuario (CU01)."""
    if usuario.tiene_rol_vigente(Usuario.ROL_SUPERADMIN):
        candidatas = ['cuentas:administracion', 'cuentas:inicio']
    elif usuario.tiene_rol_vigente(Usuario.ROL_GERENCIA):
        candidatas = ['casos:indicadores', 'cuentas:inicio']
    elif usuario.tiene_rol_vigente(Usuario.ROL_ANALISTA):
        candidatas = ['casos:bandeja_atencion', 'cuentas:inicio']
    else:
        candidatas = ['casos:reportar_correo', 'cuentas:inicio']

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
    return render(request, 'cuentas/inicio.html')


# ==============================================================================
# 4. VISTAS DE ALTA PREVIA Y ACTIVACIÓN DE TRABAJADORES (KAN-40 / RF02 / HU01)
# ==============================================================================
@requiere_rol(Usuario.ROL_SUPERADMIN)
def administracion_view(request):
    """Permite a Superadmin registrar altas previas de trabajadores y consultar cuentas."""
    if request.method == 'POST':
        form = FormularioAltaTrabajador(request.POST)
        if form.is_valid():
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

            messages.success(
                request,
                f'Cuenta registrada para {nuevo_usuario.nombre} ({nuevo_usuario.email}).',
            )
            return redirect('cuentas:administracion')
    else:
        form = FormularioAltaTrabajador()

    usuarios = Usuario.objects.select_related('area').order_by('nombre')
    return render(
        request,
        'cuentas/administracion.html',
        {
            'form': form,
            'usuarios': usuarios,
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
    objetivo.is_active = nuevo_estado
    objetivo.identidad_verificada = nuevo_estado
    objetivo.save(update_fields=['is_active', 'identidad_verificada'])

    estado_texto = 'activada y verificada' if nuevo_estado else 'desactivada'
    messages.success(request, f'Cuenta de {objetivo.nombre} {estado_texto}.')
    return redirect('cuentas:administracion')