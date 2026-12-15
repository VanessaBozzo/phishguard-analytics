# ==============================================================================
# 1. IMPORTACIONES DE VISTAS, MODELOS, FORMULARIOS Y UTILIDADES DE CASOS
# ==============================================================================
from datetime import datetime, time, timedelta
import re

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_POST

from cuentas.models import Area, EventoAuditoria, Habilitacion, Usuario
from integraciones.services import ejecutar_analisis_preliminar
from notificaciones.services import (
    emitir_notificacion,
    obtener_destinatarios_analistas_activos,
)

from .forms import ReporteCasoForm, SolicitudAntecedenteForm
from .models import (
    AnalisisPreliminar,
    AporteAntecedente,
    AsignacionCaso,
    Caso,
    EnlaceDetectado,
    Resolucion,
    SolicitudAntecedente,
)

User = get_user_model()

URL_REGEX = re.compile(r'https?://[^\s<>"\']+|www\.[^\s<>"\']+', re.IGNORECASE)


# ==============================================================================
# 2. FUNCIONES AUXILIARES DE PERMISOS, AUDITORÍA Y EXTRACCIÓN DE ENLACES
# ==============================================================================
def _sumar_dias_habiles(fecha_base, dias_habiles=5):
    """Suma días hábiles (lunes a viernes) conservando la hora local de referencia."""
    local_dt = timezone.localtime(fecha_base)
    restantes = dias_habiles
    actual = local_dt
    while restantes > 0:
        actual = actual + timedelta(days=1)
        if actual.weekday() < 5:
            restantes -= 1
    return timezone.make_aware(
        datetime.combine(actual.date(), time(local_dt.hour, local_dt.minute)),
        local_dt.tzinfo,
    )


def _registrar_evento_caso(actor, accion, id_entidad_ref, detalle_tecnico=''):
    """Registra eventos de auditoría sin incluir contenido completo de correos."""
    actor_valido = actor if getattr(actor, 'is_authenticated', False) else None
    EventoAuditoria.objects.create(
        actor=actor_valido,
        accion=accion,
        tipo_entidad='Caso',
        id_entidad_ref=str(id_entidad_ref),
        detalle_tecnico=detalle_tecnico,
    )


def _es_analista_o_reemplazo(usuario):
    """Verifica si el usuario posee rol vigente de Analista o Superadmin."""
    if not usuario or not usuario.is_authenticated:
        return False
    if not usuario.is_active or not getattr(usuario, 'identidad_verificada', False):
        return False
    return (
        usuario.tiene_rol_vigente(Usuario.ROL_ANALISTA)
        or usuario.tiene_rol_vigente(Usuario.ROL_SUPERADMIN)
        or usuario.tiene_permiso('casos.bandeja_casos')
        or usuario.tiene_permiso('casos.bandeja_atencion')
    )


def _tiene_suplencia_analista(usuario, es_analista=None):
    """Indica si un usuario con rol base distinto de Analista opera con rol vigente de Analista."""
    if not usuario or not getattr(usuario, 'is_authenticated', False):
        return False
    if not usuario.is_active or not getattr(usuario, 'identidad_verificada', False):
        return False
    if getattr(usuario, 'rol_principal', None) == Usuario.ROL_ANALISTA:
        return False
    if es_analista is not None:
        return bool(es_analista) and usuario.tiene_rol_vigente(Usuario.ROL_ANALISTA)
    return usuario.tiene_rol_vigente(Usuario.ROL_ANALISTA)


def _obtener_analistas_disponibles(es_analista):
    """Retorna usuarios activos y verificados con rol principal o suplencia vigente de Analista/Superadmin."""
    if not es_analista:
        return User.objects.none()
    ahora = timezone.now()
    suplencias_vigentes_ids = Habilitacion.objects.filter(
        rol__nombre=Usuario.ROL_ANALISTA,
        fecha_revocacion__isnull=True,
        inicio__lte=ahora,
    ).filter(
        Q(fin__isnull=True) | Q(fin__gte=ahora)
    ).values_list('usuario_id', flat=True)

    return (
        User.objects.filter(is_active=True, identidad_verificada=True)
        .filter(
            Q(rol_principal=Usuario.ROL_ANALISTA)
            | Q(rol_principal=Usuario.ROL_SUPERADMIN)
            | Q(pk__in=suplencias_vigentes_ids)
        )
        .distinct()
        .order_by('nombre')
    )


