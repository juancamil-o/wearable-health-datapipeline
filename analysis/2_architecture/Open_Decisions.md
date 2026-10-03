# Decisiones abiertas — Arquitectura

Formulario de decisión para lo que falta definir de la arquitectura (los pendientes de
`DECISIONS.md` más lo que todavía no estaba registrado).

**Cómo llenarlo**
- Marca una opción por decisión con `[x]` (salvo donde dice "puedes marcar varias").
  Las opciones están en orden de prioridad: la primera es la recomendada.
- Usa **Notas** para excepciones, condiciones o "preguntar al reclutador".
- "(nueva dependencia)" = requiere tu aprobación explícita según `CLAUDE.md`.
- Cuando termines, avisa: las decisiones se registran en `DECISIONS.md`.

Ya decidido y no se repite aquí: modelo relacional + Parquet + DuckDB (D-001),
severidades de calidad de datos (D-002), reglas de limpieza (D-003).

---

## Parte 1 — Modelo base (silver)

### A-01 · Capas
- [x ] **A. Medallion: bronze → silver → gold** (Recomendada) — vocabulario que el evaluador espera (el propio brief habla de "Gold"); se traduce directo a prefijos de S3.
- [ ] B. raw → staging → marts (estilo dbt) — natural si se usa dbt; menos reconocible fuera de ese mundo.
- [ ] C. Dos capas: raw → modelado — simple; se pierde la trazabilidad de la limpieza.

Notas:

### A-02 · Modelado del sueño en silver
- [x ] **A. Dos tablas: sesión (`participant_id, date`) + etapa (`participant_id, date, stage_seq`)** (Recomendada) — permite cruzar HR por etapa; las métricas se calculan desde las etapas, como pide el diccionario.
- [ ] B. Una tabla de sesión con las etapas pivoteadas (`light_min`, `deep_min`, …) — simple; se pierde el detalle de cada etapa.

Notas:

### A-03 · Steps y HR: ¿una tabla o dos?
- [x ] **A. Una tabla limpia por fuente + una tabla por minuto unificada derivada de ambas** (Recomendada) — cada fuente se limpia y se pone en cuarentena por separado (una racha de HR pegado no borra los steps); el consumidor recibe todo unido.
- [ ] B. Solo una tabla combinada desde el inicio — menos tablas; mezcla el linaje y los flags de dos fuentes.
- [ ] C. Solo dos tablas; el consumidor hace el join — sin redundancia; cada consumidor repite el join.

Notas:

### A-04 · Grid de minutos: ¿denso o disperso?
- [x ] **A. Denso en la tabla unificada:** participante × cada minuto de la ventana, con null donde falta dato (Recomendada) — la cobertura queda explícita (`coverage_pct` de M-03 es trivial); ~4M filas no es problema.
- [ ] B. Disperso: solo los minutos con dato — menos filas; los huecos no se ven.

Notas:

### A-05 · Zona horaria de almacenamiento
- [x ] **A. `ts_local` (naive, UTC-05:00) como columna principal + `ts_utc`** (Recomendada) — todo el análisis es en hora local (días, sueño); UTC sirve para unir con fuentes futuras.
- [ ] B. Solo local naive — simple; ambiguo si el estudio se expande a otras zonas.
- [ ] C. Solo UTC; local derivado al consultar — estándar de plataforma; cada consulta debe convertir y es fácil equivocarse con los días.

Notas:

### A-06 · ¿Qué es "un día" al unir fuentes?
- [x ] **A. Día calendario local para actividad y HR; el sueño cuenta para su fecha de despertar (`date`); el survey para su fecha** (Recomendada) — sigue al diccionario; la fila del día D tiene "cómo dormí anoche → cómo me siento esta mañana → qué hice hoy". Para analizar actividad → sueño hace falta un desfase de un día.
- [ ] B. El sueño cuenta para la fecha en que empieza — actividad y sueño siguiente en la misma fila; contradice el `date` del diccionario y desalinea el survey.
- [ ] C. "Día fisiológico" de despertar a despertar — más preciso; complejo y distinto por participante.

Notas:

### A-07 · Cuarentena y `dq_flags`
Tabla de cuarentena:
- [x ] **A. Una tabla común** (`source`, `source_file`, `source_position`, `check_id`, `reason`, `raw_record` como JSON, `run_id`) (Recomendada) — un solo lugar para el reporte; esquema uniforme.
- [ ] B. Una tabla por fuente con el esquema de esa fuente — tipada; 6 tablas.

