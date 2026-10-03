# Decision record — Data quality

Record of the data-quality decision form (one decision per `TBD` in `Checks.md`), decided on
2026-10-01. Each entry shows the decision taken, the rejected alternatives with the one-line
trade-off considered at the time, and where it is recorded. *(recommended)* marks the option the
form recommended. The binding text is `DECISIONS.md`: if this record and `DECISIONS.md` differ,
`DECISIONS.md` wins. The form was originally written in Spanish.

---

## Part 0 — Proposals already in `Checks.md`

### P-01 · Separate input checks from output invariants
Affects: `Checks.md`, sections 0–7 vs 8. Input checks detect and feed cleaning; output invariants
(unique PK, FK, reconciliation) are always ERROR. Without the split, any duplicate in the raw data
would fail every run.

**Decision:** A. Accept the split — duplicates are cleaned on input; it is an ERROR only if one
reaches the output. *(recommended)*

**Rejected alternatives:**
- B. Reject it — raw duplicates are ERROR; the pipeline cannot finish if the data has any.

**Recorded in:** DECISIONS.md D-003 P-01.

### P-02 · Severities and actions that are not `TBD`
Affects: every `Checks.md` row with a proposed severity / action (including "drop exact duplicates").

**Decision:** A. Accept them all as proposed — fastest; any of them can be changed later.
*(recommended)*

**Rejected alternatives:**
- B. Review them one by one before accepting.

**Recorded in:** DECISIONS.md D-003 P-02.

---

## Part 1 — General rules

### G-01 · Range bounds: inclusive or exclusive?
Affects: every range check.

**Decision:** A. Inclusive `[min, max]` — matches how the scales are defined (1–5 includes 1 and 5)
and the dictionary ("0–30", "40–200"). *(recommended)*

**Rejected alternatives:**
- B. Half-open `[min, max)` — natural for time windows; awkward for scores (readiness 10 would be
  invalid).
- C. Per check — most flexible; more config and more room for error.

**Recorded in:** DECISIONS.md D-003 G-01.

### G-02 · String normalization before enum / format checks
Affects: FS-07 and every enum / pattern check.

**Decision:** A. Trim whitespace and BOM, normalize case per field (lowercase `gender`, `wear_site`,
`stage`; uppercase `chronotype` and IDs), counting each change — recovers valid values; each
normalization is a cleaning rule with test + fixture + count. *(recommended)*

**Rejected alternatives:**
- B. Whitespace + BOM only; a case difference is invalid — conservative; may null values that were
  valid.
- C. No normalization — simplest; many false positives.

**Recorded in:** DECISIONS.md D-003 G-02.

### G-03 · Conflicting duplicates (same key, different values)
Affects: PAR-02, DEV-04, SUR-03, SLP-04, STP-06, HR-07 (exact duplicates are already dropped under
P-02).

**Decision:** B. The last occurrence in the source file wins — deterministic; assumes file order
means most recent, which nothing guarantees (there is no per-record ingestion timestamp).
Applies to facts and dimensions.

**Rejected alternatives:**
- A. Keep none: facts → every copy to quarantine; dimensions → one row with the conflicting fields
  null + flag — no arbitrary choice; losing a minute is negligible; consistent with D-002 rule 3.
  *(recommended)*
- C. The first occurrence wins — deterministic; same weakness as B.
- D. Aggregate the numeric values (mean / max) — keeps the minute; invents a value nobody recorded.

**Recorded in:** DECISIONS.md D-003 G-03. *Later: D-010 PF-09 adds a precedence rule before G-03
for records with seconds ≠ `00`.*

---

## Part 2 — Participants and devices

### D-01 · The same `device_id` assigned to several participants (PAR-04)

**Decision:** A. Resolve with `device_metadata` when it confirms exactly one pair; otherwise null +
flag on every affected participant — uses a second source before dropping the link.
*(recommended)*

**Rejected alternatives:**
- B. Null + flag on every affected participant (WARNING) — simple; loses the device link for all
  of them.
- C. ERROR — certainly prevents row multiplication in joins; the run fails if this exists in the
  data.

**Recorded in:** DECISIONS.md D-003 D-01.

### D-02 · `(participant_id, device_id)` differs between `participants.csv` and `device_metadata.csv` (DEV-03)

**Decision:** A. Break the tie with the SN parsed from `device_label`; if it matches neither,
`participants.csv` wins — a third, independent piece of evidence; a bit more logic.
*(recommended)*

