"""
Stage 5 — gold marts (DECISIONS.md D-005, D-011, D-021, D-026; M-03, PF-04, A-08a, A-12, A-12a).

  gold_daily_participant      clinical: one row per enrolled participant and study day; the
                              run-window partitions are written (daily freshness, A-17)
  gold_participant            participant dimension readable by both teams (D-026 AU-08)
  gold_weekly_participant     biostatistics: one row per participant-week; immutable snapshots,
                              frozen once the week ended and LOOKBACK_DAYS passed (GD-03); a new
                              version only when a frozen week's content differs from its published
                              version (A-08a, D-026 AU-02)
  gold_chronotype_comparison  per metric: mean per participant first, then per cohort (A-12)

The weekly mart and the comparison are aggregations of `gold_daily_participant` as this run will
publish it (published partitions overlaid with the ones written now), so biostatistics always sees
exactly what clinical sees (D-026 AU-07). Published daily partitions written with another column
set fail the run: a schema change needs a full refresh (D-026 AU-11).

Exclusions (M-03, SC-05, GD-01, PF-04, D-026 AU-06): a metric ignores the days on which its own
source is below MIN_DAY_COVERAGE (`resting_hr`: the heart-rate coverage of the sleep window), in the
weekly mart and in the comparison; the comparison also leaves out `resting_hr` of `steps_per_hour`
participants and participants without a chronotype.
"""

from datetime import date, timedelta
from pathlib import Path

from pipeline.config import (
    ACTIVE_MINUTE_STEPS_THRESHOLD,
    GOLD_DECIMALS,
    GOLD_LAYER,
    GOLD_METRICS,
    LOOKBACK_DAYS,
    MIN_DAY_COVERAGE,
    MINUTES_PER_DAY,
    STUDY_END,
    STUDY_START,
    STUDY_WEEK_DAYS,
)
from pipeline.dq.context import DQContext
from pipeline.dq.survey import half_up
from pipeline.lake.catalog import Catalog
from pipeline.publish.manifest import published_history

DAILY = "gold_daily_participant"
WEEKLY = "gold_weekly_participant"

# Day-level validity of each metric (M-03 / SC-05 / GD-01 / D-026 AU-06).
VALID = {
    "steps_total": "NOT steps_low_coverage",
    "active_minutes": "NOT steps_low_coverage",
    "activity_midpoint_min": "NOT steps_low_coverage",
    "resting_hr": f"resting_hr_coverage_pct >= {100 * MIN_DAY_COVERAGE}",
}
DAILY_COLUMNS = (
    "participant_id, date, study_day, study_week, steps_total, active_minutes, "
    "activity_midpoint_min, steps_coverage_pct, mean_hr, resting_hr, hr_coverage_pct, "
    "resting_hr_coverage_pct, sleep_onset_local, sleep_end_local, total_sleep_min, "
    "deep_sleep_pct, sleep_efficiency_pct, sleep_midpoint_min, fatigue_score, stress_score, "
    "readiness_score, sleep_quality_score, steps_low_coverage, hr_low_coverage, "
    "flagged_value_count, dq_flags"
)
PARTICIPANT_COLUMNS = (
    "participant_id, chronotype, age, gender, height_cm, steps_unit_per_hour"
)
SNAPSHOT_META = ("snapshot_version", "frozen_at", "run_id")


class SchemaChanged(Exception):
    """Published gold partitions have another column set than this run writes (D-026 AU-11)."""


