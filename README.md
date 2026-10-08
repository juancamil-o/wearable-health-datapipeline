# Wearable Health Data Pipeline

Turns the raw study exports (50 participants, 28 days: steps, heart rate, sleep, surveys)
into analysis-ready tables for clinical analytics (daily) and biostatistics (weekly).
Design decisions are recorded in [`DECISIONS.md`](DECISIONS.md) and are binding.

## Phases

| # | Phase | Where | Status |
|---|---|---|---|
| 0 | Profiling | [`analysis/0_profiling/`](analysis/0_profiling/findings.md) | Done: 61 findings, 17 open decisions |
| 1 | Data quality design | [`analysis/1_data_quality/`](analysis/1_data_quality/Checks.md) | Accepted (D-002, D-003, D-010) |
| 2 | Architecture | [`analysis/2_architecture/`](analysis/2_architecture/Decision_Record_Architecture.md) | Accepted (D-004 – D-008, D-011 table schemas) |
| 3 | Implementation | [`src/pipeline/`](src/pipeline/README.md), `sql/`, `tests/` | Stages 1–6 (`ingest`, `bronze`, `dq`, `silver`, `gold`, output invariants, `publish`) and range backfill done |
| 4 | Delivery | this README, `Dockerfile`, `.github/workflows/ci.yml` | Done |
| 5 | Audit | [`analysis/3_audit/`](analysis/3_audit/findings.md) | Done: 14 findings on the delivered pipeline, decided in D-026 and fixed |

## Repository map

```
├── README.md  DECISIONS.md  CLAUDE.md
├── Makefile  pyproject.toml  uv.lock  Dockerfile  .github/workflows/ci.yml
├── data/               raw/ (not versioned) + raw_manifest.json (versioned)
├── docs/               brief and data dictionary (not versioned)
│
├── analysis/           NOT part of the pipeline: study work, in phase order
│   ├── 0_profiling/    plan, findings, scripts, output
│   ├── 1_data_quality/ check catalog + decision form
│   ├── 2_architecture/ decision form
│   └── 3_audit/        audit findings, decision record, scripts
│
├── src/pipeline/       THE PIPELINE, run order 1-6 (D-009)
│   ├── ingest/  bronze/  dq/  silver/  gold/  publish/
│   ├── lake/           manifest catalog + run lock
│   ├── cli.py   config.py
├── sql/                gold/ (the deliverable query; stage SQL lives next to the Python)
└── tests/              unit/ integration/ fixtures/ (rules/ per cleaning rule, e2e/ dataset)
```

## How to run

```bash
make setup        # .venv from uv.lock (Python 3.12, uv)
make fetch-data   # download the public study bucket into data/raw/ (no credentials; ~3 min)
make ingest       # stage 1: copy data/raw/ into data/lake/raw/ (SOURCE=s3://... to read S3)
make bronze       # stage 2: load the current raw copies into data/lake/bronze/
make dq           # stage 3 alone: checks + cleaning, DQ report under data/lake/dq/reports/
make run          # stages 1-6 in one run (full refresh; RUN_DATE=YYYY-MM-DD for a daily run;
                  #   START=YYYY-MM-DD END=YYYY-MM-DD for a range backfill)
make query        # the deliverable query (chronotype comparison) on the published gold tables
make unlock       # remove the lake lock left by a run that died (a lock older than 6 h is replaced)
make test         # pytest: unit, end-to-end on tests/fixtures/e2e, idempotency (~3 min)
make lint         # ruff check + format check
make profile      # re-run the profiling (analysis only; ~2 min)
make audit        # re-measure the audit findings on the current lake (analysis only)
make manifest     # re-pin data/raw/ against S3 (only when the snapshot should change)

make docker-run   # the same run in the container (same RUN_DATE / START END / SOURCE); ./data mounted
make docker-query # the deliverable query in the container
make docker-test  # build the test image and run pytest inside it (what CI runs)
```

With Docker only (no Python, no uv):
`make docker-run SOURCE=s3://example-wearable-raw-bucket/data/`, then
`make docker-query`.

