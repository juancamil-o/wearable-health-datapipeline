# Data Quality Checks

## Legend
- **Severity** follows D-002 (`DECISIONS.md`): `ERROR` fails the run, `QUARANTINE`
  removes the row from silver, `WARNING` keeps the row with a `dq_flags` entry.
  Every check is counted in the DQ report, including those with 0 violations.
- Severities and actions are decided in D-003 (amended by D-010 and the audit, D-026 `AU-xx`);
  the decision ID is shown in brackets.
- **`TBD`** = still pending. Do not implement until it is decided and recorded.
- **Config keys** are constants in `config.py`. Values not given by the data
  dictionary were set after profiling: D-010 T-01 to T-14.
- **Ranges** are inclusive `[min, max]` [G-01].
- **Conflicting duplicates** (same key, different values): the last occurrence in
  source-file order wins [G-03]. Exact duplicates are dropped [P-02].
- Every cleaning action needs a unit test, a fixture that reproduces the defect,
  and a count in the DQ report (`CLAUDE.md`).
- Dimensions (`participants`, `device_metadata`) are never quarantined: an invalid
  field is set to null and flagged (D-002 rule 3).
- Sections 0–7 are input checks (they detect and feed cleaning). Section 8 holds
  output invariants, always ERROR [P-01].

---

## 0. Files and schema (all sources)

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| FS-01 | The 3 CSV files exist | ERROR | — | — |
| FS-02 | `sleep.json`, `steps.json`, `heart_rate.json` exist for every participant | WARNING (report coverage gap) | — | — |
| FS-03 | File is parseable (valid CSV / valid JSON array) | ERROR | — | — |
| FS-04 | Expected columns / keys are present | ERROR | — | `EXPECTED_SCHEMAS` |
| FS-05 | No unexpected columns / keys | WARNING (report) | — | `EXPECTED_SCHEMAS` |
| FS-06 | Values cast to the declared type (int, float, date, timestamp) | QUARANTINE (facts) / null + flag (dimensions); exception: survey scores → null + WARNING (SUR-04) | — | — |
| FS-07 | String normalization before enum / format checks | — | Trim whitespace, strip BOM; lowercase `gender`, `wear_site`, `stage`; uppercase `chronotype` and IDs; count each change [G-02] | — |

## 1. `participants.csv` (dimension)

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| PAR-01 | `participant_id` not null and matches pattern | ERROR (a dimension row without a key can be neither kept nor nulled) | — | `PARTICIPANT_ID_PATTERN` |
| PAR-02 | `participant_id` unique | — | Drop exact duplicates; conflicting → last occurrence wins [G-03] | — |
| PAR-03 | `device_id` not null and matches pattern | WARNING | Null + flag | `DEVICE_ID_PATTERN` |
| PAR-04 | `device_id` unique across participants | WARNING | Resolve with `device_metadata` when it confirms exactly one pair; otherwise null + flag on all affected participants [D-01] | — |
| PAR-05 | `age` in range | WARNING | Null + flag | `AGE_MIN`, `AGE_MAX` |
| PAR-06 | `height_cm` in range | WARNING | Null + flag | `HEIGHT_CM_MIN`, `HEIGHT_CM_MAX` |
| PAR-07 | `gender` in allowed values | WARNING | Null + flag | `GENDER_VALUES` |
| PAR-08 | `chronotype` in allowed values | WARNING | Null + flag (participant excluded from cohort comparison) | `CHRONOTYPE_VALUES` |
| PAR-09 | `max_heart_rate` in range | WARNING | Null + flag | `MAX_HR_MIN`, `MAX_HR_MAX` |
| PAR-10 | `max_heart_rate` consistent with `220 − age` within tolerance | WARNING | Flag only | `MAX_HR_OFFSET_TOLERANCE` |
| PAR-11 | Row count equals expected participants | WARNING (report) | — | `EXPECTED_PARTICIPANTS` |