def _extraer_y_guardar_enlaces(caso, texto, procedencia):
    """Extrae URLs de texto como cadenas inactivas sin ejecutar ni visitar enlaces."""
    if not texto:
        return 0
    encontrados = []
    vistos = set()
    for coincidencia in URL_REGEX.findall(texto):
        limpia = coincidencia.rstrip('.,;:!?)]}')
        if limpia and limpia not in vistos:
            vistos.add(limpia)
            encontrados.append(
                EnlaceDetectado(
                    caso=caso,
                    direccion=limpia,
                    procedencia=procedencia,
                )
            )
    if encontrados:
        EnlaceDetectado.objects.bulk_create(encontrados)
    return len(encontrados)


def _calcular_prioridad_inicial(caso):
    """Asigna prioridad inicial según exposición declarada y señales evidentes."""
    if caso.declaracion_exposicion in (
        Caso.EXPOSICION_CLIC,
        Caso.EXPOSICION_DESCARGA,
        Caso.EXPOSICION_DATOS,
    ):
        return Caso.PRIORIDAD_ALTA
    if caso.enlaces_detectados.exists():
        return Caso.PRIORIDAD_MEDIA
    return Caso.PRIORIDAD_BAJA


def _asignacion_activa(caso):
    """Retorna la asignación vigente del caso si existe."""
    return caso.asignaciones.filter(fin__isnull=True).select_related('responsable').first()


def _resolver_area_reporte_id(usuario):
    """Obtiene el área del usuario o una área activa por defecto sin dejar nula."""
    area_id = getattr(usuario, 'area_id', None)
    if area_id:
        return area_id
    area_defecto = (
        Area.objects.filter(activa=True).order_by('pk').first()
        or Area.objects.order_by('pk').first()
    )
    if area_defecto is None:
        area_defecto = Area.objects.create(nombre='Operaciones', activa=True)
    return area_defecto.pk


# ==============================================================================
# 3. VISTAS DE REPORTE, BANDEJA Y DETALLE DE CASO (RF03–RF11 / HU02–HU08)
# ==============================================================================
@login_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def crear_reporte(request):
    """Permite a un colaborador o usuario autenticado registrar un reporte sospechoso."""
    if not request.user.is_active or not getattr(request.user, 'identidad_verificada', False):
        raise PermissionDenied('Tu cuenta no está habilitada para reportar casos.')

    caso_previo = None
    caso_anterior_id = request.GET.get('caso_anterior') or request.POST.get('caso_anterior')
    if caso_anterior_id:
        caso_previo = get_object_or_404(Caso, pk=caso_anterior_id, autor=request.user)

    if request.method == 'POST':
        form = ReporteCasoForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                caso = form.save(commit=False)
                caso.autor = request.user
                caso.area_reporte_id = _resolver_area_reporte_id(request.user)
                if caso_previo is not None:
                    caso.caso_anterior = caso_previo
                caso.estado = Caso.ESTADO_RECIBIDO
                caso.save()

                _extraer_y_guardar_enlaces(
                    caso=caso,
                    texto=caso.contenido_original,
                    procedencia=EnlaceDetectado.PROCEDENCIA_CUERPO,
                )
                if caso.remitente:
                    _extraer_y_guardar_enlaces(
                        caso=caso,
                        texto=caso.remitente,
                        procedencia=EnlaceDetectado.PROCEDENCIA_ENCABEZADO,
                    )

                caso.prioridad = _calcular_prioridad_inicial(caso)
                caso.save(update_fields=['prioridad'])

                AnalisisPreliminar.objects.create(
                    caso=caso,
                    origen=AnalisisPreliminar.ORIGEN_REGLAS,
                    estado=AnalisisPreliminar.ESTADO_PENDIENTE,
                    explicacion='Reporte registrado en espera de análisis preliminar.',
                )

                _registrar_evento_caso(
                    actor=request.user,
                    accion='CASO_CREADO',
                    id_entidad_ref=caso.pk,
                    detalle_tecnico=(
                        f'codigo={caso.codigo}; prioridad={caso.prioridad}; '
                        f'caso_anterior_id={caso.caso_anterior_id or "None"}'
                    ),
                )

                url_caso = reverse('casos:detalle_caso', kwargs={'pk': caso.pk})
                for analista in obtener_destinatarios_analistas_activos(excluir_usuario_id=request.user.pk):
                    emitir_notificacion(
                        destinatario=analista,
                        titulo=f'Nuevo reporte {caso.codigo} ({caso.prioridad})',
                        mensaje=(
                            f'Se registró el caso {caso.codigo} en estado {caso.estado} '
                            f'con prioridad {caso.prioridad}.'
                        ),
                        caso=caso,
                        url_destino=url_caso,
                        enviar_correo=False,
                        actor=request.user,
                    )

            ejecutar_analisis_preliminar(caso, actor=request.user)

            messages.success(
                request,
                f'Reporte registrado correctamente con el código {caso.codigo}.',
            )
            return redirect('casos:detalle_caso', pk=caso.pk)
    else:
        form = ReporteCasoForm()

    return render(
        request,
        'casos/crear_reporte.html',
        {
            'form': form,
            'caso_previo': caso_previo,
            'suplencia_analista': _tiene_suplencia_analista(request.user),
        },
    )


