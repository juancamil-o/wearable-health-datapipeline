"""
50 - steps.json (all 50 participants): column and row level.

Purpose:  Per-minute step counts, profiled with the shared checks in timeseries.py
          (timestamp formats, window, whole minutes; value distribution, negatives,
          sentinels, values above the documented 0-30 steps/min; duplicates on
          (participant_id, timestamp) with record positions; per-minute grid gaps;
          file order; runs of identical consecutive values), plus:
          - records tagged `_unit = "steps_per_hour"` (INV-07) versus untagged
            records: value distributions side by side, and the untagged records
            inside tagged files.
Inputs:   data/raw/wearable_events/P001..P050/steps.json
Outputs:  analysis/0_profiling/output/50_steps/
            per_participant_values.csv     per participant: counts, percentiles, range counts
            grid_gaps.csv                  every contiguous block of missing minutes
            off_minute_records.csv         every record whose timestamp has seconds != 00
            run_length_distribution.csv    run-length buckets, value 0 vs non-zero
            longest_nonzero_runs.csv       50 longest runs of a repeated non-zero value
            checks.json                    all aggregates + examples
Findings: STP-01 .. STP-07
"""

from common import connect, dist_summary, out_dir, write_json
from config import PERCENTILES, STEPS_EXPECTED_RATE
from timeseries import examples, profile

OUT = out_dir("50_steps")


def main() -> None:
    con = connect()
    checks = profile(con, "steps", "steps", STEPS_EXPECTED_RATE, OUT)
    checks["assumed_key"] = ["participant_id", "timestamp"]

    tagged_files = "(SELECT DISTINCT file FROM t WHERE unit IS NOT NULL)"
    checks["unit_tag"] = {
        "tagged_records": dist_summary(con, "t", "v", PERCENTILES, "unit IS NOT NULL"),
        "untagged_records_in_tagged_files": examples(con, f"""
            SELECT file, idx, ts_raw, v FROM t WHERE unit IS NULL AND file IN {tagged_files}
            ORDER BY file, idx"""),
        "records_in_untagged_files": dist_summary(
            con, "t", "v", PERCENTILES, f"file NOT IN {tagged_files}"),
        "nonzero_tagged": dist_summary(con, "t", "v", PERCENTILES, "unit IS NOT NULL AND v > 0"),
        "nonzero_untagged_files": dist_summary(
            con, "t", "v", PERCENTILES, f"file NOT IN {tagged_files} AND v > 0"),
        "tagged_nonzero_multiple_of_60": con.execute(
            "SELECT count(*) FILTER (WHERE v % 60 = 0), count(*) FROM t WHERE unit IS NOT NULL AND v > 0"
        ).fetchone(),
        "untagged_files_above_30": con.execute(f"""SELECT count(*), count(DISTINCT file) FROM t
            WHERE file NOT IN {tagged_files} AND v > 30""").fetchone(),
        "untagged_files_above_30_excluding_1e6": dist_summary(con, "t", "v", PERCENTILES,
            f"file NOT IN {tagged_files} AND v > 30 AND v < 1000000"),
        "daily_total_tagged": dist_summary(con, f"""(SELECT file, ts_stripped::DATE d, sum(v) s
            FROM t WHERE file IN {tagged_files} GROUP BY 1, 2)""", "s", PERCENTILES),
        "daily_total_untagged_files": dist_summary(con, f"""(SELECT file, ts_stripped::DATE d, sum(v) s
            FROM t WHERE file NOT IN {tagged_files} GROUP BY 1, 2)""", "s", PERCENTILES),
    }
    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}"[:4000])


if __name__ == "__main__":
    main()
