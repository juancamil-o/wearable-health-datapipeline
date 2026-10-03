"""
70 - Referential integrity across all files.

Purpose:  - participant_id: which IDs appear in which source (participants.csv,
            device_metadata.csv, wellness_survey.csv, and the records and folders of
            sleep / steps / heart_rate JSON); orphans in both directions relative to
            participants.csv;
          - device_id: participants.csv versus device_metadata.csv versus the serial in
            device_label; orphans in both directions;
          - conflicts: the participant -> device pairing as stated by each file, and
            the device -> participant pairing.
Inputs:   data/raw/participants/participants.csv
          data/raw/health_summaries/device_metadata.csv
          data/raw/health_summaries/wellness_survey.csv
          data/raw/wearable_events/P001..P050/{sleep,steps,heart_rate}.json
Outputs:  analysis/0_profiling/output/70_referential_integrity/
            ids_by_source.csv     participant_id x source -> rows present
            device_pairing.csv    per participant: device_id in each file, agreement
            checks.json           orphans, conflicts, examples
Findings: XF-01 .. XF-02
"""

from common import connect, load_csv_raw, load_json_records, out_dir, write_csv, write_json
from config import CSV_FILES, DEVICE_LABEL_SERIAL_RE, JSON_SOURCES, RAW_DIR

OUT = out_dir("70_referential_integrity")


def main() -> None:
    con = connect()
    load_csv_raw(con, RAW_DIR / CSV_FILES["participants"], "par")
    load_csv_raw(con, RAW_DIR / CSV_FILES["device_metadata"], "dev")
    load_csv_raw(con, RAW_DIR / CSV_FILES["wellness_survey"], "wel")

    # participant_id occurrences per source (rows) ---------------------------------
    parts = ["SELECT 'participants.csv' AS source, participant_id, count(*) AS n FROM par GROUP BY 2",
             "SELECT 'device_metadata.csv', participant_id, count(*) FROM dev GROUP BY 2",
             "SELECT 'wellness_survey.csv', participant_id, count(*) FROM wel GROUP BY 2"]
    for src in JSON_SOURCES:
        load_json_records(con, src, f"j_{src}")
        parts.append(f"SELECT '{src}.json records', rec ->> '$.participant_id', count(*) "
                     f"FROM j_{src} GROUP BY 2")
        parts.append(f"SELECT '{src}.json folders', folder_pid, count(DISTINCT file) "
                     f"FROM j_{src} GROUP BY 2")
    con.execute("CREATE OR REPLACE TABLE occ AS " + " UNION ALL ".join(parts))
    sources = [r[0] for r in con.execute("SELECT DISTINCT source FROM occ ORDER BY 1").fetchall()]
    rows = []
    for (pid,) in con.execute("SELECT DISTINCT participant_id FROM occ ORDER BY 1").fetchall():
        row = {"participant_id": pid}
        for src in sources:
            row[src] = con.execute("SELECT coalesce(sum(n), 0) FROM occ WHERE participant_id = ? "
                                   "AND source = ?", [pid, src]).fetchone()[0]
        rows.append(row)
    write_csv(OUT / "ids_by_source.csv", rows)

    enrolled = {r[0] for r in con.execute("SELECT participant_id FROM par").fetchall()}
    checks = {"enrolled_participants": len(enrolled), "sources": {}}
    for src in sources:
        ids = {r[0] for r in con.execute("SELECT participant_id FROM occ WHERE source = ?",
                                         [src]).fetchall()}
        not_enrolled = sorted(ids - enrolled)
        checks["sources"][src] = {
            "distinct_ids": len(ids),
            "ids_not_in_participants_csv": not_enrolled,
            "rows_with_ids_not_in_participants_csv": con.execute(
                "SELECT coalesce(sum(n), 0) FROM occ WHERE source = ? AND participant_id NOT IN "
                "(SELECT participant_id FROM par)", [src]).fetchone()[0],
            "enrolled_ids_absent": sorted(enrolled - ids),
        }

    # device_id pairing -----------------------------------------------------------
    pairing = con.execute(f"""
        SELECT coalesce(p.participant_id, d.participant_id) AS participant_id,
               p.device_id AS participants_device_id, d.device_id AS metadata_device_id,
               regexp_extract(d.device_label, '{DEVICE_LABEL_SERIAL_RE}', 1) AS label_serial,
               p.device_id = d.device_id AS participants_eq_metadata,
               p.device_id = regexp_extract(d.device_label, '{DEVICE_LABEL_SERIAL_RE}', 1)
                 AS participants_eq_label
        FROM par p FULL JOIN dev d USING (participant_id) ORDER BY 1""")
    cols = [c[0] for c in pairing.description]
    pair_rows = [dict(zip(cols, r)) for r in pairing.fetchall()]
    write_csv(OUT / "device_pairing.csv", pair_rows)
    par_devs = {r[0] for r in con.execute("SELECT device_id FROM par").fetchall()}
    dev_devs = {r[0] for r in con.execute("SELECT device_id FROM dev").fetchall()}
    checks["device_id"] = {
        "participants_with_both_files": sum(1 for r in pair_rows
                                            if r["participants_device_id"] and r["metadata_device_id"]),
        "participants_eq_metadata": sum(1 for r in pair_rows if r["participants_eq_metadata"]),
        "participants_eq_label_serial": sum(1 for r in pair_rows if r["participants_eq_label"]),
        "mismatch_examples": [r for r in pair_rows if not r["participants_eq_metadata"]][:10],
        "in_participants_not_in_metadata": sorted(par_devs - dev_devs),
        "in_metadata_not_in_participants": sorted(dev_devs - par_devs),
        "devices_with_more_than_one_participant": con.execute("""
            SELECT count(*) FROM (SELECT device_id FROM (SELECT device_id, participant_id FROM par
                                  UNION SELECT device_id, participant_id FROM dev)
                                  GROUP BY 1 HAVING count(DISTINCT participant_id) > 1)""").fetchone()[0],
    }
    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}")


if __name__ == "__main__":
    main()
