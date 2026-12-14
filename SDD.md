# SDD — Especificación Técnica de Implementación (Módulos de Daniel)
**Proyecto:** PhishGuard Analytics (MVP — Unidad 3)  
**Rama de trabajo:** `feat/KAN-analisis-ia-reglas` (y ramas derivadas desde `main`)  
**Stack real:** Python 3.14, Django 6.1.4, PostgreSQL 17/18, Bootstrap 5.3.3, Bootstrap Icons 1.11.3, Chart.js.

---

## 0. Reglas estrictas de no-interferencia
1. **No romper lo existente:** Los 15 tests actuales (`cuentas`, `casos`, `notificaciones`) deben seguir pasando (`python manage.py test`) al finalizar cada fase.
2. **Aislamiento de archivos:** Concentrar toda la lógica nueva en `integraciones/` y en archivos nuevos dentro de `casos/` (`views_indicadores.py`, `services_indicadores.py`, `tests_indicadores.py`). Realizar solo ediciones quirúrgicas mínimas en `casos/views.py`, `casos/urls.py`, `templates/base.html`, `templates/casos/detalle_caso.html` y `config/settings.py`.
3. **Secretos fuera del repo:** Nunca hardcodear API keys, contraseñas ni claves de cifrado. Leer siempre desde `.env` vía `os.getenv(...)`.
4. **Dependencias livianas en Windows:** Usar `requests` (HTTP/API Gemini), `reportlab` (exportación PDF sin dependencias GTK) y `cryptography` (cifrado Fernet/AES para respaldos). Actualizar `requirements.txt` al instalarlas.

---

## Fase 0 — Entorno y Reproducibilidad (RNF08 / Criterio 3.1.4.7)
- Instalar dependencias faltantes (`requests`, `reportlab`, `cryptography`) y generar `requirements.txt` con `pip freeze > requirements.txt`.
- Crear `.env.example` (sin valores reales) documentando: `SECRET_KEY`, `DEBUG`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `EMAIL_BACKEND`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `IA_TIMEOUT_SECONDS`, `BACKUP_DIR`, `BACKUP_ENCRYPTION_KEY`.
- Agregar en `config/settings.py`:
  - `GEMINI_API_KEY = os.getenv('GEMINI_API_KEY', '')`
  - `GEMINI_MODEL = os.getenv('GEMINI_MODEL', 'gemini-2.5-flash')`
  - `IA_TIMEOUT_SECONDS = int(os.getenv('IA_TIMEOUT_SECONDS', '30'))`
  - `BACKUP_DIR = Path(os.getenv('BACKUP_DIR', str(BASE_DIR / 'backups_cifrados')))`
  - `BACKUP_ENCRYPTION_KEY = os.getenv('BACKUP_ENCRYPTION_KEY', '')`

---

## Fase 1 — Análisis Preliminar, Adaptador IA (30 s) y Contingencia por Reglas Locales
**Trazabilidad:** HU03, HU04, RF05, RF06, RNF06, CP08, CP09, CP23.

### 1.1. Motor Local de Reglas y Extractor Seguro (`integraciones/reglas_locales.py`)
- Función `extraer_urls_inactivas(texto: str) -> list[str]`: extrae URLs `http://` y `https://` como texto plano sin ejecutar peticiones salientes ni renderizar HTML/scripts.
- Función `evaluar_reglas_locales(caso) -> dict`: analiza `contenido_original`, `remitente`, `asunto` y URLs detectadas con reglas deterministas:
  - `URGENCIA_ARTIFICIAL` (palabras como urgente, inmediato, suspendida, bloqueo, multa, 2 horas, 24 horas).
  - `SOLICITUD_CREDENCIALES` (contraseña, clave, credenciales, verificar cuenta, iniciar sesión).
  - `ENLACE_EXTERNO_SOSPECHOSO` (URLs HTTP sin TLS, dominios no institucionales o acortadores).
  - `DOMINIO_NO_OFICIAL` (remitente externo simulando SII, banco o soporte).
