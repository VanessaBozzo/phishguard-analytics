# ==============================================================================
# 1. IMPORTACIONES DE MODELOS, VALIDACIONES Y UTILIDADES TEMPORALES
# ==============================================================================
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone


# ==============================================================================
# 2. MODELO PRINCIPAL DE CASO Y ENTIDADES DE ANÁLISIS, ATENCIÓN Y RESOLUCIÓN
# ==============================================================================
class Caso(models.Model):
    """Registra el reporte sospechoso, su contexto, fechas clave y estado de atención."""

    ESTADO_RECIBIDO = 'Recibido'
    ESTADO_EN_REVISION = 'En revisión'
    ESTADO_CERRADO = 'Cerrado'

    ESTADOS_CHOICES = [
        (ESTADO_RECIBIDO, 'Recibido'),
        (ESTADO_EN_REVISION, 'En revisión'),
        (ESTADO_CERRADO, 'Cerrado'),
    ]

    PRIORIDAD_ALTA = 'Alta'
    PRIORIDAD_MEDIA = 'Media'
    PRIORIDAD_BAJA = 'Baja'

    PRIORIDADES_CHOICES = [
        (PRIORIDAD_ALTA, 'Alta'),
        (PRIORIDAD_MEDIA, 'Media'),
        (PRIORIDAD_BAJA, 'Baja'),
    ]

    EXPOSICION_NINGUNO = 'Ninguno'
    EXPOSICION_CLIC = 'Clic en enlace'
    EXPOSICION_DESCARGA = 'Descarga'
    EXPOSICION_DATOS = 'Entrega de datos'

    EXPOSICION_CHOICES = [
        (EXPOSICION_NINGUNO, 'Ninguno'),
        (EXPOSICION_CLIC, 'Clic en enlace'),
        (EXPOSICION_DESCARGA, 'Descarga'),
        (EXPOSICION_DATOS, 'Entrega de datos'),
    ]

    codigo = models.CharField(max_length=30, unique=True, editable=False)
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='casos_reportados',
    )
    area_reporte = models.ForeignKey(
        'cuentas.Area',
        on_delete=models.PROTECT,
        related_name='casos_reportados',
    )
    caso_anterior = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='revisiones_posteriores',
    )
    contenido_original = models.TextField()
    remitente = models.CharField(max_length=255, blank=True, default='')
    asunto = models.CharField(max_length=255, blank=True, default='')
    motivo_sospecha = models.TextField(blank=True, default='')
    declaracion_exposicion = models.CharField(
        max_length=50,
        choices=EXPOSICION_CHOICES,
        default=EXPOSICION_NINGUNO,
    )
    fecha_recepcion = models.DateTimeField(default=timezone.now)
    estado = models.CharField(
        max_length=30,
        choices=ESTADOS_CHOICES,
        default=ESTADO_RECIBIDO,
    )
    prioridad = models.CharField(
        max_length=20,
        choices=PRIORIDADES_CHOICES,
        default=PRIORIDAD_MEDIA,
    )
    primera_atencion = models.DateTimeField(null=True, blank=True)
    fecha_cierre = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'caso'
        ordering = ['-fecha_recepcion']
        indexes = [
            models.Index(fields=['autor', 'fecha_recepcion'], name='idx_caso_autor_fecha'),
            models.Index(fields=['area_reporte', 'fecha_recepcion'], name='idx_caso_area_fecha'),
            models.Index(fields=['estado', 'fecha_recepcion'], name='idx_caso_estado_fecha'),
            models.Index(fields=['fecha_cierre'], name='idx_caso_fecha_cierre'),
        ]

    def _genera_ciclo_en_cadena(self):
        """Detecta si seguir caso_anterior vuelve a alcanzar este mismo caso."""
        visitados = set()
        actual = self.caso_anterior
        if actual is None and self.caso_anterior_id:
            actual = Caso.objects.filter(pk=self.caso_anterior_id).first()

        if self.pk:
            visitados.add(self.pk)

        saltos = 0
        while actual is not None and saltos < 100:
            if actual.pk in visitados:
                return True
            visitados.add(actual.pk)
            actual = actual.caso_anterior
            saltos += 1
        return False

    def clean(self):
        if self.pk and self.caso_anterior_id and self.caso_anterior_id == self.pk:
            raise ValidationError(
                {'caso_anterior': 'Un caso no puede referenciarse a sí mismo como revisión anterior.'}
            )
        if self._genera_ciclo_en_cadena():
            raise ValidationError(
                {'caso_anterior': 'La cadena de revisiones anteriores no puede formar un ciclo.'}
            )
        if not str(self.contenido_original or '').strip():
            raise ValidationError(
                {'contenido_original': 'Debe indicar el contenido del correo para registrar el reporte.'}
            )
        if self.primera_atencion and self.fecha_recepcion and self.primera_atencion < self.fecha_recepcion:
            raise ValidationError(
                {'primera_atencion': 'La fecha de primera atención no puede ser anterior a la recepción.'}
            )
        if self.fecha_cierre and self.fecha_recepcion and self.fecha_cierre < self.fecha_recepcion:
            raise ValidationError(
                {'fecha_cierre': 'La fecha de cierre no puede ser anterior a la fecha de recepción.'}
            )
        if self.estado == self.ESTADO_CERRADO:
            if not self.pk or not Resolucion.objects.filter(caso_id=self.pk).exists():
                raise ValidationError(
                    {'estado': 'Un caso solo puede marcarse como Cerrado cuando cuenta con una resolución registrada.'}
                )
            if not self.fecha_cierre:
                self.fecha_cierre = timezone.now()

    def _generar_codigo_unico(self):
        # Genera un código correlativo anual verificando unicidad en base de datos
        fecha_base = self.fecha_recepcion or timezone.now()
        anio = timezone.localtime(fecha_base).year
        prefijo = f'PG-{anio}-'

        ultimo_codigo = (
            Caso.objects.filter(codigo__startswith=prefijo)
            .order_by('-id')
            .values_list('codigo', flat=True)
            .first()
        )
        siguiente_num = 1
        if ultimo_codigo:
            try:
                siguiente_num = int(ultimo_codigo.split('-')[-1]) + 1
            except (ValueError, IndexError):
                siguiente_num = Caso.objects.filter(codigo__startswith=prefijo).count() + 1

        candidato = f'{prefijo}{siguiente_num:05d}'
        while Caso.objects.filter(codigo=candidato).exists():
            siguiente_num += 1
            candidato = f'{prefijo}{siguiente_num:05d}'
        return candidato

    def save(self, *args, **kwargs):
        if not self.fecha_recepcion:
            self.fecha_recepcion = timezone.now()
        if not self.area_reporte_id and self.autor_id and getattr(self.autor, 'area_id', None):
            self.area_reporte_id = self.autor.area_id

        with transaction.atomic():
            if not self.codigo:
                self.codigo = self._generar_codigo_unico()
            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.codigo} ({self.estado})'


