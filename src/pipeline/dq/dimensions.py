"""
Part 3c — dimensions: participants and devices (DECISIONS.md D-002 rule 3, D-003 D-01..D-04,
G-03, D-010 T-01..T-04).

Dimensions are never quarantined: an invalid field is set to NULL and flagged; the row stays.
Order (each step sees the previous one's result):
  participants  PAR-01 key → PAR-02 duplicates → FS-06 integer casts → PAR-03 device pattern →
                PAR-05..09 ranges / values → PAR-10 max HR vs 220 − age
  devices       DEV-04 duplicates → DEV-06 wear site → DEV-07 / DEV-08 calibration date →
                DEV-10 label parse → DEV-09 / DEV-11 firmware from the label (D-03)
  both          DEV-01 / DEV-02 orphans → DEV-03 / DEV-12 pair reconciliation (D-02, D-04) →
                PAR-04 device shared by several participants (D-01) → PAR-11 / DEV-05 counts
Outputs typed work tables `c_participants` and `c_devices` for stage 4.
"""

from pipeline.config import (
    AGE_MAX,
    AGE_MIN,
    CHRONOTYPE_VALUES,
    DEVICE_ID_PATTERN,
    DEVICE_LABEL_FIRMWARE_RE,
    DEVICE_LABEL_MODEL_RE,
    DEVICE_LABEL_SERIAL_RE,
    EXPECTED_PARTICIPANTS,
    FIRMWARE_PATTERN,
    GENDER_VALUES,
    HEIGHT_CM_MAX,
    HEIGHT_CM_MIN,
    MAX_HR_BASE,
    MAX_HR_MAX,
    MAX_HR_MIN,
    MAX_HR_OFFSET_TOLERANCE,
    PARTICIPANT_ID_PATTERN,
    STUDY_START,
    WEAR_SITE_VALUES,
)
from pipeline.dq.context import DQContext

INTEGER_RE = r"^-?\d+$"
DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
PARTICIPANT_COLUMNS = [
    "participant_id",
    "device_id",
    "age",
    "height_cm",
    "gender",
    "chronotype",
    "max_heart_rate",
]
DEVICE_COLUMNS = [
    "participant_id",
    "device_id",
    "wear_site",
    "calibration_date",
    "firmware_version",
    "device_label",
]


def _sql_list(values) -> str:
    return "[" + ", ".join(f"'{v}'" for v in values) + "]"


def _count(ctx: DQContext, sql: str) -> int:
    return ctx.con.execute(sql).fetchone()[0]


