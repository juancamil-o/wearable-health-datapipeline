import json
from datetime import timedelta
from pathlib import Path

import duckdb
import pytest

from pipeline.bronze.load import (
    bronze_relation,
    current_raw,
    parse_error_path,
    run_bronze,
    table_for,
)
from pipeline.ingest.raw import ingest
from pipeline.ingest.sources import LocalSource
from pipeline.runtime import Run

PARTICIPANTS = (
    "participant_id,device_id,age,height_cm,gender,chronotype,max_heart_rate\n"
    "P001,FBT-0001-9D79801C,38,183,male,B,167\n"
    "P002,FBT-0002-D11AD6BD,31,181,male,A,199\n"
)
STEPS = [
    {"timestamp": "2026-01-08T00:00:00", "steps": 0, "participant_id": "P001"},
    {
        "timestamp": "2026-01-08T00:01:00",
        "steps": 12,
        "participant_id": "P001",
        "_unit": "steps_per_hour",
    },
]
SLEEP = [
    {
        "participant_id": "P001",
        "date": "2026-01-08",
        "sleep_onset": "2026-01-07T22:54:29.000",
        "sleep_end": "2026-01-08T07:04:29.000",
        "efficiency_pct": 100.0,
        "restlessness": 0.077604,
        "stages": [
            {"stage": "light", "start_time": "a", "end_time": "b", "duration_min": 1}
        ],
    }
]


def _lake(tmp_path: Path, files: dict[str, bytes | str], run: Run | None = None):
    root = tmp_path / "source"
    for key, content in files.items():
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
    lake = tmp_path / "lake"
    ingest(LocalSource(root), lake, run or Run(), _NullLog())
    return root, lake


class _NullLog:
    def info(self, *a, **k): ...
    def warning(self, *a, **k): ...
    def error(self, *a, **k): ...


def _rows(lake: Path, table: str) -> list[dict]:
    con = duckdb.connect()
    cur = con.execute(
        f"SELECT * FROM {bronze_relation(lake, table)} "
        "ORDER BY source_file, source_position"
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def test_contract_patterns_map_source_keys_to_tables():
    assert table_for("participants/participants.csv") == "bronze_participants"
    assert table_for("wearable_events/P001/heart_rate.json") == "bronze_heart_rate"
    assert table_for("data_dictionary.md") is None


def test_csv_rows_keep_text_values_and_file_line_numbers(tmp_path, run):
    _, lake = _lake(tmp_path, {"participants/participants.csv": PARTICIPANTS})
    run_bronze(lake, run, _NullLog())
    rows = _rows(lake, "bronze_participants")
    assert [r["source_position"] for r in rows] == [2, 3]
    assert rows[0]["age"] == "38" and rows[1]["chronotype"] == "A"
    assert rows[0]["extra_fields"] is None
    assert rows[0]["source_file"].startswith("raw/ingest_date=")
    assert rows[0]["run_id"] == run.run_id


def test_csv_bom_missing_extra_and_overflow_fields(tmp_path, run):
    text = "﻿participant_id,device_id,age,height_cm,gender,chronotype,note\nP001,D,38,183,male,B,hi,SURPLUS\n"
    _, lake = _lake(tmp_path, {"participants/participants.csv": text})
    run_bronze(lake, run, _NullLog())
    [row] = _rows(lake, "bronze_participants")
    assert row["participant_id"] == "P001"  # BOM did not hide the first column
    assert row["max_heart_rate"] is None  # documented column missing from the file
    assert json.loads(row["extra_fields"]) == {"note": "hi", "_overflow": ["SURPLUS"]}


def test_json_rows_keep_array_index_extra_keys_and_canonical_numbers(tmp_path, run):
    files = {
        "wearable_events/P001/steps.json": json.dumps(STEPS),
        "wearable_events/P001/sleep.json": json.dumps(SLEEP),
    }
    _, lake = _lake(tmp_path, files)
    run_bronze(lake, run, _NullLog())

    steps = _rows(lake, "bronze_steps")
    assert [r["source_position"] for r in steps] == [0, 1]
    assert steps[1]["steps"] == "12"
    assert steps[0]["extra_fields"] is None
    assert json.loads(steps[1]["extra_fields"]) == {"_unit": "steps_per_hour"}

    [sleep] = _rows(lake, "bronze_sleep")
    assert sleep["efficiency_pct"] == "100.0" and sleep["restlessness"] == "0.077604"
    assert json.loads(sleep["stages"])[0]["duration_min"] == 1


def test_unchanged_raw_copy_reuses_its_partition(tmp_path):
    first = Run()
    root, lake = _lake(
        tmp_path, {"wearable_events/P001/steps.json": json.dumps(STEPS)}, first
    )
    run_bronze(lake, first, _NullLog())
    second = Run(started_at=first.started_at + timedelta(seconds=1))
    ingest(LocalSource(root), lake, second, _NullLog())

    result = run_bronze(lake, second, _NullLog())

    assert (result.built, result.reused) == (0, 1)
    assert _rows(lake, "bronze_steps")[0]["run_id"] == first.run_id


def test_new_raw_version_builds_a_new_partition_and_becomes_current(tmp_path):
    first = Run()
    root, lake = _lake(
        tmp_path, {"wearable_events/P001/steps.json": json.dumps(STEPS)}, first
    )
    run_bronze(lake, first, _NullLog())
    (root / "wearable_events/P001/steps.json").write_text(json.dumps(STEPS[:1]))
    second = Run(started_at=first.started_at + timedelta(seconds=1))
    ingest(LocalSource(root), lake, second, _NullLog())

    result = run_bronze(lake, second, _NullLog())

    assert (result.built, result.reused) == (1, 0)
    rows = _rows(lake, "bronze_steps")
    assert len(rows) == 1 and second.run_id in rows[0]["source_file"]


def test_non_contract_files_stay_in_raw_only(tmp_path, run):
    _, lake = _lake(tmp_path, {"data_dictionary.md": "# d", "notes/x.csv": "a\n1\n"})
    result = run_bronze(lake, run, _NullLog())
    assert (result.built, result.reused) == (0, 0)
    assert len(current_raw(lake)) == 2
    assert not (lake / "bronze").exists()


@pytest.mark.parametrize(
    ("key", "content"),
    [
        ("wearable_events/P001/steps.json", "[{"),
        ("wearable_events/P001/steps.json", '{"a": 1}'),
        ("wearable_events/P001/steps.json", b"\xff\xfe"),
        ("participants/participants.csv", b"\xff\xfeid\n"),
    ],
)
def test_unparseable_file_is_recorded_and_skipped(tmp_path, run, key, content):
    files = {key: content, "wearable_events/P002/steps.json": json.dumps(STEPS)}
    _, lake = _lake(tmp_path, files)
    result = run_bronze(lake, run, _NullLog())
    assert result.built == 1 and len(result.parse_errors) == 1
    error = json.loads(parse_error_path(lake, result.parse_errors[0]).read_text())
    assert error["source_key"] == key and error["error"].startswith("FS-03")
