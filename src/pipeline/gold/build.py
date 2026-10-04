"""
Stage 5 — gold marts (DECISIONS.md D-005, D-011, D-021; M-03, PF-04, A-08a, A-12, A-12a).

  gold_daily_participant      clinical: one row per enrolled participant and study day; the
                              run-window partitions are written (daily freshness, A-17)
  gold_weekly_participant     biostatistics: one row per participant-week; immutable snapshots,
                              frozen once the week ended and LOOKBACK_DAYS passed (GD-03); a new
                              version only when a frozen week's content changes (A-08a)
  gold_chronotype_comparison  per metric: mean per participant first, then per cohort (A-12)

Exclusions (M-03, SC-05, GD-01, PF-04): a metric ignores the days on which its own source is
below MIN_DAY_COVERAGE, in the weekly mart and in the comparison; the comparison also leaves out
`resting_hr` of `steps_per_hour` participants and participants without a chronotype.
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
from pipeline.lake.catalog import Catalog

# Day-level validity of each metric (M-03 / SC-05 / GD-01).
VALID = {
    "steps_total": "NOT steps_low_coverage",
    "active_minutes": "NOT steps_low_coverage",
    "resting_hr": "NOT hr_low_coverage",
}
DAILY_COLUMNS = (
    "participant_id, date, study_day, study_week, steps_total, active_minutes, "
    "steps_coverage_pct, mean_hr, resting_hr, hr_coverage_pct, sleep_onset_local, "
    "sleep_end_local, total_sleep_min, deep_sleep_pct, sleep_efficiency_pct, "
    "sleep_midpoint_min, fatigue_score, stress_score, readiness_score, sleep_quality_score, "
    "steps_low_coverage, hr_low_coverage, flagged_value_count, dq_flags"
)
SNAPSHOT_META = ("snapshot_version", "frozen_at", "run_id")


def _daily(ctx: DQContext) -> None:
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
                   avg(heart_rate_bpm) AS mean_hr, count(heart_rate_bpm) AS hr_minutes,
                   count(*) FILTER (WHERE steps IS NOT NULL AND len(steps_dq_flags) > 0)
                   + count(*) FILTER (WHERE heart_rate_bpm IS NOT NULL
                                      AND len(hr_dq_flags) > 0) AS flagged_minutes,
                   flatten(list(steps_dq_flags) FILTER (WHERE steps IS NOT NULL))
                   || flatten(list(hr_dq_flags) FILTER (WHERE heart_rate_bpm IS NOT NULL))
                       AS minute_flags
            FROM s_minute GROUP BY 1, 2),
        r AS (
            SELECT participant_id, sleep_date AS date, avg(heart_rate_bpm) AS resting_hr
            FROM s_minute WHERE in_sleep_session AND sleep_date IS NOT NULL GROUP BY 1, 2)
        SELECT d.participant_id, d.date,
               (d.date - DATE '{STUDY_START}' + 1)::SMALLINT AS study_day,
               ((d.date - DATE '{STUDY_START}') // {STUDY_WEEK_DAYS} + 1)::SMALLINT
                   AS study_week,
               m.steps_total::INTEGER AS steps_total,
               CASE WHEN m.steps_minutes > 0 THEN m.active_raw END::SMALLINT
                   AS active_minutes,
               round(100.0 * coalesce(m.steps_minutes, 0) / {MINUTES_PER_DAY},
                     {GOLD_DECIMALS}) AS steps_coverage_pct,
               round(m.mean_hr, {GOLD_DECIMALS}) AS mean_hr,
               round(r.resting_hr, {GOLD_DECIMALS}) AS resting_hr,
               round(100.0 * coalesce(m.hr_minutes, 0) / {MINUTES_PER_DAY},
                     {GOLD_DECIMALS}) AS hr_coverage_pct,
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
        FROM g_daily d JOIN s_participants p USING (participant_id)
        GROUP BY 1, 2""")


def _comparison(ctx: DQContext) -> None:
    con = ctx.con
    per_participant = " UNION ALL ".join(
        f"""SELECT d.participant_id, p.chronotype, '{m}' AS metric,
                   round(avg(d.{m}) FILTER (WHERE {VALID.get(m, "true")}),
                         {GOLD_DECIMALS}) AS value
            FROM g_daily d JOIN s_participants p USING (participant_id)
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
    tmp.rename(path)


def _content_md5(con, relation: str, columns: str) -> str:
    return con.execute(
        f"""SELECT md5(coalesce(string_agg(t::VARCHAR, '|' ORDER BY participant_id), ''))
            FROM (SELECT {columns} FROM {relation}) t"""
    ).fetchone()[0]


def _write_weekly(ctx: DQContext, catalog: Catalog, clock: date) -> dict:
    con, run = ctx.con, ctx.run
    base = Path(ctx.lake) / GOLD_LAYER / "gold_weekly_participant"
    content_cols = ", ".join(c[0] for c in con.execute("DESCRIBE g_weekly").fetchall())
    frozen = {}
    for week, week_end in con.execute(
        "SELECT study_week, max(week_end) FROM g_weekly GROUP BY 1 ORDER BY 1"
    ).fetchall():
        if clock < week_end + timedelta(days=LOOKBACK_DAYS):
            continue  # not frozen yet (A-08a, GD-03)
        rel = f"(SELECT * FROM g_weekly WHERE study_week = {week})"
        new_md5 = _content_md5(con, rel, content_cols)
        versions = sorted(
            base.glob(f"study_week={week}/snapshot_version=*/part.parquet"),
            key=lambda p: int(p.parent.name.split("=")[1]),
        )
        if versions:
            last = versions[-1]
            old_md5 = _content_md5(
                con, f"read_parquet('{last}', hive_partitioning = false)", content_cols
            )
            if old_md5 == new_md5:
                catalog.stage("gold_weekly_participant", f"study_week={week}", last)
                frozen[week] = int(last.parent.name.split("=")[1])
                continue
        version = int(versions[-1].parent.name.split("=")[1]) + 1 if versions else 1
        path = (
            base / f"study_week={week}" / f"snapshot_version={version}" / "part.parquet"
        )
        _copy(
            ctx,
            f"""SELECT *, {version}::SMALLINT AS snapshot_version,
                              ?::TIMESTAMP AS frozen_at, ? AS run_id
                       FROM {rel} ORDER BY participant_id""",
            path,
            [run.started_at.replace(tzinfo=None), run.run_id],
        )
        catalog.stage("gold_weekly_participant", f"study_week={week}", path)
        frozen[week] = version
    return frozen


def build_gold(
    ctx: DQContext, catalog: Catalog, dates: list[date], clock: date
) -> dict:
    _daily(ctx)
    _weekly(ctx)
    _comparison(ctx)
    run_id = ctx.run.run_id
    base = Path(ctx.lake) / GOLD_LAYER
    for d in dates:
        path = (
            base
            / "gold_daily_participant"
            / f"study_date={d}"
            / f"run_id={run_id}"
            / "part.parquet"
        )
        _copy(
            ctx,
            f"""SELECT {DAILY_COLUMNS}, ? AS run_id FROM g_daily
                       WHERE date = DATE '{d}' ORDER BY participant_id""",
            path,
            [run_id],
        )
        catalog.stage("gold_daily_participant", f"study_date={d}", path)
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
