"""Motor local determinista de reglas y extractor seguro de URLs inactivas (RF06 / HU04 / CP23)."""

import re
from urllib.parse import urlparse

NOTA_LIMITE_PRELIMINAR = (
    'Análisis preliminar de apoyo; requiere validación y conclusión de un analista autorizado.'
)
VERSION_REGLAS_LOCALES = 'reglas-locales-v1'

# Solo URLs http:// y https:// como texto plano (ignora javascript:, data:, HTML y scripts)
_URL_HTTP_REGEX = re.compile(r'https?://[^\s<>"\'`]+', re.IGNORECASE)

_DOMINIOS_INSTITUCIONALES = (
    'solucioneslogisticas.cl',
    'phishguard.cl',
)

_DOMINIOS_ACORTADORES = {
    'bit.ly',
    'tinyurl.com',
    't.co',
    'goo.gl',
    'ow.ly',
    'is.gd',
    'buff.ly',
    'rb.gy',
    'shorturl.at',
    'cutt.ly',
}

_PATRONES_URGENCIA = (
    'urgente',
    'inmediato',
    'inmediatamente',
    'suspendida',
    'suspendido',
    'suspensión',
    'bloqueo',
    'bloqueada',
    'bloqueado',
    'multa',
    '2 horas',
    '24 horas',
    'último aviso',
    'ultimo aviso',
    'plazo límite',
    'plazo limite',
)

_PATRONES_CREDENCIALES = (
    'contraseña',
    'contrasena',
    'clave',
    'credenciales',
    'verificar cuenta',
    'verifica tu cuenta',
    'iniciar sesión',
    'iniciar sesion',
    'validar acceso',
    'actualizar datos',
    'ingrese sus datos',
)

_ENTIDADES_SUPLANTADAS = (
    ('sii', ('sii.cl',)),
    ('servicio de impuestos internos', ('sii.cl',)),
    ('bancoestado', ('bancoestado.cl',)),
    ('santander', ('santander.cl',)),
    ('bci', ('bci.cl',)),
    ('banco de chile', ('bancochile.cl',)),
    ('banco', ('bancoestado.cl', 'santander.cl', 'bci.cl', 'bancochile.cl')),
    ('soporte', _DOMINIOS_INSTITUCIONALES),
    ('mesa de ayuda', _DOMINIOS_INSTITUCIONALES),
)

_IP_HOST_REGEX = re.compile(r'^\d{1,3}(\.\d{1,3}){3}$')


def extraer_urls_inactivas(texto: str) -> list[str]:
    """Extrae URLs http:// y https:// como cadenas de texto inactivas sin ejecutar peticiones ni HTML."""
    if not texto or not isinstance(texto, str):
        return []

    resultado = []
    vistos = set()
    for coincidencia in _URL_HTTP_REGEX.findall(texto):
        limpia = coincidencia.rstrip('.,;:!?)]}>"\'')
        if limpia and limpia not in vistos:
            vistos.add(limpia)
            resultado.append(limpia)
    return resultado


def _es_dominio_institucional(host: str) -> bool:
    host_l = (host or '').lower().strip('.')
    if not host_l:
        return False
    return any(
        host_l == dom or host_l.endswith(f'.{dom}')
        for dom in _DOMINIOS_INSTITUCIONALES
    )


def _extraer_dominio_remitente(remitente: str) -> str:
    if not remitente:
        return ''
    match = re.search(r'@([A-Za-z0-9.-]+\.[A-Za-z]{2,})', remitente)
    return match.group(1).lower() if match else ''


def _recopilar_urls_caso(caso) -> list[str]:
    urls = []
    vistos = set()

    for fuente in (getattr(caso, 'contenido_original', ''), getattr(caso, 'remitente', '')):
        for url in extraer_urls_inactivas(fuente):
            if url not in vistos:
                vistos.add(url)
                urls.append(url)

    if getattr(caso, 'pk', None) and hasattr(caso, 'enlaces_detectados'):
        for direccion in caso.enlaces_detectados.values_list('direccion', flat=True):
            for url in extraer_urls_inactivas(direccion):
                if url not in vistos:
                    vistos.add(url)
                    urls.append(url)

    return urls


