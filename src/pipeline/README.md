# `src/pipeline/` — the pipeline (placeholders)

Run order (DECISIONS.md D-009). Stage 1 is implemented; the others are placeholders.

| # | Package | Does | Decisions |
|---|---|---|---|
| 1 | `ingest/` | **Done.** Immutable raw copy of every source object, MD5 skip, `raw_ingestion_log`; `fetch-data` | D-006 A-15, A-16, D-012 |
| 2 | `bronze/` | Records as text + lineage (`source_file`, `source_position`, `run_id`) | D-006 A-16 |
| 3 | `dq/` | Input checks, cleaning rules, quarantine, DQ report | D-002, D-003, D-007 A-24 |
| 4 | `silver/` | Typed relational model, dense minute grid, `ts_local` / `ts_utc` | D-004 |
| 5 | `gold/` | Daily (clinical), weekly snapshot (biostatistics), chronotype cohorts | D-005 |
| — | `dq/` | Output invariants (PK, not null, FK, reconciliation): ERROR blocks publish | D-003 P-01 |
| 6 | `publish/` | Atomic manifest swap; rollback = previous manifest | D-006 A-20 |

`cli.py` orchestrates the stages (D-006 A-17, A-18); `runtime.py` holds the run identity and
JSON logging (D-007 A-29). `config.py` holds every constant
and threshold (CLAUDE.md). SQL per layer lives in `/sql`.
