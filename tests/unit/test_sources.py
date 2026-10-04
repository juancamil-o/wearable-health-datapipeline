import hashlib

import pytest

from pipeline.ingest.sources import (
    LocalSource,
    S3PublicSource,
    SourceObject,
    make_source,
)
from tests.conftest import FakeS3


def test_local_source_lists_files_sorted_with_md5_and_skips_hidden(tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "x.json").write_bytes(b"[1]")
    (tmp_path / "a.csv").write_bytes(b"h\n1\n")
    (tmp_path / ".DS_Store").write_bytes(b"junk")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "y.csv").write_bytes(b"junk")

    objects = LocalSource(tmp_path).list()

    assert [o.key for o in objects] == ["a.csv", "b/x.json"]
    assert objects[0] == SourceObject("a.csv", 4, hashlib.md5(b"h\n1\n").hexdigest())


def test_s3_source_follows_pagination_strips_prefix_and_skips_folder_markers():
    fake = FakeS3(
        "bkt",
        {
            "data/": b"",
            "data/a.csv": b"1",
            "data/p/b.json": b"22",
            "data/p/c.json": b"333",
            "other/z": b"x",
        },
        page_size=2,
    )
    src = S3PublicSource("s3://bkt/data/", http_get=fake)

    objects = src.list()

    assert [o.key for o in objects] == ["a.csv", "p/b.json", "p/c.json"]
    assert [o.size_bytes for o in objects] == [1, 2, 3]
    assert sum("list-type" in u for u in fake.requests) == 2  # two pages
    with src.open(objects[1]) as f:
        assert f.read() == b"22"


def test_s3_multipart_etag_is_not_treated_as_md5():
    fake = FakeS3("bkt", {"data/big.json": b"abc"}, etags={"data/big.json": "abc123-2"})
    [obj] = S3PublicSource("s3://bkt/data/", http_get=fake).list()
    assert obj.md5 is None


def test_s3_key_is_url_quoted_when_opened():
    fake = FakeS3("bkt", {"data/a b.csv": b"1"})
    src = S3PublicSource("s3://bkt/data/", http_get=fake)
    [obj] = src.list()
    src.open(obj)
    assert fake.requests[-1].endswith("/data/a%20b.csv")


def test_make_source_dispatches_on_scheme(tmp_path):
    assert isinstance(make_source(tmp_path), LocalSource)
    assert isinstance(make_source("s3://bkt/data/"), S3PublicSource)
    with pytest.raises(ValueError):
        S3PublicSource("https://bkt/data/")