## 2. `device_metadata.csv` (dimension)

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| DEV-01 | `participant_id` exists in `participants` | WARNING | Flag (orphan device) | — |
| DEV-02 | `device_id` exists in `participants` | WARNING | Flag | — |
| DEV-03 | The `(participant_id, device_id)` pair matches `participants.csv` | WARNING | Tiebreak with the SN parsed from `device_label`; if it matches neither, `participants.csv` wins [D-02] | — |
| DEV-04 | `device_id` unique; `participant_id` unique | — | Drop exact duplicates; conflicting → last occurrence wins [G-03] | — |
| DEV-05 | Every participant has a device row | WARNING (report) | — | — |
| DEV-06 | `wear_site` in allowed values | WARNING | Null + flag | `WEAR_SITE_VALUES` |
| DEV-07 | `calibration_date` is a valid ISO date | WARNING | Null + flag | — |
| DEV-08 | `calibration_date` is before the study start | WARNING | Flag only | `STUDY_START` |
| DEV-09 | `firmware_version` matches the version pattern | WARNING | Replaced by the label firmware [D-03] | `FIRMWARE_PATTERN` |
| DEV-10 | `device_label` is parseable (firmware and SN extractable) | WARNING | Flag | `DEVICE_LABEL_PATTERN` |
| DEV-11 | Label firmware equals `firmware_version` | WARNING | The label always wins: overwrite, count overwrites [D-03] | — |
| DEV-12 | Label SN equals `device_id` | WARNING | Resolved by the D-02 rule [D-04] | — |

## 3. `wellness_survey.csv` (fact)

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| SUR-01 | `participant_id` exists in `participants` | QUARANTINE | — | — |
| SUR-02 | `date` is a valid ISO date within the study window | QUARANTINE | — | `STUDY_START`, `STUDY_END` |
| SUR-03 | `(participant_id, date)` unique | — | Drop exact duplicates; conflicting → last occurrence wins [G-03] | — |
| SUR-04 | Scores are integers | WARNING | Non-integer numeric → round half up; non-numeric → null (survey-only exception to FS-06; the row stays) [S-01] | — |
| SUR-05 | Each score within its scale | WARNING | Clamp to the scale [S-01] | `SURVEY_SCORE_RANGES` |
| SUR-06 | Surveys per participant vs expected days | WARNING (report) | — | `EXPECTED_STUDY_DAYS` |

## 4. `sleep.json` (fact: sessions and stages)

Application order (follows from SL-05, SL-07, D-010 PF-05/PF-06): parse / convert timestamps →
stage count → sort stages → recompute `duration_min` → SLP-18 (with the `sleep_end` correction) →
remaining session checks. Minutes inside a stage or session: `start ≤ T < end` [PF-03].

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| SLP-01 | Record `participant_id` equals the folder name | QUARANTINE | — | — |
| SLP-02 | `participant_id` exists in `participants` | QUARANTINE | — | — |
| SLP-03 | `date` (wake-up date) is valid and within the study window | QUARANTINE | — | `STUDY_START`, `STUDY_END` |
| SLP-04 | `(participant_id, date)` unique | — | Drop exact duplicates; conflicting → last occurrence wins [G-03] | — |
| SLP-05 | Sessions per participant vs expected nights | WARNING (report) | — | `EXPECTED_STUDY_DAYS` |
| SLP-06 | Timestamps parseable and naive with `.000` | QUARANTINE if unparseable | `Z` / offset → convert to UTC-05:00, counted [SL-01] | `STUDY_UTC_OFFSET` |
| SLP-07 | `sleep_onset < sleep_end` | QUARANTINE | — | — |
| SLP-08 | Session duration in plausible range | WARNING | — | `SLEEP_DURATION_MIN_H`, `SLEEP_DURATION_MAX_H` |
| SLP-09 | Date of `sleep_end` equals `date` (evaluated after SLP-18) | WARNING | Keep `date` [SL-02] | — |
| SLP-10 | `efficiency_pct` in range | WARNING | Null + flag [SL-03] | `EFFICIENCY_PCT_MIN`, `EFFICIENCY_PCT_MAX` |
| SLP-11 | `restlessness` in range | WARNING | Null + flag [SL-03] | `RESTLESSNESS_MIN`, `RESTLESSNESS_MAX` |
| SLP-12 | Number of stages equals the expected count (empty included) | QUARANTINE (session) [SL-04] | — | `EXPECTED_STAGE_COUNT` |
| SLP-13 | Each `stage` in allowed values | QUARANTINE (session) | — | `STAGE_VALUES` |
| SLP-14 | Stage order is `light → deep → rem → light → awake` | WARNING if still out of order after sorting | Sort stages by `start_time`, then re-check [SL-05] | `EXPECTED_STAGE_ORDER` |
| SLP-15 | `start_time < end_time` for every stage | QUARANTINE (session) | — | — |
| SLP-16 | Stages are contiguous: `stages[n].end_time == stages[n+1].start_time` | WARNING for gaps and overlaps; overlaps inflate `total_sleep_min` [SL-06] | — | — |
| SLP-17 | `duration_min` equals `end_time − start_time` in whole minutes | — | Timestamps win: recompute `duration_min`, rounded to nearest minute (half up); counted [SL-07] | — |
| SLP-18 | `stages[0].start_time == sleep_onset` and the last non-awake stage ends at `sleep_end` | WARNING | If `sleep_end` is later than the last non-awake stage end, replace it with that end; counted [PF-05, PF-06; SL-08 superseded] | — |
| SLP-19 | Reported `efficiency_pct` vs the recomputed value | DQ-report metric (distribution of the difference; no per-row flag) [PF-07] | Publish recomputed `sleep_efficiency_pct`; keep reported as `reported_efficiency_pct` [SL-09] | — |
| SLP-20 | Sessions on consecutive nights do not overlap | WARNING | — | — |