class EnlaceDetectado(models.Model):
    """Almacena URLs extraídas del reporte como texto inactivo junto a su procedencia."""

    PROCEDENCIA_CUERPO = 'Cuerpo correo'
    PROCEDENCIA_ENCABEZADO = 'Encabezado'
    PROCEDENCIA_APORTE = 'Aporte colaborador'

    PROCEDENCIAS_CHOICES = [
        (PROCEDENCIA_CUERPO, 'Cuerpo correo'),
        (PROCEDENCIA_ENCABEZADO, 'Encabezado'),
        (PROCEDENCIA_APORTE, 'Aporte colaborador'),
    ]

    caso = models.ForeignKey(
        Caso,
        on_delete=models.CASCADE,
        related_name='enlaces_detectados',
    )
    direccion = models.TextField()
    procedencia = models.CharField(
        max_length=50,
        choices=PROCEDENCIAS_CHOICES,
        default=PROCEDENCIA_CUERPO,
    )

    class Meta:
        db_table = 'enlace_detectado'

    def clean(self):
        if not str(self.direccion or '').strip():
            raise ValidationError({'direccion': 'La dirección detectada no puede estar vacía.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Enlace en {self.caso.codigo}: {self.direccion[:40]}'


class AnalisisPreliminar(models.Model):
    """Registra cada intento de análisis automático (IA externa o reglas locales)."""

    ORIGEN_IA = 'IA'
    ORIGEN_REGLAS = 'Reglas'

    ORIGENES_CHOICES = [
        (ORIGEN_IA, 'IA'),
        (ORIGEN_REGLAS, 'Reglas'),
    ]

    ESTADO_COMPLETADO = 'Completado'
    ESTADO_PENDIENTE = 'Pendiente'
    ESTADO_FALLIDO = 'Fallido'

    ESTADOS_CHOICES = [
        (ESTADO_COMPLETADO, 'Completado'),
        (ESTADO_PENDIENTE, 'Pendiente'),
        (ESTADO_FALLIDO, 'Fallido'),
    ]

    caso = models.ForeignKey(
        Caso,
        on_delete=models.CASCADE,
        related_name='analisis_preliminares',
    )
    origen = models.CharField(max_length=20, choices=ORIGENES_CHOICES)
    estado = models.CharField(
        max_length=30,
        choices=ESTADOS_CHOICES,
        default=ESTADO_PENDIENTE,
    )
    inicio = models.DateTimeField(default=timezone.now)
    termino = models.DateTimeField(null=True, blank=True)
    version_modelo_reglas = models.CharField(max_length=80, blank=True, default='')
    ref_datos_analizados = models.TextField(blank=True, default='')
    senales = models.JSONField(default=dict, blank=True)
    explicacion = models.TextField(blank=True, default='')
    incidencia = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'analisis_preliminar'
        ordering = ['-inicio']
        indexes = [
            models.Index(fields=['caso', 'inicio'], name='idx_analisis_caso_inicio'),
        ]

    def clean(self):
        if self.termino and self.inicio and self.termino < self.inicio:
            raise ValidationError(
                {'termino': 'La fecha de término no puede ser anterior a la fecha de inicio.'}
            )

    def save(self, *args, **kwargs):
        if not self.inicio:
            self.inicio = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Análisis {self.origen} ({self.estado}) - {self.caso.codigo}'


class AsignacionCaso(models.Model):
    """Conserva el responsable activo y el historial de transferencias de un caso."""

    caso = models.ForeignKey(
        Caso,
        on_delete=models.CASCADE,
        related_name='asignaciones',
    )
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='casos_asignados',
    )
    autor_cambio = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='asignaciones_realizadas',
    )
    inicio = models.DateTimeField(default=timezone.now)
    fin = models.DateTimeField(null=True, blank=True)
    motivo = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'asignacion_caso'
        ordering = ['-inicio']
        constraints = [
            models.UniqueConstraint(
                fields=['caso'],
                condition=Q(fin__isnull=True),
                name='uq_asignacion_activa_por_caso',
            )
        ]

    def clean(self):
        if self.fin and self.inicio and self.fin < self.inicio:
            raise ValidationError(
                {'fin': 'La fecha de término de la asignación no puede ser anterior al inicio.'}
            )
        if self.fin is None and self.caso_id:
            otra_activa = AsignacionCaso.objects.filter(
                caso_id=self.caso_id,
                fin__isnull=True,
            ).exclude(pk=self.pk)
            if otra_activa.exists():
                raise ValidationError(
                    'El caso ya cuenta con una asignación activa en curso.'
                )

    def save(self, *args, **kwargs):
        if not self.inicio:
            self.inicio = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        estado = 'Activa' if self.fin is None else 'Finalizada'
        return f'{self.caso.codigo} -> {self.responsable} ({estado})'


