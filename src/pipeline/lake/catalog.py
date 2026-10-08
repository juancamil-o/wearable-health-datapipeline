"""
Partition catalog (DECISIONS.md D-006 A-20).

Every table partition is written to an immutable path that includes the run that wrote it, e.g.
`silver/silver_steps/study_date=2026-01-08/run_id=<id>/part.parquet`. The publish manifest
(`data/lake/_manifest.json`) maps each table partition to its current path; publishing (stage 6)
replaces that one file atomically. Until then, a run's partitions are *staged*.

`Catalog` gives a run its view of the lake: published partitions overlaid with the partitions it
staged itself, so a later stage of the same run reads what an earlier stage just wrote.
Partition key "" denotes an unpartitioned table (dimensions).

The overlay is built from the manifest read when the catalog was created; `manifest_changed()`
tells whether another run published since, in which case publishing this overlay would undo that
run's partitions (a lost update), so the run must not publish (D-026 AU-01).
"""

import json
from pathlib import Path

from pipeline.config import MANIFEST_FILE, MIN_DAY_COVERAGE


def read_manifest(lake: Path) -> dict:
    path = Path(lake) / MANIFEST_FILE
    if not path.exists():
        return {"tables": {}}
    return json.loads(path.read_text(encoding="utf-8"))


class Catalog:
    def __init__(self, lake: Path):
        self.lake = Path(lake)
        manifest = read_manifest(lake)
        self.base_run_id: str | None = manifest.get("run_id")
        self.published: dict[str, dict[str, str]] = manifest["tables"]
        self.staged: dict[str, dict[str, str]] = {}

    def manifest_changed(self) -> bool:
        """True when the published manifest is no longer the one this catalog was built on."""
        return read_manifest(self.lake).get("run_id") != self.base_run_id

    def stage(self, table: str, partition: str, path: Path) -> None:
        rel = Path(path).relative_to(self.lake).as_posix()
        self.staged.setdefault(table, {})[partition] = rel

    def current(self, table: str) -> dict[str, str]:
        """partition → path (relative to the lake), staged partitions taking precedence."""
        return {**self.published.get(table, {}), **self.staged.get(table, {})}

    def files(self, table: str) -> list[str]:
        return [str(self.lake / p) for _, p in sorted(self.current(table).items())]

    def relation(self, table: str) -> str:
        """SQL FROM expression over the current partitions of `table` (no hive inference:
        the paths carry `run_id=` folders, see D-013)."""
        files = self.files(table)
        if not files:
            raise FileNotFoundError(f"no current partitions for {table}")
        listed = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
        return f"read_parquet([{listed}], hive_partitioning = false)"


def create_views(con, lake: Path) -> list[str]:
    """One DuckDB view per published table, over the partitions of the current manifest
    (A-20: readers go through the manifest, never by listing directories). The thresholds a
    reader's query needs are set as DuckDB variables from config.py, so SQL files never
    hardcode them (`getvariable('min_day_coverage')`, D-026 AU-09)."""
    con.execute("SET VARIABLE min_day_coverage = ?", [MIN_DAY_COVERAGE])
    catalog = Catalog(lake)
    for table in catalog.published:
        con.execute(
            f"CREATE OR REPLACE VIEW {table} AS SELECT * FROM {catalog.relation(table)}"
        )
    return sorted(catalog.published)