def participants(ctx: DQContext) -> None:
    con, src = ctx.con, "participants"
    con.execute(
        "CREATE OR REPLACE TABLE c_participants AS SELECT * FROM w_participants"
    )
    t = "c_participants"
    n = _count(ctx, f"SELECT count(*) FROM {t}")

    # PAR-01 — key not null and well-formed (ERROR: a dimension row cannot lose its key).
    bad_key = (
        f"participant_id IS NULL OR participant_id = '' OR "
        f"NOT regexp_full_match(participant_id, '{PARTICIPANT_ID_PATTERN}')"
    )
    ctx.record(
        "PAR-01",
        src,
        rows_checked=n,
        violations=_count(ctx, f"SELECT count(*) FROM {t} WHERE {bad_key}"),
    )

    # PAR-02 — one row per participant: exact copies dropped, conflicts → last wins (G-03).
    groups, _, removed = ctx.dedupe_last(
        t, ["participant_id"], PARTICIPANT_COLUMNS, src
    )
    ctx.record("PAR-02", src, rows_checked=n, violations=groups, rows_changed=removed)

    # FS-06 — integer columns (dimension: NULL + flag).
    changed = checked = 0
    for col in ("age", "height_cm", "max_heart_rate"):
        checked += _count(ctx, f"SELECT count({col}) FROM {t}")
        changed += ctx.null_and_flag(
            t,
            col,
            f"{col} IS NOT NULL AND NOT regexp_full_match({col}, '{INTEGER_RE}')",
            "FS-06",
        )
    ctx.record(
        "FS-06", src, rows_checked=checked, violations=changed, rows_changed=changed
    )
    ctx.rebuild(
        t,
        "* REPLACE (age::INTEGER AS age, height_cm::INTEGER AS height_cm, "
        "max_heart_rate::INTEGER AS max_heart_rate)",
    )

    # PAR-03 — device_id not null and well-formed.
    _null_flag_record(
        ctx,
        t,
        src,
        "PAR-03",
        "device_id",
        f"device_id IS NULL OR device_id = '' OR "
        f"NOT regexp_full_match(device_id, '{DEVICE_ID_PATTERN}')",
        checked_where="true",
    )

    # PAR-05..09 — ranges and allowed values (inclusive bounds, G-01).
    rules = [
        ("PAR-05", "age", f"age NOT BETWEEN {AGE_MIN} AND {AGE_MAX}"),
        (
            "PAR-06",
            "height_cm",
            f"height_cm NOT BETWEEN {HEIGHT_CM_MIN} AND {HEIGHT_CM_MAX}",
        ),
        ("PAR-07", "gender", f"NOT list_contains({_sql_list(GENDER_VALUES)}, gender)"),
        (
            "PAR-08",
            "chronotype",
            f"NOT list_contains({_sql_list(CHRONOTYPE_VALUES)}, chronotype)",
        ),
        (
            "PAR-09",
            "max_heart_rate",
            f"max_heart_rate NOT BETWEEN {MAX_HR_MIN} AND {MAX_HR_MAX}",
        ),
    ]
    for check_id, col, invalid in rules:
        _null_flag_record(
            ctx, t, src, check_id, col, f"{col} IS NOT NULL AND ({invalid})"
        )

    # PAR-10 — max_heart_rate consistent with 220 − age (flag only).
    both = "age IS NOT NULL AND max_heart_rate IS NOT NULL"
    off = (
        f"{both} AND abs(max_heart_rate - ({MAX_HR_BASE} - age)) "
        f"> {MAX_HR_OFFSET_TOLERANCE}"
    )
    ctx.record(
        "PAR-10",
        src,
        rows_checked=_count(ctx, f"SELECT count(*) FROM {t} WHERE {both}"),
        violations=ctx.flag(t, off, "PAR-10"),
    )


