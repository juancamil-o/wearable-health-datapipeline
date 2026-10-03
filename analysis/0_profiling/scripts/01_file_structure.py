"""
01 - File structure: encoding, parseability, schema, parsed types, record counts.

Purpose:  For each of the 153 expected data files, check
          - bytes: encoding (UTF-8 validity, BOM), line endings, NUL bytes;
          - parseability: CSV field counts per line; strict JSON validity
            (RFC 8259: no NaN/Infinity), duplicate keys inside an object,
            top-level shape;
          - record count versus the nominal count in the dictionary;
          - header / keys versus the documented schema (missing, extra, order,
            case/whitespace variants), including keys of sleep `stages[]`;
          - types as parsed versus documented types: DuckDB's auto-detected
            type per column (sample_size=-1, i.e. the whole file) and, for JSON,
            the JSON value type of every key in every record; date/timestamp
            strings versus the documented format (exact pattern, see
            config.DOCUMENTED_FORMATS; the full variant inventory is Phase 2);
          - per-participant JSON: `participant_id` inside each record versus
            the folder name.
          Reports only; nothing is cleaned or coerced.
Inputs:   data/raw/participants/participants.csv
          data/raw/health_summaries/device_metadata.csv
          data/raw/health_summaries/wellness_survey.csv
          data/raw/wearable_events/P001..P050/{sleep,steps,heart_rate}.json
Outputs:  analysis/0_profiling/output/01_file_structure/
            bytes.csv                 one row per file: encoding and line-ending facts
            csv_structure.csv         one row per CSV: header, field-count problems, row counts
            csv_types.csv             CSV column -> documented vs DuckDB-inferred type
            json_strict_parse.csv     one row per JSON file: strict parse result
            record_counts.csv         one row per file: records vs nominal
            json_key_types.csv        (source, level, key, json_type) -> records, files
            json_unexpected_keys.csv  keys not in the documented schema, per file
            format_checks.csv         date/timestamp strings vs the documented format
            format_mismatch_by_file.csv  per file: count and first/last location of mismatches
            json_inferred_types.csv   (source, column, DuckDB-inferred type) -> files
            participant_id_match.csv  one row per JSON file: records by match class
            examples.json             up to MAX_EXAMPLES concrete examples per check
Findings: INV-03 .. INV-12
"""

import csv
import io
import json
import re
from collections import Counter, defaultdict
from datetime import date

import duckdb

from config import (CSV_FILES, CSV_SCHEMAS, DOCUMENTED_FORMATS, DUCKDB_TIMEZONE,
                    DUCKDB_TYPES_FOR, FIELD_FORMATS, JSON_PATH_TEMPLATE,
                    JSON_SCHEMAS, JSON_SOURCES, JSON_TYPES_FOR, MAX_EXAMPLES,
                    NOMINAL_RECORDS, OUTPUT_DIR, PARTICIPANT_IDS, RAW_DIR,
                    REPO_ROOT, SLEEP_STAGE_SCHEMA)

OUT = OUTPUT_DIR / "01_file_structure"
MAX_JSON_OBJECT_BYTES = 1 << 28  # DuckDB reads each JSON file as one value


