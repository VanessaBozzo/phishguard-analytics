# ==============================================================================
# 1. IMPORTACIONES DE FORMULARIOS, AUTENTICACIÓN Y MODELOS DE CUENTAS
# ==============================================================================
from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Area, Rol, Usuario


# ==============================================================================
# 2. FORMULARIO DE INICIO DE SESIÓN INSTITUCIONAL (UI01 / RF01)
# ==============================================================================
class LoginForm(forms.Form):
    """Valida credenciales institucionales y detecta cuentas pendientes de activación."""

    email = forms.EmailField(
        label='Correo institucional',
        widget=forms.EmailInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'nombre.apellido@solucioneslogisticas.cl',
                'autocomplete': 'email',
            }
        ),
    )
    password = forms.CharField(
        label='Contraseña',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Ingresa tu contraseña',
                'autocomplete': 'current-password',
            }
        ),
    )

    def clean(self):
        # Normaliza el correo electrónico en minúsculas y elimina espacios laterales
        cleaned_data = super().clean()
        email = cleaned_data.get('email', '').strip().lower()
        password = cleaned_data.get('password', '')
        cleaned_data['email'] = email

        if email and password:
            # Verifica credenciales contra el backend de autenticación de Django
            user = authenticate(username=email, password=password)
            if user is None:
                # Comprueba si el usuario existe y su clave coincide, pero falta activación/verificación
                usuario_por_email = Usuario.objects.filter(email__iexact=email).first()
                if usuario_por_email and usuario_por_email.check_password(password):
                    if not usuario_por_email.is_active or not usuario_por_email.identidad_verificada:
                        raise forms.ValidationError(
                            'Tu cuenta está pendiente de activación o verificación por Soporte TI.'
                        )
                # Rechaza el acceso sin revelar si el correo existe cuando la contraseña no coincide
                raise forms.ValidationError(
                    'Credenciales incorrectas. Verifica tu correo y contraseña.'
                )
        return cleaned_data


# ==============================================================================
# 3. FORMULARIO DE ALTA PREVIA Y REGISTRO DE TRABAJADORES (RF02 / HU11)
# ==============================================================================
class FormularioAltaTrabajador(forms.Form):
    """Permite a Superadmin registrar cuentas previas, asignar área, perfil y estado inicial."""

    nombre = forms.CharField(
        label='Nombre completo',
        max_length=150,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Nombre y apellido del trabajador',
            }
        ),
    )
    email = forms.EmailField(
        label='Correo institucional',
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'trabajador@solucioneslogisticas.cl',
            }
        ),
    )
    # El queryset se refresca dinámicamente en __init__ para evitar datos obsoletos tras importación
    area = forms.ModelChoiceField(
        label='Área organizacional',
        queryset=Area.objects.none(),
        required=False,
        empty_label='Sin área asignada',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    rol_principal = forms.ChoiceField(
        label='Perfil base',
        choices=Usuario.ROLES_CHOICES,
        initial=Usuario.ROL_COLABORADOR,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    # Si se deja vacío, la vista asignará una contraseña no utilizable hasta su activación
    password = forms.CharField(
        label='Contraseña inicial (opcional)',
        required=False,
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Déjala vacía si se activará luego sin clave inicial',
            }
        ),
    )
    identidad_verificada = forms.BooleanField(
        label='Identidad verificada',
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    is_active = forms.BooleanField(
        label='Cuenta activa',
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['area'].queryset = Area.objects.filter(activa=True).order_by('nombre')

    def clean_email(self):
        # Evita duplicidad de correos institucionales sin distinguir mayúsculas/minúsculas
        email = self.cleaned_data['email'].strip().lower()
        if Usuario.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('Ya existe una cuenta registrada con este correo institucional.')
        return email

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            usuario_temporal = Usuario(
                email=self.cleaned_data.get('email', ''),
                username=self.cleaned_data.get('email', ''),
                nombre=self.cleaned_data.get('nombre', ''),
            )
            try:
                validate_password(password, user=usuario_temporal)
            except ValidationError as exc:
                raise forms.ValidationError(list(exc.messages))
        return password


# ==============================================================================
# 4. FORMULARIO DE HABILITACIONES Y SUPLENCIAS TEMPORALES (RF15 / HU11)
# ==============================================================================
class FormularioSuplencia(forms.Form):
    """Permite a Superadmin asignar un rol temporal con motivo, respaldo y ventana de vigencia."""

    # Los querysets se refrescan dinámicamente en __init__
    usuario = forms.ModelChoiceField(
        label='Usuario suplente',
        queryset=Usuario.objects.none(),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    rol = forms.ModelChoiceField(
        label='Rol temporal a habilitar',
        queryset=Rol.objects.none(),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    motivo = forms.CharField(
        label='Motivo administrativo',
        widget=forms.Textarea(
            attrs={
                'class': 'form-control',
                'rows': 2,
                'placeholder': 'Ej.: Licencia médica o cobertura temporal de turno',
            }
        ),
    )
    referencia_autorizacion = forms.CharField(
        label='Referencia de autorización',
        max_length=150,
        required=False,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Ej.: Ticket / Solicitud / Acta',
            }
        ),
    )
    inicio = forms.DateTimeField(
        label='Inicio de vigencia',
        initial=timezone.now,
        widget=forms.DateTimeInput(
            attrs={
                'class': 'form-control',
                'type': 'datetime-local',
            }
        ),
    )
    fin = forms.DateTimeField(
        label='Fin de vigencia (opcional)',
        required=False,
        widget=forms.DateTimeInput(
            attrs={
                'class': 'form-control',
                'type': 'datetime-local',
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['usuario'].queryset = Usuario.objects.filter(
            is_active=True,
            identidad_verificada=True,
        ).order_by('nombre')
        self.fields['rol'].queryset = Rol.objects.all().order_by('nombre')

    def clean_motivo(self):
        motivo = (self.cleaned_data.get('motivo') or '').strip()
        if not motivo:
            raise forms.ValidationError('Debes indicar un motivo administrativo válido.')
        return motivo

    def clean(self):
        # Valida que la fecha de término sea estrictamente posterior a la fecha de inicio
        cleaned_data = super().clean()
        inicio = cleaned_data.get('inicio')
        fin = cleaned_data.get('fin')
        if inicio and fin and fin <= inicio:
            raise forms.ValidationError('La fecha de término debe ser posterior a la fecha de inicio.')
        return cleaned_data