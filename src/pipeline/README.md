# `src/pipeline/` — the pipeline (placeholders)

Run order (DECISIONS.md D-009). Every stage is a placeholder until implemented.

| # | Package | Does | Decisions |
|---|---|---|---|
| 1 | `ingest/` | Immutable raw copy of the source files, checksum skip | D-006 A-15, A-16 |
| 2 | `bronze/` | Records as text + lineage (`source_file`, `source_position`, `run_id`) | D-006 A-16 |
| 3 | `dq/` | Input checks, cleaning rules, quarantine, DQ report | D-002, D-003, D-007 A-24 |
| 4 | `silver/` | Typed relational model, dense minute grid, `ts_local` / `ts_utc` | D-004 |
| 5 | `gold/` | Daily (clinical), weekly snapshot (biostatistics), chronotype cohorts | D-005 |
| — | `dq/` | Output invariants (PK, not null, FK, reconciliation): ERROR blocks publish | D-003 P-01 |
| 6 | `publish/` | Atomic manifest swap; rollback = previous manifest | D-006 A-20 |

`cli.py` orchestrates the stages (D-006 A-17, A-18). `config.py` holds every constant
and threshold (CLAUDE.md). SQL per layer lives in `/sql`.
