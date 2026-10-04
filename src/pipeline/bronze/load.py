"""
Stage 2 — load the current raw copies into bronze tables, values as text
(DECISIONS.md D-006 A-16, D-011 "Bronze", D-013).

- The current raw copy of every source key comes from the latest ingest run's rows in
  `raw_ingestion_log` (D-013). Only contract files (`BRONZE_CONTRACT`) are loaded.
- One bronze partition per raw copy, at `bronze/<table>/<raw path without raw/>.parquet`
  (BR-01). A partition that already exists is reused: raw copies are immutable, so its content
  cannot have changed.
- Columns: the documented source columns as text, `extra_fields` (undocumented content, JSON),
  `source_file` (raw copy path, BR-02), `source_position`, `ingested_at`, `run_id`.
A file that cannot be decoded or parsed is recorded under `bronze/_parse_errors/` and skipped;
stage 3 then reports FS-03 and fails the run (D-015 FC-02).
"""

import csv
import io
import json
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

import duckdb

from pipeline.config import (
    BRONZE_CONTRACT,
    BRONZE_LAYER,
    MAX_JSON_FILE_BYTES,
    PARSE_ERRORS_SUBDIR,
    RAW_LAYER,
)
from pipeline.ingest.raw import log_dir
from pipeline.runtime import Run


class BronzeParseError(Exception):
    """A contract file that cannot be decoded or parsed (check FS-03)."""


@dataclass(frozen=True)
class RawCopy:
    source_key: str
    raw_path: str  # relative to the lake root
    ingested_at: object  # datetime of the `copied` log row


@dataclass
class BronzeResult:
    built: int = 0
    reused: int = 0
    rows_built: dict = field(default_factory=dict)
    parse_errors: list = field(
        default_factory=list
    )  # raw paths that could not be parsed


def table_for(source_key: str) -> str | None:
    for table, (pattern, _, _) in BRONZE_CONTRACT.items():
        if fnmatch(source_key, pattern):
            return table
    return None


def current_raw(lake: Path) -> list[RawCopy]:
    """Current raw copy of every source key, as listed by the latest ingest run."""
    files = sorted(log_dir(lake).glob("*.parquet"))
    if not files:
        return []
    rows = duckdb.execute(
        """
        WITH log AS (SELECT * FROM read_parquet(?)),
             latest AS (SELECT max(run_id) AS run_id FROM log)
        SELECT l.source_key, l.raw_path, c.ingested_at
        FROM log l JOIN latest USING (run_id)
        JOIN (SELECT raw_path, min(ingested_at) AS ingested_at FROM log
              WHERE action = 'copied' GROUP BY 1) c USING (raw_path)
        ORDER BY 1
        """,
        [[str(f) for f in files]],
    ).fetchall()
    return [RawCopy(*r) for r in rows]


def parse_error_path(lake: Path, raw_path: str) -> Path:
    """Where bronze records why a raw copy could not be parsed (D-015 FC-02)."""
    rel = Path(raw_path).relative_to(RAW_LAYER)
    return lake / BRONZE_LAYER / PARSE_ERRORS_SUBDIR / (str(rel) + ".json")


def partition_path(lake: Path, table: str, raw_path: str) -> Path:
    rel = Path(raw_path).relative_to(RAW_LAYER)
    return lake / BRONZE_LAYER / table / (str(rel) + ".parquet")


def current_partitions(lake: Path, table: str) -> list[Path]:
    """Existing bronze files that make up the current state of `table` (for later stages).
    A current raw copy without a partition (unparseable, D-015 FC-02) is left out; stage 3
    reports it as FS-03."""
    paths = (
        partition_path(lake, table, c.raw_path)
        for c in current_raw(lake)
        if table_for(c.source_key) == table
    )
    return [p for p in paths if p.exists()]


def bronze_relation(lake: Path, table: str) -> str:
    """SQL `FROM` expression for the current state of a bronze table.

    Hive partitioning is disabled on purpose: partition paths mirror raw's
    `ingest_date=…/run_id=…` folders, and DuckDB would otherwise replace the `run_id`
    column (run that built the partition) with the raw copy's run (D-013)."""
    files = [str(p) for p in current_partitions(lake, table)]
    if not files:
        raise FileNotFoundError(f"no current bronze partitions for {table}")
    listed = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
    return f"read_parquet([{listed}], hive_partitioning = false)"


