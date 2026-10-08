"""
Pipeline run: stages in the order of DECISIONS.md D-009 R-03, one `run_id`, one DQ report.

  1 ingest → 2 bronze → 3 dq input checks → 4 silver → 5 gold → output invariants
  (OUT-01..04) → 6 publish (atomic manifest, then retention)

The run window comes from `--run-date D` (D and the LOOKBACK_DAYS before it), `--full-refresh`
(every study day) or `--start S --end E` (a range backfill: exactly S..E, one run and one publish,
D-023) (D-006 A-17, A-18; D-014 DQ-02). If stage 3 has an ERROR
violation, the run stops there: the report is written and nothing is published (D-002).
`--until gold` builds and checks everything but does not publish (the staged partitions stay
unreferenced and fall to retention). The caller holds the lake lock (`lake/lock.py`); if the
manifest changed anyway since the run read it, the run fails without publishing (D-026 AU-01).
"""

from datetime import UTC, date, datetime
from pathlib import Path

from pipeline.bronze.load import run_bronze
from pipeline.dq.context import DQContext, work_db_path
from pipeline.dq.output import output_invariants
from pipeline.dq.stage import input_checks
from pipeline.gold.build import build_gold
from pipeline.ingest.raw import ingest
from pipeline.lake.catalog import Catalog
from pipeline.publish.manifest import PublishConflict, apply_retention, publish
from pipeline.runtime import Run
from pipeline.silver.build import build_silver, run_window

STAGES = ("ingest", "bronze", "dq", "silver", "gold", "publish")


def run_pipeline(
    source,
    lake: Path,
    run: Run,
    log,
    *,
    run_date: date | None,
    full_refresh: bool,
    backfill: tuple[date, date] | None = None,
    until: str = STAGES[-1],
) -> Path | None:
    if until not in STAGES:
        raise ValueError(f"--until must be one of {STAGES}")
    dates = run_window(run_date, full_refresh, backfill)
    log.info(
        "run started",
        fields={
            "until": until,
            "full_refresh": full_refresh,
            "run_date": str(run_date) if run_date else None,
            "backfill": [str(d) for d in backfill] if backfill else None,
            "partitions": len(dates),
        },
    )
    ingest(source, lake, run, log)
    if until == "ingest":
        return None
    run_bronze(lake, run, log)
    if until == "bronze":
        return None
    ctx = DQContext(lake, run, log)
    catalog = None
    try:
        input_checks(ctx)
        if STAGES.index(until) >= STAGES.index("silver") and not ctx.errors():
            catalog = Catalog(lake)
            build_silver(ctx, catalog, dates)
            if STAGES.index(until) >= STAGES.index("gold"):
                # GD-03: the clock for freezing weekly snapshots; a full refresh and a
                # backfill (D-023 BF-03) use the current UTC date.
                clock = run_date or datetime.now(UTC).date()
                build_gold(ctx, catalog, dates, clock)
            output_invariants(ctx, catalog)
        if until == "publish" and catalog is not None and catalog.manifest_changed():
            raise PublishConflict(
                f"the manifest changed since this run read it (was {catalog.base_run_id})"
            )
    except Exception as e:
        # Unexpected failure after stage 3 started: the report is still written (D-002).
        ctx.finalize(failure=f"{type(e).__name__}: {e}")
        ctx.con.close()
        raise
    try:
        report = ctx.finalize()  # raises DQError on any ERROR violation (D-002)
    finally:
        ctx.con.close()
    if until == "publish" and catalog is not None:
        publish(catalog, run, log)
        work_db_path(lake, run).unlink()  # DQ-01: removed after a successful publish
        apply_retention(lake, datetime.now(UTC), log)
    return report
