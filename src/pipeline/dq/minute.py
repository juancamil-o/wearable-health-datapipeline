"""
Part 3f — minute data: steps and heart rate (DECISIONS.md D-003 M-01, M-02, M-04, G-03;
D-010 PF-02, PF-08, PF-09, T-06..T-08).

Order (D-010 "Minute-data cleaning order"), per source:
  STP-01 / HR-01  record participant_id = folder                       QUARANTINE
  STP-02 / HR-02  timestamp parseable                                  QUARANTINE
  STP-03 / HR-03  Z / offset converted to study-local time             counted
  STP-12 / HR-13  repeated day block (after conversion, file order)    WARNING (report)
  STP-05 / HR-06  timestamp within the study window                    QUARANTINE
  STP-04 / HR-05  seconds ≠ 00: dropped when a whole-minute twin exists, else floored (PF-09)
  STP-06 / HR-07  (participant_id, minute) unique: G-03                duplicates removed
  HR-04           collisions created by the Z conversion (M-02 → G-03), counted
  STP-11          files tagged steps_per_hour converted ÷ 60, half up  WARNING (PF-02)
  STP-07 / STP-08 steps integer, ≥ hard min, ≤ hard max                QUARANTINE
  HR-08           heart rate integer within the hard range             QUARANTINE
  STP-09          above the soft maximum (bursts allowed)              report only (D-026 AU-04)
  HR-09           outside the soft range                               WARNING
  HR-10           above the participant's max_heart_rate               WARNING
  HR-11           stuck sensor: identical value over ≥ N consecutive minutes → whole run
                  QUARANTINE
Coverage (STP-10, HR-12) needs the minute grid and runs in stage 4. FS-06 is not recorded
separately: STP-07 and HR-08 include the integer cast. Outputs: `c_steps`, `c_heart_rate`.
"""

from pipeline.config import (
    HR_HARD_MAX,
    HR_HARD_MIN,
    HR_SOFT_MAX,
    HR_SOFT_MIN,
    STEPS_HARD_MAX,
    STEPS_HARD_MIN,
    STEPS_PER_HOUR_FACTOR,
    STEPS_PER_HOUR_UNIT,
    STEPS_SOFT_MAX,
    STUCK_SENSOR_MIN_RUN_MINUTES,
    STUDY_END,
    STUDY_START,
)
from pipeline.dq.context import DQContext
from pipeline.dq.survey import half_up
from pipeline.dq.timestamps import install_macros

INTEGER_RE = r"^-?\d+$"
NUMBER_RE = r"^-?\d+(\.\d+)?$"


def _n(ctx: DQContext, sql: str) -> int:
    return ctx.con.execute(sql).fetchone()[0]