Formato de `dq_flags`:
- [x ] **A. Lista de IDs de check** (p. ej. `['HR-09', 'STP-09']`) (Recomendada) — agregar un check no cambia el esquema; DuckDB y Athena soportan listas.
- [ ] B. Una columna booleana por check — fácil de filtrar; el esquema cambia con cada check nuevo.
- [ ] C. String delimitado — portable; hay que parsearlo.

Notas:

---

## Parte 2 — Consumidores y gold

### A-08 · Cómo servir a clinical y a biostats
- [x ] **A. Silver canónico + 2 marts gold:** uno diario para clinical y uno semanal para biostats, este último materializado como **snapshot inmutable por semana** (Recomendada) — una sola fuente de verdad; biostats puede reproducir cualquier análisis.
- [ ] B. Gold diario + el semanal como vista encima — sin duplicar datos; siempre muestra lo último, no es reproducible.
- [ ] C. Solo gold diario; biostats agrega por su cuenta — no cumple "different schema".

Notas:

### A-09 · Esquema de clinical (el brief no lo define)
- [x ] **A. Una fila por participante-día con todas las métricas diarias** (steps, HR, sueño de la noche que termina ese día, survey, `coverage_pct`, flags) (Recomendada) — lo que un equipo clínico revisa a diario; join-ready.
- [ ] B. Detalle por minuto refrescado a diario + una vista diaria — sirve si quieren ver lo que pasa dentro del día; más pesado.
- [ ] C. Preguntar al reclutador antes de decidir.

Notas:

### A-10 · Esquema de biostats ("different schema")
- [x ] **A. Una fila por participante-semana** con agregados (media, desviación, n de días válidos) + atributos del participante (chronotype, edad, género) desnormalizados (Recomendada) — listo para R/SAS/Python sin joins; claramente distinto del diario.
- [ ] B. Formato long: `(participant_id, week, metric, value)` — flexible para pivotear en software estadístico; se pierden los tipos y es menos legible.
- [ ] C. Una fila por participante con columnas por semana (`week1_steps`, `week2_steps`, …) — formato clásico de medidas repetidas (SPSS); el esquema cambia con la duración del estudio.
- [ ] D. Preguntar al reclutador antes de decidir.

Notas:

### A-11 · Definición de semana
- [x ] **A. Semana de estudio: días 1–7, 8–14, … desde el 2026-01-08 (jueves)** (Recomendada) — 4 semanas completas y comparables.
- [ ] B. Semana ISO (lunes a domingo) — sigue el calendario; 5 semanas, 2 de ellas parciales.

Notas:

### A-12 · Comparación por chronotype
Ponderación:
- [x ] **A. Promediar primero por participante y luego por cohorte** (Recomendada) — cada persona pesa lo mismo.
- [ ] B. Promediar sobre todas las noches / días — los participantes con más datos pesan más.

Alcance estadístico:
- [x ] **A. Descriptivo:** n participantes, media, mediana, desviación / IQR por cohorte y la diferencia entre cohortes (Recomendada) — dentro del alcance de data engineering; con ~25 por cohorte no se sobre-interpreta.
- [ ] B. A + test (Mann-Whitney U) e intervalos de confianza — más riguroso; scipy sería (nueva dependencia) o hay que implementarlo.
- [ ] C. Ajuste por edad / género (regresión) — fuera de alcance.

Notas:

### A-13 · Métricas para la query entregable (≥3, con comparación por chronotype) — puedes marcar varias
- [x ] **Promedio de `total_sleep_min`** (Recomendada)
- [x ] **Promedio de `sleep_efficiency_pct`** (Recomendada)
- [x ] **Steps diarios promedio** (Recomendada)
- [x ] **Hora media del punto medio del sueño** (Recomendada) — valida el chronotype: los vespertinos deberían dormir más tarde.
- [x ] `deep_sleep_pct` promedio
- [x ] HR en reposo (p. ej. HR medio durante el sueño)
- [x ] Minutos activos por día (steps > umbral; umbral en config)
- [x ] Scores promedio del survey (readiness, fatigue)

Notas:

---

## Parte 3 — Ingesta y ejecución

### A-15 · Fuente de la ingesta
- [x ] **A. Configurable: S3 o copia local; por defecto local, S3 documentado** (Recomendada) — el evaluador puede correrlo sin credenciales y el camino cloud queda demostrado. DuckDB lee S3 con su extensión `httpfs`, que se descarga en tiempo de ejecución.
- [ ] B. Solo S3 — fiel al brief; quien lo corra necesita acceso al bucket.
- [ ] C. Solo local — lo más simple; no demuestra la lectura desde cloud.

Notas:

