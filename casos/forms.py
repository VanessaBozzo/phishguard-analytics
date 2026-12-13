# ==============================================================================
# 1. IMPORTACIONES DE FORMULARIOS DE CASOS Y MODELOS ASOCIADOS
# ==============================================================================
from datetime import datetime, time, timedelta

from django import forms
from django.utils import timezone

from .models import Caso, SolicitudAntecedente


def _sumar_dias_habiles(fecha_base, dias_habiles=5):
    """Suma días hábiles (lunes a viernes) conservando la hora local de referencia."""
    local_dt = timezone.localtime(fecha_base)
    restantes = dias_habiles
    actual = local_dt
    while restantes > 0:
        actual = actual + timedelta(days=1)
        if actual.weekday() < 5:
            restantes -= 1
    return timezone.make_aware(
        datetime.combine(actual.date(), time(local_dt.hour, local_dt.minute)),
        local_dt.tzinfo,
    )


# ==============================================================================
# 2. FORMULARIO DE REPORTE DE CORREO SOSPECHOSO POR COPIADO Y PEGADO (RF03/RF04)
# ==============================================================================
class ReporteCasoForm(forms.ModelForm):
    """Captura el texto pegado sospechoso y el contexto sin permitir adjuntos peligrosos."""

    class Meta:
        model = Caso
        fields = [
            'contenido_original',
            'remitente',
            'asunto',
            'motivo_sospecha',
            'declaracion_exposicion',
        ]
        widgets = {
            'contenido_original': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 8,
                    'placeholder': 'Pega aquí el texto o encabezados del correo sospechoso...',
                }
            ),
            'remitente': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Ej.: remitente@dominio-externo.cl o desconocido',
                }
            ),
            'asunto': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Asunto del correo recibido',
                }
            ),
            'motivo_sospecha': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'placeholder': 'Indica por qué te parece sospechoso el mensaje...',
                }
            ),
            'declaracion_exposicion': forms.Select(
                attrs={'class': 'form-select'},
            ),
        }
        labels = {
            'contenido_original': 'Contenido del correo *',
            'remitente': 'Remitente / Dirección de correo (opcional)',
            'asunto': 'Asunto (opcional)',
            'motivo_sospecha': 'Motivo de sospecha (opcional)',
            'declaracion_exposicion': 'Declaración de exposición',
        }

    def clean_contenido_original(self):
        contenido = (self.cleaned_data.get('contenido_original') or '').strip()
        if not contenido:
            raise forms.ValidationError(
                'Debe ingresar o pegar el contenido del correo para registrar el reporte.'
            )
        if len(contenido) > 100000:
            raise forms.ValidationError(
                'El contenido del correo excede el tamaño máximo permitido (100.000 caracteres).'
            )
        return contenido

    def clean_remitente(self):
        return (self.cleaned_data.get('remitente') or '').strip()

    def clean_asunto(self):
        return (self.cleaned_data.get('asunto') or '').strip()

    def clean_motivo_sospecha(self):
        return (self.cleaned_data.get('motivo_sospecha') or '').strip()


# ==============================================================================
# 3. FORMULARIO DE SOLICITUD DE ANTECEDENTES AL COLABORADOR (RF08 / HU06)
# ==============================================================================
class SolicitudAntecedenteForm(forms.ModelForm):
    """Permite solicitar antecedentes adicionales al colaborador con vencimiento válido."""

    class Meta:
        model = SolicitudAntecedente
        fields = ['descripcion', 'fecha_vencimiento']
        widgets = {
            'descripcion': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'placeholder': 'Detalla qué información o antecedente necesitas del colaborador...',
                }
            ),
            'fecha_vencimiento': forms.DateTimeInput(
                attrs={
                    'class': 'form-control',
                    'type': 'datetime-local',
                },
                format='%Y-%m-%dT%H:%M',
            ),
        }
        labels = {
            'descripcion': 'Antecedente solicitado *',
            'fecha_vencimiento': 'Fecha de vencimiento (referencia: 5 días hábiles) *',
        }
        help_texts = {
            'fecha_vencimiento': 'Plazo de referencia: 5 días hábiles desde la emisión de la solicitud.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound and not self.instance.pk:
            vencimiento_sugerido = _sumar_dias_habiles(timezone.now(), dias_habiles=5)
            self.fields['fecha_vencimiento'].initial = timezone.localtime(vencimiento_sugerido).strftime(
                '%Y-%m-%dT%H:%M'
            )

    def clean_descripcion(self):
        descripcion = (self.cleaned_data.get('descripcion') or '').strip()
        if not descripcion:
            raise forms.ValidationError('Debes describir el antecedente solicitado.')
        return descripcion

    def clean_fecha_vencimiento(self):
        vencimiento = self.cleaned_data.get('fecha_vencimiento')
        if vencimiento is None:
            raise forms.ValidationError('Debes indicar una fecha y hora de vencimiento.')
        if timezone.is_naive(vencimiento):
            vencimiento = timezone.make_aware(vencimiento, timezone.get_current_timezone())
        if vencimiento <= timezone.now():
            raise forms.ValidationError(
                'La fecha de vencimiento debe ser posterior al momento actual.'
            )
        return vencimiento