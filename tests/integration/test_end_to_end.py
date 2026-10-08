"""
End-to-end runs of the CLI on the fixture dataset `tests/fixtures/e2e/source` (D-007 A-28, D-024):
full refresh → daily run → backfill, and the OUT-05 idempotency test (two runs on the same input
give identical row counts and checksums).
"""

import json
from collections import Counter
from pathlib import Path

import duckdb
import pytest

from pipeline.cli import main
from pipeline.lake.catalog import Catalog, create_views, read_manifest
from pipeline.lake.lock import acquire, lock_path
from pipeline.runtime import Run

SOURCE = Path(__file__).resolve().parents[1] / "fixtures" / "e2e" / "source"
# OUT-05: columns that differ between runs by construction (which run wrote the row, when a
# snapshot was frozen); everything else must be identical.
RUN_SPECIFIC = ("run_id", "frozen_at")

# Every check with a non-zero count on the e2e dataset: (check, source) → (violations, changed,
# quarantined). The injected defects (see generate.py) and their expected side effects.
EXPECTED = {
    ("PAR-02", "participants"): (1, 1, 0),  # P002 twice
    ("PAR-11", "participants"): (1, 0, 0),  # 4 participants, 50 expected
    ("SUR-01", "wellness_survey"): (1, 0, 1),  # P999
    ("SLP-11", "sleep"): (1, 1, 0),  # restlessness 1.5
    ("FS-05", "steps"): (4440, 0, 0),  # the extra `_unit` field of P003
    ("STP-08", "steps"): (1, 0, 1),  # 5,000 steps
    ("STP-11", "steps"): (4440, 4440, 0),  # P003 steps per hour
    ("STP-10", "steps"): (104, 0, 0),  # days with 60 of 1,440 minutes
    ("HR-07", "heart_rate"): (1, 1, 0),  # conflicting duplicate minute
    ("HR-11", "heart_rate"): (30, 0, 30),  # stuck sensor
    ("HR-12", "heart_rate"): (104, 0, 0),
    ("XS-01", "cross_source"): (31, 0, 0),  # the 31 minutes quarantined in one source
    ("XS-06", "cross_source"): (
        4440,
        0,
        0,
    ),  # heart rate of the steps-per-hour participant
}


def _run(lake: Path, *window: str) -> int:
    return main(["run", *window, "--source", str(SOURCE), "--lake", str(lake)])


def _report(lake: Path) -> dict:
    run_id = read_manifest(lake)["run_id"]
    return json.loads(
        (lake / "dq" / "reports" / f"run_id={run_id}" / "report.json").read_text()
    )


def _sql(lake: Path, sql: str):
    """`sql` with `{table}` placeholders resolved through the published manifest."""
    catalog = Catalog(lake)
    tables = {t: catalog.relation(t) for t in read_manifest(lake)["tables"]}
    return duckdb.sql(sql.format(**tables)).fetchall()


@pytest.fixture(scope="module")
def lake(tmp_path_factory) -> Path:
    lake = tmp_path_factory.mktemp("e2e") / "lake"
    assert _run(lake, "--full-refresh") == 0
    return lake


def test_report_counts_exactly_the_injected_defects(lake):
    report = _report(lake)
    assert report["status"] == "succeeded"
    counted = {
        (c["check_id"], c["source"]): (
            c["violations"],
            c["rows_changed"],
            c["rows_quarantined"],
        )
        for c in report["checks"]
        if c["status"] == "run"
        and (c["violations"] or c["rows_changed"] or c["rows_quarantined"])
    }
    assert counted == EXPECTED
    assert report["rows_removed_by_cleaning"]["participants"] == 1
    assert report["rows_removed_by_cleaning"]["heart_rate"] == 1


def test_output_invariants_ran_and_hold(lake):
    out = [
        c
        for c in _report(lake)["checks"]
        if c["check_id"] in ("OUT-01", "OUT-02", "OUT-03", "OUT-04")
    ]
    assert {c["check_id"] for c in out} == {"OUT-01", "OUT-02", "OUT-03", "OUT-04"}
    assert all(c["status"] == "run" and c["violations"] == 0 for c in out)


