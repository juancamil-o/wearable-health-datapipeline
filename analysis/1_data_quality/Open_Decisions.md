# Decisiones abiertas — Calidad de datos

Formulario de decisión para cada `TBD` de `Checks.md`.

**Cómo llenarlo**
- Marca una opción por decisión con `[x]`. Las opciones están en orden de prioridad:
  la primera es la recomendada.
- Usa **Notas** para excepciones, condiciones o "decidir después del profiling".
- Cuando termines, avisa: las decisiones se registran en `DECISIONS.md` y se actualiza
  `Checks.md`.

Los checks relacionados están agrupados para que una decisión cubra varios `TBD`.

---

## Parte 0 — Propuestas que ya están en `Checks.md`

### P-01 · Separar checks de entrada e invariantes de salida
Afecta: `Checks.md`, secciones 0–7 vs 8.
Los checks de entrada detectan y alimentan la limpieza; los invariantes de salida
(PK única, FK, conciliación) son siempre ERROR. Sin esto, cualquier duplicado en los
datos crudos haría fallar todas las corridas.
- [x ] **A. Aceptar la separación** (Recomendada) — los duplicados se limpian en la entrada; solo es ERROR si alguno llega a la salida.
- [ ] B. Rechazarla — los duplicados crudos son ERROR; el pipeline no puede terminar si los datos tienen alguno.

Notas:

### P-02 · Severidades y acciones que no son `TBD`
Afecta: todas las filas de `Checks.md` con severidad/acción propuesta (incluido "eliminar duplicados exactos").
- [x ] **A. Aceptar todas como están** (Recomendada) — lo más rápido; cualquiera se puede cambiar después.
- [ ] B. Revisarlas una por una antes de aceptar.

Notas:

---

## Parte 1 — Reglas generales

### G-01 · Límites de rango: ¿inclusivos o exclusivos?
Afecta: todos los checks de rango.
- [x ] **A. Inclusivos `[min, max]`** (Recomendada) — coincide con cómo se definen las escalas (1–5 incluye 1 y 5) y con el diccionario ("0–30", "40–200").
- [ ] B. Semiabiertos `[min, max)` — naturales para ventanas de tiempo; incómodos para scores (readiness 10 quedaría inválido).
- [ ] C. Según el check — lo más flexible; más config y más margen de error.

Notas:

### G-02 · Normalización de strings antes de los checks de enum/formato
Afecta: FS-07 y todos los checks de enum / patrón.
- [x ] **A. Quitar espacios y BOM, normalizar mayúsculas/minúsculas por campo** (minúsculas en `gender`, `wear_site`, `stage`; mayúsculas en `chronotype` e IDs), contando cada cambio (Recomendada) — recupera valores válidos; cada normalización es una regla de limpieza con test + fixture + conteo.
- [ ] B. Solo espacios + BOM; una diferencia de mayúsculas es inválida — conservador; puede anular valores que eran válidos.
- [ ] C. Sin normalización — lo más simple; muchos falsos positivos.

Notas:

### G-03 · Duplicados en conflicto (misma clave, valores distintos)
Afecta: PAR-02, DEV-04, SUR-03, SLP-04, STP-06, HR-07 (los duplicados exactos ya se eliminan según P-02).
- [ ] **A. No quedarse con ninguno:** hechos → todas las copias a cuarentena; dimensiones → una fila con los campos en conflicto en null + flag (Recomendada) — sin elegir arbitrariamente; perder un minuto es despreciable; coherente con la regla 3 de D-002.
- [x ] B. Gana la última aparición en el archivo — determinístico; supone que el orden del archivo indica lo más reciente, y nada lo garantiza (no hay timestamp de ingesta por registro).
- [ ] C. Gana la primera aparición — determinístico; misma debilidad que B.
- [ ] D. Agregar los valores numéricos (promedio / máximo) — conserva el minuto; inventa un valor que nadie registró.

Excepción por fuente (opcional):

Notas:

---

## Parte 2 — Participantes y devices

### D-01 · El mismo `device_id` asignado a varios participantes (PAR-04)
- [x ] **A. Resolver con `device_metadata`** cuando confirme exactamente un par; si no, null + flag en todos los participantes afectados (Recomendada) — usa una segunda fuente antes de descartar el vínculo.
- [ ] B. Null + flag en todos los participantes afectados (WARNING) — simple; pierde el vínculo con el device en todos.
- [ ] C. ERROR — evita con certeza la multiplicación de filas en los joins; la corrida falla si esto existe en los datos.

