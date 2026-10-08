import json
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest

from pipeline.config import GOLD_METRICS
from pipeline.gold.build import SchemaChanged
from pipeline.ingest.sources import LocalSource
from pipeline.lake.catalog import Catalog, read_manifest
from pipeline.run import run_pipeline
from pipeline.runtime import Run

RULES = Path(__file__).resolve().parents[1] / "fixtures" / "rules"
DAILY = [
    "participant_id",
    "date",
    "study_day",
    "study_week",
    "steps_total",
    "active_minutes",
    "activity_midpoint_min",
    "steps_coverage_pct",
    "mean_hr",
    "resting_hr",
    "hr_coverage_pct",
    "resting_hr_coverage_pct",
    "sleep_onset_local",
    "sleep_end_local",
    "total_sleep_min",
    "deep_sleep_pct",
    "sleep_efficiency_pct",
    "sleep_midpoint_min",
    "fatigue_score",
    "stress_score",
    "readiness_score",
    "sleep_quality_score",
    "steps_low_coverage",
    "hr_low_coverage",
    "flagged_value_count",
    "dq_flags",
    "run_id",
]
WEEKLY = (
    [
        "participant_id",
        "study_week",
        "week_start",
        "week_end",
        "chronotype",
        "age",
        "gender",
    ]
    + [f"{m}_{s}" for m in GOLD_METRICS for s in ("mean", "sd", "n_days")]
    + ["flagged_value_count", "snapshot_version", "frozen_at", "run_id"]
)
COMPARISON = [
    "metric",
    "n_a",
    "mean_a",
    "median_a",
    "sd_a",
    "iqr_a",
    "n_b",
    "mean_b",
    "median_b",
    "sd_b",
    "iqr_b",
    "diff_mean_b_minus_a",
    "diff_median_b_minus_a",
    "n_participants_excluded",
    "run_id",
]


class _Log:
    def info(self, *a, **k): ...
    def warning(self, *a, **k): ...
    def error(self, *a, **k): ...


def _source(tmp_path: Path, overlay: dict | None = None) -> Path:
    root = tmp_path / "source"
    if not root.exists():
        shutil.copytree(
            RULES / "_base", root, ignore=shutil.ignore_patterns("README.md")
        )
    for key, content in (overlay or {}).items():
        (root / key).write_text(content)
    return root


def _run(
    tmp_path: Path,
    overlay: dict | None = None,
    run_date=None,
    until: str = "publish",
    backfill=None,
):
    lake = tmp_path / "lake"
    run_pipeline(
        LocalSource(_source(tmp_path, overlay)),
        lake,
        Run(),
        _Log(),
        run_date=run_date,
        full_refresh=run_date is None and backfill is None,
        backfill=backfill,
        until=until,
    )
    return lake


def _sql(lake: Path, table: str, pattern: str) -> str:
    files = sorted(str(p) for p in (lake / "gold" / table).glob(pattern))
    return f"read_parquet({files!r}, hive_partitioning = false)"


def test_daily_mart_is_dense_with_d011_columns_and_values(tmp_path):
    lake = _run(tmp_path)
    rel = duckdb.sql(f"SELECT * FROM {_sql(lake, 'gold_daily_participant', '*/*/*')}")
    assert rel.columns == DAILY
    assert rel.count("*").fetchone()[0] == 3 * 28
    row = (
        rel.filter("participant_id = 'P001' AND date = DATE '2026-01-08'")
        .project(
            "study_day, study_week, steps_total, active_minutes, steps_low_coverage, resting_hr, "
            "total_sleep_min, sleep_efficiency_pct, sleep_midpoint_min, readiness_score"
        )
        .fetchone()
    )
    # base: one 0-step and one 60-bpm minute at 00:00, inside the 23:00 → 06:00 session
    assert row == (1, 1, 0, 0, True, 60.0, 420, 93.333333, 150, 5)
    empty = (
        rel.filter("participant_id = 'P001' AND date = DATE '2026-01-20'")
        .project("steps_total, active_minutes, steps_coverage_pct, total_sleep_min")
        .fetchone()
    )
    assert empty == (None, None, 0.0, None)


def test_weekly_snapshots_exclude_low_coverage_days_and_freeze_once(tmp_path):
    lake = _run(tmp_path)
    rel = duckdb.sql(f"SELECT * FROM {_sql(lake, 'gold_weekly_participant', '*/*/*')}")
    assert rel.columns == WEEKLY
    row = (
        rel.filter("participant_id = 'P001' AND study_week = 1")
        .project(
            "steps_total_n_days, total_sleep_min_mean, total_sleep_min_n_days, "
            "snapshot_version"
        )
        .fetchone()
    )
    assert row == (
        0,
        420.0,
        1,
        1,
    )  # the only step day is below MIN_DAY_COVERAGE (GD-01)
    _run(tmp_path)  # same data again: no new version
    assert (
        len(list((lake / "gold" / "gold_weekly_participant").rglob("part.parquet")))
        == 4
    )


