"""
74 - Concentration of issues by participant, device, firmware and date.

Purpose:  Recompute, from the raw files, one count per participant for each issue type
          found in Phases 1-2, then show how the issues distribute over participants,
          device attributes (firmware version from device_label, wear_site,
          calibration_date), participant attributes (gender, chronotype) and study dates.
          Counts are descriptive: nothing is attributed to a cause.
          Issue types (finding):
            steps_unit_tagged (INV-07), z_timestamps (INV-08), firmware_blank (DEV-02),
            displaced_first_day (STP-01), missing_minutes / duplicated_minutes /
            off_minute_records (STP-02/03, HR-02), sentinel_values (STP-05, HR-03),
            long_identical_runs (HR-05, >= CONCENTRATION_RUN_MIN minutes),
            sleep_end_beyond_stages (SLP-03), stage_duration_mismatch (SLP-04),
            efficiency_50 (SLP-05).
Inputs:   data/raw/participants/participants.csv
          data/raw/health_summaries/device_metadata.csv
          data/raw/wearable_events/P001..P050/{sleep,steps,heart_rate}.json
Outputs:  analysis/0_profiling/output/74_concentration/
            issues_by_participant.csv   participant x issue type -> count, with attributes
            issue_events.csv            one row per (participant, issue type, local date)
            by_attribute.csv            attribute value -> participants, participants with each issue
            by_date.csv                 study date -> issue events per type
            checks.json                 summaries
Findings: XF-12
"""

from collections import Counter, defaultdict

from common import connect, load_csv_raw, load_sleep, out_dir, write_csv, write_json
from config import (CONCENTRATION_RUN_MIN, CSV_FILES, DEVICE_LABEL_FIRMWARE_RE,
                    EVIDENCE_EXCLUDE, RAW_DIR, STUDY_START)
from timeseries import load_minutes

OUT = out_dir("74_concentration")
ISSUES = ["steps_unit_tagged", "z_timestamps", "firmware_blank", "displaced_first_day",
          "missing_minutes", "duplicated_minutes", "off_minute_records", "sentinel_values",
          "long_identical_runs", "sleep_end_beyond_stages", "stage_duration_mismatch",
          "efficiency_50"]
ATTRIBUTES = ["firmware", "wear_site", "calibration_month", "gender", "chronotype"]


