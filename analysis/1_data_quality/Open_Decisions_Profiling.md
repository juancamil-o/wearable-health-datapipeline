# Decisiones abiertas — Después del profiling

Formulario para lo que el profiling dejó abierto. Fuente: `Profiling_Crosscheck.md` (misma
carpeta) y `analysis/0_profiling/findings.md`. "Hallazgo X" = hallazgo del profiling;
"check X" = ID de `Checks.md`.

**Cómo llenarlo**
- Marca una opción por decisión con `[x]`. Las opciones están en orden de prioridad:
  la primera es la recomendada.
- Usa **Notas** para excepciones o condiciones.
- Cuando termines, avisa: las decisiones se registran en `DECISIONS.md` (D-010) y se actualiza
  `Checks.md`.

Ninguna opción agrega dependencias.

---

## Parte 1 — Sin regla todavía

### PF-01 · `data/raw/data_dictionary.md` (hallazgo INV-02)
Archivo no documentado dentro del snapshot, más nuevo que los datos (2026-08-31 vs 2026-07-22).
No se ha leído.
- [x] **A. Leerlo ahora y compararlo con el PDF; el PDF sigue siendo la referencia hasta revisar las diferencias. La ingesta lo copia al raw (copia exacta) pero no lo carga en bronze** (Recomendada) — puede aclarar o contradecir reglas ya decididas; mejor saberlo antes de implementar.
- [ ] B. Ignorarlo: el PDF es la única referencia — lo más simple; arriesga perder información más reciente.
- [ ] C. Tratarlo como el diccionario autoritativo — es más reciente y viaja con los datos; no sabemos qué dice.

Notas:

### PF-02 · `steps` con `_unit = "steps_per_hour"` (hallazgos INV-07, STP-04)
3 participantes (P005, P033, P038), 120,966 registros (6 % de steps). Todos los valores no cero
son múltiplos de 60; los totales diarios son ≈ 52 veces los del resto.
- [x ] **A. Convertir a pasos/minuto (÷ 60), contar la conversión y marcar los registros con WARNING** (Recomendada) — la estructura ×60 es clara y deja comparables a los 3 participantes; es una hipótesis que la fuente no confirma, por eso el flag.
- [ ] B. Dejar los valores y marcar WARNING; excluir a esos participantes de las métricas de pasos — no inventa una conversión; pierde 3 participantes en pasos.
- [ ] C. Registros a QUARANTINE — el más conservador; **las 3 tasas de cuarentena serían 100 % y escalarían a ERROR (XS-05), así que el pipeline no terminaría**.
- [ ] D. Dejarlos sin cambios — contamina los totales de pasos y la comparación de cohortes.

Los 3 registros de P005 sin `_unit` (todos con segundos ≠ 00; uno sobrevive a M-01 + G-03):
- [x ] **A. La etiqueta vale para todo el archivo: tratarlos igual que los etiquetados** (Recomendada) — sus valores también son múltiplos de 60.
- [ ] B. Tratarlos según su propia etiqueta (sin conversión).

Notas:

### PF-03 · Qué minutos pertenecen a una etapa / sesión de sueño (hallazgo XF-10)
Las etapas tienen segundos (p. ej. `22:54:29`); steps y HR son minutos enteros. Lo usan el
resting HR (D-005) y los checks XS-02 y XS-03.
- [ x] **A. El minuto `T` pertenece a la etapa si `start_time ≤ T < end_time`** (Recomendada) — sin redondear nada; cada minuto queda en una sola etapa; es la regla usada en el profiling.
- [ ] B. Truncar los límites de las etapas al minuto (floor) — coherente con M-01; desplaza la etapa hasta 59 s hacia atrás.
- [ ] C. Redondear los límites al minuto más cercano.
- [ ] D. Asignar el minuto a la etapa que cubre la mayor parte — el más preciso; el más complejo.

Notas:

