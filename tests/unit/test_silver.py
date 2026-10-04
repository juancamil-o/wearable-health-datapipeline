import json
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest

from pipeline.cli import main
from pipeline.ingest.sources import LocalSource
from pipeline.lake.catalog import Catalog, read_manifest
from pipeline.run import run_pipeline
from pipeline.runtime import Run
from pipeline.silver.build import SILVER_TABLES, run_window

RULES = Path(__file__).resolve().parents[1] / "fixtures" / "rules"

# D-011 "Silver": exact columns of every table (lineage = source_file, source_position, run_id).
LINEAGE = ["source_file", "source_position", "run_id", "dq_flags"]
EXPECTED_COLUMNS = {
    "silver_participants": [
        "participant_id",
        "device_id",
        "age",
        "height_cm",
        "gender",
        "chronotype",
        "max_heart_rate",
        "steps_unit_per_hour",
        *LINEAGE,
    ],
    "silver_devices": [
        "device_id",
        "participant_id",
        "wear_site",
        "calibration_date",
        "firmware_version",
        "device_model",
        "device_label",
        *LINEAGE,
    ],
    "silver_wellness_survey": [
        "participant_id",
        "date",
        "fatigue_score",
        "stress_score",
        "readiness_score",
        "sleep_quality_score",
        *LINEAGE,
    ],
    "silver_sleep_session": [
        "participant_id",
        "date",
        "sleep_onset_local",
        "sleep_onset_utc",
        "sleep_end_local",
        "sleep_end_utc",
        "stage_count",
        "total_sleep_min",
        "awake_min",
        "deep_sleep_pct",
        "sleep_efficiency_pct",
        "reported_efficiency_pct",
        "restlessness",
        "sleep_midpoint_min",
        *LINEAGE,
    ],
    "silver_sleep_stage": [
        "participant_id",
        "date",
        "stage_seq",
        "stage",
        "start_local",
        "end_local",
        "duration_min",
        *LINEAGE,
    ],
    "silver_steps": [
        "participant_id",
        "ts_local",
        "ts_utc",
        "study_date",
        "steps",
        *LINEAGE,
    ],
    "silver_heart_rate": [
        "participant_id",
        "ts_local",
        "ts_utc",
        "study_date",
        "heart_rate_bpm",
        *LINEAGE,
    ],
    "silver_minute": [
        "participant_id",
        "ts_local",
        "ts_utc",
        "study_date",
        "steps",
        "heart_rate_bpm",
        "sleep_date",
        "sleep_stage",
        "in_sleep_session",
        "steps_dq_flags",
        "hr_dq_flags",
        "run_id",
    ],
}


class _Log:
    def info(self, *a, **k): ...
    def warning(self, *a, **k): ...
    def error(self, *a, **k): ...


def _lake(tmp_path: Path, overlay: dict | None = None, **window):
    root = tmp_path / "source"
    shutil.copytree(RULES / "_base", root, ignore=shutil.ignore_patterns("README.md"))
    for key, content in (overlay or {}).items():
        (root / key).write_text(content)
    lake, run = tmp_path / "lake", Run()
    run_pipeline(
        LocalSource(root),
        lake,
        run,
        _Log(),
        **(window or {"run_date": None, "full_refresh": True}),
    )
    return lake, run


def _read(lake: Path, table: str) -> duckdb.DuckDBPyRelation:
    """The published state of `table` (the run publishes, stage 6)."""
    return duckdb.sql(f"SELECT * FROM {Catalog(lake).relation(table)}")


def test_run_window_full_refresh_and_daily_lookback():
    assert len(run_window(None, True)) == 28
    assert run_window(date(2026, 1, 20), False) == [
        date(2026, 1, d) for d in (17, 18, 19, 20)
    ]
    assert run_window(date(2026, 1, 9), False) == [date(2026, 1, 8), date(2026, 1, 9)]
    assert run_window(date(2026, 3, 1), False) == []
    with pytest.raises(ValueError):
        run_window(None, False)


def test_backfill_window_is_exactly_the_range_clipped_to_the_study():
    # D-023 BF-02: no lookback before the start
    assert run_window(None, False, (date(2026, 1, 20), date(2026, 1, 22))) == [
        date(2026, 1, d) for d in (20, 21, 22)
    ]
    assert run_window(None, False, (date(2026, 1, 1), date(2026, 1, 9))) == [
        date(2026, 1, 8),
        date(2026, 1, 9),
    ]
    with pytest.raises(ValueError):
        run_window(None, False, (date(2026, 1, 22), date(2026, 1, 20)))


def test_catalog_staged_partitions_override_published(tmp_path):
    lake = tmp_path / "lake"
    lake.mkdir()
    (lake / "_manifest.json").write_text(
        json.dumps(
            {
                "tables": {
                    "t": {
                        "study_date=2026-01-08": "silver/t/old.parquet",
                        "study_date=2026-01-09": "silver/t/keep.parquet",
                    }
                }
            }
        )
    )
    cat = Catalog(lake)
    cat.stage("t", "study_date=2026-01-08", lake / "silver/t/new.parquet")
    assert cat.current("t") == {
        "study_date=2026-01-08": "silver/t/new.parquet",
        "study_date=2026-01-09": "silver/t/keep.parquet",
    }