Metric definitions [SL-09]:
- `total_sleep_min` = sum of `duration_min` of non-awake stages.
- `sleep_efficiency_pct` = `total_sleep_min / sum(duration_min of all stages, incl. awake) × 100`.
- `deep_sleep_pct` = `deep_min / total_sleep_min × 100`.

## 5. `steps.json` (fact: minute grain)

Application order [D-010]: parse → convert `Z` → STP-04 → STP-06 → STP-11 (÷ 60) → range checks
(STP-07, STP-08, STP-09) → coverage.

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| STP-01 | Record `participant_id` equals the folder name | QUARANTINE | — | — |
| STP-02 | `timestamp` parseable | QUARANTINE | — | — |
| STP-03 | `timestamp` is naive local (count `Z` / offset records) | — | Convert to study-local time (UTC-05:00) | `STUDY_UTC_OFFSET` |
| STP-04 | `timestamp` seconds == `00` | — | If a whole-minute record exists for the same minute, drop this one; otherwise floor to the minute; counted [M-01, PF-09] | — |
| STP-05 | `timestamp` within the study window | QUARANTINE | — | `STUDY_START`, `STUDY_END` |
| STP-06 | `(participant_id, timestamp)` unique | — | Drop exact duplicates; conflicting → last occurrence wins [G-03] | — |
| STP-07 | `steps` integer and ≥ hard minimum | QUARANTINE | — | `STEPS_HARD_MIN` |
| STP-08 | `steps` ≤ hard maximum (physically impossible) | QUARANTINE | — | `STEPS_HARD_MAX` |
| STP-09 | `steps` > soft maximum (dictionary: bursts may exceed 30) | WARNING (report; no per-row flag) [AU-04] | Count only | `STEPS_SOFT_MAX` |
| STP-10 | Coverage: minutes per participant-day and per participant | WARNING (flag day) | `coverage_pct` column; days below threshold flagged and excluded from cohort aggregates [M-03] | `MINUTES_PER_DAY`, `MIN_DAY_COVERAGE` |
| STP-11 | File carries `_unit = "steps_per_hour"` | WARNING (every record of the file) | Convert every record of the file to steps per minute (÷ 60, round half up); counted [PF-02] | — |
| STP-12 | Repeated day block: a calendar day whose records appear in more than one contiguous block of the file (after `Z` conversion) | WARNING (report: participant, day, record ranges) | — (duplicates resolved by STP-06) [PF-08] | — |

