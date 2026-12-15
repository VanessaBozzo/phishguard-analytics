"""Pruebas del panel de indicadores gerenciales y exportaciones CSV/PDF (CP18 / CP19)."""

from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from casos.models import AnalisisPreliminar, AporteAntecedente, Caso, Resolucion
from casos.services_indicadores import obtener_indicadores
from cuentas.models import Area, EventoAuditoria, Usuario


class IndicadoresExportacionTests(TestCase):
    """Cubre CP18 (RBAC, exactitud sin duplicación y estado vacío) y CP19 (CSV/PDF sin PII + auditoría)."""

    def setUp(self):
        self.area_ops = Area.objects.create(nombre='Operaciones', activa=True)
        self.area_ti = Area.objects.create(nombre='TI y Ciberseguridad', activa=True)
        self.area_vacia = Area.objects.create(nombre='Finanzas Vacía', activa=True)

        self.colaborador = Usuario.objects.create_user(
            email='secreto.colab@solucioneslogisticas.cl',
            nombre='Juan Privado Confidencial',
            password='Password123!',
            area=self.area_ops,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=True,
            is_active=True,
        )
        self.analista = Usuario.objects.create_user(
            email='analista.ind@solucioneslogisticas.cl',
            nombre='Ana Analista',
            password='Password123!',
            area=self.area_ti,
            rol_principal=Usuario.ROL_ANALISTA,
            identidad_verificada=True,
            is_active=True,
        )
        self.gerencia = Usuario.objects.create_user(
            email='gerencia.ind@solucioneslogisticas.cl',
            nombre='Patricia Gerencia',
            password='Password123!',
            area=self.area_ti,
            rol_principal=Usuario.ROL_GERENCIA,
            identidad_verificada=True,
            is_active=True,
        )
        self.superadmin = Usuario.objects.create_user(
            email='superadmin.ind@solucioneslogisticas.cl',
            nombre='Andrea Superadmin',
            password='Password123!',
            area=self.area_ti,
            rol_principal=Usuario.ROL_SUPERADMIN,
            identidad_verificada=True,
            is_active=True,
        )

        ahora = timezone.now()
        # Caso 1: Cerrado como Amenaza confirmada, con múltiples análisis y aportes (verifica no duplicación)
        self.caso_amenaza = Caso.objects.create(
            autor=self.colaborador,
            area_reporte=self.area_ops,
            contenido_original='TEXTO_SENSIBLE_CORREO_PHISHING_UNICO_999',
            remitente='atacante.unico@phish-externo.test',
            asunto='ASUNTO_CONFIDENCIAL_BANCO_888',
            fecha_recepcion=ahora - timedelta(hours=6),
            primera_atencion=ahora - timedelta(hours=4),
            estado=Caso.ESTADO_EN_REVISION,
        )
        for idx in range(3):
            AnalisisPreliminar.objects.create(
                caso=self.caso_amenaza,
                origen=AnalisisPreliminar.ORIGEN_REGLAS,
                estado=AnalisisPreliminar.ESTADO_COMPLETADO,
                explicacion=f'Intento {idx}',
            )
            AporteAntecedente.objects.create(
                caso=self.caso_amenaza,
                autor=self.colaborador,
                contenido=f'Aporte adicional {idx}',
            )
        Resolucion.objects.create(
            caso=self.caso_amenaza,
            analista=self.analista,
            conclusion=Resolucion.CONCLUSION_AMENAZA,
            fundamento='Confirmado como phishing.',
            recomendaciones='Bloquear dominio.',
            fecha=ahora - timedelta(hours=2),
        )
        self.caso_amenaza.estado = Caso.ESTADO_CERRADO
        self.caso_amenaza.fecha_cierre = ahora - timedelta(hours=2)
        self.caso_amenaza.save()

        # Caso 2: Cerrado como Información insuficiente + vinculado a caso_amenaza
        self.caso_insuficiente = Caso.objects.create(
            autor=self.colaborador,
            area_reporte=self.area_ops,
            caso_anterior=self.caso_amenaza,
            contenido_original='OTRO_TEXTO_CONFIDENCIAL_777',
            remitente='desconocido@externo.test',
            asunto='ASUNTO_SIN_CONTEXTO_777',
            fecha_recepcion=ahora - timedelta(hours=4),
            primera_atencion=ahora - timedelta(hours=3),
            estado=Caso.ESTADO_EN_REVISION,
        )
        Resolucion.objects.create(
            caso=self.caso_insuficiente,
            analista=self.analista,
            conclusion=Resolucion.CONCLUSION_INSUFICIENTE,
            fundamento='Faltan encabezados.',
            recomendaciones='Solicitar correo original.',
            fecha=ahora - timedelta(hours=1),
        )
        self.caso_insuficiente.estado = Caso.ESTADO_CERRADO
        self.caso_insuficiente.fecha_cierre = ahora - timedelta(hours=1)
        self.caso_insuficiente.save()

        # Caso 3: Abierto en TI (sin cerrar)
        self.caso_abierto = Caso.objects.create(
            autor=self.analista,
            area_reporte=self.area_ti,
            contenido_original='CONTENIDO_ABIERTO_TI_666',
            remitente='externo@otro.test',
            asunto='ASUNTO_TI_666',
            fecha_recepcion=ahora - timedelta(hours=1),
            estado=Caso.ESTADO_RECIBIDO,
        )

        self.client = Client()

    def test_cp18_rbac_exactitud_metricas_sin_duplicacion_y_area_vacia(self):
        """CP18: 403 a Colaborador/Analista, 200 a Gerencia/Superadmin, métricas exactas y área vacía."""
        url_panel = reverse('casos:indicadores')

        # Colaborador -> 403
        self.client.login(username=self.colaborador.email, password='Password123!')
        self.assertEqual(self.client.get(url_panel).status_code, 403)
        self.client.logout()

        # Analista sin permiso casos.indicadores -> 403
        self.client.login(username=self.analista.email, password='Password123!')
        self.assertEqual(self.client.get(url_panel).status_code, 403)
        self.client.logout()

        # Superadmin -> 200
        self.client.login(username=self.superadmin.email, password='Password123!')
        self.assertEqual(self.client.get(url_panel).status_code, 200)
        self.client.logout()

        # Gerencia -> 200 y validación de métricas
        self.client.login(username=self.gerencia.email, password='Password123!')
        resp = self.client.get(url_panel)
        self.assertEqual(resp.status_code, 200)

        datos = obtener_indicadores()
        self.assertEqual(datos['total_reportes'], 3)
        self.assertEqual(datos['cerrados_total'], 2)
        self.assertEqual(datos['revisiones_vinculadas'], 1)
        self.assertEqual(datos['conclusiones']['amenaza_confirmada']['cantidad'], 1)
        self.assertEqual(datos['conclusiones']['amenaza_confirmada']['porcentaje'], 50.0)
        self.assertEqual(datos['conclusiones']['descartado']['cantidad'], 0)
        self.assertEqual(datos['conclusiones']['informacion_insuficiente']['cantidad'], 1)
        self.assertEqual(datos['conclusiones']['informacion_insuficiente']['porcentaje'], 50.0)
        self.assertFalse(datos['sin_datos'])
        self.assertNotEqual(datos['promedio_primera_atencion'], 'Sin datos')
        self.assertNotEqual(datos['promedio_resolucion'], 'Sin datos')

        # Verifica que no se duplicó el área Operaciones pese a 3 análisis y 3 aportes
        mapa_areas = {item['area']: item['total'] for item in datos['reportes_por_area']}
        self.assertEqual(mapa_areas['Operaciones'], 2)
        self.assertEqual(mapa_areas['TI y Ciberseguridad'], 1)

        # Filtro sobre área vacía -> 0 y "Sin datos"
        resp_vacia = self.client.get(url_panel, {'area': str(self.area_vacia.pk)})
        self.assertEqual(resp_vacia.status_code, 200)
        self.assertContains(resp_vacia, 'Sin datos')

        datos_vacios = obtener_indicadores(area_id=self.area_vacia.pk)
        self.assertTrue(datos_vacios['sin_datos'])
        self.assertEqual(datos_vacios['total_reportes'], 0)
        self.assertEqual(datos_vacios['cerrados_total'], 0)
        self.assertEqual(datos_vacios['promedio_primera_atencion'], 'Sin datos')
        self.assertEqual(datos_vacios['promedio_resolucion'], 'Sin datos')

    def test_cp19_exportaciones_csv_y_pdf_respetan_filtros_sin_pii_y_auditan(self):
        """CP19: CSV y PDF respetan filtros, excluyen PII/correos y registran EventoAuditoria."""
        url_csv = reverse('casos:exportar_indicadores_csv')
        url_pdf = reverse('casos:exportar_indicadores_pdf')

        # Colaborador bloqueado en exportaciones (403)
        self.client.login(username=self.colaborador.email, password='Password123!')
        self.assertEqual(self.client.get(url_csv).status_code, 403)
        self.assertEqual(self.client.get(url_pdf).status_code, 403)
        self.client.logout()

        # Gerencia descarga CSV y PDF filtrando por Operaciones
        self.client.login(username=self.gerencia.email, password='Password123!')
        filtros = {'area': str(self.area_ops.pk)}

        datos_prohibidos = [
            'TEXTO_SENSIBLE_CORREO_PHISHING_UNICO_999',
            'atacante.unico@phish-externo.test',
            'ASUNTO_CONFIDENCIAL_BANCO_888',
            'Juan Privado Confidencial',
            'secreto.colab@solucioneslogisticas.cl',
            'OTRO_TEXTO_CONFIDENCIAL_777',
        ]

        # 1) CSV
        resp_csv = self.client.get(url_csv, filtros)
        self.assertEqual(resp_csv.status_code, 200)
        self.assertIn('text/csv', resp_csv['Content-Type'])
        contenido_csv = resp_csv.content.decode('utf-8-sig')
        self.assertIn('Operaciones', contenido_csv)
        self.assertIn('Total de reportes,2', contenido_csv)
        self.assertIn('Información insuficiente,1,50.0%', contenido_csv)
        for prohibido in datos_prohibidos:
            self.assertNotIn(prohibido, contenido_csv)

        self.assertTrue(
            EventoAuditoria.objects.filter(
                actor=self.gerencia,
                accion='EXPORTACION_CSV',
                tipo_entidad='Indicadores',
            ).exists()
        )

        # 2) PDF
        resp_pdf = self.client.get(url_pdf, filtros)
        self.assertEqual(resp_pdf.status_code, 200)
        self.assertEqual(resp_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(resp_pdf.content.startswith(b'%PDF'))
        for prohibido in datos_prohibidos:
            self.assertNotIn(prohibido.encode('utf-8'), resp_pdf.content)

        self.assertTrue(
            EventoAuditoria.objects.filter(
                actor=self.gerencia,
                accion='EXPORTACION_PDF',
                tipo_entidad='Indicadores',
            ).exists()
        )

    def test_bandeja_filtra_por_area_y_navegacion_por_rol_es_visible(self):
        """Verifica filtro por area_reporte en bandeja_casos y enlaces de menú/inicio por rol."""
        self.client.login(username=self.analista.email, password='Password123!')
        resp_bandeja = self.client.get(
            reverse('casos:bandeja_casos'),
            {'area': str(self.area_ti.pk)},
        )
        self.assertEqual(resp_bandeja.status_code, 200)
        self.assertContains(resp_bandeja, self.caso_abierto.codigo)
        self.assertNotContains(resp_bandeja, self.caso_amenaza.codigo)
        self.assertContains(resp_bandeja, 'Bandeja de atención')
        self.client.logout()

        self.client.login(username=self.gerencia.email, password='Password123!')
        resp_inicio_ger = self.client.get(reverse('cuentas:inicio'))
        self.assertEqual(resp_inicio_ger.status_code, 200)
        self.assertContains(resp_inicio_ger, reverse('casos:indicadores'))
        self.client.logout()

        self.client.login(username=self.superadmin.email, password='Password123!')
        resp_inicio_sup = self.client.get(reverse('cuentas:inicio'))
        self.assertEqual(resp_inicio_sup.status_code, 200)
        self.assertContains(resp_inicio_sup, 'Administración')
        self.assertContains(resp_inicio_sup, reverse('casos:indicadores'))