def devices(ctx: DQContext) -> None:
    con, src = ctx.con, "device_metadata"
    con.execute("CREATE OR REPLACE TABLE c_devices AS SELECT * FROM w_device_metadata")
    t = "c_devices"
    n = _count(ctx, f"SELECT count(*) FROM {t}")

    # DEV-04 — device_id unique, then participant_id unique (G-03 on each key).
    g1, _, r1 = ctx.dedupe_last(t, ["device_id"], DEVICE_COLUMNS, src)
    g2, _, r2 = ctx.dedupe_last(t, ["participant_id"], DEVICE_COLUMNS, src)
    ctx.record("DEV-04", src, rows_checked=n, violations=g1 + g2, rows_changed=r1 + r2)

    # DEV-06 — wear site in allowed values.
    _null_flag_record(
        ctx,
        t,
        src,
        "DEV-06",
        "wear_site",
        f"wear_site IS NOT NULL AND NOT list_contains("
        f"{_sql_list(WEAR_SITE_VALUES)}, wear_site)",
    )

    # DEV-07 — calibration_date is a valid ISO date; DEV-08 — before the study start.
    invalid_date = (
        f"calibration_date IS NOT NULL AND (NOT regexp_full_match("
        f"calibration_date, '{DATE_RE}') OR try_cast(calibration_date AS DATE) "
        f"IS NULL)"
    )
    _null_flag_record(ctx, t, src, "DEV-07", "calibration_date", invalid_date)
    ctx.rebuild(t, "* REPLACE (calibration_date::DATE AS calibration_date)")
    ctx.record(
        "DEV-08",
        src,
        rows_checked=_count(ctx, f"SELECT count(calibration_date) FROM {t}"),
        violations=ctx.flag(t, f"calibration_date >= DATE '{STUDY_START}'", "DEV-08"),
    )

    # DEV-10 — label parseable (firmware and serial extractable).
    ctx.rebuild(
        t,
        f"""*,
            nullif(regexp_extract(device_label, '{DEVICE_LABEL_FIRMWARE_RE}', 1), '')
                AS label_firmware,
            nullif(regexp_extract(device_label, '{DEVICE_LABEL_SERIAL_RE}', 1), '')
                AS label_serial,
            nullif(regexp_extract(device_label, '{DEVICE_LABEL_MODEL_RE}', 1), '')
                AS device_model""",
    )
    ctx.record(
        "DEV-10",
        src,
        rows_checked=_count(ctx, f"SELECT count(*) FROM {t}"),
        violations=ctx.flag(
            t, "label_firmware IS NULL OR label_serial IS NULL", "DEV-10"
        ),
    )

    # DEV-09 / DEV-11 — firmware: the label always wins (D-03).
    pattern_ok = (
        f"regexp_full_match(coalesce(firmware_version, ''), '{FIRMWARE_PATTERN}')"
    )
    dev09 = f"NOT {pattern_ok}"
    dev11 = f"{pattern_ok} AND label_firmware IS NOT NULL AND label_firmware <> firmware_version"
    rows = _count(ctx, f"SELECT count(*) FROM {t}")
    v09 = ctx.flag(t, dev09, "DEV-09")
    v11 = ctx.flag(t, dev11, "DEV-11")
    ctx.rebuild(
        t,
        f"""* REPLACE (CASE WHEN label_firmware IS NOT NULL THEN label_firmware
                            WHEN {pattern_ok} THEN firmware_version END
                       AS firmware_version),
            firmware_version AS firmware_reported""",
    )
    changed = "firmware_version IS DISTINCT FROM firmware_reported"
    c09 = _count(
        ctx,
        f"SELECT count(*) FROM {t} WHERE {changed} AND list_contains("
        f"dq_flags, 'DEV-09')",
    )
    c11 = _count(
        ctx,
        f"SELECT count(*) FROM {t} WHERE {changed} AND list_contains("
        f"dq_flags, 'DEV-11')",
    )
    ctx.rebuild(t, "* EXCLUDE (firmware_reported)")  # D-03: one firmware column
    ctx.record("DEV-09", src, rows_checked=rows, violations=v09, rows_changed=c09)
    ctx.record("DEV-11", src, rows_checked=rows, violations=v11, rows_changed=c11)


