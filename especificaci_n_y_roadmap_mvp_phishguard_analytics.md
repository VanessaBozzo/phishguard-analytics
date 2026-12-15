# Spec-Driven Development (SDD) & Roadmap MVP — PhishGuard Analytics (U3 - G5)

> **Propósito de este documento:** Fuente de verdad técnica y checklist de auditoría **integral** (alcance completo del equipo) para el agente de desarrollo (**Antigravity**). El agente debe contrastar el código actual del repositorio (`VanessaBozzo/phishguard-analytics`) contra estas especificaciones para determinar si el **MVP está listo para entrega y demostración** o qué brechas críticas quedan por cerrar.

## 1. Contexto Técnico y Stack Obligatorio

* **Framework / Lenguaje:** Python + Django.
* **Frontend:** Plantillas Django (`templates/`), Bootstrap/CSS consistente (`static/`), gráficos con **Chart.js**.
* **Base de Datos:** Relacional (validar motor configurado en `settings.py`, migraciones aplicadas, integridad referencial y datos de prueba).
* **Seguridad y Secretos (`RNF08`, `3.1.4.7`):** Variables de entorno (`.env`) **fuera del repositorio** (`.gitignore` validado), sin credenciales ni claves hardcodeadas.
* **Control de Versiones:** Consolidar todo el MVP funcional sin romper pruebas ni flujos ya operativos en `main`.

## 2. Arquitectura y Línea Base del Core (Módulos `cuentas` y `casos`)

### 2.1. Configuración, Base de Datos e Infraestructura (MVP)

* [ ] **Conexión a Base de Datos:** `DATABASES` configurado correctamente vía variables de entorno, migraciones limpias (`python manage.py makemigrations --check` / `migrate`) y esquema relacional operativo.
* [ ] **Variables de Entorno:** `.env.example` documentado y `.env` excluido del repositorio.
* [ ] **Dependencias:** `requirements.txt` completo y reproducible (Django, cliente HTTP/IA, exportación PDF/CSV, cifrado, etc.).
* [ ] **Arranque limpio:** `python manage.py check` y levantamiento del servidor sin errores.

### 2.2. Módulo `cuentas` y Navegación Unificada

* [ ] Gestión de áreas organizacionales, usuarios autenticados por correo electrónico, roles y permisos (Colaborador, Analista, Jefatura/Dirección, Administrador).
* [ ] Modelo `EventoAuditoria` operativo y conectado a las acciones críticas del sistema.
* [ ] Plantillas base (`base.html`, `login.html`, `inicio.html`, `administracion.html`) con menú de navegación según rol.
* [ ] **Accesos directos:** Enlaces funcionales desde `inicio.html` hacia la bandeja de casos, nuevo reporte y panel gerencial (según rol).

### 2.3. Módulo `casos` (Ciclo de Vida Completo e Interfaz)

* [ ] Modelos operativos y **registrados en `casos/admin.py`**: `Caso`, `EnlaceDetectado`, `AnalisisPreliminar`, `AsignacionCaso`, `SolicitudAntecedente`, `AporteAntecedente`, `Resolucion`.
* [ ] Flujo base funcional: `crear_reporte`, `bandeja_casos`, `detalle_caso`, `solicitar_antecedente`, `aportar_antecedente`, `resolver_caso`.
* [ ] **Asignación y reasignación (`AsignacionCaso`):** Formulario, vista, ruta y bloque en `detalle_caso.html` para tomar/asignar un caso, cerrando la asignación activa previa y registrando `EventoAuditoria`.
* [ ] **Vinculación de reincidencia (`caso_anterior`):** Interfaz o acción para vincular un caso con un caso previo.
* [ ] **Filtros y búsqueda en `bandeja_casos`:** Filtrar por `estado`, `prioridad`, `area_reporte` y código `PG-YYYY-NNNNN`.
* [ ] **Auditoría en `casos`:** Todas las acciones críticas (creación, asignación, solicitud/aporte de antecedentes, resolución) registradas en `EventoAuditoria`.
* [ ] **Interfaz unificada:** Plantillas de `casos` (`crear_reporte.html`, `bandeja_casos.html`, `detalle_caso.html`) heredando de `templates/cuentas/base.html` con estilos CSS/Bootstrap consistentes desde `static/`.

## 3. Especificaciones Funcionales y No Funcionales por Módulo Crítico

### Módulo A: Análisis Preliminar, Adaptador de IA y Contingencia Local

**Trazabilidad:** `HU03`, `HU04`, `RF05`, `RF06`, `RNF06` | **Pruebas:** `CP08`, `CP09`, `CP23`

1. **Ejecución Post-Guardado (No Bloqueante):**
   * El análisis preliminar se dispara **después** de persistir el `Caso` en base de datos.
   * Si el servicio de IA falla o demora, el reporte **nunca** se pierde ni bloquea el guardado.
2. **Adaptador de IA Externa (`integraciones`):**
   * Timeout estricto de **30 segundos**.
   * Validación de estructura/esquema de la respuesta antes de aceptarla y guardarla en `AnalisisPreliminar`.
3. **Motor Local de Reglas de Contingencia:**
   * Se activa automáticamente si la IA falla, excede los 30 s o retorna una respuesta inválida.
   * Registra `origen = 'Reglas'` y guarda la incidencia técnica correspondiente.
   * **Regla de seguridad crítica:** Si no hay coincidencias en las reglas locales, **jamás** declarar el mensaje como `"seguro"`.
4. **Reintento Manual y Trazabilidad:**
   * Permite reintento manual de análisis con IA conservando el historial completo de análisis previos.
   * La sugerencia automática **nunca** reemplaza la decisión humana ni cierra el caso por sí sola.

