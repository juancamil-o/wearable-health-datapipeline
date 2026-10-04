# `src/pipeline/` — the pipeline (placeholders)

Run order (DECISIONS.md D-009). Stages 1–5 are implemented (`run.py` orchestrates them); output invariants and stage 6 are pending.

| # | Package | Does | Decisions |
|---|---|---|---|
| 1 | `ingest/` | **Done.** Immutable raw copy of every source object, MD5 skip, `raw_ingestion_log`; `fetch-data` | D-006 A-15, A-16, D-012 |
| 2 | `bronze/` | **Done.** Records as text + `extra_fields` + lineage; one partition per raw copy, reused while current; read via `bronze_relation()` | D-006 A-16, D-011, D-013 |
| 3 | `dq/` | **Done.** Input checks, cleaning rules, quarantine, DQ report (files, dimensions, survey, sleep, minute data) | D-002, D-003, D-010, D-014 – D-019 |
| 4 | `silver/` | **Done.** D-011 tables, dense minute grid, coverage and cross-source checks; partitions staged in `lake/catalog.py` | D-004, D-011, D-020 |
| 5 | `gold/` | **Done.** Daily (clinical), weekly snapshots (biostatistics), chronotype comparison | D-005, D-011, D-021 |
| — | `dq/` | Output invariants (PK, not null, FK, reconciliation): ERROR blocks publish | D-003 P-01 |
| 6 | `publish/` | Atomic manifest swap; rollback = previous manifest | D-006 A-20 |

`cli.py` orchestrates the stages (D-006 A-17, A-18); `runtime.py` holds the run identity and
JSON logging (D-007 A-29). `config.py` holds every constant
and threshold (CLAUDE.md). SQL per layer lives in `/sql`.
