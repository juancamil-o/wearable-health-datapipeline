# Design Decisions

Binding record of design decisions (see `CLAUDE.md`). If it is not here, it is not decided.
D-026 records the audit of the delivered pipeline (`analysis/3_audit/`).

Format per decision: context, decision, rejected alternatives, consequences,
when to revisit.

---

## D-001 — Silver model and storage/query engine

**Date:** 2026-09-30
**Status:** Accepted

### Context
- Current volume: ~400 MB of raw JSON; ~4M minute-grain rows
  (50 participants × 40,320 minutes × 2 signals); ~1,400 sleep sessions,
  ~7,000 sleep stages, ~1,400 surveys, 50 participants.
- At this volume any engine performs well; the choice is driven by idempotency,
  how quality constraints are guaranteed, the local → cloud path, and the ability
  to scale without redesigning.

### Decision
1. **Silver logical model: relational.** Typed tables with explicit grain and
   primary key, related by keys. The model is engine-agnostic.
2. **Storage: Parquet** (columnar, file-based).
3. **Query/transformation engine: DuckDB (SQL).**

### Rejected alternatives
| Alternative | Why rejected |
|---|---|
| Postgres | Enforces PK/FK and offers `MERGE`/`ON CONFLICT`, but row-oriented storage is slow for the scans and aggregations that gold and biostatistics need, it requires an always-on server (RDS), and its scaling path is weak (> ~100M rows). |
| Iceberg/Delta + Spark/Athena | Atomic `MERGE`, time travel and horizontal scale, but oversized for ~4M rows and adds dependencies and operational complexity. It is the evolution path (see "When to revisit"). |

### Consequences
- **Constraints are not enforced by the engine** (PK uniqueness, referential
  integrity, not null): they are verified by tests and pipeline checks.
- **No transactions or `MERGE` on plain Parquet:** idempotency is achieved by
  overwriting whole partitions. Partition key and publish mechanism: D-006 (A-19, A-20).
- Natural cloud mapping: Parquet on S3, queried with Athena/Glue. Detailed
  local ↔ cloud mapping: D-007 (A-30).

### When to revisit
Reference: 1 participant-year ≈ 525k minutes ≈ 1M rows with two signals.
- **~1B rows** (≈ 1k–5k participants × 1 year): single-node DuckDB is at its
  limit; evaluate Iceberg + a distributed engine.
- **10B+ rows:** migrate to a distributed lakehouse. The silver logical model
  stays; the table format and engine change.
- If biostatistics needs native versioned snapshots, re-evaluate Iceberg/Delta
  (time travel) even if volume does not require it.

### Approved dependencies
- `duckdb` (approved by the user on 2026-09-30). Writes Parquet natively, without
  `pyarrow`. The exact version is pinned when the project is created.

---

## D-002 — Data quality severity levels

**Date:** 2026-09-30
**Status:** Accepted

### Context
The raw data is dirty by design. With only two levels (ERROR / WARNING), every bad
row forces a choice between stopping the whole pipeline and letting bad data
through. Severity must depend on the **scope** of the failure: does it make the
whole output untrustworthy, or only one row?

### Decision
Three severity levels:

| Level | When | Effect |
|---|---|---|
| **ERROR** | The failure makes the whole output untrustworthy (structural, contract, or output-invariant violation). | The run **fails and publishes nothing**; the last good version of the tables stays in place. The DQ report is still written for diagnosis. Non-zero exit code. |
| **QUARANTINE** | A single row is unusable. | The row is **excluded from silver** and written to a quarantine table with the reason. The run continues. |
| **WARNING** | A single row is suspicious but plausible. | The row **passes to silver with a flag** (`dq_flags`). Consumers decide whether to use it. |

Rules:
1. **Every level is counted in the DQ report**, including checks with 0 violations.
2. **Rate escalation:** if the share of quarantined rows in a source file exceeds a
   threshold, the check escalates to ERROR (likely a source format change, not
   dirty data). The threshold lives in `config.py`.
3. **Dimensions are never quarantined.** For `participants` and `device_metadata`,
   an invalid field is set to null and flagged; the row stays. Quarantining a
   dimension row would orphan all of that participant's events in cascade. The
   participant is excluded only from analyses that need the nulled field.
4. **Severity is separate from cleaning.** Corrections (e.g. converting `Z`
   timestamps, filling firmware from the label, dropping identical duplicates) are
   cleaning rules, each with a unit test, a fixture and a count (see `CLAUDE.md`).
   A check has two attributes: severity and cleaning action.

### Rejected alternatives
| Alternative | Why rejected |
|---|---|
| Two levels (ERROR / WARNING) | Forces stopping everything for one row or letting bad data through. |
| ERROR on any invalid row | The pipeline would never complete on this dataset. |
| Silent fix or drop | Not verifiable; the brief explicitly evaluates verifiability. |

### Consequences
- Publishing must be atomic (a failed run leaves the previous output intact).
- A quarantine table and a `dq_flags` column are part of the silver design.
- Each check in `analysis/1_data_quality/Checks.md` needs a severity and a cleaning action.

---

## D-003 — Data quality rules (resolution of the `Checks.md` TBDs)

**Date:** 2026-10-01
**Status:** Accepted, except the items listed under "Pending" below.
**Source:** decision record `analysis/1_data_quality/Decision_Record_Data_Quality.md` (IDs below match the form).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| P-01 | Input checks vs output invariants | Input checks detect and feed cleaning. Output invariants (PK unique, key not null, FK, reconciliation) are always ERROR. | Raw duplicates as ERROR (the run could never complete). |
| P-02 | Non-TBD proposals in `Checks.md` | All accepted as proposed, including dropping exact duplicates. | Reviewing one by one. |
| G-01 | Range bounds | Inclusive `[min, max]`. | Half-open; per-check. |
| G-02 | String normalization | Trim whitespace and strip BOM; lowercase `gender`, `wear_site`, `stage`; uppercase `chronotype` and IDs. Each change is counted. | Trim only (case mismatch invalid); no normalization. |
| G-03 | Conflicting duplicates (same key, different values) | **The last occurrence in source-file order wins**, for facts and dimensions. | Keep none (quarantine all copies); first occurrence wins; aggregate values. |
| D-01 | Same `device_id` on several participants | Resolve with `device_metadata` when it confirms exactly one pair; otherwise null + flag on all affected participants. | Always null + flag; ERROR. |
| D-02 | `(participant_id, device_id)` differs between `participants.csv` and `device_metadata.csv` | Tiebreak with the SN parsed from `device_label`; if it matches neither, `participants.csv` wins. | `participants.csv` always wins; `device_metadata.csv` always wins. |
| D-03 | Label firmware vs `firmware_version` | The label always wins (overwrite, counted). | Fill only when blank; keep both columns. |
| D-04 | Label SN vs `device_id` | Resolved by the D-02 rule. | `device_id` wins; label SN wins. |
| S-01 | Survey score out of scale or not an integer | **Clamp out-of-scale values to the scale; round non-integer numeric values (half up).** Clamped / rounded scores get a WARNING flag. A non-numeric score is set to null + WARNING; the row stays (survey-only exception to FS-06). | Null the field; quarantine the row; half-even or half-down rounding; no flag; quarantining rows with a non-numeric score. |
| SL-01 | Sleep timestamps with `Z` / offset | Convert to study-local time (UTC-05:00), counted. | Quarantine the session. |
| SL-02 | Date of `sleep_end` ≠ `date` | Keep `date`; WARNING. | Recompute `date`; quarantine. |
| SL-03 | `efficiency_pct` / `restlessness` out of range | Null the field + WARNING; keep the session. | Quarantine; clamp. |
| SL-04 | Number of stages ≠ expected | **Any count ≠ expected (including empty) → QUARANTINE the session.** | Only empty → quarantine; WARNING for all. |
| SL-05 | Stage order | Sort stages by `start_time`, then re-check; if still out of order → WARNING, keep. | WARNING without sorting; quarantine. |
| SL-06 | Stage gaps / overlaps | **WARNING for both; keep the session.** | Overlap → quarantine; quarantine both. |
| SL-07 | `duration_min` ≠ `end_time − start_time` | Timestamps win: recompute `duration_min`, rounded to the nearest whole minute (half up); counted. | `duration_min` wins; tolerance + quarantine; floor. |
| SL-08 | First/last stage ≠ `sleep_onset` / `sleep_end` | ~~Recompute `sleep_onset` / `sleep_end` from the first stage start / last stage end; counted.~~ **Superseded by D-010 PF-05 / PF-06.** | Keep reported values + WARNING; quarantine. |
| SL-09 | Sleep metric definitions | `sleep_efficiency_pct = total_sleep_min / sum(duration_min of all stages, incl. awake) × 100`. `deep_sleep_pct = deep_min / total_sleep_min × 100`. Publish the recomputed efficiency; keep the reported one as `reported_efficiency_pct`. | Time-in-bed denominators; using the reported `efficiency_pct`; dropping the reported value. |
| M-01 | Minute timestamp with seconds ≠ `00` | Floor to the minute; counted. *Amended by D-010 PF-09: a whole-minute record for the same minute takes precedence.* | Round to nearest; quarantine. |
| M-02 | Collision after converting `Z` timestamps | Apply G-03 (identical → drop one; different → last occurrence wins). | Naive record wins; converted `Z` record wins. |
| M-03 | Days with low minute coverage | Keep the day in daily tables with a `coverage_pct` column and a flag below `MIN_DAY_COVERAGE`; flagged days are excluded from cohort aggregates. | Drop the day from gold; report coverage only. |
| M-04 | Stuck heart-rate sensor | Detect a run of identical `heart_rate_bpm` ≥ `STUCK_SENSOR_MIN_RUN_MINUTES` (value chosen after profiling). QUARANTINE the whole run, including its first value. | Require steps > 0 during the run; rolling variance; WARNING only; interpolation; keeping the first value. |
| C-01 | Thresholds the dictionary does not give | Set after profiling: distributions are reported, the user picks each value. *Values: D-010 T-01 to T-14.* | Literature / physiological defaults now. |

