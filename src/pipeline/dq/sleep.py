"""
Part 3e — sleep sessions and stages (DECISIONS.md D-003 SL-01..SL-09, G-03; D-010 PF-03,
PF-05..PF-07, T-05).

Application order (Checks.md, D-010): session keys (SLP-01..03) → value casts (FS-06) →
timestamps parsed / converted (SLP-06) → duplicates (SLP-04) → stages: values (FS-07), count
(SLP-12), allowed values (SLP-13), start before end (SLP-15), sort (SLP-14), recompute
duration_min (SLP-17), contiguity (SLP-16) → SLP-18 (sleep_end correction) → remaining session
checks (SLP-07..11, SLP-19, SLP-20) → SLP-05 coverage.
Stage-level failures quarantine the whole session. Outputs: typed work tables
`c_sleep_session` and `c_sleep_stage`.
"""

from pipeline.config import (
    EFFICIENCY_PCT_MAX,
    EFFICIENCY_PCT_MIN,
    EXPECTED_STAGE_COUNT,
    EXPECTED_STAGE_ORDER,
    EXPECTED_STUDY_DAYS,
    RESTLESSNESS_MAX,
    RESTLESSNESS_MIN,
    SLEEP_DURATION_MAX_H,
    SLEEP_DURATION_MIN_H,
    STAGE_VALUES,
    STUDY_END,
    STUDY_START,
)
from pipeline.dq.context import DQContext
from pipeline.dq.files import TRIM_MACRO
from pipeline.dq.survey import half_up
from pipeline.dq.timestamps import install_macros

SRC = "sleep"
BRONZE = "bronze_sleep"
NUMBER_RE = r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$"
DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
SESSION_COLUMNS = [
    "participant_id",
    "date",
    "sleep_onset",
    "sleep_end",
    "efficiency_pct",
    "restlessness",
    "stages",
]


def _n(ctx: DQContext, sql: str) -> int:
    return ctx.con.execute(sql).fetchone()[0]


def _quarantine_sessions(
    ctx: DQContext, check_id: str, keys_sql: str, reason: str
) -> int:
    """Quarantine the sessions whose (source_file, source_position) are returned by
    `keys_sql`, and drop their stages. The keys are materialized first: `keys_sql` usually
    reads c_sleep_stage, which is modified here."""
    con = ctx.con
    con.execute(f"CREATE OR REPLACE TEMP TABLE q_keys AS {keys_sql}")
    where = "(source_file, source_position) IN (SELECT * FROM q_keys)"
    has_stages = _n(
        ctx,
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_name = 'c_sleep_stage'",
    )
    moved = ctx.quarantine(check_id, SRC, "c_sleep_session", where, BRONZE, reason)
    if has_stages:
        con.execute(f"DELETE FROM c_sleep_stage WHERE {where}")
    return moved


