# Wearable Health Data Pipeline

Turns the raw study exports (50 participants, 28 days: steps, heart rate, sleep, surveys)
into analysis-ready tables for clinical analytics (daily) and biostatistics (weekly).
Design decisions are recorded in [`DECISIONS.md`](DECISIONS.md) and are binding.

## Phases

| # | Phase | Where | Status |
|---|---|---|---|
| 0 | Profiling | [`analysis/0_profiling/`](analysis/0_profiling/findings.md) | Done: 61 findings, 17 open decisions |
| 1 | Data quality design | [`analysis/1_data_quality/`](analysis/1_data_quality/Checks.md) | Accepted (D-002, D-003); thresholds and profiling follow-ups pending |
| 2 | Architecture | [`analysis/2_architecture/`](analysis/2_architecture/Open_Decisions.md) | Accepted (D-004 – D-008) |
| 3 | Implementation | [`src/pipeline/`](src/pipeline/README.md), `sql/`, `tests/` | Placeholders |
| 4 | Delivery | this README, `Dockerfile` | Placeholders (sections below) |

## Repository map

```
├── README.md  DECISIONS.md  CLAUDE.md
├── Makefile  pyproject.toml  uv.lock  Dockerfile
├── data/               raw/ (not versioned) + raw_manifest.json (versioned)
├── docs/               brief and data dictionary (not versioned)
│
├── analysis/           NOT part of the pipeline: study work, in phase order
│   ├── 0_profiling/    plan, findings, scripts, output
│   ├── 1_data_quality/ check catalog + decision form
│   └── 2_architecture/ decision form
│
├── src/pipeline/       THE PIPELINE, run order 1-6 (D-009)
│   ├── ingest/  bronze/  dq/  silver/  gold/  publish/
│   ├── cli.py   config.py
├── sql/                bronze/ silver/ gold/
└── tests/              unit/ integration/ fixtures/
```

## How to run

```bash
make setup      # .venv from uv.lock (Python 3.12, uv)
make profile    # re-run the profiling (analysis only; ~2 min)
make manifest   # re-pin data/raw/ against S3 (only when the snapshot should change)
```

Pipeline targets (`make fetch-data`, `make run`, `make test`, `make lint`) exist as placeholders
and fail with "not implemented yet".

## Architecture diagram

_Placeholder (D-008 A-31: Mermaid, layers, data flow, where DQ runs, local ↔ cloud mapping)._

## Key decisions and assumptions

_Placeholder: summary of [`DECISIONS.md`](DECISIONS.md)._

## Data quality

_Placeholder: what is checked, severities, where the DQ report is written (D-002, D-003, D-006 A-21)._

## Analytical query output

_Placeholder: query against gold with at least three metrics, including the chronotype cohort comparison (D-005)._

## Security

_Placeholder (D-008 A-32)._

## AI usage disclosure

_Placeholder._
