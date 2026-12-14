"""Comando de gestión para aplicar políticas de conservación 12m / 24m / 5 años (RF16 / CP20)."""

from datetime import date, datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from casos.models import Caso, Resolucion
from cuentas.models import EventoAuditoria
from integraciones.models import EstadisticaAnonima

MARCADOR_PURGA_24M = '[PURGADO_CONSERVACION_24M]'


class Command(BaseCommand):
    help = (
        'Aplica reglas de conservación: archivo restringido (>12m), purga/anonimización (>24m) '
        'respetando ExcepcionConservacion vigente, y consolidación disociada en EstadisticaAnonima (5a).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--fecha-referencia',
            type=str,
            default=None,
            help='Fecha de referencia controlada en formato YYYY-MM-DD (opcional, por defecto hoy).',
        )

    def _resolver_fecha_referencia(self, fecha_str):
        if not fecha_str:
            return timezone.now()
        try:
            fecha_parsed = date.fromisoformat(fecha_str.strip())
        except ValueError as exc:
            raise CommandError(
                'Formato inválido para --fecha-referencia. Use YYYY-MM-DD.'
            ) from exc
        return timezone.make_aware(
            datetime.combine(fecha_parsed, time(23, 59, 59)),
            timezone.get_current_timezone(),
        )

    def handle(self, *args, **options):
        fecha_ref = self._resolver_fecha_referencia(options.get('fecha_referencia'))
        limite_12m = fecha_ref - timedelta(days=365)
        limite_24m = fecha_ref - timedelta(days=730)

        archivados = 0
        purgados = 0
        conservados_excepcion = 0

        # 1) Casos cerrados con >12 meses y <=24 meses -> evento de archivo restringido
        casos_12m = Caso.objects.filter(
            estado=Caso.ESTADO_CERRADO,
            fecha_cierre__isnull=False,
            fecha_cierre__lt=limite_12m,
            fecha_cierre__gte=limite_24m,
        )
        for caso in casos_12m:
            ya_archivado = EventoAuditoria.objects.filter(
                accion='CASO_ARCHIVADO_12M',
                tipo_entidad='Caso',
                id_entidad_ref=str(caso.pk),
            ).exists()
            if not ya_archivado:
                EventoAuditoria.objects.create(
                    actor=None,
                    accion='CASO_ARCHIVADO_12M',
                    tipo_entidad='Caso',
                    id_entidad_ref=str(caso.pk),
                    detalle_tecnico=(
                        f'codigo={caso.codigo}; '
                        f'fecha_cierre={timezone.localtime(caso.fecha_cierre).date().isoformat()}; '
                        f'referencia={timezone.localtime(fecha_ref).date().isoformat()}'
                    ),
                )
                archivados += 1

        # 2) Casos cerrados con >24 meses -> purga/anonimización salvo ExcepcionConservacion vigente
        casos_24m = (
            Caso.objects.filter(
                estado=Caso.ESTADO_CERRADO,
                fecha_cierre__isnull=False,
                fecha_cierre__lt=limite_24m,
            )
            .exclude(contenido_original=MARCADOR_PURGA_24M)
            .select_related('area_reporte')
        )

        for caso in casos_24m:
            tiene_excepcion = (
                caso.excepciones_conservacion.filter(inicio__lte=fecha_ref)
                .filter(Q(fin__isnull=True) | Q(fin__gt=fecha_ref))
                .exists()
            )
            if tiene_excepcion:
                conservados_excepcion += 1
                continue

            with transaction.atomic():
                resolucion = Resolucion.objects.filter(caso=caso).first()
                conclusion_texto = resolucion.conclusion if resolucion else 'Sin resolución'
                enlaces_eliminados, _ = caso.enlaces_detectados.all().delete()

                periodo = timezone.localtime(caso.fecha_cierre).strftime('%Y-%m')
                horas_resolucion = None
                if caso.fecha_recepcion and caso.fecha_cierre:
                    horas_resolucion = round(
                        max(0.0, (caso.fecha_cierre - caso.fecha_recepcion).total_seconds() / 3600.0),
                        2,
                    )

                EstadisticaAnonima.objects.create(
                    periodo=periodo,
                    categoria_indicador='PURGA_CONSERVACION_24M',
                    dimensiones={
                        'area': caso.area_reporte.nombre if caso.area_reporte_id else 'Sin área',
                        'prioridad': caso.prioridad,
                        'conclusion': conclusion_texto,
                    },
                    valores_agregados={
                        'casos_purgados': 1,
                        'enlaces_eliminados': enlaces_eliminados,
                        'horas_resolucion': horas_resolucion,
                    },
                )

                caso.contenido_original = MARCADOR_PURGA_24M
                caso.remitente = ''
                caso.asunto = ''
                caso.motivo_sospecha = ''
                caso.save(
                    update_fields=[
                        'contenido_original',
                        'remitente',
                        'asunto',
                        'motivo_sospecha',
                    ]
                )

                EventoAuditoria.objects.create(
                    actor=None,
                    accion='PURGA_CASOS',
                    tipo_entidad='Caso',
                    id_entidad_ref=str(caso.pk),
                    detalle_tecnico=(
                        f'codigo={caso.codigo}; periodo={periodo}; '
                        f'enlaces_purgados={enlaces_eliminados}; '
                        f'referencia={timezone.localtime(fecha_ref).date().isoformat()}; '
                        'retencion_estadistica=5a'
                    ),
                )
                purgados += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Conservación aplicada ({timezone.localtime(fecha_ref).date().isoformat()}): '
                f'archivados_12m={archivados}, purgados_24m={purgados}, '
                f'conservados_por_excepcion={conservados_excepcion}.'
            )
        )
