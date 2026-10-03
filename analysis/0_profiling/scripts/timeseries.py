"""
Shared per-minute time-series profiler for steps.json and heart_rate.json.

Purpose:  One implementation of the Phase 2 time-series checks, so both sources are
          profiled identically:
          - timestamp format variants (shape), non-whole-minute values, values
            outside the study window;
          - value distribution (overall and per participant), negatives, sentinel
            candidates, values outside a documented range;
          - exact duplicates and duplicates on (participant_id, timestamp), with the
            record index of every copy and whether values differ;
          - gaps in the expected per-minute grid (2026-01-08 00:00 .. 2026-02-04 23:59
            local), as contiguous missing blocks;
          - records whose timestamp is lower than (or equal to) the previous record's;
          - runs of identical consecutive values in file order (run-length
            distribution, longest runs).
          Timestamps with a "Z" suffix are read two ways and both are reported:
          "stripped" (drop Z, read as naive local) and "converted" (UTC -> UTC-05:00).
          Neither reading is chosen here.
Inputs:   data/raw/wearable_events/P001..P050/<source>.json (via the calling script)
Outputs:  written by the calling script's output folder (see `profile`)
Findings: none directly (the calling scripts own the findings)
"""

from common import (dist_summary, load_json_records, value_counts, write_csv)
from config import (MAX_EXAMPLES, MINUTES_PER_DAY, PARTICIPANT_IDS, PERCENTILES,
                    RUN_LENGTH_BUCKETS, SENTINEL_VALUES, STUDY_DAYS, STUDY_END, STUDY_START,
                    TS_NAIVE_FORMAT, UTC_TO_LOCAL_HOURS)

READINGS = {"stripped": "ts_stripped", "converted": "ts_converted"}


def examples(con, sql: str, limit: int = MAX_EXAMPLES) -> list[dict]:
    cur = con.execute(sql + f" LIMIT {limit}")
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def bucket_sql(expr: str) -> str:
    """CASE expression mapping a run length to a labelled bucket (sortable label)."""
    b = RUN_LENGTH_BUCKETS
    parts = []
    for i, lo in enumerate(b):
        hi = b[i + 1] - 1 if i + 1 < len(b) else None
        label = f"{lo:05d}" + (f"-{hi}" if hi and hi != lo else ("+" if hi is None else ""))
        cond = f"{expr} >= {lo}" + (f" AND {expr} <= {hi}" if hi else "")
        parts.append(f"WHEN {cond} THEN '{label}'")
    return "CASE " + " ".join(parts) + " END"


def build(con, source: str, value_key: str) -> None:
    """Table `t`: one row per record, raw and parsed fields."""
    load_json_records(con, source, "raw")
    con.execute(f"""
        CREATE OR REPLACE TABLE t AS
        SELECT file, folder_pid AS participant_id, idx,
               rec ->> '$.timestamp' AS ts_raw,
               (rec ->> '$.timestamp') LIKE '%Z' AS has_z,
               try_strptime(regexp_replace(rec ->> '$.timestamp', 'Z$', ''),
                            '{TS_NAIVE_FORMAT}') AS ts_stripped,
               (rec -> '$.{value_key}')::BIGINT AS v,
               rec ->> '$._unit' AS unit,
               rec::VARCHAR AS rec_text
        FROM raw""")
    con.execute(f"""
        ALTER TABLE t ADD COLUMN ts_converted TIMESTAMP;
        UPDATE t SET ts_converted = CASE WHEN has_z
            THEN ts_stripped + INTERVAL ({UTC_TO_LOCAL_HOURS}) HOUR ELSE ts_stripped END;""")
    con.execute("DROP TABLE raw")


