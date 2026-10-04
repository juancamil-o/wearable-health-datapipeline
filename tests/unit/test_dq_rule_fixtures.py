"""One fixture per cleaning rule (CLAUDE.md): tests/fixtures/rules/<CHECK-ID>/.

Each fixture overlays files on the clean base dataset (`_base/`) and states in
`expected.json` the counts the DQ report must show and the resulting values:
  results     {"<CHECK>/<source>": {"violations": n, "rows_changed": n, ...}}
  <entity>    {"<participant_id>": {"<column>": value, "dq_flags": [ids that must be present]}}
  row_counts  {"<entity>": n}
"""

import json
import shutil
from pathlib import Path

import pytest

from pipeline.bronze.load import run_bronze
from pipeline.dq.context import DQContext
from pipeline.dq.stage import STEPS, load_bronze
from pipeline.ingest.raw import ingest
from pipeline.ingest.sources import LocalSource
from pipeline.runtime import Run

RULES = Path(__file__).resolve().parents[1] / "fixtures" / "rules"
TARGET = {
    "participants.csv": "participants/participants.csv",
    "device_metadata.csv": "health_summaries/device_metadata.csv",
    "wellness_survey.csv": "health_summaries/wellness_survey.csv",
}
ENTITIES = {  # expected.json key → (work table, key column)
    "participants": ("c_participants", "participant_id"),
    "devices": ("c_devices", "participant_id"),
}


class _Log:
    def info(self, *a, **k): ...
    def warning(self, *a, **k): ...
    def error(self, *a, **k): ...


def _run_fixture(tmp_path: Path, fixture: Path | None) -> DQContext:
    root = tmp_path / "source"
    shutil.copytree(RULES / "_base", root, ignore=shutil.ignore_patterns("README.md"))
    if fixture is not None:
        for path in fixture.rglob("*"):
            if path.is_dir() or path.name in ("expected.json", "README.md"):
                continue
            rel = path.relative_to(fixture).as_posix()
            dest = root / TARGET.get(rel, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, dest)
    lake, run = tmp_path / "lake", Run()
    ingest(LocalSource(root), lake, run, _Log())
    run_bronze(lake, run, _Log())
    ctx = DQContext(lake, run, _Log())
    load_bronze(ctx)
    for step in STEPS:
        step(ctx)
    return ctx


def test_base_dataset_has_no_violations(tmp_path):
    ctx = _run_fixture(tmp_path, None)
    violating = {
        (r.check_id, r.source): r.violations for r in ctx.results if r.violations
    }
    # The base has 3 participants, not the 50 expected by the study (PAR-11 is report-only).
    assert violating == {("PAR-11", "participants"): 1}


FIXTURES = sorted(p for p in RULES.iterdir() if (p / "expected.json").exists())


@pytest.mark.parametrize("fixture", FIXTURES, ids=[p.name for p in FIXTURES])
def test_rule_fixture(tmp_path, fixture):
    expected = json.loads((fixture / "expected.json").read_text())
    ctx = _run_fixture(tmp_path, fixture)
    results = {f"{r.check_id}/{r.source}": r for r in ctx.results}
    for key, fields in expected.get("results", {}).items():
        assert key in results, f"{key} not recorded"
        for name, value in fields.items():
            assert getattr(results[key], name) == value, (key, name)
    for entity, rows in expected.items():
        if entity not in ENTITIES:
            continue
        table, key_col = ENTITIES[entity]
        for key, fields in rows.items():
            cur = ctx.con.execute(f"SELECT * FROM {table} WHERE {key_col} = ?", [key])
            cols = [d[0] for d in cur.description]
            found = [dict(zip(cols, r)) for r in cur.fetchall()]
            assert len(found) == 1, (entity, key, len(found))
            for name, value in fields.items():
                if name == "dq_flags":
                    assert set(value) <= set(found[0]["dq_flags"]), (
                        entity,
                        key,
                        found[0],
                    )
                else:
                    assert found[0][name] == value, (entity, key, name, found[0][name])
    for entity, n in expected.get("row_counts", {}).items():
        table, _ = ENTITIES[entity]
        assert ctx.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == n
