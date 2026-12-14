"""Modelos de conservación, respaldos cifrados y estadísticas anónimas (Fase 3 / RF16–RF18)."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class ExcepcionConservacion(models.Model):
    """Autoriza conservar íntegro un caso cerrado más allá del plazo ordinario de 24 meses."""

    caso = models.ForeignKey(
        'casos.Caso',
        on_delete=models.PROTECT,
        related_name='excepciones_conservacion',
        verbose_name='Caso protegido',
    )
    autorizador = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='excepciones_conservacion_autorizadas',
        verbose_name='Autorizador',
    )
    motivo = models.TextField(verbose_name='Motivo de excepción')
    inicio = models.DateTimeField(default=timezone.now, verbose_name='Inicio de vigencia')
    fecha_revision = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Fecha de revisión programada',
    )
    fin = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Fin de vigencia',
    )

    class Meta:
        db_table = 'excepcion_conservacion'
        verbose_name = 'Excepción de conservación'
        verbose_name_plural = 'Excepciones de conservación'
        ordering = ['-inicio']

    def esta_vigente(self, referencia_temporal=None) -> bool:
        """Indica si la excepción está activa en la fecha de referencia."""
        ahora = referencia_temporal or timezone.now()
        if self.inicio and self.inicio > ahora:
            return False
        if self.fin is not None and self.fin <= ahora:
            return False
        return True

    def clean(self):
        if not str(self.motivo or '').strip():
            raise ValidationError({'motivo': 'El motivo de la excepción es obligatorio.'})
        if self.fin and self.inicio and self.fin <= self.inicio:
            raise ValidationError(
                {'fin': 'La fecha de término debe ser posterior a la fecha de inicio.'}
            )

    def save(self, *args, **kwargs):
        if not self.inicio:
            self.inicio = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        estado = 'Vigente' if self.esta_vigente() else 'Finalizada'
        return f'Excepción {self.caso.codigo} ({estado})'


class OperacionRespaldo(models.Model):
    """Registra ejecuciones de respaldo cifrado y restauración verificada (RF18 / RNF08)."""

    TIPO_RESPALDO = 'Respaldo'
    TIPO_RESTAURACION = 'Restauracion'

    TIPOS_CHOICES = [
        (TIPO_RESPALDO, 'Respaldo'),
        (TIPO_RESTAURACION, 'Restauración'),
    ]

    RESULTADO_EXITOSO = 'Exitoso'
    RESULTADO_CON_ADVERTENCIAS = 'Con advertencias'
    RESULTADO_FALLIDO = 'Fallido'

    RESULTADOS_CHOICES = [
        (RESULTADO_EXITOSO, 'Exitoso'),
        (RESULTADO_CON_ADVERTENCIAS, 'Con advertencias'),
        (RESULTADO_FALLIDO, 'Fallido'),
    ]

    ejecutor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='operaciones_respaldo',
        verbose_name='Ejecutor',
    )
    tipo = models.CharField(max_length=20, choices=TIPOS_CHOICES, verbose_name='Tipo de operación')
    inicio = models.DateTimeField(default=timezone.now, verbose_name='Inicio')
    termino = models.DateTimeField(null=True, blank=True, verbose_name='Término')
    resultado = models.CharField(
        max_length=30,
        choices=RESULTADOS_CHOICES,
        default=RESULTADO_EXITOSO,
        verbose_name='Resultado',
    )
    referencia_copia = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Referencia de copia',
    )
    incidencia = models.TextField(blank=True, default='', verbose_name='Incidencia')

    class Meta:
        db_table = 'operacion_respaldo'
        verbose_name = 'Operación de respaldo'
        verbose_name_plural = 'Operaciones de respaldo'
        ordering = ['-inicio', '-id']

    def clean(self):
        if self.termino and self.inicio and self.termino < self.inicio:
            raise ValidationError(
                {'termino': 'La fecha de término no puede ser anterior al inicio.'}
            )

    def save(self, *args, **kwargs):
        if not self.inicio:
            self.inicio = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'[{self.tipo}] {self.resultado} ({self.inicio:%Y-%m-%d %H:%M})'


class EstadisticaAnonima(models.Model):
    """Almacena métricas históricas disociadas (retención 5 años) sin FKs a Usuario ni Caso."""

    periodo = models.CharField(max_length=20, db_index=True, verbose_name='Período')
    categoria_indicador = models.CharField(
        max_length=80,
        db_index=True,
        verbose_name='Categoría de indicador',
    )
    dimensiones = models.JSONField(default=dict, blank=True, verbose_name='Dimensiones agregadas')
    valores_agregados = models.JSONField(default=dict, blank=True, verbose_name='Valores agregados')
    fecha_generacion = models.DateTimeField(default=timezone.now, verbose_name='Fecha de generación')

    class Meta:
        db_table = 'estadistica_anonima'
        verbose_name = 'Estadística anónima'
        verbose_name_plural = 'Estadísticas anónimas'
        ordering = ['-periodo', '-id']

    def __str__(self):
        return f'{self.periodo} - {self.categoria_indicador}'
