"""Comando de gestión para restaurar respaldos cifrados validando SHA-256 y conservación (RF18 / CP22)."""

import hashlib
import hmac
import os
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from cuentas.models import EventoAuditoria
from integraciones.models import OperacionRespaldo


class Command(BaseCommand):
    help = (
        'Verifica checksum SHA-256, descifra el respaldo con BACKUP_ENCRYPTION_KEY, '
        'restaura en la base de datos destino, reaplica aplicar_conservacion y registra OperacionRespaldo.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--archivo',
            type=str,
            required=True,
            help='Ruta al archivo de respaldo cifrado (.sql.enc).',
        )
        parser.add_argument(
            '--db-destino',
            type=str,
            default=None,
            help='Nombre de la base de datos de destino (por defecto DATABASES["default"]["NAME"]).',
        )
        parser.add_argument(
            '--simular',
            action='store_true',
            help='Valida checksum y descifrado sin invocar psql externo (para pruebas unitarias).',
        )
        parser.add_argument(
            '--fecha-referencia',
            type=str,
            default=None,
            help='Fecha YYYY-MM-DD opcional reenviada a aplicar_conservacion tras restaurar.',
        )

    def _registrar_fallo(self, inicio, referencia, mensaje):
        op = OperacionRespaldo.objects.create(
            ejecutor=None,
            tipo=OperacionRespaldo.TIPO_RESTAURACION,
            inicio=inicio,
            termino=timezone.now(),
            resultado=OperacionRespaldo.RESULTADO_FALLIDO,
            referencia_copia=referencia,
            incidencia=mensaje[:500],
        )
        EventoAuditoria.objects.create(
            actor=None,
            accion='RESTAURACION_FALLIDA',
            tipo_entidad='OperacionRespaldo',
            id_entidad_ref=str(op.pk),
            detalle_tecnico=f'resultado=Fallido; incidencia={mensaje[:250]}',
        )

    def handle(self, *args, **options):
        inicio = timezone.now()
        ruta_enc = Path(options['archivo'])
        ruta_sha = Path(f'{ruta_enc}.sha256')
        simular = bool(options.get('simular'))
        db_cfg = settings.DATABASES['default']
        db_destino = options.get('db_destino') or db_cfg.get('NAME') or 'phishguard_db'

        if not ruta_enc.is_file():
            msg = f'Archivo de respaldo no encontrado: {ruta_enc.name}'
            self._registrar_fallo(inicio, str(ruta_enc), msg)
            raise CommandError(msg)

        if not ruta_sha.is_file():
            msg = f'Archivo de checksum SHA-256 no encontrado para {ruta_enc.name}.'
            self._registrar_fallo(inicio, str(ruta_enc), msg)
            raise CommandError(msg)

        datos_cifrados = ruta_enc.read_bytes()
        sha_esperado = ruta_sha.read_text(encoding='utf-8').strip().split()[0]
        sha_calculado = hashlib.sha256(datos_cifrados).hexdigest()

        if not hmac.compare_digest(sha_esperado, sha_calculado):
            msg = 'Falla de integridad SHA-256: el archivo de respaldo fue alterado o está corrupto.'
            self._registrar_fallo(inicio, str(ruta_enc), msg)
            raise CommandError(msg)

        clave_cifrado = (getattr(settings, 'BACKUP_ENCRYPTION_KEY', '') or '').strip()
        if not clave_cifrado:
            msg = 'BACKUP_ENCRYPTION_KEY no configurada en el entorno.'
            self._registrar_fallo(inicio, str(ruta_enc), msg)
            raise CommandError(msg)

        try:
            fernet = Fernet(clave_cifrado.encode('utf-8'))
            datos_planos = fernet.decrypt(datos_cifrados)
        except (InvalidToken, ValueError) as exc:
            msg = 'No fue posible descifrar el respaldo con BACKUP_ENCRYPTION_KEY.'
            self._registrar_fallo(inicio, str(ruta_enc), msg)
            raise CommandError(msg) from exc

        if simular:
            # Verifica que el contenido descifrado sea texto SQL válido
            try:
                texto_sql = datos_planos.decode('utf-8')
            except UnicodeDecodeError as exc:
                msg = 'El contenido descifrado del respaldo no es UTF-8 válido.'
                self._registrar_fallo(inicio, str(ruta_enc), msg)
                raise CommandError(msg) from exc
            if not texto_sql.strip():
                msg = 'El respaldo descifrado está vacío.'
                self._registrar_fallo(inicio, str(ruta_enc), msg)
                raise CommandError(msg)
        else:
            db_user = db_cfg.get('USER') or 'postgres'
            db_password = db_cfg.get('PASSWORD') or ''
            db_host = db_cfg.get('HOST') or '127.0.0.1'
            db_port = str(db_cfg.get('PORT') or '5432')

            env_sub = os.environ.copy()
            env_sub['PGPASSWORD'] = str(db_password)
            try:
                proc = subprocess.run(
                    ['psql', '-h', db_host, '-p', db_port, '-U', db_user, '-d', db_destino],
                    input=datos_planos,
                    env=env_sub,
                    capture_output=True,
                    check=False,
                )
            except FileNotFoundError as exc:
                msg = 'psql no se encuentra instalado o disponible en PATH.'
                self._registrar_fallo(inicio, str(ruta_enc), msg)
                raise CommandError(msg) from exc

            if proc.returncode != 0:
                err = (proc.stderr or b'Error desconocido en psql').decode('utf-8', errors='replace')
                msg = f'psql finalizó con código {proc.returncode}: {err[:250]}'
                self._registrar_fallo(inicio, str(ruta_enc), msg)
                raise CommandError(msg)

        # Reaplicar conservación para garantizar que las purgas pendientes se mantengan
        kwargs_cons = {}
        if options.get('fecha_referencia'):
            kwargs_cons['fecha_referencia'] = options['fecha_referencia']
        call_command('aplicar_conservacion', **kwargs_cons)

        op = OperacionRespaldo.objects.create(
            ejecutor=None,
            tipo=OperacionRespaldo.TIPO_RESTAURACION,
            inicio=inicio,
            termino=timezone.now(),
            resultado=OperacionRespaldo.RESULTADO_EXITOSO,
            referencia_copia=str(ruta_enc),
            incidencia='',
        )
        EventoAuditoria.objects.create(
            actor=None,
            accion='RESTAURACION_EJECUTADA',
            tipo_entidad='OperacionRespaldo',
            id_entidad_ref=str(op.pk),
            detalle_tecnico=(
                f'archivo={ruta_enc.name}; db_destino={db_destino}; '
                f'sha256={sha_calculado}; simulado={simular}'
            ),
        )

        self.stdout.write(
            self.style.SUCCESS(
                f'Restauración completada y verificada para {ruta_enc.name} en {db_destino}.'
            )
        )
