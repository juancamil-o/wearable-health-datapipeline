"""Run lock: one writer at a time on a lake (D-026 AU-01)."""

from datetime import UTC, datetime, timedelta

import pytest

from pipeline.config import LOCK_STALE_HOURS
from pipeline.lake.lock import (
    LockHeld,
    acquire,
    lock_path,
    read_lock,
    release,
    run_lock,
    unlock,
)
from pipeline.runtime import Run


class _Log:
    def __init__(self):
        self.warnings = []

    def info(self, *a, **k): ...
    def error(self, *a, **k): ...

    def warning(self, msg, **k):
        self.warnings.append(msg)


def test_a_second_writer_is_refused_while_the_lock_is_held(tmp_path):
    first, second = Run(), Run()
    with run_lock(tmp_path, first, _Log()):
        assert read_lock(tmp_path)["run_id"] == first.run_id
        with pytest.raises(LockHeld, match=first.run_id):
            acquire(tmp_path, second, _Log())
    assert not lock_path(tmp_path).exists()  # released on exit
    with run_lock(tmp_path, second, _Log()):
        assert read_lock(tmp_path)["run_id"] == second.run_id


def test_the_lock_is_released_when_the_run_fails(tmp_path):
    with pytest.raises(RuntimeError), run_lock(tmp_path, Run(), _Log()):
        raise RuntimeError("stage failed")
    assert not lock_path(tmp_path).exists()


def test_a_stale_lock_is_replaced_and_logged(tmp_path):
    dead, run, log = Run(), Run(), _Log()
    old = datetime.now(UTC) - timedelta(hours=LOCK_STALE_HOURS + 1)
    acquire(tmp_path, dead, _Log(), now=old)
    acquire(tmp_path, run, log)
    assert read_lock(tmp_path)["run_id"] == run.run_id
    assert log.warnings == ["stale lock replaced"]


def test_a_half_written_lock_counts_as_stale(tmp_path):
    lock_path(tmp_path).write_text("{")
    run = Run()
    acquire(tmp_path, run, _Log())
    assert read_lock(tmp_path)["run_id"] == run.run_id


def test_release_only_removes_the_runs_own_lock(tmp_path):
    holder, other = Run(), Run()
    acquire(tmp_path, holder, _Log())
    release(tmp_path, other)
    assert read_lock(tmp_path)["run_id"] == holder.run_id


def test_unlock_removes_any_lock(tmp_path):
    run = Run()
    acquire(tmp_path, run, _Log())
    assert unlock(tmp_path)["run_id"] == run.run_id
    assert not lock_path(tmp_path).exists()
    assert unlock(tmp_path) is None
