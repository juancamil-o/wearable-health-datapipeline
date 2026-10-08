"""
Stage 6: publish (DECISIONS.md D-006 A-20, D-014 DQ-01).

  - Publishing = writing the new manifest (published partitions overlaid with the ones this run
    staged, for all tables at once) to a temporary file and renaming it over `_manifest.json`,
    which is atomic on a local filesystem (a single-object PUT in S3).
  - A run publishes only over the manifest it started from: if another run published in between,
    publishing would undo that run's partitions, so it fails with `PublishConflict` (D-026 AU-01;
    the run lock normally prevents this).
  - Every published manifest is also kept as `_manifests/run_id=<id>.json`; rollback = copying
    one of them over `_manifest.json` (`rollback`), only when every partition it references still
    exists (D-026 AU-10).
  - Retention: a silver / gold partition file that the current manifest does not reference is
    deleted once the run that wrote it is older than RUN_RETENTION_DAYS; weekly snapshot versions
    are never deleted. Work databases of other runs (failed or not published) follow the same
    retention; the publishing run's own work database is removed right after publishing.
"""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pipeline.config import (
    GOLD_LAYER,
    MANIFEST_FILE,
    MANIFEST_HISTORY_SUBDIR,
    RUN_RETENTION_DAYS,
    SILVER_LAYER,
    WORK_SUBDIR,
)
from pipeline.lake.catalog import Catalog, read_manifest
from pipeline.runtime import Run

NEVER_DELETED = ("gold_weekly_participant",)  # A-20: snapshot versions are kept forever


class PublishConflict(Exception):
    """The published manifest changed since this run read it (D-026 AU-01)."""


class RollbackError(Exception):
    """The manifest to restore does not exist or references deleted partitions (D-026 AU-10)."""


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def publish(catalog: Catalog, run: Run, log) -> Path:
    if catalog.manifest_changed():
        raise PublishConflict(
            f"the manifest changed since run {run.run_id} read it (it was "
            f"{catalog.base_run_id}, now {read_manifest(catalog.lake).get('run_id')}): "
            "publishing would undo the other run's partitions; nothing is published"
        )
    tables = sorted(set(catalog.published) | set(catalog.staged))
    manifest = {
        "run_id": run.run_id,
        "published_at": datetime.now(UTC).isoformat(),
        "previous_run_id": read_manifest(catalog.lake).get("run_id"),
        "tables": {t: dict(sorted(catalog.current(t).items())) for t in tables},
    }
    lake = catalog.lake
    _write_atomic(
        lake / MANIFEST_HISTORY_SUBDIR / f"run_id={run.run_id}.json", manifest
    )
    _write_atomic(lake / MANIFEST_FILE, manifest)
    log.info(
        "published",
        fields={
            "tables": len(tables),
            "partitions_staged": sum(len(p) for p in catalog.staged.values()),
            "previous_run_id": manifest["previous_run_id"],
        },
    )
    return lake / MANIFEST_FILE


def published_history(lake: Path) -> list[dict]:
    """Every manifest ever published (`_manifests/`), oldest first."""
    return [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((Path(lake) / MANIFEST_HISTORY_SUBDIR).glob("run_id=*.json"))
    ]


def rollback(lake: Path, run_id: str) -> None:
    """Make the manifest published by `run_id` current again. Refused when there is no such
    manifest or when any partition it references is gone (deleted by retention), since the
    restored tables would be incomplete (D-026 AU-10)."""
    lake = Path(lake)
    path = lake / MANIFEST_HISTORY_SUBDIR / f"run_id={run_id}.json"
    if not path.exists():
        raise RollbackError(f"no published manifest for run {run_id}")
    previous = json.loads(path.read_text("utf-8"))
    missing = sorted(
        p
        for parts in previous["tables"].values()
        for p in parts.values()
        if not (lake / p).exists()
    )
    if missing:
        raise RollbackError(
            f"run {run_id}: {len(missing)} referenced partitions no longer exist "
            f"(retention), e.g. {missing[0]}"
        )
    _write_atomic(lake / MANIFEST_FILE, previous)


def run_started_at(run_id: str) -> datetime:
    return datetime.strptime(run_id.split("-")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def _run_id_of(path: Path) -> str | None:
    for part in (path.stem, *path.parent.parts[::-1]):
        if part.startswith("run_id="):
            return part.removeprefix("run_id=")
    return None


def apply_retention(lake: Path, now: datetime, log) -> dict[str, int]:
    lake = Path(lake)
    cutoff = now - timedelta(days=RUN_RETENTION_DAYS)
    referenced = {
        p for parts in read_manifest(lake)["tables"].values() for p in parts.values()
    }
    deleted = {"partitions": 0, "work_databases": 0}
    for layer in (SILVER_LAYER, GOLD_LAYER):
        for f in sorted((lake / layer).rglob("*.parquet")):
            rel = f.relative_to(lake)
            if rel.parts[1] in NEVER_DELETED or rel.as_posix() in referenced:
                continue
            run_id = _run_id_of(f)
            if run_id and run_started_at(run_id) < cutoff:
                f.unlink()
                deleted["partitions"] += 1
                if not any(f.parent.iterdir()):
                    f.parent.rmdir()  # the emptied run_id=<id> folder
    for db in sorted((lake / WORK_SUBDIR).glob("run_id=*.duckdb")):
        if run_started_at(_run_id_of(db)) < cutoff:
            db.unlink()
            Path(f"{db}.wal").unlink(missing_ok=True)
            deleted["work_databases"] += 1
    log.info("retention applied", fields={**deleted, "cutoff": cutoff.isoformat()})
    return deleted