### Confirmed constants (from the data dictionary)
`STUDY_START` = 2026-01-08, `STUDY_END` = 2026-02-04, `STUDY_UTC_OFFSET` = −05:00,
`EXPECTED_PARTICIPANTS` = 50, `EXPECTED_STUDY_DAYS` = 28, `MINUTES_PER_DAY` = 1440,
`PARTICIPANT_ID_PATTERN` = `^P\d{3}$`, `DEVICE_ID_PATTERN` = `^FBT-\d{4}-[0-9A-F]{8}$` (hex suffix),
`FIRMWARE_PATTERN` = `^\d+\.\d+\.\d+$`, `GENDER_VALUES` = {male, female},
`CHRONOTYPE_VALUES` = {A, B}, `WEAR_SITE_VALUES` = {wrist_dominant, wrist_nondominant},
`SURVEY_SCORE_RANGES` = fatigue 1–5, stress 1–5, readiness 0–10, sleep quality 1–5,
`STAGE_VALUES` = {light, deep, rem, awake},
`EXPECTED_STAGE_ORDER` = light → deep → rem → light → awake, `EXPECTED_STAGE_COUNT` = 5,
`RESTLESSNESS` range 0–1, `EFFICIENCY_PCT` range 0–100, `STEPS_SOFT_MAX` = 30,
`HR_SOFT_MIN` / `HR_SOFT_MAX` = 40 / 200, `STEPS_HARD_MIN` = 0.

### Consequences
- **G-03:** ingestion must keep each record's position in its source file (JSON array
  index / CSV line number) so "last occurrence" is deterministic. Superseded rows are
  counted as removed by cleaning in the reconciliation (OUT-04).
- **SL-06:** overlapping stages inflate `total_sleep_min` and `sleep_efficiency_pct`
  for flagged sessions; consumers must rely on the flag.
- **SL-08 + SL-02:** the `sleep_end` date check (SLP-09) runs after `sleep_onset` /
  `sleep_end` are recomputed from the stages. *With SL-08 superseded (D-010 PF-05), SLP-09 runs after the PF-06 correction of `sleep_end`.*