def rel(path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def write_csv(name: str, rows: list[dict]) -> None:
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        if not rows:
            return
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def json_files(source: str) -> list:
    return [RAW_DIR / JSON_PATH_TEMPLATE.format(participant_id=p, source=source)
            for p in PARTICIPANT_IDS]


# --- Bytes ---------------------------------------------------------------------

def byte_profile(path) -> dict:
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
        utf8_valid, first_bad = True, None
    except UnicodeDecodeError as e:
        text = data.decode("utf-8", errors="replace")
        utf8_valid, first_bad = False, e.start
    crlf = data.count(b"\r\n")
    return {
        "file": rel(path),
        "bytes": len(data),
        "utf8_valid": utf8_valid,
        "first_invalid_byte_offset": first_bad,
        "utf8_bom": data.startswith(b"\xef\xbb\xbf"),
        "utf16_bom": data[:2] in (b"\xff\xfe", b"\xfe\xff"),
        "non_ascii_chars": sum(1 for ch in text if ord(ch) > 127),
        "nul_bytes": data.count(b"\x00"),
        "crlf": crlf,
        "lone_lf": data.count(b"\n") - crlf,
        "lone_cr": data.count(b"\r") - crlf,
        "ends_with_newline": data.endswith(b"\n"),
    }


# --- CSV -----------------------------------------------------------------------

def csv_structure(name: str, path, con, examples) -> tuple[dict, list[dict], list[dict]]:
    documented = list(CSV_SCHEMAS[name])
    text = path.read_bytes().decode("utf-8", errors="replace").lstrip("\ufeff")
    lines = list(csv.reader(io.StringIO(text)))
    header = lines[0] if lines else []
    body = lines[1:]
    blank = [i + 2 for i, r in enumerate(body) if not r or all(c == "" for c in r)]
    wrong = [(i + 2, len(r)) for i, r in enumerate(body)
             if r and not all(c == "" for c in r) and len(r) != len(header)]
    examples[f"csv_wrong_field_count:{name}"] = [
        {"file": rel(path), "line": ln, "fields": n} for ln, n in wrong[:MAX_EXAMPLES]]

    norm = {h.strip().lower(): h for h in header}
    row = {
        "file": rel(path),
        "header_raw": "|".join(header),
        "header_columns": len(header),
        "documented_columns": len(documented),
        "missing_columns": "|".join(c for c in documented if c not in header),
        "extra_columns": "|".join(h for h in header if h not in documented),
        "case_or_space_variants": "|".join(
            f"{norm[c]}~{c}" for c in documented
            if c not in header and c in norm),
        "same_order": header == documented,
        "data_lines_stdlib": len(body),
        "blank_lines": len(blank),
        "wrong_field_count_lines": len(wrong),
    }

    # DuckDB view of the same file: dialect, row count, inferred types.
    p = str(path)
    try:
        sniff = con.execute("SELECT Delimiter, Quote, Escape, HasHeader "
                            "FROM sniff_csv(?, sample_size=-1)", [p]).fetchone()
        row.update(delimiter=sniff[0], quote=sniff[1], escape=sniff[2], has_header=sniff[3])
        row["rows_duckdb"] = con.execute(
            "SELECT count(*) FROM read_csv(?, sample_size=-1)", [p]).fetchone()[0]
        described = con.execute(
            "DESCRIBE SELECT * FROM read_csv(?, sample_size=-1)", [p]).fetchall()
        row["duckdb_error"] = ""
    except duckdb.Error as e:
        described, row["duckdb_error"] = [], str(e).splitlines()[0]

    types = []
    for col, inferred, *_ in described:
        doc = CSV_SCHEMAS[name].get(col)
        types.append({
            "file": rel(path),
            "column": col,
            "documented_type": doc or "(not documented)",
            "duckdb_inferred_type": inferred,
            "conforms": (inferred in DUCKDB_TYPES_FOR[doc]) if doc else None,
        })

    # Documented string format of date columns, checked on the raw text
    # (line numbers are 1-based file lines, header = line 1).
    formats = []
    for (src, _, col), fmt in FIELD_FORMATS.items():
        if src != name or col not in header:
            continue
        pattern = re.compile(DOCUMENTED_FORMATS[fmt])
        j = header.index(col)
        values = [(i + 2, r[j]) for i, r in enumerate(body) if len(r) > j]
        bad = [(ln, v) for ln, v in values if not pattern.fullmatch(v)]
        invalid = 0
        for _, v in values:
            if pattern.fullmatch(v):
                try:
                    date.fromisoformat(v)
                except ValueError:
                    invalid += 1
        formats.append({"source": name, "level": "row", "field": col,
                        "documented_format": fmt, "string_values": len(values),
                        "not_matching": len(bad), "files_not_matching": int(bool(bad)),
                        "matching_but_invalid_calendar": invalid})
        examples[f"format_mismatch:{name}/row.{col}"] = [
            {"file": rel(path), "location": f"line {ln}", "value": v}
            for ln, v in bad[:MAX_EXAMPLES]]
    return row, types, formats


# --- JSON: strict stdlib parse -------------------------------------------------

def strict_parse(path) -> dict:
    dup_keys = Counter()
    bad_constants = Counter()

    def pairs_hook(pairs):
        seen = Counter(k for k, _ in pairs)
        for k, n in seen.items():
            if n > 1:
                dup_keys[k] += n - 1
        return dict(pairs)

    def constant_hook(name):
        bad_constants[name] += 1
        return None

    row = {"file": rel(path)}
    try:
        doc = json.loads(path.read_bytes().decode("utf-8"),
                         object_pairs_hook=pairs_hook, parse_constant=constant_hook)
        row.update(
            valid_json=True,
            error="",
            top_level_type=type(doc).__name__,
            top_level_length=len(doc) if isinstance(doc, (list, dict)) else None,
            non_object_elements=sum(1 for x in doc if not isinstance(x, dict))
            if isinstance(doc, list) else None,
        )
    except (ValueError, UnicodeDecodeError) as e:
        row.update(valid_json=False, error=str(e), top_level_type=None,
                   top_level_length=None, non_object_elements=None)
    row["duplicate_keys_in_object"] = sum(dup_keys.values())
    row["duplicate_key_names"] = "|".join(sorted(dup_keys))
    row["non_standard_constants"] = sum(bad_constants.values())
    row["non_standard_constant_names"] = "|".join(sorted(bad_constants))
    return row


# --- JSON: DuckDB --------------------------------------------------------------

def load_records(con, source: str) -> None:
    """Create table `rec(file, folder_pid, idx, rec)`: one row per top-level array
    element, with its 0-based position in the file."""
    files = [str(p) for p in json_files(source)]
    con.execute("DROP TABLE IF EXISTS rec")
    con.execute(f"""
        CREATE TABLE rec AS
        WITH f AS (
            SELECT filename, json_extract(json, '$[*]') AS arr
            FROM read_json_objects(?, format='unstructured', filename=true,
                                   maximum_object_size={MAX_JSON_OBJECT_BYTES})
        )
        SELECT filename AS file,
               regexp_extract(filename, 'wearable_events/([^/]+)/', 1) AS folder_pid,
               generate_subscripts(arr, 1) - 1 AS idx,
               unnest(arr) AS rec
        FROM f
    """, [files])
    con.execute("ALTER TABLE rec ADD COLUMN loc VARCHAR")
    con.execute("UPDATE rec SET loc = 'record ' || lpad(idx::VARCHAR, 5, '0')")


def key_types(con, source: str, level: str, table: str, schema: dict,
              examples) -> list[dict]:
    """JSON value type of every documented key across every record in `table`.
    For keys with more than one type, keeps examples of the less frequent ones."""
    rows = []
    for key, doc in schema.items():
        q = f"""
            SELECT coalesce(json_type(rec, '$.{key}'), 'MISSING') AS t,
                   count(*) AS n, count(DISTINCT file) AS files
            FROM {table} GROUP BY 1 ORDER BY 2 DESC
        """
        found = con.execute(q).fetchall()
        for t, n, files in found:
            rows.append({
                "source": source, "level": level, "key": key,
                "documented_type": doc, "json_type": t,
                "records": n, "files": files,
                "conforms": t in JSON_TYPES_FOR[doc],
            })
        for t, _, _ in found[1:]:
            examples[f"json_type:{source}/{level}.{key}={t}"] = [
                {"file": rel_str(f), "location": loc, "value": v}
                for f, loc, v in con.execute(f"""
                    SELECT file, loc, (rec -> '$.{key}')::VARCHAR FROM {table}
                    WHERE coalesce(json_type(rec, '$.{key}'), 'MISSING') = ?
                    ORDER BY file, loc LIMIT {MAX_EXAMPLES}""", [t]).fetchall()]
    return rows


def unexpected_keys(con, source: str, level: str, table: str, schema: dict,
                    examples) -> list[dict]:
    """Keys present in records but absent from the documented schema, per file."""
    allowed = ", ".join(f"'{k}'" for k in schema)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE extra AS
        SELECT file, loc, key, (rec -> ('$.' || key))::VARCHAR AS value
        FROM (SELECT file, loc, rec, unnest(json_keys(rec)) AS key FROM {table}
              WHERE json_type(rec) = 'OBJECT')
        WHERE key NOT IN ({allowed})
    """)
    rows = []
    for key, f, n, total in con.execute(f"""
            SELECT e.key, e.file, count(*), any_value(t.n)
            FROM extra e JOIN (SELECT file, count(*) AS n FROM {table} GROUP BY 1) t
              USING (file)
            GROUP BY 1, 2 ORDER BY 1, 2""").fetchall():
        rows.append({"source": source, "level": level, "key": key, "file": rel_str(f),
                     "records_with_key": n, "records_in_file": total})
    for (key,) in con.execute("SELECT DISTINCT key FROM extra ORDER BY 1").fetchall():
        examples[f"unexpected_key_values:{source}/{level}.{key}"] = [
            {"value": v, "records": n} for v, n in con.execute(
                f"SELECT value, count(*) FROM extra WHERE key = ? GROUP BY 1 "
                f"ORDER BY 2 DESC LIMIT {MAX_EXAMPLES}", [key]).fetchall()]
        examples[f"unexpected_key_absent_in_files_with_key:{source}/{level}.{key}"] = [
            {"file": rel_str(f), "location": loc} for f, loc in con.execute(f"""
                SELECT t.file, t.loc FROM {table} t
                WHERE t.file IN (SELECT file FROM extra WHERE key = ?)
                  AND json_type(t.rec, '$.' || ?) IS NULL
                ORDER BY 1, 2 LIMIT {MAX_EXAMPLES}""", [key, key]).fetchall()]
        examples[f"unexpected_key_records:{source}/{level}.{key}"] = [
            {"file": rel_str(f), "location": loc, "value": v} for f, loc, v in con.execute(
                f"SELECT file, loc, value FROM extra WHERE key = ? "
                f"ORDER BY file, loc LIMIT {MAX_EXAMPLES}", [key]).fetchall()]
    return rows


def format_check(con, source: str, level: str, table: str, key: str,
                 examples, by_file: list) -> dict:
    """Count string values of `key` that do not match the documented format exactly,
    and values that match it but are not a valid calendar date/time."""
    fmt = FIELD_FORMATS[(source, level, key)]
    pattern = DOCUMENTED_FORMATS[fmt]
    target = "DATE" if fmt == "date" else "TIMESTAMP"
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW fc AS
        SELECT file, loc, rec ->> '$.{key}' AS v,
               regexp_full_match(rec ->> '$.{key}', '{pattern}') AS ok
        FROM {table}
        WHERE json_type(rec, '$.{key}') = 'VARCHAR'
    """)
    n, bad, bad_files, invalid = con.execute(f"""
        SELECT count(*), count(*) FILTER (WHERE NOT ok),
               count(DISTINCT file) FILTER (WHERE NOT ok),
               count(*) FILTER (WHERE ok AND try_cast(v AS {target}) IS NULL)
        FROM fc""").fetchone()
    examples[f"format_mismatch:{source}/{level}.{key}"] = [
        {"file": rel_str(f), "location": loc, "value": v} for f, loc, v in con.execute(
            f"SELECT file, loc, v FROM fc WHERE NOT ok "
            f"ORDER BY file, loc LIMIT {MAX_EXAMPLES}").fetchall()]
    # Span = last - first + 1 record positions; span == not_matching means one
    # contiguous block. `documented_plus_z` counts the documented format + "Z".
    for f, cnt, plus_z, first_loc, last_loc, span, first_v, last_v in con.execute(f"""
            SELECT file, count(*),
                   count(*) FILTER (WHERE regexp_full_match(v, '{pattern[:-1]}Z$')),
                   min(loc), max(loc),
                   max(regexp_extract(loc, '^record (\\d+)', 1)::INT)
                     - min(regexp_extract(loc, '^record (\\d+)', 1)::INT) + 1,
                   arg_min(v, loc), arg_max(v, loc)
            FROM fc WHERE NOT ok GROUP BY 1 ORDER BY 1""").fetchall():
        by_file.append({"source": source, "level": level, "field": key, "file": rel_str(f),
                        "not_matching": cnt, "documented_plus_z": plus_z,
                        "first_location": first_loc, "last_location": last_loc,
                        "record_span": span, "first_value": first_v,
                        "last_value": last_v})
    return {"source": source, "level": level, "field": key, "documented_format": fmt,
            "string_values": n, "not_matching": bad, "files_not_matching": bad_files,
            "matching_but_invalid_calendar": invalid}


