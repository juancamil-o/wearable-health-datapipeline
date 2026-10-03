# Decision record — Architecture

Record of the architecture decision form, decided on 2026-10-01 (DECISIONS.md D-004 to D-008).
Each entry shows the decision taken, the rejected alternatives with the one-line trade-off
considered at the time, and where it is recorded. *(recommended)* marks the option the form
recommended. Follow-up questions asked outside the form (A-08a, A-12a, A-15a) are included from
`DECISIONS.md`. The binding text is `DECISIONS.md`: if this record and `DECISIONS.md` differ,
`DECISIONS.md` wins. The form was originally written in Spanish.

Already decided before this form: relational model + Parquet + DuckDB (D-001), data-quality
severities (D-002), cleaning rules (D-003).

---

## Part 1 — Base model (silver)

### A-01 · Layers

**Decision:** A. Medallion: bronze → silver → gold — the vocabulary the evaluator expects (the brief
itself says "Gold"); maps directly to S3 prefixes. *(recommended)*

**Rejected alternatives:**
- B. raw → staging → marts (dbt style) — natural with dbt; less recognizable outside that world.
- C. Two layers: raw → modeled — simple; loses the traceability of cleaning.

**Recorded in:** DECISIONS.md D-004 A-01.

### A-02 · Sleep model in silver

**Decision:** A. Two tables: session (`participant_id, date`) + stage
(`participant_id, date, stage_seq`) — allows crossing heart rate by stage; metrics are computed from
the stages, as the dictionary asks. *(recommended)*

**Rejected alternatives:**
- B. One session table with pivoted stage minutes (`light_min`, `deep_min`, …) — simple; loses the
  detail of each stage.

**Recorded in:** DECISIONS.md D-004 A-02.

### A-03 · Steps and heart rate: one table or two?

**Decision:** A. One cleaned table per source + a unified minute table derived from both — each
source is cleaned and quarantined separately (a stuck heart-rate run does not erase steps); the
consumer gets everything joined. *(recommended)*

**Rejected alternatives:**
- B. One combined table from the start — fewer tables; mixes the lineage and flags of two sources.
- C. Only two tables; the consumer joins — no redundancy; every consumer repeats the join.

**Recorded in:** DECISIONS.md D-004 A-03.

### A-04 · Minute grid: dense or sparse?

**Decision:** A. Dense in the unified table: participant × every minute of the window, null where
data is missing — coverage is explicit (M-03 `coverage_pct` is trivial); ~4M rows is no problem.
*(recommended)*

**Rejected alternatives:**
- B. Sparse: only minutes with data — fewer rows; gaps are invisible.

**Recorded in:** DECISIONS.md D-004 A-04.

### A-05 · Storage time zone

**Decision:** A. `ts_local` (naive, UTC−05:00) as the primary column + `ts_utc` — all analysis is in
local time (days, sleep); UTC helps joining future sources. *(recommended)*

**Rejected alternatives:**
- B. Local naive only — simple; ambiguous if the study expands to other time zones.
- C. UTC only; local derived at query time — platform standard; every query must convert and day
  boundaries are easy to get wrong.

**Recorded in:** DECISIONS.md D-004 A-05.

### A-06 · What is "a day" when joining sources?

**Decision:** A. Local calendar day for activity and heart rate; sleep counts for its wake-up date
(`date`); the survey for its date — follows the dictionary; the row for day D reads "how I slept last
night → how I feel this morning → what I did today". Analysing activity → sleep needs a one-day lag.
*(recommended)*

**Rejected alternatives:**
- B. Sleep counts for the date it starts — activity and the following sleep in the same row;
  contradicts the dictionary's `date` and misaligns the survey.
- C. "Physiological day", wake to wake — more precise; complex and different per participant.

**Recorded in:** DECISIONS.md D-004 A-06.

### A-07 · Quarantine and `dq_flags`

**Decision (quarantine table):** A. One common table (`source`, `source_file`, `source_position`,
`check_id`, `reason`, `raw_record` as JSON, `run_id`) — one place for the report; uniform schema.
*(recommended)*

