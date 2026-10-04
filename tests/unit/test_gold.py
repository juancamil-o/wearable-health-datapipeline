import json
import shutil
from datetime import date
from pathlib import Path

import duckdb

from pipeline.config import GOLD_METRICS
from pipeline.ingest.sources import LocalSource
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
    "steps_coverage_pct",
    "mean_hr",
    "resting_hr",
    "hr_coverage_pct",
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


def _run(tmp_path: Path, overlay: dict | None = None, run_date=None):
    lake = tmp_path / "lake"
    run_pipeline(
        LocalSource(_source(tmp_path, overlay)),
        lake,
        Run(),
        _Log(),
        run_date=run_date,
        full_refresh=run_date is None,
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
