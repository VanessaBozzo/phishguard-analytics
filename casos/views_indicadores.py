"""Vistas del panel de indicadores gerenciales (UI07) y exportaciones CSV/PDF anonimizadas."""

import csv
import io
from functools import wraps
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import cache_control
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from cuentas.models import Area, EventoAuditoria, Usuario
from cuentas.views import revocar_habilitaciones_vencidas

from .services_indicadores import obtener_indicadores


def _puede_ver_indicadores(usuario) -> bool:
    """Verifica acceso a indicadores para Gerencia, Superadmin o permiso casos.indicadores."""
    if not usuario or not getattr(usuario, 'is_authenticated', False):
        return False
    if not usuario.is_active or not getattr(usuario, 'identidad_verificada', False):
        return False
    return (
        usuario.tiene_rol_vigente(Usuario.ROL_GERENCIA)
        or usuario.tiene_rol_vigente(Usuario.ROL_SUPERADMIN)
        or usuario.tiene_permiso('casos.indicadores')
    )


def _requiere_indicadores(vista_func):
    @wraps(vista_func)
    @login_required
    @cache_control(no_cache=True, must_revalidate=True, no_store=True)
    def _wrapped(request, *args, **kwargs):
        revocar_habilitaciones_vencidas()
        if not _puede_ver_indicadores(request.user):
            raise PermissionDenied('No tienes permiso para acceder al panel de indicadores.')
        return vista_func(request, *args, **kwargs)

    return _wrapped


def _extraer_filtros(request) -> dict:
    fecha_inicio = (request.GET.get('fecha_inicio') or '').strip()
    fecha_fin = (request.GET.get('fecha_fin') or '').strip()
    area_id = (request.GET.get('area') or '').strip()

    area_obj = None
    if area_id.isdigit():
        area_obj = Area.objects.filter(pk=int(area_id)).first()

    params_activos = {}
    if fecha_inicio:
        params_activos['fecha_inicio'] = fecha_inicio
    if fecha_fin:
        params_activos['fecha_fin'] = fecha_fin
    if area_id:
        params_activos['area'] = area_id

    return {
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'area': area_id,
        'area_nombre': area_obj.nombre if area_obj else 'Todas las áreas',
        'query_string': urlencode(params_activos),
    }


def _registrar_auditoria_exportacion(usuario, accion: str, filtros: dict, total_reportes: int):
    EventoAuditoria.objects.create(
        actor=usuario if getattr(usuario, 'is_authenticated', False) else None,
        accion=accion,
        tipo_entidad='Indicadores',
        id_entidad_ref=filtros['area'] or 'todas',
        detalle_tecnico=(
            f"fecha_inicio={filtros['fecha_inicio'] or 'N/A'}; "
            f"fecha_fin={filtros['fecha_fin'] or 'N/A'}; "
            f"area={filtros['area_nombre']}; "
            f"total_reportes={total_reportes}"
        ),
    )


@_requiere_indicadores
def panel_indicadores(request):
    """Vista UI07: Panel gerencial con filtros, KPIs agregados y gráficos Chart.js."""
    filtros = _extraer_filtros(request)
    indicadores = obtener_indicadores(
        fecha_inicio=filtros['fecha_inicio'] or None,
        fecha_fin=filtros['fecha_fin'] or None,
        area_id=filtros['area'] or None,
    )
    areas = Area.objects.filter(activa=True).order_by('nombre')

    concl = indicadores['conclusiones']
    chart_data = {
        'sin_datos': indicadores['sin_datos'],
        'cerrados_total': indicadores['cerrados_total'],
        'conclusiones_labels': [
            concl['amenaza_confirmada']['etiqueta'],
            concl['descartado']['etiqueta'],
            concl['informacion_insuficiente']['etiqueta'],
        ],
        'conclusiones_values': [
            concl['amenaza_confirmada']['cantidad'],
            concl['descartado']['cantidad'],
            concl['informacion_insuficiente']['cantidad'],
        ],
        'areas_labels': [item['area'] for item in indicadores['reportes_por_area']],
        'areas_values': [item['total'] for item in indicadores['reportes_por_area']],
    }

    return render(
        request,
        'casos/indicadores.html',
        {
            'indicadores': indicadores,
            'areas': areas,
            'filtros': filtros,
            'chart_data': chart_data,
            'puede_ver_indicadores': True,
        },
    )