class SolicitudAntecedente(models.Model):
    """Registra solicitudes de información adicional al colaborador con plazo de vencimiento."""

    ESTADO_PENDIENTE = 'Pendiente'
    ESTADO_RESPONDIDA = 'Respondida'
    ESTADO_VENCIDA = 'Vencida'

    ESTADOS_CHOICES = [
        (ESTADO_PENDIENTE, 'Pendiente'),
        (ESTADO_RESPONDIDA, 'Respondida'),
        (ESTADO_VENCIDA, 'Vencida'),
    ]

    caso = models.ForeignKey(
        Caso,
        on_delete=models.CASCADE,
        related_name='solicitudes_antecedentes',
    )
    solicitante = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='solicitudes_emitidas',
    )
    descripcion = models.TextField()
    fecha_solicitud = models.DateTimeField(default=timezone.now)
    fecha_vencimiento = models.DateTimeField()
    estado = models.CharField(
        max_length=30,
        choices=ESTADOS_CHOICES,
        default=ESTADO_PENDIENTE,
    )

    class Meta:
        db_table = 'solicitud_antecedente'
        ordering = ['-fecha_solicitud']

    def clean(self):
        if not str(self.descripcion or '').strip():
            raise ValidationError({'descripcion': 'Debe describir el antecedente solicitado.'})
        if self.fecha_vencimiento and self.fecha_solicitud and self.fecha_vencimiento < self.fecha_solicitud:
            raise ValidationError(
                {'fecha_vencimiento': 'La fecha de vencimiento no puede ser anterior a la solicitud.'}
            )

    def save(self, *args, **kwargs):
        if not self.fecha_solicitud:
            self.fecha_solicitud = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Solicitud en {self.caso.codigo} ({self.estado})'


