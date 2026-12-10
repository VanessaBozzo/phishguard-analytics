# ==============================================================================
# 1. IMPORTACIONES DE VISTAS DJANGO, MODELOS Y FORMULARIOS DE CASOS
# ==============================================================================
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .forms import (
    AporteAntecedenteForm,
    ReporteCasoForm,
    ResolucionCasoForm,
    SolicitudAntecedenteForm,
)
from .models import (
    AporteAntecedente,
    AsignacionCaso,
    Caso,
    EnlaceDetectado,
    Resolucion,
    SolicitudAntecedente,
)

URL_REGEX = re.compile(r'https?://[^\s<>"\')]+', re.IGNORECASE)


# ==============================================================================
# 2. FUNCIONES AUXILIARES DE PERMISOS Y EXTRACCIÓN DE ENLACES
# ==============================================================================
def _extraer_y_guardar_enlaces(caso, texto):
    if not texto:
        return
    enlaces = []
    vistos = set()
    for match in URL_REGEX.findall(texto):
        limpia = match.rstrip('.,;:')
        if limpia and limpia not in vistos:
            vistos.add(limpia)
            enlaces.append(
                EnlaceDetectado(
                    caso=caso,
                    direccion=limpia,
                    procedencia=EnlaceDetectado.PROCEDENCIA_CUERPO,
                )
            )
    if enlaces:
        EnlaceDetectado.objects.bulk_create(enlaces)


def _puede_gestionar_casos(usuario):
    if getattr(usuario, 'is_superuser', False):
        return False
    if hasattr(usuario, 'tiene_permiso'):
        return usuario.tiene_permiso('casos.bandeja_atencion') or usuario.tiene_permiso('casos.gestionar')
    return False


# ==============================================================================
# 3. VISTAS DE REPORTE, BANDEJA, DETALLE, ANTECEDENTES Y RESOLUCIÓN
# ==============================================================================
@login_required
def crear_reporte(request):
    """Registra un nuevo caso sospechoso y extrae enlaces del contenido ingresado."""
    if request.method == 'POST':
        form = ReporteCasoForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    caso = form.save(commit=False)
                    caso.autor = request.user
                    if getattr(request.user, 'area_id', None):
                        caso.area_reporte = request.user.area
                    caso.save()
                    _extraer_y_guardar_enlaces(caso, caso.contenido_original)
                messages.success(request, f'Reporte registrado con código {caso.codigo}.')
                return redirect('casos:detalle_caso', pk=caso.pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        form = ReporteCasoForm()

    return render(request, 'casos/crear_reporte.html', {'form': form})


@login_required
def bandeja_casos(request):
    """Muestra casos propios para colaboradores o casos activos/asignables para analistas."""
    if _puede_gestionar_casos(request.user):
        casos = Caso.objects.select_related('autor', 'area_reporte').prefetch_related('asignaciones')
    else:
        casos = Caso.objects.filter(autor=request.user).select_related('area_reporte')

    return render(
        request,
        'casos/bandeja_casos.html',
        {
            'casos': casos,
            'es_analista': _puede_gestionar_casos(request.user),
        },
    )


@login_required
def detalle_caso(request, pk):
    """Muestra el detalle de un caso y permite aportar antecedentes o gestionar cierre."""
    caso = get_object_or_404(
        Caso.objects.select_related('autor', 'area_reporte', 'caso_anterior').prefetch_related(
            'enlaces_detectados',
            'analisis_preliminares',
            'asignaciones__responsable',
            'solicitudes_antecedentes',
            'aportes_antecedentes__autor',
        ),
        pk=pk,
    )
    es_analista = _puede_gestionar_casos(request.user)
    if not es_analista and caso.autor_id != request.user.pk:
        raise PermissionDenied('No tienes permiso para ver este caso.')

    form_aporte = AporteAntecedenteForm()
    form_solicitud = SolicitudAntecedenteForm()
    form_resolucion = ResolucionCasoForm()
    resolucion_existente = Resolucion.objects.filter(caso=caso).first()

    return render(
        request,
        'casos/detalle_caso.html',
        {
            'caso': caso,
            'es_analista': es_analista,
            'form_aporte': form_aporte,
            'form_solicitud': form_solicitud,
            'form_resolucion': form_resolucion,
            'resolucion_existente': resolucion_existente,
        },
    )


@login_required
def solicitar_antecedente(request, pk):
    """Registra una solicitud de antecedente adicional sobre un caso."""
    if not _puede_gestionar_casos(request.user):
        raise PermissionDenied('No tienes permiso para solicitar antecedentes.')

    caso = get_object_or_404(Caso, pk=pk)
    if request.method == 'POST':
        form = SolicitudAntecedenteForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    solicitud = form.save(commit=False)
                    solicitud.caso = caso
                    solicitud.solicitante = request.user
                    solicitud.save()
                    if caso.estado == Caso.ESTADO_RECIBIDO:
                        caso.estado = Caso.ESTADO_EN_REVISION
                        if not caso.primera_atencion:
                            caso.primera_atencion = timezone.now()
                        caso.save()
                messages.success(request, 'Solicitud de antecedente registrada.')
            except ValidationError as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, 'Revisa los datos ingresados en la solicitud de antecedente.')

    return redirect('casos:detalle_caso', pk=caso.pk)