Notas:

### D-02 · El par `(participant_id, device_id)` no coincide entre `participants.csv` y `device_metadata.csv` (DEV-03)
- [x ] **A. Desempatar con el SN de `device_label`;** si no coincide con ninguno, gana `participants.csv` (Recomendada) — una tercera evidencia independiente; algo más de lógica.
- [ ] B. Siempre gana `participants.csv` — es el registro de inscripción; `device_metadata` es contexto de calibración.
- [ ] C. Siempre gana `device_metadata.csv` — es el registro a nivel de device.

Notas:

### D-03 · Firmware del label vs `firmware_version` (DEV-09, DEV-11)
- [x ] **A. Siempre gana el label** (sobrescribir, contando las sobrescrituras) (Recomendada) — el diccionario dice que el label "siempre trae la versión real de firmware"; el valor original queda en raw.
- [ ] B. Rellenar desde el label solo cuando `firmware_version` está vacío; marcar las diferencias — conserva valores que el diccionario da a entender que están mal.
- [ ] C. Guardar ambas columnas más una resuelta — linaje completo en silver; redundante porque raw es inmutable.

Notas:

### D-04 · SN del label vs `device_id` (DEV-12)
- [x ] **A. Seguir lo que se decida en D-02** (Recomendada) — una sola regla coherente para la identidad del device.
- [ ] B. Gana la columna `device_id`; flag.
- [ ] C. Gana el SN del label.

Notas:

---

## Parte 3 — Wellness survey

### S-01 · Score que no es entero o está fuera de su escala (SUR-04, SUR-05)
- [ ] **A. Ese score a null + flag WARNING; la fila se queda** (Recomendada) — los cuatro scores son independientes; los válidos no se pierden.
- [ ] B. La fila completa a cuarentena — estricto; pierde hasta tres scores válidos.
- [x ] C. Recortar a la escala (p. ej. 7 → 5) / redondear decimales — conserva valores; inventa datos.
Notas:

---

## Parte 4 — Sueño

### SL-01 · Timestamps de sueño con `Z` u offset (SLP-06)
- [x ] **A. Convertir a la hora local del estudio (UTC-05:00), igual que en HR; contar las conversiones** (Recomendada) — una sola regla para todos los timestamps del dataset.
- [ ] B. Sesión a cuarentena — estricto; el diccionario solo documenta `Z` para HR.

Notas:

### SL-02 · La fecha de `sleep_end` no coincide con `date` (SLP-09)
- [x ] **A. Mantener `date`, flag WARNING** (Recomendada) — lo menos invasivo; revisarlo cuando el profiling muestre el patrón.
- [ ] B. Recalcular `date` desde `sleep_end`; flag — los timestamps son más precisos; puede crear un `(participant_id, date)` duplicado → G-03.
- [ ] C. Sesión a cuarentena.

Notas:

### SL-03 · `efficiency_pct` o `restlessness` fuera de rango (SLP-10, SLP-11)
- [x ] **A. Ese campo a null + flag WARNING; la sesión se queda** (Recomendada) — las métricas derivadas de las etapas siguen siendo válidas.
- [ ] B. Sesión a cuarentena — pierde una noche válida por un solo campo.
- [ ] C. Recortar al rango — inventa datos.

Notas:

### SL-04 · Número de etapas incorrecto (SLP-12)
- [ ] **A. `stages` vacío → QUARANTINE; con etapas pero ≠ número esperado → WARNING, se queda** (Recomendada) — las métricas se pueden calcular con las etapas presentes.
- [x ] B. Cualquier número ≠ esperado → QUARANTINE — estricto con el contrato documentado.
- [ ] C. WARNING para todos, incluido vacío (métricas de etapas en null).

Notas:

### SL-05 · El orden de etapas no es `light → deep → rem → light → awake` (SLP-14)
- [x ] **A. Ordenar las etapas por `start_time` y volver a verificar; si sigue desordenado → WARNING, se queda** (Recomendada) — arregla los arrays que solo estaban mezclados; las sumas por etapa no dependen del orden.
- [ ] B. WARNING, se queda, sin ordenar.
- [ ] C. Sesión a QUARANTINE — estricto con el contrato documentado.