### PF-04 · Heart rate de los 3 participantes `steps_per_hour` (hallazgo HR-06)
P005, P033 y P038: HR ≈ 55 bpm más alto todos los días de 07:00 a 21:59 (≈ 75,600 registros);
normal de noche. Todo dentro de 40–200, así que ningún check de rango lo detecta.
- [x ] **A. Nuevo check: WARNING en todo el HR de esos participantes y excluirlos de los agregados de cohorte de HR** (Recomendada) — no inventa una corrección; evita sesgar la comparación por cronotipo; sigue el precedente de M-03 (excepción a A-12a).
- [ ] B. Solo WARNING (entra a los agregados, según A-12a) — visible pero sesga las medias de HR.
- [ ] C. HR de esos participantes a QUARANTINE — **tasa de cuarentena 100 % en 3 archivos → escalaría a ERROR (XS-05)**.
- [ ] D. Sin acción.

Notas:

---

## Parte 2 — Decisiones aceptadas que el profiling contradice

### PF-05 · Ventana de la sesión de sueño: revisar SL-08 (hallazgo SLP-02, check SLP-18)
En 1,397 de 1,400 sesiones, `sleep_end` = fin de la última etapa no-awake = inicio de `awake`;
la etapa `awake` dura 19–149 min **después** de `sleep_end`. SL-08 (recalcular `sleep_end`
desde la última etapa) lo movería 19–149 min más tarde y la sesión absorbería el `awake`.
- [ x] **A. Revertir SL-08: mantener `sleep_onset` / `sleep_end` reportados (`sleep_end` = despertar). SLP-18 pasa a verificar que la primera etapa empiece en `sleep_onset` y que la última etapa no-awake termine en `sleep_end` (WARNING si no)** (Recomendada) — coincide con el diccionario y con 1,397 sesiones; el resting HR y el punto medio no incluyen tiempo despierto.
- [ ] B. Mantener SL-08 como está (sesión = hasta el fin de la última etapa, incluye `awake`) — sesión = tiempo en cama; `sleep_end` deja de ser el despertar.
- [ ] C. Guardar ambos: `sleep_end` (despertar) y `in_bed_end` (fin de la última etapa) — no pierde nada; agrega una columna (cambio de esquema, requiere aprobación).

Notas:

### PF-06 · `sleep_end` 12–15.5 h después del fin del sueño (hallazgo SLP-03, 3 sesiones)
P026 2026-01-23, P035 2026-01-20, P039 2026-01-14: `sleep_end` en la tarde/noche del día de
despertar; las etapas terminan en la mañana. Si en PF-05 eliges B, SL-08 ya las corrige.
- [x ] **A. Si `sleep_end` > fin de la última etapa no-awake: reemplazar `sleep_end` por ese fin; contar y marcar WARNING** (Recomendada) — en las otras 1,397 sesiones son el mismo instante; evita 12–15 h de vigilia dentro del resting HR.
- [ ] B. Solo WARNING, sin corregir (SLP-08 las marca por duración) — el resting HR incluiría horas despierto.
- [ ] C. Sesión a QUARANTINE.

Notas:

### PF-07 · Check SLP-19 (`efficiency_pct` reportado vs recalculado) y el valor 50.0 (hallazgo SLP-05)
Con la fórmula de SL-09, la eficiencia reportada coincide (±0.1) en solo 2 de 1,400 sesiones;
diferencia mediana 12.2, p95 19.2. El reportado no sigue ninguna fórmula derivable de las etapas.
- [x ] **A. Mantener SL-09 (publicar la recalculada; guardar la reportada como `reported_efficiency_pct`) y convertir SLP-19 en una métrica del reporte de DQ, sin flag por fila** (Recomendada) — un flag en casi todas las filas no informa nada.
- [ ] B. Mantener SLP-19 con `EFFICIENCY_TOLERANCE_PCT` = 20 — marca 54 sesiones (3.9 %).
- [ ] C. Mantener SLP-19 con una tolerancia baja (p. ej. 5) — marca casi todas.

`efficiency_pct` = 50.0 exacto (16 sesiones, 13 participantes; pico anómalo):
- [ x] **A. Tratarlo como valor válido** (Recomendada) — está en rango y, con la opción A de arriba, no alimenta ninguna métrica.
- [ ] B. Null + WARNING (sospecha de valor por defecto).

