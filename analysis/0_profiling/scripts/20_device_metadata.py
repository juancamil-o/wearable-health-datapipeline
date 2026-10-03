"""
20 - device_metadata.csv: column and row level.

Purpose:  Profile every column of device_metadata.csv on the raw strings:
          - all columns: empty values, whitespace padding, distinct counts, values
            that do not parse as the documented type;
          - identifiers (participant_id, device_id): pattern, coverage, uniqueness,
            case/whitespace variants;
          - wear_site: full value distribution;
          - calibration_date: format, range, position relative to the study start;
          - firmware_version: blanks, value distribution, format;
          - device_label (free text): recurring shapes, extraction of firmware and
            serial with the regexes in config.py, extraction failures;
          - internal consistency: firmware in device_label versus firmware_version,
            serial in device_label versus device_id;
          - rows: exact duplicates, duplicates on participant_id and device_id.
          Cross-file comparison with participants.csv is Phase 3.
Inputs:   data/raw/health_summaries/device_metadata.csv
Outputs:  analysis/0_profiling/output/20_device_metadata/
            column_profile.csv       one row per column
            value_distributions.csv  categoricals, firmware values, label shapes
            label_extraction.csv     one row per data line: extracted parts and comparisons
            checks.json              identifiers, dates, consistency, duplicates + examples
Findings: DEV-01 .. DEV-06
"""

from collections import Counter

from common import (column_profile, connect, duplicate_report, load_csv_raw, out_dir,
                    rel, shape, value_distribution, write_csv, write_json)
from config import (CATEGORY_VALUES, CSV_FILES, CSV_SCHEMAS, DEVICE_ID_PATTERN,
                    DEVICE_LABEL_FIRMWARE_RE, DEVICE_LABEL_SERIAL_RE, DOCUMENTED_FORMATS,
                    FIRMWARE_VERSION_PATTERN, MAX_EXAMPLES, PARTICIPANT_ID_PATTERN,
                    PARTICIPANT_IDS, RAW_DIR, STUDY_START)

NAME = "device_metadata"
OUT = out_dir("20_device_metadata")
PATH = RAW_DIR / CSV_FILES[NAME]
SCHEMA = CSV_SCHEMAS[NAME]
T = "d"
DATE_RE = DOCUMENTED_FORMATS["date"]


