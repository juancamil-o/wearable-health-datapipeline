"""
30 - wellness_survey.csv: column and row level.

Purpose:  Profile every column of wellness_survey.csv on the raw strings:
          - all columns: empty values, whitespace padding, distinct counts, values
            that do not parse as the documented type;
          - participant_id: pattern, coverage of P001-P050, rows per participant;
          - date: format, range, values outside the study window;
          - scores: full value distribution, percentiles, values outside the
            documented ranges, sentinel candidates;
          - rows: exact duplicates and duplicates on the assumed key
            (participant_id, date), with the line of every copy and whether the
            copies differ; per-participant coverage of the 28 study dates;
            rows out of (participant_id, date) order relative to the previous row.
Inputs:   data/raw/health_summaries/wellness_survey.csv
Outputs:  analysis/0_profiling/output/30_wellness_survey/
            column_profile.csv        one row per column
            score_distributions.csv   (score, raw value) -> rows, in documented range?
            numeric_summary.csv       one row per score
            coverage_by_participant.csv  rows, distinct in-window dates, missing dates, duplicates
            duplicate_keys.csv        every row belonging to a duplicated (participant_id, date)
            checks.json               identifiers, dates, ranges, duplicates, order + examples
Findings: WEL-01 .. WEL-04
"""

from common import (column_profile, connect, duplicate_report, load_csv_raw,
                    numeric_summary, out_dir, rel, value_distribution, write_csv,
                    write_json)
from config import (CSV_FILES, CSV_SCHEMAS, DOCUMENTED_FORMATS, MAX_EXAMPLES,
                    PARTICIPANT_ID_PATTERN, PARTICIPANT_IDS, PERCENTILES, RAW_DIR,
                    SCORE_RANGES, SENTINEL_VALUES, STUDY_END, STUDY_START)

NAME = "wellness_survey"
OUT = out_dir("30_wellness_survey")
PATH = RAW_DIR / CSV_FILES[NAME]
SCHEMA = CSV_SCHEMAS[NAME]
T = "w"
DATE_RE = DOCUMENTED_FORMATS["date"]
KEY = ["participant_id", "date"]


