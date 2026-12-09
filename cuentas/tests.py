from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Area, Habilitacion, Permiso, Rol, RolPermiso, Usuario
from .views import revocar_habilitaciones_vencidas


class Kan41PermisosSuplenciasTests(TestCase):
    def setUp(self):
        self.area = Area.objects.create(nombre='Operaciones', activa=True)

        self.rol_colaborador = Rol.objects.create(
            nombre=Usuario.ROL_COLABORADOR,
            descripcion='Reporte de correos sospechosos',
        )
        self.rol_analista = Rol.objects.create(
            nombre=Usuario.ROL_ANALISTA,
            descripcion='Triaje y atención de incidentes',
        )
        self.rol_gerencia = Rol.objects.create(
            nombre=Usuario.ROL_GERENCIA,
            descripcion='Indicadores y reportes ejecutivos',
        )
        self.rol_superadmin = Rol.objects.create(
            nombre=Usuario.ROL_SUPERADMIN,
            descripcion='Administración de cuentas y suplencias',
        )

        self.permiso_reportar = Permiso.objects.create(
            codigo='casos.reportar_correo',
            descripcion='Reportar correo sospechoso',
        )
        self.permiso_analizar = Permiso.objects.create(
            codigo='casos.bandeja_atencion',
            descripcion='Atender casos en bandeja de análisis',
        )
        self.permiso_indicadores = Permiso.objects.create(
            codigo='casos.indicadores',
            descripcion='Consultar indicadores gerenciales',
        )

        RolPermiso.objects.create(rol=self.rol_colaborador, permiso=self.permiso_reportar)
        RolPermiso.objects.create(rol=self.rol_analista, permiso=self.permiso_analizar)
        RolPermiso.objects.create(rol=self.rol_gerencia, permiso=self.permiso_indicadores)

        self.superadmin = Usuario.objects.create_superuser(
            email='admin@solucioneslogisticas.cl',
            nombre='Admin General',
            password='ClaveSegura2026!',
            area=self.area,
        )
        self.suplente = Usuario.objects.create_user(
            email='suplente@solucioneslogisticas.cl',
            nombre='Carlos Suplente',
            password='ClaveSegura2026!',
            area=self.area,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=True,
            is_active=True,
        )

    def test_permisos_separados_por_rol_sin_conceder_analisis_indebido(self):
        self.assertTrue(self.suplente.tiene_permiso('casos.reportar_correo'))
        self.assertFalse(self.suplente.tiene_permiso('casos.bandeja_atencion'))
        self.assertFalse(self.suplente.tiene_permiso('casos.indicadores'))

    def test_suplencia_vigente_concede_rol_y_permiso_temporal(self):
        ahora = timezone.now()
        habilitacion = Habilitacion.objects.create(
            usuario=self.suplente,
            rol=self.rol_analista,
            autorizador=self.superadmin,
            motivo='Cobertura por licencia del analista titular',
            referencia_autorizacion='SOL-2026-041',
            inicio=ahora - timedelta(hours=1),
            fin=ahora + timedelta(hours=4),
        )

        self.assertTrue(habilitacion.esta_vigente())
        self.assertTrue(self.suplente.tiene_rol_vigente(Usuario.ROL_ANALISTA))
        self.assertTrue(self.suplente.tiene_permiso('casos.bandeja_atencion'))

    def test_revocacion_automatica_por_vencimiento_y_revocacion_manual(self):
        ahora = timezone.now()
        hab_vencida = Habilitacion.objects.create(
            usuario=self.suplente,
            rol=self.rol_analista,
            autorizador=self.superadmin,
            motivo='Suplencia temporal ya expirada',
            inicio=ahora - timedelta(days=2),
            fin=ahora - timedelta(hours=1),
        )

        revocados = revocar_habilitaciones_vencidas(referencia_temporal=ahora)
        hab_vencida.refresh_from_db()

        self.assertEqual(revocados, 1)
        self.assertIsNotNone(hab_vencida.fecha_revocacion)
        self.assertFalse(self.suplente.tiene_rol_vigente(Usuario.ROL_ANALISTA))

        hab_activa = Habilitacion.objects.create(
            usuario=self.suplente,
            rol=self.rol_gerencia,
            autorizador=self.superadmin,
            motivo='Suplencia gerencial temporal',
            inicio=ahora - timedelta(minutes=10),
            fin=ahora + timedelta(hours=2),
        )
        self.assertTrue(self.suplente.tiene_rol_vigente(Usuario.ROL_GERENCIA))

        self.client.force_login(self.superadmin)
        resp = self.client.post(reverse('cuentas:revocar_suplencia', args=[hab_activa.pk]))
        hab_activa.refresh_from_db()

        self.assertEqual(resp.status_code, 302)
        self.assertIsNotNone(hab_activa.fecha_revocacion)
        self.assertFalse(self.suplente.tiene_rol_vigente(Usuario.ROL_GERENCIA))