- Debe devolver un diccionario JSONB válido para `AnalisisPreliminar.senales` con esta estructura:

    {
      "origen_motor": "Reglas",
      "modelo_version": "reglas-locales-v1",
      "nivel_riesgo_preliminar": "alto|medio|indeterminado",
      "indicadores_detectados": [{"codigo": "...", "evidencia": "...", "peso": 0.35}],
      "enlaces_evaluados": 1,
      "datos_faltantes": ["encabezados_spf_dkim"],
      "nota_limite": "Análisis preliminar de apoyo; requiere validación y conclusión de un analista autorizado."
    }

- **Regla crítica (HU04-CA2 / CP23):** Si `indicadores_detectados` está vacío (0 coincidencias), `nivel_riesgo_preliminar` debe ser `"indeterminado"` y la `explicacion` debe informar explícitamente la limitación **sin declarar nunca el mensaje como "seguro"**.

### 1.2. Adaptador de IA hacia Google AI Studio (`integraciones/adaptador_ia.py`)
- Excepciones propias: `ServicioIAError`, `RespuestaIAInvalidaError`, `TiempoEsperaIAError`.
- Función `analizar_con_ia(caso, timeout=None) -> dict`:
  - Usa `timeout = timeout or settings.IA_TIMEOUT_SECONDS` (30 s por defecto).
  - Si falta `GEMINI_API_KEY`, lanza `ServicioIAError("API key de IA no configurada")`.
  - Envía solo los datos mínimos necesarios (`asunto`, `remitente`, `contenido_original`, enlaces), delimitando el correo como **dato no confiable** (mitigación OWASP LLM01:2025) y solicitando respuesta JSON estricta (`nivel_riesgo_preliminar`, `indicadores_detectados`, `explicacion`).
  - Valida la estructura JSON antes de aceptarla; si falla o es inválida, lanza `RespuestaIAInvalidaError`.
  - Si `requests.Timeout` ocurre, lanza `TiempoEsperaIAError`.

### 1.3. Orquestador de Análisis (`integraciones/services.py`)
- Función `ejecutar_analisis_preliminar(caso, actor=None, es_reintento=False) -> AnalisisPreliminar`:
  - **Nunca modifica `caso.estado` ni crea/altera `Resolucion`.**
  - Si `es_reintento=False` y existe un `AnalisisPreliminar` previo en estado `Pendiente`, actualiza ese registro; si `es_reintento=True`, **siempre crea un registro nuevo** preservando todo el historial anterior.
  - Intenta `analizar_con_ia(caso, timeout=settings.IA_TIMEOUT_SECONDS)`.
    - Si tiene éxito: guarda `origen='IA'`, `estado='Completado'`, `termino=timezone.now()`, `version_modelo_reglas`, `senales`, `explicacion`, `incidencia=''`.
    - Si captura `(TiempoEsperaIAError, RespuestaIAInvalidaError, ServicioIAError, Exception)`: registra la falla en `incidencia` (sin exponer API keys ni contenido completo del correo), ejecuta `evaluar_reglas_locales(caso)`, guarda `origen='Reglas'`, `estado='Completado'`, `senales`, `explicacion`, y registra un `EventoAuditoria` (`accion='ANALISIS_IA_FALLBACK_REGLAS'`, `tipo_entidad='Caso'`, `id_entidad_ref=str(caso.pk)`).

### 1.4. Enganche en `casos` y UI06
- En `casos/views.py` (`crear_reporte`): ejecutar `ejecutar_analisis_preliminar(caso, actor=request.user)` **después** de salir del bloque `with transaction.atomic():` (asegurando persistencia previa del `Caso` ante cualquier falla).
- Agregar vista POST `reintentar_analisis` en `casos/views.py` (o `integraciones/views.py`) conectada a `<int:pk>/reintentar-analisis/` (`name='reintentar_analisis'`), restringida a Analista/Superadmin/Suplente.
- En `templates/casos/detalle_caso.html`: mostrar en la tarjeta lateral "Análisis preliminares" el historial de análisis con badge de origen (`IA` vs `Reglas`), estado, nivel de riesgo, lista de indicadores detectados, explicación, aviso de incidencia si hubo fallback, y el botón **"Reintentar IA"** (solo para analistas autorizados, sin permitir cerrar el caso automáticamente).