## 6. `heart_rate.json` (fact: minute grain)

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| HR-01 | Record `participant_id` equals the folder name | QUARANTINE | — | — |
| HR-02 | `timestamp` parseable | QUARANTINE | — | — |
| HR-03 | `timestamp` is naive local (count `Z` records) | — | Convert `Z` to study-local time (UTC-05:00) | `STUDY_UTC_OFFSET` |
| HR-04 | After conversion, no collision with a naive record for the same minute | — | Apply G-03: identical → drop one; different → last occurrence wins [M-02] | — |
| HR-05 | `timestamp` seconds == `00` | — | If a whole-minute record exists for the same minute, drop this one; otherwise floor to the minute; counted [M-01, PF-09] | — |
| HR-06 | `timestamp` within the study window | QUARANTINE | — | `STUDY_START`, `STUDY_END` |
| HR-07 | `(participant_id, timestamp)` unique | — | Drop exact duplicates; conflicting → last occurrence wins [G-03] | — |
| HR-08 | `heart_rate_bpm` integer within hard range (physiologically impossible outside) | QUARANTINE | — | `HR_HARD_MIN`, `HR_HARD_MAX` |
| HR-09 | `heart_rate_bpm` outside soft range (dictionary: 40–200) | WARNING | Flag | `HR_SOFT_MIN`, `HR_SOFT_MAX` |
| HR-10 | `heart_rate_bpm` above the participant's `max_heart_rate` | WARNING | Flag | — |
| HR-11 | Stuck sensor: run of identical values ≥ N minutes | QUARANTINE (whole run, including its first value) [M-04] | — | `STUCK_SENSOR_MIN_RUN_MINUTES` |
| HR-12 | Coverage: minutes per participant-day and per participant | WARNING (flag day) | `coverage_pct` column; days below threshold flagged and excluded from cohort aggregates [M-03] | `MINUTES_PER_DAY`, `MIN_DAY_COVERAGE` |
| HR-13 | Repeated day block (same rule as STP-12) | WARNING (report) | — (duplicates resolved by HR-07) [PF-08] | — |

## 7. Cross-source

| ID | Rule | Severity | Cleaning action | Config key |
|---|---|---|---|---|
| XS-01 | Steps and HR minute grids match per participant | WARNING (report) | — | — |
| XS-02 | Steps during sleep are near zero: mean steps per minute over the session's non-awake stage minutes ≤ max | WARNING (session) | Flag | `STEPS_DURING_SLEEP_MAX` [T-10] |
| XS-03 | Mean HR during sleep is lower than awake, per participant | WARNING (monitoring) | — | — |
| XS-04 | Survey dates align with sleep wake-up dates | WARNING (report) | — | — |
| XS-05 | Quarantine rate per source file ≤ threshold, else escalate; quarantines by a stuck sensor (HR-11) do not count [AU-03] | ERROR (D-002 rule 2) | — | `QUARANTINE_RATE_MAX`, `QUARANTINE_RATE_EXCLUDED_CHECKS` |
| XS-06 | Heart rate of a participant whose steps file carries `_unit = "steps_per_hour"` | WARNING (every HR record of the participant) | Values unchanged; participant excluded from HR cohort aggregates [PF-04] | — |

## 8. Output invariants (silver and gold)

These must hold after cleaning; any violation is an ERROR [P-01].

| ID | Rule | Severity | Config key |
|---|---|---|---|
| OUT-01 | Primary key unique in every silver and gold table | ERROR | — |
| OUT-02 | Key columns not null | ERROR | — |
| OUT-03 | Referential integrity: every fact `participant_id` exists in the participant dimension | ERROR | — |
| OUT-04 | Reconciliation per source: raw rows = silver rows + quarantined rows + rows removed by cleaning (exact duplicates, superseded conflicting duplicates) | ERROR | — |
| OUT-05 | Idempotency: two consecutive runs on the same input produce identical row counts and checksums | Test (CI) | — |