def _common(ctx: DQContext, source: str, value: str, ids: dict) -> str:
    """Steps shared by both sources; returns the cleaned work table name."""
    con, t, bronze = ctx.con, f"c_{source}", f"bronze_{source}"
    con.execute(f"CREATE OR REPLACE TABLE {t} AS SELECT * FROM w_{source}")
    n = _n(ctx, f"SELECT count(*) FROM {t}")

    # Record participant_id = folder.
    folder = "regexp_extract(source_file, 'wearable_events/([^/]+)/', 1)"
    q = ctx.quarantine(
        ids["folder"],
        source,
        t,
        f"participant_id IS DISTINCT FROM {folder}",
        bronze,
        "participant_id differs from folder",
    )
    ctx.record(ids["folder"], source, rows_checked=n, violations=q, rows_quarantined=q)

    # Timestamp parseable.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    q = ctx.quarantine(
        ids["parse"],
        source,
        t,
        "dq_ts_local(timestamp) IS NULL",
        bronze,
        "unparseable timestamp",
    )
    ctx.record(
        ids["parse"], source, rows_checked=left, violations=q, rows_quarantined=q
    )

    # Z / offset → study-local time.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    converted = ctx.flag(t, "dq_ts_kind(timestamp) <> 'naive'", ids["zone"])
    ctx.rebuild(
        t,
        f"""* EXCLUDE (timestamp), dq_ts_local(timestamp) AS ts_local,
                       dq_ts_kind(timestamp) <> 'naive' AS from_utc, {value} AS v""",
    )
    ctx.record(
        ids["zone"],
        source,
        rows_checked=left,
        violations=converted,
        rows_changed=converted,
    )

    # Repeated day block (PF-08): a day whose records form more than one contiguous block.
    blocks = con.execute(f"""
        WITH x AS (
            SELECT participant_id, ts_local::DATE AS d,
                   CASE WHEN ts_local::DATE IS DISTINCT FROM lag(ts_local::DATE) OVER (
                            PARTITION BY source_file ORDER BY source_position)
                        THEN 1 ELSE 0 END AS new_block
            FROM {t})
        SELECT participant_id, d FROM x GROUP BY 1, 2 HAVING sum(new_block) > 1
        ORDER BY 1, 2""").fetchall()
    days = _n(ctx, f"SELECT count(DISTINCT (participant_id, ts_local::DATE)) FROM {t}")
    for pid, d in blocks:
        ctx.log.warning(
            "repeated day block",
            fields={"check_id": ids["block"], "participant_id": pid, "day": str(d)},
        )
    ctx.record(ids["block"], source, rows_checked=days, violations=len(blocks))

    # Inside the study window.
    q = ctx.quarantine(
        ids["window"],
        source,
        t,
        f"ts_local < TIMESTAMP '{STUDY_START} 00:00:00' OR "
        f"ts_local >= DATE '{STUDY_END}' + INTERVAL 1 DAY",
        bronze,
        "timestamp outside the study window",
    )
    ctx.record(
        ids["window"], source, rows_checked=left, violations=q, rows_quarantined=q
    )

    # Seconds ≠ 00 (PF-09): drop when a whole-minute twin exists, otherwise floor.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    off = "date_trunc('minute', ts_local) <> ts_local"
    twin = (
        f"{off} AND (participant_id, date_trunc('minute', ts_local)) IN "
        f"(SELECT participant_id, ts_local FROM {t} "
        f"WHERE date_trunc('minute', ts_local) = ts_local)"
    )
    off_n = _n(ctx, f"SELECT count(*) FROM {t} WHERE {off}")
    dropped = _n(ctx, f"SELECT count(*) FROM {t} WHERE {twin}")
    con.execute(f"DELETE FROM {t} WHERE {twin}")
    ctx.note_removed(source, dropped)
    floored = ctx.flag(t, off, ids["seconds"])
    con.execute(f"UPDATE {t} SET ts_local = date_trunc('minute', ts_local) WHERE {off}")
    ctx.record(
        ids["seconds"],
        source,
        rows_checked=left,
        violations=off_n,
        rows_changed=dropped + floored,
    )

    # One record per participant and minute (G-03). Z collisions counted under HR-04.
    if "collision" in ids:
        collisions = _n(
            ctx,
            f"""SELECT count(*) FROM (
            SELECT participant_id, ts_local FROM {t} GROUP BY 1, 2
            HAVING count(*) > 1 AND bool_or(from_utc) AND NOT bool_and(from_utc))""",
        )
        ctx.record(
            ids["collision"], source, rows_checked=left - dropped, violations=collisions
        )
    groups, _, removed = ctx.dedupe_last(
        t, ["participant_id", "ts_local"], ["participant_id", "ts_local", "v"], source
    )
    ctx.record(
        ids["dedupe"],
        source,
        rows_checked=left - dropped,
        violations=groups,
        rows_changed=removed,
    )
    return t


def steps_checks(ctx: DQContext) -> None:
    src = "steps"
    t = _common(
        ctx,
        src,
        "steps",
        {
            "folder": "STP-01",
            "parse": "STP-02",
            "zone": "STP-03",
            "block": "STP-12",
            "window": "STP-05",
            "seconds": "STP-04",
            "dedupe": "STP-06",
        },
    )
    con = ctx.con

    # STP-11 — files tagged steps_per_hour: every record converted ÷ 60, half up (PF-02).
    tagged = (
        f"source_file IN (SELECT source_file FROM {t} "
        f"WHERE json_extract_string(extra_fields, '$._unit') = '{STEPS_PER_HOUR_UNIT}')"
    )
    n = _n(ctx, f"SELECT count(*) FROM {t}")
    converted = ctx.flag(t, tagged, "STP-11")
    con.execute(f"""UPDATE {t} SET v = CASE WHEN regexp_full_match(v, '{NUMBER_RE}')
                        THEN {half_up(f"v::DECIMAL(38, 10) / {STEPS_PER_HOUR_FACTOR}")}
                             ::BIGINT::VARCHAR END
                    WHERE {tagged}""")
    ctx.record(
        "STP-11", src, rows_checked=n, violations=converted, rows_changed=converted
    )

    # STP-07 — integer and ≥ hard minimum; STP-08 — ≤ hard maximum.
    bad = (
        f"v IS NULL OR NOT regexp_full_match(v, '{INTEGER_RE}') "
        f"OR v::BIGINT < {STEPS_HARD_MIN}"
    )
    q = ctx.quarantine(
        "STP-07", src, t, bad, "bronze_steps", f"not an integer ≥ {STEPS_HARD_MIN}"
    )
    ctx.record("STP-07", src, rows_checked=n, violations=q, rows_quarantined=q)
    left = n - q
    q = ctx.quarantine(
        "STP-08",
        src,
        t,
        f"v::BIGINT > {STEPS_HARD_MAX}",
        "bronze_steps",
        f"above {STEPS_HARD_MAX} steps per minute",
    )
    ctx.record("STP-08", src, rows_checked=left, violations=q, rows_quarantined=q)

    # STP-09 — above the soft maximum. The dictionary allows bursts above it, so the minutes
    # are counted in the report, not flagged on the row (D-026 AU-04).
    ctx.record(
        "STP-09",
        src,
        rows_checked=left - q,
        violations=_n(
            ctx, f"SELECT count(*) FROM {t} WHERE v::BIGINT > {STEPS_SOFT_MAX}"
        ),
    )
    ctx.rebuild(
        t,
        """participant_id, ts_local, v::INTEGER AS steps, extra_fields,
                      source_file, source_position, ingested_at, run_id, dq_flags""",
    )


