"""
Audit measurements on the study data (analysis/3_audit/findings.md AUD-04 .. AUD-06, AUD-09).

Reads the published lake (`make run` first) and the raw snapshot in data/raw/. Run with
`make audit`. findings.md records the values on a lake built by commit 8e53ab1 (before the audit)
and by the audited code; the raw-data check (chronotype timing) does not depend on the pipeline.
"""

from pathlib import Path

import duckdb

from pipeline.config import LAKE_DIR, SOURCE_DIR
from pipeline.lake.catalog import create_views


def show(con, title: str, sql: str) -> None:
    print(f"\n== {title}")
    print(con.sql(sql))


def main() -> None:
    con = duckdb.connect()
    tables = create_views(con, LAKE_DIR)
    daily_cols = {c[0] for c in con.execute("DESCRIBE gold_daily_participant").fetchall()}

    show(
        con,
        "AUD-04 daily rows carrying flags, and how many only because of STP-09",
        """SELECT count(*) AS days,
                  count(*) FILTER (WHERE flagged_value_count > 0) AS days_flagged,
                  count(*) FILTER (WHERE dq_flags = ['STP-09']) AS days_only_stp09
           FROM gold_daily_participant""",
    )

    window = """WITH w AS (
            SELECT participant_id, sleep_date AS date,
                   count(heart_rate_bpm) AS hr_minutes, count(*) AS stage_minutes
            FROM silver_minute WHERE in_sleep_session GROUP BY 1, 2)"""
    coverage = (
        "d.resting_hr_coverage_pct"
        if "resting_hr_coverage_pct" in daily_cols
        else "round(100.0 * w.hr_minutes / w.stage_minutes, 6)"
    )
    show(
        con,
        "AUD-06 nights below 80 % heart-rate coverage of the sleep window, by day-level gate",
        f"""{window}
            SELECT d.hr_low_coverage AS day_gate_excludes, count(*) AS nights
            FROM gold_daily_participant d JOIN w USING (participant_id, date)
            WHERE {coverage} < 80 GROUP BY 1 ORDER BY 1""",
    )

    show(
        con,
        "AUD-05 heart rate inside sleep sessions: all minutes vs minutes before 07:00",
        """SELECT p.steps_unit_per_hour,
                  count(*) FILTER (WHERE hour(m.ts_local) BETWEEN 7 AND 21) AS min_07_to_22,
                  count(*) AS session_minutes,
                  round(avg(m.heart_rate_bpm), 1) AS hr_session,
                  round(avg(m.heart_rate_bpm) FILTER (
                      WHERE NOT hour(m.ts_local) BETWEEN 7 AND 21), 1) AS hr_before_07
           FROM silver_minute m JOIN silver_participants p USING (participant_id)
           WHERE m.in_sleep_session GROUP BY 1 ORDER BY 1""",
    )
    show(
        con,
        "AUD-05 daily mean heart rate vs resting heart rate",
        """SELECT p.steps_unit_per_hour, count(DISTINCT d.participant_id) AS participants,
                  round(avg(d.mean_hr), 1) AS mean_hr, round(avg(d.resting_hr), 1) AS resting_hr
           FROM gold_daily_participant d JOIN silver_participants p USING (participant_id)
           WHERE NOT d.hr_low_coverage GROUP BY 1 ORDER BY 1""",
    )

    raw = Path(SOURCE_DIR)
    con.execute(
        f"""CREATE TABLE p AS SELECT * FROM read_csv(
                '{raw}/participants/participants.csv', all_varchar = true)"""
    )
    show(
        con,
        "AUD-09 raw data (no pipeline): sleep timing by chronotype",
        f"""WITH s AS (SELECT * FROM read_json('{raw}/wearable_events/*/sleep.json',
                format = 'array', columns = {{participant_id: 'VARCHAR', date: 'VARCHAR',
                sleep_onset: 'VARCHAR', sleep_end: 'VARCHAR'}}))
            SELECT p.chronotype, count(DISTINCT s.participant_id) AS participants,
                   round(avg(date_diff('minute', s.date::DATE::TIMESTAMP,
                                       s.sleep_onset::TIMESTAMP)), 1) AS onset_min
            FROM s JOIN p USING (participant_id) GROUP BY 1 ORDER BY 1""",
    )
    show(
        con,
        "AUD-09 raw data (no pipeline): steps per day by hour of day and chronotype",
        f"""WITH st AS (
                SELECT participant_id, timestamp, try_cast(steps AS DOUBLE) AS steps
                FROM read_json('{raw}/wearable_events/*/steps.json', format = 'array',
                    columns = {{participant_id: 'VARCHAR', timestamp: 'VARCHAR',
                                steps: 'VARCHAR', _unit: 'VARCHAR'}})
                WHERE _unit IS NULL),
            h AS (SELECT participant_id,
                         hour(try_cast(replace(timestamp, 'Z', '') AS TIMESTAMP)) AS hour,
                         sum(steps) AS steps
                  FROM st WHERE steps BETWEEN 0 AND 300 GROUP BY 1, 2)
            SELECT hour, round(avg(steps) FILTER (WHERE chronotype = 'A') / 28, 1) AS a,
                         round(avg(steps) FILTER (WHERE chronotype = 'B') / 28, 1) AS b
            FROM h JOIN p USING (participant_id) GROUP BY 1 ORDER BY 1""",
    )
    if "gold_participant" not in tables:
        print("\n(gold_participant not published: lake built before the audit)")


if __name__ == "__main__":
    main()
