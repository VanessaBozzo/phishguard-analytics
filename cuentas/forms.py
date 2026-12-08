from django import forms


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