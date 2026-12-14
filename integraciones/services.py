"""Orquestador de análisis preliminar con fallback a reglas locales y auditoría (RF05 / RF06)."""

from django.conf import settings
from django.utils import timezone

from casos.models import AnalisisPreliminar
from cuentas.models import EventoAuditoria

from .adaptador_ia import (
    RespuestaIAInvalidaError,
    ServicioIAError,
    TiempoEsperaIAError,
    analizar_con_ia,
)
from .reglas_locales import evaluar_reglas_locales


def _sanitizar_incidencia(exc: Exception) -> str:
    """Construye un mensaje de incidencia técnica sin exponer secretos ni contenido del correo."""
    mensaje = f'{type(exc).__name__}: {str(exc) or "Error al consultar IA externa"}'
    api_key = (getattr(settings, 'GEMINI_API_KEY', '') or '').strip()
    if api_key and api_key in mensaje:
        mensaje = mensaje.replace(api_key, '***')
    return mensaje[:400]


def _extraer_senales_reglas(resultado_reglas: dict) -> dict:
    return {
        'origen_motor': resultado_reglas['origen_motor'],
        'modelo_version': resultado_reglas['modelo_version'],
        'nivel_riesgo_preliminar': resultado_reglas['nivel_riesgo_preliminar'],
        'indicadores_detectados': resultado_reglas['indicadores_detectados'],
        'enlaces_evaluados': resultado_reglas['enlaces_evaluados'],
        'datos_faltantes': resultado_reglas['datos_faltantes'],
        'nota_limite': resultado_reglas['nota_limite'],
    }


def ejecutar_analisis_preliminar(caso, actor=None, es_reintento=False) -> AnalisisPreliminar:
    """Ejecuta análisis preliminar vía IA con contingencia automática por reglas locales.

    Reglas críticas:
    - Nunca modifica caso.estado ni crea/altera Resolucion.
    - Si es_reintento=False y existe un AnalisisPreliminar en estado Pendiente, lo actualiza.
    - Si es_reintento=True, siempre crea un registro nuevo preservando el historial anterior.
    """
    instante_inicio = timezone.now()
    analisis = None
    if not es_reintento:
        analisis = (
            caso.analisis_preliminares.filter(estado=AnalisisPreliminar.ESTADO_PENDIENTE)
            .order_by('-inicio')
            .first()
        )
    if analisis is None:
        analisis = AnalisisPreliminar(caso=caso, inicio=instante_inicio)

    try:
        resultado_ia = analizar_con_ia(caso, timeout=getattr(settings, 'IA_TIMEOUT_SECONDS', 30))
        analisis.origen = AnalisisPreliminar.ORIGEN_IA
        analisis.estado = AnalisisPreliminar.ESTADO_COMPLETADO
        analisis.termino = timezone.now()
        analisis.version_modelo_reglas = resultado_ia['modelo_version']
        analisis.ref_datos_analizados = resultado_ia.get('ref_datos_analizados', '')
        analisis.senales = resultado_ia['senales']
        analisis.explicacion = resultado_ia['explicacion']
        analisis.incidencia = ''
        analisis.save()
        return analisis
    except (TiempoEsperaIAError, RespuestaIAInvalidaError, ServicioIAError, Exception) as exc:
        incidencia = _sanitizar_incidencia(exc)
        resultado_reglas = evaluar_reglas_locales(caso)
        senales_reglas = _extraer_senales_reglas(resultado_reglas)

        analisis.origen = AnalisisPreliminar.ORIGEN_REGLAS
        analisis.estado = AnalisisPreliminar.ESTADO_COMPLETADO
        analisis.termino = timezone.now()
        analisis.version_modelo_reglas = senales_reglas['modelo_version']
        analisis.ref_datos_analizados = (
            f'asunto={bool(str(caso.asunto or "").strip())}; '
            f'remitente={bool(str(caso.remitente or "").strip())}; '
            f'contenido_len={len(str(caso.contenido_original or ""))}; '
            f'enlaces={senales_reglas["enlaces_evaluados"]}'
        )
        analisis.senales = senales_reglas
        analisis.explicacion = resultado_reglas['explicacion']
        analisis.incidencia = incidencia
        analisis.save()

        actor_valido = actor if getattr(actor, 'is_authenticated', False) else None
        EventoAuditoria.objects.create(
            actor=actor_valido,
            accion='ANALISIS_IA_FALLBACK_REGLAS',
            tipo_entidad='Caso',
            id_entidad_ref=str(caso.pk),
            detalle_tecnico=(
                f'codigo={caso.codigo}; es_reintento={es_reintento}; '
                f'incidencia={incidencia}'
            ),
        )
        return analisis
