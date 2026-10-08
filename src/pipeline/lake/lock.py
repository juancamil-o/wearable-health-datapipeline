"""
Run lock: one writer at a time on a lake (DECISIONS.md D-026 AU-01).

Every command that writes the lake (`ingest`, `bronze`, `dq`, `run`, `rollback`) holds
`<lake>/_lock.json` while it works. The file is created with `O_CREAT | O_EXCL`, so of two runs
started together exactly one gets it; the other fails at once with `LockHeld`, before writing
anything. A lock older than LOCK_STALE_HOURS belongs to a run that died without releasing it and
is replaced (logged). `pipeline.cli unlock` removes a lock by hand.

The lock is the first defence; the second is the publish check (`Catalog.manifest_changed`): a run
never publishes over a manifest that changed since it started reading it.
Cloud: the same file as an S3 object created with a conditional PUT (`If-None-Match: *`).
"""

import json
import os
import socket
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pipeline.config import LOCK_FILE, LOCK_STALE_HOURS
from pipeline.runtime import Run


class LockHeld(Exception):
    """Another run holds the lake lock."""


def lock_path(lake: Path) -> Path:
    return Path(lake) / LOCK_FILE


def read_lock(lake: Path) -> dict | None:
    try:
        return json.loads(lock_path(lake).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except json.JSONDecodeError:
        return {}  # half-written by a run that died while creating it: stale


def _age(held: dict, now: datetime) -> timedelta | None:
    try:
        return now - datetime.fromisoformat(held["acquired_at"])
    except (KeyError, ValueError):
        return None


def acquire(lake: Path, run: Run, log, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    path = lock_path(lake)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": run.run_id,
        "acquired_at": now.isoformat(),
        "host": socket.gethostname(),
        "pid": os.getpid(),
    }
    for attempt in (1, 2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            held = read_lock(lake) or {}
            age = _age(held, now)
            stale = age is None or age > timedelta(hours=LOCK_STALE_HOURS)
            if attempt == 2 or not stale:
                raise LockHeld(
                    f"lake {lake} is locked by run {held.get('run_id')} since "
                    f"{held.get('acquired_at')}; if that run is dead, "
                    f"`python -m pipeline.cli unlock` releases it"
                ) from None
            log.warning(
                "stale lock replaced",
                fields={
                    "held_by": held.get("run_id"),
                    "since": held.get("acquired_at"),
                },
            )
            path.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        return


def release(lake: Path, run: Run) -> None:
    """Remove the lock if this run holds it (a replaced stale lock is not ours to remove)."""
    held = read_lock(lake)
    if held and held.get("run_id") == run.run_id:
        lock_path(lake).unlink(missing_ok=True)


@contextmanager
def run_lock(lake: Path, run: Run, log):
    acquire(lake, run, log)
    try:
        yield
    finally:
        release(lake, run)


def unlock(lake: Path) -> dict | None:
    """Remove the lock whoever holds it; returns what it held (None if there was no lock)."""
    held = read_lock(lake)
    lock_path(lake).unlink(missing_ok=True)
    return held
