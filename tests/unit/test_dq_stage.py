import json

import duckdb

from pipeline.dq.context import work_db_path
from pipeline.dq.stage import run_dq
from pipeline.runtime import Run


def test_stage_on_an_empty_lake_reports_and_creates_empty_bronze_tables(tmp_path, log):
    run = Run()
    report_dir = run_dq(tmp_path / "lake", run, log)
    report = json.loads((report_dir / "report.json").read_text())
    assert report["status"] == "succeeded"
    tables = (
        duckdb.connect(str(work_db_path(tmp_path / "lake", run)), read_only=True)
        .execute("SELECT table_name FROM information_schema.tables ORDER BY 1")
        .fetchall()
    )
    assert ("bronze_steps",) in tables and ("dq_quarantine",) in tables