**Rejected alternatives:**
- B. One table per source with that source's schema — typed; 6 tables.

**Decision (`dq_flags` format):** A. A list of check IDs (e.g. `['HR-09', 'STP-09']`) — adding a
check does not change the schema; DuckDB and Athena support lists. *(recommended)*

**Rejected alternatives:**
- B. One boolean column per check — easy to filter; the schema changes with every new check.
- C. A delimited string — portable; has to be parsed.

**Recorded in:** DECISIONS.md D-004 A-07.

---

## Part 2 — Consumers and gold

### A-08 · How to serve clinical and biostatistics

**Decision:** A. Canonical silver + 2 gold marts: daily for clinical and weekly for biostatistics,
the latter materialized as an immutable snapshot per week — one source of truth; biostatistics can
reproduce any analysis. *(recommended)*

**Rejected alternatives:**
- B. Daily gold + the weekly as a view on top — no duplicated data; always shows the latest, not
  reproducible.
- C. Daily gold only; biostatistics aggregates on its own — fails "different schema".

**Recorded in:** DECISIONS.md D-005 A-08.

### A-08a · Weekly snapshot timing and revisions (follow-up question)

**Decision:** Week W is frozen once it has ended and `LOOKBACK_DAYS` have passed. If a later backfill
changes W, a new version is published and previous versions are kept.

**Rejected alternatives:**
- Freezing at week end — more versions.
- Freezing once and never revising — biostatistics and clinical can diverge.

**Recorded in:** DECISIONS.md D-005 A-08a.

### A-09 · Clinical schema (the brief does not define it)

**Decision:** A. One row per participant-day with all daily metrics (steps, heart rate, the sleep of
the night ending that day, survey, `coverage_pct`, flags) — what a clinical team reviews daily;
join-ready. *(recommended)*

**Rejected alternatives:**
- B. Minute detail refreshed daily + a daily view — useful to see what happens within the day;
  heavier.
- C. Ask the recruiter before deciding.

**Recorded in:** DECISIONS.md D-005 A-09. *Exact columns: D-011.*

### A-10 · Biostatistics schema ("different schema")

**Decision:** A. One row per participant-week with aggregates (mean, standard deviation, n valid
days) + denormalized participant attributes (chronotype, age, gender) — ready for R / SAS / Python
without joins; clearly different from the daily one. *(recommended)*

**Rejected alternatives:**
- B. Long format `(participant_id, week, metric, value)` — flexible for pivoting in statistical
  software; loses types and is less readable.
- C. One row per participant with per-week columns (`week1_steps`, `week2_steps`, …) — classic
  repeated-measures format (SPSS); the schema changes with the study length.
- D. Ask the recruiter before deciding.

**Recorded in:** DECISIONS.md D-005 A-10. *Exact columns: D-011.*

### A-11 · Week definition

**Decision:** A. Study week: days 1–7, 8–14, … from 2026-01-08 (a Thursday) — 4 complete,
comparable weeks. *(recommended)*

**Rejected alternatives:**
- B. ISO week (Monday to Sunday) — follows the calendar; 5 weeks, 2 of them partial.

**Recorded in:** DECISIONS.md D-005 A-11.

### A-12 · Chronotype comparison

**Decision (weighting):** A. Average per participant first, then per cohort — every person weighs
the same. *(recommended)*

**Rejected alternatives:**
- B. Average over all nights / days — participants with more data weigh more.

**Decision (statistical scope):** A. Descriptive: n participants, mean, median, standard deviation /
IQR per cohort and the between-cohort difference — within data-engineering scope; with ~25 per
cohort it is not over-interpreted. *(recommended)*

**Rejected alternatives:**
- B. A + test (Mann-Whitney U) and confidence intervals — more rigorous; scipy would be a new
  dependency, or it has to be implemented.
- C. Adjustment for age / gender (regression) — out of scope.

**Recorded in:** DECISIONS.md D-005 A-12.

### A-12a · WARNING-flagged values in gold aggregates (follow-up question)