- **Rounding differs by purpose:** minute timestamps are floored (M-01, "the minute it
  occurred in"); stage durations and survey scores are rounded half up (SL-07, S-01).
  Half up must be implemented explicitly and covered by a unit test: Python's `round()`
  rounds half to even (2.5 → 2); DuckDB's `round()` is understood to round half away
  from zero (equal to half up for these non-negative values), to be verified when
  implementing.
- **S-01:** clamped values no longer reflect what the participant reported; the
  WARNING flag lets consumers exclude them.

### Pending within D-003
- **C-01:** resolved by D-010 (T-01 to T-14).

---

## D-004 — Layers and silver model

**Date:** 2026-10-01
**Status:** Accepted
**Source:** decision record `analysis/2_architecture/Decision_Record_Architecture.md` (D-004 to D-008 come from
it; IDs match the form; IDs with a letter suffix, e.g. A-08a, were follow-up questions).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| A-01 | Layers | Medallion: bronze → silver → gold. | raw → staging → marts (dbt style); two layers (loses cleaning traceability). |
| A-02 | Sleep in silver | Two tables: session (PK `participant_id, date`) and stage (PK `participant_id, date, stage_seq`). | One session table with pivoted stage minutes (loses stage detail). |
| A-03 | Steps and HR | One cleaned table per source, plus a unified minute table derived from both. Quarantining HR minutes (e.g. a stuck-sensor run) does not remove the steps of those minutes. | One combined table from the start (mixes lineage and flags of two sources); two tables joined by each consumer. |
| A-04 | Minute grid | Dense in the unified table: participant × every minute of the study window, null where data is missing (50 × 40,320 = 2,016,000 rows). | Sparse (gaps become invisible). |
| A-05 | Time zone | `ts_local` (naive, study-local UTC-05:00) is the primary column; `ts_utc` is kept alongside. | Local only (ambiguous if the study spans time zones); UTC only (every query must convert). |
| A-06 | Day used to join sources | Local calendar day for activity and HR; a sleep session belongs to its wake-up `date`; a survey belongs to its `date`. | Sleep on its start date (contradicts the dictionary, misaligns the survey); wake-to-wake physiological day. |
| A-07 | Quarantine and flags | One common quarantine table: `source`, `source_file`, `source_position`, `check_id`, `reason`, `raw_record` (JSON), `run_id`. `dq_flags` is a list of check IDs (e.g. `['HR-09', 'STP-09']`). | One quarantine table per source; one boolean column per check; delimited string. |

### Consequences
- **A-06:** the row for day D reads "last night's sleep → this morning's survey → today's
  activity". Analyses of activity → sleep need a one-day lag.
- **A-06:** per the dictionary, minute data starts at 2026-01-08 00:00, so the first night
  (onset 2026-01-07) has no minute data before midnight. To verify during profiling.
- **A-07:** adding a check never changes the schema of the silver tables.

---

## D-005 — Consumers and gold

**Date:** 2026-10-01
**Status:** Accepted

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| A-08 | Serving clinical and biostatistics | Canonical silver + two gold marts: daily (clinical) and weekly (biostatistics). The weekly mart is materialized as an immutable snapshot per week. | Weekly as a view over daily (always latest, not reproducible); daily only (fails "different schema"). |
| A-08a | Weekly snapshot timing and revisions | Week W is frozen once it has ended and `LOOKBACK_DAYS` have passed. If a later backfill changes W, a new version is published and previous versions are kept. | Freezing at week end (more versions); freezing once and never revising (biostatistics and clinical can diverge). |
| A-09 | Clinical schema | One row per participant-day with all daily metrics: steps, HR, the sleep of the night ending that day, survey, `coverage_pct`, flags. | Minute detail refreshed daily; asking the recruiter first. |
| A-10 | Biostatistics schema | One row per participant-week: aggregates (mean, standard deviation, n valid days) plus denormalized participant attributes (chronotype, age, gender). | Long format `(participant_id, week, metric, value)`; one row per participant with per-week columns; asking the recruiter first. |
| A-11 | Week | Study week: days 1–7, 8–14, … from 2026-01-08 (a Thursday) → 4 full weeks. | ISO week (5 weeks, 2 of them partial). |
| A-12 | Chronotype comparison | Average per participant first, then per cohort. Descriptive only: n participants, mean, median, standard deviation / IQR per cohort, and the between-cohort difference. | Pooling all nights / days; Mann-Whitney U + confidence intervals; regression adjustment. |
| A-12a | WARNING-flagged values in gold aggregates | Included (WARNING = suspicious but plausible, D-002). Each gold row exposes how many flagged values it aggregates so consumers can filter. Exception already decided: low-coverage days are excluded from cohort aggregates (D-003 M-03). | Excluding every flagged value; deciding check by check.  *Second exception: D-010 PF-04.* |
| A-13 | Metrics in the deliverable query | All eight metrics defined below. | — |

### Metric definitions (A-13)
| Metric | Definition |
|---|---|
| `total_sleep_min` | D-003 SL-09. |
| `sleep_efficiency_pct` | D-003 SL-09 (recomputed value). |
| `deep_sleep_pct` | D-003 SL-09. |
| Daily steps | Sum of `steps` over the day's minutes with data; no imputation. The day carries `coverage_pct`; days below `MIN_DAY_COVERAGE` are excluded from cohort aggregates (D-003 M-03). |
| Active minutes per day | Count of the day's minutes with `steps > ACTIVE_MINUTE_STEPS_THRESHOLD`. |
| Sleep midpoint | Midpoint between `sleep_onset` and `sleep_end` (after D-010 PF-06; D-003 SL-08 is superseded), expressed as minutes relative to 00:00 of the wake-up date (negative = before midnight). Averaged in minutes, displayed as HH:MM. Avoids the midnight wrap (23:30 and 00:30 average to 00:00, not 12:00). |
| Resting HR | Mean `heart_rate_bpm` over the minutes of the sleep session (between `sleep_onset` and `sleep_end`), excluding quarantined minutes; assigned to the wake-up date (A-06). *Valid for aggregates when the sleep window's heart-rate coverage ≥ `MIN_DAY_COVERAGE` (D-026 AU-06).* |
| Activity midpoint | *Added by D-026 AU-09:* steps-weighted mean minute of the day (minutes after local midnight); valid when the day's steps coverage ≥ `MIN_DAY_COVERAGE`. |
| Survey scores | Mean `readiness_score` and mean `fatigue_score`. |

Each metric is averaged per participant first, then per chronotype cohort (A-12).

### Consequences
- The exact columns of every silver and gold table are schemas: they are proposed and
  approved before implementation (`CLAUDE.md`).
- Participants with a null `chronotype` (D-003 / PAR-08) are excluded from the cohort
  comparison.
- **A-12a + D-003 SL-06:** nights with overlapping stages enter the aggregates with
  inflated sleep totals; their flag count makes this visible.
- Retention (D-006) must never delete a weekly snapshot version.
- New config key: `ACTIVE_MINUTE_STEPS_THRESHOLD` (value after profiling).

---

## D-006 — Ingestion and execution

**Date:** 2026-10-01
**Status:** Accepted

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| A-15 | Source | Configurable: S3 URI or local path. Default is the local path `data/raw/`; reading from S3 is documented. ~~DuckDB reads S3 through its `httpfs` extension.~~ *S3 is read with the Python standard library (D-012 IG-04; D-024 DL-01).* | S3 only; local only (no cloud read). |
| A-15a | How the data reaches whoever runs the pipeline | The data is not committed (`data/` in `.gitignore`). `make fetch-data` downloads the public bucket into `data/raw/` without credentials (verified 2026-10-01: the bucket is publicly listable). Tests and CI use a small fixture dataset versioned in `tests/fixtures/`. | Git LFS; data only inside a zip delivery. |
| A-16 | Raw / bronze | Exact copy of the source files (immutable, by ingestion date) + a bronze table holding values as text plus `source_file`, `source_position`, `ingested_at`, `run_id`. | Bronze table only (not reproducible if the source changes); file copy only (no per-record lineage). |
| A-17 | Execution mode | Incremental by date: `--run-date D` reprocesses and overwrites partition D. Plus `--full-refresh`. | Always full refresh; full refresh now with the incremental only documented. |
| A-18 | Late data and backfill | Each daily run reprocesses the last `LOOKBACK_DAYS` days; range backfill with `--start` / `--end`. | Manual backfill only. |
| A-19 | Partition key | `study_date` for facts; dimensions unpartitioned. | By participant (bad for the daily incremental); by date and participant (~1,400 small files). |
| A-20 | Atomic publish | Partition-level manifest. Every partition is written to an immutable path that includes its `run_id`. Publishing = atomically replacing one manifest file that maps every table partition to its current version, for all tables at once. Rollback = restoring the previous manifest. Cloud: the manifest in S3 (a single-object PUT is atomic) + Glue partition locations. | Re-materializing every table per run (rewrites everything, does not scale); staging + rename (not atomic on S3); a DuckDB file transaction (does not map to S3 / Athena); adopting Iceberg now (reopens D-001). |
| A-21 | DQ report | JSON + Markdown per run, stored with the run, plus a cumulative `dq_results` table. | JSON only; HTML. |

### Consequences
- **A-17:** the source is not partitioned by date (one file per participant with all 28
  days), so daily arrival is simulated by filtering on the run date.
- **A-16 + A-17:** re-running with unchanged source files must not create new raw copies
  (the brief: re-running "must not duplicate or corrupt data"). A raw copy is skipped
  when the file's checksum matches the last ingested copy.
- **A-18:** the sleep session of date D needs HR minutes from the evening of D−1; the
  lookback covers it.
- **A-20:** this is a minimal table format of our own. Iceberg does the same natively and
  is the evolution path (D-001, "When to revisit").
- **A-20:** readers (DuckDB views, Athena) read through the manifest / catalog, never by
  listing directories.
- **A-20:** partition versions no longer referenced by the current manifest are deleted
  after a retention period (`RUN_RETENTION_DAYS`); weekly snapshot versions are never
  deleted.
- New config keys: `LOOKBACK_DAYS`, `RUN_RETENTION_DAYS`, default data source location.

---

## D-007 — Stack and engineering

**Date:** 2026-10-01
**Status:** Accepted

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| A-22 | Language and dependency manager | Python 3.12 + uv with a lockfile. | pip + pinned `requirements.txt`; Poetry. |
| A-23 | Transformations | SQL in DuckDB; Python orchestrates. DuckDB covers nested JSON, regex and window functions (stuck-sensor runs). | dbt-duckdb; polars. |
| A-24 | DQ framework | Custom checks (SQL + Python) in a catalog keyed by the `Checks.md` IDs. | Great Expectations; pandera / dbt tests (none model quarantine or rate escalation, D-002). |
| A-25 | Repo structure | `src/pipeline/` (ingest, bronze, silver, gold, dq, publish, cli, `config.py`), `sql/` (SQL per layer), `tests/` (`unit/`, `integration/`, `fixtures/`), `docs/`, `Dockerfile`, `Makefile`, `README.md`, `DECISIONS.md`. `1. Data Quality/` and `2. Architecture/` move to `docs/` at the end. | Flat layout. |
| A-26 | Containerization | One Dockerfile + Makefile (`make run`, `make test`). docker-compose only if another service is added. | docker-compose with MinIO; docker-compose with an orchestrator. |
| A-27 | Orchestration | CLI + Makefile locally. Cloud: EventBridge Scheduler → ECS Fargate task, daily and weekly. | Dagster; Airflow / MWAA. |
| A-28 | Testing and CI | pytest. A unit test + fixture per cleaning rule; an end-to-end integration test on the fixture dataset; an idempotency test (two runs → identical row counts and checksums); ruff as linter / formatter. GitHub Actions runs the tests and ruff. | unittest; no CI. |
| A-29 | Logging and monitoring | Structured JSON logs (stdlib `logging`) with `run_id`. Cloud: CloudWatch Logs + SNS alarm on ERROR or escalation. | Plain-text logs. |
| A-30 | Local ↔ cloud mapping | AWS serverless, as mapped below. | AWS Lambda / Batch (Lambda: 15 min / 10 GB limits); a warehouse (fixed cost). |

### Local ↔ cloud mapping (A-30)
| Local | Cloud (AWS) |
|---|---|
| `data/` on the local filesystem | S3 (one prefix per layer) |
| Docker image | ECR |
| `make run` / `docker run` | ECS Fargate task (same image) |
| Manual / Makefile trigger | EventBridge Scheduler (daily and weekly) |
| DuckDB queries | Glue Data Catalog + Athena |
| Manifest file (D-006 A-20) | Manifest object in S3 + Glue partition locations |
| JSON logs on stdout | CloudWatch Logs |
| DQ report files | S3 + SNS alert on ERROR / escalation |
| — | IAM, least privilege per layer |

### Approved dependencies
- `pytest` (dev) and `ruff` (dev), approved by the user on 2026-10-01.
- `uv` (tool, not a runtime dependency).
- ~~DuckDB's `httpfs` extension (runtime; DuckDB downloads it on first use).~~ *Not used (D-024 DL-01).*
- `duckdb` itself was approved in D-001.

### Consequences
- CI results are only visible to the evaluator if the repository is hosted on GitHub.
- If `httpfs` is installed while building the Docker image, runs do not depend on
  DuckDB's extension repository being reachable. *Not applicable: nothing uses `httpfs`, so it is not installed (D-024 DL-01).*

---

## D-008 — Delivery

**Date:** 2026-10-01
**Status:** Accepted

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| A-31 | Architecture diagram | Mermaid in the README. | Excalidraw / draw.io PNG; the Python `diagrams` library. |
| A-32 | Health data security | README section: encryption at rest (SSE-KMS), least-privilege IAM per layer, each team reads only its own mart, IDs already pseudonymized. | Implementing column masking; omitting it. |
| A-33 | Schema evolution | Explicit contract: a missing column → ERROR (FS-04); a new column → WARNING (FS-05), ignored until it is deliberately added to the contract. | New columns propagate automatically. |

---

## D-009 — Repository layout and pipeline stage order

**Date:** 2026-10-02
**Status:** Accepted
**Amends:** D-007 A-25 (adds `analysis/`, fixes the stage order; the product layout is unchanged)

### Context
Profiling produced code and documents that are not part of the pipeline. A-25 fixed the
product layout but gave no home to this study work, whose folders were named with spaces and
dots (`0. Profiling/`), awkward in Make, shells and Python.

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| R-01 | Pipeline vs study work | Two areas. The pipeline is `src/pipeline/`, `sql/`, `tests/` (A-25, unchanged). Study work that is not part of the pipeline goes in `analysis/`, numbered by phase: `0_profiling/`, `1_data_quality/`, `2_architecture/`. | `pipeline/` at the root with numbered stage folders (Python cannot import names that start with a digit; it would also supersede A-25 for no gain); everything under `docs/` now. |
| R-02 | Folder naming | snake_case, no spaces or dots. | Keeping `0. Profiling` style. |
| R-03 | Pipeline stage order | 1 `ingest` → 2 `bronze` → 3 `dq` (input checks, cleaning, quarantine) → 4 `silver` → 5 `gold` → `dq` output invariants (ERROR blocks publishing) → 6 `publish`. `cli.py` runs the stages in this order. The order is documented here and in `src/pipeline/README.md`, not encoded in module names. | Numbered module names. |
| R-04 | Placeholders | Stages not built yet exist as empty packages whose docstrings state purpose, inputs, outputs and decisions. Pipeline `make` targets fail with "not implemented yet" until built. *Every stage is built (D-022); no placeholder remains.* | Creating folders only when implemented. |
| R-05 | Profiling after the reorganisation | Profiling stays runnable as `make profile` from `analysis/0_profiling/scripts/` and is never part of `make run`. | Deleting the profiling code after profiling. |

### Consequences
- A-25's "`1. Data Quality/` and `2. Architecture/` move to `docs/` at the end" now refers to
  `analysis/1_data_quality/` and `analysis/2_architecture/`.
- A-22 is now in place: `pyproject.toml` + `uv.lock` replace the profiling `requirements.txt`
  (same `duckdb==1.5.6`; `pytest` and `ruff` as dev dependencies, already approved).
- `data/raw_manifest.json` is versioned (`.gitignore` exception) so the snapshot hash cited in
  `analysis/0_profiling/findings.md` can be verified. The data itself stays unversioned (A-15a).
- Profiling finding IDs and `Checks.md` check IDs share prefixes (`PAR`, `DEV`, `SLP`, `STP`,
  `HR`): references must say "finding" or "check".

---

## D-010 — Data-quality rules and thresholds after profiling

**Date:** 2026-10-03
**Status:** Accepted
**Source:** decision record `analysis/1_data_quality/Decision_Record_Post_Profiling.md` (IDs match the
form); evidence in `analysis/0_profiling/findings.md` ("finding X") and
`analysis/1_data_quality/Profiling_Crosscheck.md`.
**Amends:** D-003 SL-08 (superseded), M-01 (precedence added), SLP-19 handling, C-01 (values set);
D-005 A-12a (second exception). Resolves the profiling items of "Pending".

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| PF-01 | `data/raw/data_dictionary.md` (finding INV-02) | Read and compared with `docs/data_dictionary.pdf` (2026-10-03): same content, no differences found. The PDF stays the reference. Ingest copies the file into raw storage like any source file; bronze does not load it. | Ignoring it unread; treating it as authoritative. |
| PF-02 | `steps` tagged `_unit = "steps_per_hour"` (findings INV-07, STP-04) | Convert to steps per minute (÷ 60), counted, and flag each converted record WARNING. The tag applies per file: every record of a file that contains the tag is converted, including untagged records in it. A non-integer result is rounded half up (as in SL-07 / S-01). | Keep values + WARNING and exclude from step metrics; QUARANTINE (100 % rate → escalation, the run could never complete); no action; converting only tagged records; floor; decimal `steps`. |
| PF-03 | Mapping second-precision sleep intervals to minutes (finding XF-10) | Minute `T` belongs to a stage (or session) when `start_time ≤ T < end_time`; no rounding. Applies to stage membership and to the session window `[sleep_onset, sleep_end)` used by resting HR (D-005), XS-02 and XS-03. | Flooring bounds; rounding bounds; majority-overlap assignment. |
| PF-04 | Heart rate of the `steps_per_hour` participants (finding HR-06) | New check: WARNING on every heart-rate record of a participant whose steps file carries the tag (same file-level rule as PF-02); those participants are excluded from HR cohort aggregates in gold. Values are not changed. | WARNING only (would bias cohort HR means); QUARANTINE (100 % rate → escalation); no action. |
| PF-05 | Sleep session window (finding SLP-02; check SLP-18) | Revert D-003 SL-08: keep the reported `sleep_onset` / `sleep_end` (`sleep_end` = wake-up). Check SLP-18 now verifies that the first stage starts at `sleep_onset` and the last non-awake stage ends at `sleep_end`; WARNING if not. The `awake` stage after `sleep_end` stays in the stage table and counts in SL-09's efficiency denominator. | Keeping SL-08 (session would absorb the awake stage); storing both `sleep_end` and an `in_bed_end` column. |
| PF-06 | `sleep_end` far past the stages (finding SLP-03) | If `sleep_end` is later than the end of the last non-awake stage, replace it with that end; counted + WARNING. | WARNING only (resting HR would include hours awake); QUARANTINE. |
| PF-07 | Reported `efficiency_pct` (finding SLP-05; check SLP-19) | Keep SL-09 (publish the recomputed `sleep_efficiency_pct`, keep the reported one as `reported_efficiency_pct`). SLP-19 becomes a DQ-report metric (distribution of the difference), without a per-row flag. `efficiency_pct = 50.0` is treated as a valid value. | SLP-19 with a tolerance of 20 (flags 3.9 %) or 5 (flags almost all); nulling 50.0 + WARNING. |
| PF-08 | First-day block stamped 2026-01-10 (findings STP-01, XF-11) | Confirm the G-03 + P-02 outcome: the later block wins, the earlier block is removed (counted as superseded / exact duplicates), 2026-01-08 stays empty and is flagged by M-03. New report-level WARNING check "repeated day block": a calendar day whose records appear in more than one contiguous block of the source file (evaluated after `Z` conversion), reported with participant, day and record ranges. | Re-dating the first block to 2026-01-08 (no supporting evidence); quarantining both 2026-01-10 blocks; detecting via "superseded minutes > 0" (would also report P034's repeated minutes). |
| PF-09 | Records with seconds ≠ `00` (findings STP-03, HR-02) | Before G-03: if a whole-minute record exists for the same participant and minute, drop the off-minute record (counted); otherwise floor it (M-01). | M-01 + G-03 as is (the injected value would win in 13 of 25 heart-rate minutes, by file order); quarantining every off-minute record. |

### Threshold values (resolves D-003 C-01)
| ID | Config key | Value | Check | Observed in profiling | Rejected |
|---|---|---|---|---|---|
| T-01 | `AGE_MIN` / `AGE_MAX` | 18 / 100 | PAR-05 | 25–59 | 18 / 90; 25 / 59 |
| T-02 | `HEIGHT_CM_MIN` / `HEIGHT_CM_MAX` | 100 / 250 | PAR-06 | 163–195 | 140 / 220 |
| T-03 | `MAX_HR_MIN` / `MAX_HR_MAX` | 120 / 230 | PAR-09 | 157–203 | 140 / 220 |
| T-04 | `MAX_HR_OFFSET_TOLERANCE` | 40 | PAR-10 | offsets −28 to +37 | 20; 10 |
| T-05 | `SLEEP_DURATION_MIN_H` / `SLEEP_DURATION_MAX_H` | 2 / 16 | SLP-08 | 2.8–11.7 h (3 outliers 18.6–22.1 h, corrected by PF-06) | 3 / 12; 4 / 11 |
| T-06 | `STEPS_HARD_MAX` (per minute, after PF-02) | 300 | STP-08 | max 55 untagged; 41 after ÷ 60; sentinel 1,000,000 | 1,000; 10,000 |
| T-07 | `HR_HARD_MIN` / `HR_HARD_MAX` | 25 / 250 | HR-08 | valid 42–136; sentinels −10, 999 | 30 / 220; 0 / 300 |
| T-08 | `STUCK_SENSOR_MIN_RUN_MINUTES` | 30 | HR-11 | ordinary runs ≤ 8 min; stuck runs 180 min | 60; 120 |
| T-09 | `MIN_DAY_COVERAGE` | 0.80 | STP-10, HR-12 | incomplete days at 0 % or 75 % | 0.70; 0.95 |
| T-10 | `STEPS_DURING_SLEEP_MAX` | 2.0 (mean steps per minute over a session's non-awake stage minutes, PF-03) | XS-02 | per session: median 0.16, p99 1.81, max 4.35 | 1.0 mean; 1,000 total steps per session |
| T-11 | `QUARANTINE_RATE_MAX` | 5 % | XS-05 | max ≈ 0.99 % (survey, P999) | 2 %; 10 % |
| T-12 | `ACTIVE_MINUTE_STEPS_THRESHOLD` | 19 (active = ≥ 20 steps/min) | D-005 | 3.7 % of minutes, ≈ 54 min/day | 9; 30 |
| T-13 | `LOOKBACK_DAYS` | 3 | D-006 A-18 | — | 7; 1 |
| T-14 | `RUN_RETENTION_DAYS` | 30 | D-006 A-20 | — | 7; 90 |

`EFFICIENCY_TOLERANCE_PCT` is no longer needed (PF-07).

### Consequences
- **Minute-data cleaning order:** parse → convert `Z` to UTC−05:00 → PF-09 (drop off-minute
  records that have a whole-minute twin, floor the rest) → P-02 / G-03 duplicates → PF-02 (÷ 60 for
  tagged files) → range checks (STP-07 / STP-08 / STP-09, HR-08 / HR-09 / HR-10) → stuck sensor → coverage.
  `STEPS_HARD_MAX` therefore applies to per-minute values.
- **Sleep application order:** parse / convert → stage count → sort stages → recompute `duration_min`
  (SL-07) → SLP-18 with the PF-06 correction → remaining session checks; SLP-09 uses the corrected
  `sleep_end`.
- **Gold:** sleep midpoint and resting HR use the reported `sleep_onset` / `sleep_end` after PF-06,
  with minutes selected by PF-03. Cohort aggregates exclude low-coverage days (M-03) and the HR of
  `steps_per_hour` participants (PF-04); both exclusions are counted.
- **Expected effects on the pinned snapshot** (usable as integration-test expectations; per source
  where both apply): 120,960 step records converted (3 participants; after de-duplication) and the
  same participants' heart rate flagged; 28 off-minute records dropped (PF-09) and 2 repeated
  whole-minute records removed (P034, G-03); 5,760 records of the repeated 2026-01-10 block removed
  and 4 repeated-day warnings; 7 participant-days below `MIN_DAY_COVERAGE` (4 at 0 %, 3 at 75 %);
  4 steps and 4 heart-rate sentinel records quarantined; 2 stuck runs (360 heart-rate minutes)
  quarantined; 14 survey rows quarantined (P999); 3 `sleep_end` corrected; 4 `duration_min`
  recomputed; 15 firmware values filled from the label. Highest quarantine rate per file ≈ 0.99 %.
- New checks for `Checks.md`: tagged-steps conversion, repeated day block (steps and heart rate),
  HR of `steps_per_hour` participants.

---

## D-011 — Table schemas (bronze, silver, data quality, gold)

**Date:** 2026-10-03
**Status:** Accepted
**Source:** decision record `analysis/2_architecture/Decision_Record_Schemas.md` (IDs match the form;
SC-01a was a follow-up question). Resolves the "exact columns" item of "Pending".

### Design decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| SC-01 | Lineage in silver | Every silver row keeps `source_file`, `source_position` and `run_id`. | `run_id` only; no lineage. |
| SC-01a | Lineage of `silver_minute` | Exempt: it is derived from two sources, so it keeps `run_id` only; each value is traced by joining on (`participant_id`, `ts_local`) to `silver_steps` / `silver_heart_rate`. | Four per-source lineage columns. |
| SC-02 | Local / UTC pairs | Minute tables (`ts_local`, `ts_utc`) and sleep sessions (`sleep_onset_*`, `sleep_end_*`); stages in local time only. | Every time column; minute tables only. |
| SC-03 | Per-night sleep metrics | Computed once, in `silver_sleep_session`. | Gold only (formula repeated in two marts). |
| SC-04 | Flags in `silver_minute` | Two columns, `steps_dq_flags` and `hr_dq_flags`. | One merged list. |
| SC-05 | Coverage in daily gold | `steps_coverage_pct` and `hr_coverage_pct`; each metric is excluded from cohort aggregates when its own source is below `MIN_DAY_COVERAGE`. | One combined `coverage_pct` excluding the whole day. |
| SC-06 | Chronotype comparison scope | Whole study window, recomputed every run from daily gold. | Per study week; both. |
| SC-07 | Participant attributes in daily gold | Not denormalized; join to `silver_participants`. | Denormalizing `chronotype`, `age`, `gender`. |
| SC-08 | Stages in bronze | `bronze_sleep` keeps `stages` as raw JSON text; stages are split in silver. | A separate bronze stage table. |

All table schemas below were approved as proposed.

### Conventions
- DuckDB / Parquet types; `VARCHAR[]` is a list. `dq_flags VARCHAR[]` lists the check IDs with a
  WARNING on the row (A-07). Every table has `run_id VARCHAR`.
- Silver lineage: `source_file VARCHAR`, `source_position INTEGER` (SC-01, SC-01a). A stage's
  origin is its session's `source_position` plus `stage_seq`.
- Partitions: facts by `study_date`; dimensions unpartitioned (A-19). `*_local` is primary, `*_utc`
  alongside (A-05, SC-02).

### Bronze (A-16)
One table per source: every source column as `VARCHAR`, unchanged, plus `extra_fields VARCHAR`
(JSON of undocumented keys, e.g. `_unit`), `source_file`, `source_position INTEGER`,
`ingested_at TIMESTAMP`, `run_id`.

| Table | Source columns |
|---|---|
| `bronze_participants` | `participant_id`, `device_id`, `age`, `height_cm`, `gender`, `chronotype`, `max_heart_rate` |
| `bronze_device_metadata` | `participant_id`, `device_id`, `wear_site`, `calibration_date`, `firmware_version`, `device_label` |
| `bronze_wellness_survey` | `participant_id`, `date`, `fatigue_score`, `stress_score`, `readiness_score`, `sleep_quality_score` |
| `bronze_sleep` | `participant_id`, `date`, `sleep_onset`, `sleep_end`, `efficiency_pct`, `restlessness`, `stages` (JSON) |
| `bronze_steps` | `participant_id`, `timestamp`, `steps` |
| `bronze_heart_rate` | `participant_id`, `timestamp`, `heart_rate_bpm` |

### Silver (D-004)
Plus lineage (SC-01) and `dq_flags` on every table, except as noted.

| Table | Grain / PK / partition | Columns |
|---|---|---|
| `silver_participants` | participant; PK `participant_id` | `participant_id VARCHAR`, `device_id VARCHAR`, `age INTEGER`, `height_cm INTEGER`, `gender VARCHAR`, `chronotype VARCHAR`, `max_heart_rate INTEGER`, `steps_unit_per_hour BOOLEAN` (PF-02, PF-04) |
| `silver_devices` | device; PK `device_id` | `device_id VARCHAR`, `participant_id VARCHAR`, `wear_site VARCHAR`, `calibration_date DATE`, `firmware_version VARCHAR` (from label, D-03), `device_model VARCHAR` (label text before the firmware), `device_label VARCHAR` |
| `silver_wellness_survey` | participant-day; PK (`participant_id`, `date`); `study_date` = `date` | `participant_id VARCHAR`, `date DATE`, `fatigue_score`, `stress_score`, `readiness_score`, `sleep_quality_score` (all `SMALLINT`) |
| `silver_sleep_session` | night; PK (`participant_id`, `date`); `study_date` = `date` | `participant_id VARCHAR`, `date DATE` (wake-up), `sleep_onset_local`, `sleep_onset_utc`, `sleep_end_local`, `sleep_end_utc` (`TIMESTAMP`; reported, PF-06 correction), `stage_count SMALLINT`, `total_sleep_min INTEGER`, `awake_min INTEGER`, `deep_sleep_pct DOUBLE`, `sleep_efficiency_pct DOUBLE` (recomputed), `reported_efficiency_pct DOUBLE`, `restlessness DOUBLE`, `sleep_midpoint_min INTEGER` |
| `silver_sleep_stage` | stage; PK (`participant_id`, `date`, `stage_seq`); `study_date` = `date` | `participant_id VARCHAR`, `date DATE`, `stage_seq SMALLINT`, `stage VARCHAR`, `start_local TIMESTAMP`, `end_local TIMESTAMP`, `duration_min INTEGER` (recomputed, SL-07) |
| `silver_steps` | minute with data (sparse); PK (`participant_id`, `ts_local`); `study_date` | `participant_id VARCHAR`, `ts_local TIMESTAMP`, `ts_utc TIMESTAMP`, `study_date DATE`, `steps INTEGER` (per minute, after PF-02) |
| `silver_heart_rate` | minute with data (sparse); PK (`participant_id`, `ts_local`); `study_date` | `participant_id VARCHAR`, `ts_local TIMESTAMP`, `ts_utc TIMESTAMP`, `study_date DATE`, `heart_rate_bpm SMALLINT` |
| `silver_minute` | every participant × minute (dense, 2,016,000 rows); PK (`participant_id`, `ts_local`); `study_date` | `participant_id VARCHAR`, `ts_local TIMESTAMP`, `ts_utc TIMESTAMP`, `study_date DATE`, `steps INTEGER` (null if missing or quarantined), `heart_rate_bpm SMALLINT` (null if missing or quarantined), `sleep_date DATE`, `sleep_stage VARCHAR` (PF-03), `in_sleep_session BOOLEAN` (PF-03, PF-05), `steps_dq_flags VARCHAR[]`, `hr_dq_flags VARCHAR[]` (SC-04); `run_id` only (SC-01a) |

### Data quality (D-002, A-07, A-21)
| Table | PK | Columns |
|---|---|---|
| `dq_quarantine` | (`run_id`, `source`, `source_file`, `source_position`, `check_id`) | `source VARCHAR`, `source_file VARCHAR`, `source_position INTEGER`, `check_id VARCHAR`, `reason VARCHAR`, `raw_record VARCHAR` (JSON), `run_id VARCHAR`, `quarantined_at TIMESTAMP` |
| `dq_results` (cumulative) | (`run_id`, `check_id`, `source`) | `run_id VARCHAR`, `run_started_at TIMESTAMP`, `check_id VARCHAR`, `source VARCHAR`, `severity VARCHAR` (ERROR / QUARANTINE / WARNING), `report_only BOOLEAN`, `rows_checked BIGINT`, `violations BIGINT` (0 recorded too), `rows_changed BIGINT`, `rows_quarantined BIGINT`, `metric_value DOUBLE` (report metrics, e.g. SLP-19), `escalated BOOLEAN` (XS-05) |

### Gold (D-005)
| Table | Grain / PK | Columns |
|---|---|---|
| `gold_daily_participant` (clinical) | participant-day; PK (`participant_id`, `date`); `study_date` = `date` | `participant_id VARCHAR`, `date DATE`, `study_day SMALLINT`, `study_week SMALLINT`, `steps_total INTEGER`, `active_minutes SMALLINT`, `steps_coverage_pct DOUBLE`, `mean_hr DOUBLE`, `resting_hr DOUBLE`, `hr_coverage_pct DOUBLE`, `sleep_onset_local TIMESTAMP`, `sleep_end_local TIMESTAMP`, `total_sleep_min INTEGER`, `deep_sleep_pct DOUBLE`, `sleep_efficiency_pct DOUBLE`, `sleep_midpoint_min INTEGER`, `fatigue_score`, `stress_score`, `readiness_score`, `sleep_quality_score` (`SMALLINT`), `steps_low_coverage BOOLEAN`, `hr_low_coverage BOOLEAN`, `flagged_value_count INTEGER`, `dq_flags VARCHAR[]` |
| `gold_weekly_participant` (biostatistics; immutable snapshot) | participant-week-version; PK (`participant_id`, `study_week`, `snapshot_version`) | `participant_id VARCHAR`, `study_week SMALLINT`, `week_start DATE`, `week_end DATE`, `chronotype VARCHAR`, `age INTEGER`, `gender VARCHAR`; for each metric in `steps_total`, `active_minutes`, `resting_hr`, `total_sleep_min`, `sleep_efficiency_pct`, `deep_sleep_pct`, `sleep_midpoint_min`, `readiness_score`, `fatigue_score`: `<metric>_mean DOUBLE`, `<metric>_sd DOUBLE`, `<metric>_n_days SMALLINT`; `flagged_value_count INTEGER`, `snapshot_version SMALLINT`, `frozen_at TIMESTAMP` |
| `gold_chronotype_comparison` | metric; PK `metric` (scope SC-06) | `metric VARCHAR`, `n_a INTEGER`, `mean_a`, `median_a`, `sd_a`, `iqr_a` (`DOUBLE`), `n_b INTEGER`, `mean_b`, `median_b`, `sd_b`, `iqr_b` (`DOUBLE`), `diff_mean_b_minus_a DOUBLE`, `diff_median_b_minus_a DOUBLE`, `n_participants_excluded INTEGER` |

*Amended by D-026: `gold_daily_participant` gains `activity_midpoint_min INTEGER` (after
`active_minutes`) and `resting_hr_coverage_pct DOUBLE` (after `hr_coverage_pct`);
`gold_weekly_participant` gains the `activity_midpoint_min_*` triple; new table `gold_participant`
(AU-06, AU-08, AU-09).*

### Consequences
- Any column change after this point is a schema change and needs approval (`CLAUDE.md`, A-33).
- `silver_participants.steps_unit_per_hour` is set from the steps files (STP-11) and drives the
  HR exclusion in gold (PF-04, XS-06).
- `gold_chronotype_comparison` has no partition and is fully rewritten each run (SC-06).

---

## D-012 — Stage 1 (ingest): local layout, raw ingestion log, fetch

**Date:** 2026-10-03
**Status:** Accepted
**Source:** questions asked before implementing stage 1 (no form).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| IG-01 | Local storage layout | `data/raw/` stays the downloaded source snapshot (nothing changes for profiling or `data/raw_manifest.json`). Pipeline layers live under `data/lake/` (`raw/`, `bronze/`, `silver/`, `gold/`, `dq/`, plus the publish manifest of A-20). In the cloud, one S3 prefix per layer (A-30). | Renaming the source snapshot to `data/source/` and using `data/raw/`, `data/bronze/`, … (changes the manifest, the profiling scripts and their outputs). |
| IG-02 | Raw ingestion log | New table `raw_ingestion_log` (Parquet): `source_key`, `size_bytes`, `md5`, `raw_path`, `ingest_date`, `ingested_at`, `run_id`, `action` (`copied` / `skipped_unchanged`). MD5 because it equals the S3 ETag of single-part objects: an unchanged file is detected from the listing, without downloading it. | The same table with SHA-256 (collision-resistant, but every S3 object must be downloaded to compare). |
| IG-03 | What ingest copies | Every object under the source prefix, including `data_dictionary.md` (PF-01) and unexpected files; bronze loads only the contract files. | Contract files only. |
| IG-04 | `make fetch-data` (A-15a) | Python standard library over HTTPS: list the public bucket, download, verify MD5 = ETag, compare with `data/raw_manifest.json`. | AWS CLI (`aws s3 sync --no-sign-request`): an external tool to install. |

### Implementation details (proposed during implementation; not asked separately)
- Raw copy path: `data/lake/raw/ingest_date=YYYY-MM-DD/run_id=<run_id>/<source_key>`. The `run_id`
  level keeps two ingestions on the same day apart, so a raw copy is never overwritten (A-16, A-20).
  `ingest_date` is the UTC date of the run start.
- `raw_ingestion_log` is written as one Parquet file per run under `data/lake/raw/_ingestion_log/`;
  readers take the union of all files.
- `run_id` format: `YYYYMMDDTHHMMSSZ-<8 hex>` (UTC start time + random suffix).
- The S3 source is read anonymously over HTTPS, which covers public buckets such as the study
  bucket. A private bucket would need signed requests; not implemented. ~~Reading the lake from S3 in
  later stages still uses DuckDB `httpfs` (A-15).~~ *The lake is local only; what changes on AWS is
  listed in the README (D-026, AUD-12).*
- Keys ending in `/` (S3 folder markers) are not files and are skipped.
- Hidden files of a local source (name starting with `.`, e.g. `.DS_Store`) are operating-system
  artefacts, not source objects, and are skipped.

---

## D-013 — Stage 2 (bronze): partitioning, lineage, text form

**Date:** 2026-10-04
**Status:** Accepted
**Source:** questions asked before implementing stage 2 (no form).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| BR-01 | Bronze partitioning and refresh | One partition per raw copy (source file version). A partition whose raw copy is unchanged is reused, not rebuilt, following ingest's MD5 skip; incremental and idempotent. Partitioning by `study_date` (A-19) starts in silver, where timestamps are converted. | Unpartitioned and fully rebuilt every run (simplest; does not scale to many files); `study_date` taken from the raw text (misplaces `Z` records near midnight and interprets dates in bronze). |
| BR-02 | `source_file` in bronze | The raw copy path (e.g. `raw/ingest_date=…/run_id=…/wearable_events/P001/steps.json`): identifies the exact file version; with `source_position` it locates the original record. | The logical source key (shorter, but the version needs a join with `raw_ingestion_log`). |
| BR-03 | Text form of JSON values | JSON is read with DuckDB; a number is stored in DuckDB's canonical text form (`1.50` → `1.5`, `1e3` → `1000.0`), which never changes its value. The exact bytes stay in the raw copy. Strings are stored unchanged. | Exact source spelling via a custom Python parser (slower, more own code). |

### Implementation details (proposed during implementation; not asked separately)
- The current bronze state is defined by the latest ingest run: its `raw_ingestion_log` rows give the
  current raw copy of every source key. Only contract files are loaded (D-012 IG-03): `participants/participants.csv`, `health_summaries/device_metadata.csv`,
  `health_summaries/wellness_survey.csv`, `wearable_events/<id>/{sleep,steps,heart_rate}.json`.
- Partition path: `bronze/<table>/<raw path without the leading raw/>.parquet` (mirrors the raw
  layout, so a raw copy maps to exactly one bronze file).
- `ingested_at` is the time the raw copy was made (its `copied` row in `raw_ingestion_log`); `run_id`
  is the run that built the bronze partition.
- CSV: read with the Python `csv` module to keep line numbers (`source_position` = file line, header =
  line 1). A UTF-8 BOM is removed from the header only, to identify column names. A documented
  column missing from the header is NULL; an undocumented column goes into `extra_fields`; a row with
  more fields than the header keeps the surplus in `extra_fields` under `_overflow`.
- JSON: `source_position` = 0-based index in the top-level array. Undocumented keys go into
  `extra_fields`; an array element that is not an object is kept whole in `extra_fields` under
  `_value`. A JSON `null` and a missing key are both NULL.
- A file that cannot be decoded or parsed: ~~fails the run with check FS-03 in the error message~~
  superseded by D-015 FC-02 (bronze records the error and continues; stage 3 fails with FS-03).
- Bronze is read only through `bronze_relation()`, which disables hive partitioning: the partition
  path keeps raw's `ingest_date=…/run_id=…` folders, and DuckDB would otherwise overwrite the `run_id`
  column (run that built the partition) with the raw copy's run.

---

## D-014 — Stage 3 (data quality): work area, run scope, check catalog

**Date:** 2026-10-04
**Status:** Accepted
**Source:** questions asked before implementing stage 3 (no form).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| DQ-01 | Where cleaned data lives between stages 3 and 4 | A DuckDB database per run, `data/lake/_work/run_id=<run_id>.duckdb`: transactional and inspectable when a run fails; removed after a successful publish or by retention. It is a work area, not a published layer. | Parquet staging files under `data/lake/dq/staging/` (more files to manage); memory only (nothing to inspect after a failure). |
| DQ-02 | What cleaning processes on each run (A-17) | All current bronze, every run, so rules that need whole-file context (G-03 duplicates across days, stuck runs over midnight, repeated day block) always see everything and the result does not depend on the run date. `--run-date D` only selects which silver / gold partitions are rewritten (D and the `LOOKBACK_DAYS` before it). At much larger scale the scope would have to be narrowed per file. | Cleaning only the rows of D ± lookback (cheaper, but context-dependent rules become windowed and results can depend on the run date). |
| DQ-03 | How the code knows the checks | A Python catalog (`src/pipeline/dq/catalog.py`) declares every check of `Checks.md`; a unit test compares IDs and severities with `Checks.md` and fails on any divergence. | Parsing `Checks.md` at run time (the pipeline would depend on a Markdown table). |

### Implementation details (proposed during implementation; not asked separately)
- Outputs per run, immutable: `data/lake/dq/dq_results/run_id=<id>.parquet`,
  `data/lake/dq/dq_quarantine/run_id=<id>.parquet` (D-011 columns), and the report
  `data/lake/dq/reports/run_id=<id>/report.json` + `report.md` (A-21). Cumulative readers take the union.
- The report is written at the end of every run, including a run that fails (D-002); a check with
  severity ERROR and at least one violation makes the run exit non-zero, and nothing is published.
- XS-05 is evaluated per source file once all input checks have run: quarantined rows of the file ÷
  its bronze rows, against `QUARANTINE_RATE_MAX`.
- `dq_quarantine.raw_record` is the bronze record (documented columns + `extra_fields`) as JSON; the
  exact bytes are reachable through `source_file` + `source_position`.
- Checks with no runtime meaning in the catalog (OUT-05, an idempotency test in CI) are declared but
  never recorded in `dq_results`.

---

## D-015 — Stage 3b: file and schema checks

**Date:** 2026-10-04
**Status:** Accepted
**Source:** questions asked before implementing part 3b (no form).
**Amends:** D-013 implementation detail on unparseable files.

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| FC-01 | What FS-04 ("expected keys present", ERROR) means for JSON | A documented key is missing when it appears in no record of the file (the column disappeared, which is what A-33 guards). A key absent from only some records is treated as a NULL value and handled by that field's checks. | Any record without the key fails the whole run. |
| FC-02 | Unparseable file (FS-03, ERROR) and the D-002 report | Bronze logs the error, writes `bronze/_parse_errors/<raw path>.json`, leaves that file without a partition and continues. Stage 3 finds the contract file without a partition, records FS-03, writes the report, and the run fails without publishing. | Bronze stops at the first unparseable file (the run fails with no DQ report, contradicting D-002). |

### Implementation details (proposed during implementation; not asked separately)
- Order inside part 3b: FS-01, FS-03, FS-04 (from the raw copies: only there can a missing key be
  told apart from a NULL value; for CSV, from the header), FS-07, FS-05 (from bronze `extra_fields`),
  FS-02.
- FS-02 checks the three wearable files for every participant listed in `participants.csv`.
- FS-07 normalizes text into work tables `w_<source>` (bronze tables stay untouched for
  `raw_record`): leading / trailing whitespace (including Unicode spaces) and BOMs are removed from
  every documented column except `stages`; `gender` and `wear_site` are lowercased; `chronotype`,
  `participant_id` and `device_id` are uppercased. `rows_changed` counts changed values.
  Lowercasing `stages[].stage` happens when stages are split (part 3e), counted under FS-07.
- `make bronze` exits 0 when a file is unparseable (the error is logged), so the next stage can
  record FS-03 and fail with a report.

---

## D-016 — Stage 3c: dimensions (implementation record)

**Date:** 2026-10-04
**Status:** Accepted
**Source:** implementation of part 3c. No new design question: the rules are D-003 D-01..D-04,
G-03 and D-010 T-01..T-04. This entry records how they were applied where the rule text leaves
room.

### Implementation details (proposed during implementation; not asked separately)
- Order: participants (PAR-01 → PAR-02 → FS-06 → PAR-03 → PAR-05..09 → PAR-10), devices (DEV-04 →
  DEV-06 → DEV-07 / DEV-08 → DEV-10 → DEV-09 / DEV-11), then the checks needing both (DEV-01 /
  DEV-02 → DEV-03 / DEV-12 → PAR-04 → PAR-11 / DEV-05). Typed results: work tables
  `c_participants`, `c_devices`.
- FS-06 for integer dimension columns accepts only `^-?\d+$` (e.g. `38.5` is not an integer).
- D-02 applied per device row whose participant exists: the winner is the device_metadata value when
  the label SN equals it, otherwise the participants.csv value (SN equal to participants', or to
  neither). Both tables take the winner; both rows are flagged DEV-03. A participant whose device_id
  was nulled by PAR-03 gets the metadata device back only when the label SN confirms it.
- D-01 (PAR-04): when device_metadata confirms one participant, that participant keeps the device and
  is still flagged PAR-04 (affected); the others lose it (NULL + flag).
- DEV-09 counts every firmware value not matching the pattern (blank included); DEV-11 only values
  that match the pattern but differ from the label, so a blank is not counted twice. `rows_changed`
  compares the final value with the reported one.
- Work tables are never altered with `ALTER TABLE … TYPE / ADD / DROP`; they are rebuilt with
  `CREATE TABLE … AS SELECT` (`DQContext.rebuild`). With DuckDB 1.5.6, a second `ALTER … TYPE` on a
  table updated in place read another column's value from before its `UPDATE` (found by the FS-06
  and DEV-07 fixtures).
- Fixtures: `tests/fixtures/rules/_base/` (clean 3-participant dataset) plus one folder per cleaning
  rule with the defect, an `expected.json` (report counts and resulting values) and a README; one
  parametrized test runs them all through every registered stage-3 step.

---

## D-017 — Stage 3d: wellness survey (implementation record)

**Date:** 2026-10-04
**Status:** Accepted
**Source:** implementation of part 3d; rules from D-003 S-01 and G-03.

### Implementation details (proposed during implementation; not asked separately)
- Order: SUR-01 (quarantine non-enrolled participants, checked against the cleaned
  `c_participants`) → SUR-02 (quarantine invalid or out-of-window dates) → SUR-03 (G-03) → SUR-04 →
  SUR-05 → SUR-06. Output: work table `c_wellness_survey`.
- Round half up is implemented as `floor(x::DECIMAL(38,10) + 0.5)`. Verified: Python's `round()`
  rounds half to even (2.5 → 2) and DuckDB's `round()` rounds half away from zero (−2.5 → −3);
  neither is half up for every input (D-003 consequence). A dedicated fixture
  (`SUR-04-half-up`) covers 0.5, 4.5 and −0.5.
- SUR-04 counts a score as numeric when it matches `^-?\d+(\.\d+)?$`; anything else is set to NULL.
  SUR-04 runs before SUR-05, so a rounded value can then be clamped.
- FS-06 is not recorded separately for the survey: the date is covered by SUR-02 (quarantine) and
  the scores by SUR-04 (the survey-only exception to FS-06).

---

## D-018 — Stage 3e: sleep (implementation record)

**Date:** 2026-10-04
**Status:** Accepted
**Source:** implementation of part 3e; rules from D-003 SL-01..SL-09, G-03 and D-010 PF-03,
PF-05..PF-07, T-05.

### Implementation details (proposed during implementation; not asked separately)
- Order: SLP-01 → SLP-02 → SLP-03 → FS-06 (non-numeric `efficiency_pct` / `restlessness`:
  quarantine, as for every fact table) → SLP-06 (parse, convert) → SLP-04 (G-03) → stages (FS-07
  value normalization, SLP-06, SLP-12, SLP-13, SLP-15, SLP-14 sort, SLP-17, SLP-16) → SLP-18 →
  SLP-07 → SLP-08 → SLP-09 → SLP-10 / SLP-11 → SLP-19 → SLP-20 → SLP-05. Duplicates are resolved
  after timestamps are parsed, as for minute data (D-010).
- Timestamps are classified (`naive` / `utc` / `offset`) and converted explicitly to study-local
  time by shared SQL macros (`dq/timestamps.py`), because a plain DuckDB CAST drops `Z` and offsets.
- A stage-level failure (SLP-06, SLP-12, SLP-13, SLP-15) quarantines the whole session; its stages are
  dropped with it.
- SLP-06 counts quarantined sessions plus converted timestamp values; the session is flagged when any
  of its timestamps (session or stage) was converted.
- SLP-14: `rows_changed` = sessions whose stages were re-sorted; `violations` = sessions still out of
  the documented order after sorting.
- SLP-18 `violations` = sessions where the first stage does not start at `sleep_onset` or the last
  non-awake stage does not end at `sleep_end`; `rows_changed` = sessions whose `sleep_end` was replaced.
- SLP-19 `violations` = sessions whose recomputed efficiency, rounded to the reported precision (0.1),
  differs from the reported value; `metric_value` = median |reported − recomputed|. No row is flagged.
- SLP-20 flags the later of two overlapping sessions.
- Stage values normalized here are added to the FS-07 result of `sleep` (one dq_results row per check
  and source: `DQContext.record` accumulates repeated records).

---

## D-019 — Stage 3f: minute data (implementation record)

**Date:** 2026-10-04
**Status:** Accepted
**Source:** implementation of part 3f; rules from D-003 M-01, M-02, M-04, G-03 and D-010 PF-02,
PF-08, PF-09, T-06..T-08.

### Implementation details (proposed during implementation; not asked separately)
- Order per source: folder (STP-01 / HR-01) → parse (STP-02 / HR-02) → Z / offset conversion
  (STP-03 / HR-03) → repeated day block (STP-12 / HR-13, file order, after conversion) → window
  (STP-05 / HR-06) → PF-09 (STP-04 / HR-05) → HR-04 count → G-03 (STP-06 / HR-07) → STP-11 ÷ 60 →
  ranges (STP-07 / STP-08 / STP-09; HR-08 / HR-09 / HR-10) → stuck sensor (HR-11).
- STP-07 and HR-08 include the integer cast, so FS-06 is not recorded separately for minute data.
- HR-11: a run is identical values over consecutive minutes; a missing minute ends the run.
  `metric_value` = number of participant-days with a stuck run.
- Rows removed by cleaning (PF-09 drops and G-03 duplicates) are kept per source in
  `DQContext.removed` and written to the report as `rows_removed_by_cleaning` (the "removed" term of
  OUT-04).

---

## D-020 — Stage 4: silver and the run orchestrator (implementation record)

**Date:** 2026-10-04
**Status:** Accepted
**Source:** implementation of stage 4; schemas from D-011, rules from D-003 SL-09, D-010 PF-03 /
PF-04 / T-09 / T-10 / T-13, scope from D-014 DQ-02, publish model from D-006 A-20.

### Implementation details (proposed during implementation; not asked separately)
- `pipeline run` runs stages 1–4 in one process with one `run_id` and one DQ report (the checks of
  stage 4 need stage 3's context). It requires `--run-date D` or `--full-refresh`; `make run` uses a
  full refresh unless `RUN_DATE` is given. If stage 3 has an ERROR violation, the run stops after
  stage 3, writes the report and publishes nothing.
- Run window: D and the `LOOKBACK_DAYS` before it, clipped to the study days. Dimensions are rewritten
  on every run.
- Paths: `silver/<table>/run_id=<id>/part.parquet` (dimensions) and
  `silver/<table>/study_date=<d>/run_id=<id>/part.parquet` (facts). A day with no rows still gets an
  empty partition file, so publishing it replaces older content. Written partitions are staged in a
  run catalog (`lake/catalog.py`) that overlays the published manifest until stage 6 publishes.
- `silver_minute`: `sleep_stage` and `sleep_date` come from the stage that contains the minute (so the
  `awake` stage after `sleep_end` has a stage and a date, with `in_sleep_session` false); with
  overlapping sessions (SLP-20) the session with the later onset wins.
- `sleep_midpoint_min` is rounded half up to whole minutes.
- Stage-4 checks: STP-10 / HR-12 count participant-days below `MIN_DAY_COVERAGE` (the day flag and
  `coverage_pct` live in gold); XS-01 counts minutes with data in exactly one source; XS-02 flags the
  session when the mean steps over its non-awake minutes exceeds `STEPS_DURING_SLEEP_MAX`; XS-03 counts
  participants whose mean heart rate in sleep sessions is not below the rest; XS-04 counts
  (participant, date) pairs with a survey or a session but not both; XS-06 flags every heart-rate
  record of `steps_per_hour` participants (`metric_value` = participants).

---

## D-021 — Stage 5 (gold): weekly exclusions, snapshot clock

**Date:** 2026-10-04
**Status:** Accepted
**Source:** questions asked before implementing stage 5 (no form).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| GD-01 | Low-coverage days in the weekly mart | The same rule as the cohort comparison (M-03, SC-05): a weekly metric ignores the days on which its own source is below `MIN_DAY_COVERAGE`; `<metric>_n_days` counts valid days only. Weekly and cohort figures stay consistent. | Averaging every day with data and leaving the filtering to biostatistics (a 75 % day lowers the steps mean). |
| GD-02 | Heart rate of `steps_per_hour` participants in the weekly mart | Included: the weekly mart is per participant; `flagged_value_count` shows the XS-06 values. The PF-04 exclusion applies to the cohort comparison only. | NULL `resting_hr` for those participants. |
| GD-03 | Clock for freezing a week (A-08a) | The run date for `--run-date D`; a `--full-refresh` uses the current UTC date. Week W is frozen once that date is at least its last day + `LOOKBACK_DAYS`. | A full refresh measured against the last study day (week 4 would wait). |

### Implementation details (proposed during implementation; not asked separately)
- ~~Gold is computed from the run's work database (all study days, D-014 DQ-02); `gold_daily_participant`
  writes the run-window partitions, the weekly snapshots and the comparison are computed over all days.~~
  *Superseded by D-026 AU-07: the weekly snapshots and the comparison aggregate the daily mart as the
  run publishes it.*
- `gold_daily_participant` is dense: one row per enrolled participant and study day (50 × 28), also on
  days without data. Coverage columns are percentages (0–100); `*_low_coverage` = coverage below
  `MIN_DAY_COVERAGE`. `active_minutes` and the step / heart-rate metrics are NULL on a day without
  data for that source. `resting_hr` = mean heart rate over the minutes inside the sleep session that
  ends that day (PF-03).
- `flagged_value_count` = minutes with a non-empty flag list (steps and heart rate) + 1 for a flagged
  sleep session + 1 for a flagged survey; `dq_flags` = the distinct check IDs among them. Weekly
  `flagged_value_count` sums the week's days.
- Weekly snapshots: `gold/gold_weekly_participant/study_week=<w>/snapshot_version=<v>/part.parquet`,
  never deleted. A frozen week gets a new version only when its content (all columns except
  `snapshot_version`, `frozen_at`, `run_id`) differs from the latest version.
- Chronotype comparison: per participant mean first, then per cohort; `sd_*` = sample standard
  deviation, `iqr_*` = p75 − p25; exclusions per metric: low-coverage days (steps metrics: steps
  coverage; `resting_hr`: heart-rate coverage), `steps_per_hour` participants for `resting_hr` (PF-04),
  NULL chronotype. `n_participants_excluded` counts enrolled participants that contribute nothing to
  the metric.
- Every gold table carries `run_id` (D-011 conventions).
- Computed DOUBLEs in gold (means, standard deviations, coverage, cohort statistics) are rounded to
  `GOLD_DECIMALS` = 6: parallel aggregation can change the last bits of a mean between runs, which
  made an unchanged week look changed (found by the weekly re-run check) and would break the
  identical-checksum idempotency test (OUT-05).
- `frozen_at` is the run's start time (UTC), not the wall clock at write time.
- `pipeline run` writes the DQ report even when stage 4 or 5 fails unexpectedly (status `failed`, with
  the error), as D-002 requires.

---

## D-022 — Output invariants and stage 6 (publish): implementation record

**Date:** 2026-10-04
**Status:** Accepted
**Source:** implementation of the output invariants (D-003 P-01, `Checks.md` OUT-01..05) and stage 6;
publish model from D-006 A-20, work area from D-014 DQ-01, retention from D-010 T-14.

### Implementation details (proposed during implementation; not asked separately)
- `pipeline run` gains a last stage, `publish`, which is the default. `--until gold` builds and
  checks everything but publishes nothing (its partitions stay unreferenced and fall to retention).
- The output invariants run after the last built stage (silver or gold) and before the report is
  finalized, so a violation is an ERROR of the run: the report says `failed` and nothing is published.
  - OUT-01 / OUT-02 / OUT-03 read every silver and gold table as the run would publish it (published
    partitions overlaid with the ones the run staged). Keys: the D-011 primary keys; weekly snapshots
    by (`participant_id`, `study_week`, `snapshot_version`), the comparison by `metric`. OUT-03
    checks every table with `participant_id` against `silver_participants`.
  - OUT-04 reconciles per source over the run's full cleaned tables (D-014 DQ-02): bronze rows =
    cleaned rows + quarantined rows + rows removed by cleaning. Sleep is reconciled per session
    (one bronze row per session; stages are nested in it). `metric_value` = the signed gap.
- Manifest `data/lake/_manifest.json`: `run_id`, `previous_run_id`, `published_at` and
  `tables` → partition → path. Written to a temporary file and renamed (atomic). For
  `gold_weekly_participant` the manifest points at the latest version of each week; older versions
  stay on disk and are never deleted (A-20).
- Every published manifest is also kept as `data/lake/_manifests/run_id=<id>.json`;
  `python -m pipeline.cli rollback RUN_ID` copies one of them over the current manifest. A rollback
  works while the partitions it references are within retention.
- Retention runs after each publish: a silver / gold partition file not referenced by the current
  manifest is deleted once the run that wrote it (the start time in its `run_id`) is older than
  `RUN_RETENTION_DAYS`. Raw, bronze, DQ results / reports and manifest history are not touched.
  The publishing run's work database is deleted right after publishing; work databases of runs that
  did not publish are deleted by the same retention.
- OUT-05 is a pytest test (runs in CI): two full refreshes on the base fixture must give, per
  published table, the same row count and the same order-independent checksum of every column
  except `run_id` and `frozen_at`, and the same weekly snapshot paths.

---

## D-023 — Range backfill (A-18)

**Date:** 2026-10-04
**Status:** Accepted
**Source:** questions asked before implementing the `--start` / `--end` backfill of D-006 A-18 (no form).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| BF-01 | How a backfill runs | One run: one `run_id`, one DQ report and one atomic publish rewrite the partitions of the range; either the whole range is published or nothing. Cleaning already processes all of bronze (D-014 DQ-02), so only the partitions written change. | One daily run per date in the range (one report and publish per day; a failure halfway leaves half the range published). |
| BF-02 | Lookback | None: a backfill rewrites exactly `start..end`, clipped to the study days. `LOOKBACK_DAYS` belongs to the automatic daily run (late data). | `start − LOOKBACK_DAYS .. end`, like the daily run. |
| BF-03 | Clock for freezing weekly snapshots (GD-03) | The current UTC date, as for a full refresh: a backfill runs over past data. A frozen week whose content the backfill changed gets a new version (A-08a). | The end date `E` (only weeks with last day + `LOOKBACK_DAYS` ≤ E would be frozen). |

### Implementation details (proposed during implementation; not asked separately)
- `pipeline run --start S --end E` (`make run START=S END=E`); `--start` is exclusive with
  `--run-date` and `--full-refresh`, and `--start` / `--end` must be given together. `start > end` is
  an error; a range outside the study writes no fact partitions (dimensions are still rewritten).

---

## D-024 — Delivery: Docker image, CI, end-to-end fixture dataset

**Date:** 2026-10-04
**Status:** Accepted
**Source:** questions asked before implementing D-007 A-26 / A-28 and D-006 A-15a (no form).
**Amends:** the D-007 consequence "if `httpfs` is installed while building the Docker image …".

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| DL-01 | DuckDB `httpfs` in the image | Not installed: nothing uses it, since S3 is read with the Python standard library (D-012 IG-04). | Installing it anyway, for a future direct S3 read (a download at build time for nothing today). |
| DL-02 | Where the container reads data | `./data` is mounted at `/app/data`: the default source is `data/raw/` (after `make fetch-data`) and the lake stays on the host for inspection. `SOURCE=s3://…` reads the public bucket directly, as on Fargate. | Reading S3 by default (no `make fetch-data` needed). |
| DL-03 | End-to-end fixture dataset | `tests/fixtures/e2e/`: 4 participants (2 per chronotype) × 28 days, one injected defect per family (duplicate participant, unknown participant survey, `steps_per_hour`, steps above the hard maximum, conflicting heart-rate duplicate, stuck sensor, restlessness out of range). The integration test runs the CLI (full refresh → daily run → backfill) and asserts the exact DQ report counts, the output invariants, the manifest and gold. The OUT-05 idempotency test moves to `tests/integration/` and uses this dataset. | Running the clean `_base` only (the defects are already covered by the per-rule fixtures). |
| DL-04 | What CI runs | GitHub Actions, two jobs: `make lint` + `make test` with uv; and the Docker image built (runtime target) plus the test image built and pytest run inside it, which validates the Dockerfile. CI runs only once the repository is pushed to GitHub. | ruff + pytest only (the Dockerfile not validated). |

### Implementation details (proposed during implementation; not asked separately)
- `Dockerfile`: `python:3.12-slim`, uv 0.7.21 copied from its official image, `uv sync --frozen`
  into `/opt/venv`. Two targets: `runtime` (no dev dependencies, non-root user, entrypoint
  `python -m pipeline.cli`, default command `run --full-refresh`) and `test` (dev dependencies,
  `tests/` and `Checks.md`, which the catalog consistency test reads; default command pytest).
  `.dockerignore` is an allowlist, so `data/`, `.venv/` and `.git/` never enter the build context.
- `make docker-build`, `make docker-run` (same `RUN_DATE` / `START` `END` / `SOURCE` as `make run`; runs
  as the host user so the files it writes in `./data` belong to them), `make docker-test`.
- The e2e dataset is versioned (3.1 MB) and regenerated by `tests/fixtures/e2e/generate.py`. The first
  two days have every minute, so the coverage-gated metrics (steps, `resting_hr`) have valid days; the
  others have 60 minutes and are flagged by STP-10 / HR-12.
- FS-04 reads the JSON files one per query: unnesting all of them in one query cannot spill to disk
  and ran out of memory in an 8 GB container (found by the first containerized full run). Results are
  unchanged (the containerized full run reproduces the host report exactly).

---

## D-025 — README delivery sections and the deliverable query

**Date:** 2026-10-05
**Status:** Accepted
**Source:** questions asked before writing the README sections of D-008 (no form).

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| RD-01 | How the analytical query is delivered | A SQL file, `sql/gold/chronotype_comparison.sql`, run by `make query` against the published tables (one DuckDB view per table, from the manifest; no new dependency). The README shows the query's output on the study data: all metrics of `gold_chronotype_comparison`. | The query and its output pasted in the README only. |
| RD-02 | Reading of the results | A short descriptive reading: where cohorts A and B differ most and where not, stating the limits (A-12 is descriptive only: no test, no intervals; 22–28 participants per cohort; PF-04 and coverage exclusions). | Numbers only. |
| RD-03 | AI usage disclosure | A factual draft written by the AI (what the AI did, what the author decided, how the work was verified), marked as a draft for the author to review before delivery. *Reviewed by the author on 2026-10-06; the draft marker was removed.* | Headings only, for the author to write. |

### Implementation details (proposed during implementation; not asked separately)
- `pipeline.cli query FILE` prints the result as a Markdown table (pasted into the README as is);
  `lake/catalog.create_views` builds the views.
- A-13's "eight metrics" appear as nine rows: the survey metric is split into `readiness_score` and
  `fatigue_score`, as defined in D-005.
- The README's security section restates A-32 and what the repository already does (no data
  committed, no credentials, non-root container, allowlisted build context, logs without measurement
  values); it adds no new control.

---

## D-026 — Audit: operations, data-quality signal, marts (decision record)

**Date:** 2026-10-06
**Status:** Accepted
**Source:** audit of commit `8e53ab1` (`analysis/3_audit/findings.md`) and its decision record
`analysis/3_audit/Decision_Record_Audit.md` (IDs match: finding AUD-xx → decision AU-xx).
**Amends:** D-002 rule 2 (XS-05 scope), D-005 A-13 (new metric) and the resting-HR exclusion of
M-03 / SC-05, D-011 (gold schemas), D-021 (what the weekly mart and the comparison are computed
from). Notes are added inline where older text no longer holds.

### Decisions
| ID | Topic | Decision | Rejected |
|---|---|---|---|
| AU-01 | Concurrent runs (AUD-01) | Lake lock `_lock.json` (atomic create; S3: conditional PUT) held by every command that writes the lake; a second writer fails at once (exit 1). A lock older than `LOCK_STALE_HOURS` = 6 is replaced; `pipeline.cli unlock` removes one by hand. Before publishing, the run checks that the manifest is the one it read and fails without publishing otherwise. | Publish check only; documenting scheduler concurrency only; 2 h / 24 h. |
| AU-03 | XS-05 and stuck sensors (AUD-03) | Quarantines by HR-11 do not count toward the XS-05 rate (`QUARANTINE_RATE_EXCLUDED_CHECKS`); every other reason still escalates. | XS-05 as an alert only; keeping it. |
| AU-04 | STP-09 (AUD-04) | Report-only: counted, no per-row flag. | Flag kept but left out of `flagged_value_count`; keeping it. |
| AU-05 | PF-04 (AUD-05) | Kept; the measured ≈ 2.4 bpm daytime leak into the sleep window is documented. | Including the 3 participants; using only their minutes before 07:00. |
| AU-06 | `resting_hr` coverage (AUD-06) | New `gold_daily_participant.resting_hr_coverage_pct` (sleep-window minutes with heart rate ÷ window minutes, PF-03); `resting_hr` counts in weekly / cohort aggregates when it is ≥ `MIN_DAY_COVERAGE`, replacing the calendar-day test for this metric. | NULL without a column; keeping the day test. |
| AU-07 | One source of truth (AUD-07) | `gold_weekly_participant` and `gold_chronotype_comparison` aggregate `gold_daily_participant` as the run publishes it (published partitions overlaid with the run's). | Computing from all of bronze, documented. |
| AU-08 | Participant attributes (AUD-08) | New `gold_participant` (`participant_id`, `chronotype`, `age`, `gender`, `height_cm`, `steps_unit_per_hour`, `run_id`; PK `participant_id`; unpartitioned, rewritten every run), readable by both teams. No `device_id` (A-14 stands). | Read access to `silver_participants`; denormalizing into the daily mart (reverses SC-07). |
| AU-09 | Query and activity timing (AUD-09) | (1) The deliverable SQL recomputes the comparison from `gold_daily_participant` + `gold_participant`; a test checks it equals `gold_chronotype_comparison`. (2) New metric `activity_midpoint_min` (steps-weighted mean minute of the day) in the daily, weekly and comparison marts, valid on days with enough step coverage. | Neither. |
| AU-11 | Deploying a gold schema change (AUD-11) | A run that finds published `gold_daily_participant` partitions with another column set fails ("run --full-refresh") and publishes nothing; the first run after deploying is a full refresh. | `union_by_name` (old days silently NULL in the new columns). |

### Implementation details (proposed during implementation; not asked separately)
- **AU-02 (AUD-02):** a frozen week is compared with the version the published manifest points at,
  never with the disk listing (A-20). A changed week gets the number after the highest version in
  any published manifest (`_manifests/`), so published numbers are contiguous; a file left at that
  path by a run that did not publish is replaced (safe under the AU-01 lock). A published version
  with an older column set counts as changed.
- **AU-10 (AUD-10):** `rollback` refuses an unknown run ID and a manifest that references a missing
  partition (`RollbackError`, exit 1), and holds the lock.
- **AU-01:** the lock covers `ingest`, `bronze`, `dq`, `run`, `rollback`; `fetch-data` (writes
  `data/raw/`) and `query` (read only) do not take it. The lock file records `run_id`, `acquired_at`,
  host and pid; a run releases only its own lock. The publish check compares the manifest's `run_id`
  with the one read when silver started; it runs before the report is finalized (the report says
  `failed`) and again inside `publish`.
- **AU-06:** window minutes = `ceil(epoch(sleep_end) / 60) − ceil(epoch(sleep_onset) / 60)`, so the
  minutes of the first night before the study's first minute count as missing.
- **AU-09:** `activity_midpoint_min` uses the start of each minute and is rounded half up to an
  integer, like `sleep_midpoint_min`; NULL on a day without steps. Linear mean over the calendar day
  (activity is diurnal; no midnight wrap). The CLI's views set `getvariable('min_day_coverage')` from
  `config.py`, so the SQL file does not hardcode the threshold.
- **AU-11:** the check compares each kept partition's columns with the columns this version writes;
  `SchemaChanged` fails the run like an ERROR (report written, exit 1).

### Consequences
- **AU-03:** a stuck sensor longer than 5 % of a file no longer stops the run; HR-11 still reports
  every quarantined minute and `metric_value` = participant-days with a stuck run.
- **AU-04:** on the study data, participant-days with flags drop from 952 to 98.
- **AU-06:** on the study data, 12 nights the day test kept fall below the window threshold (11
  first nights, 1 night with a stuck sensor; 10 of them count in the cohort `resting_hr`), and 3
  nights the day test dropped (75 % days) have a fully covered window and now count; the cohort
  means move by < 0.001 bpm.
- **AU-07:** late data outside a daily run's window reaches the weekly mart only through a backfill
  (D-023), exactly as it reaches the daily mart.
- **AU-11:** deploying this version requires `make run` (full refresh) once.
- New config keys: `LOCK_FILE`, `LOCK_STALE_HOURS`, `QUARANTINE_RATE_EXCLUDED_CHECKS`;
  `GOLD_METRICS` gains `activity_midpoint_min`.

---

## Pending (not decided — do not assume)
Nothing pending. The four decision forms were converted on 2026-10-03 into English decision
records (decision taken, rejected alternatives with their trade-offs, where it is recorded), which
closes the translation item: `analysis/1_data_quality/Decision_Record_Data_Quality.md`,
`analysis/1_data_quality/Decision_Record_Post_Profiling.md`, `analysis/2_architecture/Decision_Record_Architecture.md`,
`analysis/2_architecture/Decision_Record_Schemas.md`.
