# ==============================================================================
# 1. IMPORTACIONES DE PRUEBAS DJANGO, USUARIO Y MODELOS/VISTAS DE CASOS
# ==============================================================================
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Area
from .forms import AporteAntecedenteForm, ReporteCasoForm, ResolucionCasoForm, SolicitudAntecedenteForm
from .models import (
    AporteAntecedente,
    AsignacionCaso,
    Caso,
    EnlaceDetectado,
    Resolucion,
    SolicitudAntecedente,
)

User = get_user_model()


# ==============================================================================
# 2. PRUEBAS DE MODELOS, VALIDACIONES Y FLUJO DE VISTAS DEL MÓDULO CASOS
# ==============================================================================
class CasosModelosYFlujoTests(TestCase):
    def setUp(self):
        self.area = Area.objects.create(nombre='Operaciones')
        self.area_alternativa = Area.objects.create(nombre='Administración')

        self.usuario_autor = User.objects.create_user(
            email='colaborador1@empresa.cl',
            nombre='Colaborador Uno',
            password='PasswordSeguro123!',
            area=self.area,
        )
        self.otro_usuario = User.objects.create_user(
            email='colaborador2@empresa.cl',
            nombre='Colaborador Dos',
            password='PasswordSeguro123!',
            area=self.area_alternativa,
        )
        self.analista = User.objects.create_user(
            email='analista1@empresa.cl',
            nombre='Analista Uno',
            password='PasswordSeguro123!',
            area=self.area,
        )

    def _crear_caso_base(self, autor=None, contenido='Revisa https://ejemplo-sospechoso.cl/login ahora'):
        usuario = autor or self.usuario_autor
        return Caso.objects.create(
            autor=usuario,
            area_reporte=getattr(usuario, 'area', None) or self.area,
            contenido_original=contenido,
            asunto='Actualización urgente de cuenta',
            remitente='soporte@externo-falso.cl',
        )

    def test_creacion_caso_genera_codigo_y_valida_contenido(self):
        caso = self._crear_caso_base()
        self.assertTrue(caso.codigo.startswith('PG-'))
        self.assertEqual(caso.estado, Caso.ESTADO_RECIBIDO)

        caso_vacio = Caso(
            autor=self.usuario_autor,
            area_reporte=caso.area_reporte,
            contenido_original='   ',
        )
        with self.assertRaises(ValidationError):
            caso_vacio.full_clean()

    def test_asignacion_activa_unica_y_validacion_fechas(self):
        caso = self._crear_caso_base()
        ahora = timezone.now()

        AsignacionCaso.objects.create(
            caso=caso,
            responsable=self.analista,
            autor_cambio=self.analista,
            inicio=ahora,
        )

        duplicada = AsignacionCaso(
            caso=caso,
            responsable=self.analista,
            autor_cambio=self.analista,
            inicio=ahora + timedelta(minutes=5),
        )
        with self.assertRaises(ValidationError):
            duplicada.full_clean()

        solicitud_invalida = SolicitudAntecedente(
            caso=caso,
            solicitante=self.analista,
            descripcion='Confirmar si ingresó credenciales',
            fecha_solicitud=ahora,
            fecha_vencimiento=ahora - timedelta(hours=1),
        )
        with self.assertRaises(ValidationError):
            solicitud_invalida.full_clean()

    def test_flujo_reporte_antecedentes_y_resolucion_por_vista(self):
        self.client.force_login(self.usuario_autor)
        url_crear = reverse('casos:crear_reporte')

        resp_get = self.client.get(url_crear)
        self.assertEqual(resp_get.status_code, 200)

        data_reporte = {
            'remitente': 'alertas@banco-falso.cl',
            'asunto': 'Verificación de seguridad',
            'contenido_original': 'Ingresa aquí: https://phishing-test.cl/validar',
            'motivo_sospecha': 'Dominio no corporativo',
            'declaracion_exposicion': Caso.EXPOSICION_CLIC,
        }

        resp_post = self.client.post(url_crear, data=data_reporte)
        self.assertEqual(resp_post.status_code, 302)

        caso = Caso.objects.get(asunto='Verificación de seguridad')
        self.assertEqual(EnlaceDetectado.objects.filter(caso=caso).count(), 1)

        # Otro colaborador sin permiso de gestión no puede ver el caso ajeno
        self.client.force_login(self.otro_usuario)
        resp_ajeno = self.client.get(reverse('casos:detalle_caso', kwargs={'pk': caso.pk}))
        self.assertEqual(resp_ajeno.status_code, 403)

        # El autor puede aportar un antecedente
        self.client.force_login(self.usuario_autor)
        resp_aporte = self.client.post(
            reverse('casos:aportar_antecedente', kwargs={'pk': caso.pk}),
            data={'contenido': 'No ingresé contraseña, solo abrí el enlace.'},
        )
        self.assertEqual(resp_aporte.status_code, 302)
        self.assertEqual(AporteAntecedente.objects.filter(caso=caso).count(), 1)

    def test_formularios_basicos_validos(self):
        form_rep = ReporteCasoForm(
            data={
                'remitente': 'test@externo.cl',
                'asunto': 'Prueba',
                'contenido_original': 'Cuerpo sospechoso',
                'motivo_sospecha': 'Urgencia inusual',
                'declaracion_exposicion': Caso.EXPOSICION_NINGUNO,
            }
        )
        self.assertTrue(form_rep.is_valid())

        form_sol = SolicitudAntecedenteForm(
            data={
                'descripcion': 'Enviar encabezado completo',
                'fecha_vencimiento': (timezone.now() + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M'),
            }
        )
        self.assertTrue(form_sol.is_valid())

        form_ap = AporteAntecedenteForm(data={'contenido': 'Dato adicional'})
        self.assertTrue(form_ap.is_valid())

        form_res = ResolucionCasoForm(
            data={
                'conclusion': Resolucion.CONCLUSION_AMENAZA,
                'fundamento': 'URL maliciosa confirmada',
                'recomendaciones': 'Bloquear dominio y restablecer clave',
            }
        )
        self.assertTrue(form_res.is_valid())