**Decision:** Included (WARNING = suspicious but plausible, D-002). Each gold row exposes how many
flagged values it aggregates so consumers can filter. Exceptions: low-coverage days are excluded
from cohort aggregates (M-03), and the heart rate of `steps_per_hour` participants (D-010 PF-04).

**Rejected alternatives:**
- Excluding every flagged value.
- Deciding check by check.

**Recorded in:** DECISIONS.md D-005 A-12a.

### A-13 · Metrics for the deliverable query (≥ 3, with chronotype comparison; multiple choice)

**Decision:** all eight options were selected:
- Mean `total_sleep_min` *(recommended)*
- Mean `sleep_efficiency_pct` *(recommended)*
- Mean daily steps *(recommended)*
- Mean sleep midpoint time *(recommended)* — validates chronotype: evening types should sleep later.
- Mean `deep_sleep_pct`
- Resting heart rate (mean heart rate during sleep)
- Active minutes per day (steps > threshold; threshold in config)
- Mean survey scores (readiness, fatigue)

**Rejected alternatives:** none (every option was selected).

**Recorded in:** DECISIONS.md D-005 A-13 (definitions in "Metric definitions").

---

## Part 3 — Ingestion and execution

### A-15 · Ingestion source

**Decision:** A. Configurable: S3 or local copy; local by default, S3 documented — the evaluator can
run it without credentials and the cloud path is demonstrated. DuckDB reads S3 through its `httpfs`
extension, downloaded at runtime. *(recommended)*

**Rejected alternatives:**
- B. S3 only — faithful to the brief; whoever runs it needs bucket access.
- C. Local only — simplest; does not demonstrate reading from the cloud.

**Recorded in:** DECISIONS.md D-006 A-15.

### A-15a · How the data reaches whoever runs the pipeline (follow-up question)

**Decision:** The data is not committed (`data/` in `.gitignore`). `make fetch-data` downloads the
public bucket into `data/raw/` without credentials (the bucket is publicly listable). Tests and CI
use a small fixture dataset versioned in `tests/fixtures/`.

**Rejected alternatives:**
- Git LFS.
- Data only inside a zip delivery.

**Recorded in:** DECISIONS.md D-006 A-15a. *Later: D-009 versions `data/raw_manifest.json` only.*

### A-16 · Raw / bronze layer

**Decision:** A. Exact copy of the source files (immutable, by ingestion date) + a bronze table with
the data as text and metadata (`source_file`, `source_position`, `ingested_at`, `run_id`) —
reproducible even if the source changes; G-03 requires `source_position`. *(recommended)*

**Rejected alternatives:**
- B. Bronze table with metadata only; raw is the original source — less storage; cannot be
  reproduced if the source changes.
- C. File copy only — immutable; no per-record lineage metadata.

**Recorded in:** DECISIONS.md D-006 A-16.

### A-17 · Execution mode

**Decision:** A. Incremental by date (`--run-date D` reprocesses and overwrites partition D) +
`--full-refresh` — demonstrates daily freshness and per-partition idempotency. The source is not
split by date (one file per participant with all 28 days), so daily arrival is simulated by
filtering. *(recommended)*

**Rejected alternatives:**
- B. Always full refresh — trivially idempotent; does not scale and the "daily" argument is weak.
- C. Full refresh now; incremental documented as future work — less work; the evaluator does not see
  it working.

**Recorded in:** DECISIONS.md D-006 A-17.

### A-18 · Late data and backfill (depends on A-17)

**Decision:** A. Each daily run reprocesses the last N days (N in config) + range backfill
(`--start` / `--end`) — absorbs late data without intervention. *(recommended)*

**Rejected alternatives:**
- B. Manual range backfill only — simple; late data waits until someone notices.
- C. Nothing (not needed if A-17 were full refresh).

**Recorded in:** DECISIONS.md D-006 A-18. *N = 3 days: D-010 T-13.*

### A-19 · Partition key

**Decision:** A. By date (`study_date`) for facts; dimensions unpartitioned — matches the daily run
and per-partition overwrite; Athena filters by date. *(recommended)*

**Rejected alternatives:**
- B. By participant — matches how the files arrive; bad for the daily incremental.
- C. By date and participant — finer; ~1,400 small files (small-files problem).