def test_changed_week_gets_a_new_version_and_old_versions_stay(tmp_path):
    lake = _run(tmp_path)
    survey = (
        "participant_id,date,fatigue_score,stress_score,readiness_score,"
        "sleep_quality_score\nP001,2026-01-08,3,3,9,3\nP002,2026-01-08,3,3,5,3\n"
        "P003,2026-01-08,3,3,5,3\n"
    )
    _run(tmp_path, {"health_summaries/wellness_survey.csv": survey})
    weekly = lake / "gold" / "gold_weekly_participant"
    assert sorted(p.name for p in (weekly / "study_week=1").iterdir()) == [
        "snapshot_version=1",
        "snapshot_version=2",
    ]
    assert [p.name for p in (weekly / "study_week=2").iterdir()] == [
        "snapshot_version=1"
    ]


def test_weeks_are_not_frozen_before_week_end_plus_lookback(tmp_path):
    lake = _run(tmp_path, run_date=date(2026, 1, 16))  # week 1 ends 01-14; +3 → 01-17
    assert not (lake / "gold" / "gold_weekly_participant").exists()
    lake = _run(tmp_path, run_date=date(2026, 1, 17))
    weeks = [p.name for p in (lake / "gold" / "gold_weekly_participant").iterdir()]
    assert weeks == ["study_week=1"]


def test_comparison_has_one_row_per_metric_and_applies_pf04(tmp_path):
    steps = [
        {
            "timestamp": "2026-01-08T00:00:00",
            "steps": 0,
            "participant_id": "P001",
            "_unit": "steps_per_hour",
        }
    ]
    overlay = {"wearable_events/P001/steps.json": json.dumps(steps)}
    for pid in ("P001", "P002", "P003"):  # a full day of heart rate: coverage 100 %
        overlay[f"wearable_events/{pid}/heart_rate.json"] = json.dumps(
            [
                {
                    "timestamp": f"2026-01-08T{m // 60:02d}:{m % 60:02d}:00",
                    "heart_rate_bpm": 60 + m % 3,
                    "participant_id": pid,
                }
                for m in range(1440)
            ]
        )
    lake = _run(tmp_path, overlay)
    rel = duckdb.sql(f"SELECT * FROM {_sql(lake, 'gold_chronotype_comparison', '*/*')}")
    assert rel.columns == COMPARISON
    rows = {r[0]: r for r in rel.fetchall()}
    assert list(rows) == list(GOLD_METRICS)
    # base participants are all chronotype A; P001 (steps_per_hour) is left out of resting_hr
    assert rows["resting_hr"][1] == 2 and rows["resting_hr"][13] == 1
    assert rows["total_sleep_min"][1] == 3 and rows["total_sleep_min"][6] == 0
    assert rows["steps_total"][13] == 3  # every step day is below MIN_DAY_COVERAGE


# --- audit (D-026) ---------------------------------------------------------------------

BASE_SURVEY = (RULES / "_base" / "health_summaries" / "wellness_survey.csv").read_text()
CHANGED_SURVEY = {
    "health_summaries/wellness_survey.csv": BASE_SURVEY.replace(
        "P001,2026-01-08,3,3,5,3", "P001,2026-01-08,3,3,9,3"
    )
}
SURVEY_BACK = {"health_summaries/wellness_survey.csv": BASE_SURVEY}


def _published(lake: Path, table: str) -> str:
    """SQL relation over the published partitions of `table` (through the manifest)."""
    return Catalog(lake).relation(table)


def _week1(lake: Path) -> str:
    return read_manifest(lake)["tables"]["gold_weekly_participant"]["study_week=1"]


def test_resting_hr_coverage_is_measured_on_the_sleep_window(tmp_path):
    # AU-06: base P001 has 1 heart-rate minute in a 23:00 → 06:00 window of 420 minutes; the
    # calendar day test would not see it, the window coverage does, and weekly drops the night
    lake = _run(tmp_path)
    row = duckdb.sql(
        f"""SELECT resting_hr, resting_hr_coverage_pct FROM {_published(lake, "gold_daily_participant")}
            WHERE participant_id = 'P001' AND date = DATE '2026-01-08'"""
    ).fetchone()
    assert row == (60.0, round(100 / 420, 6))
    n_days = duckdb.sql(
        f"""SELECT resting_hr_n_days FROM {_published(lake, "gold_weekly_participant")}
            WHERE participant_id = 'P001' AND study_week = 1"""
    ).fetchone()
    assert n_days == (0,)


