"""Pruebas de conservación (12m/24m/5a), auditoría íntegra y respaldos cifrados (CP20–CP22)."""

import hashlib
import io
import os
import tempfile
import time
from datetime import timedelta
from pathlib import Path

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from casos.models import Caso, EnlaceDetectado, Resolucion
from cuentas.models import Area, EventoAuditoria, Usuario
from integraciones.management.commands.aplicar_conservacion import MARCADOR_PURGA_24M
from integraciones.models import EstadisticaAnonima, ExcepcionConservacion, OperacionRespaldo


class ConservacionRespaldosAuditoriaTests(TestCase):
    """Cubre CP20 (conservación y excepción), CP21 (auditoría sin PII/secretos) y CP22 (respaldo/restauración)."""

    def setUp(self):
        self.area = Area.objects.create(nombre='Operaciones', activa=True)
        self.superadmin = Usuario.objects.create_user(
            email='admin.cons@solucioneslogisticas.cl',
            nombre='Superadmin Conservación',
            password='SuperSecretPassword123!',
            area=self.area,
            rol_principal=Usuario.ROL_SUPERADMIN,
            identidad_verificada=True,
            is_active=True,
        )
        self.colaborador = Usuario.objects.create_user(
            email='colab.cons@solucioneslogisticas.cl',
            nombre='Colaborador Conservación',
            password='ColabSecretPassword123!',
            area=self.area,
            rol_principal=Usuario.ROL_COLABORADOR,
            identidad_verificada=True,
            is_active=True,
        )

    def _crear_caso_cerrado(self, fecha_cierre, contenido, remitente, asunto):
        caso = Caso.objects.create(
            autor=self.colaborador,
            area_reporte=self.area,
            contenido_original=contenido,
            remitente=remitente,
            asunto=asunto,
            motivo_sospecha='Motivo sensible original',
            fecha_recepcion=fecha_cierre - timedelta(hours=5),
            estado=Caso.ESTADO_EN_REVISION,
        )
        EnlaceDetectado.objects.create(
            caso=caso,
            direccion='http://phish-antiguo.example/login',
            procedencia=EnlaceDetectado.PROCEDENCIA_CUERPO,
        )
        Resolucion.objects.create(
            caso=caso,
            analista=self.superadmin,
            conclusion=Resolucion.CONCLUSION_AMENAZA,
            fundamento='Caso confirmado en revisión histórica.',
            recomendaciones='Mantener bloqueo.',
            fecha=fecha_cierre,
        )
        caso.estado = Caso.ESTADO_CERRADO
        caso.fecha_cierre = fecha_cierre
        caso.save()
        return caso

    def test_cp20_y_cp21_aplicar_conservacion_con_excepcion_y_auditoria_sin_fugas(self):
        """CP20 + CP21: Purga >24m normal, conserva excepción vigente, crea EstadisticaAnonima y preserva EventoAuditoria sin secretos."""
        fecha_base = timezone.now()
        fecha_hace_18m = fecha_base - timedelta(days=540)
        fecha_hace_26m = fecha_base - timedelta(days=790)

        caso_18m = self._crear_caso_cerrado(
            fecha_cierre=fecha_hace_18m,
            contenido='CORREO_ARCHIVO_18M_SENSIBLE',
            remitente='alerta18@externo.test',
            asunto='Asunto 18m',
        )
        caso_purgable = self._crear_caso_cerrado(
            fecha_cierre=fecha_hace_26m,
            contenido='CONTENIDO_COMPLETO_CORREO_PURGABLE_CONFIDENCIAL_XYZ',
            remitente='atacante26@externo.test',
            asunto='Asunto purgable 26m',
        )
        caso_protegido = self._crear_caso_cerrado(
            fecha_cierre=fecha_hace_26m,
            contenido='CONTENIDO_PROTEGIDO_POR_EXCEPCION_LEGAL_ABC',
            remitente='evidencia@externo.test',
            asunto='Asunto protegido por excepción',
        )

        # Evento previo de auditoría sobre el caso purgable (debe permanecer tras la purga)
        EventoAuditoria.objects.create(
            actor=self.colaborador,
            accion='CASO_CREADO',
            tipo_entidad='Caso',
            id_entidad_ref=str(caso_purgable.pk),
            detalle_tecnico=f'codigo={caso_purgable.codigo}',
        )

        excepcion = ExcepcionConservacion.objects.create(
            caso=caso_protegido,
            autorizador=self.superadmin,
            motivo='Investigación legal vigente en curso.',
            inicio=fecha_hace_26m,
            fin=None,
        )
        self.assertTrue(excepcion.esta_vigente(referencia_temporal=fecha_base))

        salida = io.StringIO()
        call_command(
            'aplicar_conservacion',
            fecha_referencia=timezone.localtime(fecha_base).date().isoformat(),
            stdout=salida,
        )

        # 1) Caso 18m: archivado pero íntegro
        caso_18m.refresh_from_db()
        self.assertEqual(caso_18m.contenido_original, 'CORREO_ARCHIVO_18M_SENSIBLE')
        self.assertTrue(
            EventoAuditoria.objects.filter(
                accion='CASO_ARCHIVADO_12M',
                tipo_entidad='Caso',
                id_entidad_ref=str(caso_18m.pk),
            ).exists()
        )

        # 2) Caso >24m sin excepción: purgado/anonimizado y consolidado en EstadisticaAnonima
        caso_purgable.refresh_from_db()
        self.assertEqual(caso_purgable.contenido_original, MARCADOR_PURGA_24M)
        self.assertEqual(caso_purgable.remitente, '')
        self.assertEqual(caso_purgable.asunto, '')
        self.assertEqual(caso_purgable.motivo_sospecha, '')
        self.assertFalse(caso_purgable.enlaces_detectados.exists())

        self.assertEqual(EstadisticaAnonima.objects.count(), 1)
        est = EstadisticaAnonima.objects.first()
        self.assertEqual(est.categoria_indicador, 'PURGA_CONSERVACION_24M')
        self.assertEqual(est.dimensiones['area'], 'Operaciones')
        self.assertEqual(est.valores_agregados['casos_purgados'], 1)
        self.assertEqual(est.valores_agregados['enlaces_eliminados'], 1)

        # 3) Caso >24m con ExcepcionConservacion vigente: conservado íntegro
        caso_protegido.refresh_from_db()
        self.assertEqual(
            caso_protegido.contenido_original,
            'CONTENIDO_PROTEGIDO_POR_EXCEPCION_LEGAL_ABC',
        )
        self.assertEqual(caso_protegido.remitente, 'evidencia@externo.test')
        self.assertTrue(caso_protegido.enlaces_detectados.exists())

        # 4) CP21: EventoAuditoria conserva registros previos y de purga sin exponer contenido ni secretos
        eventos_purgable = EventoAuditoria.objects.filter(
            tipo_entidad='Caso',
            id_entidad_ref=str(caso_purgable.pk),
        )
        acciones = set(eventos_purgable.values_list('accion', flat=True))
        self.assertIn('CASO_CREADO', acciones)
        self.assertIn('PURGA_CASOS', acciones)

        for ev in EventoAuditoria.objects.all():
            detalle = ev.detalle_tecnico
            self.assertNotIn('CONTENIDO_COMPLETO_CORREO_PURGABLE_CONFIDENCIAL_XYZ', detalle)
            self.assertNotIn('SuperSecretPassword123!', detalle)
            self.assertNotIn('ColabSecretPassword123!', detalle)

    def test_cp22_respaldo_cifrado_restauracion_y_deteccion_archivo_alterado(self):
        """CP22: Cifrado Fernet real, SHA-256, rotación >30d, restauración y detección de alteración."""
        clave_fernet = Fernet.generate_key().decode('utf-8')

        with tempfile.TemporaryDirectory() as tmp_dir:
            ruta_tmp = Path(tmp_dir)
            # Crear archivo obsoleto (>30 días) para verificar rotación automática
            obsoleto = ruta_tmp / 'respaldo_viejo.sql.enc'
            obsoleto.write_bytes(b'copia-antigua')
            hace_40_dias = time.time() - (40 * 86400)
            os.utime(obsoleto, (hace_40_dias, hace_40_dias))

            with override_settings(
                BACKUP_DIR=ruta_tmp,
                BACKUP_ENCRYPTION_KEY=clave_fernet,
            ):
                # 1) Ejecutar respaldo simulado cifrado
                out_respaldo = io.StringIO()
                call_command(
                    'ejecutar_respaldo',
                    simular=True,
                    backup_dir=str(ruta_tmp),
                    stdout=out_respaldo,
                )
                salida_texto = out_respaldo.getvalue()
                ruta_enc = None
                sha_reportado = None
                for linea in salida_texto.splitlines():
                    if linea.startswith('RESPALDO_ARCHIVO='):
                        ruta_enc = Path(linea.split('=', 1)[1].strip())
                    elif linea.startswith('SHA256='):
                        sha_reportado = linea.split('=', 1)[1].strip()

                self.assertIsNotNone(ruta_enc)
                self.assertTrue(ruta_enc.is_file())
                self.assertFalse(obsoleto.exists())

                # Verificar cifrado real (no contiene texto plano)
                bytes_disco = ruta_enc.read_bytes()
                self.assertNotIn(b'PHISHGUARD_RESPALDO_SIMULADO', bytes_disco)
                self.assertNotIn(b'SELECT 1;', bytes_disco)

                # Verificar checksum SHA-256
                self.assertEqual(hashlib.sha256(bytes_disco).hexdigest(), sha_reportado)

                op_respaldo = OperacionRespaldo.objects.filter(
                    tipo=OperacionRespaldo.TIPO_RESPALDO,
                    resultado=OperacionRespaldo.RESULTADO_EXITOSO,
                ).first()
                self.assertIsNotNone(op_respaldo)

                # 2) Restaurar respaldo íntegro
                out_restore = io.StringIO()
                call_command(
                    'restaurar_respaldo',
                    archivo=str(ruta_enc),
                    db_destino='phishguard_db_restore_test',
                    simular=True,
                    stdout=out_restore,
                )
                op_restore = OperacionRespaldo.objects.filter(
                    tipo=OperacionRespaldo.TIPO_RESTAURACION,
                    resultado=OperacionRespaldo.RESULTADO_EXITOSO,
                ).first()
                self.assertIsNotNone(op_restore)

                # 3) Alterar archivo en disco y verificar detección de falla de integridad SHA-256
                ruta_enc.write_bytes(bytes_disco + b'ALTERADO')
                with self.assertRaises(CommandError):
                    call_command(
                        'restaurar_respaldo',
                        archivo=str(ruta_enc),
                        db_destino='phishguard_db_restore_test',
                        simular=True,
                    )

                op_fallida = OperacionRespaldo.objects.filter(
                    tipo=OperacionRespaldo.TIPO_RESTAURACION,
                    resultado=OperacionRespaldo.RESULTADO_FALLIDO,
                ).first()
                self.assertIsNotNone(op_fallida)
                self.assertIn('SHA-256', op_fallida.incidencia)