`make run` publishes only when no ERROR check fails; `python -m pipeline.cli rollback RUN_ID`
restores an earlier manifest (refused if retention already deleted any of its partitions). Commands
that write the lake hold a lock (`data/lake/_lock.json`): a second run started meanwhile fails at
once instead of overwriting the first one's publication (D-026 AU-01). After upgrading to a version
that changes a gold schema, run a full refresh first (a daily run refuses mixed schemas, AU-11).

## Architecture diagram

```mermaid
flowchart LR
    SRC[("Source<br/>public S3 bucket<br/>or data/raw/")]

    subgraph RUN["pipeline run — one run_id, one DQ report (Docker image · ECS Fargate)"]
        direction LR
        ING["1 ingest<br/>immutable raw copy<br/>+ raw_ingestion_log"]
        BRZ["2 bronze<br/>records as text<br/>+ lineage"]
        DQ["3 dq — input checks<br/>cleaning · quarantine · flags"]
        SLV["4 silver<br/>8 typed tables<br/>dense minute grid"]
        GLD["5 gold<br/>daily · participant<br/>weekly snapshots · comparison<br/>(weekly and comparison from daily)"]
        OUT{"output invariants<br/>OUT-01..04"}
        PUB["6 publish<br/>atomic manifest swap<br/>+ retention"]
        ING --> BRZ --> DQ --> SLV --> GLD --> OUT
        OUT -- "all pass" --> PUB
    end

    SRC --> ING
    DQ -. "rows" .-> QUA[("dq_quarantine")]
    DQ -. "every check" .-> REP[("DQ report<br/>report.json · report.md<br/>dq_results")]
    OUT -. "ERROR: nothing published" .-> REP
    PUB --> MAN[("_manifest.json<br/>current partition per table")]
    MAN --> CLI["clinical analytics<br/>gold_daily_participant<br/>gold_participant"]
    MAN --> BIO["biostatistics<br/>gold_weekly_participant<br/>gold_participant"]
    LCK[("_lock.json<br/>one writer at a time")] -. "held for the whole run" .- RUN
```

Every partition is written to an immutable path that carries its `run_id`; readers go through the
manifest, so a failed run (any ERROR) leaves the last published version untouched (D-002, D-006 A-20).
Data quality runs at three points: input checks and cleaning before silver (stage 3), cross-source
checks while building silver (stage 4), and output invariants after gold (they block publishing).
One run writes the lake at a time (the lock), and a run publishes only over the manifest it started
from (D-026 AU-01).

| Local | Cloud (AWS, D-007 A-30) |
|---|---|
| `data/lake/` on the local filesystem | S3, one prefix per layer |
| Docker image | ECR |
| `make run` / `make docker-run` | ECS Fargate task (same image) |
| Manual / Makefile trigger | EventBridge Scheduler (daily and weekly) |
| DuckDB views over the manifest (`make query`) | Glue Data Catalog + Athena |
| `_manifest.json` | Manifest object in S3 (single-object PUT is atomic) + Glue partition locations |
| `_lock.json` (`O_EXCL` create) | Lock object created with a conditional PUT (`If-None-Match: *`) |
| JSON logs on stdout | CloudWatch Logs |
| DQ report files | S3 + SNS alert on ERROR / escalation |
| — | IAM, least privilege per layer |

### Running on AWS: what changes

The table above is the design; it is not deployed, and the code is not drop-in for S3 (audit
finding AUD-12):

- **Lake I/O is local** (`pathlib`, `os.replace`, directory listings). Either mount EFS at
  `/app/data` on the Fargate task (no code change, the cheapest step), or add a storage layer for S3:
  writes through DuckDB / an object client, the manifest and the lock as conditional PUTs
  (`If-Match` / `If-None-Match`), retention by listing prefixes or by an S3 lifecycle rule on
  unreferenced prefixes.
- **Athena** reads Glue partition locations, which cannot be switched for all tables in one atomic
  step the way the manifest is; readers could briefly see two runs mixed. Iceberg (the evolution path
  of D-001) gives exactly that atomic multi-table snapshot.
- **Scheduling:** EventBridge daily and weekly rules; the lock makes an overlap fail fast, so the
  schedules need no coordination beyond a retry.