def rel_str(path: str) -> str:
    return path.split(str(REPO_ROOT) + "/", 1)[-1]


def pid_match(con, source: str, examples) -> list[dict]:
    q = """
        SELECT file, folder_pid, idx,
               json_type(rec, '$.participant_id') AS t,
               rec ->> '$.participant_id' AS pid,
               CASE
                 WHEN json_type(rec, '$.participant_id') IS NULL THEN 'missing_key'
                 WHEN json_type(rec, '$.participant_id') = 'NULL' THEN 'null'
                 WHEN json_type(rec, '$.participant_id') <> 'VARCHAR' THEN 'not_string'
                 WHEN rec ->> '$.participant_id' = folder_pid THEN 'match'
                 WHEN upper(trim(rec ->> '$.participant_id')) = folder_pid
                   THEN 'case_or_space_variant'
                 ELSE 'different_id'
               END AS cls
        FROM rec
    """
    con.execute(f"CREATE OR REPLACE TEMP VIEW pid AS {q}")
    per_file = defaultdict(Counter)
    for file, cls, n in con.execute(
            "SELECT file, cls, count(*) FROM pid GROUP BY 1, 2").fetchall():
        per_file[file][cls] = n
    classes = ["match", "case_or_space_variant", "different_id", "null",
               "not_string", "missing_key"]
    rows = [{"source": source, "file": rel_str(f), "folder_pid": f.split("/")[-2],
             **{c: per_file[f].get(c, 0) for c in classes}}
            for f in sorted(per_file)]
    examples[f"participant_id_mismatch:{source}"] = [
        {"file": rel_str(f), "record_index": i, "folder": fp, "participant_id": v, "class": c}
        for f, fp, i, v, c in con.execute(f"""
            SELECT file, folder_pid, idx, pid, cls FROM pid WHERE cls <> 'match'
            ORDER BY file, idx LIMIT {MAX_EXAMPLES}""").fetchall()]
    return rows


