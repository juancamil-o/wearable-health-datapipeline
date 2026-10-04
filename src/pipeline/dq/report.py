"""
DQ report of one run: `report.json` (machines) + `report.md` (people) (DECISIONS.md D-006 A-21).

Every runtime check of the catalog appears, including checks with 0 violations (D-002 rule 1)
and checks not executed in this run (shown as "not run", e.g. a stage not reached or not yet
implemented), so the report always accounts for the whole catalog.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

from pipeline.dq.catalog import CATALOG


def _rows(results) -> list[dict]:
    by_id: dict[str, list] = {}
    for r in results:
        by_id.setdefault(r.check_id, []).append(r)
    rows = []
    for cid, c in CATALOG.items():
        if c.stage == "test":
            continue
        base = {
            "check_id": cid,
            "severity": c.severity,
            "report_only": c.report_only,
            "stage": c.stage,
            "rule": c.rule,
        }
        if cid not in by_id:
            rows.append({**base, "status": "not run", "source": c.source})
            continue
        for r in by_id[cid]:
            rows.append(
                {
                    **base,
                    "status": "run",
                    "source": r.source,
                    "rows_checked": r.rows_checked,
                    "violations": r.violations,
                    "rows_changed": r.rows_changed,
                    "rows_quarantined": r.rows_quarantined,
                    "metric_value": r.metric_value,
                    "escalated": r.escalated,
                }
            )
    return rows


def write_report(
    directory: Path,
    run,
    status: str,
    results,
    quarantined,
    removed=None,
    failure=None,
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    rows = _rows(results)
    run_rows = [r for r in rows if r["status"] == "run"]
    summary = {
        "checks_in_catalog": len({r["check_id"] for r in rows}),
        "checks_run": len({r["check_id"] for r in run_rows}),
        "checks_with_violations": len(
            {r["check_id"] for r in run_rows if r["violations"]}
        ),
        "rows_changed": sum(r["rows_changed"] for r in run_rows),
        "rows_quarantined": sum(r["rows_quarantined"] for r in run_rows),
    }
    payload = {
        "run_id": run.run_id,
        "run_started_at": run.started_at.isoformat(),
        "report_written_at": datetime.now(UTC).isoformat(),
        "status": status,
        "failure": failure,
        "summary": summary,
        "rows_removed_by_cleaning": removed or {},
        "quarantine_by_check": [
            {"source": s, "check_id": c, "rows": n} for s, c, n in quarantined
        ],
        "checks": rows,
    }
    (directory / "report.json").write_text(
        json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8"
    )

    def cell(v):
        return "" if v is None else str(v)

    lines = [
        f"# Data-quality report — run `{run.run_id}`",
        "",
        f"- **Status:** {status}" + (f" — {failure}" if failure else ""),
        f"- **Started:** {run.started_at.isoformat()}",
        (
            f"- **Checks run:** {summary['checks_run']} of "
            f"{summary['checks_in_catalog']} in the catalog; "
            f"{summary['checks_with_violations']} with violations"
        ),
        (
            f"- **Rows changed by cleaning:** {summary['rows_changed']}; "
            f"**rows quarantined:** {summary['rows_quarantined']}"
        ),
        "",
        (
            "| Check | Source | Severity | Status | Checked | Violations | Changed | "
            "Quarantined | Metric | Escalated |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        severity = cell(r["severity"]) + (" (report)" if r["report_only"] else "")
        lines.append(
            f"| {r['check_id']} | {r['source']} | {severity or '—'} | {r['status']} | "
            f"{cell(r.get('rows_checked'))} | {cell(r.get('violations'))} | "
            f"{cell(r.get('rows_changed'))} | {cell(r.get('rows_quarantined'))} | "
            f"{cell(r.get('metric_value'))} | {cell(r.get('escalated'))} |"
        )
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