def sleep_checks(ctx: DQContext) -> None:
    con, t = ctx.con, "c_sleep_session"
    install_macros(con)
    con.execute(f"CREATE OR REPLACE TABLE {t} AS SELECT * FROM w_sleep")
    n = _n(ctx, f"SELECT count(*) FROM {t}")

    # SLP-01 — record participant_id equals the folder name.
    folder = "regexp_extract(source_file, 'wearable_events/([^/]+)/', 1)"
    q = ctx.quarantine(
        "SLP-01",
        SRC,
        t,
        f"participant_id IS DISTINCT FROM {folder}",
        BRONZE,
        "participant_id differs from folder",
    )
    ctx.record("SLP-01", SRC, rows_checked=n, violations=q, rows_quarantined=q)

    # SLP-02 — participant enrolled.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    q = ctx.quarantine(
        "SLP-02",
        SRC,
        t,
        "participant_id NOT IN (SELECT participant_id FROM c_participants "
        "WHERE participant_id IS NOT NULL)",
        BRONZE,
        "participant not enrolled",
    )
    ctx.record("SLP-02", SRC, rows_checked=left, violations=q, rows_quarantined=q)

    # SLP-03 — wake-up date valid and inside the study window.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    bad = (
        f"date IS NULL OR NOT regexp_full_match(date, '{DATE_RE}') "
        f"OR try_cast(date AS DATE) IS NULL OR try_cast(date AS DATE) "
        f"NOT BETWEEN DATE '{STUDY_START}' AND DATE '{STUDY_END}'"
    )
    q = ctx.quarantine("SLP-03", SRC, t, bad, BRONZE, "date invalid or outside window")
    ctx.record("SLP-03", SRC, rows_checked=left, violations=q, rows_quarantined=q)

    # FS-06 — numeric session values (facts: quarantine).
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    not_num = " OR ".join(
        f"({c} IS NOT NULL AND NOT regexp_full_match({c}, '{NUMBER_RE}'))"
        for c in ("efficiency_pct", "restlessness")
    )
    q = ctx.quarantine("FS-06", SRC, t, not_num, BRONZE, "non-numeric session value")
    ctx.record("FS-06", SRC, rows_checked=left, violations=q, rows_quarantined=q)

    # SLP-06 — session timestamps parseable; Z / offset converted to study-local time.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    unparsed = "dq_ts_local(sleep_onset) IS NULL OR dq_ts_local(sleep_end) IS NULL"
    q6 = ctx.quarantine("SLP-06", SRC, t, unparsed, BRONZE, "unparseable timestamp")
    converted = _n(
        ctx,
        f"""SELECT count(*) FILTER (WHERE dq_ts_kind(sleep_onset) <> 'naive')
                                 + count(*) FILTER (WHERE dq_ts_kind(sleep_end) <> 'naive')
                            FROM {t}""",
    )
    ctx.flag(
        t,
        "dq_ts_kind(sleep_onset) <> 'naive' OR dq_ts_kind(sleep_end) <> 'naive'",
        "SLP-06",
    )
    ctx.rebuild(
        t,
        """* REPLACE (date::DATE AS date,
                                 dq_ts_local(sleep_onset) AS sleep_onset,
                                 dq_ts_local(sleep_end) AS sleep_end,
                                 efficiency_pct::DOUBLE AS efficiency_pct,
                                 restlessness::DOUBLE AS restlessness)""",
    )

    # SLP-04 — one session per participant and wake-up date (G-03).
    groups, _, removed = ctx.dedupe_last(
        t, ["participant_id", "date"], SESSION_COLUMNS, SRC
    )
    ctx.record(
        "SLP-04", SRC, rows_checked=left - q6, violations=groups, rows_changed=removed
    )

    # Stages: one row per array element, values normalized (FS-07, counted).
    con.execute(TRIM_MACRO)
    con.execute(f"""
        CREATE OR REPLACE TABLE c_sleep_stage AS
        WITH s AS (
            SELECT participant_id, date, source_file, source_position,
                   CASE WHEN json_type(stages::JSON) = 'ARRAY'
                        THEN json_extract(stages::JSON, '$[*]') ELSE [] END AS arr
            FROM {t}),
        e AS (
            SELECT participant_id, date, source_file, source_position,
                   generate_subscripts(arr, 1) AS src_seq, unnest(arr) AS el
            FROM s)
        SELECT participant_id, date, source_file, source_position, src_seq,
               el ->> '$.stage' AS stage_raw,
               lower(dq_trim(el ->> '$.stage')) AS stage,
               el ->> '$.start_time' AS start_raw,
               el ->> '$.end_time' AS end_raw,
               el ->> '$.duration_min' AS duration_raw
        FROM e""")
    nst = _n(ctx, "SELECT count(stage_raw) FROM c_sleep_stage")
    changed = _n(
        ctx, "SELECT count(*) FROM c_sleep_stage WHERE stage IS DISTINCT FROM stage_raw"
    )
    ctx.record("FS-07", SRC, rows_checked=nst, violations=changed, rows_changed=changed)

    per_session = (
        f"SELECT {t}.source_file, {t}.source_position, count(g.src_seq) AS k "
        f"FROM {t} LEFT JOIN c_sleep_stage g USING (source_file, source_position) "
        f"GROUP BY 1, 2"
    )

    # SLP-06 (stages) — stage timestamps parseable.
    q = _quarantine_sessions(
        ctx,
        "SLP-06",
        "SELECT DISTINCT source_file, source_position FROM c_sleep_stage "
        "WHERE dq_ts_local(start_raw) IS NULL OR dq_ts_local(end_raw) IS NULL",
        "unparseable stage timestamp",
    )
    converted += _n(
        ctx,
        """SELECT count(*) FILTER (WHERE dq_ts_kind(start_raw) <> 'naive')
                                  + count(*) FILTER (WHERE dq_ts_kind(end_raw) <> 'naive')
                             FROM c_sleep_stage""",
    )
    ctx.flag(
        t,
        """(source_file, source_position) IN (
                    SELECT source_file, source_position FROM c_sleep_stage
                    WHERE dq_ts_kind(start_raw) <> 'naive' OR dq_ts_kind(end_raw) <> 'naive')
                   AND NOT list_contains(dq_flags, 'SLP-06')""",
        "SLP-06",
    )
    ctx.record(
        "SLP-06",
        SRC,
        rows_checked=left,
        violations=q6 + q + converted,
        rows_changed=converted,
        rows_quarantined=q6 + q,
    )

    # SLP-12 — number of stages equals the expected count, empty included (SL-04).
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    q = _quarantine_sessions(
        ctx,
        "SLP-12",
        f"SELECT source_file, source_position FROM ({per_session}) "
        f"WHERE k <> {EXPECTED_STAGE_COUNT}",
        "wrong number of stages",
    )
    ctx.record("SLP-12", SRC, rows_checked=left, violations=q, rows_quarantined=q)

    # SLP-13 — every stage has an allowed value.
    allowed = "[" + ", ".join(f"'{v}'" for v in STAGE_VALUES) + "]"
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    q = _quarantine_sessions(
        ctx,
        "SLP-13",
        f"SELECT DISTINCT source_file, source_position FROM c_sleep_stage "
        f"WHERE stage IS NULL OR NOT list_contains({allowed}, stage)",
        "unknown stage value",
    )
    ctx.record("SLP-13", SRC, rows_checked=left, violations=q, rows_quarantined=q)

    # Typed stage timestamps (study-local).
    ctx.rebuild(
        "c_sleep_stage",
        """participant_id, date, source_file, source_position, src_seq,
        stage, stage_raw, dq_ts_local(start_raw) AS start_time,
        dq_ts_local(end_raw) AS end_time, duration_raw, []::VARCHAR[] AS dq_flags""",
    )

    # SLP-15 — every stage starts before it ends.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    q = _quarantine_sessions(
        ctx,
        "SLP-15",
        "SELECT DISTINCT source_file, source_position FROM c_sleep_stage "
        "WHERE start_time >= end_time",
        "stage does not start before it ends",
    )
    ctx.record("SLP-15", SRC, rows_checked=left, violations=q, rows_quarantined=q)

    # SLP-14 — sort by start_time, then check the documented order (SL-05).
    ctx.rebuild(
        "c_sleep_stage",
        """*, row_number() OVER (
        PARTITION BY source_file, source_position ORDER BY start_time, src_seq) AS stage_seq""",
    )
    resorted = _n(
        ctx,
        """SELECT count(DISTINCT (source_file, source_position))
                          FROM c_sleep_stage WHERE stage_seq <> src_seq""",
    )
    expected = "[" + ", ".join(f"'{v}'" for v in EXPECTED_STAGE_ORDER) + "]"
    out_of_order = (
        f"(source_file, source_position) IN (SELECT source_file, source_position "
        f"FROM c_sleep_stage GROUP BY 1, 2 "
        f"HAVING list(stage ORDER BY stage_seq) <> {expected})"
    )
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    ctx.record(
        "SLP-14",
        SRC,
        rows_checked=left,
        violations=ctx.flag(t, out_of_order, "SLP-14"),
        rows_changed=resorted,
    )

    # SLP-17 — duration_min recomputed from the timestamps, rounded half up (SL-07).
    span = "date_diff('second', start_time, end_time) / 60.0"
    ctx.rebuild("c_sleep_stage", f"*, {half_up(span)}::INTEGER AS duration_min")
    mismatch = (
        "duration_raw IS NULL OR NOT regexp_full_match(duration_raw, '^-?\\d+$') "
        "OR duration_raw::BIGINT <> duration_min"
    )
    nstages = _n(ctx, "SELECT count(*) FROM c_sleep_stage")
    fixed = ctx.flag("c_sleep_stage", mismatch, "SLP-17")
    ctx.record(
        "SLP-17", SRC, rows_checked=nstages, violations=fixed, rows_changed=fixed
    )

    # SLP-16 — stages contiguous: gaps and overlaps flagged (SL-06).
    con.execute("""
        CREATE OR REPLACE TEMP TABLE gaps AS
        SELECT source_file, source_position FROM (
            SELECT source_file, source_position, start_time,
                   lag(end_time) OVER (PARTITION BY source_file, source_position
                                       ORDER BY stage_seq) AS prev_end
            FROM c_sleep_stage)
        WHERE prev_end IS NOT NULL AND start_time <> prev_end GROUP BY 1, 2""")
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    ctx.record(
        "SLP-16",
        SRC,
        rows_checked=left,
        violations=ctx.flag(
            t, "(source_file, source_position) IN (SELECT * FROM gaps)", "SLP-16"
        ),
    )

    # SLP-18 — first stage starts at sleep_onset; last non-awake stage ends at sleep_end.
    # A sleep_end later than that end is replaced by it (PF-05, PF-06).
    con.execute("""
        CREATE OR REPLACE TEMP TABLE bounds AS
        SELECT source_file, source_position, min(start_time) AS first_start,
               max(end_time) FILTER (WHERE stage <> 'awake') AS last_sleep_end
        FROM c_sleep_stage GROUP BY 1, 2""")
    mism = (
        f"(source_file, source_position) IN (SELECT b.source_file, b.source_position "
        f"FROM bounds b JOIN {t} s USING (source_file, source_position) "
        f"WHERE b.first_start IS DISTINCT FROM s.sleep_onset "
        f"OR b.last_sleep_end IS DISTINCT FROM s.sleep_end)"
    )
    late = (
        f"(source_file, source_position) IN (SELECT b.source_file, b.source_position "
        f"FROM bounds b JOIN {t} s USING (source_file, source_position) "
        f"WHERE s.sleep_end > b.last_sleep_end)"
    )
    corrected = _n(ctx, f"SELECT count(*) FROM {t} WHERE {late}")
    violations = ctx.flag(t, mism, "SLP-18")
    con.execute(f"""UPDATE {t} SET sleep_end = b.last_sleep_end FROM bounds b
                    WHERE {t}.source_file = b.source_file
                      AND {t}.source_position = b.source_position
                      AND {t}.sleep_end > b.last_sleep_end""")
    ctx.record(
        "SLP-18", SRC, rows_checked=left, violations=violations, rows_changed=corrected
    )

    # SLP-07 — sleep_onset before sleep_end.
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    q = _quarantine_sessions(
        ctx,
        "SLP-07",
        f"SELECT source_file, source_position FROM {t} WHERE sleep_onset >= sleep_end",
        "sleep_onset not before sleep_end",
    )
    ctx.record("SLP-07", SRC, rows_checked=left, violations=q, rows_quarantined=q)

    # SLP-08 — plausible session duration (flag).
    left = _n(ctx, f"SELECT count(*) FROM {t}")
    hours = "date_diff('second', sleep_onset, sleep_end) / 3600.0"
    ctx.record(
        "SLP-08",
        SRC,
        rows_checked=left,
        violations=ctx.flag(
            t,
            f"{hours} NOT BETWEEN {SLEEP_DURATION_MIN_H} AND {SLEEP_DURATION_MAX_H}",
            "SLP-08",
        ),
    )

    # SLP-09 — date of sleep_end equals the wake-up date (keep date, flag; SL-02).
    ctx.record(
        "SLP-09",
        SRC,
        rows_checked=left,
        violations=ctx.flag(t, "sleep_end::DATE <> date", "SLP-09"),
    )

    # SLP-10 / SLP-11 — reported efficiency and restlessness in range (NULL + flag; SL-03).
    for check_id, col, lo, hi in (
        ("SLP-10", "efficiency_pct", EFFICIENCY_PCT_MIN, EFFICIENCY_PCT_MAX),
        ("SLP-11", "restlessness", RESTLESSNESS_MIN, RESTLESSNESS_MAX),
    ):
        checked = _n(ctx, f"SELECT count({col}) FROM {t}")
        nulled = ctx.null_and_flag(t, col, f"{col} NOT BETWEEN {lo} AND {hi}", check_id)
        ctx.record(
            check_id, SRC, rows_checked=checked, violations=nulled, rows_changed=nulled
        )

    # SLP-19 — reported vs recomputed efficiency: DQ-report metric, no flag (PF-07).
    # Recomputed per SL-09: non-awake minutes / all stage minutes × 100.
    n19, differ, median = con.execute(f"""
        WITH e AS (
            SELECT s.efficiency_pct AS reported,
                   100.0 * sum(g.duration_min) FILTER (WHERE g.stage <> 'awake')
                         / sum(g.duration_min) AS recomputed
            FROM {t} s JOIN c_sleep_stage g USING (source_file, source_position)
            GROUP BY s.source_file, s.source_position, s.efficiency_pct)
        SELECT count(*), count(*) FILTER (WHERE round(recomputed, 1) <> reported),
               median(abs(reported - recomputed))
        FROM e WHERE reported IS NOT NULL""").fetchone()
    ctx.record(
        "SLP-19",
        SRC,
        rows_checked=n19,
        violations=differ,
        metric_value=None if median is None else round(float(median), 4),
    )

    # SLP-20 — consecutive sessions of a participant do not overlap (flag the later one).
    ctx.record(
        "SLP-20",
        SRC,
        rows_checked=left,
        violations=ctx.flag(
            t,
            f"""(source_file, source_position) IN (
                SELECT source_file, source_position FROM (
                    SELECT source_file, source_position, sleep_onset,
                           lag(sleep_end) OVER (PARTITION BY participant_id
                                                ORDER BY sleep_onset, date) AS prev_end
                    FROM {t}) WHERE sleep_onset < prev_end)""",
            "SLP-20",
        ),
    )

    # SLP-05 — sessions per participant vs expected nights (report).
    rows = con.execute(f"""SELECT p.participant_id, count(s.date) FROM c_participants p
                           LEFT JOIN {t} s USING (participant_id)
                           WHERE p.participant_id IS NOT NULL GROUP BY 1""").fetchall()
    ctx.record(
        "SLP-05",
        SRC,
        rows_checked=len(rows),
        violations=sum(1 for _, k in rows if k != EXPECTED_STUDY_DAYS),
    )

    # Final shapes for stage 4.
    ctx.rebuild(
        t,
        """participant_id, date, sleep_onset, sleep_end, efficiency_pct,
                      restlessness, extra_fields, source_file, source_position, ingested_at,
                      run_id, dq_flags""",
    )
    ctx.rebuild(
        "c_sleep_stage",
        """participant_id, date, stage_seq::SMALLINT AS stage_seq,
                                    stage, start_time, end_time, duration_min, source_file,
                                    source_position, dq_flags""",
    )
