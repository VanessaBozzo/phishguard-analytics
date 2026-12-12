# ==============================================================================
# 1. IMPORTACIONES DE PRUEBAS, MODELOS Y UTILIDADES DE CASOS
# ==============================================================================
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Area, EventoAuditoria, Permiso, Rol, RolPermiso, Usuario

from .models import (
    AnalisisPreliminar,
    AporteAntecedente,
    AsignacionCaso,
    Caso,
    EnlaceDetectado,
    Resolucion,
    SolicitudAntecedente,
)

User = get_user_model()


# ==============================================================================
# 2. PRUEBAS DE MODELOS, VISTAS, PERMISOS, AUDITORÍA Y FLUJO DE CASOS
# ==============================================================================
class CasosFlujoYSeguridadTests(TestCase):
    """Verifica creación de reportes, enlaces, permisos, asignaciones, resolución e historial."""

    def setUp(self):
        self.area_logistica = Area.objects.create(nombre='Logística', activa=True)
        self.area_ti = Area.objects.create(nombre='TI y Ciberseguridad', activa=True)

        self.rol_colaborador, _ = Rol.objects.get_or_create(nombre=Usuario.ROL_COLABORADOR)
        self.rol_analista, _ = Rol.objects.get_or_create(nombre=Usuario.ROL_ANALISTA)

        self.perm_bandeja, _ = Permiso.objects.get_or_create(codigo='casos.bandeja_casos')
        RolPermiso.objects.get_or_create(rol=self.rol_analista, permiso=self.perm_bandeja)

        self.colaborador_a = Usuario.objects.create_user(
            email='colab.a@solucioneslogisticas.cl',
            nombre='Colaborador A',
            password='Password123!',
            area=self.area_logistica,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=True,
            is_active=True,
        )
        self.colaborador_b = Usuario.objects.create_user(
            email='colab.b@solucioneslogisticas.cl',
            nombre='Colaborador B',
            password='Password123!',
            area=self.area_logistica,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=True,
            is_active=True,
        )
        self.analista = Usuario.objects.create_user(
            email='analista@solucioneslogisticas.cl',
            nombre='Analista Seguridad',
            password='Password123!',
            area=self.area_ti,
            rol_principal=Usuario.ROL_ANALISTA,
            identidad_verificada=True,
            is_active=True,
        )

        self.client = Client()

    def test_crear_reporte_extrae_enlaces_y_bloquea_acceso_ajeno_403(self):
        self.client.login(username=self.colaborador_a.email, password='Password123!')
        resp = self.client.post(
            reverse('casos:crear_reporte'),
            {
                'contenido_original': 'Verifica tu clave en https://acceso-falso.test/login ahora.',
                'remitente': 'soporte@acceso-falso.test',
                'asunto': 'Bloqueo urgente de cuenta',
                'motivo_sospecha': 'Solicita credenciales fuera del canal oficial.',
                'declaracion_exposicion': Caso.EXPOSICION_CLIC,
            },
        )
        self.assertEqual(resp.status_code, 302)

        caso = Caso.objects.get(autor=self.colaborador_a)
        self.assertEqual(caso.estado, Caso.ESTADO_RECIBIDO)
        self.assertEqual(caso.prioridad, Caso.PRIORIDAD_ALTA)
        self.assertTrue(
            EnlaceDetectado.objects.filter(
                caso=caso,
                direccion='https://acceso-falso.test/login',
                procedencia=EnlaceDetectado.PROCEDENCIA_CUERPO,
            ).exists()
        )
        self.assertTrue(AnalisisPreliminar.objects.filter(caso=caso).exists())
        self.assertTrue(
            EventoAuditoria.objects.filter(
                accion='CASO_CREADO',
                tipo_entidad='Caso',
                id_entidad_ref=str(caso.pk),
            ).exists()
        )

        # Otro colaborador no puede ver ni consultar el detalle del caso ajeno (403)
        self.client.logout()
        self.client.login(username=self.colaborador_b.email, password='Password123!')
        resp_ajeno = self.client.get(reverse('casos:detalle_caso', args=[caso.pk]))
        self.assertEqual(resp_ajeno.status_code, 403)

    def test_asignacion_antecedente_resolucion_y_revision_vinculada(self):
        caso = Caso.objects.create(
            autor=self.colaborador_a,
            area_reporte=self.area_logistica,
            contenido_original='Mensaje dudoso inicial con enlace http://prueba.test/info',
            asunto='Aviso sospechoso',
        )

        # Analista toma el caso
        self.client.login(username=self.analista.email, password='Password123!')
        resp_asig = self.client.post(
            reverse('casos:tomar_o_transferir_caso', args=[caso.pk]),
            {'motivo': 'Tomado para revisión inicial'},
        )
        self.assertEqual(resp_asig.status_code, 302)
        caso.refresh_from_db()
        self.assertEqual(caso.estado, Caso.ESTADO_EN_REVISION)
        self.assertIsNotNone(caso.primera_atencion)
        self.assertTrue(
            AsignacionCaso.objects.filter(caso=caso, responsable=self.analista, fin__isnull=True).exists()
        )

        # Analista solicita antecedente
        vencimiento = timezone.localtime(timezone.now()) + timedelta(days=5)
        resp_sol = self.client.post(
            reverse('casos:solicitar_antecedentes', args=[caso.pk]),
            {
                'descripcion': 'Indicar si ingresaste tu clave corporativa.',
                'fecha_vencimiento': vencimiento.strftime('%Y-%m-%dT%H:%M'),
            },
        )
        self.assertEqual(resp_sol.status_code, 302)
        solicitud = SolicitudAntecedente.objects.get(caso=caso)

        # Colaborador aporta antecedente con enlace y procedencia PROCEDENCIA_APORTE
        self.client.logout()
        self.client.login(username=self.colaborador_a.email, password='Password123!')
        resp_aporte = self.client.post(
            reverse('casos:aportar_antecedente', args=[caso.pk]),
            {
                'contenido': 'No ingresé clave; solo abrí https://otro-sitio.test/aviso',
                'solicitud_id': solicitud.pk,
            },
        )
        self.assertEqual(resp_aporte.status_code, 302)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudAntecedente.ESTADO_RESPONDIDA)
        self.assertTrue(
            EnlaceDetectado.objects.filter(
                caso=caso,
                direccion='https://otro-sitio.test/aviso',
                procedencia=EnlaceDetectado.PROCEDENCIA_APORTE,
            ).exists()
        )

        # Analista resuelve y cierra el caso
        self.client.logout()
        self.client.login(username=self.analista.email, password='Password123!')
        resp_res = self.client.post(
            reverse('casos:resolver_caso', args=[caso.pk]),
            {
                'conclusion': Resolucion.CONCLUSION_AMENAZA,
                'fundamento': 'Enlace externo malicioso orientado a captura de credenciales.',
                'recomendaciones': 'No interactuar con el enlace y reportar en bandeja.',
            },
        )
        self.assertEqual(resp_res.status_code, 302)
        caso.refresh_from_db()
        self.assertEqual(caso.estado, Caso.ESTADO_CERRADO)
        self.assertIsNotNone(caso.fecha_cierre)
        self.assertTrue(Resolucion.objects.filter(caso=caso).exists())
        self.assertFalse(
            AsignacionCaso.objects.filter(caso=caso, fin__isnull=True).exists()
        )

        # Se solicita nueva revisión vinculada sobre el caso cerrado
        resp_rev = self.client.post(
            reverse('casos:solicitar_nueva_revision', args=[caso.pk]),
            {'motivo_revision': 'Llegó un segundo mensaje similar desde la misma dirección.'},
        )
        self.assertEqual(resp_rev.status_code, 302)
        nueva_revision = Caso.objects.filter(caso_anterior=caso).first()
        self.assertIsNotNone(nueva_revision)
        self.assertEqual(nueva_revision.estado, Caso.ESTADO_RECIBIDO)

    def test_cierre_sin_resolucion_y_ciclo_caso_anterior_fallan_en_validacion(self):
        caso_1 = Caso.objects.create(
            autor=self.colaborador_a,
            area_reporte=self.area_logistica,
            contenido_original='Caso 1',
            estado=Caso.ESTADO_RECIBIDO,
        )
        # Intentar validar un caso en ESTADO_CERRADO sin Resolución debe levantar ValidationError
        caso_sin_resolucion = Caso(
            autor=self.colaborador_a,
            area_reporte=self.area_logistica,
            contenido_original='Caso cerrado sin resolución',
            estado=Caso.ESTADO_CERRADO,
        )
        with self.assertRaises(ValidationError):
            caso_sin_resolucion.full_clean()

        # Cadena cíclica: caso_2 apunta a caso_1 y luego intentamos que caso_1 apunte a caso_2
        caso_2 = Caso.objects.create(
            autor=self.colaborador_a,
            area_reporte=self.area_logistica,
            contenido_original='Caso 2',
            caso_anterior=caso_1,
        )
        caso_1.caso_anterior = caso_2
        with self.assertRaises(ValidationError):
            caso_1.full_clean()