## Key decisions and assumptions

All decisions are in [`DECISIONS.md`](DECISIONS.md) (binding; D-001 – D-026), each with the
rejected alternatives. The ones that shape the result most:

| Topic | Decision | Ref |
|---|---|---|
| Engine and storage | DuckDB + Parquet; no warehouse, no table format (the manifest is a minimal one; Iceberg is the evolution path) | D-001, A-20 |
| Severity | Three levels: ERROR (run fails, nothing published), QUARANTINE (row out of silver, kept with its raw record), WARNING (row kept, flagged) | D-002 |
| Duplicates | Exact duplicates dropped; conflicting duplicates: the last occurrence in source-file order wins | D-003 G-03 |
| Time | Source timestamps are study-local (UTC−05:00); `Z` / offset timestamps are converted; `ts_local` is primary, `ts_utc` kept | D-003 SL-01, A-05 |
| Units | Steps files tagged `steps_per_hour` are converted to steps per minute (÷ 60); those participants' heart rate is flagged and left out of heart-rate cohort aggregates | D-010 PF-02, PF-04 |
| Sleep | Reported onset / wake-up kept; `sleep_end` past the last sleep stage is corrected; efficiency recomputed from the stages (reported value kept alongside) | D-003 SL-09, D-010 PF-05 – PF-07 |
| Dimensions | Never quarantined: an invalid field becomes NULL + flag, so no participant's events are orphaned | D-002 rule 3 |
| Coverage | No imputation; a day below 80 % minute coverage is kept and flagged, and excluded from cohort aggregates; `resting_hr` uses the coverage of its sleep window | D-003 M-03, T-09, D-026 AU-06 |
| Marts | Silver is canonical; gold has a dense daily mart (clinical), a participant dimension, immutable weekly snapshots (biostatistics) and the chronotype comparison; weekly and comparison aggregate the daily mart as published, so both teams see the same numbers | D-005, D-011, D-026 AU-07, AU-08 |
| Weeks | Study weeks of 7 days from 2026-01-08 (4 full weeks), frozen once ended + 3 days; a later change publishes a new version | A-11, A-08a, D-021 |
| Execution | Daily run rewrites D and the 3 days before it; `--full-refresh`; range backfill in one atomic run; cleaning always reads all of bronze | A-17, A-18, D-014, D-023 |
| Thresholds | Chosen after profiling from the observed distributions, all in `config.py` | D-010 T-01 – T-14 |
| Concurrency | One writer at a time (lake lock, stale after 6 h); publish only over the manifest the run read | D-026 AU-01 |

Assumptions: `participant_id` is already pseudonymized; the 28-day study window and UTC−05:00 come from
the data dictionary.

## Data quality

92 checks in [`Checks.md`](analysis/1_data_quality/Checks.md), mirrored by the catalog in
`src/pipeline/dq/catalog.py` (a test keeps both in sync): 91 run on every run, OUT-05 (idempotency)
is a CI test. Each has a severity and, where it applies, a cleaning action; every cleaning rule has a
unit test, a fixture reproducing the defect (`tests/fixtures/rules/`) and a count in the report.

| Severity | Effect | Checks |
|---|---|---|
| ERROR | The run fails and publishes nothing; the report is still written | 9 (files / contract, output invariants) |
| QUARANTINE | The row leaves silver and goes to `dq_quarantine` with its bronze record and reason | 21 |
| WARNING | The row stays, its check ID is added to `dq_flags`; gold rows carry `flagged_value_count` | 48 (13 of them report-only: counted, no row flag) |
| — | Pure cleaning (duplicates, minute flooring, recomputed durations), counted | 13 |

A source file whose quarantine rate exceeds 5 % escalates to ERROR (XS-05: a format change, not dirty
data); stuck-sensor quarantines do not count, so one failing device cannot stop the run for every
participant (D-026 AU-03). The output invariants (primary keys, non-null keys, every `participant_id` in the participant
dimension, and per source: bronze rows = silver + quarantined + removed by cleaning) are ERROR.

**Where:** `data/lake/dq/reports/run_id=<id>/report.md` and `report.json` (every check, including the
ones with 0 violations), plus the cumulative `dq_results` and `dq_quarantine` tables.

**Last full run on the study data:** 91 of 91 checks run, 24 with violations, 135,442 values changed
by cleaning, 382 rows quarantined, 11,580 rows removed as duplicates, 0 output-invariant violations.

| What the data had | Handled by | Rows |
|---|---|---|
| Steps files of 3 participants in steps per hour | STP-11: ÷ 60, flagged; their HR flagged (XS-06) | 120,960 |
| Duplicate minutes (a repeated first-day block and conflicting copies) | STP-06 / HR-07: last occurrence wins | 5,762 per source |
| Records with seconds ≠ 00 | STP-04 / HR-05: dropped if a whole-minute twin exists, else floored | 28 per source |
| Heart-rate timestamps in UTC (`Z`) | HR-03: converted to study-local time | 2,880 |
| Stuck heart-rate sensor (≥ 30 identical minutes) | HR-11: whole run quarantined | 360 |
| Impossible values (negative steps, sentinels, HR out of range) | STP-07 / STP-08 / HR-08: quarantined | 8 |
| Surveys of a participant not enrolled (`P999`) | SUR-01: quarantined | 14 |
| Firmware missing from `device_metadata` | DEV-09: filled from the device label | 15 |
| Stage durations / `sleep_end` inconsistent with the stages | SLP-17 / SLP-18: recomputed, flagged | 4 / 3 |
| Reported sleep efficiency far from the recomputed one | SLP-19: report metric (median gap 12.2 points) | 1,398 sessions |
| Participant-days below 80 % minute coverage | STP-10 / HR-12: flagged, excluded from cohort aggregates | 7 per source |
| Step bursts above 30 per minute (the dictionary allows them) | STP-09: counted in the report, not flagged on the row (AU-04) | 20,579 |

## Analytical query output

[`sql/gold/chronotype_comparison.sql`](sql/gold/chronotype_comparison.sql), run with `make query`
(or `make docker-query`) against the published gold tables (one DuckDB view per table, built from the
manifest). The query computes the comparison itself from the analytical layer: the clinical daily
mart `gold_daily_participant` and the participant dimension `gold_participant`; a test checks that
it matches the materialized `gold_chronotype_comparison` (D-026 AU-09). Cohorts: chronotype A
(morning type, 28 participants) and B (evening type, 22). Each metric is averaged per participant
first, then per cohort; a day counts for a metric only when that metric's source is covered (steps:
the day; `resting_hr`: its sleep window), and `resting_hr` leaves out the 3 participants whose steps
were in steps per hour (PF-04: about 5 % of their sleep-window minutes fall in their elevated daytime
heart rate, a ≈ 2.4 bpm bias, AUD-05).

| metric | n_a | mean_a | median_a | sd_a | n_b | mean_b | median_b | sd_b | diff_mean_b_minus_a | diff_median_b_minus_a | excluded |
|---|---|---|---|---|---|---|---|---|---|---|---|
| steps_total | 28 | 8887.39 | 9142.43 | 2564.23 | 22 | 9031.89 | 9191.93 | 2895.74 | 144.5 | 49.51 | 0 |
| active_minutes | 28 | 50.16 | 46.18 | 38.29 | 22 | 55.68 | 44.9 | 42.0 | 5.51 | -1.28 | 0 |
| activity_midpoint_min | 28 | 840.45 | 840.48 | 1.08 | 22 | 840.15 | 840.14 | 0.86 | -0.3 | -0.34 | 0 |
| resting_hr | 25 | 65.75 | 68.42 | 5.37 | 22 | 65.97 | 66.11 | 5.12 | 0.22 | -2.31 | 3 |
| total_sleep_min | 28 | 413.95 | 410.39 | 13.13 | 22 | 407.38 | 406.96 | 12.87 | -6.57 | -3.43 | 0 |
| sleep_efficiency_pct | 28 | 87.1 | 87.02 | 0.6 | 22 | 87.12 | 87.2 | 0.55 | 0.02 | 0.18 | 0 |
| deep_sleep_pct | 28 | 17.82 | 17.71 | 0.9 | 22 | 18.33 | 18.85 | 1.61 | 0.5 | 1.14 | 0 |
| sleep_midpoint_min | 28 | 154.23 | 153.14 | 11.59 | 22 | 150.54 | 150.8 | 11.46 | -3.69 | -2.34 | 0 |
| readiness_score | 28 | 4.87 | 4.89 | 0.31 | 22 | 4.94 | 4.95 | 0.26 | 0.07 | 0.05 | 0 |
| fatigue_score | 28 | 2.67 | 2.68 | 0.14 | 22 | 2.66 | 2.64 | 0.13 | -0.01 | -0.04 | 0 |

