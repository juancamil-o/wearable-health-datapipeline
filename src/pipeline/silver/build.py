"""
Stage 4 — silver: the cleaned relational model (DECISIONS.md D-004, D-011, D-003 SL-09,
D-010 PF-03 / PF-04, D-014 DQ-02).

1. Build every silver table in the run's work database from the stage-3 outputs (`c_*`), with
   the exact columns of D-011: dimensions, survey, sleep session (per-night metrics, SC-03) and
   stage, steps, heart rate, and the dense minute grid `silver_minute` (A-04) carrying the sleep
   stage and session of each minute (PF-03).
2. Run the checks that need this model: coverage (STP-10, HR-12), cross-source checks XS-01..04,
   and XS-06 (heart rate of `steps_per_hour` participants, PF-04). Flags land on silver rows.
3. Write Parquet: dimensions whole; facts one partition per `study_date`, only for the dates of
   the run window (`--run-date D` → D and the LOOKBACK_DAYS before it; `--full-refresh` → every
   study day). Each partition goes to an immutable path with this run's id and is staged in the
   catalog until stage 6 publishes it (A-20).
"""

from datetime import date, timedelta
from pathlib import Path

from pipeline.config import (
    LOOKBACK_DAYS,
    MIN_DAY_COVERAGE,
    MINUTES_PER_DAY,
    SILVER_LAYER,
    STEPS_DURING_SLEEP_MAX,
    STUDY_END,
    STUDY_START,
    STUDY_UTC_OFFSET_HOURS,
)
from pipeline.dq.context import DQContext
from pipeline.dq.survey import half_up
from pipeline.lake.catalog import Catalog

LINEAGE = "source_file, source_position, ? AS run_id"  # run_id = run writing the row
TO_UTC = f"- INTERVAL ({STUDY_UTC_OFFSET_HOURS}) HOUR"

# table → (SELECT over work tables, partition column or None). `?` is the run id.
SILVER_TABLES = {
    "silver_participants": (
        f"""SELECT participant_id, device_id, age, height_cm, gender, chronotype,
                   max_heart_rate, steps_unit_per_hour, {LINEAGE}, dq_flags
            FROM s_participants""",
        None,
    ),
    "silver_devices": (
        f"""SELECT device_id, participant_id, wear_site, calibration_date, firmware_version,
                   device_model, device_label, {LINEAGE}, dq_flags
            FROM c_devices""",
        None,
    ),
    "silver_wellness_survey": (
        f"""SELECT participant_id, date, fatigue_score, stress_score, readiness_score,
                   sleep_quality_score, {LINEAGE}, dq_flags
            FROM c_wellness_survey""",
        "date",
    ),
    "silver_sleep_session": (
        f"""SELECT participant_id, date, sleep_onset_local, sleep_onset_utc, sleep_end_local,
                   sleep_end_utc, stage_count, total_sleep_min, awake_min, deep_sleep_pct,
                   sleep_efficiency_pct, reported_efficiency_pct, restlessness,
                   sleep_midpoint_min, {LINEAGE}, dq_flags
            FROM s_sleep_session""",
        "date",
    ),
    "silver_sleep_stage": (
        f"""SELECT participant_id, date, stage_seq, stage, start_time AS start_local,
                   end_time AS end_local, duration_min, {LINEAGE}, dq_flags
            FROM c_sleep_stage""",
        "date",
    ),
    "silver_steps": (
        f"""SELECT participant_id, ts_local, ts_local {TO_UTC} AS ts_utc,
                   ts_local::DATE AS study_date, steps, {LINEAGE}, dq_flags
            FROM c_steps""",
        "study_date",
    ),
    "silver_heart_rate": (
        f"""SELECT participant_id, ts_local, ts_local {TO_UTC} AS ts_utc,
                   ts_local::DATE AS study_date, heart_rate_bpm, {LINEAGE}, dq_flags
            FROM c_heart_rate""",
        "study_date",
    ),
    "silver_minute": (
        """SELECT participant_id, ts_local, ts_utc, study_date, steps, heart_rate_bpm,
                  sleep_date, sleep_stage, in_sleep_session, steps_dq_flags, hr_dq_flags,
                  ? AS run_id
           FROM s_minute""",
        "study_date",
    ),
}


def study_days() -> list[date]:
    start, end = date.fromisoformat(STUDY_START), date.fromisoformat(STUDY_END)
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def run_window(
    run_date: date | None,
    full_refresh: bool,
    backfill: tuple[date, date] | None = None,
) -> list[date]:
    """Partitions a run rewrites (A-17, A-18, D-014 DQ-02, D-023 BF-02): every study day, the
    run date and the LOOKBACK_DAYS before it, or exactly the backfill range (no lookback)."""
    days = study_days()
    if full_refresh:
        return days
    if backfill is not None:
        start, end = backfill
        if start > end:
            raise ValueError(f"backfill start {start} is after end {end}")
        return [d for d in days if start <= d <= end]
    if run_date is None:
        raise ValueError("a run needs --run-date or --full-refresh")
    window = {run_date - timedelta(days=i) for i in range(LOOKBACK_DAYS + 1)}
    return [d for d in days if d in window]