Notas:

---

## Parte 3 — Confirmar efectos de reglas ya aceptadas

### PF-08 · Primer día con fecha 2026-01-10 (hallazgos STP-01, XF-11; P010, P019, P022, P025)
Con G-03 + P-02 gana el bloque posterior del 2026-01-10 y el primer bloque se descarta;
el 2026-01-08 queda vacío (cobertura 0 %, marcado por M-03). Los datos no permiten saber si el
primer bloque era del 01-08.
- [ x] **A. Confirmar el resultado de G-03 y agregar un check de reporte (WARNING) "bloque de día repetido", para que se vea en el reporte de DQ** (Recomendada) — explícito y verificable; no inventa un día.
- [ ] B. Re-fechar el primer bloque al 2026-01-08 (−2 días) como regla de limpieza — recupera un día; sin evidencia que lo respalde (XF-11).
- [ ] C. Ambos bloques del 2026-01-10 a QUARANTINE — más conservador; pierde 2 días por participante.

Notas:

### PF-09 · Registros con segundos ≠ 00 (hallazgos STP-03, HR-02)
Con M-01 (floor) + G-03 (gana el último en el archivo): 25 minutos en choque por fuente.
En heart rate, 23 de 25 tienen valores distintos y **en 13 gana el valor inyectado** porque
aparece después en el archivo.
- [ x] **A. Antes de G-03: si existe un registro exacto del mismo minuto (segundos = 00), descartar el de segundos ≠ 00 (contado); si no existe, aplicar M-01** (Recomendada) — conserva el valor de la grilla; los inyectados en steps solo repiten el minuto anterior.
- [ ] B. Confirmar M-01 + G-03 tal cual — una regla menos; el resultado depende del orden del archivo.
- [ ] C. Todo registro con segundos ≠ 00 a QUARANTINE (cambia M-01).

Notas:

---

## Parte 4 — Valores de umbrales (D-003 C-01)

Valores observados en el profiling entre paréntesis. Marca una opción por fila o escribe otro
valor en Notas.

### T-01 · `AGE_MIN` / `AGE_MAX` (PAR-05; observado 25–59)
- [ x] **A. 18 / 100** (Recomendada) — estudio de adultos; no marca a nadie hoy.
- [ ] B. 18 / 90
- [ ] C. 25 / 59 (rango observado) — cualquier participante nuevo fuera del rango se marca.

### T-02 · `HEIGHT_CM_MIN` / `HEIGHT_CM_MAX` (PAR-06; observado 163–195)
- [x ] **A. 100 / 250** (Recomendada) — solo atrapa errores imposibles (unidades, dígitos).
- [ ] B. 140 / 220

### T-03 · `MAX_HR_MIN` / `MAX_HR_MAX` (PAR-09; observado 157–203)
- [x ] **A. 120 / 230** (Recomendada) — cubre 220 − edad para 18–100 años con margen; no marca a nadie hoy.
- [ ] B. 140 / 220 — tampoco marca a nadie hoy; más estricto con datos futuros.

### T-04 · `MAX_HR_OFFSET_TOLERANCE` (PAR-10, solo flag; offsets observados −28 a +37)
- [x ] **A. 40** (Recomendada) — 0 flags hoy; atrapa solo errores groseros.
- [ ] B. 20 — marca 9 participantes.
- [ ] C. 10 — marca 20 participantes.

### T-05 · `SLEEP_DURATION_MIN_H` / `SLEEP_DURATION_MAX_H` (SLP-08)
Observado de `sleep_onset` a `sleep_end`: 2.8–11.7 h sin las 3 sesiones de PF-06 (18.6–22.1 h).
- [ x] **A. 2 / 16** (Recomendada) — no marca ninguna sesión normal; las 3 de PF-06 sí, si no se corrigen.
- [ ] B. 3 / 12 — marca 2 sesiones cortas (2.8 h y 2.98 h).
- [ ] C. 4 / 11

