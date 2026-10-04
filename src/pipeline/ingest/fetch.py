"""
`make fetch-data`: download the public study bucket into `data/raw/` (DECISIONS.md D-006 A-15a,
D-012 IG-04), with the standard library only.

- Every object is downloaded through a temporary file and its MD5 checked against the ETag;
  a file already present with the right MD5 is not downloaded again.
- The bucket listing is compared with the pinned snapshot `data/raw_manifest.json`; differences
  are logged as warnings (the bucket may have changed since profiling) and returned.
Files present locally but absent from the bucket are left untouched.
"""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from pipeline.config import COPY_CHUNK_BYTES
from pipeline.ingest.raw import ChecksumMismatch
from pipeline.ingest.sources import S3PublicSource, md5_of_stream


@dataclass
class FetchResult:
    downloaded: int = 0
    already_present: int = 0
    manifest_differences: dict = field(default_factory=dict)


def _download(source: S3PublicSource, obj, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = hashlib.md5()
    with source.open(obj) as src, open(tmp, "wb") as out:
        for chunk in iter(lambda: src.read(COPY_CHUNK_BYTES), b""):
            h.update(chunk)
            out.write(chunk)
    if obj.md5 is not None and h.hexdigest() != obj.md5:
        tmp.unlink()
        raise ChecksumMismatch(f"{obj.key}: expected {obj.md5}, got {h.hexdigest()}")
    tmp.rename(dest)


def compare_with_manifest(objects, manifest_path: Path, prefix: str) -> dict:
    """Keys missing on either side and objects whose ETag differs from the pinned manifest."""
    if not manifest_path.exists():
        return {"manifest_missing": str(manifest_path)}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pinned = {
        o["key"][len(prefix) :]: o["etag"]
        for o in manifest["objects"]
        if not o["key"].endswith("/")
    }
    listed = {o.key: o.md5 for o in objects}
    diff = {
        "in_bucket_not_in_manifest": sorted(set(listed) - set(pinned)),
        "in_manifest_not_in_bucket": sorted(set(pinned) - set(listed)),
        "etag_changed": sorted(
            k for k in set(listed) & set(pinned) if listed[k] != pinned[k]
        ),
    }
    return {k: v for k, v in diff.items() if v}


def fetch(source: S3PublicSource, dest: Path, manifest_path: Path, log) -> FetchResult:
    dest = Path(dest)
    result = FetchResult()
    objects = source.list()
    for obj in objects:
        target = dest / obj.key
        if target.exists() and obj.md5 is not None:
            with open(target, "rb") as f:
                if md5_of_stream(f) == obj.md5:
                    result.already_present += 1
                    continue
        _download(source, obj, target)
        result.downloaded += 1
        log.info("downloaded", fields={"key": obj.key, "bytes": obj.size_bytes})
    result.manifest_differences = compare_with_manifest(
        objects, manifest_path, source.prefix
    )
    if result.manifest_differences:
        log.warning(
            "bucket differs from the pinned snapshot",
            fields={"differences": result.manifest_differences},
        )
    log.info(
        "fetch finished",
        fields={
            "source": source.uri,
            "objects": len(objects),
            "downloaded": result.downloaded,
            "already_present": result.already_present,
        },
    )
    return result