Notas:

### SL-06 · Etapas no contiguas: huecos o solapamientos (SLP-16)
- [ ] **A. Hueco → WARNING, se queda; solapamiento → sesión a QUARANTINE** (Recomendada) — los solapamientos cuentan minutos dos veces e inflan `total_sleep_min`; los huecos solo restan.
- [x ] B. WARNING para ambos.
- [ ] C. QUARANTINE para ambos.

Notas:

### SL-07 · `duration_min` ≠ `end_time − start_time` (SLP-17)
- [x ] **A. Ganan los timestamps: recalcular `duration_min`; contar las correcciones** (Recomendada) — `duration_min` es un campo derivado ("debería ser igual a end − start").
- [ ] B. Gana `duration_min`.
- [ ] C. Ganan los timestamps si la diferencia es ≤ una tolerancia; si no, sesión a QUARANTINE (clave de config extra).

Redondeo a minutos enteros:
- [x ] **A. Al más cercano** (Recomendada)
- [ ] B. Hacia abajo (floor)

Notas:

### SL-08 · La primera/última etapa no coincide con `sleep_onset` / `sleep_end` (SLP-18)
- [ ] **A. WARNING, mantener `sleep_onset` / `sleep_end` reportados** (Recomendada) — lo menos invasivo; las métricas derivadas de las etapas no se ven afectadas.
- [x ] B. Recalcular `sleep_onset` / `sleep_end` desde las etapas — la sesión queda coherente internamente; sobrescribe valores reportados.
- [ ] C. Sesión a QUARANTINE.

Notas:

### SL-09 · Definición de las métricas de sueño (SLP-19 y métricas de gold)
`sleep_efficiency_pct`:
- [x ] **A. `total_sleep_min / suma(duration_min de todas las etapas, incl. awake) × 100`** (Recomendada) — sigue al diccionario ("calcular … desde el array stages").
- [ ] B. `total_sleep_min / (sleep_end − sleep_onset) × 100` — definición clínica estándar (tiempo dormido / tiempo en cama); igual a A cuando las etapas cubren toda la sesión.
- [ ] C. Usar el `efficiency_pct` reportado — contradice al diccionario.

`deep_sleep_pct`:
- [x ] **A. `deep_min / total_sleep_min × 100`** (Recomendada) — estándar: proporción del sueño.
- [ ] B. `deep_min / tiempo en cama × 100`.

Cuando la eficiencia reportada y la recalculada difieren:
- [x ] **A. Publicar la recalculada; conservar la reportada como `reported_efficiency_pct`** (Recomendada)
- [ ] B. Publicar solo la recalculada.

Notas:

---

## Parte 5 — Datos por minuto (steps y heart rate)

### M-01 · Timestamp con segundos ≠ `00` (STP-04, HR-05)
- [x ] **A. Truncar al minuto (floor); contar las correcciones** (Recomendada) — asigna el registro al minuto en que ocurrió; los choques resultantes van a eliminación de duplicados exactos o a G-03.
- [ ] B. Redondear al minuto más cercano.
- [ ] C. Registro a QUARANTINE.

Notas:

### M-02 · Choque al convertir timestamps con `Z` (HR-04)
- [x ] **A. Aplicar G-03** (idénticos → se elimina uno; distintos → según G-03) (Recomendada) — una sola regla de duplicados en todas partes.
- [ ] B. Gana el registro local naive — es el formato dominante.
- [ ] C. Gana el registro `Z` convertido.

Notas:

### M-03 · Días con poca cobertura de minutos (STP-10, HR-12)
- [x ] **A. Mantener el día en las tablas diarias con una columna `coverage_pct` + flag bajo el umbral; excluir los días marcados de los agregados por cohorte** (Recomendada) — clinical ve todo; las comparaciones no se sesgan por días parciales.
- [ ] B. Quitar de gold los días bajo el umbral.
- [ ] C. Sin umbral; solo reportar la cobertura.

Notas:

### M-04 · Sensor de heart rate pegado (HR-11)
Detección:
- [x ] **A. Racha de `heart_rate_bpm` idénticos ≥ N minutos; N elegido a partir de la distribución de rachas que muestre el profiling** (Recomendada) — simple; el HR real rara vez se queda en el mismo entero mucho tiempo, ni siquiera durante el sueño.
- [ ] B. A + steps > 0 durante la racha (HR plano mientras se mueve) — menos falsos positivos; no detecta sensores pegados en reposo.
- [ ] C. Varianza móvil ≈ 0 en una ventana — también detecta casi-pegados con jitter; más complejo, más falsos positivos.

