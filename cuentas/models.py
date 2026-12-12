from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Area(models.Model):
    nombre = models.CharField(max_length=100, unique=True, verbose_name='Nombre del área')
    activa = models.BooleanField(default=True, verbose_name='Área activa')

    class Meta:
        db_table = 'area'
        verbose_name = 'Área'
        verbose_name_plural = 'Áreas'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class UsuarioManager(BaseUserManager):
    def create_user(self, email, nombre, password=None, **extra_fields):
        if not email:
            raise ValueError('El correo institucional es obligatorio.')
        email = self.normalize_email(email)
        extra_fields.setdefault('username', email)
        user = self.model(email=email, nombre=nombre, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, nombre='Superadmin TI', password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('identidad_verificada', True)
        extra_fields.setdefault('rol_principal', Usuario.ROL_SUPERADMIN)
        return self.create_user(email=email, nombre=nombre, password=password, **extra_fields)


class Usuario(AbstractUser):
    ROL_COLABORADOR = 'Colaborador'
    ROL_ANALISTA = 'Analista'
    ROL_GERENCIA = 'Gerencia'
    ROL_SUPERADMIN = 'Superadmin'

    ROLES_CHOICES = [
        (ROL_COLABORADOR, 'Colaborador'),
        (ROL_ANALISTA, 'Analista'),
        (ROL_GERENCIA, 'Gerencia'),
        (ROL_SUPERADMIN, 'Superadmin'),
    ]

    username = models.CharField(max_length=150, unique=True, blank=True)
    email = models.EmailField(max_length=254, unique=True, verbose_name='Correo institucional')
    nombre = models.CharField(max_length=150, verbose_name='Nombre completo')
    area = models.ForeignKey(
        Area,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='usuarios',
        verbose_name='Área organizacional',
    )
    rol_principal = models.CharField(
        max_length=20,
        choices=ROLES_CHOICES,
        default=ROL_COLABORADOR,
        verbose_name='Perfil base',
    )
    identidad_verificada = models.BooleanField(
        default=False,
        verbose_name='Identidad verificada',
    )

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['nombre']

    objects = UsuarioManager()

    class Meta:
        db_table = 'usuario'
        verbose_name = 'Usuario'
        verbose_name_plural = 'Usuarios'
        ordering = ['nombre']

    def save(self, *args, **kwargs):
        if not self.username:
            self.username = self.email
        super().save(*args, **kwargs)

    def roles_vigentes(self):
        if not self.is_active or not self.identidad_verificada:
            return set()
        ahora = timezone.now()
        roles = {self.rol_principal}
        habilitaciones_activas = self.habilitaciones.filter(
            fecha_revocacion__isnull=True,
            inicio__lte=ahora,
        ).filter(
            models.Q(fin__isnull=True) | models.Q(fin__gte=ahora)
        ).select_related('rol')
        for hab in habilitaciones_activas:
            roles.add(hab.rol.nombre)
        return roles

    def tiene_rol_vigente(self, nombre_rol):
        return nombre_rol in self.roles_vigentes()

    def tiene_permiso(self, codigo_permiso):
        roles = self.roles_vigentes()
        if not roles:
            return False
        return RolPermiso.objects.filter(
            rol__nombre__in=roles,
            permiso__codigo=codigo_permiso,
        ).exists()

    def __str__(self):
        return f'{self.nombre} ({self.email})'


class Rol(models.Model):
    nombre = models.CharField(max_length=50, unique=True, verbose_name='Nombre del rol')
    descripcion = models.TextField(blank=True, default='', verbose_name='Descripción')

    class Meta:
        db_table = 'rol'
        verbose_name = 'Rol'
        verbose_name_plural = 'Roles'
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Permiso(models.Model):
    codigo = models.CharField(max_length=80, unique=True, verbose_name='Código de permiso')
    descripcion = models.TextField(blank=True, default='', verbose_name='Descripción')

    class Meta:
        db_table = 'permiso'
        verbose_name = 'Permiso'
        verbose_name_plural = 'Permisos'
        ordering = ['codigo']

    def __str__(self):
        return self.codigo


class RolPermiso(models.Model):
    rol = models.ForeignKey(
        Rol,
        on_delete=models.CASCADE,
        related_name='rol_permisos',
    )
    permiso = models.ForeignKey(
        Permiso,
        on_delete=models.CASCADE,
        related_name='permiso_roles',
    )

    class Meta:
        db_table = 'rol_permiso'
        verbose_name = 'Permiso por rol'
        verbose_name_plural = 'Permisos por rol'
        constraints = [
            models.UniqueConstraint(
                fields=['rol', 'permiso'],
                name='uq_rol_permiso_unico',
            )
        ]

    def __str__(self):
        return f'{self.rol.nombre} -> {self.permiso.codigo}'


class Habilitacion(models.Model):
    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.PROTECT,
        related_name='habilitaciones',
        verbose_name='Usuario habilitado / suplente',
    )
    rol = models.ForeignKey(
        Rol,
        on_delete=models.PROTECT,
        related_name='habilitaciones',
        verbose_name='Rol habilitado',
    )
    autorizador = models.ForeignKey(
        Usuario,
        on_delete=models.PROTECT,
        related_name='habilitaciones_autorizadas',
        verbose_name='Administrador autorizador',
    )
    motivo = models.TextField(verbose_name='Motivo administrativo')
    referencia_autorizacion = models.CharField(
        max_length=150,
        blank=True,
        default='',
        verbose_name='Referencia de autorización',
    )
    inicio = models.DateTimeField(default=timezone.now, verbose_name='Inicio de vigencia')
    fin = models.DateTimeField(null=True, blank=True, verbose_name='Fin de vigencia (opcional)')
    fecha_revocacion = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Fecha de revocación',
    )

    class Meta:
        db_table = 'habilitacion'
        verbose_name = 'Habilitación / Suplencia'
        verbose_name_plural = 'Habilitaciones y Suplencias'
        ordering = ['-inicio']

    def clean(self):
        if self.fin and self.fin <= self.inicio:
            raise ValidationError('La fecha de término debe ser posterior a la fecha de inicio.')
        if self.usuario_id and self.autorizador_id and self.usuario_id == self.autorizador_id:
            raise ValidationError('El usuario suplente no puede ser el mismo administrador autorizador.')
        if self.fecha_revocacion is None and self.usuario_id and self.rol_id:
            duplicada = Habilitacion.objects.filter(
                usuario_id=self.usuario_id,
                rol_id=self.rol_id,
                fecha_revocacion__isnull=True,
            ).exclude(pk=self.pk).filter(
                models.Q(fin__isnull=True) | models.Q(fin__gte=self.inicio or timezone.now())
            )
            if duplicada.exists():
                raise ValidationError(
                    'Ya existe una habilitación vigente o activa sin revocar para este usuario y rol.'
                )

    def esta_vencida(self):
        return self.fin is not None and self.fin < timezone.now()

    def esta_vigente(self):
        ahora = timezone.now()
        if self.fecha_revocacion is not None:
            return False
        if self.inicio > ahora:
            return False
        if self.fin is not None and self.fin < ahora:
            return False
        return True

    def revocar(self, fecha=None):
        if self.fecha_revocacion is None:
            self.fecha_revocacion = fecha or timezone.now()
            self.save(update_fields=['fecha_revocacion'])

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        estado = 'Vigente' if self.esta_vigente() else 'No vigente'
        return f'{self.usuario.nombre} -> {self.rol.nombre} ({estado})'


class EventoAuditoria(models.Model):
    actor = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='eventos_auditoria',
        verbose_name='Actor',
    )
    fecha = models.DateTimeField(default=timezone.now, db_index=True, verbose_name='Fecha')
    accion = models.CharField(max_length=80, verbose_name='Acción')
    tipo_entidad = models.CharField(max_length=50, verbose_name='Tipo de entidad')
    id_entidad_ref = models.CharField(max_length=50, verbose_name='Identificador de referencia')
    detalle_tecnico = models.TextField(blank=True, default='', verbose_name='Detalle técnico')

    class Meta:
        db_table = 'evento_auditoria'
        verbose_name = 'Evento de auditoría'
        verbose_name_plural = 'Eventos de auditoría'
        ordering = ['-fecha', '-id']

    def __str__(self):
        actor_label = self.actor.email if self.actor else 'sistema'
        return f'[{self.accion}] {self.tipo_entidad}#{self.id_entidad_ref} por {actor_label}'