def main() -> None:
    con = connect()
    header = load_csv_raw(con, PATH, T)
    checks: dict = {"file": rel(PATH)}

    profile = column_profile(con, T, SCHEMA, {"calibration_date": DATE_RE})
    write_csv(OUT / "column_profile.csv", profile)

    # --- Distributions ---
    dist = value_distribution(con, T, "wear_site", "wear_site", "value",
                              CATEGORY_VALUES[(NAME, "wear_site")], MAX_EXAMPLES)
    dist += value_distribution(con, T, "firmware_version", "firmware_version", "value",
                               None, MAX_EXAMPLES)
    dist += value_distribution(con, T, shape("device_label"), "device_label", "shape",
                               None, MAX_EXAMPLES)
    dist += value_distribution(
        con, T, f"regexp_replace(device_label, '{DEVICE_LABEL_SERIAL_RE}', 'SN:<serial>')",
        "device_label", "text_without_serial", None, MAX_EXAMPLES)
    write_csv(OUT / "value_distributions.csv", dist)

    # --- Identifiers ---
    pids = [r[0] for r in con.execute(f"SELECT participant_id FROM {T} ORDER BY line").fetchall()]
    checks["participant_id"] = {
        "not_matching_pattern": con.execute(
            f"SELECT count(*) FROM {T} WHERE NOT regexp_full_match(participant_id, ?)",
            [PARTICIPANT_ID_PATTERN]).fetchone()[0],
        "expected_ids_missing": sorted(set(PARTICIPANT_IDS) - set(pids)),
        "ids_outside_expected_range": sorted(set(pids) - set(PARTICIPANT_IDS)),
        "file_order_is_sorted": pids == sorted(pids),
    }
    checks["device_id"] = {
        "not_matching_pattern": con.execute(
            f"SELECT count(*) FROM {T} WHERE NOT regexp_full_match(device_id, ?)",
            [DEVICE_ID_PATTERN]).fetchone()[0],
        "nnnn_equals_participant_number": con.execute(
            f"SELECT count(*) FROM {T} WHERE substr(device_id, 5, 4) = "
            f"'0' || substr(participant_id, 2, 3)").fetchone()[0],
    }
    for col in ("participant_id", "device_id"):
        checks[col]["case_or_space_collisions"] = con.execute(f"""
            SELECT count(*) FROM (SELECT upper(trim({col})) FROM {T}
                                  GROUP BY 1 HAVING count(DISTINCT {col}) > 1)""").fetchone()[0]

    # --- calibration_date ---
    r = con.execute(f"""
        WITH x AS (SELECT line, participant_id, calibration_date::DATE AS d FROM {T}
                   WHERE regexp_full_match(calibration_date, '{DATE_RE}'))
        SELECT count(*), min(d)::VARCHAR, max(d)::VARCHAR,
               quantile_disc(d, 0.5)::VARCHAR,
               count(*) FILTER (WHERE d >= DATE '{STUDY_START}'),
               min(DATE '{STUDY_START}' - d), max(DATE '{STUDY_START}' - d),
               list({{'line': line, 'participant_id': participant_id, 'date': d::VARCHAR}}
                    ORDER BY d DESC, line)[1:5]
        FROM x""").fetchone()
    checks["calibration_date"] = {
        "valid_dates": r[0], "min": r[1], "max": r[2], "median": r[3],
        "on_or_after_study_start": r[4],
        "days_before_study_start_min": r[5], "days_before_study_start_max": r[6],
        "latest": r[7],
    }

    # --- device_label extraction and consistency ---
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW lab AS
        SELECT line, participant_id, device_id, firmware_version, device_label,
               nullif(regexp_extract(device_label, '{DEVICE_LABEL_FIRMWARE_RE}', 1), '') AS label_fw,
               nullif(regexp_extract(device_label, '{DEVICE_LABEL_SERIAL_RE}', 1), '') AS label_sn,
               len(regexp_extract_all(device_label, '{DEVICE_LABEL_FIRMWARE_RE}')) AS fw_matches,
               len(regexp_extract_all(device_label, '{DEVICE_LABEL_SERIAL_RE}')) AS sn_matches
        FROM {T}""")
    label_rows = con.execute("""
        SELECT line, participant_id, device_id, firmware_version, label_fw, label_sn,
               fw_matches, sn_matches,
               CASE WHEN firmware_version = '' THEN 'firmware_version_blank'
                    WHEN label_fw IS NULL THEN 'label_fw_missing'
                    WHEN label_fw = firmware_version THEN 'match'
                    ELSE 'differ' END AS fw_vs_column,
               CASE WHEN label_sn IS NULL THEN 'label_sn_missing'
                    WHEN label_sn = device_id THEN 'match' ELSE 'differ' END AS sn_vs_device_id
        FROM lab ORDER BY line""").fetchall()
    cols = ["line", "participant_id", "device_id", "firmware_version", "label_firmware",
            "label_serial", "label_fw_matches", "label_sn_matches", "fw_vs_column",
            "sn_vs_device_id"]
    label = [dict(zip(cols, r)) for r in label_rows]
    write_csv(OUT / "label_extraction.csv", label)

    def tally(key):
        return dict(Counter(r[key] for r in label))

    checks["device_label"] = {
        "firmware_regex": DEVICE_LABEL_FIRMWARE_RE,
        "serial_regex": DEVICE_LABEL_SERIAL_RE,
        "firmware_extraction_failed": sum(1 for r in label if r["label_firmware"] is None),
        "serial_extraction_failed": sum(1 for r in label if r["label_serial"] is None),
        "multiple_firmware_matches": sum(1 for r in label if r["label_fw_matches"] > 1),
        "multiple_serial_matches": sum(1 for r in label if r["label_sn_matches"] > 1),
        "firmware_vs_column": tally("fw_vs_column"),
        "serial_vs_device_id": tally("sn_vs_device_id"),
        "label_firmware_distribution": tally("label_firmware"),
        "label_firmware_when_column_blank": dict(Counter(
            r["label_firmware"] for r in label if r["fw_vs_column"] == "firmware_version_blank")),
        "firmware_differ_examples": [r for r in label if r["fw_vs_column"] == "differ"][:MAX_EXAMPLES],
        "serial_differ_examples": [r for r in label if r["sn_vs_device_id"] == "differ"][:MAX_EXAMPLES],
        "blank_firmware_examples": [r for r in label
                                    if r["fw_vs_column"] == "firmware_version_blank"][:MAX_EXAMPLES],
    }
    checks["firmware_version"] = {
        "pattern": FIRMWARE_VERSION_PATTERN,
        "non_blank_not_matching_pattern": con.execute(
            f"SELECT count(*) FROM {T} WHERE firmware_version <> '' AND "
            f"NOT regexp_full_match(firmware_version, ?)",
            [FIRMWARE_VERSION_PATTERN]).fetchone()[0],
    }

    # --- Rows ---
    checks["duplicates"] = {
        "exact_rows": duplicate_report(con, T, header, header, MAX_EXAMPLES),
        "participant_id": duplicate_report(con, T, ["participant_id"], header, MAX_EXAMPLES),
        "device_id": duplicate_report(con, T, ["device_id"], header, MAX_EXAMPLES),
    }
    write_json(OUT / "checks.json", checks)

    print("== column_profile")
    for r in profile:
        print(" ", r)
    print("== distributions")
    for r in dist:
        print(f"  {r['column']} [{r['kind']}] {r['value']}: {r['rows']} documented={r['documented']}")
    for k in ("participant_id", "device_id", "calibration_date", "firmware_version"):
        print(f"== {k}:", checks[k])
    print("== device_label:", {k: v for k, v in checks["device_label"].items()
                               if not k.endswith("examples")})
    print("   firmware differ:", checks["device_label"]["firmware_differ_examples"])
    print("   serial differ:", checks["device_label"]["serial_differ_examples"])
    for k, v in checks["duplicates"].items():
        print(f"== duplicates on {k}:", {kk: vv for kk, vv in v.items() if kk != "examples"},
              v["examples"][:3])


if __name__ == "__main__":
    main()
