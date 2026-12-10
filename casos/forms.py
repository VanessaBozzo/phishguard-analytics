# ==============================================================================
# 1. IMPORTACIONES DE FORMULARIOS DJANGO Y MODELOS DE CASOS
# ==============================================================================
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import AporteAntecedente, Caso, Resolucion, SolicitudAntecedente


# ==============================================================================
# 2. FORMULARIOS DE REPORTE, ANTECEDENTES Y RESOLUCIÓN DE CASOS
# ==============================================================================
class ReporteCasoForm(forms.ModelForm):
    """Formulario para el registro de un nuevo reporte sospechoso por parte de un colaborador."""

    class Meta:
        model = Caso
        fields = [
            'remitente',
            'asunto',
            'contenido_original',
            'motivo_sospecha',
            'declaracion_exposicion',
        ]
        widgets = {
            'remitente': forms.TextInput(
                attrs={'placeholder': 'Ej. notificaciones@dominio-externo.com'}
            ),
            'asunto': forms.TextInput(
                attrs={'placeholder': 'Asunto del mensaje sospechoso'}
            ),
            'contenido_original': forms.Textarea(
                attrs={
                    'rows': 8,
                    'placeholder': 'Pega aquí el contenido completo o encabezados/cuerpo del mensaje sospechoso.',
                }
            ),
            'motivo_sospecha': forms.Textarea(
                attrs={
                    'rows': 3,
                    'placeholder': 'Describe por qué consideras que el mensaje es sospechoso.',
                }
            ),
            'declaracion_exposicion': forms.Select(),
        }

    def clean_contenido_original(self):
        contenido = self.cleaned_data.get('contenido_original', '')
        if not str(contenido).strip():
            raise ValidationError('Debes pegar el contenido del mensaje sospechoso para registrar el reporte.')
        return contenido


class SolicitudAntecedenteForm(forms.ModelForm):
    """Formulario para solicitar antecedentes adicionales al colaborador en un caso."""

    class Meta:
        model = SolicitudAntecedente
        fields = ['descripcion', 'fecha_vencimiento']
        widgets = {
            'descripcion': forms.Textarea(
                attrs={
                    'rows': 3,
                    'placeholder': 'Indica qué antecedente o aclaración necesita el análisis.',
                }
            ),
            'fecha_vencimiento': forms.DateTimeInput(
                attrs={'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M',
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fecha_vencimiento'].input_formats = ['%Y-%m-%dT%H:%M']

    def clean_fecha_vencimiento(self):
        vencimiento = self.cleaned_data.get('fecha_vencimiento')
        if vencimiento and vencimiento < timezone.now():
            raise ValidationError('La fecha de vencimiento no puede estar en el pasado.')
        return vencimiento


class AporteAntecedenteForm(forms.ModelForm):
    """Formulario para anexar antecedentes enviados por el colaborador."""

    class Meta:
        model = AporteAntecedente
        fields = ['contenido']
        widgets = {
            'contenido': forms.Textarea(
                attrs={
                    'rows': 4,
                    'placeholder': 'Ingresa los antecedentes o detalles solicitados.',
                }
            ),
        }

    def clean_contenido(self):
        contenido = self.cleaned_data.get('contenido', '')
        if not str(contenido).strip():
            raise ValidationError('El aporte no puede quedar vacío.')
        return contenido


class ResolucionCasoForm(forms.ModelForm):
    """Formulario para registrar el dictamen final y cerrar un caso."""

    class Meta:
        model = Resolucion
        fields = ['conclusion', 'fundamento', 'recomendaciones']
        widgets = {
            'conclusion': forms.Select(),
            'fundamento': forms.Textarea(
                attrs={
                    'rows': 4,
                    'placeholder': 'Detalla el fundamento técnico y la evidencia revisada.',
                }
            ),
            'recomendaciones': forms.Textarea(
                attrs={
                    'rows': 3,
                    'placeholder': 'Indica las acciones o recomendaciones derivadas del cierre.',
                }
            ),
        }

    def clean_fundamento(self):
        fundamento = self.cleaned_data.get('fundamento', '')
        if not str(fundamento).strip():
            raise ValidationError('El fundamento es obligatorio para emitir la resolución.')
        return fundamento

    def clean_recomendaciones(self):
        recomendaciones = self.cleaned_data.get('recomendaciones', '')
        if not str(recomendaciones).strip():
            raise ValidationError('Las recomendaciones son obligatorias para emitir la resolución.')
        return recomendaciones