def test_silver_tables_have_the_d011_columns_and_expected_rows(tmp_path):
    lake, run = _lake(tmp_path)
    for table in SILVER_TABLES:
        rel = _read(lake, table)
        assert rel.columns == EXPECTED_COLUMNS[table], table
    assert _read(lake, "silver_minute").count("*").fetchone()[0] == 3 * 28 * 1440
    assert len(list((lake / "silver" / "silver_steps").glob("study_date=*"))) == 28
    run_ids = (
        _read(lake, "silver_steps").aggregate("list(DISTINCT run_id)").fetchone()[0]
    )
    assert run_ids == [run.run_id]


def test_sleep_session_metrics_follow_sl09(tmp_path):
    lake, _ = _lake(tmp_path)
    row = (
        _read(lake, "silver_sleep_session")
        .filter("participant_id = 'P001'")
        .project(
            "total_sleep_min, awake_min, round(deep_sleep_pct, 4), "
            "round(sleep_efficiency_pct, 4), reported_efficiency_pct, sleep_midpoint_min, "
            "sleep_onset_utc::VARCHAR"
        )
        .fetchone()
    )
    # base night: 23:00 → 06:00, stages 120 light / 60 deep / 60 rem / 180 light, 30 awake
    assert row == (420, 30, 14.2857, 93.3333, 93.3, 150, "2026-01-08 04:00:00")


def test_minutes_carry_their_sleep_stage_and_session(tmp_path):
    lake, _ = _lake(tmp_path)
    rows = dict(
        _read(lake, "silver_minute")
        .filter("participant_id = 'P001' AND study_date = DATE '2026-01-08'")
        .project(
            "strftime(ts_local, '%H:%M'), [sleep_stage, in_sleep_session::VARCHAR, "
            "sleep_date::VARCHAR]"
        )
        .fetchall()
    )
    assert rows["01:30"] == ["deep", "true", "2026-01-08"]
    assert rows["06:10"] == [
        "awake",
        "false",
        "2026-01-08",
    ]  # awake stage after sleep_end
    assert rows["12:00"] == [None, "false", None]


def test_xs06_flags_heart_rate_of_steps_per_hour_participants(tmp_path):
    steps = [
        {
            "timestamp": "2026-01-08T00:00:00",
            "steps": 120,
            "participant_id": "P001",
            "_unit": "steps_per_hour",
        }
    ]
    lake, _ = _lake(tmp_path, {"wearable_events/P001/steps.json": json.dumps(steps)})
    part = _read(lake, "silver_participants").filter("participant_id = 'P001'")
    assert part.project("steps_unit_per_hour").fetchone()[0] is True
    flags = (
        _read(lake, "silver_heart_rate")
        .filter("participant_id = 'P001'")
        .project("dq_flags")
        .fetchone()[0]
    )
    assert "XS-06" in flags


def test_xs02_flags_sessions_with_steps_during_sleep(tmp_path):
    steps = [
        {"timestamp": f"2026-01-08T01:{m:02d}:00", "steps": 5, "participant_id": "P001"}
        for m in range(30)
    ]
    lake, _ = _lake(tmp_path, {"wearable_events/P001/steps.json": json.dumps(steps)})
    flags = (
        _read(lake, "silver_sleep_session")
        .filter("participant_id = 'P001'")
        .project("dq_flags")
        .fetchone()[0]
    )
    assert "XS-02" in flags


def test_backfill_writes_its_range_in_one_published_run(tmp_path):
    lake, run = _lake(
        tmp_path,
        run_date=None,
        full_refresh=False,
        backfill=(date(2026, 1, 10), date(2026, 1, 12)),
    )
    days = sorted(
        p.name for p in (lake / "silver" / "silver_steps").glob("study_date=*")
    )
    assert days == [f"study_date=2026-01-{d}" for d in (10, 11, 12)]
    assert read_manifest(lake)["run_id"] == run.run_id


def test_daily_run_writes_only_its_window(tmp_path):
    lake, _ = _lake(tmp_path, run_date=date(2026, 1, 20), full_refresh=False)
    days = sorted(
        p.name for p in (lake / "silver" / "silver_steps").glob("study_date=*")
    )
    assert days == [f"study_date=2026-01-{d}" for d in (17, 18, 19, 20)]
    assert (
        len(list((lake / "silver" / "silver_participants").rglob("part.parquet"))) == 1
    )


def test_cli_requires_start_and_end_together():
    with pytest.raises(SystemExit):
        main(["run", "--start", "2026-01-10"])
    with pytest.raises(SystemExit):
        main(["run", "--start", "2026-01-10", "--run-date", "2026-01-11"])