@login_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def bandeja_casos(request):
    """Muestra casos propios para colaboradores o la bandeja de gestión para analistas."""
    es_analista = _es_analista_o_reemplazo(request.user)
    if es_analista:
        qs = Caso.objects.all()
    else:
        qs = Caso.objects.filter(autor=request.user)

    estado_filtro = (request.GET.get('estado') or '').strip()
    prioridad_filtro = (request.GET.get('prioridad') or '').strip()
    area_filtro = (request.GET.get('area') or '').strip()
    consulta_filtro = (request.GET.get('q') or '').strip()

    if estado_filtro:
        qs = qs.filter(estado=estado_filtro)
    if prioridad_filtro:
        qs = qs.filter(prioridad=prioridad_filtro)
    if area_filtro.isdigit():
        qs = qs.filter(area_reporte_id=int(area_filtro))
    if consulta_filtro:
        qs = qs.filter(
            Q(codigo__icontains=consulta_filtro)
            | Q(asunto__icontains=consulta_filtro)
            | Q(remitente__icontains=consulta_filtro)
        )

    casos = qs.select_related('autor', 'area_reporte', 'caso_anterior').prefetch_related(
        Prefetch(
            'asignaciones',
            queryset=AsignacionCaso.objects.filter(fin__isnull=True).select_related('responsable'),
            to_attr='asignaciones_activas',
        ),
        'solicitudes_antecedentes',
    )

    return render(
        request,
        'casos/bandeja_casos.html',
        {
            'casos': casos,
            'es_analista': es_analista,
            'suplencia_analista': _tiene_suplencia_analista(request.user, es_analista),
            'estado_filtro': estado_filtro,
            'prioridad_filtro': prioridad_filtro,
            'area_filtro': area_filtro,
            'consulta_filtro': consulta_filtro,
            'estados_choices': Caso.ESTADOS_CHOICES,
            'prioridades_choices': Caso.PRIORIDADES_CHOICES,
            'areas_disponibles': Area.objects.filter(activa=True).order_by('nombre'),
        },
    )


