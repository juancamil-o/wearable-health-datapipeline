import json

import duckdb
import pytest

from pipeline.dq.context import DQContext, DQError


@pytest.fixture
def ctx(tmp_path, run, log):
    c = DQContext(tmp_path / "lake", run, log)
    c.con.execute("""CREATE TABLE bronze_x AS SELECT * FROM (VALUES
        ('a', '1', 'f.json', 0), ('b', '2', 'f.json', 1), ('c', '3', 'f.json', 2))
        t(k, v, source_file, source_position)""")
    c.con.execute("""CREATE TABLE clean_x AS SELECT k, v::INT AS v, source_file,
        source_position, []::VARCHAR[] AS dq_flags FROM bronze_x""")
    yield c
    c.con.close()


def test_quarantine_moves_rows_and_keeps_the_bronze_record(ctx):
    moved = ctx.quarantine(
        "STP-07", "steps", "clean_x", "v = 2", "bronze_x", "below min"
    )
    assert moved == 1
    assert ctx.con.execute("SELECT list(k ORDER BY k) FROM clean_x").fetchone()[0] == [
        "a",
        "c",
    ]
    row = ctx.con.execute(
        "SELECT source, source_position, check_id, reason, raw_record, "
        "run_id FROM dq_quarantine"
    ).fetchone()
    assert row[:4] == ("steps", 1, "STP-07", "below min")
    assert json.loads(row[4])["v"] == "2"  # bronze text value
    assert row[5] == ctx.run.run_id


def test_flag_appends_the_check_id(ctx):
    assert ctx.flag("clean_x", "v >= 2", "STP-09") == 2
    flags = ctx.con.execute("SELECT list(dq_flags ORDER BY k) FROM clean_x").fetchone()[
        0
    ]
    assert flags == [[], ["STP-09"], ["STP-09"]]


def test_unknown_or_test_only_checks_are_rejected(ctx):
    with pytest.raises(KeyError):
        ctx.record("ZZ-99", "x", rows_checked=1, violations=0)
    with pytest.raises(ValueError):
        ctx.record("OUT-05", "output", rows_checked=1, violations=0)


@pytest.mark.parametrize(("quarantined", "escalated"), [(0, False), (1, True)])
def test_xs05_escalates_when_the_file_rate_exceeds_the_max(ctx, quarantined, escalated):
    if quarantined:  # 1 of 3 rows = 33 % > 5 %
        ctx.quarantine("STP-07", "steps", "clean_x", "v = 2", "bronze_x", "x")
    result = ctx.escalate_quarantine_rates(["bronze_x"])
    assert (result.violations > 0, result.escalated) == (escalated, escalated)


def test_xs05_does_not_count_stuck_sensor_quarantines(ctx):
    # D-026 AU-03: 2 of 3 rows quarantined by HR-11 (a device failure) do not escalate...
    ctx.quarantine("HR-11", "heart_rate", "clean_x", "v >= 2", "bronze_x", "stuck")
    result = ctx.escalate_quarantine_rates(["bronze_x"])
    assert (result.violations, result.escalated, result.metric_value) == (0, False, 0.0)
    # ...while any other quarantine reason still does
    ctx.quarantine("HR-08", "heart_rate", "clean_x", "v = 1", "bronze_x", "range")
    assert ctx.escalate_quarantine_rates(["bronze_x"]).escalated


def test_finalize_writes_results_quarantine_and_report_listing_every_check(ctx):
    ctx.record("STP-09", "steps", rows_checked=3, violations=0)
    report_dir = ctx.finalize()
    lake = ctx.lake
    results = duckdb.execute(
        "SELECT check_id, violations FROM read_parquet(?)",
        [str(lake / "dq" / "dq_results" / f"run_id={ctx.run.run_id}.parquet")],
    ).fetchall()
    assert results == [("STP-09", 0)]
    report = json.loads((report_dir / "report.json").read_text())
    statuses = {r["check_id"]: r["status"] for r in report["checks"]}
    assert statuses["STP-09"] == "run" and statuses["SLP-12"] == "not run"
    assert "OUT-05" not in statuses  # CI test, not a runtime check
    assert (report_dir / "report.md").read_text().startswith("# Data-quality report")


def test_error_violation_fails_the_run_after_writing_the_report(ctx):
    ctx.record("FS-01", "files", rows_checked=3, violations=1)
    with pytest.raises(DQError, match="FS-01"):
        ctx.finalize()
    report = json.loads(
        (
            ctx.lake / "dq" / "reports" / f"run_id={ctx.run.run_id}" / "report.json"
        ).read_text()
    )
    assert report["status"] == "failed"