### T-06 · `STEPS_HARD_MAX` (STP-08, QUARANTINE; por minuto, después de PF-02)
Observado: máximo 55 en archivos sin etiqueta; 2,460 en archivos etiquetados (= 41/min tras ÷ 60);
centinela 1,000,000.
- [x ] **A. 300** (Recomendada) — por encima de cualquier cadencia humana; solo atrapa los 1,000,000. Si en PF-02 no se convierte, pondría en cuarentena casi todos los datos etiquetados.
- [ ] B. 1,000
- [ ] C. 10,000

### T-07 · `HR_HARD_MIN` / `HR_HARD_MAX` (HR-08, QUARANTINE; válidos observados 42–136; centinelas −10 y 999)
- [x ] **A. 25 / 250** (Recomendada) — solo atrapa los centinelas.
- [ ] B. 30 / 220
- [ ] C. 0 / 300 — también atrapa los centinelas, pero aceptaría 0 bpm.

### T-08 · `STUCK_SENSOR_MIN_RUN_MINUTES` (HR-11; corrida ordinaria más larga 8 min; las 2 trabadas 180 min)
Cualquier valor de 9 a 180 selecciona hoy las mismas 2 corridas.
- [x ] **A. 30** (Recomendada) — 30 min con el mismo bpm no es fisiológico; detecta fallas más cortas en el futuro.
- [ ] B. 60
- [ ] C. 120 ("por horas", según el diccionario)

### T-09 · `MIN_DAY_COVERAGE` (STP-10, HR-12; días incompletos: 0 % o 75 %; el resto 100 %)
- [x ] **A. 0.80** (Recomendada) — los 3 días con el hueco de 6 h quedan marcados y fuera de los agregados de cohorte (falta media jornada activa).
- [ ] B. 0.70 — esos 3 días cuentan como completos.
- [ ] C. 0.95

### T-10 · `STEPS_DURING_SLEEP_MAX` (XS-02, WARNING)
Hoy no está definida la unidad. Observado por sesión (archivos sin etiqueta): pasos/min durante
etapas no-awake mediana 0.16, p95 1.17, p99 1.81, máx 4.35.
- [x ] **A. Promedio de pasos/min durante el sueño ≤ 2.0** (Recomendada) — marca 9 de 1,312 sesiones (0.7 %).
- [ ] B. Promedio ≤ 1.0 — marca 89 sesiones (6.8 %).
- [ ] C. Total de pasos por sesión ≤ 1,000 (observado: mediana 63, p99 992).

### T-11 · `QUARANTINE_RATE_MAX` (XS-05, escala a ERROR; máximo hoy ≈ 0.99 % en la encuesta por P999)
- [x ] **A. 5 %** (Recomendada) — 5 veces el máximo actual; un cambio de formato en la fuente lo supera de sobra.
- [ ] B. 2 %
- [ ] C. 10 %

### T-12 · `ACTIVE_MINUTE_STEPS_THRESHOLD` (D-005; minuto activo = `steps` > umbral)
Observado (archivos sin etiqueta): mediana 5, p95 18, p99 31, máximo 55. Los umbrales de la
literatura (≈ 100 pasos/min) darían 0 minutos activos en estos datos.
- [x ] **A. 19 (≥ 20 pasos/min)** (Recomendada) — 3.7 % de los minutos, ≈ 54 min/día.
- [ ] B. 9 (≥ 10 pasos/min) — 28 % de los minutos, ≈ 400 min/día.
- [ ] C. 30 (= `STEPS_SOFT_MAX`; solo ráfagas) — 1 % de los minutos, ≈ 15 min/día.

### T-13 · `LOOKBACK_DAYS` (D-006 A-18)
- [x ] **A. 3** (Recomendada) — cubre la sesión de sueño que necesita HR de D−1 y llegadas tardías cortas.
- [ ] B. 7
- [ ] C. 1

### T-14 · `RUN_RETENTION_DAYS` (D-006 A-20; los snapshots semanales nunca se borran)
- [x ] **A. 30** (Recomendada)
- [ ] B. 7
- [ ] C. 90

Notas (Parte 4):
