# ==============================================================================
# 1. IMPORTACIONES DEL MÓDULO DE FORMULARIOS DE CUENTAS
# ==============================================================================
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import Area, Usuario


# ==============================================================================
# 2. FORMULARIO DE INICIO DE SESIÓN (KAN-39 / RF01) — CONSERVADO INTACTO
# ==============================================================================
class LoginForm(forms.Form):
    email = forms.EmailField(
        label='Correo institucional',
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'usuario@solucioneslogisticas.cl',
                'autocomplete': 'email',
                'autofocus': True,
            }
        ),
        error_messages={
            'required': 'Ingresa tu correo institucional.',
            'invalid': 'Ingresa un correo electrónico válido.',
        },
    )
    password = forms.CharField(
        label='Contraseña',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'class': 'form-control',
                'placeholder': '••••••••••••',
                'autocomplete': 'current-password',
            }
        ),
        error_messages={
            'required': 'Ingresa tu contraseña.',
        },
    )

    def clean_email(self):
        return self.cleaned_data['email'].strip().lower()


# ==============================================================================
# 3. FORMULARIO ADMINISTRATIVO PARA ALTA PREVIA Y ACTIVACIÓN (KAN-40 / RF02)
# ==============================================================================
class FormularioAltaTrabajador(forms.Form):
    """Permite a Superadmin registrar o habilitar previamente una cuenta individual."""

    nombre = forms.CharField(
        max_length=150,
        label='Nombre completo',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Ej. Camila Soto Rojas',
            }
        ),
    )
    email = forms.EmailField(
        max_length=254,
        label='Correo institucional',
        widget=forms.EmailInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'usuario@solucioneslogisticas.cl',
            }
        ),
    )
    area = forms.ModelChoiceField(
        queryset=Area.objects.filter(activa=True),
        required=False,
        label='Área organizacional',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    rol_principal = forms.ChoiceField(
        choices=Usuario.ROLES_CHOICES,
        initial=Usuario.ROL_COLABORADOR,
        label='Perfil base',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    identidad_verificada = forms.BooleanField(
        required=False,
        initial=True,
        label='Identidad institucional verificada',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        label='Cuenta activa para incorporación',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    password = forms.CharField(
        required=False,
        label='Contraseña inicial',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Dejar en blanco para generar clave no usable hasta definirla',
            }
        ),
    )
    password_confirmacion = forms.CharField(
        required=False,
        label='Confirmar contraseña inicial',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Repite la contraseña inicial',
            }
        ),
    )

    # ==========================================================================
    # 4. VALIDACIONES EN SERVIDOR DEL CORREO Y CONTRASEÑA INICIAL
    # ==========================================================================
    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if Usuario.objects.filter(email__iexact=email).exists():
            raise ValidationError('Ya existe una cuenta registrada con este correo institucional.')
        return email

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        password_confirmacion = cleaned_data.get('password_confirmacion')

        if password or password_confirmacion:
            if password != password_confirmacion:
                self.add_error('password_confirmacion', 'Las contraseñas no coinciden.')
            elif password:
                try:
                    validate_password(password)
                except ValidationError as exc:
                    self.add_error('password', exc)

        return cleaned_data