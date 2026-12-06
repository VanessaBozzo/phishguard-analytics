from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class Usuario(AbstractUser):
    
    class Rol(models.TextChoices):
        COLABORADOR = 'COLABORADOR', 'Colaborador'
        ANALISTA = 'ANALISTA', 'Analista de Seguridad'
        ADMINISTRADOR = 'ADMINISTRADOR', 'Administrador del Sistema'


    rol = models.CharField(
        max_length=20,
        choices=Rol.choices,
        default=Rol.COLABORADOR,
        verbose_name='Rol en la plataforma'
    )
    
    departamento = models.CharField(
        max_length=100,
        blank=True,
        default='General',
        verbose_name='Departamento o área'
    )
    
    en_ausencia = models.BooleanField(
        default=False,
        verbose_name='En ausencia (vacaciones o licencia)'
    )


    class Meta:
        verbose_name = 'Usuario'
        verbose_name_plural = 'Usuarios'
        ordering = ['username']

    def __str__(self):
        return f"{self.username} ({self.get_rol_display()})"


class Suplencia(models.Model):
    
    analista_titular = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name='suplencias_como_titular',
        limit_choices_to={'rol': Usuario.Rol.ANALISTA},
        verbose_name='Analista titular (ausente)'
    )
    
    analista_suplente = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name='suplencias_como_suplente',
        limit_choices_to={'rol': Usuario.Rol.ANALISTA},
        verbose_name='Analista suplente'
    )
    
    fecha_inicio = models.DateTimeField(verbose_name='Inicio de la suplencia')
    fecha_fin = models.DateTimeField(verbose_name='Término de la suplencia')
    activa = models.BooleanField(default=True, verbose_name='Suplencia activa')
    motivo = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Motivo (vacaciones, licencia médica, etc.)'
    )


    class Meta:
        verbose_name = 'Suplencia'
        verbose_name_plural = 'Suplencias'
        ordering = ['-fecha_inicio']

    def esta_vigente(self):
        ahora = timezone.now()
        return self.activa and (self.fecha_inicio <= ahora <= self.fecha_fin)

    def __str__(self):
        return f"Suplencia: {self.analista_titular.username} -> {self.analista_suplente.username}"




