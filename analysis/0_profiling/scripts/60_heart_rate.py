"""
60 - heart_rate.json (all 50 participants): column and row level.

Purpose:  Per-minute heart rate, profiled with the shared checks in timeseries.py
          (timestamp formats incl. Z-suffixed values read two ways, window, whole
          minutes; value distribution, negatives, sentinels, values outside the
          documented 40-200 bpm; duplicates on (participant_id, timestamp) with
          record positions; per-minute grid gaps; file order; runs of identical
          consecutive values, the documented "stuck sensor" signature), plus:
          - readings above each participant's max_heart_rate (participants.csv),
            next to readings above 200, for the PAR-06 decision (counts only);
          - the Z-suffixed blocks: their neighbours and what each reading of Z
            does to the grid around them;
          - hour-of-day profile: median HR per participant and local hour, and each
            participant's spread between its highest and lowest hourly median.
Inputs:   data/raw/wearable_events/P001..P050/heart_rate.json
          data/raw/participants/participants.csv (max_heart_rate only)
Outputs:  analysis/0_profiling/output/60_heart_rate/
            per_participant_values.csv     per participant: counts, percentiles, range counts
            grid_gaps.csv                  every contiguous block of missing minutes, per Z reading
            off_minute_records.csv         every record whose timestamp has seconds != 00
            run_length_distribution.csv    run-length buckets, value 0 vs non-zero
            longest_nonzero_runs.csv       50 longest runs of a repeated non-zero value
            hourly_median_by_participant.csv  participant x local hour -> median HR
            checks.json                    all aggregates + examples
Findings: HR-01 .. HR-06
"""

from common import connect, out_dir, write_csv, write_json
from config import CSV_FILES, HR_EXPECTED_RANGE, RAW_DIR
from timeseries import examples, profile

OUT = out_dir("60_heart_rate")


def main() -> None:
    con = connect()
    checks = profile(con, "heart_rate", "heart_rate_bpm", HR_EXPECTED_RANGE, OUT)
    checks["assumed_key"] = ["participant_id", "timestamp"]
    lo, hi = HR_EXPECTED_RANGE

    # --- Readings versus per-participant max_heart_rate (PAR-06) ---
    con.execute("""CREATE OR REPLACE TABLE p AS SELECT participant_id,
                   max_heart_rate::BIGINT AS mhr FROM read_csv(?, all_varchar=true)""",
                [str(RAW_DIR / CSV_FILES["participants"])])
    r = con.execute(f"""
        SELECT count(*) FILTER (WHERE v > {hi}),
               count(DISTINCT participant_id) FILTER (WHERE v > {hi}),
               count(*) FILTER (WHERE v > mhr),
               count(DISTINCT participant_id) FILTER (WHERE v > mhr),
               count(*) FILTER (WHERE v > mhr AND v <= {hi}),
               count(*) FILTER (WHERE v > {hi} AND v <= mhr),
               count(*) FILTER (WHERE v > {hi} OR v > mhr),
               count(*) FILTER (WHERE v > {hi} AND v > mhr)
        FROM t JOIN p USING (participant_id)""").fetchone()
    checks["vs_max_heart_rate"] = dict(zip(
        ["above_200", "above_200_participants", "above_max_hr", "above_max_hr_participants",
         "above_max_hr_but_le_200", "above_200_but_le_max_hr", "above_either", "above_both"], r))
    checks["vs_max_heart_rate"]["examples_above_max_hr"] = examples(con, f"""
        SELECT file, idx, ts_raw, v, mhr FROM t JOIN p USING (participant_id)
        WHERE v > mhr ORDER BY v DESC, file, idx""")
    checks["vs_max_heart_rate"]["above_max_hr_value_counts"] = [list(x) for x in con.execute(
        """SELECT v, count(*) FROM t JOIN p USING (participant_id) WHERE v > mhr
           GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 15""").fetchall()]

    # --- Hour-of-day profile per participant (local time, converted Z reading) ---
    hourly = con.execute("""
        SELECT participant_id, hour(ts_converted) AS hour, median(v) AS median_hr, count(*) AS records
        FROM t GROUP BY 1, 2 ORDER BY 1, 2""").fetchall()
    write_csv(OUT / "hourly_median_by_participant.csv",
              [dict(zip(["participant_id", "hour", "median_hr", "records"], r)) for r in hourly])
    spread = con.execute("""
        SELECT participant_id, min(m) AS min_hourly_median, max(m) AS max_hourly_median,
               max(m) - min(m) AS spread
        FROM (SELECT participant_id, hour(ts_converted) h, median(v) m FROM t GROUP BY 1, 2)
        GROUP BY 1 ORDER BY spread DESC, participant_id""").fetchall()
    checks["hourly_median_spread"] = {
        "largest": [list(r) for r in spread[:8]],
        "distribution_of_spread": [list(r) for r in con.execute("""
            SELECT spread, count(*) FROM (
                SELECT participant_id, max(m) - min(m) AS spread
                FROM (SELECT participant_id, hour(ts_converted) h, median(v) m FROM t GROUP BY 1, 2)
                GROUP BY 1)
            GROUP BY 1 ORDER BY 1""").fetchall()],
    }

    # --- Z blocks: neighbours ---
    checks["z_blocks"] = examples(con, """
        WITH z AS (SELECT file, min(idx) a, max(idx) b FROM t WHERE has_z GROUP BY 1)
        SELECT z.file, z.a AS first_z_idx, z.b AS last_z_idx,
               (SELECT ts_raw FROM t WHERE t.file = z.file AND t.idx = z.a - 1) AS before_raw,
               (SELECT ts_raw FROM t WHERE t.file = z.file AND t.idx = z.a) AS first_z_raw,
               (SELECT ts_raw FROM t WHERE t.file = z.file AND t.idx = z.b) AS last_z_raw,
               (SELECT ts_raw FROM t WHERE t.file = z.file AND t.idx = z.b + 1) AS after_raw
        FROM z ORDER BY 1""")

    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}"[:4000])


if __name__ == "__main__":
    main()