def main() -> None:
    con = connect()
    load_csv_raw(con, RAW_DIR / CSV_FILES["participants"], "par")
    load_csv_raw(con, RAW_DIR / CSV_FILES["device_metadata"], "dev")
    load_minutes(con)
    load_sleep(con)
    ex_s = ", ".join(str(v) for v in EVIDENCE_EXCLUDE["steps"])
    ex_h = ", ".join(str(v) for v in EVIDENCE_EXCLUDE["heart_rate"])

    # One row per (participant, issue, local date, count). Grid issues use the converted
    # Z reading so that the Z blocks themselves are counted only once, as z_timestamps.
    con.execute(f"""
        CREATE OR REPLACE TABLE events AS
        SELECT participant_id, 'steps_unit_tagged' AS issue, ts_stripped::DATE AS day, count(*) AS n
          FROM steps WHERE unit IS NOT NULL GROUP BY 1, 3
        UNION ALL SELECT participant_id, 'z_timestamps', ts_converted::DATE, count(*)
          FROM hr WHERE has_z GROUP BY 1, 3
        UNION ALL SELECT participant_id, 'firmware_blank', NULL, 1 FROM dev WHERE firmware_version = ''
        UNION ALL SELECT participant_id, 'displaced_first_day', ts_stripped::DATE, count(*)
          FROM steps WHERE idx < 1440 AND ts_stripped::DATE <> DATE '{STUDY_START}' GROUP BY 1, 3
        UNION ALL SELECT participant_id, 'off_minute_records', ts_stripped::DATE, count(*)
          FROM (SELECT * FROM steps UNION ALL SELECT * FROM hr) WHERE second(ts_stripped) <> 0
          GROUP BY 1, 3
        UNION ALL SELECT participant_id, 'sentinel_values', ts_stripped::DATE, count(*) FROM (
            SELECT participant_id, ts_stripped FROM steps WHERE v IN ({ex_s})
            UNION ALL SELECT participant_id, ts_stripped FROM hr WHERE v IN ({ex_h})) GROUP BY 1, 3
        UNION ALL SELECT participant_id, 'sleep_end_beyond_stages', date, count(*) FROM (
            SELECT s.participant_id, s.date, s."end",
                   max(g.t1) FILTER (WHERE g.stage <> 'awake') AS last_sleep_end
            FROM s JOIN g USING (file, idx) GROUP BY ALL) WHERE "end" <> last_sleep_end GROUP BY 1, 3
        UNION ALL SELECT participant_id, 'stage_duration_mismatch', date, count(*)
          FROM g WHERE duration_min * 60 <> date_diff('second', t0, t1) GROUP BY 1, 3
        UNION ALL SELECT participant_id, 'efficiency_50', date, count(*)
          FROM s WHERE efficiency_pct = 50 GROUP BY 1, 3
    """)
    # Missing / duplicated grid minutes (both sources, converted reading).
    con.execute("""
        CREATE OR REPLACE TABLE grid AS
        SELECT p.participant_id, m AS ts FROM par p,
             generate_series(TIMESTAMP '2026-01-08 00:00:00', TIMESTAMP '2026-02-04 23:59:00',
                             INTERVAL 1 MINUTE) g(m)""")
    for src in ("steps", "hr"):
        con.execute(f"""
            INSERT INTO events
            SELECT participant_id, 'missing_minutes', ts::DATE, count(*) FROM grid
            ANTI JOIN {src} t ON t.participant_id = grid.participant_id AND t.ts_converted = grid.ts
            GROUP BY 1, 3;
            INSERT INTO events
            SELECT participant_id, 'duplicated_minutes', ts_converted::DATE, sum(n - 1) FROM (
                SELECT participant_id, ts_converted, count(*) n FROM {src}
                WHERE second(ts_converted) = 0 GROUP BY 1, 2 HAVING count(*) > 1) GROUP BY 1, 3""")
    # Long identical-value runs (non-zero), heart rate and steps.
    for src in ("steps", "hr"):
        con.execute(f"""
            INSERT INTO events
            SELECT participant_id, 'long_identical_runs', min(ts_stripped)::DATE, count(*)
            FROM (SELECT *, sum(CASE WHEN v IS NOT DISTINCT FROM prev THEN 0 ELSE 1 END)
                              OVER (PARTITION BY participant_id ORDER BY idx) AS run_id
                  FROM (SELECT *, lag(v) OVER (PARTITION BY participant_id ORDER BY idx) AS prev
                        FROM {src}))
            WHERE v <> 0 GROUP BY participant_id, run_id
            HAVING count(*) >= {CONCENTRATION_RUN_MIN}""")
    ev_rows = [dict(zip(["participant_id", "issue", "day", "n"], r)) for r in con.execute(
        "SELECT participant_id, issue, day::VARCHAR, n FROM events ORDER BY 1, 2, 3").fetchall()]
    write_csv(OUT / "issue_events.csv", ev_rows)

    # Attributes per participant.
    attrs = {r[0]: dict(zip(ATTRIBUTES, r[1:])) for r in con.execute(f"""
        SELECT p.participant_id, regexp_extract(d.device_label, '{DEVICE_LABEL_FIRMWARE_RE}', 1),
               d.wear_site, substr(d.calibration_date, 1, 7), p.gender, p.chronotype
        FROM par p JOIN dev d USING (participant_id) ORDER BY 1""").fetchall()}
    counts = defaultdict(Counter)
    for e in ev_rows:
        counts[e["participant_id"]][e["issue"]] += e["n"]
    by_pid = []
    for pid in sorted(attrs):
        row = {"participant_id": pid, **attrs[pid], **{i: counts[pid].get(i, 0) for i in ISSUES}}
        row["issue_types"] = sum(1 for i in ISSUES if row[i])
        by_pid.append(row)
    write_csv(OUT / "issues_by_participant.csv", by_pid)

    by_attr = []
    for a in ATTRIBUTES:
        for val in sorted({r[a] for r in by_pid}):
            group = [r for r in by_pid if r[a] == val]
            by_attr.append({"attribute": a, "value": val, "participants": len(group),
                            **{i: sum(1 for r in group if r[i]) for i in ISSUES}})
    write_csv(OUT / "by_attribute.csv", by_attr)

    by_date = defaultdict(Counter)
    for e in ev_rows:
        if e["day"]:
            by_date[e["day"]][e["issue"]] += 1
    write_csv(OUT / "by_date.csv", [{"day": d, **{i: by_date[d].get(i, 0) for i in ISSUES}}
                                    for d in sorted(by_date)])

    checks = {
        "participants_per_issue": {i: [r["participant_id"] for r in by_pid if r[i]] for i in ISSUES},
        "issue_types_per_participant": dict(sorted(Counter(r["issue_types"] for r in by_pid).items())),
        "participants_without_any_issue": [r["participant_id"] for r in by_pid if not r["issue_types"]],
        "most_affected": sorted(((r["participant_id"], r["issue_types"]) for r in by_pid),
                                key=lambda x: (-x[1], x[0]))[:10],
        "firmware_by_issue": {
            i: dict(Counter(r["firmware"] for r in by_pid if r[i])) for i in ISSUES},
        "firmware_population": dict(Counter(r["firmware"] for r in by_pid)),
        "event_days_per_issue": {i: sorted({e["day"] for e in ev_rows if e["issue"] == i and e["day"]})
                                 for i in ISSUES},
    }
    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}"[:3000])


if __name__ == "__main__":
    main()