@_requiere_indicadores
def exportar_indicadores_csv(request):
    """Exporta indicadores agregados en CSV (UTF-8 con BOM), libre de PII y contenido de correos."""
    filtros = _extraer_filtros(request)
    indicadores = obtener_indicadores(
        fecha_inicio=filtros['fecha_inicio'] or None,
        fecha_fin=filtros['fecha_fin'] or None,
        area_id=filtros['area'] or None,
    )

    _registrar_auditoria_exportacion(
        request.user,
        accion='EXPORTACION_CSV',
        filtros=filtros,
        total_reportes=indicadores['total_reportes'],
    )

    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = 'attachment; filename="indicadores_phishguard.csv"'

    writer = csv.writer(response)
    writer.writerow(['PhishGuard Analytics - Reporte de Indicadores Agregados (Ley 21.719)'])
    writer.writerow(['Generado', timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M')])
    writer.writerow(['Filtro Fecha Inicio', filtros['fecha_inicio'] or 'Sin límite'])
    writer.writerow(['Filtro Fecha Fin', filtros['fecha_fin'] or 'Sin límite'])
    writer.writerow(['Filtro Área', filtros['area_nombre']])
    writer.writerow([])

    writer.writerow(['Métrica', 'Valor'])
    writer.writerow(['Total de reportes', indicadores['total_reportes']])
    writer.writerow(['Casos cerrados', indicadores['cerrados_total']])
    writer.writerow(['Primera atención promedio', indicadores['promedio_primera_atencion']])
    writer.writerow(['Resolución promedio', indicadores['promedio_resolucion']])
    writer.writerow(['Revisiones vinculadas', indicadores['revisiones_vinculadas']])
    writer.writerow([])

    writer.writerow(['Conclusión', 'Cantidad', 'Porcentaje sobre cerrados (%)'])
    for clave in ('amenaza_confirmada', 'descartado', 'informacion_insuficiente'):
        dato = indicadores['conclusiones'][clave]
        writer.writerow([dato['etiqueta'], dato['cantidad'], f"{dato['porcentaje']:.1f}%"])
    writer.writerow([])

    writer.writerow(['Área', 'Total de reportes'])
    if indicadores['reportes_por_area']:
        for fila in indicadores['reportes_por_area']:
            writer.writerow([fila['area'], fila['total']])
    else:
        writer.writerow(['Sin datos', 0])

    return response


@_requiere_indicadores
def exportar_indicadores_pdf(request):
    """Exporta indicadores agregados en PDF con ReportLab, libre de PII y contenido de correos."""
    filtros = _extraer_filtros(request)
    indicadores = obtener_indicadores(
        fecha_inicio=filtros['fecha_inicio'] or None,
        fecha_fin=filtros['fecha_fin'] or None,
        area_id=filtros['area'] or None,
    )

    _registrar_auditoria_exportacion(
        request.user,
        accion='EXPORTACION_PDF',
        filtros=filtros,
        total_reportes=indicadores['total_reportes'],
    )

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        title='Indicadores PhishGuard Analytics',
    )

    styles = getSampleStyleSheet()
    estilo_titulo = ParagraphStyle(
        'PGTitle',
        parent=styles['Heading1'],
        fontSize=15,
        textColor=colors.HexColor('#0F4C5C'),
        spaceAfter=6,
    )
    estilo_subtitulo = ParagraphStyle(
        'PGSub',
        parent=styles['Heading2'],
        fontSize=11,
        textColor=colors.HexColor('#0F4C5C'),
        spaceBefore=12,
        spaceAfter=6,
    )
    estilo_normal = styles['Normal']
    estilo_nota = ParagraphStyle(
        'PGNote',
        parent=styles['Normal'],
        fontSize=8.5,
        textColor=colors.HexColor('#4B5563'),
        spaceBefore=14,
    )

    color_header = colors.HexColor('#0F4C5C')
    color_borde = colors.HexColor('#CBD5E1')
    color_zebra = colors.HexColor('#F8FAFC')

    def _estilo_tabla():
        return TableStyle(
            [
                ('BACKGROUND', (0, 0), (-1, 0), color_header),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 9.5),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, color_zebra]),
                ('GRID', (0, 0), (-1, -1), 0.5, color_borde),
                ('LEFTPADDING', (0, 0), (-1, -1), 8),
                ('RIGHTPADDING', (0, 0), (-1, -1), 8),
                ('TOPPADDING', (0, 0), (-1, -1), 5),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ]
        )

    elementos = [
        Paragraph('PhishGuard Analytics — Panel de Indicadores Gerenciales', estilo_titulo),
        Paragraph(
            f"Generado: {timezone.localtime(timezone.now()).strftime('%d-%m-%Y %H:%M')} | "
            f"Período: {filtros['fecha_inicio'] or 'Inicio'} a {filtros['fecha_fin'] or 'Hoy'} | "
            f"Área: {filtros['area_nombre']}",
            estilo_normal,
        ),
        Spacer(1, 10),
        Paragraph('1. Resumen de KPIs', estilo_subtitulo),
    ]

    tabla_kpi = Table(
        [
            ['Indicador', 'Valor'],
            ['Total de reportes', str(indicadores['total_reportes'])],
            ['Casos cerrados', str(indicadores['cerrados_total'])],
            ['Primera atención promedio', indicadores['promedio_primera_atencion']],
            ['Resolución promedio', indicadores['promedio_resolucion']],
            ['Revisiones vinculadas', str(indicadores['revisiones_vinculadas'])],
        ],
        colWidths=[11 * cm, 6 * cm],
    )
    tabla_kpi.setStyle(_estilo_tabla())
    elementos.append(tabla_kpi)

    elementos.append(Paragraph('2. Distribución de Conclusiones', estilo_subtitulo))
    filas_conclusiones = [['Conclusión', 'Cantidad', '% sobre cerrados']]
    for clave in ('amenaza_confirmada', 'descartado', 'informacion_insuficiente'):
        dato = indicadores['conclusiones'][clave]
        filas_conclusiones.append(
            [dato['etiqueta'], str(dato['cantidad']), f"{dato['porcentaje']:.1f}%"]
        )
    tabla_concl = Table(filas_conclusiones, colWidths=[9 * cm, 4 * cm, 4 * cm])
    tabla_concl.setStyle(_estilo_tabla())
    elementos.append(tabla_concl)

    elementos.append(Paragraph('3. Reportes por Área', estilo_subtitulo))
    filas_areas = [['Área organizacional', 'Total de reportes']]
    if indicadores['reportes_por_area']:
        for fila in indicadores['reportes_por_area']:
            filas_areas.append([fila['area'], str(fila['total'])])
    else:
        filas_areas.append(['Sin datos', '0'])
    tabla_areas = Table(filas_areas, colWidths=[11 * cm, 6 * cm])
    tabla_areas.setStyle(_estilo_tabla())
    elementos.append(tabla_areas)

    elementos.append(
        Paragraph(
            'Nota de privacidad (Ley 21.719 / RNF02): Este documento contiene exclusivamente '
            'métricas estadísticas agregadas y disociadas. No incluye contenidos de correos, '
            'remitentes, asuntos ni datos personales de colaboradores.',
            estilo_nota,
        )
    )

    doc.build(elementos)
    pdf_bytes = buffer.getvalue()
    buffer.close()

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="indicadores_phishguard.pdf"'
    return response