**Rejected alternatives:**
- B. `participants.csv` always wins — it is the enrolment record; `device_metadata` is calibration
  context.
- C. `device_metadata.csv` always wins — it is the device-level record.

**Recorded in:** DECISIONS.md D-003 D-02.

### D-03 · Label firmware vs `firmware_version` (DEV-09, DEV-11)

**Decision:** A. The label always wins (overwrite, counting overwrites) — the dictionary says the
label "always carries the true firmware version"; the original value stays in raw.
*(recommended)*

**Rejected alternatives:**
- B. Fill from the label only when `firmware_version` is blank; flag differences — keeps values the
  dictionary implies are wrong.
- C. Keep both columns plus a resolved one — full lineage in silver; redundant because raw is
  immutable.

**Recorded in:** DECISIONS.md D-003 D-03.

### D-04 · Label SN vs `device_id` (DEV-12)

**Decision:** A. Follow whatever D-02 decides — one consistent rule for device identity.
*(recommended)*

**Rejected alternatives:**
- B. The `device_id` column wins; flag.
- C. The label SN wins.

**Recorded in:** DECISIONS.md D-003 D-04.

---

## Part 3 — Wellness survey

### S-01 · Score that is not an integer or is outside its scale (SUR-04, SUR-05)

**Decision:** C. Clamp to the scale (e.g. 7 → 5) / round decimals — keeps values; invents data.
Final rule in DECISIONS.md: clamp out-of-scale values, round non-integer numeric values half up,
WARNING flag on every clamped / rounded score; a non-numeric score is set to null + WARNING and the
row stays (survey-only exception to FS-06).

**Rejected alternatives:**
- A. That score to null + WARNING flag; the row stays — the four scores are independent; valid
  ones are not lost. *(recommended)*
- B. The whole row to quarantine — strict; loses up to three valid scores.

**Recorded in:** DECISIONS.md D-003 S-01.

---

## Part 4 — Sleep

### SL-01 · Sleep timestamps with `Z` or an offset (SLP-06)

**Decision:** A. Convert to study-local time (UTC−05:00), as for heart rate; count conversions —
one rule for every timestamp in the dataset. *(recommended)*

**Rejected alternatives:**
- B. Session to quarantine — strict; the dictionary documents `Z` only for heart rate.

**Recorded in:** DECISIONS.md D-003 SL-01.

### SL-02 · The date of `sleep_end` differs from `date` (SLP-09)

**Decision:** A. Keep `date`, WARNING flag — least invasive; revisit when profiling shows the
pattern. *(recommended)*

**Rejected alternatives:**
- B. Recompute `date` from `sleep_end`; flag — timestamps are more precise; may create a duplicate
  `(participant_id, date)` → G-03.
- C. Session to quarantine.

**Recorded in:** DECISIONS.md D-003 SL-02.

### SL-03 · `efficiency_pct` or `restlessness` out of range (SLP-10, SLP-11)

**Decision:** A. That field to null + WARNING flag; the session stays — stage-derived metrics are
still valid. *(recommended)*

**Rejected alternatives:**
- B. Session to quarantine — loses a valid night over one field.
- C. Clamp to the range — invents data.

**Recorded in:** DECISIONS.md D-003 SL-03.

### SL-04 · Wrong number of stages (SLP-12)

**Decision:** B. Any count ≠ expected (empty included) → QUARANTINE — strict with the documented
contract.

**Rejected alternatives:**
- A. Empty `stages` → QUARANTINE; stages present but ≠ expected count → WARNING, kept — metrics can
  be computed from the stages present. *(recommended)*
- C. WARNING for all, empty included (stage metrics null).

**Recorded in:** DECISIONS.md D-003 SL-04.

### SL-05 · Stage order is not `light → deep → rem → light → awake` (SLP-14)

**Decision:** A. Sort the stages by `start_time` and re-check; if still out of order → WARNING,
kept — fixes arrays that were only shuffled; per-stage sums do not depend on order.
*(recommended)*

**Rejected alternatives:**
- B. WARNING, kept, without sorting.
- C. Session to QUARANTINE — strict with the documented contract.

**Recorded in:** DECISIONS.md D-003 SL-05.

### SL-06 · Non-contiguous stages: gaps or overlaps (SLP-16)

**Decision:** B. WARNING for both; the session stays.

