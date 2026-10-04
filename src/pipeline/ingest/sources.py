"""
Ingest sources: where the raw study files are read from (DECISIONS.md D-006 A-15, D-012).

Both sources expose the same interface:
  - `list()` → every object under the source root, sorted by key, as `SourceObject`
    (`key` is relative to the root, e.g. `participants/participants.csv`);
  - `open(obj)` → a binary stream with the object's content.

`LocalSource` reads a directory (default `data/raw/`). `S3PublicSource` reads a public bucket
anonymously over HTTPS with the standard library; S3 folder markers (keys ending in `/`) and
local hidden files (`.DS_Store`, …) are skipped (D-012).
"""

import hashlib
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from pipeline.config import COPY_CHUNK_BYTES, HTTP_TIMEOUT_SECONDS

_S3_NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}


@dataclass(frozen=True)
class SourceObject:
    key: str
    size_bytes: int
    md5: str | None  # known up front for local files and single-part S3 objects


def md5_of_stream(stream: BinaryIO) -> str:
    h = hashlib.md5()
    for chunk in iter(lambda: stream.read(COPY_CHUNK_BYTES), b""):
        h.update(chunk)
    return h.hexdigest()


class LocalSource:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.uri = str(self.root)

    def list(self) -> list[SourceObject]:
        objects = []
        for path in sorted(self.root.rglob("*")):
            rel = path.relative_to(self.root)
            if not path.is_file() or any(part.startswith(".") for part in rel.parts):
                continue
            with open(path, "rb") as f:
                digest = md5_of_stream(f)
            objects.append(SourceObject(rel.as_posix(), path.stat().st_size, digest))
        return objects

    def open(self, obj: SourceObject) -> BinaryIO:
        return open(self.root / obj.key, "rb")


def _default_http_get(url: str) -> BinaryIO:
    return urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_SECONDS)


class S3PublicSource:
    """Anonymous HTTPS access to a public bucket: `s3://bucket/prefix/`."""

    def __init__(
        self, uri: str, http_get: Callable[[str], BinaryIO] = _default_http_get
    ):
        parsed = urllib.parse.urlparse(uri)
        if parsed.scheme != "s3" or not parsed.netloc:
            raise ValueError(f"not an s3:// URI: {uri}")
        self.uri = uri
        self.bucket = parsed.netloc
        self.prefix = parsed.path.lstrip("/")
        self.base_url = f"https://{self.bucket}.s3.amazonaws.com/"
        self._http_get = http_get

    def _pages(self) -> Iterator[ET.Element]:
        token = None
        while True:
            params = {"list-type": "2", "prefix": self.prefix}
            if token:
                params["continuation-token"] = token
            with self._http_get(
                self.base_url + "?" + urllib.parse.urlencode(params)
            ) as r:
                root = ET.fromstring(r.read())
            yield root
            if root.findtext("s3:IsTruncated", namespaces=_S3_NS) != "true":
                return
            token = root.findtext("s3:NextContinuationToken", namespaces=_S3_NS)

    def list(self) -> list[SourceObject]:
        objects = []
        for page in self._pages():
            for item in page.findall("s3:Contents", _S3_NS):
                key = item.findtext("s3:Key", namespaces=_S3_NS)
                if key.endswith("/"):
                    continue  # folder marker, not a file
                etag = item.findtext("s3:ETag", namespaces=_S3_NS).strip('"')
                objects.append(
                    SourceObject(
                        key=key[len(self.prefix) :],
                        size_bytes=int(item.findtext("s3:Size", namespaces=_S3_NS)),
                        md5=None
                        if "-" in etag
                        else etag,  # multipart ETags are not MD5s
                    )
                )
        return sorted(objects, key=lambda o: o.key)

    def open(self, obj: SourceObject) -> BinaryIO:
        key = urllib.parse.quote(self.prefix + obj.key)
        return self._http_get(self.base_url + key)


def make_source(location: str | Path) -> LocalSource | S3PublicSource:
    """`s3://…` → S3PublicSource; anything else is a local directory."""
    text = str(location)
    return S3PublicSource(text) if text.startswith("s3://") else LocalSource(Path(text))
