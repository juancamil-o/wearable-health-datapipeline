"""
73 - Time alignment between sources.

Purpose:  Test whether the sources share one clock, taking every timestamp variant
          into account:
          - steps vs heart rate: correlation of steps(t) with HR(t + lag) for the lags in
            config.HR_STEPS_LAGS_MIN, per participant and averaged; the lag with the
            highest correlation per participant;
          - the Z-suffixed heart-rate blocks (INV-08): correlation with steps under the
            "stripped" and "converted" readings, and a lag scan over that block only;
          - sleep vs steps / heart rate: stage intervals shifted by each of
            config.SLEEP_SHIFT_HOURS; share of zero-step minutes and mean HR inside
            non-awake stages, per shift, overall and per participant;
          - the displaced first-day block (STP-01): records 0-1439 compared with the sleep
            night of 2026-01-10 (as stamped) and of 2026-01-08 (if re-dated by -2 days),
            and with the second 2026-01-10 block (records 2880-4319).
          Same evidence filters as 72_coherence.py. Nothing is shifted or corrected in the
          data; shifts exist only inside these comparisons.
Inputs:   data/raw/wearable_events/P001..P050/{sleep,steps,heart_rate}.json
Outputs:  analysis/0_profiling/output/73_time_alignment/
            hr_steps_lag_scan.csv       lag -> mean / min per-participant correlation
            hr_steps_best_lag.csv       per participant: lag with highest correlation
            sleep_shift_scan.csv        shift (h) -> zero-steps share and mean HR while asleep
            sleep_shift_best.csv        per participant: shift with highest zero-steps share
            checks.json                 all aggregates, Z-block and STP-01 tests
Findings: XF-08 .. XF-11
"""

from common import connect, load_sleep, out_dir, write_csv, write_json
from config import (EVIDENCE_EXCLUDE, HR_STEPS_LAGS_MIN, MINUTES_PER_DAY,
                    SLEEP_SHIFT_HOURS)
from timeseries import load_minutes

OUT = out_dir("73_time_alignment")
DISPLACED = ["P010", "P019", "P022", "P025"]   # STP-01