def test_gold_marts(lake):
    assert _sql(lake, "SELECT count(*) FROM {gold_daily_participant}") == [(4 * 28,)]
    assert _sql(lake, "SELECT count(*) FROM {gold_weekly_participant}") == [(4 * 4,)]
    assert _sql(lake, "SELECT count(*) FROM {gold_participant}") == [(4,)]
    # PF-04: P003 (steps per hour) is left out of resting_hr, cohort B keeps P004 only
    assert _sql(
        lake,
        "SELECT n_a, n_b, n_participants_excluded FROM {gold_chronotype_comparison} "
        "WHERE metric = 'resting_hr'",
    ) == [(2, 1, 1)]
    # the restlessness defect stays a flag: the session is kept
    assert _sql(lake, "SELECT count(*) FROM {silver_sleep_session}") == [(4 * 28,)]


def test_daily_run_and_backfill_replace_only_their_partitions(lake):
    full = read_manifest(lake)["run_id"]
    assert _run(lake, "--run-date", "2026-01-20") == 0
    daily = read_manifest(lake)
    assert daily["previous_run_id"] == full
    by_run = Counter(
        p.split("run_id=")[1].split("/")[0]
        for p in daily["tables"]["silver_steps"].values()
    )
    assert by_run == {full: 24, daily["run_id"]: 4}

    assert _run(lake, "--start", "2026-01-08", "--end", "2026-01-09") == 0
    backfill = read_manifest(lake)
    by_run = Counter(
        p.split("run_id=")[1].split("/")[0]
        for p in backfill["tables"]["silver_steps"].values()
    )
    assert by_run == {full: 22, daily["run_id"]: 4, backfill["run_id"]: 2}


def _content_checksums(lake: Path) -> dict[str, tuple[int, int]]:
    """Per published table: row count and an order-independent checksum of its content."""
    out = {}
    catalog = Catalog(lake)
    for table in read_manifest(lake)["tables"]:
        rel = catalog.relation(table)
        cols = ", ".join(
            c
            for c in duckdb.sql(f"SELECT * FROM {rel}").columns
            if c not in RUN_SPECIFIC
        )
        out[table] = duckdb.sql(
            f"SELECT count(*), bit_xor(hash(({cols}))) FROM {rel}"
        ).fetchone()
    return out


def test_out05_two_runs_on_the_same_input_are_identical(tmp_path):
    lake = tmp_path / "lake"
    assert _run(lake, "--full-refresh") == 0
    first = _content_checksums(lake)
    weekly = read_manifest(lake)["tables"]["gold_weekly_participant"]
    assert _run(lake, "--full-refresh") == 0
    assert _content_checksums(lake) == first
    assert read_manifest(lake)["tables"]["gold_weekly_participant"] == weekly


def test_a_second_writer_fails_while_the_lake_is_locked(tmp_path):
    # D-026 AU-01: the run lock refuses a concurrent writer before it writes anything
    lake = tmp_path / "lake"
    assert _run(lake, "--full-refresh") == 0
    published = read_manifest(lake)["run_id"]
    acquire(lake, Run(), None)  # another run holds the lock
    assert _run(lake, "--run-date", "2026-01-20") == 1
    assert main(["rollback", published, "--lake", str(lake)]) == 1
    assert read_manifest(lake)["run_id"] == published
    assert main(["unlock", "--lake", str(lake)]) == 0
    assert _run(lake, "--run-date", "2026-01-20") == 0
    assert not lock_path(lake).exists()


def test_query_command_reads_the_published_gold(lake, capsys):
    sql = (
        Path(__file__).resolve().parents[2]
        / "sql"
        / "gold"
        / "chronotype_comparison.sql"
    )
    assert main(["query", str(sql), "--lake", str(lake)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].startswith("| metric | n_a |")
    assert len(lines) == 2 + 10  # header, separator, one row per gold metric


def test_deliverable_query_reproduces_the_materialized_comparison(lake):
    # D-026 AU-09: the SQL over gold_daily_participant + gold_participant gives the same
    # numbers as gold_chronotype_comparison (rounded as the query displays them)
    sql = (
        Path(__file__).resolve().parents[2]
        / "sql"
        / "gold"
        / "chronotype_comparison.sql"
    )
    con = duckdb.connect()
    create_views(con, lake)
    query = con.sql(sql.read_text(encoding="utf-8")).fetchall()
    table = con.sql(
        """SELECT metric, n_a, round(mean_a, 2), round(median_a, 2), round(sd_a, 2), n_b,
                  round(mean_b, 2), round(median_b, 2), round(sd_b, 2),
                  round(diff_mean_b_minus_a, 2), round(diff_median_b_minus_a, 2),
                  n_participants_excluded
           FROM gold_chronotype_comparison"""
    ).fetchall()
    assert sorted(query) == sorted(table)
