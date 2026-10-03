"""
40 - sleep.json (all 50 participants): column and row level.

Purpose:  Profile nightly sleep sessions and their nested stages:
          - columns: date (window, per-participant coverage), sleep_onset /
            sleep_end (seconds component, order, session length), efficiency_pct
            and restlessness (distribution, documented 0-1 range for restlessness);
          - stages: stage value distribution, stages per session, stage sequence
            versus the documented light -> deep -> rem -> light -> awake,
            continuity between consecutive stages (gaps / overlaps), duration_min
            versus end_time - start_time, start before end;
          - session versus stage bounds: first stage start versus sleep_onset,
            last stage end and last non-awake stage end versus sleep_end;
          - date versus wake-up timestamp (sleep_end) and onset (night before);
          - efficiency_pct compared with two candidate ratios built from the
            stages (reported for evidence only; no definition is chosen);
          - rows: sessions per participant versus 28, duplicates on the assumed key
            (participant_id, date) and exact duplicates, file order by date,
            sessions overlapping the previous session in time.
          Cross-source checks (survey, heart rate) are Phase 3.
Inputs:   data/raw/wearable_events/P001..P050/sleep.json
Outputs:  analysis/0_profiling/output/40_sleep/
            sessions.csv           one row per session: parsed fields and per-session checks
            stage_sequences.csv    stage sequence -> sessions, participants
            per_participant.csv    sessions, distinct dates, missing dates, duplicates, issues
            checks.json            all aggregates + examples
Findings: SLP-01 .. SLP-07
"""

from common import (connect, dist_summary, load_sleep, out_dir, value_counts, write_csv,
                    write_json)
from config import (MAX_EXAMPLES, PARTICIPANT_IDS, PERCENTILES, RESTLESSNESS_RANGE,
                    SLEEP_SESSIONS_PER_PARTICIPANT, SLEEP_STAGE_ORDER, SLEEP_STAGE_VALUES,
                    STUDY_END, STUDY_START)

OUT = out_dir("40_sleep")