def _n(ctx: DQContext, sql: str) -> int:
    return ctx.con.execute(sql).fetchone()[0]


def _prepare(ctx: DQContext) -> None:
    con = ctx.con
    # Participants: steps_unit_per_hour from the STP-11 conversion (PF-02, PF-04).
    con.execute("""
        CREATE OR REPLACE TABLE s_participants AS
        SELECT p.*, p.participant_id IN (
                   SELECT DISTINCT participant_id FROM c_steps
                   WHERE list_contains(dq_flags, 'STP-11')) AS steps_unit_per_hour
        FROM c_participants p""")

    # Sleep session with per-night metrics (SL-09, SC-03) and the UTC pair (SC-02).
    con.execute(f"""
        CREATE OR REPLACE TABLE s_sleep_session AS
        WITH g AS (
            SELECT source_file, source_position, count(*) AS stage_count,
                   sum(duration_min) FILTER (WHERE stage <> 'awake') AS total_sleep_min,
                   coalesce(sum(duration_min) FILTER (WHERE stage = 'awake'), 0) AS awake_min,
                   coalesce(sum(duration_min) FILTER (WHERE stage = 'deep'), 0) AS deep_min,
                   sum(duration_min) AS all_min
            FROM c_sleep_stage GROUP BY 1, 2)
        SELECT s.participant_id, s.date,
               s.sleep_onset AS sleep_onset_local, s.sleep_onset {
        TO_UTC
    } AS sleep_onset_utc,
               s.sleep_end AS sleep_end_local, s.sleep_end {TO_UTC} AS sleep_end_utc,
               g.stage_count::SMALLINT AS stage_count, g.total_sleep_min::INTEGER
                   AS total_sleep_min,
               g.awake_min::INTEGER AS awake_min,
               100.0 * g.deep_min / nullif(g.total_sleep_min, 0) AS deep_sleep_pct,
               100.0 * g.total_sleep_min / nullif(g.all_min, 0) AS sleep_efficiency_pct,
               s.efficiency_pct AS reported_efficiency_pct, s.restlessness,
               {
        half_up(
            "date_diff('second', s.date::TIMESTAMP, s.sleep_onset) / 60.0 "
            "+ date_diff('second', s.sleep_onset, s.sleep_end) / 120.0"
        )
    }::INTEGER AS sleep_midpoint_min,
               s.source_file, s.source_position, s.dq_flags
        FROM c_sleep_session s JOIN g USING (source_file, source_position)""")

    # Dense minute grid (A-04) with each minute's sleep stage / session (PF-03).
    con.execute(f"""
        CREATE OR REPLACE TABLE s_minute AS
        WITH grid AS (
            SELECT p.participant_id, m AS ts_local
            FROM (SELECT participant_id FROM s_participants
                  WHERE participant_id IS NOT NULL) p,
                 generate_series(TIMESTAMP '{STUDY_START} 00:00:00',
                                 TIMESTAMP '{STUDY_END} 23:59:00', INTERVAL 1 MINUTE) g(m)),
        st AS (
            -- One stage per minute; with overlapping sessions (SLP-20) the later onset wins.
            SELECT grid.participant_id, grid.ts_local,
                   arg_max(g.stage, s.sleep_onset_local) AS sleep_stage,
                   arg_max(g.date, s.sleep_onset_local) AS sleep_date,
                   bool_or(grid.ts_local >= s.sleep_onset_local
                           AND grid.ts_local < s.sleep_end_local) AS in_sleep_session
            FROM grid
            JOIN c_sleep_stage g ON g.participant_id = grid.participant_id
                 AND grid.ts_local >= g.start_time AND grid.ts_local < g.end_time
            JOIN s_sleep_session s ON s.participant_id = g.participant_id
                 AND s.date = g.date
            GROUP BY 1, 2)
        SELECT grid.participant_id, grid.ts_local, grid.ts_local {TO_UTC} AS ts_utc,
               grid.ts_local::DATE AS study_date, s.steps, h.heart_rate_bpm,
               st.sleep_date, st.sleep_stage, coalesce(st.in_sleep_session, false)
                   AS in_sleep_session,
               coalesce(s.dq_flags, []::VARCHAR[]) AS steps_dq_flags,
               coalesce(h.dq_flags, []::VARCHAR[]) AS hr_dq_flags
        FROM grid
        LEFT JOIN c_steps s USING (participant_id, ts_local)
        LEFT JOIN c_heart_rate h USING (participant_id, ts_local)
        LEFT JOIN st USING (participant_id, ts_local)""")