def _daily(ctx: DQContext) -> None:
    # activity_midpoint_min (AU-09): steps-weighted mean minute of the day (start of each
    # minute, after local midnight); activity is diurnal, so the plain mean needs no wrap.
    minute_of_day = "(hour(ts_local) * 60 + minute(ts_local))"
    # resting_hr_coverage_pct (AU-06): minutes of the sleep window [onset, end) with heart
    # rate (PF-03); the window counts every whole minute T with onset <= T < end, including
    # minutes before the study's first minute.
    window_minutes = (
        "ceil(epoch(s.sleep_end_local) / 60) - ceil(epoch(s.sleep_onset_local) / 60)"
    )
    ctx.con.execute(f"""
        CREATE OR REPLACE TABLE g_daily AS
        WITH days AS (
            SELECT p.participant_id, d::DATE AS date
            FROM (SELECT participant_id FROM s_participants
                  WHERE participant_id IS NOT NULL) p,
                 generate_series(DATE '{STUDY_START}', DATE '{STUDY_END}', INTERVAL 1 DAY) g(d)),
        m AS (
            SELECT participant_id, study_date AS date,
                   sum(steps) AS steps_total, count(steps) AS steps_minutes,
                   count(*) FILTER (WHERE steps > {ACTIVE_MINUTE_STEPS_THRESHOLD})
                       AS active_raw,
                   sum(steps * {minute_of_day}) / nullif(sum(steps), 0) AS activity_mid,
                   avg(heart_rate_bpm) AS mean_hr, count(heart_rate_bpm) AS hr_minutes,
                   count(*) FILTER (WHERE steps IS NOT NULL AND len(steps_dq_flags) > 0)
                   + count(*) FILTER (WHERE heart_rate_bpm IS NOT NULL
                                      AND len(hr_dq_flags) > 0) AS flagged_minutes,
                   flatten(list(steps_dq_flags) FILTER (WHERE steps IS NOT NULL))
                   || flatten(list(hr_dq_flags) FILTER (WHERE heart_rate_bpm IS NOT NULL))
                       AS minute_flags
            FROM s_minute GROUP BY 1, 2),
        r AS (
            SELECT participant_id, sleep_date AS date, avg(heart_rate_bpm) AS resting_hr,
                   count(heart_rate_bpm) AS resting_hr_minutes
            FROM s_minute WHERE in_sleep_session AND sleep_date IS NOT NULL GROUP BY 1, 2)
        SELECT d.participant_id, d.date,
               (d.date - DATE '{STUDY_START}' + 1)::SMALLINT AS study_day,
               ((d.date - DATE '{STUDY_START}') // {STUDY_WEEK_DAYS} + 1)::SMALLINT
                   AS study_week,
               m.steps_total::INTEGER AS steps_total,
               CASE WHEN m.steps_minutes > 0 THEN m.active_raw END::SMALLINT
                   AS active_minutes,
               {half_up("m.activity_mid")}::INTEGER AS activity_midpoint_min,
               round(100.0 * coalesce(m.steps_minutes, 0) / {MINUTES_PER_DAY},
                     {GOLD_DECIMALS}) AS steps_coverage_pct,
               round(m.mean_hr, {GOLD_DECIMALS}) AS mean_hr,
               round(r.resting_hr, {GOLD_DECIMALS}) AS resting_hr,
               round(100.0 * coalesce(m.hr_minutes, 0) / {MINUTES_PER_DAY},
                     {GOLD_DECIMALS}) AS hr_coverage_pct,
               round(100.0 * coalesce(r.resting_hr_minutes, 0)
                     / nullif({window_minutes}, 0), {GOLD_DECIMALS})
                   AS resting_hr_coverage_pct,
               s.sleep_onset_local, s.sleep_end_local, s.total_sleep_min,
               round(s.deep_sleep_pct, {GOLD_DECIMALS}) AS deep_sleep_pct,
               round(s.sleep_efficiency_pct, {GOLD_DECIMALS}) AS sleep_efficiency_pct,
               s.sleep_midpoint_min,
               w.fatigue_score, w.stress_score, w.readiness_score, w.sleep_quality_score,
               coalesce(m.steps_minutes, 0) < {MIN_DAY_COVERAGE} * {MINUTES_PER_DAY}
                   AS steps_low_coverage,
               coalesce(m.hr_minutes, 0) < {MIN_DAY_COVERAGE} * {MINUTES_PER_DAY}
                   AS hr_low_coverage,
               (coalesce(m.flagged_minutes, 0)
                + (coalesce(len(s.dq_flags), 0) > 0)::INTEGER
                + (coalesce(len(w.dq_flags), 0) > 0)::INTEGER)::INTEGER
                   AS flagged_value_count,
               list_sort(list_distinct(coalesce(m.minute_flags, []::VARCHAR[])
                   || coalesce(s.dq_flags, []::VARCHAR[])
                   || coalesce(w.dq_flags, []::VARCHAR[]))) AS dq_flags
        FROM days d
        LEFT JOIN m USING (participant_id, date)
        LEFT JOIN r USING (participant_id, date)
        LEFT JOIN s_sleep_session s USING (participant_id, date)
        LEFT JOIN c_wellness_survey w USING (participant_id, date)""")


def _current_daily(ctx: DQContext, catalog: Catalog) -> None:
    """`g_daily_current`: the daily mart as this run will publish it (AU-07). Fails when a
    published partition kept from an earlier run has another column set (AU-11)."""
    expected = [c.strip() for c in DAILY_COLUMNS.split(",")] + ["run_id"]
    staged = set(catalog.staged.get(DAILY, {}).values())
    for rel in sorted(set(catalog.current(DAILY).values()) - staged):
        path = str(catalog.lake / rel).replace("'", "''")
        columns = [
            r[0]
            for r in ctx.con.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{path}', hive_partitioning = false)"
            ).fetchall()
        ]
        if columns != expected:
            raise SchemaChanged(
                f"{DAILY}: the published partition {rel} has another column set than this "
                "version writes; run --full-refresh once to rewrite every partition"
            )
    source = (
        f"(SELECT * EXCLUDE (run_id) FROM {catalog.relation(DAILY)})"
        if catalog.current(DAILY)
        else "(SELECT * FROM g_daily LIMIT 0)"  # nothing published or written yet
    )
    ctx.con.execute(
        f"CREATE OR REPLACE TABLE g_daily_current AS SELECT * FROM {source}"
    )