def _load_csv(con, path: Path, columns: list[str]) -> None:
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        raise BronzeParseError(f"FS-03: {path}: not valid UTF-8 ({e})") from e
    text = text.removeprefix(
        "﻿"
    )  # BOM: removed from the header only, to read column names (D-013)
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration as e:
        raise BronzeParseError(f"FS-03: {path}: empty file") from e
    rows = []
    try:
        for record in reader:
            line = reader.line_num
            values = dict(zip(header, record))
            extra = {h: v for h, v in values.items() if h not in columns}
            if len(record) > len(header):
                extra["_overflow"] = record[len(header) :]
            rows.append(
                [values.get(c) for c in columns]
                + [json.dumps(extra) if extra else None, line]
            )
    except csv.Error as e:
        raise BronzeParseError(f"FS-03: {path}: {e}") from e
    con.execute(
        "CREATE TABLE src ("
        + ", ".join(f'"{c}" VARCHAR' for c in columns)
        + ", extra_fields VARCHAR, source_position INTEGER)"
    )
    if rows:
        con.executemany(
            f"INSERT INTO src VALUES ({', '.join('?' * (len(columns) + 2))})", rows
        )


def _load_json(con, path: Path, columns: list[str]) -> None:
    try:
        top = con.execute(
            f"""SELECT json_type(json) FROM read_json_objects(?, format='unstructured',
                maximum_object_size={MAX_JSON_FILE_BYTES})""",
            [str(path)],
        ).fetchall()
    except duckdb.Error as e:
        raise BronzeParseError(f"FS-03: {path}: {str(e).splitlines()[0]}") from e
    if len(top) != 1 or top[0][0] != "ARRAY":
        raise BronzeParseError(f"FS-03: {path}: top level is not one JSON array")
    values = ", ".join(f'rec ->> \'$."{c}"\' AS "{c}"' for c in columns)
    con.execute(
        f"""
        CREATE TABLE src AS
        WITH f AS (SELECT json_extract(json, '$[*]') AS arr
                   FROM read_json_objects(?, format='unstructured',
                                          maximum_object_size={MAX_JSON_FILE_BYTES})),
             r AS (SELECT unnest(arr) AS rec, generate_subscripts(arr, 1) - 1 AS idx
                   FROM f),
             k AS (SELECT idx, rec, json_type(rec) = 'OBJECT' AS is_obj,
                          CASE WHEN json_type(rec) = 'OBJECT'
                               THEN list_filter(json_keys(rec),
                                                x -> NOT list_contains(?, x)) END AS extra
                   FROM r)
        SELECT {values},
               CASE WHEN NOT is_obj THEN json_object('_value', rec)::VARCHAR
                    WHEN len(extra) = 0 THEN NULL
                    ELSE (SELECT json_group_object(x, rec -> x)
                          FROM unnest(extra) u(x))::VARCHAR END AS extra_fields,
               idx::INTEGER AS source_position
        FROM k
        """,
        [str(path), columns],
    )


def build_partition(lake: Path, table: str, raw: RawCopy, run: Run) -> int:
    """Write the bronze partition for one raw copy; return its row count."""
    _, fmt, columns = BRONZE_CONTRACT[table]
    target = partition_path(lake, table, raw.raw_path)
    con = duckdb.connect()
    (_load_csv if fmt == "csv" else _load_json)(con, lake / raw.raw_path, columns)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    select = ", ".join(f'"{c}"' for c in columns)
    con.execute(
        f"""COPY (SELECT {select}, extra_fields, ? AS source_file, source_position,
                         ?::TIMESTAMP AS ingested_at, ? AS run_id
                  FROM src ORDER BY source_position)
            TO '{tmp}' (FORMAT parquet)""",
        [raw.raw_path, raw.ingested_at, run.run_id],
    )
    rows = con.execute("SELECT count(*) FROM src").fetchone()[0]
    tmp.rename(target)
    return rows


def run_bronze(lake: Path, run: Run, log) -> BronzeResult:
    lake = Path(lake)
    result = BronzeResult()
    for raw in current_raw(lake):
        table = table_for(raw.source_key)
        if table is None:
            continue  # not a contract file: raw only (D-012 IG-03)
        if partition_path(lake, table, raw.raw_path).exists():
            result.reused += 1
            continue
        try:
            rows = build_partition(lake, table, raw, run)
        except BronzeParseError as e:
            # Recorded and skipped: stage 3 reports FS-03 and fails the run (D-015 FC-02).
            target = parse_error_path(lake, raw.raw_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(
                    {
                        "source_key": raw.source_key,
                        "raw_path": raw.raw_path,
                        "error": str(e),
                        "run_id": run.run_id,
                    }
                ),
                encoding="utf-8",
            )
            result.parse_errors.append(raw.raw_path)
            log.error(
                "unparseable file; stage 3 will fail with FS-03",
                fields={"source_file": raw.raw_path, "error": str(e)},
            )
            continue
        result.built += 1
        result.rows_built[table] = result.rows_built.get(table, 0) + rows
        log.info(
            "bronze partition built",
            fields={"table": table, "source_file": raw.raw_path, "rows": rows},
        )
    log.info(
        "bronze finished",
        fields={
            "built": result.built,
            "reused": result.reused,
            "rows_built": result.rows_built,
            "parse_errors": len(result.parse_errors),
        },
    )
    return result