### A-16 · Capa raw / bronze
- [x ] **A. Copia exacta de los archivos fuente (inmutable, por fecha de ingesta) + tabla bronze con los datos como texto y metadatos** (`source_file`, `source_position`, `ingested_at`, `run_id`) (Recomendada) — reproducible aunque cambie la fuente; `source_position` lo exige G-03.
- [ ] B. Solo la tabla bronze con metadatos; el raw es la fuente original — menos almacenamiento; si la fuente cambia, no se puede reproducir.
- [ ] C. Solo la copia de los archivos — inmutable; sin metadatos de linaje por registro.

Notas:

### A-17 · Modo de ejecución
- [x ] **A. Incremental por fecha (`--run-date D` reprocesa y sobrescribe la partición D) + modo `--full-refresh`** (Recomendada) — demuestra frescura diaria e idempotencia por partición. Ojo: la fuente no viene por fecha (un archivo por participante con los 28 días), así que la llegada diaria se simula filtrando.
- [ ] B. Siempre full refresh — trivialmente idempotente; no escala y el argumento de "diario" es débil.
- [ ] C. Full refresh ahora; el incremental queda documentado como evolución — menos trabajo; el evaluador no lo ve funcionando.

Notas:

### A-18 · Datos tardíos y backfill (depende de A-17)
- [x ] **A. Cada corrida diaria reprocesa los últimos N días (N en config) + backfill por rango (`--start` / `--end`)** (Recomendada) — absorbe datos tardíos sin intervención.
- [ ] B. Solo backfill manual por rango — simple; los datos tardíos esperan a que alguien los note.
- [ ] C. Nada (si en A-17 se elige full refresh, no hace falta).

Notas:

### A-19 · Clave de particionado
- [x ] **A. Por fecha (`study_date`) en los hechos; dimensiones sin particionar** (Recomendada) — coincide con la corrida diaria y la sobrescritura por partición; Athena filtra por fecha.
- [ ] B. Por participante — coincide con cómo vienen los archivos; malo para el incremental diario.
- [ ] C. Por fecha y participante — más fino; ~1,400 archivos pequeños (problema de small files).

Notas:

### A-20 · Publicación atómica (exigida por D-002)
- [x ] **A. Cada corrida escribe en `runs/<run_id>/` y al terminar bien se actualiza un puntero `current`** (Recomendada) — cambio atómico, rollback trivial, historial; necesita una política de retención.
- [ ] B. Escribir en staging y renombrar el directorio — simple; en S3 renombrar no es atómico.
- [ ] C. Un archivo DuckDB con transacción — atómico en local; no se traduce a S3 / Athena.

Notas:

### A-21 · Reporte de calidad de datos
- [x ] **A. JSON (para máquinas) + Markdown (para personas) por corrida, guardados con la corrida, + una tabla `dq_results` acumulada** (Recomendada) — revisable en el repo y con historial para ver tendencias.
- [ ] B. Solo JSON — fácil de procesar; incómodo de leer.
- [ ] C. HTML — más vistoso; más trabajo de mantener.

Notas:

---

## Parte 4 — Stack e ingeniería

### A-22 · Lenguaje y gestor de dependencias
- [x ] **A. Python 3.12 + uv con lockfile** (Recomendada) — rápido y reproducible; herramienta nueva para algunos.
- [ ] B. Python 3.12 + pip con `requirements.txt` fijado — universal; sin lock de dependencias transitivas (salvo con pip-tools).
- [ ] C. Python 3.12 + Poetry — maduro; más lento y pesado.

Notas:

### A-23 · Cómo se escriben las transformaciones
- [x ] **A. SQL en DuckDB para las transformaciones + Python para orquestar** (Recomendada) — sin dependencias extra; DuckDB cubre JSON anidado, regex y window functions (rachas del sensor).
- [ ] B. dbt-duckdb (nueva dependencia) — tests, linaje y docs incluidos; otra herramienta que aprender y configurar.
- [ ] C. Python con dataframes (polars) (nueva dependencia) — flexible; menos legible para analistas.

Notas:

### A-24 · Framework de calidad de datos
- [x ] **A. Checks propios (SQL + Python) en un catálogo con los IDs de `Checks.md`** (Recomendada) — sin dependencias; los frameworks no modelan cuarentena ni escalamiento por tasa (D-002).
- [ ] B. Great Expectations (nueva dependencia) — estándar de la industria; pesado; la cuarentena hay que construirla aparte.
- [ ] C. pandera o tests de dbt (nueva dependencia) — más livianos; mismo problema con la cuarentena.

Notas:

### A-25 · Estructura del repo
- [x ] **A. Esta estructura** (Recomendada):
  ```
  src/pipeline/   ingest, bronze, silver, gold, dq, publish, cli, config.py
  sql/            transformaciones SQL por capa
  tests/          unit/, integration/, fixtures/
  docs/           diagrama, Checks.md, decisiones
  Dockerfile  Makefile  README.md  DECISIONS.md
  ```
