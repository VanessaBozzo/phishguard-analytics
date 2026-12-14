"""Comando de gestión para respaldos cifrados con Fernet, SHA-256 y rotación 30 días (RF18 / CP22)."""

import hashlib
import os
import subprocess
import time as time_module
from pathlib import Path

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from cuentas.models import EventoAuditoria
from integraciones.models import OperacionRespaldo


class Command(BaseCommand):
    help = (
        'Ejecuta respaldo de PostgreSQL (pg_dump), cifra con Fernet (BACKUP_ENCRYPTION_KEY), '
        'genera checksum SHA-256, depura copias >30 días y registra OperacionRespaldo.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--simular',
            action='store_true',
            help='Genera un volcado simulado para pruebas unitarias sin invocar pg_dump.',
        )
        parser.add_argument(
            '--backup-dir',
            type=str,
            default=None,
            help='Directorio de salida (por defecto settings.BACKUP_DIR).',
        )
        parser.add_argument(
            '--dias-retencion',
            type=int,
            default=30,
            help='Días máximos de conservación de copias locales (por defecto 30).',
        )

    def _registrar_fallo(self, inicio, referencia, mensaje):
        op = OperacionRespaldo.objects.create(
            ejecutor=None,
            tipo=OperacionRespaldo.TIPO_RESPALDO,
            inicio=inicio,
            termino=timezone.now(),
            resultado=OperacionRespaldo.RESULTADO_FALLIDO,
            referencia_copia=referencia,
            incidencia=mensaje[:500],
        )
        EventoAuditoria.objects.create(
            actor=None,
            accion='RESPALDO_FALLIDO',
            tipo_entidad='OperacionRespaldo',
            id_entidad_ref=str(op.pk),
            detalle_tecnico=f'resultado=Fallido; incidencia={mensaje[:250]}',
        )

    def handle(self, *args, **options):
        inicio = timezone.now()
        simular = bool(options.get('simular'))
        dias_retencion = int(options.get('dias_retencion') or 30)
        backup_dir = Path(options.get('backup_dir') or settings.BACKUP_DIR)
        backup_dir.mkdir(parents=True, exist_ok=True)

        clave_cifrado = (getattr(settings, 'BACKUP_ENCRYPTION_KEY', '') or '').strip()
        if not clave_cifrado:
            msg = 'BACKUP_ENCRYPTION_KEY no configurada en el entorno.'
            self._registrar_fallo(inicio, '', msg)
            raise CommandError(msg)

        try:
            fernet = Fernet(clave_cifrado.encode('utf-8'))
        except Exception as exc:
            msg = 'BACKUP_ENCRYPTION_KEY inválida para Fernet.'
            self._registrar_fallo(inicio, '', msg)
            raise CommandError(msg) from exc

        db_cfg = settings.DATABASES['default']
        db_name = db_cfg.get('NAME') or 'phishguard_db'
        db_user = db_cfg.get('USER') or 'postgres'
        db_password = db_cfg.get('PASSWORD') or ''
        db_host = db_cfg.get('HOST') or '127.0.0.1'
        db_port = str(db_cfg.get('PORT') or '5432')

        marca = timezone.localtime(inicio).strftime('%Y%m%d_%H%M%S_%f')
        ruta_enc = backup_dir / f'respaldo_{db_name}_{marca}.sql.enc'
        ruta_sha = Path(f'{ruta_enc}.sha256')

        if simular:
            datos_planos = (
                f'-- PHISHGUARD_RESPALDO_SIMULADO db={db_name} fecha={inicio.isoformat()}\n'
                'BEGIN;\nSELECT 1;\nCOMMIT;\n'
            ).encode('utf-8')
        else:
            env_sub = os.environ.copy()
            env_sub['PGPASSWORD'] = str(db_password)
            try:
                proc = subprocess.run(
                    ['pg_dump', '-h', db_host, '-p', db_port, '-U', db_user, db_name],
                    env=env_sub,
                    capture_output=True,
                    check=False,
                )
            except FileNotFoundError as exc:
                msg = 'pg_dump no se encuentra instalado o disponible en PATH.'
                self._registrar_fallo(inicio, str(ruta_enc), msg)
                raise CommandError(msg) from exc

            if proc.returncode != 0:
                err = (proc.stderr or b'Error desconocido en pg_dump').decode('utf-8', errors='replace')
                msg = f'pg_dump finalizó con código {proc.returncode}: {err[:250]}'
                self._registrar_fallo(inicio, str(ruta_enc), msg)
                raise CommandError(msg)
            datos_planos = proc.stdout

        datos_cifrados = fernet.encrypt(datos_planos)
        ruta_enc.write_bytes(datos_cifrados)

        digest = hashlib.sha256(datos_cifrados).hexdigest()
        ruta_sha.write_text(f'{digest}  {ruta_enc.name}\n', encoding='utf-8')

        # Rotación: eliminar respaldos con antigüedad superior a dias_retencion
        depurados = 0
        limite_epoch = time_module.time() - (dias_retencion * 86400)
        for archivo in backup_dir.iterdir():
            if not archivo.is_file():
                continue
            if archivo == ruta_enc or archivo == ruta_sha:
                continue
            if archivo.name.endswith('.enc') or archivo.name.endswith('.sha256'):
                if archivo.stat().st_mtime < limite_epoch:
                    archivo.unlink(missing_ok=True)
                    depurados += 1

        op = OperacionRespaldo.objects.create(
            ejecutor=None,
            tipo=OperacionRespaldo.TIPO_RESPALDO,
            inicio=inicio,
            termino=timezone.now(),
            resultado=OperacionRespaldo.RESULTADO_EXITOSO,
            referencia_copia=str(ruta_enc),
            incidencia='',
        )
        EventoAuditoria.objects.create(
            actor=None,
            accion='RESPALDO_EJECUTADO',
            tipo_entidad='OperacionRespaldo',
            id_entidad_ref=str(op.pk),
            detalle_tecnico=(
                f'archivo={ruta_enc.name}; sha256={digest}; '
                f'depurados={depurados}; simulado={simular}'
            ),
        )

        self.stdout.write(f'RESPALDO_ARCHIVO={ruta_enc}')
        self.stdout.write(f'SHA256={digest}')
        self.stdout.write(
            self.style.SUCCESS(
                f'Respaldo cifrado completado: {ruta_enc.name} (depurados={depurados}).'
            )
        )