**Rejected alternatives:**
- A. Gap → WARNING, kept; overlap → session to QUARANTINE — overlaps count minutes twice and
  inflate `total_sleep_min`; gaps only subtract. *(recommended)*
- C. QUARANTINE for both.

**Recorded in:** DECISIONS.md D-003 SL-06.

### SL-07 · `duration_min` ≠ `end_time − start_time` (SLP-17)

**Decision:** A. Timestamps win: recompute `duration_min`; count corrections — `duration_min` is a
derived field ("should equal end − start"). *(recommended)*

**Rejected alternatives:**
- B. `duration_min` wins.
- C. Timestamps win if the difference is within a tolerance; otherwise session to QUARANTINE (an
  extra config key).

**Decision (rounding to whole minutes):** A. To the nearest minute (half up, per DECISIONS.md).
*(recommended)*

**Rejected alternatives:**
- B. Down (floor).

**Recorded in:** DECISIONS.md D-003 SL-07.

### SL-08 · First / last stage does not match `sleep_onset` / `sleep_end` (SLP-18)

**Decision:** B. Recompute `sleep_onset` / `sleep_end` from the stages — the session becomes
internally consistent; overwrites reported values.
**Superseded by D-010 PF-05 / PF-06:** profiling showed that `sleep_end` is the wake-up time and
the `awake` stage lies after it, so the reported values are kept (`sleep_end` is corrected only when
it is later than the last non-awake stage).

**Rejected alternatives:**
- A. WARNING, keep the reported `sleep_onset` / `sleep_end` — least invasive; stage-derived metrics
  are unaffected. *(recommended; essentially what D-010 later adopted)*
- C. Session to QUARANTINE.

**Recorded in:** DECISIONS.md D-003 SL-08 (superseded), D-010 PF-05, PF-06.

### SL-09 · Sleep metric definitions (SLP-19 and gold metrics)

**Decision (`sleep_efficiency_pct`):** A. `total_sleep_min / sum(duration_min of all stages, incl.
awake) × 100` — follows the dictionary ("compute … from the stages array"). *(recommended)*

**Rejected alternatives:**
- B. `total_sleep_min / (sleep_end − sleep_onset) × 100` — standard clinical definition (time
  asleep / time in bed); equal to A when the stages cover the whole session.
- C. Use the reported `efficiency_pct` — contradicts the dictionary.

**Decision (`deep_sleep_pct`):** A. `deep_min / total_sleep_min × 100` — standard: share of sleep.
*(recommended)*

**Rejected alternatives:**
- B. `deep_min / time in bed × 100`.

**Decision (when reported and recomputed efficiency differ):** A. Publish the recomputed value;
keep the reported one as `reported_efficiency_pct`. *(recommended)*

**Rejected alternatives:**
- B. Publish only the recomputed value.

**Recorded in:** DECISIONS.md D-003 SL-09. *Later: D-010 PF-07 turns check SLP-19 into a DQ-report
metric.*

---

## Part 5 — Minute data (steps and heart rate)

### M-01 · Timestamp with seconds ≠ `00` (STP-04, HR-05)

**Decision:** A. Floor to the minute; count corrections — assigns the record to the minute it
occurred in; resulting collisions go to exact-duplicate removal or G-03. *(recommended)*

**Rejected alternatives:**
- B. Round to the nearest minute.
- C. Record to QUARANTINE.

**Recorded in:** DECISIONS.md D-003 M-01. *Amended by D-010 PF-09: a whole-minute record for the
same minute takes precedence.*

### M-02 · Collision after converting `Z` timestamps (HR-04)

**Decision:** A. Apply G-03 (identical → drop one; different → per G-03) — one duplicate rule
everywhere. *(recommended)*

**Rejected alternatives:**
- B. The naive local record wins — it is the dominant format.
- C. The converted `Z` record wins.

**Recorded in:** DECISIONS.md D-003 M-02.

### M-03 · Days with low minute coverage (STP-10, HR-12)

**Decision:** A. Keep the day in daily tables with a `coverage_pct` column + a flag below the
threshold; exclude flagged days from cohort aggregates — clinical sees everything; comparisons are
not biased by partial days. *(recommended)*

**Rejected alternatives:**
- B. Remove days below the threshold from gold.
- C. No threshold; report coverage only.

**Recorded in:** DECISIONS.md D-003 M-03.

### M-04 · Stuck heart-rate sensor (HR-11)

