# ==============================================================================
# 1. IMPORTACIONES DE MODELOS, VALIDACIONES Y UTILIDADES TEMPORALES
# ==============================================================================
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


# ==============================================================================
# 2. MODELO DE NOTIFICACIONES PERSISTENTES Y CONTROL DE ENVÍO POR CORREO (RF12)
# ==============================================================================
class Notificacion(models.Model):
    """Registra avisos internos persistentes y el estado de envío/reintento por correo."""

    CANAL_INTERNO = 'Interno'
    CANAL_CORREO = 'Correo'

    CANALES_CHOICES = [
        (CANAL_INTERNO, 'Interno'),
        (CANAL_CORREO, 'Correo'),
    ]

    ESTADO_ENVIO_PENDIENTE = 'Pendiente'
    ESTADO_ENVIO_ENVIADO = 'Enviado'
    ESTADO_ENVIO_ERROR = 'Error'

    ESTADOS_ENVIO_CHOICES = [
        (ESTADO_ENVIO_PENDIENTE, 'Pendiente'),
        (ESTADO_ENVIO_ENVIADO, 'Enviado'),
        (ESTADO_ENVIO_ERROR, 'Error'),
    ]

    destinatario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notificaciones',
        verbose_name='Destinatario',
    )
    caso = models.ForeignKey(
        'casos.Caso',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notificaciones',
        verbose_name='Caso asociado',
    )
    canal = models.CharField(
        max_length=20,
        choices=CANALES_CHOICES,
        default=CANAL_INTERNO,
        verbose_name='Canal',
    )
    titulo = models.CharField(max_length=160, verbose_name='Título')
    mensaje = models.TextField(verbose_name='Mensaje')
    url_destino = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Ruta de destino',
    )
    leida = models.BooleanField(default=False, verbose_name='Leída')
    fecha_creacion = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        verbose_name='Fecha de creación',
    )
    fecha_lectura = models.DateTimeField(null=True, blank=True, verbose_name='Fecha de lectura')
    estado_envio = models.CharField(
        max_length=20,
        choices=ESTADOS_ENVIO_CHOICES,
        default=ESTADO_ENVIO_PENDIENTE,
        verbose_name='Estado de envío',
    )
    intentos = models.PositiveIntegerField(default=0, verbose_name='Intentos de envío')
    ultimo_intento = models.DateTimeField(null=True, blank=True, verbose_name='Último intento')
    ultimo_error = models.TextField(blank=True, default='', verbose_name='Último error')

    class Meta:
        db_table = 'notificacion'
        verbose_name = 'Notificación'
        verbose_name_plural = 'Notificaciones'
        ordering = ['-fecha_creacion', '-id']
        indexes = [
            models.Index(
                fields=['destinatario', 'leida', 'fecha_creacion'],
                name='idx_notif_dest_leida_fecha',
            ),
            models.Index(
                fields=['canal', 'estado_envio'],
                name='idx_notif_canal_estado',
            ),
        ]

    def marcar_leida(self, fecha=None):
        """Marca la notificación interna como leída y registra su fecha."""
        if not self.leida:
            self.leida = True
            self.fecha_lectura = fecha or timezone.now()
            self.save(update_fields=['leida', 'fecha_lectura'])

    def registrar_intento_envio(self, exitoso, error_detalle='', fecha=None):
        """Actualiza contador de reintentos, marca temporal y estado del envío."""
        instante = fecha or timezone.now()
        self.intentos = (self.intentos or 0) + 1
        self.ultimo_intento = instante
        if exitoso:
            self.estado_envio = self.ESTADO_ENVIO_ENVIADO
            self.ultimo_error = ''
        else:
            self.estado_envio = self.ESTADO_ENVIO_ERROR
            self.ultimo_error = str(error_detalle or 'Error no especificado')[:500]
        self.save(
            update_fields=[
                'intentos',
                'ultimo_intento',
                'estado_envio',
                'ultimo_error',
            ]
        )

    def clean(self):
        if not str(self.titulo or '').strip():
            raise ValidationError({'titulo': 'El título de la notificación es obligatorio.'})
        if not str(self.mensaje or '').strip():
            raise ValidationError({'mensaje': 'El mensaje de la notificación es obligatorio.'})
        if self.fecha_lectura and self.fecha_creacion and self.fecha_lectura < self.fecha_creacion:
            raise ValidationError(
                {'fecha_lectura': 'La fecha de lectura no puede ser anterior a la creación.'}
            )

    def save(self, *args, **kwargs):
        if not self.fecha_creacion:
            self.fecha_creacion = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'[{self.canal}/{self.estado_envio}] {self.titulo} -> {self.destinatario_id}'