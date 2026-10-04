import json

import pytest

from pipeline.ingest.fetch import compare_with_manifest, fetch
from pipeline.ingest.raw import ChecksumMismatch
from pipeline.ingest.sources import S3PublicSource
from tests.conftest import FakeS3


def _manifest(tmp_path, fake: FakeS3, drop=(), extra=()):
    objects = [
        {"key": k, "size": len(v), "etag": fake.etag(k)}
        for k, v in fake.objects.items()
        if k not in drop
    ]
    objects += [{"key": k, "size": 1, "etag": "f" * 32} for k in extra]
    path = tmp_path / "raw_manifest.json"
    path.write_text(json.dumps({"objects": objects}))
    return path


def test_fetch_downloads_then_skips_files_already_present(tmp_path, log):
    fake = FakeS3("bkt", {"data/": b"", "data/a.csv": b"1", "data/p/b.json": b"22"})
    src, dest = S3PublicSource("s3://bkt/data/", http_get=fake), tmp_path / "raw"
    manifest = _manifest(tmp_path, fake)

    first = fetch(src, dest, manifest, log)
    second = fetch(src, dest, manifest, log)

    assert (first.downloaded, first.already_present) == (2, 0)
    assert (second.downloaded, second.already_present) == (0, 2)
    assert (dest / "p" / "b.json").read_bytes() == b"22"
    assert first.manifest_differences == {}


def test_fetch_rejects_a_download_whose_md5_differs_from_the_etag(tmp_path, log):
    fake = FakeS3("bkt", {"data/a.csv": b"1"}, etags={"data/a.csv": "0" * 32})
    with pytest.raises(ChecksumMismatch):
        fetch(
            S3PublicSource("s3://bkt/data/", http_get=fake),
            tmp_path / "raw",
            tmp_path / "none.json",
            log,
        )
    assert not (tmp_path / "raw" / "a.csv").exists()


def test_manifest_comparison_reports_every_kind_of_difference(tmp_path):
    fake = FakeS3("bkt", {"data/a.csv": b"1", "data/new.csv": b"2", "data/c.csv": b"3"})
    src = S3PublicSource("s3://bkt/data/", http_get=fake)
    manifest = _manifest(tmp_path, fake, drop={"data/new.csv"}, extra={"data/gone.csv"})
    fake.objects["data/c.csv"] = b"changed"

    diff = compare_with_manifest(src.list(), manifest, "data/")

    assert diff == {
        "in_bucket_not_in_manifest": ["new.csv"],
        "in_manifest_not_in_bucket": ["gone.csv"],
        "etag_changed": ["c.csv"],
    }
