"""
Stage 3 - data quality. Framework implemented (part 3a); cleaning steps added in parts 3b-3f.

Purpose:  Input checks, cleaning rules and quarantine on bronze-derived rows; output invariants
          after gold. Every check is counted in the DQ report (D-002).
Inputs:   Current bronze tables (`bronze_relation()`).
Outputs:  Work database `data/lake/_work/run_id=<id>.duckdb` (cleaned rows for stage 4);
          `data/lake/dq/{dq_results,dq_quarantine}/run_id=<id>.parquet`; report
          `data/lake/dq/reports/run_id=<id>/report.{json,md}`.
Modules:  catalog.py (checks of Checks.md), context.py (bookkeeping), report.py, stage.py.
Decisions: D-002, D-003, D-004 A-07, D-006 A-21, D-010, D-011, D-014.
"""
