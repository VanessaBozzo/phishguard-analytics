"""Pruebas de análisis preliminar, adaptador IA, contingencia por reglas y extractor seguro (CP08, CP09, CP23)."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from casos.models import AnalisisPreliminar, Caso, Resolucion
from cuentas.models import Area, EventoAuditoria, Usuario

from .adaptador_ia import RespuestaIAInvalidaError, analizar_con_ia
from .reglas_locales import evaluar_reglas_locales, extraer_urls_inactivas
from .services import ejecutar_analisis_preliminar


def _mock_gemini_response(payload_dict, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = {
        'candidates': [
            {
                'content': {
                    'parts': [
                        {'text': json.dumps(payload_dict, ensure_ascii=False)},
                    ]
                }
            }
        ]
    }
    return resp


class AnalisisPreliminarContingenciaTests(TestCase):
    """Cubre CP08 (IA exitosa), CP09 (timeout/503 -> fallback reglas -> reintento IA) y CP23 (reglas/URLs)."""

    def setUp(self):
        self.area_ops = Area.objects.create(nombre='Operaciones', activa=True)
        self.area_ti = Area.objects.create(nombre='TI y Ciberseguridad', activa=True)

        self.colaborador = Usuario.objects.create_user(
            email='colab.ia@solucioneslogisticas.cl',
            nombre='Colaborador Pruebas',
            password='Password123!',
            area=self.area_ops,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=True,
            is_active=True,
        )
        self.analista = Usuario.objects.create_user(
            email='analista.ia@solucioneslogisticas.cl',
            nombre='Analista Pruebas',
            password='Password123!',
            area=self.area_ti,
            rol_principal=Usuario.ROL_ANALISTA,
            identidad_verificada=True,
            is_active=True,
        )
        self.client = Client()

    @override_settings(GEMINI_API_KEY='test-key-no-real', GEMINI_MODEL='gemini-2.5-flash', IA_TIMEOUT_SECONDS=30)
    @patch('integraciones.adaptador_ia.requests.post')
    def test_cp08_reporte_guardado_en_recibido_y_analisis_ia_exitoso(self, mock_post):
        """CP08: El caso se persiste en Recibido y el análisis IA mockeado guarda JSONB válido."""
        mock_post.return_value = _mock_gemini_response(
            {
                'nivel_riesgo_preliminar': 'alto',
                'indicadores_detectados': [
                    {
                        'codigo': 'SOLICITUD_CREDENCIALES',
                        'evidencia': 'Pide ingresar contraseña corporativa en sitio externo.',
                        'peso': 0.85,
                    }
                ],
                'explicacion': 'Se identifican señales de phishing orientadas a captura de credenciales.',
            }
        )

        self.client.login(username=self.colaborador.email, password='Password123!')
        resp = self.client.post(
            reverse('casos:crear_reporte'),
            {
                'contenido_original': 'Urgente: valida tu clave en https://login-falso.example/acceso',
                'remitente': 'soporte@login-falso.example',
                'asunto': 'Suspensión inmediata de cuenta',
                'motivo_sospecha': 'Enlace externo sospechoso',
                'declaracion_exposicion': Caso.EXPOSICION_NINGUNO,
            },
        )
        self.assertEqual(resp.status_code, 302)

        caso = Caso.objects.get(autor=self.colaborador)
        self.assertEqual(caso.estado, Caso.ESTADO_RECIBIDO)
        self.assertFalse(Resolucion.objects.filter(caso=caso).exists())

        analisis_qs = AnalisisPreliminar.objects.filter(caso=caso)
        self.assertEqual(analisis_qs.count(), 1)
        analisis = analisis_qs.first()
        self.assertEqual(analisis.origen, AnalisisPreliminar.ORIGEN_IA)
        self.assertEqual(analisis.estado, AnalisisPreliminar.ESTADO_COMPLETADO)
        self.assertEqual(analisis.incidencia, '')
        self.assertEqual(analisis.senales['origen_motor'], 'IA')
        self.assertEqual(analisis.senales['nivel_riesgo_preliminar'], 'alto')
        self.assertEqual(len(analisis.senales['indicadores_detectados']), 1)
        self.assertIn('nota_limite', analisis.senales)

        # Verifica que requests.post se invocó con timeout=30
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs['timeout'], 30)

    @override_settings(GEMINI_API_KEY='test-key-no-real', GEMINI_MODEL='gemini-2.5-flash', IA_TIMEOUT_SECONDS=30)
    @patch('integraciones.adaptador_ia.requests.post')
    def test_cp09_timeout_y_503_activan_fallback_reglas_y_reintento_conserva_historial(self, mock_post):
        """CP09: Timeout (>30 s) y HTTP 503 activan contingencia a Reglas; POST reintentar_analisis agrega fila IA."""
        # 1) Simulación de timeout al crear reporte
        mock_post.side_effect = requests.Timeout('Read timed out after 30 seconds')

        self.client.login(username=self.colaborador.email, password='Password123!')
        resp = self.client.post(
            reverse('casos:crear_reporte'),
            {
                'contenido_original': 'Aviso urgente: tu cuenta será bloqueada en 2 horas. Ingresa tu clave en http://bit.ly/phish123',
                'remitente': 'alertas@banco-falso.example',
                'asunto': 'Bloqueo urgente Banco',
                'motivo_sospecha': 'Presión de tiempo y enlace acortado',
                'declaracion_exposicion': Caso.EXPOSICION_NINGUNO,
            },
        )
        self.assertEqual(resp.status_code, 302)

        caso = Caso.objects.get(autor=self.colaborador)
        self.assertEqual(caso.estado, Caso.ESTADO_RECIBIDO)
        self.assertFalse(Resolucion.objects.filter(caso=caso).exists())

        self.assertEqual(caso.analisis_preliminares.count(), 1)
        primer_analisis = caso.analisis_preliminares.first()
        self.assertEqual(primer_analisis.origen, AnalisisPreliminar.ORIGEN_REGLAS)
        self.assertEqual(primer_analisis.estado, AnalisisPreliminar.ESTADO_COMPLETADO)
        self.assertIn('TiempoEsperaIAError', primer_analisis.incidencia)
        self.assertNotIn('test-key-no-real', primer_analisis.incidencia)
        self.assertTrue(
            EventoAuditoria.objects.filter(
                accion='ANALISIS_IA_FALLBACK_REGLAS',
                tipo_entidad='Caso',
                id_entidad_ref=str(caso.pk),
            ).exists()
        )

        # Colaborador NO puede invocar reintentar_analisis (403)
        resp_colab = self.client.post(reverse('casos:reintentar_analisis', args=[caso.pk]))
        self.assertEqual(resp_colab.status_code, 403)

        # 2) Simulación de error HTTP 503 en un segundo caso o reintento directo
        mock_post.side_effect = None
        mock_post.return_value = _mock_gemini_response({}, status_code=503)
        analisis_503 = ejecutar_analisis_preliminar(caso, actor=self.analista, es_reintento=True)
        self.assertEqual(analisis_503.origen, AnalisisPreliminar.ORIGEN_REGLAS)
        self.assertIn('503', analisis_503.incidencia)
        self.assertEqual(caso.analisis_preliminares.count(), 2)

        # 3) Analista ejecuta POST a reintentar_analisis cuando la IA vuelve a estar disponible
        mock_post.return_value = _mock_gemini_response(
            {
                'nivel_riesgo_preliminar': 'alto',
                'indicadores_detectados': [
                    {
                        'codigo': 'URGENCIA_ARTIFICIAL',
                        'evidencia': 'Amenaza de bloqueo en 2 horas.',
                        'peso': 0.70,
                    }
                ],
                'explicacion': 'Reintento IA completado con señales de ingeniería social.',
            },
            status_code=200,
        )
        self.client.logout()
        self.client.login(username=self.analista.email, password='Password123!')
        resp_reintento = self.client.post(reverse('casos:reintentar_analisis', args=[caso.pk]))
        self.assertEqual(resp_reintento.status_code, 302)

        caso.refresh_from_db()
        self.assertEqual(caso.estado, Caso.ESTADO_RECIBIDO)
        self.assertFalse(Resolucion.objects.filter(caso=caso).exists())
        self.assertEqual(caso.analisis_preliminares.count(), 3)

        ultimo = caso.analisis_preliminares.order_by('-id').first()
        self.assertEqual(ultimo.origen, AnalisisPreliminar.ORIGEN_IA)
        self.assertEqual(ultimo.estado, AnalisisPreliminar.ESTADO_COMPLETADO)
        self.assertEqual(ultimo.incidencia, '')

    def test_cp23_extractor_urls_inactivas_y_reglas_locales(self):
        """CP23: Extractor seguro sin ejecutar HTML/scripts y motor de reglas con y sin coincidencias."""
        texto_malicioso = (
            '<script>alert("xss")</script>'
            '<a href="javascript:alert(1)">clic</a> '
            'Visita http://sitio-inseguro.test/login?a=1. '
            'También https://bit.ly/abc123 y repite http://sitio-inseguro.test/login?a=1'
        )
        urls = extraer_urls_inactivas(texto_malicioso)
        self.assertEqual(
            urls,
            ['http://sitio-inseguro.test/login?a=1', 'https://bit.ly/abc123'],
        )
        self.assertFalse(any('javascript:' in u.lower() for u in urls))
        self.assertFalse(any('<script' in u.lower() for u in urls))

        # Caso con coincidencias múltiples
        caso_riesgo = SimpleNamespace(
            pk=None,
            asunto='Aviso urgente SII: multa en 24 horas',
            remitente='notificaciones@sii-pagos-externo.test',
            contenido_original=(
                'Su cuenta será suspendida. Ingrese su contraseña para verificar cuenta en '
                'http://bit.ly/verificar-ahora'
            ),
        )
        res_riesgo = evaluar_reglas_locales(caso_riesgo)
        codigos = {ind['codigo'] for ind in res_riesgo['indicadores_detectados']}
        self.assertEqual(res_riesgo['origen_motor'], 'Reglas')
        self.assertEqual(res_riesgo['modelo_version'], 'reglas-locales-v1')
        self.assertEqual(res_riesgo['nivel_riesgo_preliminar'], 'alto')
        self.assertIn('URGENCIA_ARTIFICIAL', codigos)
        self.assertIn('SOLICITUD_CREDENCIALES', codigos)
        self.assertIn('ENLACE_EXTERNO_SOSPECHOSO', codigos)
        self.assertIn('DOMINIO_NO_OFICIAL', codigos)
        self.assertEqual(res_riesgo['enlaces_evaluados'], 1)

        # Caso con 0 coincidencias: debe devolver indeterminado y NUNCA declarar "seguro"
        caso_neutro = SimpleNamespace(
            pk=None,
            asunto='Minuta reunión semanal',
            remitente='colega@solucioneslogisticas.cl',
            contenido_original='Hola, adjunto resumen de acuerdos de la reunión de hoy a las 10:00.',
        )
        res_neutro = evaluar_reglas_locales(caso_neutro)
        self.assertEqual(res_neutro['indicadores_detectados'], [])
        self.assertEqual(res_neutro['nivel_riesgo_preliminar'], 'indeterminado')
        self.assertNotIn('seguro', res_neutro['explicacion'].lower())
        self.assertIn('indeterminado', res_neutro['explicacion'].lower())

    @override_settings(GEMINI_API_KEY='test-key-no-real')
    @patch('integraciones.adaptador_ia.requests.post')
    def test_adaptador_ia_rechaza_json_invalido(self, mock_post):
        """Verifica que respuestas malformadas del proveedor lancen RespuestaIAInvalidaError."""
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': 'esto no es json'}]}}],
        }
        mock_post.return_value = resp

        caso = SimpleNamespace(
            pk=None,
            asunto='Prueba',
            remitente='test@example.com',
            contenido_original='Texto cualquiera',
        )
        with self.assertRaises(RespuestaIAInvalidaError):
            analizar_con_ia(caso, timeout=5)
