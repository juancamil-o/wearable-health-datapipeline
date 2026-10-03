"""
71 - Coverage: participant x study day, per source.

Purpose:  Build the participant x day matrix (50 enrolled participants x 28 study days,
          plus any non-enrolled participant_id found) showing, for each source, whether
          and how much data exists:
          - wellness_survey.csv: rows on that date;
          - sleep.json: sessions whose wake-up `date` is that day;
          - steps.json / heart_rate.json: records, and distinct whole minutes of the
            local grid covered (heart rate under the "converted" Z reading; the
            "stripped" reading is reported alongside), and duplicated minutes.
          Summarises completeness per source and lists every incomplete cell.
Inputs:   data/raw/participants/participants.csv
          data/raw/health_summaries/wellness_survey.csv
          data/raw/wearable_events/P001..P050/{sleep,steps,heart_rate}.json
Outputs:  analysis/0_profiling/output/71_coverage/
            coverage_matrix.csv     one row per participant x day, one column group per source
            incomplete_cells.csv    rows of the matrix where any source is not exactly complete
            checks.json             completeness per source, all-sources-complete counts
Findings: XF-03
"""

from common import connect, load_csv_raw, load_sleep, out_dir, write_csv, write_json
from config import CSV_FILES, MINUTES_PER_DAY, RAW_DIR, STUDY_END, STUDY_START
from timeseries import load_minutes

OUT = out_dir("71_coverage")


def main() -> None:
    con = connect()
    load_csv_raw(con, RAW_DIR / CSV_FILES["participants"], "par")
    load_csv_raw(con, RAW_DIR / CSV_FILES["wellness_survey"], "wel")
    load_sleep(con)
    load_minutes(con)

    con.execute(f"""
        CREATE OR REPLACE TABLE days AS
        SELECT p.participant_id, d::DATE AS day, p.enrolled
        FROM (SELECT participant_id, true AS enrolled FROM par
              UNION SELECT participant_id, false FROM wel
                    WHERE participant_id NOT IN (SELECT participant_id FROM par)) p,
             generate_series(DATE '{STUDY_START}', DATE '{STUDY_END}', INTERVAL 1 DAY) g(d)""")

    def minutes(table: str, col: str) -> str:
        return f"""(SELECT participant_id, {col}::DATE AS day, count(*) AS records,
                           count(DISTINCT {col}) FILTER (WHERE second({col}) = 0) AS grid_minutes,
                           count(*) FILTER (WHERE second({col}) = 0)
                             - count(DISTINCT {col}) FILTER (WHERE second({col}) = 0) AS dup_minutes
                    FROM {table} GROUP BY 1, 2)"""

    cur = con.execute(f"""
        SELECT d.participant_id, d.day::VARCHAR AS day, d.enrolled,
               coalesce(w.n, 0) AS survey_rows,
               coalesce(sl.n, 0) AS sleep_sessions,
               coalesce(st.records, 0) AS steps_records,
               coalesce(st.grid_minutes, 0) AS steps_minutes,
               coalesce(st.dup_minutes, 0) AS steps_dup_minutes,
               coalesce(hc.records, 0) AS hr_records_converted,
               coalesce(hc.grid_minutes, 0) AS hr_minutes_converted,
               coalesce(hc.dup_minutes, 0) AS hr_dup_minutes_converted,
               coalesce(hs.grid_minutes, 0) AS hr_minutes_stripped,
               coalesce(hs.dup_minutes, 0) AS hr_dup_minutes_stripped
        FROM days d
        LEFT JOIN (SELECT participant_id, date::DATE AS day, count(*) n FROM wel GROUP BY 1, 2) w
               USING (participant_id, day)
        LEFT JOIN (SELECT participant_id, date AS day, count(*) n FROM s GROUP BY 1, 2) sl
               USING (participant_id, day)
        LEFT JOIN {minutes("steps", "ts_converted")} st USING (participant_id, day)
        LEFT JOIN {minutes("hr", "ts_converted")} hc USING (participant_id, day)
        LEFT JOIN {minutes("hr", "ts_stripped")} hs USING (participant_id, day)
        ORDER BY 1, 2""")
    cols = [c[0] for c in cur.description]
    matrix = [dict(zip(cols, r)) for r in cur.fetchall()]
    write_csv(OUT / "coverage_matrix.csv", matrix)

    def complete(r, reading="converted"):
        return {
            "survey": r["survey_rows"] == 1,
            "sleep": r["sleep_sessions"] == 1,
            "steps": r["steps_minutes"] == MINUTES_PER_DAY and r["steps_dup_minutes"] == 0,
            "heart_rate": r[f"hr_minutes_{reading}"] == MINUTES_PER_DAY
                          and r[f"hr_dup_minutes_{reading}"] == 0,
        }

    enrolled = [r for r in matrix if r["enrolled"]]
    incomplete = [r for r in matrix if not all(complete(r).values())]
    write_csv(OUT / "incomplete_cells.csv", incomplete)

    checks = {"cells_enrolled": len(enrolled), "per_source": {}}
    for src in ("survey", "sleep", "steps", "heart_rate"):
        bad = [r for r in enrolled if not complete(r)[src]]
        checks["per_source"][src] = {
            "complete_cells": len(enrolled) - len(bad),
            "incomplete_cells": len(bad),
            "participants_affected": len({r["participant_id"] for r in bad}),
            "incomplete": [(r["participant_id"], r["day"]) for r in bad][:20],
        }
    hr_stripped_bad = [r for r in enrolled if not complete(r, "stripped")["heart_rate"]]
    checks["heart_rate_incomplete_cells_stripped_reading"] = {
        "cells": len(hr_stripped_bad),
        "list": [(r["participant_id"], r["day"]) for r in hr_stripped_bad][:20],
    }
    all_ok = [r for r in enrolled if all(complete(r).values())]
    checks["cells_all_sources_complete"] = len(all_ok)
    checks["participants_all_days_all_sources_complete"] = len(
        {r["participant_id"] for r in enrolled}
        - {r["participant_id"] for r in enrolled if not all(complete(r).values())})
    checks["non_enrolled_rows"] = [
        {k: r[k] for k in ("participant_id", "day", "survey_rows", "sleep_sessions",
                           "steps_records", "hr_records_converted")}
        for r in matrix if not r["enrolled"] and r["survey_rows"]][:20]
    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}")


if __name__ == "__main__":
    main()