**Recorded in:** DECISIONS.md D-006 A-19.

### A-20 · Atomic publish (required by D-002)

**Decision:** A. Each run writes to `runs/<run_id>/` and, on success, a `current` pointer is updated
— atomic switch, trivial rollback, history; needs a retention policy. *(recommended)*
Final rule in DECISIONS.md: a partition-level manifest — every partition is written to an
immutable path that includes its `run_id`, and publishing atomically replaces one manifest file
that maps every table partition to its current version (rollback = previous manifest; in the cloud
a single-object S3 PUT + Glue partition locations).

**Rejected alternatives:**
- B. Write to staging and rename the directory — simple; renaming is not atomic on S3.
- C. A DuckDB file with a transaction — atomic locally; does not translate to S3 / Athena.
- Also rejected when refining A: re-materializing every table per run (rewrites everything, does
  not scale); adopting Iceberg now (reopens D-001).

**Recorded in:** DECISIONS.md D-006 A-20. *Retention: D-010 T-14.*

### A-21 · Data-quality report

**Decision:** A. JSON (for machines) + Markdown (for people) per run, stored with the run, + a
cumulative `dq_results` table — reviewable in the repo, with history to see trends.
*(recommended)*

**Rejected alternatives:**
- B. JSON only — easy to process; awkward to read.
- C. HTML — prettier; more work to maintain.

**Recorded in:** DECISIONS.md D-006 A-21. *`dq_results` columns: D-011.*

---

## Part 4 — Stack and engineering

### A-22 · Language and dependency manager

**Decision:** A. Python 3.12 + uv with a lockfile — fast and reproducible; a new tool for some.
*(recommended)*

**Rejected alternatives:**
- B. Python 3.12 + pip with a pinned `requirements.txt` — universal; no lock of transitive
  dependencies (unless using pip-tools).
- C. Python 3.12 + Poetry — mature; slower and heavier.

**Recorded in:** DECISIONS.md D-007 A-22.

### A-23 · How transformations are written

**Decision:** A. SQL in DuckDB for transformations + Python to orchestrate — no extra dependencies;
DuckDB covers nested JSON, regex and window functions (stuck-sensor runs). *(recommended)*

**Rejected alternatives:**
- B. dbt-duckdb (new dependency) — tests, lineage and docs included; another tool to learn and
  configure.
- C. Python with dataframes (polars) (new dependency) — flexible; less readable for analysts.

**Recorded in:** DECISIONS.md D-007 A-23.

### A-24 · Data-quality framework

**Decision:** A. Custom checks (SQL + Python) in a catalog keyed by the `Checks.md` IDs — no
dependencies; the frameworks do not model quarantine or rate escalation (D-002). *(recommended)*

**Rejected alternatives:**
- B. Great Expectations (new dependency) — industry standard; heavy; quarantine has to be built
  separately.
- C. pandera or dbt tests (new dependency) — lighter; same problem with quarantine.

**Recorded in:** DECISIONS.md D-007 A-24.

### A-25 · Repository structure

**Decision:** A. This structure: `src/pipeline/` (ingest, bronze, silver, gold, dq, publish, cli,
`config.py`), `sql/` (SQL transformations per layer), `tests/` (`unit/`, `integration/`,
`fixtures/`), `docs/` (diagram, `Checks.md`, decisions), `Dockerfile`, `Makefile`, `README.md`,
`DECISIONS.md`. *(recommended)*

**Rejected alternatives:**
- B. Flat structure (scripts at the root) — quick to start; hard to maintain and test.

**Decision (move `1. Data Quality/` and `2. Architecture/` to `docs/` at the end):** Yes.
*(recommended)*

**Rejected alternatives:**
- No.

**Recorded in:** DECISIONS.md D-007 A-25. *Amended by D-009: study work lives in `analysis/`
(`1_data_quality/`, `2_architecture/`), which is what moves to `docs/` at the end.*

### A-26 · Containerization

**Decision:** A. One Dockerfile + Makefile (`make run`, `make test`) — the minimum needed;
docker-compose only if another service is added. *(recommended)*