@login_required
@cache_control(no_cache=True, must_revalidate=True, no_store=True)
def detalle_caso(request, pk):
    """Muestra el detalle de un caso respetando propiedad (colaborador) o rol de gestión."""
    caso = get_object_or_404(
        Caso.objects.select_related('autor', 'area_reporte', 'caso_anterior'),
        pk=pk,
    )
    es_analista = _es_analista_o_reemplazo(request.user)
    if not es_analista and caso.autor_id != request.user.pk:
        raise PermissionDenied('No tienes permiso para acceder a este caso.')

    resolucion_existente = Resolucion.objects.filter(caso=caso).select_related('analista').first()
    analistas_disponibles = _obtener_analistas_disponibles(es_analista)

    return render(
        request,
        'casos/detalle_caso.html',
        {
            'caso': caso,
            'es_analista': es_analista,
            'suplencia_analista': _tiene_suplencia_analista(request.user, es_analista),
            'form_solicitud': SolicitudAntecedenteForm(),
            'enlaces': caso.enlaces_detectados.all(),
            'analisis_list': caso.analisis_preliminares.all(),
            'asignaciones': caso.asignaciones.select_related('responsable', 'autor_cambio'),
            'asignacion_activa': _asignacion_activa(caso),
            'solicitudes': caso.solicitudes_antecedentes.select_related('solicitante'),
            'aportes': caso.aportes_antecedentes.select_related('autor', 'solicitud'),
            'resolucion': resolucion_existente,
            'revisiones_posteriores': caso.revisiones_posteriores.all(),
            'analistas_disponibles': analistas_disponibles,
        },
    )


# ==============================================================================
# 4. ASIGNACIÓN, TRANSFERENCIA, ANTECEDENTES Y RESOLUCIÓN DE CASOS (RF07–RF11)
# ==============================================================================
@require_POST
@login_required
def tomar_o_transferir_caso(request, pk):
    """Asigna el caso al analista actual o transfiere con permiso y motivo obligatorio."""
    if not _es_analista_o_reemplazo(request.user):
        raise PermissionDenied('Solo un analista o usuario habilitado puede gestionar asignaciones.')

    caso = get_object_or_404(Caso, pk=pk)
    if Resolucion.objects.filter(caso=caso).exists() or caso.estado == Caso.ESTADO_CERRADO:
        messages.error(request, 'No es posible reasignar un caso ya cerrado.')
        return redirect('casos:detalle_caso', pk=caso.pk)

    responsable_id = (request.POST.get('responsable_id') or '').strip()
    if responsable_id:
        nuevo_responsable = get_object_or_404(
            User,
            pk=responsable_id,
            is_active=True,
            identidad_verificada=True,
        )
    else:
        nuevo_responsable = request.user

    es_transferencia = nuevo_responsable.pk != request.user.pk
    puede_transferir = (
        request.user.tiene_rol_vigente(Usuario.ROL_SUPERADMIN)
        or request.user.tiene_permiso('casos.transferir_casos')
        or request.user.tiene_permiso('cuentas.reasignar_casos')
    )

    if es_transferencia and not puede_transferir:
        messages.error(
            request,
            'Solo Superadmin o un usuario con permiso de reasignación puede transferir casos a otro responsable.',
        )
        return redirect('casos:detalle_caso', pk=caso.pk)

    motivo = (request.POST.get('motivo') or '').strip()
    if es_transferencia and not motivo:
        messages.error(
            request,
            'Debes ingresar un motivo obligatorio para transferir el caso a otro responsable.',
        )
        return redirect('casos:detalle_caso', pk=caso.pk)

    if not motivo:
        motivo = 'Toma de caso para atención inicial'

    ahora = timezone.now()
    with transaction.atomic():
        caso_bloqueado = Caso.objects.select_for_update().get(pk=caso.pk)
        actual = _asignacion_activa(caso_bloqueado)
        if actual and actual.responsable_id == nuevo_responsable.pk:
            messages.info(request, f'{nuevo_responsable.nombre} ya es el responsable activo del caso.')
            return redirect('casos:detalle_caso', pk=caso.pk)

        if actual:
            actual.fin = ahora
            actual.save(update_fields=['fin'])

        AsignacionCaso.objects.create(
            caso=caso_bloqueado,
            responsable=nuevo_responsable,
            autor_cambio=request.user,
            inicio=ahora,
            motivo=motivo,
        )

        if caso_bloqueado.primera_atencion is None:
            caso_bloqueado.primera_atencion = ahora
        if caso_bloqueado.estado == Caso.ESTADO_RECIBIDO:
            caso_bloqueado.estado = Caso.ESTADO_EN_REVISION
        caso_bloqueado.save(update_fields=['primera_atencion', 'estado'])

        _registrar_evento_caso(
            actor=request.user,
            accion='CASO_TRANSFERIDO' if es_transferencia else 'CASO_ASIGNADO',
            id_entidad_ref=caso_bloqueado.pk,
            detalle_tecnico=(
                f'codigo={caso_bloqueado.codigo}; responsable_id={nuevo_responsable.pk}; '
                f'estado={caso_bloqueado.estado}; transferencia={es_transferencia}'
            ),
        )

        if nuevo_responsable.pk != request.user.pk:
            url_caso = reverse('casos:detalle_caso', kwargs={'pk': caso_bloqueado.pk})
            emitir_notificacion(
                destinatario=nuevo_responsable,
                titulo=f'Caso {caso_bloqueado.codigo} asignado',
                mensaje=(
                    f'Se te asignó el caso {caso_bloqueado.codigo} en estado '
                    f'{caso_bloqueado.estado}.'
                ),
                caso=caso_bloqueado,
                url_destino=url_caso,
                enviar_correo=False,
                actor=request.user,
            )

    messages.success(
        request,
        f'Caso {caso.codigo} asignado a {nuevo_responsable.nombre}.',
    )
    return redirect('casos:detalle_caso', pk=caso.pk)


