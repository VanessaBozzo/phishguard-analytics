# ==============================================================================
# 1. IMPORTACIONES DE PRUEBAS, MODELOS Y UTILIDADES DE CUENTAS
# ==============================================================================
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Area, EventoAuditoria, Habilitacion, Permiso, Rol, RolPermiso
from .views import revocar_habilitaciones_vencidas

Usuario = get_user_model()


# ==============================================================================
# 2. PRUEBAS DE AUTENTICACIÓN, RBAC, SUPLENCIAS Y AUDITORÍA (RF01/RF02/RF15/RF16)
# ==============================================================================
class CuentasModelosYAuditoriaTests(TestCase):
    """Verifica autenticación, roles/permisos, suplencias y registro en EventoAuditoria."""

    def setUp(self):
        # Crea área base, roles y permisos mínimos para probar el control de acceso y auditoría
        self.area_ti = Area.objects.create(nombre='TI y Ciberseguridad', activa=True)
        self.rol_superadmin, _ = Rol.objects.get_or_create(nombre=Usuario.ROL_SUPERADMIN)
        self.rol_analista, _ = Rol.objects.get_or_create(nombre=Usuario.ROL_ANALISTA)
        self.rol_colaborador, _ = Rol.objects.get_or_create(nombre=Usuario.ROL_COLABORADOR)

        self.perm_admin, _ = Permiso.objects.get_or_create(codigo='cuentas.administrar')
        self.perm_bandeja, _ = Permiso.objects.get_or_create(codigo='casos.bandeja_casos')
        self.perm_reportar, _ = Permiso.objects.get_or_create(codigo='casos.crear_reporte')

        RolPermiso.objects.get_or_create(rol=self.rol_superadmin, permiso=self.perm_admin)
        RolPermiso.objects.get_or_create(rol=self.rol_analista, permiso=self.perm_bandeja)
        RolPermiso.objects.get_or_create(rol=self.rol_colaborador, permiso=self.perm_reportar)

        # Crea cuenta Superadmin activa y verificada
        self.superadmin = Usuario.objects.create_superuser(
            email='superadmin@phishguard.cl',
            nombre='Superadmin Prueba',
            password='Password123!',
            area=self.area_ti,
        )

        # Crea cuenta Colaborador activa y verificada
        self.colaborador = Usuario.objects.create_user(
            email='colaborador@phishguard.cl',
            nombre='Colaborador Prueba',
            password='Password123!',
            area=self.area_ti,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=True,
            is_active=True,
        )

        # Crea cuenta pendiente (no activa ni verificada)
        self.pendiente = Usuario.objects.create_user(
            email='pendiente@phishguard.cl',
            nombre='Usuario Pendiente',
            password='Password123!',
            area=self.area_ti,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=False,
            is_active=False,
        )

        self.client = Client()

    def test_login_logout_y_bloqueo_cuenta_pendiente(self):
        # Bloquea ingreso de cuenta inactiva / no verificada
        resp_pendiente = self.client.post(
            reverse('cuentas:login'),
            {'email': self.pendiente.email, 'password': 'Password123!'},
        )
        self.assertEqual(resp_pendiente.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

        # Permite ingreso de cuenta activa y verificada
        resp_ok = self.client.post(
            reverse('cuentas:login'),
            {'email': self.colaborador.email, 'password': 'Password123!'},
        )
        self.assertEqual(resp_ok.status_code, 302)
        self.assertIn('_auth_user_id', self.client.session)

        # Rechaza GET en logout y cierra sesión por POST
        resp_get_logout = self.client.get(reverse('cuentas:logout'))
        self.assertEqual(resp_get_logout.status_code, 405)

        resp_post_logout = self.client.post(reverse('cuentas:logout'))
        self.assertEqual(resp_post_logout.status_code, 302)
        self.assertRedirects(resp_post_logout, reverse('cuentas:login'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_acceso_no_autorizado_a_administracion_devuelve_403(self):
        self.client.login(username=self.colaborador.email, password='Password123!')
        response = self.client.get(reverse('cuentas:administracion'))
        self.assertEqual(response.status_code, 403)

    def test_alta_trabajador_registra_evento_auditoria(self):
        # Inicia sesión como Superadmin y registra un nuevo trabajador
        self.client.login(username=self.superadmin.email, password='Password123!')
        url = reverse('cuentas:administracion')
        response = self.client.post(
            url,
            {
                'accion': 'alta_trabajador',
                'nombre': 'Nuevo Analista',
                'email': 'analista.nuevo@phishguard.cl',
                'area': self.area_ti.pk,
                'rol_principal': Usuario.ROL_ANALISTA,
                'password': 'Password123!',
                'identidad_verificada': 'on',
                'is_active': 'on',
            },
        )
        self.assertEqual(response.status_code, 302)

        # Verifica que el usuario se creó y quedó registrado el evento CUENTA_CREADA
        creado = Usuario.objects.get(email='analista.nuevo@phishguard.cl')
        evento = EventoAuditoria.objects.filter(
            accion='CUENTA_CREADA',
            tipo_entidad='Usuario',
            id_entidad_ref=str(creado.pk),
        ).first()
        self.assertIsNotNone(evento)
        self.assertEqual(evento.actor, self.superadmin)

    def test_alternar_activacion_registra_evento_auditoria(self):
        # Alterna el estado del colaborador desde la vista de administración
        self.client.login(username=self.superadmin.email, password='Password123!')
        url = reverse('cuentas:alternar_activacion_usuario', args=[self.colaborador.pk])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)

        self.colaborador.refresh_from_db()
        self.assertFalse(self.colaborador.is_active)

        # Comprueba que se registró la desactivación en EventoAuditoria
        evento = EventoAuditoria.objects.filter(
            accion='CUENTA_DESACTIVADA',
            tipo_entidad='Usuario',
            id_entidad_ref=str(self.colaborador.pk),
        ).first()
        self.assertIsNotNone(evento)
        self.assertEqual(evento.actor, self.superadmin)

    def test_suplencia_vigente_revocacion_manual_y_vencimiento_registran_auditoria(self):
        # Habilita temporalmente el rol Analista al colaborador y luego lo revoca
        self.client.login(username=self.superadmin.email, password='Password123!')
        ahora = timezone.localtime(timezone.now())
        url_crear = reverse('cuentas:administracion')
        response = self.client.post(
            url_crear,
            {
                'accion': 'registrar_suplencia',
                'usuario': self.colaborador.pk,
                'rol': self.rol_analista.pk,
                'motivo': 'Cobertura temporal de prueba',
                'referencia_autorizacion': 'TICKET-001',
                'inicio': (ahora - timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M'),
                'fin': (ahora + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M'),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.colaborador.tiene_permiso('casos.bandeja_casos'))

        habilitacion = Habilitacion.objects.get(usuario=self.colaborador, rol=self.rol_analista)
        evento_alta = EventoAuditoria.objects.filter(
            accion='SUPLENCIA_REGISTRADA',
            tipo_entidad='Habilitacion',
            id_entidad_ref=str(habilitacion.pk),
        ).first()
        self.assertIsNotNone(evento_alta)

        # Revoca manualmente la suplencia y verifica pérdida del permiso y evento de auditoría
        url_revocar = reverse('cuentas:revocar_suplencia', args=[habilitacion.pk])
        response_rev = self.client.post(url_revocar)
        self.assertEqual(response_rev.status_code, 302)
        self.assertFalse(self.colaborador.tiene_permiso('casos.bandeja_casos'))

        evento_rev = EventoAuditoria.objects.filter(
            accion='SUPLENCIA_REVOCADA',
            tipo_entidad='Habilitacion',
            id_entidad_ref=str(habilitacion.pk),
        ).first()
        self.assertIsNotNone(evento_rev)

        # Verifica revocación automática cuando vence una habilitación
        base_dt = timezone.now()
        hab_vencida = Habilitacion.objects.create(
            usuario=self.colaborador,
            rol=self.rol_analista,
            autorizador=self.superadmin,
            motivo='Suplencia vencida de prueba',
            inicio=base_dt - timedelta(days=3),
            fin=base_dt - timedelta(hours=1),
        )
        revocados = revocar_habilitaciones_vencidas(referencia_temporal=base_dt)
        self.assertEqual(revocados, 1)
        hab_vencida.refresh_from_db()
        self.assertIsNotNone(hab_vencida.fecha_revocacion)
        self.assertFalse(self.colaborador.tiene_permiso('casos.bandeja_casos'))