def links(ctx: DQContext) -> None:
    """Checks that need both dimensions."""
    con = ctx.con
    p, d = "c_participants", "c_devices"
    nd = _count(ctx, f"SELECT count(*) FROM {d}")

    # DEV-01 / DEV-02 — orphans (flag).
    ctx.record(
        "DEV-01",
        "device_metadata",
        rows_checked=nd,
        violations=ctx.flag(
            d,
            f"participant_id NOT IN (SELECT participant_id FROM {p} "
            f"WHERE participant_id IS NOT NULL)",
            "DEV-01",
        ),
    )
    ctx.record(
        "DEV-02",
        "device_metadata",
        rows_checked=nd,
        violations=ctx.flag(
            d,
            f"device_id NOT IN (SELECT device_id FROM {p} WHERE device_id IS NOT NULL)",
            "DEV-02",
        ),
    )

    # DEV-03 / DEV-12 — pair reconciliation (D-02, D-04). For each device row whose
    # participant exists, the winner is the label SN when it matches one side, otherwise
    # participants.csv. Both tables take the winner.
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE pairs AS
        SELECT d.source_position AS d_pos, d.participant_id, p.device_id AS p_dev,
               d.device_id AS m_dev, d.label_serial AS sn,
               CASE WHEN d.label_serial IS NOT NULL AND d.label_serial = d.device_id
                         THEN d.device_id
                    ELSE p.device_id END AS winner
        FROM {d} d JOIN {p} p USING (participant_id)""")
    mismatch = "p_dev IS DISTINCT FROM m_dev"
    sn_mismatch = "sn IS NOT NULL AND sn IS DISTINCT FROM m_dev"
    v03 = _count(ctx, f"SELECT count(*) FROM pairs WHERE {mismatch}")
    v12 = _count(ctx, f"SELECT count(*) FROM pairs WHERE {sn_mismatch}")
    changed = _count(
        ctx, "SELECT count(*) FROM pairs WHERE winner IS DISTINCT FROM p_dev"
    )
    changed += _count(
        ctx, "SELECT count(*) FROM pairs WHERE winner IS DISTINCT FROM m_dev"
    )
    ctx.flag(
        d, f"source_position IN (SELECT d_pos FROM pairs WHERE {mismatch})", "DEV-03"
    )
    ctx.flag(
        p,
        f"participant_id IN (SELECT participant_id FROM pairs WHERE {mismatch})",
        "DEV-03",
    )
    ctx.flag(
        d, f"source_position IN (SELECT d_pos FROM pairs WHERE {sn_mismatch})", "DEV-12"
    )
    con.execute(f"""
        UPDATE {p} SET device_id = pairs.winner FROM pairs
        WHERE {p}.participant_id = pairs.participant_id AND pairs.winner IS NOT NULL;
        UPDATE {d} SET device_id = pairs.winner FROM pairs
        WHERE {d}.source_position = pairs.d_pos AND pairs.winner IS NOT NULL;""")
    npairs = _count(ctx, "SELECT count(*) FROM pairs")
    ctx.record(
        "DEV-03",
        "device_metadata",
        rows_checked=npairs,
        violations=v03,
        rows_changed=changed,
    )
    ctx.record("DEV-12", "device_metadata", rows_checked=npairs, violations=v12)

    # PAR-04 — a device shared by several participants (D-01): keep the link only for the
    # participant device_metadata confirms (exactly one pair); otherwise NULL + flag on all.
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE shared AS
        SELECT device_id FROM {p} WHERE device_id IS NOT NULL
        GROUP BY 1 HAVING count(DISTINCT participant_id) > 1""")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE confirmed AS
        SELECT device_id, any_value(participant_id) AS participant_id FROM {d}
        WHERE device_id IN (SELECT device_id FROM shared)
        GROUP BY 1 HAVING count(DISTINCT participant_id) = 1""")
    lose = (
        "device_id IN (SELECT device_id FROM shared) AND (device_id, participant_id) "
        "NOT IN (SELECT device_id, participant_id FROM confirmed)"
    )
    affected = _count(
        ctx,
        f"SELECT count(*) FROM {p} WHERE device_id IN (SELECT device_id FROM shared)",
    )
    nulled = ctx.null_and_flag(p, "device_id", lose, "PAR-04")
    ctx.flag(p, "device_id IN (SELECT device_id FROM shared)", "PAR-04")
    ctx.record(
        "PAR-04",
        "participants",
        rows_checked=_count(ctx, f"SELECT count(device_id) FROM {p}") + nulled,
        violations=affected,
        rows_changed=nulled,
    )

    # PAR-11 / DEV-05 — counts (report).
    n = _count(ctx, f"SELECT count(*) FROM {p}")
    ctx.record(
        "PAR-11",
        "participants",
        rows_checked=n,
        violations=int(n != EXPECTED_PARTICIPANTS),
        metric_value=n,
    )
    without = _count(
        ctx,
        f"SELECT count(*) FROM {p} WHERE participant_id NOT IN "
        f"(SELECT participant_id FROM {d} WHERE participant_id IS NOT NULL)",
    )
    ctx.record("DEV-05", "device_metadata", rows_checked=n, violations=without)


def _null_flag_record(
    ctx: DQContext,
    table: str,
    source: str,
    check_id: str,
    column: str,
    invalid: str,
    checked_where: str | None = None,
) -> None:
    checked = _count(
        ctx,
        f"SELECT count(*) FROM {table} WHERE "
        f"{checked_where or f'{column} IS NOT NULL'}",
    )
    nulled = ctx.null_and_flag(table, column, invalid, check_id)
    ctx.record(
        check_id, source, rows_checked=checked, violations=nulled, rows_changed=nulled
    )


def dimension_checks(ctx: DQContext) -> None:
    participants(ctx)
    devices(ctx)
    links(ctx)