def silver_checks(ctx: DQContext) -> None:
    con = ctx.con

    # XS-06 — heart rate of steps_per_hour participants: WARNING on every record (PF-04).
    tagged = (
        "participant_id IN (SELECT participant_id FROM s_participants "
        "WHERE steps_unit_per_hour)"
    )
    hr_rows = _n(ctx, "SELECT count(*) FROM c_heart_rate")
    flagged = ctx.flag("c_heart_rate", tagged, "XS-06")
    con.execute(f"""UPDATE s_minute SET hr_dq_flags = list_append(hr_dq_flags, 'XS-06')
                    WHERE heart_rate_bpm IS NOT NULL AND {tagged}""")
    ctx.record(
        "XS-06",
        "cross_source",
        rows_checked=hr_rows,
        violations=flagged,
        metric_value=_n(ctx, f"SELECT count(*) FROM s_participants WHERE {tagged}"),
    )

    # STP-10 / HR-12 — minute coverage per participant-day (M-03; the day flag is in gold).
    for check_id, source, col in (
        ("STP-10", "steps", "steps"),
        ("HR-12", "heart_rate", "heart_rate_bpm"),
    ):
        days, low = con.execute(f"""
            SELECT count(*), count(*) FILTER (WHERE k / {MINUTES_PER_DAY}.0 < {MIN_DAY_COVERAGE})
            FROM (SELECT participant_id, study_date, count({col}) AS k
                  FROM s_minute GROUP BY 1, 2)""").fetchone()
        ctx.record(check_id, source, rows_checked=days, violations=low)

    # XS-01 — steps and heart-rate grids match: minutes with data in only one source (report).
    grid, one = con.execute("""
        SELECT count(*), count(*) FILTER (
            WHERE (steps IS NULL) <> (heart_rate_bpm IS NULL)) FROM s_minute""").fetchone()
    ctx.record("XS-01", "cross_source", rows_checked=grid, violations=one)

    # XS-02 — steps during sleep near zero: mean steps per minute over the session's
    # non-awake stage minutes (PF-03) above STEPS_DURING_SLEEP_MAX → flag the session.
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE noisy AS
        SELECT participant_id, sleep_date AS date FROM s_minute
        WHERE sleep_stage <> 'awake' AND steps IS NOT NULL
        GROUP BY 1, 2 HAVING avg(steps) > {STEPS_DURING_SLEEP_MAX}""")
    sessions = _n(ctx, "SELECT count(*) FROM s_sleep_session")
    noisy = ctx.flag(
        "s_sleep_session", "(participant_id, date) IN (SELECT * FROM noisy)", "XS-02"
    )
    ctx.record("XS-02", "cross_source", rows_checked=sessions, violations=noisy)

    # XS-03 — mean heart rate during sleep lower than while awake, per participant (monitor).
    checked, higher = con.execute("""
        SELECT count(*), count(*) FILTER (WHERE asleep >= awake) FROM (
            SELECT participant_id,
                   avg(heart_rate_bpm) FILTER (WHERE in_sleep_session) AS asleep,
                   avg(heart_rate_bpm) FILTER (WHERE NOT in_sleep_session) AS awake
            FROM s_minute GROUP BY 1)
        WHERE asleep IS NOT NULL AND awake IS NOT NULL""").fetchone()
    ctx.record("XS-03", "cross_source", rows_checked=checked, violations=higher)

    # XS-04 — survey dates align with sleep wake-up dates (report).
    pairs, unmatched = con.execute("""
        SELECT count(*), count(*) FILTER (WHERE s.participant_id IS NULL
                                          OR w.participant_id IS NULL)
        FROM (SELECT participant_id, date FROM c_wellness_survey) w
        FULL JOIN (SELECT participant_id, date FROM c_sleep_session) s
            USING (participant_id, date)""").fetchone()
    ctx.record("XS-04", "cross_source", rows_checked=pairs, violations=unmatched)


def _write(ctx: DQContext, catalog: Catalog, table: str, dates: list[date]) -> int:
    select, part_col = SILVER_TABLES[table]
    base = Path(ctx.lake) / SILVER_LAYER / table
    run_id = ctx.run.run_id
    targets = (
        [("", base / f"run_id={run_id}" / "part.parquet", "true")]
        if part_col is None
        else [
            (
                f"study_date={d}",
                base / f"study_date={d}" / f"run_id={run_id}" / "part.parquet",
                f"{part_col} = DATE '{d}'",
            )
            for d in dates
        ]
    )
    rows = 0
    for partition, path, where in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        ctx.con.execute(
            f"COPY (SELECT * FROM ({select}) WHERE {where}) TO '{tmp}' (FORMAT parquet)",
            [run_id],
        )
        tmp.rename(path)
        rows += ctx.con.execute(
            f"SELECT count(*) FROM read_parquet('{path}')"
        ).fetchone()[0]
        catalog.stage(table, partition, path)
    return rows


def build_silver(ctx: DQContext, catalog: Catalog, dates: list[date]) -> dict[str, int]:
    """Build, check and write silver; returns rows written per table."""
    _prepare(ctx)
    silver_checks(ctx)
    written = {t: _write(ctx, catalog, t, dates) for t in SILVER_TABLES}
    ctx.log.info(
        "silver written",
        fields={
            "partitions": len(dates),
            "first": str(dates[0]) if dates else None,
            "last": str(dates[-1]) if dates else None,
            "rows": written,
        },
    )
    return written