def rows_of(cur) -> list[dict]:
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def main() -> None:
    con = connect()
    load_minutes(con)
    load_sleep(con)
    ex_s = ", ".join(str(v) for v in EVIDENCE_EXCLUDE["steps"])
    ex_h = ", ".join(str(v) for v in EVIDENCE_EXCLUDE["heart_rate"])
    con.execute(f"""
        CREATE OR REPLACE TABLE ev AS
        SELECT * FROM mu WHERE steps_n = 1 AND hr_n = 1 AND second(ts) = 0
          AND steps NOT IN ({ex_s}) AND hr NOT IN ({ex_h})""")
    checks: dict = {}

    # --- Steps vs HR lag scan ---------------------------------------------------------
    con.execute("CREATE OR REPLACE TABLE lag_corr (lag INTEGER, participant_id VARCHAR, r DOUBLE)")
    for lag in HR_STEPS_LAGS_MIN:
        con.execute(f"""
            INSERT INTO lag_corr
            SELECT {lag}, a.participant_id, corr(a.steps, b.hr)
            FROM ev a JOIN ev b ON a.participant_id = b.participant_id
                               AND b.ts = a.ts + INTERVAL ({lag}) MINUTE
            GROUP BY 2""")
    scan = rows_of(con.execute("""
        SELECT lag, round(avg(r), 4) AS mean_r, round(min(r), 4) AS min_r, round(max(r), 4) AS max_r
        FROM lag_corr GROUP BY 1 ORDER BY 1"""))
    write_csv(OUT / "hr_steps_lag_scan.csv", scan)
    best = rows_of(con.execute("""
        SELECT participant_id, arg_max(lag, r) AS best_lag, round(max(r), 4) AS best_r,
               round(max(r) FILTER (WHERE lag = 0), 4) AS r_at_0
        FROM lag_corr GROUP BY 1 ORDER BY 1"""))
    write_csv(OUT / "hr_steps_best_lag.csv", best)
    checks["hr_steps_lag_scan"] = scan
    checks["hr_steps_best_lag_counts"] = con.execute("""
        SELECT best_lag, count(*) FROM (SELECT participant_id, arg_max(lag, r) best_lag
        FROM lag_corr GROUP BY 1) GROUP BY 1 ORDER BY 1""").fetchall()

    # --- Z blocks -----------------------------------------------------------------------
    z = {}
    for (pid,) in con.execute("SELECT DISTINCT participant_id FROM hr WHERE has_z ORDER BY 1").fetchall():
        res = {}
        for reading in ("stripped", "converted"):
            res[f"corr_lag0_{reading}"] = con.execute(f"""
                SELECT round(corr(s.v, h.v), 4), count(*) FROM hr h
                JOIN steps s ON s.participant_id = h.participant_id
                            AND s.ts_converted = h.ts_{reading}
                WHERE h.participant_id = ? AND h.has_z
                  AND s.v NOT IN ({ex_s}) AND h.v NOT IN ({ex_h})""", [pid]).fetchone()
        res["lag_scan_hours_vs_converted"] = [list(x) for x in con.execute(f"""
            SELECT lag_h, round(corr(s.v, h.v), 4) FROM hr h,
                   generate_series(-6, 6) g(lag_h)
            JOIN steps s ON s.participant_id = h.participant_id
                        AND s.ts_converted = h.ts_converted + to_hours(lag_h)
            WHERE h.participant_id = ? AND h.has_z
            GROUP BY 1 ORDER BY 1""", [pid]).fetchall()]
        z[pid] = res
    checks["z_blocks"] = z

    # --- Sleep shift scan ----------------------------------------------------------------
    con.execute("CREATE OR REPLACE TABLE shift_res (shift_h INTEGER, participant_id VARCHAR, "
                "minutes BIGINT, zero_share DOUBLE, mean_hr DOUBLE)")
    for h in SLEEP_SHIFT_HOURS:
        con.execute(f"""
            INSERT INTO shift_res
            SELECT {h}, ev.participant_id, count(*),
                   avg(CASE WHEN ev.steps = 0 THEN 1.0 ELSE 0 END), avg(ev.hr)
            FROM ev JOIN g ON ev.participant_id = g.participant_id AND g.stage <> 'awake'
                          AND ev.ts >= g.t0 + to_hours({h}) AND ev.ts < g.t1 + to_hours({h})
            GROUP BY 2""")
    sscan = rows_of(con.execute("""
        SELECT shift_h, sum(minutes) AS minutes,
               round(sum(zero_share * minutes) / sum(minutes), 4) AS zero_steps_share,
               round(sum(mean_hr * minutes) / sum(minutes), 2) AS mean_hr
        FROM shift_res GROUP BY 1 ORDER BY 1"""))
    write_csv(OUT / "sleep_shift_scan.csv", sscan)
    sbest = rows_of(con.execute("""
        SELECT participant_id, arg_max(shift_h, zero_share) AS best_shift_zero_steps,
               arg_min(shift_h, mean_hr) AS best_shift_lowest_hr,
               round(max(zero_share), 4) AS best_zero_share,
               round(max(zero_share) FILTER (WHERE shift_h = 0), 4) AS zero_share_at_0
        FROM shift_res GROUP BY 1 ORDER BY 1"""))
    write_csv(OUT / "sleep_shift_best.csv", sbest)
    checks["sleep_shift_scan"] = sscan
    checks["sleep_shift_best_counts"] = {
        "zero_steps": con.execute("""SELECT best, count(*) FROM (SELECT participant_id,
            arg_max(shift_h, zero_share) best FROM shift_res GROUP BY 1) GROUP BY 1 ORDER BY 1""").fetchall(),
        "lowest_hr": con.execute("""SELECT best, count(*) FROM (SELECT participant_id,
            arg_min(shift_h, mean_hr) best FROM shift_res GROUP BY 1) GROUP BY 1 ORDER BY 1""").fetchall(),
    }

    # --- STP-01 displaced first-day block ---------------------------------------------------
    con.execute(f"""
        CREATE OR REPLACE TABLE blk AS
        SELECT s.participant_id, s.idx, s.ts_stripped AS ts, s.v AS steps, h.v AS hr,
               CASE WHEN s.idx < {MINUTES_PER_DAY} THEN 'A' ELSE 'B' END AS block
        FROM steps s JOIN hr h USING (participant_id, idx)
        WHERE s.participant_id IN ({", ".join(repr(p) for p in DISPLACED)})
          AND (s.idx < {MINUTES_PER_DAY} OR s.idx BETWEEN {2 * MINUTES_PER_DAY}
                                                    AND {3 * MINUTES_PER_DAY - 1})""")

    def asleep(block: str, shift_days: int) -> list:
        return [list(x) for x in con.execute(f"""
            SELECT b.participant_id, g.date::VARCHAR, count(*),
                   round(avg(CASE WHEN b.steps = 0 THEN 1.0 ELSE 0 END), 4), round(avg(b.hr), 2)
            FROM blk b JOIN g ON g.participant_id = b.participant_id AND g.stage <> 'awake'
                 AND b.ts + to_days({shift_days}) >= g.t0 AND b.ts + to_days({shift_days}) < g.t1
            WHERE b.block = '{block}' GROUP BY 1, 2 ORDER BY 1, 2""").fetchall()]

    pair = con.execute(f"""
        SELECT a.participant_id, round(corr(a.steps, b.steps), 4), round(corr(a.hr, b.hr), 4)
        FROM blk a JOIN blk b ON a.participant_id = b.participant_id AND a.block = 'A'
             AND b.block = 'B' AND b.idx = a.idx + {2 * MINUTES_PER_DAY}
        GROUP BY 1 ORDER BY 1""").fetchall()
    # Reference: same minute-of-day correlation between two ordinary different days
    # (records 1440-2879 = 2026-01-09 and 4320-5759 = 2026-01-11) for the same participants.
    ref = con.execute(f"""
        SELECT a.participant_id, round(corr(a.v, b.v), 4) FROM steps a JOIN steps b
          ON a.participant_id = b.participant_id AND b.idx = a.idx + {2 * MINUTES_PER_DAY}
        WHERE a.participant_id IN ({", ".join(repr(p) for p in DISPLACED)})
          AND a.idx BETWEEN {MINUTES_PER_DAY} AND {2 * MINUTES_PER_DAY - 1}
        GROUP BY 1 ORDER BY 1""").fetchall()
    checks["displaced_block"] = {
        "columns": ["participant", "sleep night date", "minutes asleep matched",
                    "zero-steps share", "mean HR"],
        "block_A_as_stamped_(night_of_2026-01-10)": asleep("A", 0),
        "block_A_redated_minus_2_days_(night_of_2026-01-08)": asleep("A", -2),
        "block_B_as_stamped_(night_of_2026-01-10)": asleep("B", 0),
        "corr_A_vs_B_same_minute_of_day_[steps, hr]": [list(x) for x in pair],
        "reference_corr_2026-01-09_vs_2026-01-11_steps": [list(x) for x in ref],
    }
    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}"[:3000])


if __name__ == "__main__":
    main()