`sleep_midpoint_min` is minutes after midnight of the wake-up day (154 ≈ 02:34);
`activity_midpoint_min` is the steps-weighted mean minute of the day (840 = 14:00).

**Reading.** The two cohorts look alike on every metric: the largest differences are small next to
the spread within each cohort — B sleeps about 7 minutes less (half a standard deviation), has a
0.5-point higher deep-sleep share and takes about 145 more steps a day (0.05 SD). The metrics a
chronotype should move most are the timing ones: the sleep midpoint is 4 minutes *earlier* for the
evening type, and the activity midpoint differs by 0.3 minutes, so this data does not show the
documented morning / evening difference in sleep or in activity. The raw files confirm it without
the pipeline: mean sleep onset is 53.3 vs 53.6 minutes before midnight, and the hourly step profiles
of A and B overlap (`make audit`). The comparison is descriptive by design (D-005 A-12: no test, no
confidence intervals), with 22–28 participants per cohort; it supports "no visible difference", not
"no difference".

## Security

Health data, even pseudonymized, is treated as sensitive (D-008 A-32).

- **In this repository:** no data is committed (`data/` is git-ignored; tests use synthetic fixtures);
  the source bucket is public, so no credentials exist in the code or the image; the container runs as
  a non-root user and its build context is an allowlist (`.dockerignore`), so data and `.git` never
  enter an image. Logs carry run IDs, check IDs, counts, file paths and pseudonymized participant IDs,
  not measurement values.
- **In the cloud (design, not deployed):** S3 encryption at rest with SSE-KMS;
  least-privilege IAM per layer (the pipeline task writes raw → gold, nobody else writes; the clinical
  team reads `gold_daily_participant`, biostatistics `gold_weekly_participant`, and both read
  `gold_participant` and `gold_chronotype_comparison`, through Athena); `dq_quarantine` and the work databases hold raw records, so they get the raw layer's access
  (pipeline and data engineers only); the manifest history records what was published when.
- **Identifiers:** `participant_id` is already pseudonymized in the source; the pipeline adds no direct
  identifiers. Column masking was considered and not implemented (A-32).

## AI usage disclosure

This project was built with **Claude Code** (Anthropic; model Claude Opus 5.5) as a coding assistant.

- **What the AI did:** ran the profiling plan (wrote the profiling scripts and
  `analysis/0_profiling/findings.md`); turned each open question into options with their trade-offs;
  wrote the pipeline code, SQL, tests, fixtures, Docker / CI files and documentation, including this
  README.
- **What the author did:** set the working rules (`CLAUDE.md`) and the profiling plan, and took every
  design decision — through decision forms and multiple-choice questions, each recorded in
  `DECISIONS.md` with the rejected alternatives (`analysis/*/Decision_Record_*.md`). Details the AI
  chose while implementing are listed separately in each entry as "proposed during implementation; not
  asked separately". The author approved each stage before it was committed.
- **Audit (phase 5):** after delivery, the AI audited the repository as a project seen for the first
  time (`analysis/3_audit/findings.md`): it re-ran the pipeline on the study data and in the
  container, reproduced each operational finding on the fixture dataset, and proposed options; the
  author decided each one through multiple-choice questions (D-026), then the AI implemented them.
- **How the output was verified:** 153 automated tests (a fixture per cleaning rule, end-to-end runs,
  idempotency, the audit's regressions); every stage was run on the real data and its counts compared
  with the profiling findings; the containerized run reproduces the host run's DQ report exactly.