def _metric_aggregates(prefix: str = "") -> str:
    parts = []
    for m in GOLD_METRICS:
        valid = VALID.get(m, "true")
        parts += [
            f"round(avg({prefix}{m}) FILTER (WHERE {valid}), {GOLD_DECIMALS}) AS {m}_mean",
            (
                f"round(stddev_samp({prefix}{m}) FILTER (WHERE {valid}), "
                f"{GOLD_DECIMALS}) AS {m}_sd"
            ),
            f"count({prefix}{m}) FILTER (WHERE {valid})::SMALLINT AS {m}_n_days",
        ]
    return ",\n               ".join(parts)


def _weekly(ctx: DQContext) -> None:
    ctx.con.execute(f"""
        CREATE OR REPLACE TABLE g_weekly AS
        SELECT d.participant_id, d.study_week,
               min(d.date) AS week_start, max(d.date) AS week_end,
               any_value(p.chronotype) AS chronotype, any_value(p.age) AS age,
               any_value(p.gender) AS gender,
               {_metric_aggregates()},
               sum(d.flagged_value_count)::INTEGER AS flagged_value_count
        FROM g_daily_current d JOIN s_participants p USING (participant_id)
        GROUP BY 1, 2""")


def _comparison(ctx: DQContext) -> None:
    con = ctx.con
    per_participant = " UNION ALL ".join(
        f"""SELECT d.participant_id, p.chronotype, '{m}' AS metric,
                   round(avg(d.{m}) FILTER (WHERE {VALID.get(m, "true")}),
                         {GOLD_DECIMALS}) AS value
            FROM g_daily_current d JOIN s_participants p USING (participant_id)
            WHERE p.chronotype IS NOT NULL
              {"AND NOT p.steps_unit_per_hour" if m == "resting_hr" else ""}
            GROUP BY 1, 2"""
        for m in GOLD_METRICS
    )
    enrolled = con.execute(
        "SELECT count(*) FROM s_participants WHERE participant_id IS NOT NULL"
    ).fetchone()[0]
    order = ", ".join(f"('{m}', {i})" for i, m in enumerate(GOLD_METRICS))

    def cohort(c: str) -> str:
        return (
            f"count(value) FILTER (WHERE chronotype = '{c}')::INTEGER AS n_{c.lower()}, "
            f"avg(value) FILTER (WHERE chronotype = '{c}') AS mean_{c.lower()}, "
            f"median(value) FILTER (WHERE chronotype = '{c}') AS median_{c.lower()}, "
            f"stddev_samp(value) FILTER (WHERE chronotype = '{c}') AS sd_{c.lower()}, "
            f"quantile_cont(value, 0.75) FILTER (WHERE chronotype = '{c}') "
            f"- quantile_cont(value, 0.25) FILTER (WHERE chronotype = '{c}') "
            f"AS iqr_{c.lower()}"
        )

    con.execute(f"""
        CREATE OR REPLACE TABLE g_comparison AS
        WITH v AS ({per_participant})
        SELECT metric, {cohort("A")}, {cohort("B")},
               avg(value) FILTER (WHERE chronotype = 'B')
               - avg(value) FILTER (WHERE chronotype = 'A') AS diff_mean_b_minus_a,
               median(value) FILTER (WHERE chronotype = 'B')
               - median(value) FILTER (WHERE chronotype = 'A') AS diff_median_b_minus_a,
               ({enrolled} - count(value))::INTEGER AS n_participants_excluded
        FROM v JOIN (VALUES {order}) o(metric, pos) USING (metric)
        GROUP BY metric, pos ORDER BY pos""")
    doubles = [
        c
        for c, t, *_ in con.execute("DESCRIBE g_comparison").fetchall()
        if t == "DOUBLE"
    ]
    ctx.rebuild(
        "g_comparison",
        "* REPLACE ("
        + ", ".join(f"round({c}, {GOLD_DECIMALS}) AS {c}" for c in doubles)
        + ")",
    )


def _copy(ctx: DQContext, select: str, path: Path, params=()) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    ctx.con.execute(f"COPY ({select}) TO '{tmp}' (FORMAT parquet)", list(params))
    tmp.replace(path)