- [ ] B. Estructura plana (scripts en la raíz) — rápido de arrancar; difícil de mantener y testear.

¿Mover `1. Data Quality/` y `2. Architecture/` a `docs/` al final?
- [x ] **Sí** (Recomendada)
- [ ] No

Notas:

### A-26 · Contenerización
- [x ] **A. Un Dockerfile + Makefile (`make run`, `make test`)** (Recomendada) — mínimo necesario; docker-compose solo si en A-27 o aquí se suma otro servicio.
- [ ] B. docker-compose con MinIO (S3 local) + pipeline — la correspondencia local ↔ cloud es más fiel; un servicio extra.
- [ ] C. docker-compose con un orquestador (Dagster / Airflow) — muestra scheduling real; pesado.

Notas:

### A-27 · Orquestación
- [x ] **A. CLI + Makefile en local; en cloud, EventBridge Scheduler → tarea ECS Fargate diaria y semanal** (Recomendada) — simple; el código no depende del orquestador.
- [ ] B. Dagster (nueva dependencia) en local → Dagster+ o ECS — linaje de assets y UI; pesado para el tamaño.
- [ ] C. Airflow (nueva dependencia) → MWAA — estándar; lo más pesado; MWAA tiene costo fijo.

Notas:

### A-28 · Testing y CI
Framework:
- [x ] **A. pytest** (nueva dependencia) (Recomendada) — estándar, fixtures simples.
- [ ] B. unittest (librería estándar) — sin dependencias; más verboso.

Tipos de test (puedes marcar varios; los unitarios por regla los exige `CLAUDE.md`):
- [x ] **Unitarios por regla de limpieza, cada uno con su fixture** (Recomendado, obligatorio)
- [x ] **Integración end-to-end sobre un dataset pequeño de fixtures** (Recomendado)
- [x ] **Idempotencia: correr dos veces y comparar conteos y checksums** (Recomendado)
- [x ] Linter / formateador (ruff) (nueva dependencia)

CI:
- [x ] **A. GitHub Actions corriendo tests (y linter si se elige)** (Recomendada) — el evaluador ve los tests en verde.
- [ ] B. Sin CI; solo `make test`.

Notas:

### A-29 · Logging y monitoreo
- [x ] **A. Logs estructurados en JSON (logging estándar) con `run_id`; en cloud, CloudWatch Logs + alarma vía SNS ante ERROR o escalamiento** (Recomendada) — sin dependencias; listo para operar.
- [ ] B. Logs de texto simple — más legibles en local; difíciles de consultar.

Notas:

### A-30 · Mapeo local ↔ cloud
- [x ] **A. AWS serverless:** S3 (capas), ECR (imagen), ECS Fargate (mismo contenedor), EventBridge Scheduler, Glue Data Catalog + Athena (consultas), CloudWatch + SNS (alertas), IAM (Recomendada) — el mismo contenedor corre en ambos lados; se paga por uso; los datos ya están en S3 us-east-1.
- [ ] B. AWS Lambda / Batch en lugar de Fargate — Lambda tiene límite de 15 min y 10 GB; sirve hoy, no a escala.
- [ ] C. Un warehouse (Snowflake, Redshift, Databricks) — rendimiento y gobierno; costo fijo.

Notas:

---

## Parte 5 — Entrega y entrevista

### A-31 · Herramienta del diagrama
- [x ] **A. Mermaid en el README** (Recomendada) — versionado como código; GitHub lo renderiza.
- [ ] B. Excalidraw / draw.io exportado a PNG + archivo fuente — más libertad visual; dos archivos que mantener.
- [ ] C. Librería `diagrams` de Python (nueva dependencia) — íconos de AWS; otra dependencia.

Notas:

### A-32 · Seguridad de datos de salud
- [x ] **A. Sección en el README:** cifrado en reposo (SSE-KMS), IAM de mínimo privilegio por capa, cada equipo solo lee su mart, IDs ya seudonimizados (Recomendada) — suma sin desviar esfuerzo.
- [ ] B. Implementar algo (p. ej. enmascarar columnas) — demuestra más; fuera del alcance pedido.
- [ ] C. No mencionarlo.

Notas:

### A-33 · Evolución del esquema
- [x ] **A. Contrato explícito:** columna faltante → ERROR (FS-04); columna nueva → WARNING (FS-05) y se ignora hasta agregarla al contrato a propósito (Recomendada) — coherente con D-003; nada entra sin revisar.
- [ ] B. Las columnas nuevas se propagan automáticamente — menos mantenimiento; cambios silenciosos en los consumidores.

Notas:
