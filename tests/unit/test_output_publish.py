import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from pipeline.config import MANIFEST_FILE, MANIFEST_HISTORY_SUBDIR, WORK_SUBDIR
from pipeline.dq.context import DQContext, DQError, work_db_path
from pipeline.dq.output import RECONCILED, output_invariants
from pipeline.ingest.sources import LocalSource
from pipeline.lake.catalog import Catalog, read_manifest
from pipeline.publish.manifest import (
    PublishConflict,
    RollbackError,
    apply_retention,
    publish,
    rollback,
)
from pipeline.run import run_pipeline
from pipeline.runtime import Run

RULES = Path(__file__).resolve().parents[1] / "fixtures" / "rules"


class _Log:
    def info(self, *a, **k): ...
    def warning(self, *a, **k): ...
    def error(self, *a, **k): ...


# --- output invariants ----------------------------------------------------------------


@pytest.fixture
def ctx(tmp_path, run, log):
    c = DQContext(tmp_path / "lake", run, log)
    for (
        bronze,
        cleaned,
    ) in RECONCILED.values():  # 1 bronze row → 1 silver row per source
        c.con.execute(f"CREATE TABLE {bronze} AS SELECT 'f' AS source_file, 0 AS pos")
        c.con.execute(f"CREATE TABLE {cleaned} AS SELECT 'f' AS source_file, 0 AS pos")
    yield c
    c.con.close()


def _stage(catalog: Catalog, table: str, sql: str) -> None:
    path = catalog.lake / "silver" / table / "part.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    duckdb.sql(sql).write_parquet(str(path))
    catalog.stage(table, "", path)


def _violations(ctx: DQContext, check_id: str) -> dict[str, int]:
    return {r.source: r.violations for r in ctx.results if r.check_id == check_id}


def test_out01_to_out03_detect_duplicate_null_and_orphan_keys(ctx):
    catalog = Catalog(ctx.lake)
    _stage(catalog, "silver_participants", "SELECT 'P001' AS participant_id")
    _stage(
        catalog,
        "silver_wellness_survey",
        """SELECT * FROM (VALUES ('P001', DATE '2026-01-08'), ('P001', DATE '2026-01-08'),
                                 ('P001', NULL), ('P999', DATE '2026-01-09'))
           t(participant_id, date)""",
    )
    output_invariants(ctx, catalog)
    assert _violations(ctx, "OUT-01") == {
        "silver_participants": 0,
        "silver_wellness_survey": 1,
    }
    assert _violations(ctx, "OUT-02")["silver_wellness_survey"] == 1
    assert _violations(ctx, "OUT-03") == {"silver_wellness_survey": 1}
    assert {r.check_id for r in ctx.errors()} == {"OUT-01", "OUT-02", "OUT-03"}


def test_out04_reconciles_bronze_with_silver_quarantine_and_removed(ctx):
    catalog = Catalog(ctx.lake)
    _stage(catalog, "silver_participants", "SELECT 'P001' AS participant_id")
    ctx.con.execute("INSERT INTO bronze_steps VALUES ('f', 1), ('f', 2), ('f', 3)")
    ctx.con.execute(
        "INSERT INTO dq_quarantine (source, source_file, source_position, check_id) "
        "VALUES ('steps', 'f', 1, 'STP-07')"
    )
    ctx.note_removed(
        "steps", 1
    )  # 4 bronze = 1 silver + 1 quarantined + 1 removed + gap 1
    output_invariants(ctx, catalog)
    gaps = {r.source: r.metric_value for r in ctx.results if r.check_id == "OUT-04"}
    assert gaps["steps"] == 1 and gaps["heart_rate"] == 0
    assert [(r.check_id, r.source) for r in ctx.errors()] == [("OUT-04", "steps")]


# --- publish and retention ------------------------------------------------------------


def _touch(lake: Path, rel: str) -> str:
    (lake / rel).parent.mkdir(parents=True, exist_ok=True)
    (lake / rel).write_bytes(b"")
    return rel


def test_publish_replaces_the_manifest_keeps_history_and_rolls_back(tmp_path):
    lake = tmp_path / "lake"
    for name in ("a", "b", "c"):
        _touch(lake, f"silver/t/{name}.parquet")
    first, second = Run(), Run()
    cat = Catalog(lake)
    cat.stage("t", "study_date=2026-01-08", lake / "silver/t/a.parquet")
    cat.stage("t", "study_date=2026-01-09", lake / "silver/t/b.parquet")
    publish(cat, first, _Log())
    cat = Catalog(lake)
    cat.stage("t", "study_date=2026-01-09", lake / "silver/t/c.parquet")
    publish(cat, second, _Log())

    manifest = read_manifest(lake)
    assert manifest["run_id"] == second.run_id
    assert manifest["previous_run_id"] == first.run_id
    assert manifest["tables"]["t"] == {
        "study_date=2026-01-08": "silver/t/a.parquet",
        "study_date=2026-01-09": "silver/t/c.parquet",
    }
    history = {p.name for p in (lake / MANIFEST_HISTORY_SUBDIR).iterdir()}
    assert history == {f"run_id={r.run_id}.json" for r in (first, second)}
    assert not list(lake.glob(".*.tmp"))  # the temporary file was renamed away

    rollback(lake, first.run_id)
    assert read_manifest(lake)["tables"]["t"]["study_date=2026-01-09"] == (
        "silver/t/b.parquet"
    )


def test_publish_refuses_a_manifest_changed_by_another_run(tmp_path):
    # D-026 AU-01: two runs read the same manifest; the second to publish would undo the first
    lake = tmp_path / "lake"
    slow, fast = Catalog(lake), Catalog(lake)
    fast.stage("t", "study_date=2026-01-15", lake / "silver/t/fast.parquet")
    publish(fast, Run(), _Log())
    slow.stage("t", "study_date=2026-01-30", lake / "silver/t/slow.parquet")
    assert slow.manifest_changed()
    with pytest.raises(PublishConflict):
        publish(slow, Run(), _Log())
    assert read_manifest(lake)["tables"]["t"] == {
        "study_date=2026-01-15": "silver/t/fast.parquet"
    }


def test_rollback_refuses_unknown_runs_and_deleted_partitions(tmp_path):
    # D-026 AU-10
    lake = tmp_path / "lake"
    with pytest.raises(RollbackError, match="no published manifest"):
        rollback(lake, "20260101T000000Z-00000000")
    first, second = Run(), Run()
    cat = Catalog(lake)
    cat.stage("t", "", lake / _touch(lake, "silver/t/old.parquet"))
    publish(cat, first, _Log())
    cat = Catalog(lake)
    cat.stage("t", "", lake / _touch(lake, "silver/t/new.parquet"))
    publish(cat, second, _Log())
    (lake / "silver/t/old.parquet").unlink()  # as retention would
    with pytest.raises(RollbackError, match="no longer exist"):
        rollback(lake, first.run_id)
    assert read_manifest(lake)["run_id"] == second.run_id


def test_retention_deletes_only_old_unreferenced_files(tmp_path):
    lake = tmp_path / "lake"
    old, recent = "20260101T000000Z-00000000", "20260301T000000Z-00000000"
    kept_ref = _touch(lake, f"silver/t/study_date=2026-01-08/run_id={old}/part.parquet")
    stale = _touch(lake, f"silver/t/study_date=2026-01-09/run_id={old}/part.parquet")
    fresh = _touch(lake, f"gold/g/run_id={recent}/part.parquet")
    weekly = _touch(
        lake, "gold/gold_weekly_participant/study_week=1/snapshot_version=1/p.parquet"
    )
    old_db = _touch(lake, f"{WORK_SUBDIR}/run_id={old}.duckdb")
    (lake / MANIFEST_FILE).write_text(json.dumps({"tables": {"t": {"d": kept_ref}}}))

    deleted = apply_retention(lake, datetime(2026, 3, 10, tzinfo=UTC), _Log())
    assert deleted == {"partitions": 1, "work_databases": 1}
    assert not (lake / stale).exists() and not (lake / stale).parent.exists()
    assert not (lake / old_db).exists()
    for rel in (kept_ref, fresh, weekly):
        assert (lake / rel).exists(), rel


# --- run: publish, no publish on ERROR, idempotency -----------------------------------


def _source(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    if not root.exists():
        shutil.copytree(
            RULES / "_base", root, ignore=shutil.ignore_patterns("README.md")
        )
    return root


def _run(tmp_path: Path, **kw) -> Run:
    run = Run()
    run_pipeline(
        LocalSource(_source(tmp_path)),
        tmp_path / "lake",
        run,
        _Log(),
        run_date=None,
        full_refresh=True,
        **kw,
    )
    return run


def test_run_publishes_every_table_and_removes_its_work_database(tmp_path):
    run = _run(tmp_path)
    lake = tmp_path / "lake"
    manifest = read_manifest(lake)
    assert manifest["run_id"] == run.run_id
    assert len(manifest["tables"]) == 12
    assert len(manifest["tables"]["silver_steps"]) == 28
    assert not work_db_path(lake, run).exists()
    report = json.loads(
        next(
            (lake / "dq" / "reports").glob(f"run_id={run.run_id}/report.json")
        ).read_text()
    )
    out = [c for c in report["checks"] if c["check_id"].startswith("OUT-0")]
    assert out and all(c["status"] == "run" and not c["violations"] for c in out)


def test_until_gold_builds_but_does_not_publish(tmp_path):
    run = _run(tmp_path, until="gold")
    lake = tmp_path / "lake"
    assert not (lake / MANIFEST_FILE).exists()
    assert work_db_path(lake, run).exists()


def test_error_publishes_nothing(tmp_path):
    (_source(tmp_path) / "participants" / "participants.csv").unlink()  # FS-01 ERROR
    with pytest.raises(DQError):
        _run(tmp_path)
    assert not (tmp_path / "lake" / MANIFEST_FILE).exists()