def evaluar_reglas_locales(caso) -> dict:
    """Evalúa un Caso con reglas deterministas locales y retorna estructura JSONB + explicación."""
    asunto = str(getattr(caso, 'asunto', '') or '')
    remitente = str(getattr(caso, 'remitente', '') or '')
    contenido = str(getattr(caso, 'contenido_original', '') or '')
    texto_combinado = f'{asunto}\n{remitente}\n{contenido}'.lower()

    urls = _recopilar_urls_caso(caso)
    indicadores = []

    # Regla 1: URGENCIA_ARTIFICIAL
    coincidencias_urgencia = [p for p in _PATRONES_URGENCIA if p in texto_combinado]
    if coincidencias_urgencia:
        indicadores.append(
            {
                'codigo': 'URGENCIA_ARTIFICIAL',
                'evidencia': f'Términos de presión detectados: {", ".join(coincidencias_urgencia[:4])}',
                'peso': 0.30,
            }
        )

    # Regla 2: SOLICITUD_CREDENCIALES
    coincidencias_cred = [p for p in _PATRONES_CREDENCIALES if p in texto_combinado]
    if coincidencias_cred:
        indicadores.append(
            {
                'codigo': 'SOLICITUD_CREDENCIALES',
                'evidencia': f'Solicitud de acceso/datos detectada: {", ".join(coincidencias_cred[:4])}',
                'peso': 0.35,
            }
        )

    # Regla 3: ENLACE_EXTERNO_SOSPECHOSO
    evidencias_url = []
    for url in urls:
        parsed = urlparse(url)
        host = (parsed.hostname or '').lower()
        motivos_url = []
        if parsed.scheme.lower() == 'http':
            motivos_url.append('HTTP sin TLS')
        if host in _DOMINIOS_ACORTADORES:
            motivos_url.append('acortador de enlaces')
        if _IP_HOST_REGEX.match(host):
            motivos_url.append('dirección IP directa')
        if host and not _es_dominio_institucional(host):
            motivos_url.append(f'dominio externo ({host})')
        if motivos_url:
            evidencias_url.append(f'{url[:80]} [{" / ".join(motivos_url)}]')

    if evidencias_url:
        indicadores.append(
            {
                'codigo': 'ENLACE_EXTERNO_SOSPECHOSO',
                'evidencia': '; '.join(evidencias_url[:3]),
                'peso': 0.35,
            }
        )

    # Regla 4: DOMINIO_NO_OFICIAL
    dominio_remitente = _extraer_dominio_remitente(remitente)
    if dominio_remitente:
        texto_identidad = f'{remitente} {asunto}'.lower()
        for entidad, dominios_oficiales in _ENTIDADES_SUPLANTADAS:
            if entidad in texto_identidad:
                es_oficial = any(
                    dominio_remitente == dom or dominio_remitente.endswith(f'.{dom}')
                    for dom in dominios_oficiales
                )
                if not es_oficial:
                    indicadores.append(
                        {
                            'codigo': 'DOMINIO_NO_OFICIAL',
                            'evidencia': (
                                f'Referencia a "{entidad}" desde dominio no oficial ({dominio_remitente})'
                            ),
                            'peso': 0.30,
                        }
                    )
                    break

    datos_faltantes = ['encabezados_spf_dkim']
    if not remitente.strip():
        datos_faltantes.append('remitente')
    if not asunto.strip():
        datos_faltantes.append('asunto')

    peso_total = sum(ind['peso'] for ind in indicadores)
    if not indicadores:
        nivel_riesgo = 'indeterminado'
        explicacion = (
            'No se detectaron indicadores automáticos con las reglas locales disponibles. '
            'El resultado es indeterminado por limitaciones del análisis preliminar '
            '(faltan encabezados técnicos SPF/DKIM y validación contextual completa) y no '
            'permite descartar amenazas; requiere revisión de un analista autorizado.'
        )
    elif peso_total >= 0.60 or len(indicadores) >= 2:
        nivel_riesgo = 'alto'
        codigos = ', '.join(ind['codigo'] for ind in indicadores)
        explicacion = (
            f'Análisis por reglas locales detectó {len(indicadores)} indicadores de riesgo '
            f'({codigos}). Resultado preliminar de apoyo; requiere validación de un analista.'
        )
    else:
        nivel_riesgo = 'medio'
        codigos = ', '.join(ind['codigo'] for ind in indicadores)
        explicacion = (
            f'Análisis por reglas locales detectó 1 indicador de riesgo ({codigos}). '
            'Resultado preliminar de apoyo; requiere validación de un analista.'
        )

    return {
        'origen_motor': 'Reglas',
        'modelo_version': VERSION_REGLAS_LOCALES,
        'nivel_riesgo_preliminar': nivel_riesgo,
        'indicadores_detectados': indicadores,
        'enlaces_evaluados': len(urls),
        'datos_faltantes': datos_faltantes,
        'nota_limite': NOTA_LIMITE_PRELIMINAR,
        'explicacion': explicacion,
    }