def timestamp_checks(con, out_dir) -> dict:
    window_lo, window_hi = f"TIMESTAMP '{STUDY_START} 00:00:00'", \
        f"(DATE '{STUDY_END}' + INTERVAL 1 DAY)"
    out = {
        "format_shapes": [
            list(r) for r in con.execute("""
                SELECT regexp_replace(ts_raw, '[0-9]', '9', 'g') AS shape, count(*),
                       count(DISTINCT file) FROM t GROUP BY 1 ORDER BY 2 DESC""").fetchall()],
        "unparsed": con.execute("SELECT count(*) FROM t WHERE ts_stripped IS NULL").fetchone()[0],
        "seconds_not_zero": con.execute(
            "SELECT count(*) FROM t WHERE second(ts_stripped) <> 0").fetchone()[0],
        "seconds_not_zero_examples": examples(con, """SELECT file, idx, ts_raw FROM t
            WHERE second(ts_stripped) <> 0 ORDER BY file, idx"""),
        "seconds_not_zero_per_file": [list(r) for r in con.execute("""
            SELECT file, count(*), count(DISTINCT ts_raw) FROM t
            WHERE second(ts_stripped) <> 0 GROUP BY 1 ORDER BY 1""").fetchall()],
    }
    # Every off-minute record with its neighbours' timestamps (small: written in full).
    cur = con.execute("""
        SELECT file, idx, ts_raw, v, prev_raw, next_raw, prev_v, next_v FROM (
            SELECT file, idx, ts_raw, v, ts_stripped,
                   lag(ts_raw) OVER w AS prev_raw, lead(ts_raw) OVER w AS next_raw,
                   lag(v) OVER w AS prev_v, lead(v) OVER w AS next_v
            FROM t WINDOW w AS (PARTITION BY file ORDER BY idx))
        WHERE second(ts_stripped) <> 0 ORDER BY file, idx""")
    cols = [d[0] for d in cur.description]
    write_csv(out_dir / "off_minute_records.csv", [dict(zip(cols, r)) for r in cur.fetchall()])
    for name, col in READINGS.items():
        out[f"outside_window_{name}"] = con.execute(f"""
            SELECT count(*), count(DISTINCT file) FROM t
            WHERE {col} < {window_lo} OR {col} >= {window_hi}""").fetchone()
        out[f"outside_window_{name}_examples"] = examples(con, f"""
            SELECT file, idx, ts_raw FROM t WHERE {col} < {window_lo} OR {col} >= {window_hi}
            ORDER BY file, idx""")
    out["min_max_stripped"] = [str(x) for x in con.execute(
        "SELECT min(ts_stripped), max(ts_stripped) FROM t").fetchone()]
    return out


def value_checks(con, documented_range, out_dir) -> dict:
    lo, hi = documented_range
    sentinels = {str(s): con.execute(f"SELECT count(*) FROM t WHERE v = {s}").fetchone()[0]
                 for s in SENTINEL_VALUES}
    out = {
        "summary": dist_summary(con, "t", "v", PERCENTILES),
        "null_or_non_integer": con.execute("SELECT count(*) FROM t WHERE v IS NULL").fetchone()[0],
        "negative": con.execute("SELECT count(*), count(DISTINCT file) FROM t WHERE v < 0").fetchone(),
        "negative_examples": examples(con, "SELECT file, idx, ts_raw, v FROM t WHERE v < 0 ORDER BY file, idx"),
        "sentinel_candidates": sentinels,
        "documented_range": [lo, hi],
        "below_range": con.execute(
            f"SELECT count(*), count(DISTINCT file) FROM t WHERE v < {lo}").fetchone(),
        "above_range": con.execute(
            f"SELECT count(*), count(DISTINCT file) FROM t WHERE v > {hi}").fetchone(),
        "above_range_value_summary": dist_summary(con, "t", "v", PERCENTILES, f"v > {hi}"),
        "below_range_value_counts": value_counts(con, "t", "v", f"v < {lo}"),
        "top_values": value_counts(con, "t", "v", limit=15),
        "highest_examples": examples(con, "SELECT file, idx, ts_raw, v FROM t ORDER BY v DESC, file, idx"),
    }
    pct = ", ".join(f"quantile_cont(v, {p}) AS p{round(p * 100)}" for p in PERCENTILES)
    cur = con.execute(f"""
        SELECT participant_id, count(*) AS records, any_value(unit) AS unit,
               count(*) FILTER (WHERE unit IS NOT NULL) AS records_with_unit,
               min(v) AS min, {pct}, max(v) AS max, round(avg(v), 3) AS mean,
               count(*) FILTER (WHERE v < {lo}) AS below_range,
               count(*) FILTER (WHERE v > {hi}) AS above_range,
               count(*) FILTER (WHERE v = 0) AS zeros
        FROM t GROUP BY 1 ORDER BY 1""")
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    write_csv(out_dir / "per_participant_values.csv", rows)
    return out