**Rejected alternatives:**
- B. docker-compose with MinIO (local S3) + pipeline — a more faithful local ↔ cloud mapping; one
  extra service.
- C. docker-compose with an orchestrator (Dagster / Airflow) — shows real scheduling; heavy.

**Recorded in:** DECISIONS.md D-007 A-26.

### A-27 · Orchestration

**Decision:** A. CLI + Makefile locally; in the cloud, EventBridge Scheduler → ECS Fargate task,
daily and weekly — simple; the code does not depend on the orchestrator. *(recommended)*

**Rejected alternatives:**
- B. Dagster (new dependency) locally → Dagster+ or ECS — asset lineage and UI; heavy for the size.
- C. Airflow (new dependency) → MWAA — standard; the heaviest; MWAA has a fixed cost.

**Recorded in:** DECISIONS.md D-007 A-27.

### A-28 · Testing and CI

**Decision (framework):** A. pytest (new dependency, approved) — standard, simple fixtures.
*(recommended)*

**Rejected alternatives:**
- B. unittest (standard library) — no dependencies; more verbose.

**Decision (test types; multiple choice):** all four selected — unit tests per cleaning rule, each
with its fixture *(recommended, mandatory per `CLAUDE.md`)*; end-to-end integration on a small
fixture dataset *(recommended)*; idempotency (two runs, compare counts and checksums)
*(recommended)*; linter / formatter ruff (new dependency, approved).

**Rejected alternatives:** none (every option was selected).

**Decision (CI):** A. GitHub Actions running the tests and the linter — the evaluator sees the tests
pass. *(recommended)*

**Rejected alternatives:**
- B. No CI; `make test` only.

**Recorded in:** DECISIONS.md D-007 A-28.

### A-29 · Logging and monitoring

**Decision:** A. Structured JSON logs (standard `logging`) with `run_id`; in the cloud, CloudWatch
Logs + an SNS alarm on ERROR or escalation — no dependencies; ready to operate. *(recommended)*

**Rejected alternatives:**
- B. Plain-text logs — more readable locally; hard to query.

**Recorded in:** DECISIONS.md D-007 A-29.

### A-30 · Local ↔ cloud mapping

**Decision:** A. AWS serverless: S3 (layers), ECR (image), ECS Fargate (same container),
EventBridge Scheduler, Glue Data Catalog + Athena (queries), CloudWatch + SNS (alerts), IAM — the
same container runs on both sides; pay per use; the data is already in S3 us-east-1.
*(recommended)*

**Rejected alternatives:**
- B. AWS Lambda / Batch instead of Fargate — Lambda has 15 min / 10 GB limits; fine today, not at
  scale.
- C. A warehouse (Snowflake, Redshift, Databricks) — performance and governance; fixed cost.

**Recorded in:** DECISIONS.md D-007 A-30.

---

## Part 5 — Delivery and interview

### A-31 · Diagram tool

**Decision:** A. Mermaid in the README — versioned as code; GitHub renders it. *(recommended)*

**Rejected alternatives:**
- B. Excalidraw / draw.io exported to PNG + source file — more visual freedom; two files to
  maintain.
- C. Python `diagrams` library (new dependency) — AWS icons; another dependency.

**Recorded in:** DECISIONS.md D-008 A-31.

### A-32 · Health-data security

**Decision:** A. A README section: encryption at rest (SSE-KMS), least-privilege IAM per layer,
each team reads only its own mart, IDs already pseudonymized — adds value without diverting effort.
*(recommended)*

**Rejected alternatives:**
- B. Implement something (e.g. column masking) — demonstrates more; outside the requested scope.
- C. Not mention it.

**Recorded in:** DECISIONS.md D-008 A-32.

### A-33 · Schema evolution

**Decision:** A. Explicit contract: a missing column → ERROR (FS-04); a new column → WARNING (FS-05),
ignored until it is deliberately added to the contract — consistent with D-003; nothing enters
without review. *(recommended)*

**Rejected alternatives:**
- B. New columns propagate automatically — less maintenance; silent changes for consumers.

**Recorded in:** DECISIONS.md D-008 A-33.
