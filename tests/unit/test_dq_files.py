import json
import shutil
from pathlib import Path

import duckdb
import pytest

from pipeline.bronze.load import run_bronze
from pipeline.dq.context import DQContext
from pipeline.dq.files import file_checks
from pipeline.dq.stage import load_bronze
from pipeline.ingest.raw import ingest
from pipeline.ingest.sources import LocalSource
from pipeline.runtime import Run

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rules"
PARTICIPANTS = (
    "participant_id,device_id,age,height_cm,gender,chronotype,max_heart_rate\n"
    "P001,FBT-0001-9D79801C,38,183,male,B,167\n"
)
DEVICES = (
    "participant_id,device_id,wear_site,calibration_date,firmware_version,device_label\n"
    "P001,FBT-0001-9D79801C,wrist_dominant,2025-12-24,2.2.0,x\n"
)
SURVEY = (
    "participant_id,date,fatigue_score,stress_score,readiness_score,sleep_quality_score\n"
    "P001,2026-01-08,3,3,8,3\n"
)
STEPS = [{"timestamp": "2026-01-08T00:00:00", "steps": 0, "participant_id": "P001"}]
HR = [
    {"timestamp": "2026-01-08T00:00:00", "heart_rate_bpm": 60, "participant_id": "P001"}
]
SLEEP = [
    {
        "participant_id": "P001",
        "date": "2026-01-08",
        "sleep_onset": "a",
        "sleep_end": "b",
        "efficiency_pct": 90.0,
        "restlessness": 0.1,
        "stages": [],
    }
]


def _base() -> dict:
    return {
        "participants/participants.csv": PARTICIPANTS,
        "health_summaries/device_metadata.csv": DEVICES,
        "health_summaries/wellness_survey.csv": SURVEY,
        "wearable_events/P001/steps.json": json.dumps(STEPS),
        "wearable_events/P001/heart_rate.json": json.dumps(HR),
        "wearable_events/P001/sleep.json": json.dumps(SLEEP),
    }


class _Log:
    def info(self, *a, **k): ...
    def warning(self, *a, **k): ...
    def error(self, *a, **k): ...


def _run(tmp_path: Path, files: dict, copy: dict | None = None):
    root = tmp_path / "source"
    for key, content in files.items():
        (root / key).parent.mkdir(parents=True, exist_ok=True)
        (root / key).write_text(content) if isinstance(content, str) else (
            root / key
        ).write_bytes(content)
    for key, src in (copy or {}).items():
        (root / key).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, root / key)
    lake, run = tmp_path / "lake", Run()
    ingest(LocalSource(root), lake, run, _Log())
    run_bronze(lake, run, _Log())
    ctx = DQContext(lake, run, _Log())
    load_bronze(ctx)
    file_checks(ctx)
    return ctx


def _result(ctx, check_id, source=None):
    [r] = [
        r
        for r in ctx.results
        if r.check_id == check_id and (source is None or r.source == source)
    ]
    return r


def test_clean_dataset_has_no_file_violations(tmp_path):
    ctx = _run(tmp_path, _base())
    for cid in ("FS-01", "FS-02", "FS-03", "FS-04"):
        assert _result(ctx, cid).violations == 0, cid
    assert _result(ctx, "FS-02").rows_checked == 3


def test_fs01_missing_csv_and_fs02_missing_wearable_file(tmp_path):
    files = _base()
    del files["health_summaries/wellness_survey.csv"]
    del files["wearable_events/P001/heart_rate.json"]
    ctx = _run(tmp_path, files)
    assert _result(ctx, "FS-01").violations == 1
    assert _result(ctx, "FS-02").violations == 1


def test_fs03_unparseable_file_is_a_violation(tmp_path):
    files = _base() | {"wearable_events/P001/steps.json": "[{"}
    ctx = _run(tmp_path, files)
    assert _result(ctx, "FS-03").violations == 1


@pytest.mark.parametrize(
    ("records", "violations"),
    [
        # "steps" absent from every record → column missing (FC-01)
        ([{"timestamp": "t", "participant_id": "P001"}], 1),
        # absent from one record only → a NULL value, not an FS-04 violation
        (
            [
                {"timestamp": "t", "participant_id": "P001"},
                {"timestamp": "t", "participant_id": "P001", "steps": 1},
            ],
            0,
        ),
        # present with null everywhere → the key exists
        ([{"timestamp": "t", "participant_id": "P001", "steps": None}], 0),
    ],
)
def test_fs04_json_key_missing_means_absent_from_the_whole_file(
    tmp_path, records, violations
):
    files = _base() | {"wearable_events/P001/steps.json": json.dumps(records)}
    assert _result(_run(tmp_path, files), "FS-04").violations == violations


def test_fs04_csv_missing_header_column(tmp_path):
    files = _base() | {
        "participants/participants.csv": "participant_id,device_id\nP001,X\n"
    }
    assert _result(_run(tmp_path, files), "FS-04").violations == 5


def test_fs05_counts_records_with_undocumented_keys(tmp_path):
    steps = STEPS + [
        {"timestamp": "t", "steps": 1, "participant_id": "P001", "_unit": "x"}
    ]
    ctx = _run(
        tmp_path, _base() | {"wearable_events/P001/steps.json": json.dumps(steps)}
    )
    r = _result(ctx, "FS-05", "steps")
    assert (r.rows_checked, r.violations) == (2, 1)


def test_fs07_normalizes_text_and_counts_each_changed_value(tmp_path):
    files = {k: v for k, v in _base().items() if k != "participants/participants.csv"}
    ctx = _run(
        tmp_path,
        files,
        copy={"participants/participants.csv": FIXTURES / "FS-07" / "participants.csv"},
    )
    rows = ctx.con.execute(
        "SELECT participant_id, device_id, gender, chronotype FROM w_participants "
        "ORDER BY source_position"
    ).fetchall()
    assert rows == [
        ("P001", "FBT-0001-9D79801C", "male", "B"),
        ("P002", "FBT-0002-D11AD6BD", "female", "A"),
    ]
    r = _result(ctx, "FS-07", "participants")
    assert (r.violations, r.rows_changed) == (4, 4)
    # bronze keeps the original text for raw_record
    assert (
        ctx.con.execute(
            "SELECT participant_id FROM bronze_participants ORDER BY source_position"
        ).fetchone()[0]
        == "  p001 "
    )
    assert duckdb  # imported for parity with other dq tests