class AporteAntecedente(models.Model):
    """Anexa antecedentes enviados por el colaborador sin modificar el reporte original."""

    caso = models.ForeignKey(
        Caso,
        on_delete=models.CASCADE,
        related_name='aportes_antecedentes',
    )
    solicitud = models.ForeignKey(
        SolicitudAntecedente,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='aportes_recibidos',
    )
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='aportes_enviados',
    )
    contenido = models.TextField()
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'aporte_antecedente'
        ordering = ['fecha']

    def clean(self):
        if not str(self.contenido or '').strip():
            raise ValidationError({'contenido': 'El aporte no puede estar vacío.'})
        if self.solicitud_id and self.caso_id and self.solicitud.caso_id != self.caso_id:
            raise ValidationError(
                {'solicitud': 'La solicitud indicada no pertenece al mismo caso.'}
            )

    def save(self, *args, **kwargs):
        if not self.fecha:
            self.fecha = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Aporte en {self.caso.codigo} ({self.fecha:%Y-%m-%d %H:%M})'


class Resolucion(models.Model):
    """Consolida el dictamen humano final y definitivo de un caso cerrado."""

    CONCLUSION_AMENAZA = 'Amenaza confirmada'
    CONCLUSION_DESCARTADO = 'Descartado tras revisión'
    CONCLUSION_INSUFICIENTE = 'Información insuficiente'

    CONCLUSIONES_CHOICES = [
        (CONCLUSION_AMENAZA, 'Amenaza confirmada'),
        (CONCLUSION_DESCARTADO, 'Descartado tras revisión'),
        (CONCLUSION_INSUFICIENTE, 'Información insuficiente'),
    ]

    caso = models.OneToOneField(
        Caso,
        on_delete=models.PROTECT,
        related_name='resolucion',
    )
    analista = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='resoluciones_emitidas',
    )
    conclusion = models.CharField(
        max_length=40,
        choices=CONCLUSIONES_CHOICES,
    )
    fundamento = models.TextField()
    recomendaciones = models.TextField()
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'resolucion'

    def clean(self):
        if not str(self.fundamento or '').strip() or not str(self.recomendaciones or '').strip():
            raise ValidationError(
                'El fundamento y las recomendaciones son obligatorios para cerrar el caso.'
            )
        if self.fecha and self.caso_id and self.caso.fecha_recepcion and self.fecha < self.caso.fecha_recepcion:
            raise ValidationError(
                {'fecha': 'La fecha de resolución no puede ser anterior a la recepción del caso.'}
            )

    def save(self, *args, **kwargs):
        if not self.fecha:
            self.fecha = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Resolución {self.caso.codigo}: {self.conclusion}'