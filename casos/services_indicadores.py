"""Servicios de cálculo de indicadores gerenciales agregados (UI07 / RF13 / RNF02)."""

from datetime import date, datetime, time, timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F
from django.utils import timezone

from .models import Caso, Resolucion


def _parsear_fecha(valor):
    """Convierte str YYYY-MM-DD, date o datetime a objeto date, o retorna None si es inválido."""
    if not valor:
        return None
    if isinstance(valor, datetime):
        return timezone.localtime(valor).date() if timezone.is_aware(valor) else valor.date()
    if isinstance(valor, date):
        return valor
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        return date.fromisoformat(texto)
    except ValueError:
        return None


def _formatear_duracion(duracion) -> str:
    """Formatea un timedelta a texto legible en español; retorna 'Sin datos' si es None."""
    if duracion is None:
        return 'Sin datos'
    total_segundos = max(0, int(duracion.total_seconds()))
    dias, resto = divmod(total_segundos, 86400)
    horas, resto = divmod(resto, 3600)
    minutos, _ = divmod(resto, 60)

    partes = []
    if dias:
        partes.append(f'{dias} d')
    if horas:
        partes.append(f'{horas} h')
    if minutos or not partes:
        partes.append(f'{minutos} min')
    return ' '.join(partes)


def obtener_indicadores(fecha_inicio=None, fecha_fin=None, area_id=None) -> dict:
    """Calcula indicadores agregados sobre Caso sin duplicación por relaciones 1:N.

    Filtra siempre usando Caso.fecha_recepcion y el área histórica Caso.area_reporte_id.
    """
    qs = Caso.objects.all()
    tz_actual = timezone.get_current_timezone()

    fi = _parsear_fecha(fecha_inicio)
    ff = _parsear_fecha(fecha_fin)

    if fi is not None:
        dt_inicio = timezone.make_aware(datetime.combine(fi, time.min), tz_actual)
        qs = qs.filter(fecha_recepcion__gte=dt_inicio)

    if ff is not None:
        dt_fin_exclusivo = timezone.make_aware(
            datetime.combine(ff + timedelta(days=1), time.min),
            tz_actual,
        )
        qs = qs.filter(fecha_recepcion__lt=dt_fin_exclusivo)

    if area_id not in (None, ''):
        try:
            area_pk = int(area_id)
        except (TypeError, ValueError):
            area_pk = None
        if area_pk is not None:
            qs = qs.filter(area_reporte_id=area_pk)

    total_reportes = qs.aggregate(total=Count('id', distinct=True))['total'] or 0
    cerrados_total = (
        qs.filter(estado=Caso.ESTADO_CERRADO).aggregate(total=Count('id', distinct=True))['total']
        or 0
    )
    revisiones_vinculadas = (
        qs.filter(caso_anterior__isnull=False).aggregate(total=Count('id', distinct=True))['total']
        or 0
    )

    # Conteo por conclusión sobre Resolucion (relación 1:1 con Caso, distinct sobre caso_id)
    conteos_raw = (
        Resolucion.objects.filter(caso__in=qs)
        .values('conclusion')
        .annotate(total=Count('caso_id', distinct=True))
    )
    conteos = {fila['conclusion']: fila['total'] for fila in conteos_raw}

    amenaza = conteos.get(Resolucion.CONCLUSION_AMENAZA, 0)
    descartado = conteos.get(Resolucion.CONCLUSION_DESCARTADO, 0)
    insuficiente = conteos.get(Resolucion.CONCLUSION_INSUFICIENTE, 0)

    def _porcentaje(cantidad: int) -> float:
        if cerrados_total <= 0:
            return 0.0
        return round((cantidad / cerrados_total) * 100.0, 1)

    conclusiones = {
        'amenaza_confirmada': {
            'etiqueta': Resolucion.CONCLUSION_AMENAZA,
            'cantidad': amenaza,
            'porcentaje': _porcentaje(amenaza),
        },
        'descartado': {
            'etiqueta': Resolucion.CONCLUSION_DESCARTADO,
            'cantidad': descartado,
            'porcentaje': _porcentaje(descartado),
        },
        'informacion_insuficiente': {
            'etiqueta': Resolucion.CONCLUSION_INSUFICIENTE,
            'cantidad': insuficiente,
            'porcentaje': _porcentaje(insuficiente),
        },
    }

    # Promedio de tiempo a primera atención (solo casos con ambas fechas)
    prom_primera_td = (
        qs.filter(primera_atencion__isnull=False, fecha_recepcion__isnull=False)
        .aggregate(
            promedio=Avg(
                ExpressionWrapper(
                    F('primera_atencion') - F('fecha_recepcion'),
                    output_field=DurationField(),
                )
            )
        )['promedio']
    )

    # Promedio de tiempo de resolución (solo casos cerrados con fecha_cierre)
    prom_resolucion_td = (
        qs.filter(
            estado=Caso.ESTADO_CERRADO,
            fecha_cierre__isnull=False,
            fecha_recepcion__isnull=False,
        )
        .aggregate(
            promedio=Avg(
                ExpressionWrapper(
                    F('fecha_cierre') - F('fecha_recepcion'),
                    output_field=DurationField(),
                )
            )
        )['promedio']
    )

    reportes_por_area_qs = (
        qs.values('area_reporte__nombre')
        .annotate(total=Count('id', distinct=True))
        .order_by('-total', 'area_reporte__nombre')
    )
    reportes_por_area = [
        {
            'area': fila['area_reporte__nombre'] or 'Sin área',
            'total': fila['total'],
        }
        for fila in reportes_por_area_qs
    ]

    return {
        'total_reportes': total_reportes,
        'cerrados_total': cerrados_total,
        'conclusiones': conclusiones,
        'revisiones_vinculadas': revisiones_vinculadas,
        'promedio_primera_atencion': _formatear_duracion(prom_primera_td),
        'promedio_resolucion': _formatear_duracion(prom_resolucion_td),
        'reportes_por_area': reportes_por_area,
        'sin_datos': total_reportes == 0,
    }
