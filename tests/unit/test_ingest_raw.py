from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from pipeline.ingest.raw import ChecksumMismatch, ingest, log_dir
from pipeline.ingest.sources import LocalSource, S3PublicSource
from pipeline.runtime import Run
from tests.conftest import FakeS3


def _source(tmp_path: Path, files: dict[str, bytes]) -> LocalSource:
    root = tmp_path / "source"
    for key, content in files.items():
        (root / key).parent.mkdir(parents=True, exist_ok=True)
        (root / key).write_bytes(content)
    return LocalSource(root)


def _log_rows(lake: Path, run: Run) -> dict[str, tuple]:
    path = log_dir(lake) / f"run_id={run.run_id}.parquet"
    rows = duckdb.execute(
        "SELECT source_key, action, raw_path, md5 FROM read_parquet(?)", [str(path)]
    ).fetchall()
    return {r[0]: r[1:] for r in rows}


def test_first_run_copies_every_object_to_dated_run_folder(tmp_path, log):
    files = {
        "participants/participants.csv": b"id\nP001\n",
        "data_dictionary.md": b"# d",
    }
    lake, run = tmp_path / "lake", Run()

    result = ingest(_source(tmp_path, files), lake, run, log)

    assert (result.copied, result.skipped_unchanged) == (2, 0)
    prefix = f"raw/ingest_date={run.ingest_date}/run_id={run.run_id}"
    for key, content in files.items():
        assert (lake / prefix / key).read_bytes() == content
    rows = _log_rows(lake, run)
    assert {k: v[0] for k, v in rows.items()} == {k: "copied" for k in files}
    assert rows["data_dictionary.md"][1] == f"{prefix}/data_dictionary.md"


def test_rerun_with_unchanged_source_copies_nothing(tmp_path, log):
    source = _source(tmp_path, {"a.csv": b"1", "b.csv": b"2"})
    lake = tmp_path / "lake"
    first = Run()
    ingest(source, lake, first, log)
    second = Run(started_at=first.started_at + timedelta(days=1))

    result = ingest(source, lake, second, log)

    assert (result.copied, result.skipped_unchanged, result.bytes_copied) == (0, 2, 0)
    assert not (lake / "raw" / f"ingest_date={second.ingest_date}").exists()
    first_prefix = f"raw/ingest_date={first.ingest_date}/run_id={first.run_id}"
    assert _log_rows(lake, second)["a.csv"][:2] == (
        "skipped_unchanged",
        f"{first_prefix}/a.csv",
    )


def test_changed_file_gets_a_new_copy_and_the_old_copy_is_kept(tmp_path, log):
    source = _source(tmp_path, {"a.csv": b"old", "b.csv": b"2"})
    lake = tmp_path / "lake"
    first = Run()
    ingest(source, lake, first, log)
    (source.root / "a.csv").write_bytes(b"new")
    second = Run(started_at=first.started_at + timedelta(seconds=1))

    result = ingest(source, lake, second, log)

    assert (result.copied, result.skipped_unchanged) == (1, 1)
    old = lake / f"raw/ingest_date={first.ingest_date}/run_id={first.run_id}/a.csv"
    new = lake / f"raw/ingest_date={second.ingest_date}/run_id={second.run_id}/a.csv"
    assert (old.read_bytes(), new.read_bytes()) == (b"old", b"new")


def test_checksum_mismatch_fails_the_run_and_leaves_no_trace(tmp_path, log):
    fake = FakeS3(
        "bkt", {"data/a.csv": b"1", "data/b.csv": b"2"}, etags={"data/b.csv": "0" * 32}
    )
    lake, run = tmp_path / "lake", Run()

    with pytest.raises(ChecksumMismatch):
        ingest(S3PublicSource("s3://bkt/data/", http_get=fake), lake, run, log)

    assert not (
        lake / f"raw/ingest_date={run.ingest_date}/run_id={run.run_id}"
    ).exists()
    assert not log_dir(lake).exists()


def test_multipart_object_unchanged_after_reading_is_skipped(tmp_path, log):
    objects = {"data/big.json": b"[1,2,3]"}
    lake = tmp_path / "lake"
    first = Run()
    ingest(
        S3PublicSource("s3://bkt/data/", http_get=FakeS3("bkt", objects)),
        lake,
        first,
        log,
    )
    multipart = FakeS3("bkt", objects, etags={"data/big.json": "abc-3"})
    second = Run(started_at=datetime.now(UTC) + timedelta(seconds=1))

    result = ingest(
        S3PublicSource("s3://bkt/data/", http_get=multipart), lake, second, log
    )

    assert (result.copied, result.skipped_unchanged) == (0, 1)
    assert not (
        lake
        / f"raw/ingest_date={second.ingest_date}/run_id={second.run_id}"
        / "big.json"
    ).exists()
