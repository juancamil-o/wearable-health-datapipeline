"""
10 - participants.csv: column and row level.

Purpose:  Profile every column of participants.csv on the raw strings (nothing is
          trimmed, cast or corrected):
          - all columns: empty values, whitespace padding, distinct counts, values
            that do not parse as the documented type;
          - identifiers (participant_id, device_id): pattern conformity, coverage
            of P001-P050, uniqueness, case/whitespace variants, value shapes;
          - categoricals (gender, chronotype): full value distribution;
          - numerics (age, height_cm, max_heart_rate): min/max/percentiles,
            negatives, sentinel candidates;
          - derived field: max_heart_rate versus 220 - age (implied offset);
          - rows: exact duplicates and duplicates on participant_id / device_id.
Inputs:   data/raw/participants/participants.csv
Outputs:  analysis/0_profiling/output/10_participants/
            column_profile.csv       one row per column: empties, padding, distinct, parse failures
            value_distributions.csv  (column, raw value) -> rows, for categoricals and shapes
            numeric_summary.csv      one row per numeric column
            max_hr_offset.csv        implied offset (max_heart_rate - (220 - age)) -> rows
            checks.json              identifier, duplicate and consistency results + examples
Findings: PAR-01 .. PAR-07
"""

from common import (column_profile, connect, duplicate_report, load_csv_raw,
                    numeric_summary, out_dir, rel, shape, write_csv, write_json)
from config import (CATEGORY_VALUES, CSV_FILES, CSV_SCHEMAS, DEVICE_ID_PATTERN,
                    HR_EXPECTED_RANGE, MAX_EXAMPLES, MAX_HR_BASE, PARTICIPANT_ID_PATTERN, PARTICIPANT_IDS,
                    PERCENTILES, RAW_DIR, SENTINEL_VALUES)

NAME = "participants"
OUT = out_dir("10_participants")
PATH = RAW_DIR / CSV_FILES[NAME]
SCHEMA = CSV_SCHEMAS[NAME]
T = "p"


