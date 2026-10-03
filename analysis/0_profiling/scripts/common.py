"""
Shared helpers for profiling scripts.

Purpose:  Loading raw files into DuckDB without altering values, and writing
          outputs. No checks live here.
Inputs:   none directly (callers pass paths)
Outputs:  none directly
Findings: none
"""

import csv
import json

import duckdb

from config import DUCKDB_TIMEZONE, OUTPUT_DIR, REPO_ROOT


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(f"SET TimeZone = '{DUCKDB_TIMEZONE}'")
    return con


def out_dir(script_name: str):
    path = OUTPUT_DIR / script_name
    path.mkdir(parents=True, exist_ok=True)
    return path


def rel(path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def write_csv(path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        if not rows:
            return
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def write_json(path, obj) -> None:
    path.write_text(json.dumps(obj, indent=2, default=str) + "\n", encoding="utf-8")


def load_csv_raw(con, path, table: str) -> list[str]:
    """Load a CSV into `table` with every value as the exact raw string (no trimming,
    no type inference, empty string kept as ''), plus `line` = 1-based file line
    (header = line 1). Returns the header."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    header, body = rows[0], rows[1:]
    cols = ", ".join(f'"{h}" VARCHAR' for h in header)
    con.execute(f"CREATE OR REPLACE TABLE {table} (line INTEGER, {cols})")
    con.executemany(
        f"INSERT INTO {table} VALUES ({', '.join('?' * (len(header) + 1))})",
        [[i + 2, *r] for i, r in enumerate(body)])
    return header


# --- Generic CSV column profiling ---------------------------------------------

INTEGER_RE = r"^-?\d+$"


def column_profile(con, table: str, schema: dict, formats: dict) -> list[dict]:
    """Per column: empties, whitespace padding, distinct counts, and values that do not
    parse as the documented type. `formats` maps column -> regex for date columns."""
    rows = []
    n = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    for col, doc in schema.items():
        c = f'"{col}"'
        if doc == "integer":
            parse = f"regexp_full_match({c}, '{INTEGER_RE}')"
        elif col in formats:
            parse = f"regexp_full_match({c}, '{formats[col]}')"
        else:
            parse = "true"
        empty, padded, distinct, distinct_norm, bad = con.execute(f"""
            SELECT count(*) FILTER (WHERE {c} = ''),
                   count(*) FILTER (WHERE {c} <> trim({c})),
                   count(DISTINCT {c}),
                   count(DISTINCT lower(trim({c}))),
                   count(*) FILTER (WHERE {c} <> '' AND NOT {parse})
            FROM {table}""").fetchone()
        rows.append({"column": col, "documented_type": doc, "rows": n,
                     "empty": empty, "whitespace_padded": padded,
                     "distinct_raw": distinct, "distinct_trim_lower": distinct_norm,
                     "non_empty_not_parsing_as_documented": bad})
    return rows


def numeric_summary(con, table: str, col: str, percentiles, sentinels) -> dict:
    """Summary over the values of `col` that are strict integers."""
    c = f'"{col}"'
    pct = ", ".join(f"quantile_disc(v, {p})" for p in percentiles)
    sent = ", ".join(f"count(*) FILTER (WHERE v = {s})" for s in sentinels)
    r = con.execute(f"""
        WITH x AS (SELECT {c}::BIGINT AS v FROM {table}
                   WHERE regexp_full_match({c}, '{INTEGER_RE}'))
        SELECT count(*), min(v), max(v), round(avg(v), 2), {pct},
               count(*) FILTER (WHERE v < 0), {sent}
        FROM x""").fetchone()
    out = {"column": col, "values": r[0], "min": r[1], "max": r[2], "mean": r[3]}
    for p, v in zip(percentiles, r[4:4 + len(percentiles)]):
        out[f"p{round(p * 100)}"] = v
    out["negative"] = r[4 + len(percentiles)]
    for s, v in zip(sentinels, r[5 + len(percentiles):]):
        out[f"eq_{s}"] = v
    return out


def duplicate_report(con, table: str, key_cols: list[str], all_cols: list[str],
                     max_examples: int) -> dict:
    """Duplicates on `key_cols`: groups, rows involved, lines of every copy and
    whether the copies differ in any other column."""
    k = ", ".join(f'"{c}"' for c in key_cols)
    rest = ", ".join(f'"{c}"' for c in all_cols if c not in key_cols) or "NULL"
    groups = con.execute(f"""
        SELECT {k}, list(line ORDER BY line) AS lines,
               count(DISTINCT ({rest})) > 1 AS values_differ
        FROM {table} GROUP BY {k} HAVING count(*) > 1 ORDER BY min(line)""").fetchall()
    return {
        "key": key_cols,
        "duplicate_groups": len(groups),
        "rows_in_duplicate_groups": sum(len(g[-2]) for g in groups),
        "groups_with_differing_values": sum(1 for g in groups if g[-1]),
        "examples": [{"key": list(g[:-2]), "lines": g[-2], "values_differ": g[-1]}
                     for g in groups[:max_examples]],
    }


def shape(expr: str) -> str:
    """SQL expression: value with digits -> 9, uppercase -> A, lowercase -> a."""
    return (f"regexp_replace(regexp_replace(regexp_replace({expr}, "
            f"'[0-9]', '9', 'g'), '[A-Z]', 'A', 'g'), '[a-z]', 'a', 'g')")


def value_distribution(con, table: str, expr: str, column: str, kind: str,
                       allowed, max_examples: int, loc: str = "line") -> list[dict]:
    """Full distribution of `expr` over `table` with example locations."""
    rows = []
    for v, n, locs in con.execute(f"""
            SELECT {expr} AS v, count(*), list({loc} ORDER BY {loc})[1:{max_examples}]
            FROM {table} GROUP BY 1 ORDER BY 2 DESC, 1 NULLS FIRST""").fetchall():
        rows.append({"column": column, "kind": kind, "value": repr(v), "rows": n,
                     "documented": (v in allowed) if allowed is not None else None,
                     "example_locations": locs})
    return rows


def dist_summary(con, table: str, expr: str, percentiles, where: str = "true") -> dict:
    """count / nulls / min / percentiles / max / mean of a numeric SQL expression."""
    pct = ", ".join(f"quantile_cont(v, {p})" for p in percentiles)
    r = con.execute(f"""
        WITH x AS (SELECT {expr} AS v FROM {table} WHERE {where})
        SELECT count(*), count(*) FILTER (WHERE v IS NULL), min(v), {pct}, max(v),
               round(avg(v), 4) FROM x""").fetchone()
    out = {"count": r[0], "nulls": r[1], "min": r[2]}
    for p, v in zip(percentiles, r[3:3 + len(percentiles)]):
        out[f"p{round(p * 100)}"] = round(v, 4) if isinstance(v, float) else v
    out["max"], out["mean"] = r[-2], r[-1]
    return out


def value_counts(con, table: str, expr: str, where: str = "true", limit: int = 20) -> list:
    """[(value, rows)] for the most frequent values of `expr`, ties broken by value."""
    return [list(r) for r in con.execute(f"""
        SELECT {expr} AS v, count(*) FROM {table} WHERE {where}
        GROUP BY 1 ORDER BY 2 DESC, 1 NULLS FIRST LIMIT {limit}""").fetchall()]


MAX_JSON_OBJECT_BYTES = 1 << 28


def json_paths(source: str) -> list:
    from config import JSON_PATH_TEMPLATE, PARTICIPANT_IDS, RAW_DIR
    return [RAW_DIR / JSON_PATH_TEMPLATE.format(participant_id=p, source=source)
            for p in PARTICIPANT_IDS]


def load_json_records(con, source: str, table: str) -> None:
    """Create `table(file, folder_pid, idx, rec)`: one row per top-level array element
    of every participant's `<source>.json`, `idx` = 0-based position in the file,
    `file` relative to the repo root."""
    con.execute(f"""
        CREATE OR REPLACE TABLE {table} AS
        WITH f AS (
            SELECT filename, json_extract(json, '$[*]') AS arr
            FROM read_json_objects(?, format='unstructured', filename=true,
                                   maximum_object_size={MAX_JSON_OBJECT_BYTES})
        )
        SELECT regexp_extract(filename, '(data/raw/.*)$', 1) AS file,
               regexp_extract(filename, 'wearable_events/([^/]+)/', 1) AS folder_pid,
               generate_subscripts(arr, 1) - 1 AS idx,
               unnest(arr) AS rec
        FROM f
    """, [[str(p) for p in json_paths(source)]])


def load_sleep(con) -> None:
    """Create sleep tables:
    `s` one row per session (file, idx, participant_id, date, onset, "end", efficiency_pct,
        restlessness, n_stages, raw strings and rec_text);
    `g` one row per stage (file, idx, k, participant_id, date, stage, t0, t1, duration_min)."""
    from config import SLEEP_TIMESTAMP_FORMAT as FMT
    load_json_records(con, "sleep", "raw")
    con.execute(f"""
        CREATE OR REPLACE TABLE s AS
        SELECT file, idx, rec ->> '$.participant_id' AS participant_id,
               rec ->> '$.date' AS date_raw, try_cast(rec ->> '$.date' AS DATE) AS date,
               rec ->> '$.sleep_onset' AS onset_raw, rec ->> '$.sleep_end' AS end_raw,
               try_strptime(rec ->> '$.sleep_onset', '{FMT}') AS onset,
               try_strptime(rec ->> '$.sleep_end', '{FMT}') AS "end",
               (rec -> '$.efficiency_pct')::DOUBLE AS efficiency_pct,
               (rec -> '$.restlessness')::DOUBLE AS restlessness,
               json_array_length(rec, '$.stages') AS n_stages,
               rec::VARCHAR AS rec_text
        FROM raw""")
    con.execute("""
        CREATE OR REPLACE TABLE st AS
        WITH x AS (SELECT file, idx, json_extract(rec, '$.stages[*]') AS arr FROM raw)
        SELECT file, idx, generate_subscripts(arr, 1) - 1 AS k, unnest(arr) AS j FROM x""")
    con.execute(f"""
        CREATE OR REPLACE TABLE g AS
        SELECT st.file, st.idx, st.k, s.participant_id, s.date,
               j ->> '$.stage' AS stage,
               try_strptime(j ->> '$.start_time', '{FMT}') AS t0,
               try_strptime(j ->> '$.end_time', '{FMT}') AS t1,
               (j -> '$.duration_min')::BIGINT AS duration_min
        FROM st JOIN s USING (file, idx)""")
    con.execute("DROP TABLE st; DROP TABLE raw")