def examples(con, sql: str) -> list[dict]:
    cur = con.execute(sql + f" LIMIT {MAX_EXAMPLES}")
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def main() -> None:
    con = connect()
    load_sleep(con)
    checks: dict = {"assumed_key": ["participant_id", "date"]}

    n_sessions, n_stages = (con.execute("SELECT count(*) FROM s").fetchone()[0],
                            con.execute("SELECT count(*) FROM g").fetchone()[0])
    checks["sessions"], checks["stages"] = n_sessions, n_stages
    checks["unparsed_timestamps"] = con.execute("""
        SELECT (SELECT count(*) FILTER (WHERE onset IS NULL) + count(*) FILTER (WHERE "end" IS NULL) FROM s),
               (SELECT count(*) FILTER (WHERE t0 IS NULL) + count(*) FILTER (WHERE t1 IS NULL) FROM g)
    """).fetchone()

    # --- date ---
    checks["date"] = {
        "min": str(con.execute("SELECT min(date) FROM s").fetchone()[0]),
        "max": str(con.execute("SELECT max(date) FROM s").fetchone()[0]),
        "outside_window": con.execute(f"""SELECT count(*) FROM s WHERE date NOT BETWEEN
            DATE '{STUDY_START}' AND DATE '{STUDY_END}'""").fetchone()[0],
        "outside_window_examples": examples(con, f"""SELECT file, idx, date_raw FROM s
            WHERE date NOT BETWEEN DATE '{STUDY_START}' AND DATE '{STUDY_END}'
            ORDER BY file, idx"""),
    }

    # --- sleep_onset / sleep_end ---
    con.execute("""
        CREATE OR REPLACE TEMP VIEW sx AS
        SELECT *, date_diff('second', onset, "end") / 60.0 AS session_min,
               second(onset) AS onset_sec, second("end") AS end_sec
        FROM s""")
    checks["timestamps"] = {
        "onset_seconds_nonzero": con.execute("SELECT count(*) FROM sx WHERE onset_sec <> 0").fetchone()[0],
        "end_seconds_nonzero": con.execute("SELECT count(*) FROM sx WHERE end_sec <> 0").fetchone()[0],
        "end_seconds_equal_onset_seconds": con.execute(
            "SELECT count(*) FROM sx WHERE end_sec = onset_sec").fetchone()[0],
        "onset_not_before_end": con.execute("SELECT count(*) FROM sx WHERE onset >= \"end\"").fetchone()[0],
        "session_minutes": dist_summary(con, "sx", "session_min", PERCENTILES),
        "session_minutes_non_integer": con.execute(
            "SELECT count(*) FROM sx WHERE session_min <> floor(session_min)").fetchone()[0],
        "onset_hour_counts": value_counts(con, "sx", "hour(onset)", limit=24),
        "end_hour_counts": value_counts(con, "sx", "hour(\"end\")", limit=24),
        "shortest": examples(con, "SELECT file, idx, onset_raw, end_raw, session_min FROM sx "
                                  "ORDER BY session_min, file, idx"),
        "longest": examples(con, "SELECT file, idx, onset_raw, end_raw, session_min FROM sx "
                                 "ORDER BY session_min DESC, file, idx"),
    }

    # --- date versus timestamps (same row) ---
    checks["date_vs_timestamps"] = {
        "end_date_equals_date": con.execute('SELECT count(*) FROM s WHERE "end"::DATE = date').fetchone()[0],
        "end_date_minus_date_days": value_counts(con, "s", 'date_diff(\'day\', date, "end"::DATE)'),
        "onset_date_minus_date_days": value_counts(con, "s", "date_diff('day', date, onset::DATE)"),
        "end_date_not_equal_date_examples": examples(con, """SELECT file, idx, date_raw, onset_raw,
            end_raw FROM s WHERE "end"::DATE <> date ORDER BY file, idx"""),
    }

    # --- efficiency_pct / restlessness ---
    lo, hi = RESTLESSNESS_RANGE
    checks["efficiency_pct"] = {
        **dist_summary(con, "s", "efficiency_pct", PERCENTILES),
        "lt_0": con.execute("SELECT count(*) FROM s WHERE efficiency_pct < 0").fetchone()[0],
        "gt_100": con.execute("SELECT count(*) FROM s WHERE efficiency_pct > 100").fetchone()[0],
        "eq_100": con.execute("SELECT count(*) FROM s WHERE efficiency_pct = 100").fetchone()[0],
        "non_integer_values": con.execute(
            "SELECT count(*) FROM s WHERE efficiency_pct <> floor(efficiency_pct)").fetchone()[0],
        "value_counts": value_counts(con, "s", "efficiency_pct"),
        "below_100_sessions_participants": con.execute(
            "SELECT count(*), count(DISTINCT participant_id) FROM s WHERE efficiency_pct < 100").fetchone(),
        "between_50_and_80_exclusive": con.execute(
            "SELECT count(*) FROM s WHERE efficiency_pct > 50 AND efficiency_pct < 80").fetchone()[0],
        "eq_50_sessions_participants": con.execute(
            "SELECT count(*), count(DISTINCT participant_id) FROM s WHERE efficiency_pct = 50").fetchone(),
        "eq_50_examples": examples(con, """SELECT file, idx, date_raw, efficiency_pct FROM s
            WHERE efficiency_pct = 50 ORDER BY file, idx"""),
        "decimals": value_counts(con, "s", "len(split_part(regexp_extract(rec_text, "
                                           "'\"efficiency_pct\":([0-9.eE+-]+)', 1), '.', 2))"),
    }
    checks["restlessness"] = {
        **dist_summary(con, "s", "restlessness", PERCENTILES),
        "documented_range": [lo, hi],
        "below_range": con.execute(f"SELECT count(*) FROM s WHERE restlessness < {lo}").fetchone()[0],
        "above_range": con.execute(f"SELECT count(*) FROM s WHERE restlessness > {hi}").fetchone()[0],
        "out_of_range_examples": examples(con, f"""SELECT file, idx, restlessness FROM s
            WHERE restlessness NOT BETWEEN {lo} AND {hi} ORDER BY file, idx"""),
    }

    # --- Stages: values, counts, sequence ---
    checks["stage_values"] = value_counts(con, "g", "stage")
    checks["stage_values_undocumented"] = con.execute(
        f"SELECT count(*) FROM g WHERE stage NOT IN ({', '.join(repr(v) for v in SLEEP_STAGE_VALUES)})"
    ).fetchone()[0]
    checks["stages_per_session"] = value_counts(con, "s", "n_stages")
    documented_seq = ">".join(SLEEP_STAGE_ORDER)
    con.execute("""
        CREATE OR REPLACE TEMP TABLE seq AS
        SELECT file, idx, string_agg(stage, '>' ORDER BY k) AS sequence FROM g GROUP BY 1, 2""")
    seq_rows = con.execute(f"""
        SELECT sequence, sequence = '{documented_seq}' AS documented, count(*) AS sessions,
               count(DISTINCT file) AS participants,
               list(file || '#' || idx ORDER BY file, idx)[1:5] AS examples
        FROM seq GROUP BY 1 ORDER BY 3 DESC, 1""").fetchall()
    write_csv(OUT / "stage_sequences.csv", [dict(zip(
        ["sequence", "documented", "sessions", "participants", "examples"], r)) for r in seq_rows])
    checks["stage_sequence_not_documented"] = sum(r[2] for r in seq_rows if not r[1])

    # --- Stages: timing ---
    con.execute("""
        CREATE OR REPLACE TEMP VIEW gx AS
        SELECT *, date_diff('second', t0, t1) AS span_sec,
               date_diff('second', lag(t1) OVER w, t0) AS gap_from_prev_sec
        FROM g WINDOW w AS (PARTITION BY file, idx ORDER BY k)""")
    checks["stage_timing"] = {
        "start_not_before_end": con.execute("SELECT count(*) FROM gx WHERE t0 >= t1").fetchone()[0],
        "span_not_whole_minutes": con.execute("SELECT count(*) FROM gx WHERE span_sec % 60 <> 0").fetchone()[0],
        "duration_min_minus_span_min": value_counts(con, "gx", "duration_min - span_sec / 60.0"),
        "duration_mismatch_examples": examples(con, """SELECT file, idx, k, stage, t0, t1,
            duration_min, span_sec / 60.0 AS span_min FROM gx
            WHERE duration_min * 60 <> span_sec ORDER BY file, idx, k"""),
        "duration_min_le_0": con.execute("SELECT count(*) FROM gx WHERE duration_min <= 0").fetchone()[0],
        "duration_min_by_stage": {st: dist_summary(con, "gx", "duration_min", PERCENTILES,
                                                   f"stage = '{st}'")
                                  for st in SLEEP_STAGE_VALUES},
        "gap_from_previous_stage_sec": value_counts(con, "gx", "gap_from_prev_sec",
                                                    "gap_from_prev_sec IS NOT NULL"),
        "gap_examples": examples(con, """SELECT file, idx, k, stage, t0, gap_from_prev_sec FROM gx
            WHERE gap_from_prev_sec <> 0 ORDER BY file, idx, k"""),
    }

    # --- Session bounds versus stage bounds ---
    con.execute("""
        CREATE OR REPLACE TEMP TABLE b AS
        SELECT s.file, s.idx, s.participant_id, s.date, s.onset, s."end", s.efficiency_pct,
               s.n_stages,
               min(g.t0) AS first_start, max(g.t1) AS last_end,
               max(g.t1) FILTER (WHERE g.stage <> 'awake') AS last_sleep_end,
               min(g.t0) FILTER (WHERE g.stage = 'awake') AS first_awake_start,
               sum(g.duration_min) AS stage_min,
               sum(g.duration_min) FILTER (WHERE g.stage <> 'awake') AS non_awake_min,
               sum(g.duration_min) FILTER (WHERE g.stage = 'awake') AS awake_min,
               sum(g.duration_min) FILTER (WHERE g.stage = 'deep') AS deep_min,
               date_diff('second', s.onset, s."end") / 60.0 AS session_min
        FROM s JOIN g USING (file, idx) GROUP BY ALL""")
    checks["bounds"] = {
        "first_stage_start_minus_onset_sec": value_counts(con, "b", "date_diff('second', onset, first_start)"),
        "last_stage_end_minus_sleep_end_min": dist_summary(
            con, "b", "date_diff('second', \"end\", last_end) / 60.0", PERCENTILES),
        "last_stage_end_equals_sleep_end": con.execute(
            'SELECT count(*) FROM b WHERE last_end = "end"').fetchone()[0],
        "last_non_awake_end_minus_sleep_end_sec": value_counts(
            con, "b", "date_diff('second', \"end\", last_sleep_end)"),
        "first_awake_start_minus_sleep_end_sec": value_counts(
            con, "b", "date_diff('second', \"end\", first_awake_start)"),
        "examples_last_end_after_sleep_end": examples(con, """SELECT file, idx, "end", last_end,
            last_sleep_end FROM b WHERE last_end <> "end" ORDER BY file, idx"""),
        "sleep_end_not_at_last_non_awake_end": examples(con, """SELECT file, idx, date::VARCHAR AS date,
            onset::VARCHAR AS onset, "end"::VARCHAR AS sleep_end,
            last_sleep_end::VARCHAR AS last_non_awake_end, last_end::VARCHAR AS last_stage_end,
            round(date_diff('second', last_sleep_end, "end") / 3600.0, 2) AS hours_after
            FROM b WHERE last_sleep_end <> "end" ORDER BY file, idx"""),
    }

    # --- Derived metrics (as described in the dictionary) and efficiency candidates ---
    con.execute("""
        CREATE OR REPLACE TEMP VIEW e AS
        SELECT *, 100.0 * non_awake_min / session_min AS cand_a,
                  100.0 * non_awake_min / stage_min AS cand_b
        FROM b""")
    checks["derived"] = {
        "total_sleep_min_(sum_non_awake)": dist_summary(con, "b", "non_awake_min", PERCENTILES),
        "awake_min": dist_summary(con, "b", "awake_min", PERCENTILES),
        "deep_pct_of_non_awake": dist_summary(con, "b", "100.0 * deep_min / non_awake_min", PERCENTILES),
        "deep_pct_highest": examples(con, """SELECT file, idx, round(100.0 * deep_min / non_awake_min, 2)
            AS deep_pct FROM b ORDER BY deep_min / non_awake_min DESC, file, idx"""),
        "non_awake_min_minus_session_min": value_counts(con, "b", "non_awake_min - session_min"),
        "candidate_a": "100 * non_awake_min / (sleep_end - sleep_onset in minutes)",
        "candidate_b": "100 * non_awake_min / sum(all stage duration_min)",
        "abs_diff_efficiency_vs_a": dist_summary(con, "e", "abs(efficiency_pct - cand_a)", PERCENTILES),
        "abs_diff_efficiency_vs_b": dist_summary(con, "e", "abs(efficiency_pct - cand_b)", PERCENTILES),
        "within_0.1_of_a": con.execute("SELECT count(*) FROM e WHERE abs(efficiency_pct - cand_a) <= 0.1").fetchone()[0],
        "within_0.1_of_b": con.execute("SELECT count(*) FROM e WHERE abs(efficiency_pct - cand_b) <= 0.1").fetchone()[0],
        "examples": examples(con, """SELECT file, idx, efficiency_pct, round(cand_a, 2) AS cand_a,
            round(cand_b, 2) AS cand_b, non_awake_min, awake_min, session_min FROM e
            ORDER BY file, idx"""),
    }

    # --- Rows: duplicates, coverage, order, overlap ---
    dup = con.execute("""
        SELECT participant_id, date::VARCHAR, list(idx ORDER BY idx), any_value(file),
               count(DISTINCT rec_text) > 1
        FROM s GROUP BY 1, 2 HAVING count(*) > 1 ORDER BY 1, 2""").fetchall()
    checks["duplicates"] = {
        "key_groups": len(dup),
        "key_rows": sum(len(d[2]) for d in dup),
        "key_groups_values_differ": sum(1 for d in dup if d[4]),
        "exact_duplicate_records": con.execute(
            "SELECT count(*) - count(DISTINCT (participant_id, rec_text)) FROM s").fetchone()[0],
        "examples": [{"participant_id": d[0], "date": d[1], "record_indices": d[2],
                      "file": d[3], "values_differ": d[4]} for d in dup[:MAX_EXAMPLES]],
    }
    checks["order"] = {
        "records_with_date_lower_than_previous": con.execute("""
            SELECT count(*) FROM (SELECT date, lag(date) OVER (PARTITION BY file ORDER BY idx) p FROM s)
            WHERE date < p""").fetchone()[0],
        "records_with_date_equal_previous": con.execute("""
            SELECT count(*) FROM (SELECT date, lag(date) OVER (PARTITION BY file ORDER BY idx) p FROM s)
            WHERE date = p""").fetchone()[0],
        "examples": examples(con, """SELECT file, idx, date, p AS previous_date FROM (
            SELECT file, idx, date, lag(date) OVER (PARTITION BY file ORDER BY idx) p FROM s)
            WHERE date <= p ORDER BY file, idx"""),
    }
    checks["overlap_with_previous_session"] = {
        "sessions": con.execute("""SELECT count(*) FROM (SELECT onset, lag("end") OVER
            (PARTITION BY participant_id ORDER BY onset, idx) p FROM s) WHERE onset < p""").fetchone()[0],
        "examples": examples(con, """SELECT file, idx, onset, p AS previous_end FROM (
            SELECT file, idx, onset, lag("end") OVER (PARTITION BY participant_id ORDER BY onset, idx) p
            FROM s) WHERE onset < p ORDER BY file, idx"""),
    }
    pp = con.execute(f"""
        WITH grid AS (SELECT p AS participant_id, d::DATE AS d
                      FROM unnest(?::VARCHAR[]) t(p),
                           generate_series(DATE '{STUDY_START}', DATE '{STUDY_END}', INTERVAL 1 DAY) g(d)),
        miss AS (SELECT participant_id, list(d::VARCHAR ORDER BY d) m FROM grid
                 ANTI JOIN s ON s.participant_id = grid.participant_id AND s.date = grid.d GROUP BY 1)
        SELECT p.participant_id, count(s.idx), count(DISTINCT s.date),
               count(s.idx) - count(DISTINCT s.date), coalesce(any_value(m.m), [])
        FROM unnest(?::VARCHAR[]) p(participant_id)
        LEFT JOIN s USING (participant_id) LEFT JOIN miss m USING (participant_id)
        GROUP BY 1 ORDER BY 1""", [PARTICIPANT_IDS, PARTICIPANT_IDS]).fetchall()
    pp_rows = [dict(zip(["participant_id", "sessions", "distinct_dates", "duplicate_dates",
                         "missing_dates"], r)) for r in pp]
    write_csv(OUT / "per_participant.csv", pp_rows)
    checks["coverage"] = {
        "expected_sessions_per_participant": SLEEP_SESSIONS_PER_PARTICIPANT,
        "sessions_per_participant": value_counts(con, "(SELECT participant_id, count(*) n FROM s GROUP BY 1)", "n"),
        "participants_with_missing_dates": sum(1 for r in pp_rows if r["missing_dates"]),
        "participant_dates_missing": sum(len(r["missing_dates"]) for r in pp_rows),
        "missing_examples": [r for r in pp_rows if r["missing_dates"]][:MAX_EXAMPLES],
    }

    # --- Per-session detail ---
    detail = con.execute(f"""
        SELECT b.file, b.idx, b.participant_id, b.date::VARCHAR AS date, b.onset::VARCHAR AS onset,
               b."end"::VARCHAR AS sleep_end, b.session_min, b.n_stages, sq.sequence,
               sq.sequence = '{documented_seq}' AS sequence_documented,
               b.first_start::VARCHAR AS first_stage_start, b.last_end::VARCHAR AS last_stage_end,
               b.last_sleep_end::VARCHAR AS last_non_awake_end, b.non_awake_min, b.awake_min,
               b.efficiency_pct, round(100.0 * b.non_awake_min / b.session_min, 2) AS cand_a,
               round(100.0 * b.non_awake_min / b.stage_min, 2) AS cand_b
        FROM b JOIN seq sq USING (file, idx) ORDER BY b.file, b.idx""")
    cols = [d[0] for d in detail.description]
    write_csv(OUT / "sessions.csv", [dict(zip(cols, r)) for r in detail.fetchall()])

    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}"[:3000])
    print("== stage sequences")
    for r in seq_rows[:15]:
        print("  ", r[:4])


if __name__ == "__main__":
    main()