def inferred_types(con, source: str) -> list[dict]:
    """DuckDB's own auto-detected column types, per file, using the whole file."""
    counts = defaultdict(list)
    for path in json_files(source):
        try:
            described = con.execute(
                f"DESCRIBE SELECT * FROM read_json(?, format='array', sample_size=-1, "
                f"maximum_object_size={MAX_JSON_OBJECT_BYTES})", [str(path)]).fetchall()
        except duckdb.Error as e:
            counts[("(read error)", str(e).splitlines()[0])].append(rel(path))
            continue
        for col, inferred, *_ in described:
            counts[(col, inferred)].append(rel(path))
    schema = JSON_SCHEMAS[source]
    rows = []
    for (col, inferred), files in sorted(counts.items()):
        doc = schema.get(col)
        rows.append({
            "source": source, "column": col,
            "documented_type": doc or "(not documented)",
            "duckdb_inferred_type": inferred,
            "conforms": (inferred in DUCKDB_TYPES_FOR[doc]) if doc in DUCKDB_TYPES_FOR else None,
            "files": len(files),
            "example_files": "|".join(files[:3]),
        })
    return rows


# --- Main ----------------------------------------------------------------------

def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"SET TimeZone = '{DUCKDB_TIMEZONE}'")
    examples: dict = {}

    all_files = [RAW_DIR / p for p in CSV_FILES.values()]
    for source in JSON_SOURCES:
        all_files += json_files(source)
    write_csv("bytes.csv", [byte_profile(p) for p in all_files])

    csv_rows, csv_type_rows, count_rows, format_rows, format_by_file = [], [], [], [], []
    for name, path in CSV_FILES.items():
        row, types, formats = csv_structure(name, RAW_DIR / path, con, examples)
        csv_rows.append(row)
        csv_type_rows += types
        format_rows += formats
        count_rows.append({"source": name, "file": rel(RAW_DIR / path),
                           "records": row.get("rows_duckdb"),
                           "nominal": NOMINAL_RECORDS[name]})
    write_csv("csv_structure.csv", csv_rows)
    write_csv("csv_types.csv", csv_type_rows)

    strict_rows, key_rows, extra_rows, inferred_rows, pid_rows = [], [], [], [], []
    for source in JSON_SOURCES:
        strict_rows += [strict_parse(p) for p in json_files(source)]
        load_records(con, source)

        for f, n in con.execute("SELECT file, count(*) FROM rec GROUP BY 1 ORDER BY 1").fetchall():
            count_rows.append({"source": source, "file": rel_str(f),
                               "records": n, "nominal": NOMINAL_RECORDS[source]})

        key_rows += key_types(con, source, "record", "rec", JSON_SCHEMAS[source], examples)
        extra_rows += unexpected_keys(con, source, "record", "rec", JSON_SCHEMAS[source], examples)
        if source == "sleep":
            con.execute("""
                CREATE OR REPLACE TABLE stage AS
                WITH s AS (SELECT file, idx, json_extract(rec, '$.stages[*]') AS arr
                           FROM rec WHERE json_type(rec, '$.stages') = 'ARRAY')
                SELECT file, idx AS session_idx,
                       generate_subscripts(arr, 1) - 1 AS stage_idx,
                       unnest(arr) AS rec
                FROM s
            """)
            con.execute("ALTER TABLE stage ADD COLUMN loc VARCHAR")
            con.execute("UPDATE stage SET loc = 'record ' || lpad(session_idx::VARCHAR, 5, '0')"
                        " || ' stages[' || stage_idx || ']'")
            key_rows += key_types(con, source, "stages[]", "stage", SLEEP_STAGE_SCHEMA, examples)
            extra_rows += unexpected_keys(con, source, "stages[]", "stage", SLEEP_STAGE_SCHEMA, examples)
        for (src, level, field) in FIELD_FORMATS:
            if src == source:
                table = "stage" if level == "stages[]" else "rec"
                format_rows.append(format_check(con, source, level, table, field, examples,
                                                format_by_file))
        pid_rows += pid_match(con, source, examples)
        inferred_rows += inferred_types(con, source)

    for r in count_rows:
        r["diff_vs_nominal"] = (r["records"] - r["nominal"]) if r["nominal"] is not None \
            and r["records"] is not None else None

    write_csv("json_strict_parse.csv", strict_rows)
    write_csv("record_counts.csv", count_rows)
    write_csv("json_key_types.csv", key_rows)
    write_csv("json_unexpected_keys.csv", extra_rows)
    write_csv("format_checks.csv", format_rows)
    write_csv("format_mismatch_by_file.csv", format_by_file)
    write_csv("json_inferred_types.csv", inferred_rows)
    write_csv("participant_id_match.csv", pid_rows)
    (OUT / "examples.json").write_text(json.dumps(examples, indent=2) + "\n", encoding="utf-8")

    # --- Console summary (aggregates only) ---
    print("== Bytes")
    b = list(csv.DictReader(open(OUT / "bytes.csv", encoding="utf-8")))
    for k in ("utf8_valid", "utf8_bom", "utf16_bom", "ends_with_newline"):
        print(f"  {k}: {dict(Counter(r[k] for r in b))}")
    for k in ("non_ascii_chars", "nul_bytes", "crlf", "lone_cr"):
        print(f"  files with {k} > 0: {sum(int(r[k]) > 0 for r in b)}")

    print("== CSV structure")
    for r in csv_rows:
        print(" ", {k: r[k] for k in r if k != "header_raw"})
    print("== CSV types (non-conforming)")
    for r in csv_type_rows:
        if not r["conforms"]:
            print(" ", r)

    print("== JSON strict parse")
    for k in ("valid_json", "top_level_type", "non_object_elements",
              "duplicate_keys_in_object", "non_standard_constants"):
        print(f"  {k}: {dict(Counter(r[k] for r in strict_rows))}")
    for r in strict_rows:
        if not r["valid_json"]:
            print("  invalid:", r["file"], r["error"])

    print("== Record counts vs nominal")
    by_src = defaultdict(Counter)
    for r in count_rows:
        by_src[r["source"]][r["diff_vs_nominal"]] += 1
    for s, c in by_src.items():
        recs = [r["records"] for r in count_rows if r["source"] == s]
        print(f"  {s}: total={sum(recs)} min={min(recs)} max={max(recs)} "
              f"nominal={NOMINAL_RECORDS[s]} diff_distribution={dict(sorted(c.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)))}")

    print("== JSON key types")
    for r in key_rows:
        flag = "" if r["conforms"] else "   <-- not documented type"
        print(f"  {r['source']}/{r['level']}.{r['key']}: {r['json_type']} "
              f"records={r['records']} files={r['files']}{flag}")
    print("== JSON unexpected keys (per file)")
    for r in extra_rows:
        print(" ", r)
    print("== Documented string formats")
    for r in format_rows:
        print(f"  {r['source']}/{r['level']}.{r['field']} [{r['documented_format']}]: "
              f"values={r['string_values']} not_matching={r['not_matching']} "
              f"files={r['files_not_matching']} "
              f"invalid_calendar={r['matching_but_invalid_calendar']}")
    for r in format_by_file:
        print(" ", r)

    print("== DuckDB inferred types")
    for r in inferred_rows:
        print(f"  {r['source']}.{r['column']}: {r['duckdb_inferred_type'][:80]} "
              f"files={r['files']} conforms={r['conforms']}")

    print("== participant_id vs folder")
    for source in JSON_SOURCES:
        tot = Counter()
        for r in pid_rows:
            if r["source"] == source:
                tot.update({k: v for k, v in r.items() if isinstance(v, int)})
        files_bad = sum(1 for r in pid_rows if r["source"] == source and r["match"] !=
                        sum(v for v in r.values() if isinstance(v, int)))
        print(f"  {source}: {dict(tot)} files_with_any_non_match={files_bad}")


if __name__ == "__main__":
    main()