def test_activity_midpoint_is_the_steps_weighted_minute_of_day(tmp_path):
    # AU-09: 10 steps at 08:00 (minute 480) and 30 at 12:00 (minute 720) → 660 (11:00)
    steps = [
        {"timestamp": "2026-01-08T08:00:00", "steps": 10, "participant_id": "P001"},
        {"timestamp": "2026-01-08T12:00:00", "steps": 30, "participant_id": "P001"},
    ]
    lake = _run(tmp_path, {"wearable_events/P001/steps.json": json.dumps(steps)})
    rows = duckdb.sql(
        f"""SELECT participant_id, activity_midpoint_min
            FROM {_published(lake, "gold_daily_participant")}
            WHERE date = DATE '2026-01-08' ORDER BY 1"""
    ).fetchall()
    assert rows == [("P001", 660), ("P002", None), ("P003", None)]  # no steps → NULL


def test_participant_dimension_is_published_in_gold(tmp_path):
    # AU-08
    lake = _run(tmp_path)
    rel = duckdb.sql(f"SELECT * FROM {_published(lake, 'gold_participant')}")
    assert rel.columns == [
        "participant_id",
        "chronotype",
        "age",
        "gender",
        "height_cm",
        "steps_unit_per_hour",
        "run_id",
    ]
    assert [r[0] for r in rel.order("participant_id").fetchall()] == [
        "P001",
        "P002",
        "P003",
    ]


def test_an_unpublished_snapshot_is_not_a_version(tmp_path):
    # AU-02: a run that wrote a week but did not publish it (--until gold) must not make the
    # next run see a "changed" week, and published version numbers stay contiguous
    lake = _run(tmp_path)
    assert _week1(lake).endswith("snapshot_version=1/part.parquet")
    _run(tmp_path, CHANGED_SURVEY, until="gold")  # writes version 2, publishes nothing
    _run(tmp_path, SURVEY_BACK)  # the source is back to what version 1 holds
    assert _week1(lake).endswith("snapshot_version=1/part.parquet")
    weekly = lake / "gold" / "gold_weekly_participant" / "study_week=1"
    assert sorted(p.name for p in weekly.iterdir()) == [
        "snapshot_version=1",
        "snapshot_version=2",  # the unpublished file; nothing points at it
    ]
    _run(tmp_path, CHANGED_SURVEY)  # a real change: the next published version is 2
    assert _week1(lake).endswith("snapshot_version=2/part.parquet")
    readiness = duckdb.sql(
        f"""SELECT readiness_score_mean FROM read_parquet('{lake / _week1(lake)}')
            WHERE participant_id = 'P001'"""
    ).fetchone()
    assert readiness == (9.0,)


def test_weekly_mart_aggregates_the_published_daily_mart(tmp_path):
    # AU-07: a late change to a day outside the daily run's window reaches neither mart until
    # it is backfilled; then it reaches both
    lake = _run(tmp_path)
    daily = "gold_daily_participant"

    def readiness() -> tuple:
        day = duckdb.sql(
            f"""SELECT readiness_score FROM {_published(lake, daily)}
                WHERE participant_id = 'P001' AND date = DATE '2026-01-08'"""
        ).fetchone()[0]
        week = duckdb.sql(
            f"""SELECT readiness_score_mean FROM read_parquet('{lake / _week1(lake)}')
                WHERE participant_id = 'P001'"""
        ).fetchone()[0]
        return day, week

    assert readiness() == (5, 5.0)
    _run(tmp_path, CHANGED_SURVEY, run_date=date(2026, 2, 4))  # window 01-31 .. 02-04
    assert readiness() == (5, 5.0)
    _run(tmp_path, backfill=(date(2026, 1, 8), date(2026, 1, 8)))
    assert readiness() == (9, 9.0)


def test_published_daily_partitions_of_another_schema_need_a_full_refresh(tmp_path):
    # AU-11: a daily run after a gold_daily schema change fails instead of mixing schemas
    lake = _run(tmp_path)
    first = read_manifest(lake)["run_id"]
    old = (
        lake
        / read_manifest(lake)["tables"]["gold_daily_participant"][
            "study_date=2026-01-10"
        ]
    )
    tmp = old.with_name("old.parquet")
    duckdb.sql(
        f"""COPY (SELECT * EXCLUDE (activity_midpoint_min) FROM read_parquet('{old}'))
            TO '{tmp}' (FORMAT parquet)"""
    )
    tmp.replace(old)
    with pytest.raises(SchemaChanged, match="full-refresh"):
        _run(tmp_path, run_date=date(2026, 2, 4))
    assert read_manifest(lake)["run_id"] == first
    _run(tmp_path)  # a full refresh rewrites every partition
    assert read_manifest(lake)["run_id"] != first