def main() -> None:
    con = connect()
    header = load_csv_raw(con, PATH, T)
    checks: dict = {"file": rel(PATH)}

    # --- All columns ---
    write_csv(OUT / "column_profile.csv", column_profile(con, T, SCHEMA, {}))

    # --- Value distributions: categoricals in full, identifiers as shapes ---
    dist = []
    for (src, col), allowed in CATEGORY_VALUES.items():
        if src != NAME:
            continue
        for v, n, lines in con.execute(f"""
                SELECT "{col}", count(*), list(line ORDER BY line)[1:{MAX_EXAMPLES}]
                FROM {T} GROUP BY 1 ORDER BY 2 DESC, 1""").fetchall():
            dist.append({"column": col, "kind": "value", "value": repr(v), "rows": n,
                         "documented": v in allowed, "example_lines": lines})
    for col in ("participant_id", "device_id"):
        for v, n, lines in con.execute(f"""
                SELECT {shape(f'"{col}"')}, count(*), list(line ORDER BY line)[1:{MAX_EXAMPLES}]
                FROM {T} GROUP BY 1 ORDER BY 2 DESC, 1""").fetchall():
            dist.append({"column": col, "kind": "shape", "value": repr(v), "rows": n,
                         "documented": None, "example_lines": lines})
    write_csv(OUT / "value_distributions.csv", dist)

    # --- Identifiers ---
    pid = con.execute(f"""
        SELECT count(*) FILTER (WHERE NOT regexp_full_match(participant_id, ?)),
               list(participant_id ORDER BY line)
        FROM {T}""", [PARTICIPANT_ID_PATTERN]).fetchone()
    present = set(pid[1])
    checks["participant_id"] = {
        "pattern": PARTICIPANT_ID_PATTERN,
        "not_matching_pattern": pid[0],
        "expected_ids_missing": sorted(set(PARTICIPANT_IDS) - present),
        "ids_outside_expected_range": sorted(present - set(PARTICIPANT_IDS)),
        "case_or_space_collisions": con.execute(f"""
            SELECT count(*) FROM (SELECT upper(trim(participant_id)) k FROM {T}
                                  GROUP BY 1 HAVING count(DISTINCT participant_id) > 1)
        """).fetchone()[0],
        "file_order_is_sorted": pid[1] == sorted(pid[1]),
    }
    dev = con.execute(f"""
        SELECT count(*) FILTER (WHERE NOT regexp_full_match(device_id, ?)),
               count(*) FILTER (WHERE regexp_full_match(device_id, '^FBT-\\d{{4}}-[0-9A-F]{{8}}$')),
               count(*) FILTER (WHERE substr(device_id, 5, 4) = substr(participant_id, 2, 3)
                                       OR substr(device_id, 5, 4) = '0' || substr(participant_id, 2, 3)),
               list({{'line': line, 'participant_id': participant_id, 'device_id': device_id}}
                    ORDER BY line) FILTER (WHERE NOT regexp_full_match(device_id, ?))
        FROM {T}""", [DEVICE_ID_PATTERN, DEVICE_ID_PATTERN]).fetchone()
    checks["device_id"] = {
        "pattern": DEVICE_ID_PATTERN,
        "not_matching_pattern": dev[0],
        "suffix_is_uppercase_hex": dev[1],
        "nnnn_equals_participant_number": dev[2],
        "not_matching_examples": (dev[3] or [])[:MAX_EXAMPLES],
        "case_or_space_collisions": con.execute(f"""
            SELECT count(*) FROM (SELECT upper(trim(device_id)) k FROM {T}
                                  GROUP BY 1 HAVING count(DISTINCT device_id) > 1)
        """).fetchone()[0],
    }

    # --- Numerics ---
    numeric = [numeric_summary(con, T, c, PERCENTILES, SENTINEL_VALUES)
               for c, t in SCHEMA.items() if t == "integer"]
    write_csv(OUT / "numeric_summary.csv", numeric)
    checks["numeric_extremes"] = {
        c: {
            "lowest": con.execute(f"""SELECT list({{'line': line, 'participant_id': participant_id,
                    'value': "{c}"}} ORDER BY "{c}"::BIGINT, line)[1:5] FROM {T}
                    WHERE regexp_full_match("{c}", '^-?\\d+$')""").fetchone()[0],
            "highest": con.execute(f"""SELECT list({{'line': line, 'participant_id': participant_id,
                    'value': "{c}"}} ORDER BY "{c}"::BIGINT DESC, line)[1:5] FROM {T}
                    WHERE regexp_full_match("{c}", '^-?\\d+$')""").fetchone()[0],
        }
        for c, t in SCHEMA.items() if t == "integer"
    }

    # --- Derived field: max_heart_rate = 220 - age + offset ---
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW hr AS
        SELECT line, participant_id, age::BIGINT AS age, max_heart_rate::BIGINT AS mhr,
               max_heart_rate::BIGINT - ({MAX_HR_BASE} - age::BIGINT) AS offset
        FROM {T}
        WHERE regexp_full_match(age, '^-?\\d+$')
          AND regexp_full_match(max_heart_rate, '^-?\\d+$')""")
    offsets = con.execute("""
        SELECT "offset", count(*), list(participant_id ORDER BY line)[1:10]
        FROM hr GROUP BY 1 ORDER BY 1""").fetchall()
    write_csv(OUT / "max_hr_offset.csv",
              [{"offset": o, "rows": n, "example_participants": ex} for o, n, ex in offsets])
    s = con.execute(f"""
        SELECT count(*), min("offset"), max("offset"), round(avg("offset"), 2),
               {", ".join(f'quantile_disc("offset", {p})' for p in PERCENTILES)},
               count(*) FILTER (WHERE "offset" = 0)
        FROM hr""").fetchone()
    checks["max_hr_offset"] = {
        "rows_evaluated": s[0], "min": s[1], "max": s[2], "mean": s[3],
        **{f"p{round(p * 100)}": v for p, v in zip(PERCENTILES, s[4:9])},
        "offset_zero": s[9],
        "most_negative": con.execute("""SELECT list({'line': line, 'participant_id': participant_id,
            'age': age, 'max_heart_rate': mhr, 'offset': "offset"} ORDER BY "offset", line)[1:5]
            FROM hr""").fetchone()[0],
        "most_positive": con.execute("""SELECT list({'line': line, 'participant_id': participant_id,
            'age': age, 'max_heart_rate': mhr, 'offset': "offset"} ORDER BY "offset" DESC, line)[1:5]
            FROM hr""").fetchone()[0],
    }

    # max_heart_rate versus the documented heart-rate range of heart_rate.json.
    lo, hi = HR_EXPECTED_RANGE
    checks["max_heart_rate_vs_hr_expected_range"] = {
        "expected_range": [lo, hi],
        "above": con.execute(f"""SELECT list({{'line': line, 'participant_id': participant_id,
            'max_heart_rate': mhr}} ORDER BY line) FROM hr WHERE mhr > {hi}""").fetchone()[0] or [],
        "below": con.execute(f"""SELECT list({{'line': line, 'participant_id': participant_id,
            'max_heart_rate': mhr}} ORDER BY line) FROM hr WHERE mhr < {lo}""").fetchone()[0] or [],
    }

    # --- Rows: duplicates ---
    checks["duplicates"] = {
        "exact_rows": duplicate_report(con, T, header, header, MAX_EXAMPLES),
        "participant_id": duplicate_report(con, T, ["participant_id"], header, MAX_EXAMPLES),
        "device_id": duplicate_report(con, T, ["device_id"], header, MAX_EXAMPLES),
    }
    write_json(OUT / "checks.json", checks)

    # --- Console summary ---
    print("== column_profile")
    for r in column_profile(con, T, SCHEMA, {}):
        print(" ", r)
    print("== value distributions")
    for r in dist:
        print(f"  {r['column']} [{r['kind']}] {r['value']}: {r['rows']} "
              f"documented={r['documented']}")
    print("== numeric summary")
    for r in numeric:
        print(" ", r)
    for k in ("participant_id", "device_id", "numeric_extremes", "max_hr_offset",
              "max_heart_rate_vs_hr_expected_range"):
        print(f"== {k}:", checks[k])
    print("== offset distribution:", [(o, n) for o, n, _ in offsets])
    for k, v in checks["duplicates"].items():
        print(f"== duplicates on {k}:", {kk: vv for kk, vv in v.items() if kk != 'examples'},
              v["examples"][:3])


if __name__ == "__main__":
    main()