def duplicate_checks(con) -> dict:
    out = {"exact_duplicate_records": con.execute("""
        SELECT count(*) - count(DISTINCT (file, rec_text)) FROM t""").fetchone()[0]}
    for name, col in READINGS.items():
        groups = con.execute(f"""
            SELECT file, {col}::VARCHAR, list(idx ORDER BY idx), list(v ORDER BY idx),
                   list(ts_raw ORDER BY idx), count(DISTINCT v) > 1
            FROM t GROUP BY file, {col} HAVING count(*) > 1 ORDER BY file, min(idx)""").fetchall()
        per_file = {}
        for g in groups:
            per_file[g[0]] = per_file.get(g[0], 0) + len(g[2]) - 1
        out[f"key_{name}"] = {
            "groups": len(groups),
            "extra_rows": sum(len(g[2]) - 1 for g in groups),
            "groups_values_differ": sum(1 for g in groups if g[5]),
            "groups_raw_timestamp_strings_differ": sum(1 for g in groups if len(set(g[4])) > 1),
            "extra_rows_per_file": per_file,
            "index_distance_between_copies": value_counts(
                con, f"""(SELECT idx - lag(idx) OVER (PARTITION BY file, {col} ORDER BY idx) d
                          FROM t)""", "d", "d IS NOT NULL"),
            "examples": [{"file": g[0], "timestamp": g[1], "record_indices": g[2],
                          "values": g[3], "raw_timestamps": g[4], "values_differ": g[5]}
                         for g in groups[:MAX_EXAMPLES]],
        }
    return out