def _content_md5(con, relation: str, columns: str) -> str:
    return con.execute(
        f"""SELECT md5(coalesce(string_agg(t::VARCHAR, '|' ORDER BY participant_id), ''))
            FROM (SELECT {columns} FROM {relation}) t"""
    ).fetchone()[0]


def _version_of(path: str) -> int:
    return int(Path(path).parent.name.split("=")[1])


def _published_versions(lake: Path) -> dict[str, int]:
    """Highest snapshot version ever published per week partition (manifest history)."""
    top: dict[str, int] = {}
    for manifest in published_history(lake):
        for week, path in manifest["tables"].get(WEEKLY, {}).items():
            top[week] = max(top.get(week, 0), _version_of(path))
    return top


def _write_weekly(ctx: DQContext, catalog: Catalog, clock: date) -> dict:
    """Freeze every ended week (A-08a, GD-03). The content is compared with the version the
    manifest publishes, never with whatever lies on disk: a version written by a run that did
    not publish (`--until gold`, a failure) is not a version. A changed week gets the next
    number after the highest version ever published, so published numbers are contiguous; an
    unpublished file at that path is replaced (D-026 AU-02; the run lock makes this safe)."""
    con, run = ctx.con, ctx.run
    base = Path(ctx.lake) / GOLD_LAYER / WEEKLY
    columns = [c[0] for c in con.execute("DESCRIBE g_weekly").fetchall()]
    content_cols = ", ".join(columns)
    published = catalog.published.get(WEEKLY, {})
    versions = _published_versions(ctx.lake)
    frozen = {}
    for week, week_end in con.execute(
        "SELECT study_week, max(week_end) FROM g_weekly GROUP BY 1 ORDER BY 1"
    ).fetchall():
        if clock < week_end + timedelta(days=LOOKBACK_DAYS):
            continue  # not frozen yet (A-08a, GD-03)
        partition = f"study_week={week}"
        rel = f"(SELECT * FROM g_weekly WHERE study_week = {week})"
        current = published.get(partition)
        if current:
            path = str(ctx.lake / current).replace("'", "''")
            old = f"read_parquet('{path}', hive_partitioning = false)"
            old_cols = {
                c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {old}").fetchall()
            }
            if set(columns) <= old_cols and _content_md5(
                con, old, content_cols
            ) == _content_md5(con, rel, content_cols):
                catalog.stage(WEEKLY, partition, ctx.lake / current)
                frozen[week] = _version_of(current)
                continue
        version = (
            max(versions.get(partition, 0), _version_of(current) if current else 0) + 1
        )
        path = base / partition / f"snapshot_version={version}" / "part.parquet"
        _copy(
            ctx,
            f"""SELECT *, {version}::SMALLINT AS snapshot_version,
                              ?::TIMESTAMP AS frozen_at, ? AS run_id
                       FROM {rel} ORDER BY participant_id""",
            path,
            [run.started_at.replace(tzinfo=None), run.run_id],
        )
        catalog.stage(WEEKLY, partition, path)
        frozen[week] = version
    return frozen


def build_gold(
    ctx: DQContext, catalog: Catalog, dates: list[date], clock: date
) -> dict:
    _daily(ctx)
    run_id = ctx.run.run_id
    base = Path(ctx.lake) / GOLD_LAYER
    for d in dates:
        path = base / DAILY / f"study_date={d}" / f"run_id={run_id}" / "part.parquet"
        _copy(
            ctx,
            f"""SELECT {DAILY_COLUMNS}, ? AS run_id FROM g_daily
                       WHERE date = DATE '{d}' ORDER BY participant_id""",
            path,
            [run_id],
        )
        catalog.stage(DAILY, f"study_date={d}", path)
    path = base / "gold_participant" / f"run_id={run_id}" / "part.parquet"
    _copy(
        ctx,
        f"""SELECT {PARTICIPANT_COLUMNS}, ? AS run_id FROM s_participants
            WHERE participant_id IS NOT NULL ORDER BY participant_id""",
        path,
        [run_id],
    )
    catalog.stage("gold_participant", "", path)
    _current_daily(ctx, catalog)
    _weekly(ctx)
    _comparison(ctx)
    frozen = _write_weekly(ctx, catalog, clock)
    path = base / "gold_chronotype_comparison" / f"run_id={run_id}" / "part.parquet"
    _copy(ctx, "SELECT *, ? AS run_id FROM g_comparison", path, [run_id])
    catalog.stage("gold_chronotype_comparison", "", path)
    ctx.log.info(
        "gold written",
        fields={
            "daily_partitions": len(dates),
            "weekly_snapshots": frozen,
            "comparison_metrics": len(GOLD_METRICS),
        },
    )
    return {"daily_partitions": len(dates), "weekly_snapshots": frozen}