def heart_rate_checks(ctx: DQContext) -> None:
    src = "heart_rate"
    t = _common(
        ctx,
        src,
        "heart_rate_bpm",
        {
            "folder": "HR-01",
            "parse": "HR-02",
            "zone": "HR-03",
            "block": "HR-13",
            "window": "HR-06",
            "seconds": "HR-05",
            "dedupe": "HR-07",
            "collision": "HR-04",
        },
    )
    con = ctx.con

    # HR-08 — integer within the hard range.
    n = _n(ctx, f"SELECT count(*) FROM {t}")
    bad = (
        f"v IS NULL OR NOT regexp_full_match(v, '{INTEGER_RE}') "
        f"OR v::BIGINT NOT BETWEEN {HR_HARD_MIN} AND {HR_HARD_MAX}"
    )
    q = ctx.quarantine(
        "HR-08",
        src,
        t,
        bad,
        "bronze_heart_rate",
        f"not an integer in [{HR_HARD_MIN}, {HR_HARD_MAX}]",
    )
    ctx.record("HR-08", src, rows_checked=n, violations=q, rows_quarantined=q)
    ctx.rebuild(t, "* REPLACE (v::INTEGER AS v)")
    left = n - q

    # HR-09 — outside the soft range; HR-10 — above the participant's max_heart_rate.
    ctx.record(
        "HR-09",
        src,
        rows_checked=left,
        violations=ctx.flag(
            t, f"v NOT BETWEEN {HR_SOFT_MIN} AND {HR_SOFT_MAX}", "HR-09"
        ),
    )
    ctx.record(
        "HR-10",
        src,
        rows_checked=left,
        violations=ctx.flag(
            t,
            "v > (SELECT max_heart_rate FROM c_participants p "
            f"WHERE p.participant_id = {t}.participant_id)",
            "HR-10",
        ),
    )

    # HR-11 — stuck sensor: the same value over ≥ N consecutive minutes; the whole run,
    # first value included, is quarantined (M-04). A missing minute ends a run.
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE stuck AS
        WITH o AS (
            SELECT source_file, source_position, participant_id, ts_local, v,
                   CASE WHEN v = lag(v) OVER w
                         AND ts_local = lag(ts_local) OVER w + INTERVAL 1 MINUTE
                        THEN 0 ELSE 1 END AS new_run
            FROM {t} WINDOW w AS (PARTITION BY participant_id ORDER BY ts_local)),
        r AS (SELECT *, sum(new_run) OVER (PARTITION BY participant_id ORDER BY ts_local)
                        AS run_id FROM o)
        SELECT source_file, source_position FROM r
        WHERE (participant_id, run_id) IN (
            SELECT participant_id, run_id FROM r GROUP BY 1, 2
            HAVING count(*) >= {STUCK_SENSOR_MIN_RUN_MINUTES})""")
    runs = _n(
        ctx,
        f"""SELECT count(DISTINCT (participant_id, ts_local::DATE)) FROM {t}
                       WHERE (source_file, source_position) IN (SELECT * FROM stuck)""",
    )
    q = ctx.quarantine(
        "HR-11",
        src,
        t,
        "(source_file, source_position) IN (SELECT * FROM stuck)",
        "bronze_heart_rate",
        f"stuck sensor: ≥ {STUCK_SENSOR_MIN_RUN_MINUTES} identical minutes",
    )
    ctx.record(
        "HR-11",
        src,
        rows_checked=left,
        violations=q,
        rows_quarantined=q,
        metric_value=runs,
    )
    ctx.rebuild(
        t,
        """participant_id, ts_local, v::SMALLINT AS heart_rate_bpm, from_utc,
                      source_file, source_position, ingested_at, run_id, dq_flags""",
    )


def minute_checks(ctx: DQContext) -> None:
    install_macros(ctx.con)
    steps_checks(ctx)
    heart_rate_checks(ctx)
