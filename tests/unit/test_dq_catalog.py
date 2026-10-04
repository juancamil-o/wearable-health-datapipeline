"""The code catalog must match analysis/1_data_quality/Checks.md (D-014 DQ-03)."""

import re

from pipeline.config import REPO_ROOT
from pipeline.dq.catalog import CATALOG

CHECKS_MD = REPO_ROOT / "analysis" / "1_data_quality" / "Checks.md"


def _expected() -> dict[str, tuple[str | None, bool]]:
    """check ID → (severity, report_only) as written in Checks.md."""
    out = {}
    for line in CHECKS_MD.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\| ([A-Z]{2,4}-\d{2}) \|(.*)\|\s*$", line)
        if not m:
            continue
        cell = m.group(2).split("|")[1].strip()
        if cell.startswith("DQ-report metric"):
            out[m.group(1)] = ("WARNING", True)
            continue
        level = next(
            (lv for lv in ("ERROR", "QUARANTINE", "WARNING") if cell.startswith(lv)),
            None,
        )
        out[m.group(1)] = (level, "(report" in cell or "(monitoring)" in cell)
    return out


def test_catalog_has_exactly_the_checks_of_checks_md():
    assert set(CATALOG) == set(_expected())


def test_catalog_severities_match_checks_md():
    expected = _expected()
    diverging = {
        cid: ((c.severity, c.report_only), expected[cid])
        for cid, c in CATALOG.items()
        if (c.severity, c.report_only) != expected[cid]
    }
    assert diverging == {}


def test_every_check_has_a_known_stage():
    assert {c.stage for c in CATALOG.values()} <= {"input", "silver", "output", "test"}
