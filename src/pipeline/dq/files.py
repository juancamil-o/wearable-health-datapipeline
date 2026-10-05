"""
Part 3b — file and schema checks, and text normalization (DECISIONS.md D-003 G-02, D-015).

  FS-01  the 3 CSV files exist                               ERROR
  FS-03  every contract file was parsed into bronze           ERROR (D-015 FC-02)
  FS-04  documented columns / keys present                    ERROR (JSON: absent from the whole
                                                              file, D-015 FC-01; from raw copies)
  FS-07  normalize text into work tables `w_<source>`         cleaning, counted per changed value
  FS-05  no undocumented columns / keys (bronze extra_fields) WARNING (report)
  FS-02  the 3 wearable files exist for every participant     WARNING (report)
"""

import csv
import io
import json

from pipeline.bronze.load import (
    current_raw,
    parse_error_path,
    partition_path,
    table_for,
)
from pipeline.config import (
    BRONZE_CONTRACT,
    LOWERCASE_COLUMNS,
    MAX_JSON_FILE_BYTES,
    NOT_NORMALIZED_COLUMNS,
    UPPERCASE_COLUMNS,
    WEARABLE_FILES,
)
from pipeline.dq.context import DQContext

TRIM_MACRO = (
    r"CREATE OR REPLACE MACRO dq_trim(v) AS "
    r"regexp_replace(v, '^[\s\pZ\x{FEFF}]+|[\s\pZ\x{FEFF}]+$', '', 'g')"
)


def source_name(table: str) -> str:
    return table.removeprefix("bronze_")


def work_table(table: str) -> str:
    return "w_" + source_name(table)


def _csv_header(path) -> list[str]:
    text = path.read_bytes().decode("utf-8")
    return next(csv.reader(io.StringIO(text.removeprefix("﻿"))), [])


def _missing_json_keys(ctx: DQContext, paths: list, columns: list[str]) -> list[tuple]:
    """(file, key) pairs where a documented key appears in no record of the file."""
    present = ", ".join(
        f"count(*) FILTER (WHERE json_type(rec, '$.\"{c}\"') IS NOT NULL)"
        for c in columns
    )
    rows = ctx.con.execute(
        f"""
        SELECT filename, count(*), {present}
        FROM (SELECT filename, unnest(json_extract(json, '$[*]')) AS rec
              FROM read_json_objects(?, format='unstructured', filename=true,
                                     maximum_object_size={MAX_JSON_FILE_BYTES}))
        GROUP BY filename
        """,
        [[str(p) for p in paths]],
    ).fetchall()
    return [
        (filename, c)
        for filename, n, *counts in rows
        for c, k in zip(columns, counts)
        if n and k == 0
    ]


def _normalized(column: str) -> str:
    q = f'"{column}"'
    if column in NOT_NORMALIZED_COLUMNS:
        return q
    expr = f"dq_trim({q})"
    if column in LOWERCASE_COLUMNS:
        expr = f"lower({expr})"
    elif column in UPPERCASE_COLUMNS:
        expr = f"upper({expr})"
    return expr


