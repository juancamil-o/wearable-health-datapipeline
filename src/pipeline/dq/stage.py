"""
Stage 3 — data-quality input checks and cleaning (DECISIONS.md D-002, D-003, D-010, D-014).

1. Copy the current state of every bronze table into the run's work database
   (an empty table when a source has no bronze partition, so the file checks can report it).
2. Run the cleaning steps in `STEPS`, in order. Each step reads and rewrites work tables and
   records its checks through the `DQContext`.
3. XS-05: escalate any source file whose quarantine rate exceeds `QUARANTINE_RATE_MAX`.
4. Write dq_results, dq_quarantine and the report; fail if an ERROR check has violations.
All current bronze is processed on every run (D-014 DQ-02).
"""

from pathlib import Path

from pipeline.bronze.load import bronze_relation, current_partitions
from pipeline.config import BRONZE_CONTRACT, BRONZE_LINEAGE
from pipeline.dq.context import DQContext
from pipeline.dq.dimensions import dimension_checks
from pipeline.dq.files import file_checks
from pipeline.dq.minute import minute_checks
from pipeline.dq.sleep import sleep_checks
from pipeline.dq.survey import survey_checks
from pipeline.runtime import Run

# Cleaning steps, in execution order: callables taking the DQContext. Parts 3c-3f add theirs.
STEPS: list = [
    file_checks,
    dimension_checks,
    survey_checks,
    sleep_checks,
    minute_checks,
]


def load_bronze(ctx: DQContext) -> list[str]:
    tables = list(BRONZE_CONTRACT)
    for table in tables:
        if current_partitions(ctx.lake, table):
            ctx.con.execute(
                f"CREATE OR REPLACE TABLE {table} AS "
                f"SELECT * FROM {bronze_relation(ctx.lake, table)}"
            )
        else:
            _, _, columns = BRONZE_CONTRACT[table]
            cols = [f'"{c}" VARCHAR' for c in columns]
            cols += [f"{c} {t}" for c, t in BRONZE_LINEAGE.items()]
            ctx.con.execute(f"CREATE OR REPLACE TABLE {table} ({', '.join(cols)})")
    return tables


def input_checks(ctx: DQContext) -> None:
    """Stage 3 proper: load bronze, run every cleaning step, then XS-05."""
    tables = load_bronze(ctx)
    for step in STEPS:
        step(ctx)
    ctx.escalate_quarantine_rates(tables)


def run_dq(lake: Path, run: Run, log) -> Path:
    """Stage 3 on its own (`make dq`): input checks, then the report."""
    ctx = DQContext(lake, run, log)
    try:
        input_checks(ctx)
        return ctx.finalize()
    finally:
        ctx.con.close()