def main() -> None:
    con = connect()
    header = load_csv_raw(con, PATH, T)
    checks: dict = {"file": rel(PATH), "assumed_key": KEY}
    n_rows = con.execute(f"SELECT count(*) FROM {T}").fetchone()[0]

    profile = column_profile(con, T, SCHEMA, {"date": DATE_RE})
    write_csv(OUT / "column_profile.csv", profile)

    # --- participant_id ---
    pids = {r[0] for r in con.execute(f"SELECT DISTINCT participant_id FROM {T}").fetchall()}
    per_pid = con.execute(f"""
        SELECT n, count(*) FROM (SELECT participant_id, count(*) n FROM {T} GROUP BY 1)
        GROUP BY 1 ORDER BY 1""").fetchall()
    checks["participant_id"] = {
        "not_matching_pattern": con.execute(
            f"SELECT count(*) FROM {T} WHERE NOT regexp_full_match(participant_id, ?)",
            [PARTICIPANT_ID_PATTERN]).fetchone()[0],
        "expected_ids_missing": sorted(set(PARTICIPANT_IDS) - pids),
        "ids_outside_expected_range": sorted(pids - set(PARTICIPANT_IDS)),
        "rows_per_participant_distribution": {n: c for n, c in per_pid},
    }

    # Rows whose participant_id is outside P001-P050: where they are and what they hold.
    unknown = {}
    for pid in sorted(pids - set(PARTICIPANT_IDS)):
        r = con.execute(f"""
            SELECT count(*), min(line), max(line), max(line) - min(line) + 1,
                   min(date), max(date), count(DISTINCT date)
            FROM {T} WHERE participant_id = ?""", [pid]).fetchone()
        # Same date and identical four scores in a known participant's row?
        same = con.execute(f"""
            SELECT k.participant_id, count(*) FROM {T} u JOIN {T} k
              ON u.date = k.date AND k.participant_id <> u.participant_id
             AND u.fatigue_score = k.fatigue_score AND u.stress_score = k.stress_score
             AND u.readiness_score = k.readiness_score
             AND u.sleep_quality_score = k.sleep_quality_score
            WHERE u.participant_id = ? GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5""", [pid]).fetchall()
        unknown[pid] = {
            "rows": r[0], "first_line": r[1], "last_line": r[2], "line_span": r[3],
            "min_date": r[4], "max_date": r[5], "distinct_dates": r[6],
            "known_participants_with_identical_scores_same_date": same,
            "examples": [dict(zip(["line", *header], x)) for x in con.execute(
                f"SELECT * FROM {T} WHERE participant_id = ? ORDER BY line LIMIT {MAX_EXAMPLES}",
                [pid]).fetchall()],
        }
    checks["participant_id"]["unknown_ids"] = unknown

    # --- date ---
    r = con.execute(f"""
        WITH x AS (SELECT line, participant_id, date::DATE AS d FROM {T}
                   WHERE regexp_full_match(date, '{DATE_RE}'))
        SELECT count(*), min(d)::VARCHAR, max(d)::VARCHAR, count(DISTINCT d),
               count(*) FILTER (WHERE d < DATE '{STUDY_START}'),
               count(*) FILTER (WHERE d > DATE '{STUDY_END}'),
               list({{'line': line, 'participant_id': participant_id, 'date': d::VARCHAR}}
                    ORDER BY line) FILTER (WHERE d NOT BETWEEN DATE '{STUDY_START}'
                                                       AND DATE '{STUDY_END}')
        FROM x""").fetchone()
    checks["date"] = {"valid_dates": r[0], "min": r[1], "max": r[2], "distinct": r[3],
                      "before_window": r[4], "after_window": r[5],
                      "outside_window_examples": (r[6] or [])[:MAX_EXAMPLES]}

    # --- Scores ---
    dist, numeric, out_of_range = [], [], {}
    for col, (lo, hi) in SCORE_RANGES.items():
        allowed = [str(v) for v in range(lo, hi + 1)]
        dist += value_distribution(con, T, f'"{col}"', col, "value", allowed, MAX_EXAMPLES)
        numeric.append(numeric_summary(con, T, col, PERCENTILES, SENTINEL_VALUES))
        rows = con.execute(f"""
            SELECT line, participant_id, date, "{col}" FROM {T}
            WHERE regexp_full_match("{col}", '^-?\\d+$')
              AND "{col}"::BIGINT NOT BETWEEN {lo} AND {hi}
            ORDER BY line""").fetchall()
        out_of_range[col] = {
            "documented_range": [lo, hi], "rows": len(rows),
            "participants": len({x[1] for x in rows}),
            "values": sorted({x[3] for x in rows}),
            "examples": [dict(zip(["line", "participant_id", "date", "value"], x))
                         for x in rows[:MAX_EXAMPLES]],
        }
    write_csv(OUT / "score_distributions.csv", dist)
    write_csv(OUT / "numeric_summary.csv", numeric)
    checks["scores_out_of_range"] = out_of_range
    any_oor = " OR ".join(
        f'("{c}"::BIGINT NOT BETWEEN {lo} AND {hi})' for c, (lo, hi) in SCORE_RANGES.items())
    checks["rows_with_any_score_out_of_range"] = con.execute(
        f"SELECT count(*), count(DISTINCT participant_id) FROM {T} WHERE {any_oor}").fetchone()

    # --- Duplicates ---
    checks["duplicates"] = {
        "exact_rows": duplicate_report(con, T, header, header, MAX_EXAMPLES),
        "participant_id_date": duplicate_report(con, T, KEY, header, MAX_EXAMPLES),
    }
    dup_rows = con.execute(f"""
        SELECT t.* FROM {T} t JOIN (SELECT participant_id, date FROM {T}
                                    GROUP BY 1, 2 HAVING count(*) > 1) k USING (participant_id, date)
        ORDER BY participant_id, date, line""").fetchall()
    write_csv(OUT / "duplicate_keys.csv", [dict(zip(["line", *header], r)) for r in dup_rows])
    # How copies differ: which columns vary inside each duplicated key.
    diff_cols = {}
    for col in header:
        if col in KEY:
            continue
        diff_cols[col] = con.execute(f"""
            SELECT count(*) FROM (SELECT participant_id, date FROM {T} GROUP BY 1, 2
                                  HAVING count(*) > 1 AND count(DISTINCT "{col}") > 1)""").fetchone()[0]
    checks["duplicates"]["participant_id_date"]["groups_where_column_differs"] = diff_cols
    checks["duplicates"]["participant_id_date"]["participants"] = con.execute(f"""
        SELECT count(DISTINCT participant_id) FROM (SELECT participant_id, date FROM {T}
        GROUP BY 1, 2 HAVING count(*) > 1)""").fetchone()[0]
    # Position of the copies: adjacent lines or far apart?
    checks["duplicates"]["participant_id_date"]["copy_line_gaps"] = dict(con.execute(f"""
        SELECT gap, count(*) FROM (
            SELECT line - lag(line) OVER (PARTITION BY participant_id, date ORDER BY line) AS gap
            FROM {T}) WHERE gap IS NOT NULL GROUP BY 1 ORDER BY 1""").fetchall())

    # --- Coverage of the 28 study dates per participant ---
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE grid AS
        SELECT p.participant_id, d::DATE AS d
        FROM (SELECT unnest(?::VARCHAR[]) AS participant_id) p,
             generate_series(DATE '{STUDY_START}', DATE '{STUDY_END}', INTERVAL 1 DAY) g(d)
    """, [PARTICIPANT_IDS])
    cov = con.execute(f"""
        WITH x AS (SELECT participant_id, date::DATE AS d FROM {T}
                   WHERE regexp_full_match(date, '{DATE_RE}')),
        miss AS (SELECT g.participant_id, list(g.d::VARCHAR ORDER BY g.d) AS missing
                 FROM grid g ANTI JOIN x ON g.participant_id = x.participant_id AND g.d = x.d
                 GROUP BY 1),
        agg AS (SELECT participant_id, count(*) AS rows, count(DISTINCT d) AS distinct_dates,
                       count(*) - count(DISTINCT d) AS duplicate_rows,
                       count(*) FILTER (WHERE d NOT BETWEEN DATE '{STUDY_START}'
                                                     AND DATE '{STUDY_END}') AS outside_window
                FROM x GROUP BY 1)
        SELECT p.participant_id, coalesce(a.rows, 0), coalesce(a.distinct_dates, 0),
               coalesce(a.duplicate_rows, 0), coalesce(a.outside_window, 0),
               coalesce(len(m.missing), 0), coalesce(m.missing, [])
        FROM (SELECT unnest(?::VARCHAR[]) AS participant_id) p
        LEFT JOIN agg a USING (participant_id) LEFT JOIN miss m USING (participant_id)
        ORDER BY 1""", [PARTICIPANT_IDS]).fetchall()
    cov_rows = [dict(zip(["participant_id", "rows", "distinct_dates", "duplicate_rows",
                          "outside_window", "missing_window_dates", "missing_dates"], r))
                for r in cov]
    write_csv(OUT / "coverage_by_participant.csv", cov_rows)
    checks["coverage"] = {
        "participant_dates_expected": len(PARTICIPANT_IDS) * 28,
        "participant_dates_present": sum(r["distinct_dates"] - r["outside_window"] for r in cov_rows),
        "participant_dates_missing": sum(r["missing_window_dates"] for r in cov_rows),
        "participants_with_missing_dates": sum(1 for r in cov_rows if r["missing_window_dates"]),
        "participants_with_duplicate_rows": sum(1 for r in cov_rows if r["duplicate_rows"]),
        "missing_examples": [{"participant_id": r["participant_id"], "missing": r["missing_dates"]}
                             for r in cov_rows if r["missing_window_dates"]][:MAX_EXAMPLES],
    }

    # --- File order: row whose (participant_id, date) is lower than the previous row's ---
    disorder = con.execute(f"""
        SELECT line, participant_id, date, prev_pid, prev_date FROM (
            SELECT line, participant_id, date,
                   lag(participant_id) OVER (ORDER BY line) AS prev_pid,
                   lag(date) OVER (ORDER BY line) AS prev_date FROM {T})
        WHERE prev_pid IS NOT NULL AND (participant_id < prev_pid
              OR (participant_id = prev_pid AND date < prev_date))
        ORDER BY line""").fetchall()
    checks["order"] = {
        "rows_lower_than_previous": len(disorder),
        "examples": [dict(zip(["line", "participant_id", "date", "prev_participant_id",
                               "prev_date"], x)) for x in disorder[:MAX_EXAMPLES]],
    }
    checks["rows"] = n_rows
    write_json(OUT / "checks.json", checks)

    print("== column_profile")
    for r in profile:
        print(" ", r)
    print("== score distributions")
    for r in dist:
        print(f"  {r['column']} {r['value']}: {r['rows']} documented={r['documented']}")
    print("== numeric")
    for r in numeric:
        print(" ", {k: v for k, v in r.items() if not k.startswith("eq_") or v})
    for k in ("participant_id", "date", "scores_out_of_range", "rows_with_any_score_out_of_range",
              "coverage", "order"):
        print(f"== {k}:", checks[k])
    for k, v in checks["duplicates"].items():
        print(f"== duplicates on {k}:", {kk: vv for kk, vv in v.items() if kk != "examples"})
        print("   ", v["examples"][:5])


if __name__ == "__main__":
    main()