**Decision (detection):** A. A run of identical `heart_rate_bpm` ≥ N minutes, N chosen from the run
distribution profiling shows — simple; real heart rate rarely stays on the same integer for long,
even during sleep. *(recommended)*

**Rejected alternatives:**
- B. A + steps > 0 during the run (flat heart rate while moving) — fewer false positives; misses
  sensors stuck at rest.
- C. Rolling variance ≈ 0 over a window — also catches near-stuck sensors with jitter; more complex,
  more false positives.

**Decision (action):** A. The run's rows to QUARANTINE (heart rate is null for those minutes; steps
are unaffected). *(recommended)*

**Rejected alternatives:**
- B. Kept with a WARNING flag.
- C. Interpolate — invents clinical data.

**Decision (first value of the run, probably real):** A. Quarantine the whole run — simplest; one
minute is negligible. *(recommended)*

**Rejected alternatives:**
- B. Keep the first value.

**Recorded in:** DECISIONS.md D-003 M-04. *N = 30 minutes: D-010 T-08.*

---

## Part 6 — Config values

### C-01 · How to set the thresholds the dictionary does not give

**Decision:** A. After profiling: distributions are reported and the user picks each value — values
grounded in this data. *(recommended)*

**Rejected alternatives:**
- B. Physiological / literature values now — faster; may not fit this dataset.

**Recorded in:** DECISIONS.md D-003 C-01. *Values: D-010 T-01 to T-14.*

### Values taken from the data dictionary (all confirmed)

| Key | Value | Source |
|---|---|---|
| `STUDY_START` / `STUDY_END` | 2026-01-08 / 2026-02-04 | Dictionary header |
| `STUDY_UTC_OFFSET` | −05:00 | Heart-rate timestamp note |
| `EXPECTED_PARTICIPANTS` | 50 | Dictionary header |
| `EXPECTED_STUDY_DAYS` | 28 | Dictionary header |
| `MINUTES_PER_DAY` | 1440 | steps / heart rate |
| `PARTICIPANT_ID_PATTERN` | `^P\d{3}$` (P001–P050) | participants |
| `DEVICE_ID_PATTERN` | `^FBT-\d{4}-[0-9A-F]{8}$` (hex suffix, per the example; confirmed over alphanumeric) | participants |
| `FIRMWARE_PATTERN` | `^\d+\.\d+\.\d+$` | device_metadata example |
| `GENDER_VALUES` | `male`, `female` | participants |
| `CHRONOTYPE_VALUES` | `A`, `B` | participants |
| `WEAR_SITE_VALUES` | `wrist_dominant`, `wrist_nondominant` | device_metadata |
| `SURVEY_SCORE_RANGES` | fatigue 1–5, stress 1–5, readiness 0–10, sleep quality 1–5 | wellness_survey |
| `STAGE_VALUES` | `light`, `deep`, `rem`, `awake` | sleep |
| `EXPECTED_STAGE_ORDER` / `EXPECTED_STAGE_COUNT` | light → deep → rem → light → awake / 5 | sleep |
| `RESTLESSNESS_MIN` / `MAX` | 0 / 1 | sleep |
| `EFFICIENCY_PCT_MIN` / `MAX` | 0 / 100 | it is a percentage (not stated explicitly) |
| `STEPS_SOFT_MAX` | 30 | steps ("0–30 steps/minute") |
| `HR_SOFT_MIN` / `HR_SOFT_MAX` | 40 / 200 | heart_rate ("Expected range") |
| `STEPS_HARD_MIN` | 0 | steps cannot be negative |

**Recorded in:** DECISIONS.md D-003 "Confirmed constants".

Values the dictionary does not give were set after profiling (C-01): `AGE_MIN/MAX`,
`HEIGHT_CM_MIN/MAX`, `MAX_HR_MIN/MAX`, `MAX_HR_OFFSET_TOLERANCE`, `STEPS_HARD_MAX`,
`HR_HARD_MIN/MAX`, `SLEEP_DURATION_MIN_H/MAX_H`, `STUCK_SENSOR_MIN_RUN_MINUTES`, `MIN_DAY_COVERAGE`,
`STEPS_DURING_SLEEP_MAX`, `QUARANTINE_RATE_MAX` — see DECISIONS.md D-010.
`EFFICIENCY_TOLERANCE_PCT` was dropped (D-010 PF-07); no duration tolerance was needed (SL-07 A).