### 1.5. Pruebas obligatorias (`integraciones/tests.py`)
- Implementar clase `AnalisisPreliminarContingenciaTests(TestCase)` cubriendo explícitamente:
  - **CP08:** Guardado previo del caso en `Recibido` + análisis con IA mockeada exitosa (`origen='IA'`, JSONB válido).
  - **CP09:** Simulación de timeout (>30 s) y error HTTP 503 -> caso intacto, registro `origen='Reglas'` con `incidencia`, y posterior POST a `reintentar_analisis` -> agrega nueva fila `origen='IA'` conservando el historial.
  - **CP23:** Pruebas unitarias de `extraer_urls_inactivas` (HTML/scripts maliciosos sin ejecución) y `evaluar_reglas_locales` con coincidencias y con 0 coincidencias (verifica que no declara "seguro").

---

## Fase 2 — Panel de Indicadores Gerenciales (UI07), Chart.js y Exportación CSV/PDF
**Trazabilidad:** HU10, RF13, RF14, RNF02, RNF05, RNF10, CP18, CP19.

### 2.1. Servicios y Consultas (`casos/services_indicadores.py`)
- Función `obtener_indicadores(fecha_inicio=None, fecha_fin=None, area_id=None) -> dict`:
  - Filtra `Caso.objects` usando `fecha_recepcion` y el área histórica `area_reporte_id`.
  - Evita duplicación por relaciones 1:N (no hacer joins innecesarios con análisis/aportes; usar `Count('id', distinct=True)`).
  - Calcula:
    - `total_reportes`
    - `cerrados_total`
    - `conclusiones`: conteo por `Amenaza confirmada`, `Descartado tras revisión`, `Información insuficiente` (separado explícitamente con cantidad y porcentaje sobre cerrados).
    - `revisiones_vinculadas`: cantidad de casos con `caso_anterior__isnull=False`.
    - `promedio_primera_atencion`: promedio de `(primera_atencion - fecha_recepcion)` para casos con ambas fechas; si no hay datos -> `"Sin datos"`.
    - `promedio_resolucion`: promedio de `(fecha_cierre - fecha_recepcion)` para casos cerrados; si no hay datos -> `"Sin datos"`.
    - `reportes_por_area`: lista `[{"area": nombre, "total": N}]`.
    - `sin_datos`: booleano `True` cuando `total_reportes == 0`.

### 2.2. Vistas y Exportación (`casos/views_indicadores.py`)
- Acceso restringido en servidor a usuarios activos/verificados con rol `Gerencia` o `Superadmin` o permiso `casos.indicadores` (HTTP 403 para Colaborador o Analista sin permiso).
- `panel_indicadores` (`/casos/indicadores/`): renderiza `templates/casos/indicadores.html` con filtros por fecha inicio, fecha fin y área (`Area.objects.filter(activa=True)`), tarjetas KPI, alerta clara `"Sin datos"` cuando corresponde, y gráficos **Chart.js** (dona de conclusiones + barras por área).
- `exportar_indicadores_csv` (`/casos/indicadores/exportar/csv/`): genera descarga `text/csv; charset=utf-8-sig` respetando los filtros GET. **Prohibido incluir:** `contenido_original`, `remitente`, `asunto`, nombres o correos de colaboradores (Ley 21.719 / RNF02). Registra `EventoAuditoria` (`accion='EXPORTACION_CSV'`).
- `exportar_indicadores_pdf` (`/casos/indicadores/exportar/pdf/`): genera PDF con `reportlab` con los mismos indicadores agregados y filtros, libre de PII y textos de correos. Registra `EventoAuditoria` (`accion='EXPORTACION_PDF'`).
- Agregar pestaña **Indicadores** en `templates/base.html` visible solo para Gerencia/Superadmin.

### 2.3. Pruebas obligatorias (`casos/tests_indicadores.py`)
- Implementar `IndicadoresExportacionTests(TestCase)` cubriendo:
  - **CP18:** Permisos RBAC (403 a Colaborador, 200 a Gerencia/Superadmin), exactitud de métricas con casos cerrados (incluyendo `Información insuficiente` separado y sin duplicar casos con múltiples análisis) y filtro sobre área vacía mostrando `0` y `"Sin datos"`.
  - **CP19:** Descarga CSV y PDF respetando filtros, comprobación de que el cuerpo de ambos archivos NO contiene textos de correos ni correos/nombres de colaboradores, y verificación de registro en `EventoAuditoria`.