@require_POST
@login_required
def solicitar_antecedentes(request, pk):
    """Registra una solicitud de antecedentes adicionales para un caso (RF08 / HU06)."""
    if not _es_analista_o_reemplazo(request.user):
        raise PermissionDenied('Solo un analista puede solicitar antecedentes.')

    caso = get_object_or_404(Caso, pk=pk)
    if Resolucion.objects.filter(caso=caso).exists() or caso.estado == Caso.ESTADO_CERRADO:
        messages.error(request, 'No se pueden solicitar antecedentes en un caso cerrado.')
        return redirect('casos:detalle_caso', pk=caso.pk)

    form = SolicitudAntecedenteForm(request.POST)
    if form.is_valid():
        ahora = timezone.now()
        with transaction.atomic():
            solicitud = form.save(commit=False)
            solicitud.caso = caso
            solicitud.solicitante = request.user
            solicitud.fecha_solicitud = ahora
            if not solicitud.fecha_vencimiento:
                solicitud.fecha_vencimiento = _sumar_dias_habiles(ahora, dias_habiles=5)
            solicitud.estado = SolicitudAntecedente.ESTADO_PENDIENTE
            solicitud.save()

            if caso.primera_atencion is None:
                caso.primera_atencion = ahora
            if caso.estado == Caso.ESTADO_RECIBIDO:
                caso.estado = Caso.ESTADO_EN_REVISION
            caso.save(update_fields=['primera_atencion', 'estado'])

            _registrar_evento_caso(
                actor=request.user,
                accion='ANTECEDENTES_SOLICITADOS',
                id_entidad_ref=caso.pk,
                detalle_tecnico=f'solicitud_id={solicitud.pk}; codigo={caso.codigo}',
            )

            url_caso = reverse('casos:detalle_caso', kwargs={'pk': caso.pk})
            emitir_notificacion(
                destinatario=caso.autor,
                titulo=f'Antecedentes solicitados en {caso.codigo}',
                mensaje=(
                    f'Un analista solicitó antecedentes adicionales para el caso {caso.codigo}.'
                ),
                caso=caso,
                url_destino=url_caso,
                enviar_correo=True,
                actor=request.user,
            )

        messages.success(request, 'Solicitud de antecedentes registrada.')
    else:
        for error in form.non_field_errors():
            messages.error(request, error)
        for campo, errores in form.errors.items():
            if campo != '__all__':
                messages.error(request, f'{campo}: {", ".join(errores)}')

    return redirect('casos:detalle_caso', pk=caso.pk)