@login_required
def aportar_antecedente(request, pk):
    """Registra un aporte de antecedente enviado por el autor del caso o analista habilitado."""
    caso = get_object_or_404(Caso, pk=pk)
    if not _puede_gestionar_casos(request.user) and caso.autor_id != request.user.pk:
        raise PermissionDenied('No tienes permiso para aportar antecedentes en este caso.')

    if request.method == 'POST':
        form = AporteAntecedenteForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    aporte = form.save(commit=False)
                    aporte.caso = caso
                    aporte.autor = request.user
                    solicitud_id = request.POST.get('solicitud_id')
                    if solicitud_id:
                        solicitud = get_object_or_404(SolicitudAntecedente, pk=solicitud_id, caso=caso)
                        aporte.solicitud = solicitud
                        if solicitud.estado == SolicitudAntecedente.ESTADO_PENDIENTE:
                            solicitud.estado = SolicitudAntecedente.ESTADO_RESPONDIDA
                            solicitud.save()
                    aporte.save()
                    _extraer_y_guardar_enlaces(caso, aporte.contenido)
                messages.success(request, 'Antecedente agregado al caso.')
            except ValidationError as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, 'El antecedente no es válido.')

    return redirect('casos:detalle_caso', pk=caso.pk)


@login_required
def resolver_caso(request, pk):
    """Registra la resolución final y marca el caso como cerrado."""
    if not _puede_gestionar_casos(request.user):
        raise PermissionDenied('No tienes permiso para resolver casos.')

    caso = get_object_or_404(Caso, pk=pk)
    if hasattr(caso, 'resolucion'):
        messages.warning(request, 'Este caso ya cuenta con una resolución registrada.')
        return redirect('casos:detalle_caso', pk=caso.pk)

    if request.method == 'POST':
        form = ResolucionCasoForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    resolucion = form.save(commit=False)
                    resolucion.caso = caso
                    resolucion.analista = request.user
                    resolucion.save()

                    ahora = timezone.now()
                    if not caso.primera_atencion:
                        caso.primera_atencion = ahora
                    caso.estado = Caso.ESTADO_CERRADO
                    caso.fecha_cierre = resolucion.fecha or ahora
                    caso.save()

                    AsignacionCaso.objects.filter(caso=caso, fin__isnull=True).update(fin=ahora)
                messages.success(request, f'Caso {caso.codigo} cerrado con resolución.')
            except ValidationError as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, 'Completa todos los campos obligatorios de la resolución.')

    return redirect('casos:detalle_caso', pk=caso.pk)
