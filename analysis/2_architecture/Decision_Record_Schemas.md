# Decision record — Table schemas

Record of the table-schema decision form, decided on 2026-10-03 (DECISIONS.md D-011). Each entry
shows the decision taken, the rejected alternatives with the one-line trade-off considered at the
time, and where it is recorded. *(recommended)* marks the option the form recommended; every
decision here took it. The follow-up question SC-01a is included. The exact columns of every table
are in `DECISIONS.md` D-011 and are not repeated here. The binding text is `DECISIONS.md`: if this
record and `DECISIONS.md` differ, `DECISIONS.md` wins. The form was originally written in Spanish.

---

## Part 1 — Cross-cutting design decisions

### SC-01 · Lineage in silver

**Decision:** A. Every silver row keeps `source_file`, `source_position` and `run_id` — each published
value can be traced to its raw record without going back to bronze; G-03 already needs the position.
*(recommended)*

**Rejected alternatives:**
- B. `run_id` only — narrower tables; tracing requires joining with bronze.
- C. No lineage in silver.

**Recorded in:** DECISIONS.md D-011 SC-01.

### SC-01a · Lineage of `silver_minute` (follow-up question)
SC-01 says "every silver row", but `silver_minute` combines steps and heart rate in each row, so it
has no single source file or position.

**Decision:** Exempt, lineage by key: `silver_minute` keeps `run_id` only; each value is traced by
joining on (`participant_id`, `ts_local`) to `silver_steps` / `silver_heart_rate`, which carry
`source_file` and `source_position`. *(recommended)*

**Rejected alternatives:**
- Per-source lineage: add `steps_source_file`, `steps_source_position`, `hr_source_file`,
  `hr_source_position` (4 more columns on 2,016,000 rows).

**Recorded in:** DECISIONS.md D-011 SC-01a.

### SC-02 · Where the local / UTC pair goes

**Decision:** A. Minute tables (`ts_local`, `ts_utc`) and sleep sessions (`sleep_onset_*`,
`sleep_end_*`); stages in local time only — stages are crossed with local minutes; their UTC is
derived by adding 5 h. *(recommended)*

**Rejected alternatives:**
- B. On every time column, stages included.
- C. Only on the minute tables.

**Recorded in:** DECISIONS.md D-011 SC-02.

### SC-03 · Per-night sleep metrics

**Decision:** A. In silver, on the session table (`total_sleep_min`, `deep_sleep_pct`,
`sleep_efficiency_pct`, `sleep_midpoint_min`) — one definition; daily and weekly gold reuse it.
*(recommended)*

**Rejected alternatives:**
- B. In gold only — silver stays "pure"; the formula is repeated in two marts.

**Recorded in:** DECISIONS.md D-011 SC-03.

### SC-04 · `dq_flags` in the unified minute table

**Decision:** A. Two columns: `steps_dq_flags` and `hr_dq_flags` — consistent with A-03 (each
source's lineage and flags kept separate). *(recommended)*

**Rejected alternatives:**
- B. One combined list.

**Recorded in:** DECISIONS.md D-011 SC-04.

### SC-05 · Coverage in daily gold

**Decision:** A. Separate `steps_coverage_pct` and `hr_coverage_pct`; each metric is excluded from
cohort aggregates when its own source is below `MIN_DAY_COVERAGE` — a heart-rate gap does not
discard that day's steps. *(recommended)*

**Rejected alternatives:**
- B. One `coverage_pct` = the minimum of the two; the whole day is excluded.

**Recorded in:** DECISIONS.md D-011 SC-05.

### SC-06 · Scope of the chronotype comparison

**Decision:** A. The whole study window, recomputed every run from daily gold — what the deliverable
asks for ("cohort comparison"). *(recommended)*

**Rejected alternatives:**
- B. Per study week.
- C. Both (two tables).

**Recorded in:** DECISIONS.md D-011 SC-06.

### SC-07 · Participant attributes in daily gold

**Decision:** A. No: joined with `silver_participants` on `participant_id` — clinical works per
participant-day; avoids duplicating the dimension. *(recommended)*

**Rejected alternatives:**
- B. Yes: `chronotype`, `age`, `gender` denormalized (as in the weekly mart).

**Recorded in:** DECISIONS.md D-011 SC-07.

### SC-08 · Stages in bronze

**Decision:** A. Bronze session row with `stages` as raw JSON text; stages are split in silver —
bronze = a faithful per-record copy (A-16). *(recommended)*

**Rejected alternatives:**
- B. Bronze already splits stages into their own table.

**Recorded in:** DECISIONS.md D-011 SC-08.

---

## Parts 2–5 — Table approvals

Each table was offered as "A. Approve *(recommended)*" or "B. Approve with changes (in Notes)".
Every table was approved as proposed; no change was requested, so no alternative was rejected
beyond the unrequested changes. Columns, keys and partitions: DECISIONS.md D-011.

| Part | Table | Decision |
|---|---|---|
| 2 — Bronze | `bronze_participants`, `bronze_device_metadata`, `bronze_wellness_survey`, `bronze_sleep`, `bronze_steps`, `bronze_heart_rate` (one approval for all six) | Approved as proposed |
| 3 — Silver | `silver_participants` | Approved as proposed |
| 3 — Silver | `silver_devices` | Approved as proposed |
| 3 — Silver | `silver_wellness_survey` | Approved as proposed |
| 3 — Silver | `silver_sleep_session` | Approved as proposed |
| 3 — Silver | `silver_sleep_stage` | Approved as proposed |
| 3 — Silver | `silver_steps` and `silver_heart_rate` (one approval) | Approved as proposed |
| 3 — Silver | `silver_minute` | Approved as proposed (lineage per SC-01a) |
| 4 — Data quality | `dq_quarantine` | Approved as proposed |
| 4 — Data quality | `dq_results` | Approved as proposed (`severity` limited to the D-002 levels, plus `report_only`) |
| 5 — Gold | `gold_daily_participant` | Approved as proposed |
| 5 — Gold | `gold_weekly_participant` | Approved as proposed |
| 5 — Gold | `gold_chronotype_comparison` | Approved as proposed |

**Recorded in:** DECISIONS.md D-011, sections "Bronze", "Silver", "Data quality" and "Gold".