@require_POST
@login_required
def aportar_antecedente(request, pk):
    """Permite al colaborador anexar información adicional sin alterar el reporte original."""
    caso = get_object_or_404(Caso, pk=pk)
    if caso.autor_id != request.user.pk and not _es_analista_o_reemplazo(request.user):
        raise PermissionDenied('No tienes permiso para aportar antecedentes a este caso.')

    contenido = (request.POST.get('contenido') or '').strip()
    if not contenido:
        messages.error(request, 'Debes escribir el antecedente antes de enviarlo.')
        return redirect('casos:detalle_caso', pk=caso.pk)

    solicitud_obj = None
    solicitud_id = (request.POST.get('solicitud_id') or '').strip()
    if solicitud_id:
        solicitud_obj = get_object_or_404(SolicitudAntecedente, pk=solicitud_id, caso=caso)

    with transaction.atomic():
        aporte = AporteAntecedente.objects.create(
            caso=caso,
            solicitud=solicitud_obj,
            autor=request.user,
            contenido=contenido,
        )
        _extraer_y_guardar_enlaces(
            caso=caso,
            texto=aporte.contenido,
            procedencia=EnlaceDetectado.PROCEDENCIA_APORTE,
        )
        if solicitud_obj and solicitud_obj.estado == SolicitudAntecedente.ESTADO_PENDIENTE:
            solicitud_obj.estado = SolicitudAntecedente.ESTADO_RESPONDIDA
            solicitud_obj.save(update_fields=['estado'])

        _registrar_evento_caso(
            actor=request.user,
            accion='ANTECEDENTE_APORTADO',
            id_entidad_ref=caso.pk,
            detalle_tecnico=f'aporte_id={aporte.pk}; codigo={caso.codigo}',
        )

    messages.success(request, 'Antecedente anexado correctamente al caso.')
    return redirect('casos:detalle_caso', pk=caso.pk)


@require_POST
@login_required
def resolver_caso(request, pk):
    """Registra la resolución humana y cierra el caso de forma definitiva (RF09 / HU07)."""
    if not _es_analista_o_reemplazo(request.user):
        raise PermissionDenied('Solo un analista puede emitir resoluciones y cerrar casos.')

    caso = get_object_or_404(Caso, pk=pk)
    if Resolucion.objects.filter(caso=caso).exists():
        messages.error(request, 'Este caso ya cuenta con una resolución registrada.')
        return redirect('casos:detalle_caso', pk=caso.pk)

    conclusion = (request.POST.get('conclusion') or '').strip()
    fundamento = (request.POST.get('fundamento') or '').strip()
    recomendaciones = (request.POST.get('recomendaciones') or '').strip()

    validas = {clave for clave, _ in Resolucion.CONCLUSIONES_CHOICES}
    if conclusion not in validas:
        messages.error(request, 'Debes seleccionar una conclusión válida para cerrar el caso.')
        return redirect('casos:detalle_caso', pk=caso.pk)

    if not fundamento or not recomendaciones:
        messages.error(
            request,
            'El fundamento y las recomendaciones son obligatorios para cerrar el caso.',
        )
        return redirect('casos:detalle_caso', pk=caso.pk)

    ahora = timezone.now()
    with transaction.atomic():
        caso_bloqueado = Caso.objects.select_for_update().get(pk=caso.pk)
        if Resolucion.objects.filter(caso=caso_bloqueado).exists():
            messages.error(request, 'Este caso ya cuenta con una resolución registrada.')
            return redirect('casos:detalle_caso', pk=caso.pk)

        resolucion = Resolucion(
            caso=caso_bloqueado,
            analista=request.user,
            conclusion=conclusion,
            fundamento=fundamento,
            recomendaciones=recomendaciones,
            fecha=ahora,
        )
        try:
            resolucion.full_clean()
        except ValidationError as exc:
            messages.error(request, '; '.join(exc.messages))
            return redirect('casos:detalle_caso', pk=caso.pk)

        resolucion.save()

        if caso_bloqueado.primera_atencion is None:
            caso_bloqueado.primera_atencion = ahora
        caso_bloqueado.estado = Caso.ESTADO_CERRADO
        caso_bloqueado.fecha_cierre = ahora
        caso_bloqueado.save(update_fields=['primera_atencion', 'estado', 'fecha_cierre'])

        asignacion_vigente = _asignacion_activa(caso_bloqueado)
        if asignacion_vigente:
            asignacion_vigente.fin = ahora
            asignacion_vigente.save(update_fields=['fin'])

        _registrar_evento_caso(
            actor=request.user,
            accion='CASO_RESUELTO',
            id_entidad_ref=caso_bloqueado.pk,
            detalle_tecnico=(
                f'codigo={caso_bloqueado.codigo}; conclusion={resolucion.conclusion}; '
                f'resolucion_id={resolucion.pk}'
            ),
        )

        url_caso = reverse('casos:detalle_caso', kwargs={'pk': caso_bloqueado.pk})
        emitir_notificacion(
            destinatario=caso_bloqueado.autor,
            titulo=f'Caso {caso_bloqueado.codigo} resuelto',
            mensaje=(
                f'El caso {caso_bloqueado.codigo} fue cerrado con conclusión: '
                f'{resolucion.get_conclusion_display()}.'
            ),
            caso=caso_bloqueado,
            url_destino=url_caso,
            enviar_correo=True,
            actor=request.user,
        )

    messages.success(request, f'Caso {caso.codigo} resuelto y cerrado correctamente.')
    return redirect('casos:detalle_caso', pk=caso.pk)