### Módulo B: Panel de Indicadores Gerenciales (`UI07`) y Exportación

**Trazabilidad:** `HU10`, `RF13`, `RF14`, `RNF02`, `RNF05`, `RNF10` | **Pruebas:** `CP18`, `CP19`

1. **Consultas y Filtros:**
   * Filtrable por **período** (rango de fechas) y **área organizacional**.
   * Usa el **área histórica al momento del reporte** (`area_reporte`) y evita duplicación de casos por relaciones múltiples (joins).
2. **Métricas Obligatorias:**
   * Volumen total de reportes.
   * Casos cerrados desglosados por conclusión (phishing confirmado, falso positivo, etc.).
   * Tiempo promedio de primera atención.
   * Tiempo promedio de resolución.
   * Cantidad y porcentaje de **`Información insuficiente`** mostrados de forma explícita y separada.
3. **Estados Vacíos y Visualización:**
   * Si un filtro no arroja registros, mostrar `0` y etiqueta `"Sin datos"` (sin errores de división por cero ni excepciones).
   * Gráficos integrados con **Chart.js**.
4. **Exportación CSV y PDF (Privacidad y Auditoría):**
   * Respeta los filtros aplicados y los permisos del rol (solo Jefatura/Dirección o roles autorizados).
   * **Cumplimiento Ley 21.719 y `RNF02`:** Excluye estrictamente textos completos de correos y datos personales/identidades de colaboradores.
   * Registra cada exportación en `EventoAuditoria`.

### Módulo C: Conservación, Purga, Respaldos Cifrados y Auditoría Técnica

**Trazabilidad:** `HU12`, `RF16`, `RF17`, `RF18`, `RNF02`, `RNF03`, `RNF07`, `RNF08` | **Pruebas:** `CP20`, `CP21`, `CP22`

1. **Políticas de Conservación (Comandos/Servicios):**
   * **12 meses** desde el cierre: archivo del caso.
   * **24 meses** desde el cierre: purga o anonimización, respetando excepciones activas en `excepcion_conservacion`.
   * **Hasta 5 años:** conservación de métricas agregadas anónimas en `estadistica_anonima`.
2. **Respaldos Cifrados y Restauración:**
   * Respaldos cifrados diarios con retención rotativa de **30 días**.
   * Custodia separada de claves de cifrado y registro en `operacion_respaldo`.
   * Procedimiento/prueba de restauración verificando integridad y reaplicación de purgas pendientes.
3. **Sanitización de Logs y Auditoría:**
   * Los registros técnicos y `EventoAuditoria` **no** deben exponer contraseñas, secretos, API keys ni el texto completo de los correos reportados.

## 4. Matriz de Pruebas Requeridas (QA MVP Completo)

| Caso / Suite | Módulo / Escenario a Validar | Estado (Completar por Agente) |
| :--- | :--- | :--- |
| **Core `casos` / `cuentas`** | Flujo completo en `casos/tests.py`: `solicitar_antecedente`, `resolver_caso` con analista con permisos reales, asignación activa única desde vistas, auditoría y manejo de errores. | `[ ]` |
| **CP08** | Análisis preliminar exitoso vía adaptador IA (< 30 s) post-guardado. | `[ ]` |
| **CP09** | Timeout (30 s) / fallo de IA -> activación de motor local (`origen = 'Reglas'`, sin marcar "seguro") + reintento manual con historial. | `[ ]` |
| **CP18** | Panel gerencial `UI07`: filtros por período/área histórica, métricas, `Información insuficiente` separado, estados vacíos (`0` / `"Sin datos"`) y Chart.js. | `[ ]` |
| **CP19** | Exportación CSV/PDF respetando filtros/rol, sin datos personales ni texto de correo (Ley 21.719) y con registro en `EventoAuditoria`. | `[ ]` |
| **CP20** | Conservación/archivo (12m), purga/anonimización (24m) respetando `excepcion_conservacion` y métricas anónimas (5 años en `estadistica_anonima`). | `[ ]` |
| **CP21** | Respaldo cifrado diario, registro en `operacion_respaldo`, prueba de restauración con integridad y reaplicación de purgas. | `[ ]` |
| **CP22** | Verificación de logs y auditoría libres de contraseñas, secretos y texto completo de correos. | `[ ]` |
| **CP23** | Integración completa del flujo de análisis preliminar sin bloqueo del reporte ni cierre automático por IA. | `[ ]` |

## 5. Protocolo de Auditoría para el Agente (Antigravity)

**Instrucción directa para el agente:**
Analiza el repositorio completo y responde de forma estructurada y basada únicamente en evidencia real del código (indicando rutas de archivos, clases y funciones):

1. **Veredicto MVP:** ¿El proyecto está listo para levantar y demostrar el MVP hoy? (`SÍ / PARCIAL / NO`).
2. **Base de Datos y Entorno:** ¿Qué motor de BD está configurado en `settings.py`? ¿Las migraciones están completas y aplican sin errores? ¿Hay secretos expuestos en el repo?
3. **Auditoría por Checklist:** Marca cada ítem de las Secciones 2, 3 y 4 como:
   * `✅ IMPLEMENTADO` (indicar archivo y evidencia)
   * `⚠️ PARCIAL` (indicar qué funciona y qué falta)
   * `❌ FALTANTE` (indicar qué hay que crear)
4. **Estado de Tests y Ejecución:** Ejecuta `python manage.py check` y `python manage.py test` y reporta exactamente cuántos tests pasan, cuáles fallan y qué cobertura falta.
5. **Plan de Cierre Priorizado (Ruta Crítica):** Lista en orden de prioridad estricta las tareas mínimas necesarias para dejar el MVP 100% operativo y demostrable para la presentación.