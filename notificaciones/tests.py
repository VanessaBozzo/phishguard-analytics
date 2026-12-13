# ==============================================================================
# 1. IMPORTACIONES DE PRUEBAS PARA NOTIFICACIONES PERSISTENTES Y REINTENTOS
# ==============================================================================
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from casos.models import Caso, Resolucion, SolicitudAntecedente
from cuentas.models import Area, EventoAuditoria, Habilitacion, Permiso, Rol, RolPermiso

from .models import Notificacion
from .services import emitir_notificacion, reintentar_notificacion_correo

User = get_user_model()


# ==============================================================================
# 2. CASOS DE PRUEBA DE NOTIFICACIONES INTERNAS Y REINTENTO DE CORREO (RF12)
# ==============================================================================
class NotificacionesTests(TestCase):
    """Verifica persistencia, privacidad, lectura y reintento de notificaciones."""

    def setUp(self):
        self.area = Area.objects.create(nombre='Operaciones', activa=True)
        self.colaborador = User.objects.create_user(
            email='colaborador@phishguard.cl',
            password='PasswordSeguro123!',
            nombre='Colaborador Uno',
            rol_principal=User.ROL_COLABORADOR,
            area=self.area,
            identidad_verificada=True,
            is_active=True,
        )
        self.otro_colaborador = User.objects.create_user(
            email='otro@phishguard.cl',
            password='PasswordSeguro123!',
            nombre='Colaborador Dos',
            rol_principal=User.ROL_COLABORADOR,
            area=self.area,
            identidad_verificada=True,
            is_active=True,
        )
        self.analista = User.objects.create_user(
            email='analista@phishguard.cl',
            password='PasswordSeguro123!',
            nombre='Analista Uno',
            rol_principal=User.ROL_ANALISTA,
            area=self.area,
            identidad_verificada=True,
            is_active=True,
        )
        self.superadmin = User.objects.create_user(
            email='admin@phishguard.cl',
            password='PasswordSeguro123!',
            nombre='Admin Pruebas',
            rol_principal=User.ROL_SUPERADMIN,
            area=self.area,
            identidad_verificada=True,
            is_active=True,
        )
        rol_analista, _ = Rol.objects.get_or_create(
            nombre=User.ROL_ANALISTA,
            defaults={'descripcion': 'Analista de seguridad'},
        )
        perm_transferir, _ = Permiso.objects.get_or_create(codigo='casos.transferir_casos')
        RolPermiso.objects.get_or_create(rol=rol_analista, permiso=perm_transferir)

        Habilitacion.objects.create(
            usuario=self.analista,
            rol=rol_analista,
            autorizador=self.superadmin,
            motivo='Habilitación inicial de prueba',
            inicio=timezone.now() - timezone.timedelta(days=1),
        )
        self.caso = Caso.objects.create(
            autor=self.colaborador,
            area_reporte=self.area,
            contenido_original='Revisa https://malicioso.ejemplo.test y clave urgente',
            remitente='alerta@externo.cl',
            asunto='Aviso urgente',
            estado=Caso.ESTADO_RECIBIDO,
            prioridad=Caso.PRIORIDAD_ALTA,
        )

    def test_crear_reporte_notifica_a_analista_sin_exponer_url_ni_alterar_estado(self):
        self.client.force_login(self.colaborador)
        url = reverse('casos:crear_reporte')
        response = self.client.post(
            url,
            {
                'contenido_original': 'Haz clic en https://phishing.ejemplo.cl/login ahora',
                'remitente': 'soporte@externo.cl',
                'asunto': 'Verificación de cuenta',
                'motivo_sospecha': 'Enlace sospechoso',
                'declaracion_exposicion': Caso.EXPOSICION_NINGUNO,
            },
        )
        self.assertEqual(response.status_code, 302)

        nuevo_caso = Caso.objects.exclude(pk=self.caso.pk).get()
        self.assertEqual(nuevo_caso.estado, Caso.ESTADO_RECIBIDO)

        avisos_analista = Notificacion.objects.filter(
            destinatario=self.analista,
            canal=Notificacion.CANAL_INTERNO,
        )
        self.assertEqual(avisos_analista.count(), 1)
        aviso = avisos_analista.first()
        self.assertFalse(aviso.leida)
        self.assertNotIn('https://phishing.ejemplo.cl/login', aviso.mensaje)
        self.assertEqual(
            Notificacion.objects.filter(destinatario=self.colaborador).count(),
            0,
        )

    def test_marcar_notificacion_leida_y_visibilidad_por_usuario(self):
        aviso_colab = emitir_notificacion(
            destinatario=self.colaborador,
            titulo='Antecedentes requeridos',
            mensaje='Se solicitó un dato adicional.',
            caso=self.caso,
            enviar_correo=False,
        )
        emitir_notificacion(
            destinatario=self.otro_colaborador,
            titulo='Aviso ajeno',
            mensaje='No debe verse por otro usuario.',
            caso=self.caso,
            enviar_correo=False,
        )

        self.client.force_login(self.colaborador)
        resp_lista = self.client.get(reverse('notificaciones:lista'))
        self.assertEqual(resp_lista.status_code, 200)
        self.assertContains(resp_lista, 'Antecedentes requeridos')
        self.assertNotContains(resp_lista, 'Aviso ajeno')

        resp_marcar = self.client.post(
            reverse('notificaciones:marcar_leida', kwargs={'pk': aviso_colab.pk})
        )
        self.assertEqual(resp_marcar.status_code, 302)
        aviso_colab.refresh_from_db()
        self.assertTrue(aviso_colab.leida)
        self.assertIsNotNone(aviso_colab.fecha_lectura)

    def test_fallo_correo_no_bloquea_solicitud_antecedentes_y_permite_reintento(self):
        self.client.force_login(self.analista)
        vencimiento = timezone.now() + timezone.timedelta(days=5)

        with patch('notificaciones.services._enviar_correo_simple', return_value=(False, 'SMTP timeout')):
            resp = self.client.post(
                reverse('casos:solicitar_antecedentes', kwargs={'pk': self.caso.pk}),
                {
                    'descripcion': 'Confirmar si ingresó credenciales.',
                    'fecha_vencimiento': vencimiento.strftime('%Y-%m-%dT%H:%M'),
                },
            )

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SolicitudAntecedente.objects.filter(caso=self.caso).count(), 1)

        aviso_interno = Notificacion.objects.get(
            destinatario=self.colaborador,
            caso=self.caso,
            canal=Notificacion.CANAL_INTERNO,
        )
        self.assertFalse(aviso_interno.leida)

        envio_correo = Notificacion.objects.get(
            destinatario=self.colaborador,
            caso=self.caso,
            canal=Notificacion.CANAL_CORREO,
        )
        self.assertEqual(envio_correo.estado_envio, Notificacion.ESTADO_ENVIO_ERROR)
        self.assertEqual(envio_correo.intentos, 1)
        self.assertIsNotNone(envio_correo.ultimo_intento)

        total_correos_antes = Notificacion.objects.filter(canal=Notificacion.CANAL_CORREO).count()
        with patch('notificaciones.services._enviar_correo_simple', return_value=(True, '')):
            reintento_ok = reintentar_notificacion_correo(envio_correo, actor=self.analista)

        self.assertTrue(reintento_ok)
        envio_correo.refresh_from_db()
        self.assertEqual(envio_correo.estado_envio, Notificacion.ESTADO_ENVIO_ENVIADO)
        self.assertEqual(envio_correo.intentos, 2)
        self.assertEqual(
            Notificacion.objects.filter(canal=Notificacion.CANAL_CORREO).count(),
            total_correos_antes,
        )
        self.assertTrue(
            EventoAuditoria.objects.filter(
                tipo_entidad='Notificacion',
                id_entidad_ref=str(envio_correo.pk),
            ).exists()
        )

    def test_context_processor_notificaciones_no_leidas(self):
        emitir_notificacion(
            destinatario=self.colaborador,
            titulo='Aviso pendiente 1',
            mensaje='Primer aviso sin leer.',
            caso=self.caso,
            enviar_correo=False,
        )
        aviso_2 = emitir_notificacion(
            destinatario=self.colaborador,
            titulo='Aviso pendiente 2',
            mensaje='Segundo aviso sin leer.',
            caso=self.caso,
            enviar_correo=False,
        )

        self.client.force_login(self.colaborador)
        resp_antes = self.client.get(reverse('notificaciones:lista'))
        self.assertEqual(resp_antes.status_code, 200)
        self.assertEqual(resp_antes.context.get('notificaciones_no_leidas'), 2)

        self.client.post(reverse('notificaciones:marcar_leida', kwargs={'pk': aviso_2.pk}))
        resp_despues = self.client.get(reverse('notificaciones:lista'))
        self.assertEqual(resp_despues.status_code, 200)
        self.assertEqual(resp_despues.context.get('notificaciones_no_leidas'), 1)

    def test_asignar_transferir_y_resolver_caso_emiten_notificaciones(self):
        self.client.force_login(self.analista)

        resp_transf = self.client.post(
            reverse('casos:tomar_o_transferir_caso', kwargs={'pk': self.caso.pk}),
            {
                'responsable_id': self.otro_colaborador.pk,
                'motivo': 'Transferido para apoyo en revisión',
            },
        )
        self.assertEqual(resp_transf.status_code, 302)
        self.assertGreaterEqual(
            Notificacion.objects.filter(
                destinatario=self.otro_colaborador,
                caso=self.caso,
                canal=Notificacion.CANAL_INTERNO,
            ).count(),
            1,
        )

        cantidad_previa = Notificacion.objects.filter(
            destinatario=self.colaborador,
            caso=self.caso,
            canal=Notificacion.CANAL_INTERNO,
        ).count()

        resp_res = self.client.post(
            reverse('casos:resolver_caso', kwargs={'pk': self.caso.pk}),
            {
                'conclusion': Resolucion.CONCLUSION_AMENAZA,
                'fundamento': 'Caso revisado con hallazgo malicioso confirmado.',
                'recomendaciones': 'No interactuar con enlaces y reportar en bandeja.',
            },
        )
        self.assertEqual(resp_res.status_code, 302)
        self.assertGreater(
            Notificacion.objects.filter(
                destinatario=self.colaborador,
                caso=self.caso,
                canal=Notificacion.CANAL_INTERNO,
            ).count(),
            cantidad_previa,
        )