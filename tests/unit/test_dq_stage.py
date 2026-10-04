import json

import duckdb
import pytest

from pipeline.dq.context import DQError, work_db_path
from pipeline.dq.stage import run_dq
from pipeline.runtime import Run


def test_empty_lake_fails_with_fs01_and_still_writes_the_report(tmp_path, log):
    run, lake = Run(), tmp_path / "lake"
    with pytest.raises(DQError, match="FS-01"):
        run_dq(lake, run, log)
    report = json.loads(
        (lake / "dq" / "reports" / f"run_id={run.run_id}" / "report.json").read_text()
    )
    assert report["status"] == "failed"
    con = duckdb.connect(str(work_db_path(lake, run)), read_only=True)
    tables = {
        r[0]
        for r in con.execute(
            "SELECT table_name FROM information_schema.tables"
        ).fetchall()
    }
    assert {"bronze_steps", "w_steps", "dq_quarantine"} <= tables