---

## Fase 3 — Conservación (12m/24m/5a), Respaldos Cifrados y Auditoría Técnica
**Trazabilidad:** HU12, RF16–RF18, RNF02, RNF03, RNF07, RNF08, CP20–CP22.

### 3.1. Modelos faltantes (`integraciones/models.py`)
Definir las 3 entidades faltantes con sus nombres exactos de tabla en PostgreSQL (para completar las 27 tablas en pgAdmin 4):
1. `ExcepcionConservacion` (`db_table = 'excepcion_conservacion'`): `caso` (FK `casos.Caso`), `autorizador` (FK `cuentas.Usuario`), `motivo`, `inicio`, `fecha_revision`, `fin` (nullable). Método `esta_vigente()`.
2. `OperacionRespaldo` (`db_table = 'operacion_respaldo'`): `ejecutor` (FK `cuentas.Usuario`, nullable), `tipo` (`'Respaldo'`, `'Restauracion'`), `inicio`, `termino` (nullable), `resultado` (`'Exitoso'`, `'Con advertencias'`, `'Fallido'`), `referencia_copia`, `incidencia`.
3. `EstadisticaAnonima` (`db_table = 'estadistica_anonima'`): `periodo`, `categoria_indicador`, `dimensiones` (`JSONField`), `valores_agregados` (`JSONField`). Sin FKs a `Usuario` ni `Caso`.

### 3.2. Comandos de Gestión (`integraciones/management/commands/`)
- `aplicar_conservacion.py`: acepta `--fecha-referencia YYYY-MM-DD` (reloj controlado para pruebas).
  - Casos cerrados con >12 meses y <=24 meses: registra evento de archivo restringido (`CASO_ARCHIVADO_12M`).
  - Casos cerrados con >24 meses sin `ExcepcionConservacion` vigente (`fin__isnull=True`): consolida sus métricas disociadas en `EstadisticaAnonima`, anonimiza/purga `contenido_original`, `remitente`, `asunto`, `motivo_sospecha` y enlaces del caso, y registra `PURGA_CASOS` en `EventoAuditoria` (sin exponer contenido del correo).
  - Casos con `ExcepcionConservacion` vigente: se conservan íntegros.
- `ejecutar_respaldo.py`: ejecuta `pg_dump` sobre `DB_NAME` (con opción `--simular` solo para tests unitarios si no se pasa BD real), cifra el archivo con `cryptography.fernet.Fernet` usando `BACKUP_ENCRYPTION_KEY` (clave externa en `.env`), calcula SHA-256, elimina respaldos con más de 30 días en `BACKUP_DIR` y registra la operación en `OperacionRespaldo` y `EventoAuditoria`.
- `restaurar_respaldo.py`: recibe `--archivo` y `--db-destino`, verifica integridad/checksum SHA-256, descifra usando `BACKUP_ENCRYPTION_KEY`, restaura en la base de datos de destino, reaplica `aplicar_conservacion` (purgas pendientes) y registra `OperacionRespaldo(tipo='Restauracion')`.

### 3.3. Pruebas obligatorias (`integraciones/tests_conservacion.py`)
- Implementar `ConservacionRespaldosAuditoriaTests(TestCase)` cubriendo:
  - **CP20:** Ejecución de `aplicar_conservacion` con reloj controlado sobre un caso cerrado >24m normal (purgado/anonimizado) y otro con `ExcepcionConservacion` activa (conservado íntegro), verificando creación en `EstadisticaAnonima`.
  - **CP21:** Verificación de que `EventoAuditoria` conserva sus registros tras la purga (`id_entidad_ref` intacto) y no contiene contraseñas, API keys ni texto completo de correos.
  - **CP22:** Prueba de `ejecutar_respaldo` y `restaurar_respaldo` verificando cifrado real (el archivo en disco no contiene texto plano), checksum SHA-256, registro `Exitoso` en `OperacionRespaldo` y detección de archivo alterado.