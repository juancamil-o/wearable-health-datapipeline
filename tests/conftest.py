"""Shared test helpers."""

import hashlib
import io
import logging
import urllib.parse
from xml.sax.saxutils import escape

import pytest

from pipeline.runtime import Run, get_logger


class FakeS3:
    """In-memory stand-in for a public bucket, served through the `http_get` hook of
    `S3PublicSource`. Lists in pages of `page_size` keys, like ListObjectsV2."""

    def __init__(
        self,
        bucket: str,
        objects: dict[str, bytes],
        page_size: int = 2,
        etags: dict[str, str] | None = None,
    ):
        self.bucket, self.objects, self.page_size = bucket, objects, page_size
        self.etags = etags or {}
        self.requests: list[str] = []

    def etag(self, key: str) -> str:
        return self.etags.get(key, hashlib.md5(self.objects[key]).hexdigest())

    def __call__(self, url: str):
        self.requests.append(url)
        parsed = urllib.parse.urlparse(url)
        assert parsed.netloc == f"{self.bucket}.s3.amazonaws.com"
        if parsed.query:
            q = urllib.parse.parse_qs(parsed.query)
            keys = sorted(k for k in self.objects if k.startswith(q["prefix"][0]))
            start = int(q.get("continuation-token", ["0"])[0])
            page = keys[start : start + self.page_size]
            truncated = start + self.page_size < len(keys)
            items = "".join(
                f"<Contents><Key>{escape(k)}</Key><Size>{len(self.objects[k])}</Size>"
                f"<ETag>&quot;{self.etag(k)}&quot;</ETag></Contents>"
                for k in page
            )
            token = (
                f"<NextContinuationToken>{start + self.page_size}"
                f"</NextContinuationToken>"
                if truncated
                else ""
            )
            xml = (
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<IsTruncated>{str(truncated).lower()}</IsTruncated>{token}{items}"
                "</ListBucketResult>"
            )
            return io.BytesIO(xml.encode())
        return io.BytesIO(self.objects[urllib.parse.unquote(parsed.path.lstrip("/"))])


@pytest.fixture
def run():
    return Run()


@pytest.fixture
def log(run):
    return get_logger("pipeline.test", run)


@pytest.fixture(autouse=True)
def _quiet_logs():
    logging.getLogger("pipeline.test").disabled = True
    yield
    logging.getLogger("pipeline.test").disabled = False