def file_checks(ctx: DQContext) -> None:
    raws = current_raw(ctx.lake)
    present = {r.source_key for r in raws}
    contract = [(r, table_for(r.source_key)) for r in raws if table_for(r.source_key)]

    # FS-01 — the 3 CSV files exist.
    csv_keys = [p for p, fmt, _ in BRONZE_CONTRACT.values() if fmt == "csv"]
    missing_csv = [k for k in csv_keys if k not in present]
    for key in missing_csv:
        ctx.log.error(
            "missing CSV file", fields={"check_id": "FS-01", "source_key": key}
        )
    ctx.record(
        "FS-01", "files", rows_checked=len(csv_keys), violations=len(missing_csv)
    )

    # FS-03 — every contract file has a bronze partition (unparseable files have none).
    parsed, unparsed = [], []
    for raw, table in contract:
        (
            parsed
            if partition_path(ctx.lake, table, raw.raw_path).exists()
            else unparsed
        ).append((raw, table))
    for raw, _ in unparsed:
        err = parse_error_path(ctx.lake, raw.raw_path)
        reason = (
            json.loads(err.read_text())["error"]
            if err.exists()
            else "no bronze partition"
        )
        ctx.log.error(
            "unparseable file",
            fields={"check_id": "FS-03", "source_file": raw.raw_path, "reason": reason},
        )
    ctx.record("FS-03", "files", rows_checked=len(contract), violations=len(unparsed))

    # FS-04 — documented columns / keys present (from the raw copies).
    checked, missing = 0, []
    for table, (_, fmt, columns) in BRONZE_CONTRACT.items():
        files = [ctx.lake / r.raw_path for r, t in parsed if t == table]
        checked += len(files) * len(columns)
        if not files:
            continue
        if fmt == "csv":
            for path in files:
                header = _csv_header(path)
                missing += [(str(path), c) for c in columns if c not in header]
        else:
            # One file per query: unnesting every file at once does not spill to disk and
            # exceeded the memory of a 8 GB container (D-024).
            for path in files:
                missing += _missing_json_keys(ctx, [path], columns)
    for path, column in missing:
        ctx.log.error(
            "documented column missing",
            fields={"check_id": "FS-04", "file": path, "column": column},
        )
    ctx.record("FS-04", "files", rows_checked=checked, violations=len(missing))

    # FS-07 — text normalization into work tables (cleaning; each changed value counted).
    ctx.con.execute(TRIM_MACRO)
    for table, (_, _, columns) in BRONZE_CONTRACT.items():
        w = work_table(table)
        values = ", ".join(f'{_normalized(c)} AS "{c}"' for c in columns)
        ctx.con.execute(
            f"""CREATE OR REPLACE TABLE {w} AS
                SELECT {values}, extra_fields, source_file, source_position, ingested_at,
                       run_id, []::VARCHAR[] AS dq_flags
                FROM {table}"""
        )
        normalized = [c for c in columns if c not in NOT_NORMALIZED_COLUMNS]
        diff = " + ".join(
            f'count(*) FILTER (WHERE b."{c}" IS DISTINCT FROM w."{c}")'
            for c in normalized
        )
        nonnull = " + ".join(f'count(b."{c}")' for c in normalized)
        checked_values, changed = ctx.con.execute(
            f"""SELECT {nonnull}, {diff} FROM {table} b
                JOIN {w} w USING (source_file, source_position)"""
        ).fetchone()
        ctx.record(
            "FS-07",
            source_name(table),
            rows_checked=checked_values,
            violations=changed,
            rows_changed=changed,
        )

    # FS-05 — undocumented columns / keys (report only).
    for table in BRONZE_CONTRACT:
        n, extra = ctx.con.execute(
            f"SELECT count(*), count(extra_fields) FROM {table}"
        ).fetchone()
        ctx.record("FS-05", source_name(table), rows_checked=n, violations=extra)

    # FS-02 — the 3 wearable files exist for every participant in participants.csv.
    ids = [
        r[0]
        for r in ctx.con.execute(
            "SELECT DISTINCT participant_id FROM w_participants "
            "WHERE participant_id IS NOT NULL AND participant_id <> '' ORDER BY 1"
        ).fetchall()
    ]
    expected = [
        f"wearable_events/{p}/{name}.json" for p in ids for name in WEARABLE_FILES
    ]
    missing_files = [k for k in expected if k not in present]
    if missing_files:
        ctx.log.warning(
            "missing wearable files",
            fields={
                "check_id": "FS-02",
                "count": len(missing_files),
                "first": missing_files[:10],
            },
        )
    ctx.record(
        "FS-02", "files", rows_checked=len(expected), violations=len(missing_files)
    )
