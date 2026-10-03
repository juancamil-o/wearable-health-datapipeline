"""
72 - Cross-source coherence.

Purpose:  Check the dictionary's claims that tie sources together, at lag 0:
          - steps and heart rate share the same per-minute grid (raw timestamp
            strings position by position, and minute sets under both Z readings);
          - heart rate tracks step bursts: mean heart rate by steps bucket, and the
            per-participant correlation of steps and heart rate;
          - heart rate dips during deep/REM sleep: mean heart rate per sleep stage
            versus outside sleep, overall and per participant; steps during sleep;
          - sleep `date` versus wake-up (re-stated from SLP-06 for completeness) and
            survey dates versus sleep nights: does each survey date have a sleep
            session with the same `date`, and does sleep_quality_score relate more to
            the night ending on the survey date than to neighbouring nights?
          Evidence filters (stated, not decisions): only minutes where each source has
          exactly one whole-minute record (heart rate under the converted Z reading);
          the Phase 2 sentinel-like values in config.EVIDENCE_EXCLUDE are left out;
          files tagged steps_per_hour are left out of the steps-bucket table (their
          scale differs, STP-04) but kept in correlations (scale-free).
          A minute timestamp T belongs to a stage when start_time <= T < end_time.
Inputs:   data/raw/health_summaries/wellness_survey.csv
          data/raw/wearable_events/P001..P050/{sleep,steps,heart_rate}.json
Outputs:  analysis/0_profiling/output/72_coherence/
            hr_by_steps_bucket.csv     steps bucket -> minutes, mean / p50 heart rate
            hr_by_sleep_stage.csv      stage (incl. 'outside sleep') -> minutes, mean HR, zero-steps share
            per_participant.csv        per participant: corr(steps, HR), mean HR per stage
            survey_vs_sleep.csv        per survey row: matching sleep session and its metrics
            checks.json                all aggregates + examples
Findings: XF-04 .. XF-07
"""

from common import connect, load_csv_raw, load_sleep, out_dir, write_csv, write_json
from config import CSV_FILES, EVIDENCE_EXCLUDE, RAW_DIR, STEPS_BUCKETS
from timeseries import load_minutes

OUT = out_dir("72_coherence")


def bucket_sql(col: str) -> str:
    b = STEPS_BUCKETS
    parts = []
    for i, lo in enumerate(b):
        hi = b[i + 1] - 1 if i + 1 < len(b) else None
        label = f"{lo}" if hi == lo else (f"{lo}-{hi}" if hi is not None else f"{lo}+")
        cond = f"{col} >= {lo}" + (f" AND {col} <= {hi}" if hi is not None else "")
        parts.append(f"WHEN {cond} THEN '{i}:{label}'")
    return "CASE " + " ".join(parts) + " END"


