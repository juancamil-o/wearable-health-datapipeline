"""
Data-quality context of one run (DECISIONS.md D-002, D-004 A-07, D-006 A-21, D-014).

`DQContext` owns the run's work database (`data/lake/_work/run_id=<id>.duckdb`, DQ-01) and the
check bookkeeping every cleaning module uses:
  - `record(...)`      one `dq_results` row per check and source (0 violations recorded too);
  - `quarantine(...)`  move rows out of a work table into `dq_quarantine`, with the bronze record
                       as `raw_record` (joined back through `source_file` + `source_position`);
  - `flag(...)`        append a check ID to the `dq_flags` list of matching rows;
  - `escalate_quarantine_rates()`  XS-05: a source file whose quarantine rate exceeds
                       `QUARANTINE_RATE_MAX` escalates to ERROR (D-002 rule 2); quarantines of
                       `QUARANTINE_RATE_EXCLUDED_CHECKS` do not count (D-026 AU-03);
  - `finalize()`       write dq_results, dq_quarantine and the report; raise `DQError` if any ERROR
                       check has violations — after writing, so the report exists (D-002).
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from pipeline.config import (
    DQ_LAYER,
    QUARANTINE_RATE_EXCLUDED_CHECKS,
    QUARANTINE_RATE_MAX,
    WORK_SUBDIR,
)
from pipeline.dq.catalog import check
from pipeline.dq.report import write_report
from pipeline.runtime import Run

QUARANTINE_COLUMNS = {  # D-011 dq_quarantine
    "source": "VARCHAR",
    "source_file": "VARCHAR",
    "source_position": "INTEGER",
    "check_id": "VARCHAR",
    "reason": "VARCHAR",
    "raw_record": "VARCHAR",
    "run_id": "VARCHAR",
    "quarantined_at": "TIMESTAMP",
}
RESULT_COLUMNS = {  # D-011 dq_results
    "run_id": "VARCHAR",
    "run_started_at": "TIMESTAMP",
    "check_id": "VARCHAR",
    "source": "VARCHAR",
    "severity": "VARCHAR",
    "report_only": "BOOLEAN",
    "rows_checked": "BIGINT",
    "violations": "BIGINT",
    "rows_changed": "BIGINT",
    "rows_quarantined": "BIGINT",
    "metric_value": "DOUBLE",
    "escalated": "BOOLEAN",
}


class DQError(Exception):
    """At least one ERROR check had violations: the run fails and publishes nothing."""


@dataclass
class Result:
    check_id: str
    source: str
    rows_checked: int
    violations: int
    rows_changed: int = 0
    rows_quarantined: int = 0
    metric_value: float | None = None
    escalated: bool = False


def work_db_path(lake: Path, run: Run) -> Path:
    return Path(lake) / WORK_SUBDIR / f"run_id={run.run_id}.duckdb"


class DQContext:
    def __init__(self, lake: Path, run: Run, log):
        self.lake, self.run, self.log = Path(lake), run, log
        path = work_db_path(self.lake, run)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(path))
        cols = ", ".join(f"{c} {t}" for c, t in QUARANTINE_COLUMNS.items())
        self.con.execute(f"CREATE TABLE IF NOT EXISTS dq_quarantine ({cols})")
        self.results: list[Result] = []
        # Rows removed by cleaning (exact / superseded duplicates, PF-09), per source:
        # the "removed by cleaning" term of the OUT-04 reconciliation.
        self.removed: dict[str, int] = {}

    # --- bookkeeping -----------------------------------------------------------------

    def record(
        self,
        check_id: str,
        source: str,
        *,
        rows_checked: int,
        violations: int,
        rows_changed: int = 0,
        rows_quarantined: int = 0,
        metric_value: float | None = None,
        escalated: bool = False,
    ) -> Result:
        """Record a check result. A second record for the same (check, source) is added to
        the first, so dq_results keeps one row per check and source (D-011 PK)."""
        c = check(check_id)
        if c.stage == "test":
            raise ValueError(f"{check_id} is a CI test, not a runtime check")
        existing = next(
            (r for r in self.results if (r.check_id, r.source) == (check_id, source)),
            None,
        )
        if existing:
            existing.rows_checked += int(rows_checked)
            existing.violations += int(violations)
            existing.rows_changed += int(rows_changed)
            existing.rows_quarantined += int(rows_quarantined)
            if metric_value is not None:
                existing.metric_value = metric_value
            existing.escalated = existing.escalated or escalated
            result = existing
        else:
            result = Result(
                check_id,
                source,
                int(rows_checked),
                int(violations),
                int(rows_changed),
                int(rows_quarantined),
                metric_value,
                escalated,
            )
            self.results.append(result)
        if violations:
            self.log.info(
                "check violations",
                fields={
                    "check_id": check_id,
                    "source": source,
                    "violations": int(violations),
                    "rows_changed": int(rows_changed),
                    "rows_quarantined": int(rows_quarantined),
                },
            )
        return result

    def quarantine(
        self,
        check_id: str,
        source: str,
        table: str,
        where: str,
        bronze_table: str,
        reason: str,
    ) -> int:
        """Move the rows of work table `table` matching SQL `where` to dq_quarantine.
        `bronze_table` (in the work db) provides `raw_record` for each moved row."""
        moved = self.con.execute(
            f"SELECT count(*) FROM {table} WHERE {where}"
        ).fetchone()[0]
        if not moved:
            return 0
        self.con.execute(
            f"""
            INSERT INTO dq_quarantine
            SELECT ?, t.source_file, t.source_position, ?, ?,
                   to_json(b)::VARCHAR, ?, ?::TIMESTAMP
            FROM (SELECT source_file, source_position FROM {table} WHERE {where}) t
            LEFT JOIN {bronze_table} b USING (source_file, source_position)
            """,
            [source, check_id, reason, self.run.run_id, _now()],
        )
        self.con.execute(f"DELETE FROM {table} WHERE {where}")
        return moved

    def flag(self, table: str, where: str, check_id: str) -> int:
        """Append `check_id` to `dq_flags` of the rows matching `where`; return the count."""
        check(check_id)
        n = self.con.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[
            0
        ]
        if n:
            self.con.execute(
                f"UPDATE {table} SET dq_flags = list_append(dq_flags, ?) WHERE {where}",
                [check_id],
            )
        return n

    def null_and_flag(self, table: str, column: str, where: str, check_id: str) -> int:
        """Set `column` to NULL and flag `check_id` on the rows matching `where` (dimension
        fields, D-002 rule 3; field-level WARNINGs elsewhere). Returns the count."""
        n = self.flag(table, where, check_id)
        if n:
            self.con.execute(f'UPDATE {table} SET "{column}" = NULL WHERE {where}')
        return n

    def rebuild(self, table: str, select_list: str) -> None:
        """Recreate `table` as `SELECT <select_list> FROM table` (casts, added or dropped
        columns). Used instead of ALTER TABLE ... TYPE / ADD / DROP on work tables: with
        DuckDB 1.5.6, a second ALTER ... TYPE on a table updated in place read the value of
        another column from before its UPDATE (D-016)."""
        self.con.execute(
            f"CREATE OR REPLACE TABLE {table}__rebuild AS SELECT {select_list} FROM {table}"
        )
        self.con.execute(f"DROP TABLE {table}")
        self.con.execute(f"ALTER TABLE {table}__rebuild RENAME TO {table}")

    def note_removed(self, source: str, n: int) -> None:
        self.removed[source] = self.removed.get(source, 0) + int(n)

    def dedupe_last(
        self, table: str, key: list[str], columns: list[str], source: str
    ) -> tuple[int, int, int]:
        """G-03 / P-02 on `table`: per `key`, keep the last occurrence in source-file order
        (highest `source_position`, then `source_file`). Rows with a NULL key are left alone.
        Returns (duplicate groups, groups whose copies differ in `columns`, rows removed)."""
        k = ", ".join(f'"{c}"' for c in key)
        cols = ", ".join(f'"{c}"' for c in columns)
        groups, conflicting = self.con.execute(f"""
            SELECT count(*), count(*) FILTER (WHERE variants > 1) FROM (
                SELECT count(DISTINCT ({cols})) AS variants FROM {table}
                WHERE {" AND ".join(f'"{c}" IS NOT NULL' for c in key)}
                GROUP BY {k} HAVING count(*) > 1)""").fetchone()
        before = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        self.con.execute(f"""
            DELETE FROM {table} WHERE (source_file, source_position) IN (
                SELECT source_file, source_position FROM (
                    SELECT source_file, source_position,
                           row_number() OVER (PARTITION BY {k}
                               ORDER BY source_position DESC, source_file DESC) AS rn
                    FROM {table}
                    WHERE {" AND ".join(f'"{c}" IS NOT NULL' for c in key)})
                WHERE rn > 1)""")
        after = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        self.note_removed(source, before - after)
        return groups, conflicting, before - after

    # --- XS-05 -------------------------------------------------------------------------

    def escalate_quarantine_rates(self, bronze_tables: list[str]) -> Result:
        """XS-05 per source file: quarantined rows ÷ bronze rows of that file. Rows quarantined
        by an excluded check (a stuck sensor, D-026 AU-03) stay out of silver but do not count:
        they are a device failure, not a sign that the source format changed."""
        union = " UNION ALL ".join(
            f"SELECT source_file, count(*) AS n FROM {t} GROUP BY 1"
            for t in bronze_tables
        )
        rows = self.con.execute(
            f"""
            WITH files AS ({union}),
                 q AS (SELECT source_file, count(*) AS n FROM dq_quarantine
                       WHERE NOT list_contains(?, check_id) GROUP BY 1)
            SELECT f.source_file, f.n, coalesce(q.n, 0)
            FROM files f LEFT JOIN q USING (source_file)""",
            [list(QUARANTINE_RATE_EXCLUDED_CHECKS)],
        ).fetchall()
        over = [(f, nq / n) for f, n, nq in rows if n and nq / n > QUARANTINE_RATE_MAX]
        worst = max((nq / n for _, n, nq in rows if n), default=0.0)
        for source_file, rate in over:
            self.log.error(
                "quarantine rate escalated to ERROR",
                fields={"source_file": source_file, "rate": rate},
            )
        return self.record(
            "XS-05",
            "cross_source",
            rows_checked=len(rows),
            violations=len(over),
            metric_value=worst,
            escalated=bool(over),
        )

    # --- finalize ----------------------------------------------------------------------

    def errors(self) -> list[Result]:
        return [
            r
            for r in self.results
            if r.violations and check(r.check_id).severity == "ERROR"
        ]

    def finalize(self, failure: str | None = None) -> Path:
        """Write dq_results, dq_quarantine and the report; raise DQError on ERROR.
        `failure` marks a run that stopped on an unexpected error: the report is still
        written (D-002) with status "failed" and the reason."""
        status = "failed" if self.errors() or failure else "succeeded"
        dq = self.lake / DQ_LAYER
        self._write_results(dq / "dq_results" / f"run_id={self.run.run_id}.parquet")
        _copy_to_parquet(
            self.con,
            "SELECT * FROM dq_quarantine ORDER BY source, "
            "source_file, source_position, check_id",
            dq / "dq_quarantine" / f"run_id={self.run.run_id}.parquet",
        )
        report_dir = dq / "reports" / f"run_id={self.run.run_id}"
        quarantined = self.con.execute(
            "SELECT source, check_id, count(*) FROM dq_quarantine GROUP BY ALL "
            "ORDER BY ALL"
        ).fetchall()
        write_report(
            report_dir,
            self.run,
            status,
            self.results,
            quarantined,
            self.removed,
            failure,
        )
        self.log.info(
            "dq finished",
            fields={
                "status": status,
                "checks_recorded": len(self.results),
                "report": str(report_dir),
            },
        )
        if status == "failed" and not failure:
            ids = sorted({r.check_id for r in self.errors()})
            raise DQError(f"ERROR checks with violations: {', '.join(ids)}")
        return report_dir

    def _write_results(self, path: Path) -> None:
        con = duckdb.connect()
        cols = ", ".join(f"{c} {t}" for c, t in RESULT_COLUMNS.items())
        con.execute(f"CREATE TABLE r ({cols})")
        started = self.run.started_at.replace(tzinfo=None)
        con.executemany(
            f"INSERT INTO r VALUES ({', '.join('?' * len(RESULT_COLUMNS))})",
            [
                [
                    self.run.run_id,
                    started,
                    r.check_id,
                    r.source,
                    check(r.check_id).severity,
                    check(r.check_id).report_only,
                    r.rows_checked,
                    r.violations,
                    r.rows_changed,
                    r.rows_quarantined,
                    r.metric_value,
                    r.escalated,
                ]
                for r in self.results
            ],
        )
        _copy_to_parquet(con, "SELECT * FROM r ORDER BY check_id, source", path)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _copy_to_parquet(con, select: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    con.execute(f"COPY ({select}) TO '{tmp}' (FORMAT parquet)")
    tmp.rename(path)
