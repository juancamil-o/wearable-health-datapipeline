"""
Stage 1 — copy the source files into the immutable raw layer (DECISIONS.md D-006 A-16, D-012).

For every source object (all of them, D-012 IG-03):
  - if its MD5 equals the MD5 of the last copy in `raw_ingestion_log`, nothing is copied
    (`action = skipped_unchanged`); re-running never duplicates raw data (A-16 consequence);
  - otherwise it is streamed to `raw/ingest_date=<UTC date>/run_id=<run_id>/<key>`, its MD5 is
    verified, and it is recorded as `copied`.
The run's log rows are written to `raw/_ingestion_log/run_id=<run_id>.parquet` only after
every copy succeeded. If anything fails, the run's raw folder is removed, so a failed run leaves
no trace (D-002: a failed run publishes nothing).
"""

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

import duckdb

from pipeline.config import COPY_CHUNK_BYTES, INGESTION_LOG_SUBDIR, RAW_LAYER
from pipeline.ingest.sources import SourceObject
from pipeline.runtime import Run

LOG_COLUMNS = {  # raw_ingestion_log (D-012 IG-02)
    "source_key": "VARCHAR",
    "size_bytes": "BIGINT",
    "md5": "VARCHAR",
    "raw_path": "VARCHAR",
    "ingest_date": "DATE",
    "ingested_at": "TIMESTAMP",
    "run_id": "VARCHAR",
    "action": "VARCHAR",
}


class ChecksumMismatch(Exception):
    pass


@dataclass(frozen=True)
class IngestResult:
    copied: int
    skipped_unchanged: int
    bytes_copied: int
    log_path: Path


def log_dir(lake: Path) -> Path:
    return lake / RAW_LAYER / INGESTION_LOG_SUBDIR


def last_copies(lake: Path) -> dict[str, tuple[str, str]]:
    """source_key → (md5, raw_path) of the most recent `copied` row in the ingestion log."""
    files = sorted(log_dir(lake).glob("*.parquet"))
    if not files:
        return {}
    rows = duckdb.execute(
        """SELECT source_key, arg_max(md5, ingested_at), arg_max(raw_path, ingested_at)
           FROM read_parquet(?) WHERE action = 'copied' GROUP BY 1""",
        [[str(f) for f in files]],
    ).fetchall()
    return {key: (md5, path) for key, md5, path in rows}


def _copy(source, obj: SourceObject, dest: Path) -> str:
    """Stream `obj` to `dest` through a temporary file; return the MD5 of what was written."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = hashlib.md5()
    with source.open(obj) as src, open(tmp, "wb") as out:
        for chunk in iter(lambda: src.read(COPY_CHUNK_BYTES), b""):
            h.update(chunk)
            out.write(chunk)
    digest = h.hexdigest()
    if obj.md5 is not None and digest != obj.md5:
        tmp.unlink()
        raise ChecksumMismatch(f"{obj.key}: expected {obj.md5}, got {digest}")
    tmp.rename(dest)
    return digest


def _write_log(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    con = duckdb.connect()
    cols = ", ".join(f"{c} {t}" for c, t in LOG_COLUMNS.items())
    con.execute(f"CREATE TABLE log ({cols})")
    con.executemany(
        f"INSERT INTO log VALUES ({', '.join('?' * len(LOG_COLUMNS))})",
        [[r[c] for c in LOG_COLUMNS] for r in rows],
    )
    con.execute(f"COPY log TO '{tmp}' (FORMAT parquet)")
    tmp.rename(path)


def ingest(source, lake: Path, run: Run, log) -> IngestResult:
    lake = Path(lake)
    run_prefix = (
        Path(RAW_LAYER) / f"ingest_date={run.ingest_date}" / f"run_id={run.run_id}"
    )
    previous = last_copies(lake)
    rows, copied, skipped, nbytes = [], 0, 0, 0
    try:
        for obj in source.list():
            known = previous.get(obj.key)
            if known and obj.md5 is not None and obj.md5 == known[0]:
                md5, raw_path, action = known[0], known[1], "skipped_unchanged"
                skipped += 1
            else:
                raw_path = (run_prefix / obj.key).as_posix()
                md5 = _copy(source, obj, lake / raw_path)
                if known and md5 == known[0]:
                    # MD5 was only knowable after reading (multipart S3 object): unchanged.
                    (lake / raw_path).unlink()
                    raw_path, action = known[1], "skipped_unchanged"
                    skipped += 1
                else:
                    action = "copied"
                    copied += 1
                    nbytes += obj.size_bytes
            rows.append(
                {
                    "source_key": obj.key,
                    "size_bytes": obj.size_bytes,
                    "md5": md5,
                    "raw_path": raw_path,
                    "ingest_date": run.ingest_date,
                    "ingested_at": run.started_at.replace(tzinfo=None),
                    "run_id": run.run_id,
                    "action": action,
                }
            )
            log.info(action, fields={"source_key": obj.key, "raw_path": raw_path})
        log_path = log_dir(lake) / f"run_id={run.run_id}.parquet"
        _write_log(rows, log_path)
    except BaseException:
        shutil.rmtree(lake / run_prefix, ignore_errors=True)
        raise
    log.info(
        "ingest finished",
        fields={
            "source": source.uri,
            "objects": len(rows),
            "copied": copied,
            "skipped_unchanged": skipped,
            "bytes_copied": nbytes,
        },
    )
    return IngestResult(copied, skipped, nbytes, log_path)