def rows_of(cur) -> list[dict]:
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def main() -> None:
    con = connect()
    load_minutes(con)
    load_sleep(con)
    load_csv_raw(con, RAW_DIR / CSV_FILES["wellness_survey"], "wel")
    checks: dict = {}

    # --- Same grid? -----------------------------------------------------------------
    r = con.execute("""
        SELECT count(*), count(*) FILTER (WHERE s.ts_raw = h.ts_raw),
               count(*) FILTER (WHERE s.ts_raw <> h.ts_raw),
               count(*) FILTER (WHERE s.ts_raw <> h.ts_raw AND s.ts_converted = h.ts_converted),
               count(*) FILTER (WHERE s.ts_raw <> h.ts_raw AND s.ts_converted <> h.ts_converted)
        FROM steps s FULL JOIN hr h USING (file_pid, idx)""".replace(
        "file_pid", "participant_id")).fetchone()
    checks["grid_by_position"] = dict(zip(
        ["positions", "same_raw_timestamp", "different_raw_timestamp",
         "different_raw_same_after_converting_z", "different_after_converting_z"], r))
    for reading in ("stripped", "converted"):
        checks[f"minute_sets_{reading}"] = dict(zip(
            ["steps_only", "hr_only"], con.execute(f"""
            SELECT (SELECT count(*) FROM (SELECT participant_id, ts_{reading} FROM steps
                                          EXCEPT SELECT participant_id, ts_{reading} FROM hr)),
                   (SELECT count(*) FROM (SELECT participant_id, ts_{reading} FROM hr
                                          EXCEPT SELECT participant_id, ts_{reading} FROM steps))
            """).fetchone()))

    # --- Evidence minutes -----------------------------------------------------------
    ex_s = ", ".join(str(v) for v in EVIDENCE_EXCLUDE["steps"])
    ex_h = ", ".join(str(v) for v in EVIDENCE_EXCLUDE["heart_rate"])
    con.execute(f"""
        CREATE OR REPLACE TABLE ev AS
        SELECT * FROM mu WHERE steps_n = 1 AND hr_n = 1 AND second(ts) = 0
          AND steps NOT IN ({ex_s}) AND hr NOT IN ({ex_h})""")
    checks["evidence_minutes"] = con.execute("SELECT count(*) FROM ev").fetchone()[0]

    # --- HR by steps bucket ---------------------------------------------------------
    hb = rows_of(con.execute(f"""
        SELECT {bucket_sql('steps')} AS steps_bucket, count(*) AS minutes,
               round(avg(hr), 2) AS mean_hr, quantile_cont(hr, 0.5) AS p50_hr,
               quantile_cont(hr, 0.95) AS p95_hr
        FROM ev WHERE unit IS NULL GROUP BY 1 ORDER BY 1"""))
    write_csv(OUT / "hr_by_steps_bucket.csv", hb)
    checks["hr_by_steps_bucket_untagged_files"] = hb

    # --- Minutes x sleep stage --------------------------------------------------------
    con.execute("""
        CREATE OR REPLACE TABLE evs AS
        SELECT ev.*, coalesce(g.stage, 'outside sleep') AS stage
        FROM ev LEFT JOIN g ON ev.participant_id = g.participant_id
                           AND ev.ts >= g.t0 AND ev.ts < g.t1""")
    checks["minutes_in_more_than_one_stage"] = con.execute(
        "SELECT count(*) - (SELECT count(*) FROM ev) FROM evs").fetchone()[0]
    hs = rows_of(con.execute("""
        SELECT stage, count(*) AS minutes, round(avg(hr), 2) AS mean_hr,
               quantile_cont(hr, 0.5) AS p50_hr,
               round(avg(CASE WHEN steps = 0 THEN 1.0 ELSE 0 END), 4) AS share_zero_steps
        FROM evs GROUP BY 1 ORDER BY mean_hr"""))
    write_csv(OUT / "hr_by_sleep_stage.csv", hs)
    checks["hr_by_sleep_stage"] = hs

    pp = rows_of(con.execute("""
        SELECT participant_id, round(corr(steps, hr), 4) AS corr_steps_hr,
               round(avg(hr) FILTER (WHERE stage = 'deep'), 2) AS hr_deep,
               round(avg(hr) FILTER (WHERE stage = 'rem'), 2) AS hr_rem,
               round(avg(hr) FILTER (WHERE stage = 'light'), 2) AS hr_light,
               round(avg(hr) FILTER (WHERE stage = 'awake'), 2) AS hr_awake,
               round(avg(hr) FILTER (WHERE stage = 'outside sleep'), 2) AS hr_outside,
               round(avg(CASE WHEN steps = 0 THEN 1.0 ELSE 0 END)
                     FILTER (WHERE stage IN ('deep', 'rem', 'light')), 4) AS zero_steps_share_asleep
        FROM evs GROUP BY 1 ORDER BY 1"""))
    write_csv(OUT / "per_participant.csv", pp)
    checks["per_participant"] = {
        "corr_steps_hr_min_max": [min(p["corr_steps_hr"] for p in pp), max(p["corr_steps_hr"] for p in pp)],
        "participants_corr_le_0": [p["participant_id"] for p in pp if p["corr_steps_hr"] <= 0],
        "participants_deep_lt_light": sum(1 for p in pp if p["hr_deep"] < p["hr_light"]),
        "participants_rem_lt_light": sum(1 for p in pp if p["hr_rem"] < p["hr_light"]),
        "participants_deep_lt_outside": sum(1 for p in pp if p["hr_deep"] < p["hr_outside"]),
        "participants_deep_not_lt_light": [p["participant_id"] for p in pp
                                           if not p["hr_deep"] < p["hr_light"]],
        "zero_steps_share_asleep_min": min(p["zero_steps_share_asleep"] for p in pp),
        "lowest_zero_steps_share_asleep": sorted(
            ((p["participant_id"], p["zero_steps_share_asleep"]) for p in pp), key=lambda x: x[1])[:5],
    }

    # --- Survey dates versus sleep nights -----------------------------------------------
    con.execute("""
        CREATE OR REPLACE TABLE sn AS
        SELECT s.participant_id, s.date, s.efficiency_pct,
               sum(g.duration_min) FILTER (WHERE g.stage <> 'awake') AS total_sleep_min
        FROM s JOIN g USING (file, idx) GROUP BY ALL""")
    sv = rows_of(con.execute("""
        SELECT w.line, w.participant_id, w.date, w.sleep_quality_score::INT AS sleep_quality_score,
               sn.date IS NOT NULL AS sleep_same_date, sn.total_sleep_min, sn.efficiency_pct
        FROM wel w LEFT JOIN sn ON sn.participant_id = w.participant_id AND sn.date = w.date::DATE
        ORDER BY w.line"""))
    write_csv(OUT / "survey_vs_sleep.csv", sv)
    lag_corr = {}
    for lag in (-1, 0, 1):
        lag_corr[str(lag)] = con.execute(f"""
            SELECT round(corr(w.sleep_quality_score::INT, sn.total_sleep_min), 4),
                   round(corr(w.sleep_quality_score::INT, sn.efficiency_pct), 4),
                   round(corr(w.fatigue_score::INT, sn.total_sleep_min), 4), count(*)
            FROM wel w JOIN sn ON sn.participant_id = w.participant_id
                              AND sn.date = w.date::DATE + {lag}""").fetchone()
    checks["survey_vs_sleep"] = {
        "survey_rows": len(sv),
        "with_sleep_same_date": sum(1 for x in sv if x["sleep_same_date"]),
        "without_sleep_same_date": [(x["participant_id"], x["date"]) for x in sv
                                    if not x["sleep_same_date"]][:20],
        "sleep_sessions_without_survey": con.execute("""
            SELECT count(*) FROM sn ANTI JOIN wel ON wel.participant_id = sn.participant_id
            AND wel.date::DATE = sn.date""").fetchone()[0],
        "corr_by_night_offset": {
            "columns": ["corr(sleep_quality, total_sleep_min)", "corr(sleep_quality, efficiency_pct)",
                        "corr(fatigue, total_sleep_min)", "pairs"],
            "offset_days(sleep.date = survey.date + offset)": lag_corr,
        },
    }
    write_json(OUT / "checks.json", checks)
    for k, v in checks.items():
        print(f"== {k}: {v}"[:2500])


if __name__ == "__main__":
    main()
