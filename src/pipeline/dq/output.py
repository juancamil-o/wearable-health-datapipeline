"""
Output invariants, evaluated after gold and before publishing; any violation is an ERROR, so the
run fails and nothing is published (DECISIONS.md D-002, D-003 P-01, D-011).

  OUT-01  primary key unique in every silver and gold table (current state: published
          partitions overlaid with the ones this run staged)
  OUT-02  key columns not null
  OUT-03  every fact participant_id exists in the participant dimension
  OUT-04  reconciliation per source: bronze rows = silver rows + quarantined rows + rows
          removed by cleaning (counted over the full cleaned tables of the run, D-014 DQ-02)
OUT-05 (idempotency) is a CI test, not a runtime check.
"""

from pipeline.config import BRONZE_CONTRACT
from pipeline.dq.context import DQContext
from pipeline.lake.catalog import Catalog

PRIMARY_KEYS = {  # D-011
    "silver_participants": ["participant_id"],
    "silver_devices": ["device_id"],
    "silver_wellness_survey": ["participant_id", "date"],
    "silver_sleep_session": ["participant_id", "date"],
    "silver_sleep_stage": ["participant_id", "date", "stage_seq"],
    "silver_steps": ["participant_id", "ts_local"],
    "silver_heart_rate": ["participant_id", "ts_local"],
    "silver_minute": ["participant_id", "ts_local"],
    "gold_daily_participant": ["participant_id", "date"],
    "gold_participant": ["participant_id"],  # D-026 AU-08
    "gold_weekly_participant": ["participant_id", "study_week", "snapshot_version"],
    "gold_chronotype_comparison": ["metric"],
}
DIMENSION = "silver_participants"
FACTS_WITH_PARTICIPANT = [
    t for t, k in PRIMARY_KEYS.items() if "participant_id" in k and t != DIMENSION
]
# OUT-04: source → (bronze table, cleaned work table holding the silver rows of that source)
RECONCILED = {
    "participants": ("bronze_participants", "c_participants"),
    "device_metadata": ("bronze_device_metadata", "c_devices"),
    "wellness_survey": ("bronze_wellness_survey", "c_wellness_survey"),
    "sleep": ("bronze_sleep", "c_sleep_session"),
    "steps": ("bronze_steps", "c_steps"),
    "heart_rate": ("bronze_heart_rate", "c_heart_rate"),
}


def output_invariants(ctx: DQContext, catalog: Catalog) -> None:
    con = ctx.con
    for table, key in PRIMARY_KEYS.items():
        if not catalog.current(table):
            continue
        rel = catalog.relation(table)
        k = ", ".join(key)
        rows, dupes, null_keys = con.execute(f"""
            SELECT (SELECT count(*) FROM {rel}),
                   (SELECT count(*) FROM (SELECT {k} FROM {rel} GROUP BY ALL
                                          HAVING count(*) > 1)),
                   (SELECT count(*) FROM {rel} WHERE {
            " OR ".join(f"{c} IS NULL" for c in key)
        })
        """).fetchone()
        for check_id, n in (("OUT-01", dupes), ("OUT-02", null_keys)):
            if n:
                ctx.log.error(
                    "output invariant violated",
                    fields={"check_id": check_id, "table": table, "rows": n},
                )
            ctx.record(check_id, table, rows_checked=rows, violations=n)

    dim = catalog.relation(DIMENSION)
    for table in FACTS_WITH_PARTICIPANT:
        if not catalog.current(table):
            continue
        rel = catalog.relation(table)
        rows, orphans = con.execute(f"""
            SELECT count(*), count(*) FILTER (WHERE participant_id NOT IN
                (SELECT participant_id FROM {dim} WHERE participant_id IS NOT NULL))
            FROM {rel}""").fetchone()
        if orphans:
            ctx.log.error(
                "output invariant violated",
                fields={"check_id": "OUT-03", "table": table, "rows": orphans},
            )
        ctx.record("OUT-03", table, rows_checked=rows, violations=orphans)

    for source, (bronze, cleaned) in RECONCILED.items():
        assert bronze in BRONZE_CONTRACT
        raw = con.execute(f"SELECT count(*) FROM {bronze}").fetchone()[0]
        kept = con.execute(f"SELECT count(*) FROM {cleaned}").fetchone()[0]
        quarantined = con.execute(
            "SELECT count(*) FROM dq_quarantine WHERE source = ?", [source]
        ).fetchone()[0]
        removed = ctx.removed.get(source, 0)
        gap = raw - kept - quarantined - removed
        if gap:
            ctx.log.error(
                "reconciliation gap",
                fields={
                    "check_id": "OUT-04",
                    "source": source,
                    "bronze": raw,
                    "silver": kept,
                    "quarantined": quarantined,
                    "removed": removed,
                    "gap": gap,
                },
            )
        ctx.record(
            "OUT-04", source, rows_checked=raw, violations=abs(gap), metric_value=gap
        )