def grid_checks(con, out_dir) -> dict:
    expected = STUDY_DAYS * MINUTES_PER_DAY
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE grid AS
        SELECT p AS participant_id, m AS ts
        FROM unnest(?::VARCHAR[]) u(p),
             generate_series(TIMESTAMP '{STUDY_START} 00:00:00',
                             TIMESTAMP '{STUDY_END} 23:59:00', INTERVAL 1 MINUTE) g(m)
    """, [PARTICIPANT_IDS])
    out = {"expected_minutes_per_participant": expected}
    gap_rows = []
    for name, col in READINGS.items():
        con.execute(f"""
            CREATE OR REPLACE TEMP TABLE miss AS
            SELECT g.participant_id, g.ts FROM grid g
            ANTI JOIN t ON t.participant_id = g.participant_id AND t.{col} = g.ts""")
        con.execute(f"""
            CREATE OR REPLACE TEMP TABLE runs AS
            SELECT participant_id, min(ts) AS gap_start, max(ts) AS gap_end, count(*) AS minutes
            FROM (SELECT participant_id, ts,
                         date_diff('minute', TIMESTAMP '{STUDY_START} 00:00:00', ts)
                           - row_number() OVER (PARTITION BY participant_id ORDER BY ts) AS grp
                  FROM miss)
            GROUP BY participant_id, grp""")
        for r in con.execute("""SELECT participant_id, gap_start::VARCHAR, gap_end::VARCHAR, minutes
                                FROM runs ORDER BY 1, 2""").fetchall():
            gap_rows.append({"reading": name, "participant_id": r[0], "gap_start": r[1],
                             "gap_end": r[2], "minutes": r[3]})
        out[name] = {
            "missing_minutes": con.execute("SELECT count(*) FROM miss").fetchone()[0],
            "participants_with_gaps": con.execute(
                "SELECT count(DISTINCT participant_id) FROM miss").fetchone()[0],
            "gap_blocks": con.execute("SELECT count(*) FROM runs").fetchone()[0],
            "gap_length_counts": value_counts(con, "runs", "minutes"),
            "gaps": examples(con, """SELECT participant_id, gap_start::VARCHAR AS gap_start,
                gap_end::VARCHAR AS gap_end, minutes FROM runs ORDER BY participant_id, gap_start"""),
            "records_off_grid": con.execute(f"""SELECT count(*) FROM t ANTI JOIN grid
                ON t.participant_id = grid.participant_id AND t.{col} = grid.ts""").fetchone()[0],
        }
    write_csv(out_dir / "grid_gaps.csv", gap_rows)
    return out


def order_checks(con) -> dict:
    out = {}
    for name, col in READINGS.items():
        con.execute(f"""
            CREATE OR REPLACE TEMP VIEW o AS
            SELECT file, idx, ts_raw, {col} AS ts,
                   lag({col}) OVER (PARTITION BY file ORDER BY idx) AS prev_ts,
                   lag(ts_raw) OVER (PARTITION BY file ORDER BY idx) AS prev_raw
            FROM t""")
        out[name] = {
            "lower_than_previous": con.execute(
                "SELECT count(*), count(DISTINCT file) FROM o WHERE ts < prev_ts").fetchone(),
            "equal_to_previous": con.execute(
                "SELECT count(*), count(DISTINCT file) FROM o WHERE ts = prev_ts").fetchone(),
            "step_from_previous_minutes": value_counts(
                con, "o", "date_diff('minute', prev_ts, ts)", "prev_ts IS NOT NULL", limit=10),
            "lower_examples": examples(con, """SELECT file, idx, ts_raw, prev_raw FROM o
                WHERE ts < prev_ts ORDER BY file, idx"""),
            "equal_examples": examples(con, """SELECT file, idx, ts_raw, prev_raw FROM o
                WHERE ts = prev_ts ORDER BY file, idx"""),
        }
    return out


def run_checks(con, out_dir) -> dict:
    con.execute("""
        CREATE OR REPLACE TEMP TABLE r AS
        SELECT file, participant_id, run_id, any_value(v) AS v, count(*) AS len,
               min(idx) AS first_idx, max(idx) AS last_idx,
               arg_min(ts_raw, idx) AS first_ts, arg_max(ts_raw, idx) AS last_ts
        FROM (SELECT *, sum(CASE WHEN v IS NOT DISTINCT FROM prev THEN 0 ELSE 1 END)
                          OVER (PARTITION BY file ORDER BY idx) AS run_id
              FROM (SELECT *, lag(v) OVER (PARTITION BY file ORDER BY idx) AS prev FROM t))
        GROUP BY file, participant_id, run_id""")
    b = bucket_sql("len")
    dist = con.execute(f"""
        SELECT {b} AS bucket,
               count(*) FILTER (WHERE v = 0) AS runs_value_0,
               sum(len) FILTER (WHERE v = 0) AS records_value_0,
               count(*) FILTER (WHERE v <> 0) AS runs_value_nonzero,
               sum(len) FILTER (WHERE v <> 0) AS records_value_nonzero,
               count(DISTINCT participant_id) FILTER (WHERE v <> 0) AS participants_nonzero
        FROM r GROUP BY 1 ORDER BY 1""")
    cols = [d[0] for d in dist.description]
    dist_rows = [dict(zip(cols, x)) for x in dist.fetchall()]
    write_csv(out_dir / "run_length_distribution.csv", dist_rows)
    longest = examples(con, """SELECT file, v, len, first_idx, last_idx, first_ts, last_ts FROM r
        WHERE v <> 0 ORDER BY len DESC, file, first_idx""", limit=50)
    write_csv(out_dir / "longest_nonzero_runs.csv", longest)
    return {
        "distribution": dist_rows,
        "longest_nonzero_runs": longest[:MAX_EXAMPLES],
        "longest_zero_runs": examples(con, """SELECT file, v, len, first_idx, last_idx, first_ts,
            last_ts FROM r WHERE v = 0 ORDER BY len DESC, file, first_idx"""),
    }


def profile(con, source: str, value_key: str, documented_range, out_dir) -> dict:
    build(con, source, value_key)
    return {
        "records": con.execute("SELECT count(*) FROM t").fetchone()[0],
        "timestamps": timestamp_checks(con, out_dir),
        "values": value_checks(con, documented_range, out_dir),
        "duplicates": duplicate_checks(con),
        "grid": grid_checks(con, out_dir),
        "order": order_checks(con),
        "runs": run_checks(con, out_dir),
    }


def load_minutes(con) -> None:
    """Tables `steps` and `hr` (same columns as `t`), plus `mu`: one row per
    (participant_id, converted minute) with each source's value and record count."""
    build(con, "steps", "steps")
    con.execute("ALTER TABLE t RENAME TO steps")
    build(con, "heart_rate", "heart_rate_bpm")
    con.execute("ALTER TABLE t RENAME TO hr")
    con.execute("""
        CREATE OR REPLACE TABLE mu AS
        WITH s1 AS (SELECT participant_id, ts_converted AS ts, any_value(v) AS v,
                           any_value(unit) AS unit, count(*) AS n FROM steps GROUP BY 1, 2),
             h1 AS (SELECT participant_id, ts_converted AS ts, any_value(v) AS v,
                           count(*) AS n FROM hr GROUP BY 1, 2)
        SELECT participant_id, ts, s1.v AS steps, h1.v AS hr, s1.unit AS unit,
               coalesce(s1.n, 0) AS steps_n, coalesce(h1.n, 0) AS hr_n
        FROM s1 FULL JOIN h1 USING (participant_id, ts)""")