@require_POST
@login_required
def solicitar_nueva_revision(request, pk):
    """Crea una nueva revisión vinculada (caso_anterior) a partir de un caso cerrado (RF11 / HU08)."""
    caso_origen = get_object_or_404(Caso, pk=pk)
    es_analista = _es_analista_o_reemplazo(request.user)
    if not es_analista and caso_origen.autor_id != request.user.pk:
        raise PermissionDenied('No tienes permiso para solicitar revisión sobre este caso.')

    if caso_origen.estado != Caso.ESTADO_CERRADO and not Resolucion.objects.filter(caso=caso_origen).exists():
        messages.error(
            request,
            'Solo se puede crear una nueva revisión vinculada sobre un caso ya cerrado.',
        )
        return redirect('casos:detalle_caso', pk=caso_origen.pk)

    motivo_revision = (request.POST.get('motivo_revision') or '').strip()
    if not motivo_revision:
        messages.error(request, 'Debes indicar un motivo para solicitar una nueva revisión.')
        return redirect('casos:detalle_caso', pk=caso_origen.pk)

    with transaction.atomic():
        nuevo_caso = Caso(
            autor=caso_origen.autor,
            area_reporte=caso_origen.area_reporte,
            caso_anterior=caso_origen,
            contenido_original=caso_origen.contenido_original,
            remitente=caso_origen.remitente,
            asunto=caso_origen.asunto,
            motivo_sospecha=motivo_revision,
            declaracion_exposicion=caso_origen.declaracion_exposicion,
            estado=Caso.ESTADO_RECIBIDO,
        )
        nuevo_caso.save()

        _extraer_y_guardar_enlaces(
            caso=nuevo_caso,
            texto=nuevo_caso.contenido_original,
            procedencia=EnlaceDetectado.PROCEDENCIA_CUERPO,
        )
        nuevo_caso.prioridad = _calcular_prioridad_inicial(nuevo_caso)
        nuevo_caso.save(update_fields=['prioridad'])

        _registrar_evento_caso(
            actor=request.user,
            accion='REVISION_VINCULADA_CREADA',
            id_entidad_ref=nuevo_caso.pk,
            detalle_tecnico=(
                f'codigo={nuevo_caso.codigo}; caso_anterior_id={caso_origen.pk}'
            ),
        )

    messages.success(
        request,
        f'Se creó la revisión vinculada {nuevo_caso.codigo} asociada a {caso_origen.codigo}.',
    )
    return redirect('casos:detalle_caso', pk=nuevo_caso.pk)


@require_POST
@login_required
def reintentar_analisis(request, pk):
    """Reintenta el análisis preliminar (IA con contingencia a reglas) preservando el historial."""
    if not _es_analista_o_reemplazo(request.user):
        raise PermissionDenied('Solo un analista, suplente o Superadmin puede reintentar el análisis preliminar.')

    caso = get_object_or_404(Caso, pk=pk)
    analisis = ejecutar_analisis_preliminar(caso, actor=request.user, es_reintento=True)

    if analisis.origen == AnalisisPreliminar.ORIGEN_IA:
        messages.success(
            request,
            f'Reintento de análisis con IA completado para el caso {caso.codigo}.',
        )
    else:
        messages.warning(
            request,
            f'No fue posible completar el análisis con IA para {caso.codigo}; '
            'se registró un nuevo respaldo por reglas locales.',
        )
    return redirect('casos:detalle_caso', pk=caso.pk)