Acción:
- [x ] **A. Las filas de la racha a QUARANTINE** (el HR queda null en esos minutos; los steps no se afectan) (Recomendada)
- [ ] B. Se quedan con flag WARNING.
- [ ] C. Interpolar — inventa datos clínicos.

¿Incluir el primer valor de la racha (probablemente real)?
- [x ] **A. Toda la racha a cuarentena** (Recomendada) — más simple; un minuto es despreciable.
- [ ] B. Conservar el primer valor.

Notas:

---

## Parte 6 — Valores de config

### C-01 · Cómo fijar los umbrales que el diccionario no da
- [x ] **A. Después del profiling:** se reportan las distribuciones y tú eliges cada valor (Recomendada) — valores basados en estos datos.
- [ ] B. Valores fisiológicos / de literatura ahora — más rápido; pueden no ajustarse a este dataset.

Notas:

### Valores tomados del diccionario de datos (confirmar)

| Clave | Valor | Fuente | ¿OK? |
|---|---|---|---|
| `STUDY_START` / `STUDY_END` | 2026-01-08 / 2026-02-04 | Encabezado del diccionario | [x ] |
| `STUDY_UTC_OFFSET` | −05:00 | Nota de timestamps de HR | [x ] |
| `EXPECTED_PARTICIPANTS` | 50 | Encabezado del diccionario | [x ] |
| `EXPECTED_STUDY_DAYS` | 28 | Encabezado del diccionario | [x ] |
| `MINUTES_PER_DAY` | 1440 | steps / HR | [x ] |
| `PARTICIPANT_ID_PATTERN` | `^P\d{3}$` (P001–P050) | participants | [x ] |
| `DEVICE_ID_PATTERN` | `^FBT-\d{4}-[0-9A-F]{8}$` (sufijo hexadecimal según el ejemplo — confirmar vs alfanumérico) | participants | [x ] |
| `FIRMWARE_PATTERN` | `^\d+\.\d+\.\d+$` | ejemplo de device_metadata | [x ] |
| `GENDER_VALUES` | `male`, `female` | participants | [x ] |
| `CHRONOTYPE_VALUES` | `A`, `B` | participants | [x ] |
| `WEAR_SITE_VALUES` | `wrist_dominant`, `wrist_nondominant` | device_metadata | [x ] |
| `SURVEY_SCORE_RANGES` | fatigue 1–5, stress 1–5, readiness 0–10, sleep quality 1–5 | wellness_survey | [x ] |
| `STAGE_VALUES` | `light`, `deep`, `rem`, `awake` | sleep | [x ] |
| `EXPECTED_STAGE_ORDER` / `EXPECTED_STAGE_COUNT` | light → deep → rem → light → awake / 5 | sleep | [x ] |
| `RESTLESSNESS_MIN` / `MAX` | 0 / 1 | sleep | [x ] |
| `EFFICIENCY_PCT_MIN` / `MAX` | 0 / 100 | es un porcentaje (no lo dice explícitamente) | [x ] |
| `STEPS_SOFT_MAX` | 30 | steps ("0–30 steps/minute") | [x ] |
| `HR_SOFT_MIN` / `HR_SOFT_MAX` | 40 / 200 | heart_rate ("Expected range") | [x ] |
| `STEPS_HARD_MIN` | 0 | los steps no pueden ser negativos | [x ] |

### Valores que el diccionario no da (se fijan según C-01)
`AGE_MIN/MAX`, `HEIGHT_CM_MIN/MAX`, `MAX_HR_MIN/MAX`, `MAX_HR_OFFSET_TOLERANCE`,
`STEPS_HARD_MAX`, `HR_HARD_MIN/MAX`, `SLEEP_DURATION_MIN_H/MAX_H`,
`EFFICIENCY_TOLERANCE_PCT`, `STUCK_SENSOR_MIN_RUN_MINUTES`, `MIN_DAY_COVERAGE`,
`STEPS_DURING_SLEEP_MAX`, `QUARANTINE_RATE_MAX`
(+ una tolerancia de duración si en SL-07 se elige la opción C).
