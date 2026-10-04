"""
Part 3d — wellness survey (DECISIONS.md D-003 S-01, G-03; D-010 T-11 via XS-05).

  SUR-01  participant_id exists in participants            QUARANTINE
  SUR-02  date valid ISO and within the study window       QUARANTINE
  SUR-03  one row per (participant_id, date)               duplicates: last occurrence wins
  SUR-04  scores are integers                              WARNING: non-integer numeric → round
                                                           half up; non-numeric → NULL, row stays
  SUR-05  each score within its scale                      WARNING: clamp to the scale
  SUR-06  surveys per participant vs EXPECTED_STUDY_DAYS   report
FS-06 does not apply separately here: the date is covered by SUR-02 and the scores by SUR-04
(the survey-only exception to FS-06, S-01). Output: typed work table `c_wellness_survey`.
"""

from pipeline.config import (
    EXPECTED_STUDY_DAYS,
    STUDY_END,
    STUDY_START,
    SURVEY_SCORE_RANGES,
)
from pipeline.dq.context import DQContext

NUMBER_RE = r"^-?\d+(\.\d+)?$"
INTEGER_RE = r"^-?\d+$"
DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
SRC = "wellness_survey"
COLUMNS = ["participant_id", "date", *SURVEY_SCORE_RANGES]


def half_up(expr: str) -> str:
    """SQL for round-half-up to an integer (D-003: neither Python's round(), half to even,
    nor DuckDB's round(), half away from zero, is half up for negative values)."""
    return f"floor(({expr})::DECIMAL(38, 10) + 0.5)"


def survey_checks(ctx: DQContext) -> None:
    con, t = ctx.con, "c_wellness_survey"
    con.execute(f"CREATE OR REPLACE TABLE {t} AS SELECT * FROM w_wellness_survey")
    n = ctx.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]

    # SUR-01 — participant must be enrolled.
    orphan = (
        "participant_id IS NULL OR participant_id NOT IN "
        "(SELECT participant_id FROM c_participants WHERE participant_id IS NOT NULL)"
    )
    q = ctx.quarantine(
        "SUR-01", SRC, t, orphan, "bronze_wellness_survey", "participant not enrolled"
    )
    ctx.record("SUR-01", SRC, rows_checked=n, violations=q, rows_quarantined=q)

    # SUR-02 — valid ISO date inside the study window.
    n2 = n - q
    bad_date = (
        f"date IS NULL OR NOT regexp_full_match(date, '{DATE_RE}') "
        f"OR try_cast(date AS DATE) IS NULL "
        f"OR try_cast(date AS DATE) NOT BETWEEN DATE '{STUDY_START}' AND DATE '{STUDY_END}'"
    )
    q2 = ctx.quarantine(
        "SUR-02",
        SRC,
        t,
        bad_date,
        "bronze_wellness_survey",
        "date invalid or outside window",
    )
    ctx.record("SUR-02", SRC, rows_checked=n2, violations=q2, rows_quarantined=q2)
    ctx.rebuild(t, "* REPLACE (date::DATE AS date)")

    # SUR-03 — one survey per participant and day (G-03).
    groups, _, removed = ctx.dedupe_last(t, ["participant_id", "date"], COLUMNS, SRC)
    ctx.record(
        "SUR-03", SRC, rows_checked=n2 - q2, violations=groups, rows_changed=removed
    )

    # SUR-04 — integer scores: round half up, or NULL when not numeric (S-01).
    checked = violations = changed = 0
    for col in SURVEY_SCORE_RANGES:
        checked += con.execute(f"SELECT count({col}) FROM {t}").fetchone()[0]
        not_int = f"{col} IS NOT NULL AND NOT regexp_full_match({col}, '{INTEGER_RE}')"
        violations += ctx.flag(t, not_int, "SUR-04")
        changed += con.execute(f"SELECT count(*) FROM {t} WHERE {not_int}").fetchone()[
            0
        ]
        con.execute(
            f"""UPDATE {t} SET {col} = CASE
                    WHEN regexp_full_match({col}, '{NUMBER_RE}')
                        THEN {half_up(col)}::BIGINT::VARCHAR
                    END
                WHERE {not_int}"""
        )
    ctx.record(
        "SUR-04", SRC, rows_checked=checked, violations=violations, rows_changed=changed
    )
    ctx.rebuild(
        t,
        "* REPLACE ("
        + ", ".join(f"{c}::INTEGER AS {c}" for c in SURVEY_SCORE_RANGES)
        + ")",
    )

    # SUR-05 — clamp to the scale (S-01).
    checked = clamped = 0
    for col, (lo, hi) in SURVEY_SCORE_RANGES.items():
        checked += con.execute(f"SELECT count({col}) FROM {t}").fetchone()[0]
        out = f"{col} NOT BETWEEN {lo} AND {hi}"
        clamped += ctx.flag(t, out, "SUR-05")
        con.execute(
            f"UPDATE {t} SET {col} = greatest({lo}, least({hi}, {col})) WHERE {out}"
        )
    ctx.record(
        "SUR-05", SRC, rows_checked=checked, violations=clamped, rows_changed=clamped
    )
    ctx.rebuild(
        t,
        "* REPLACE ("
        + ", ".join(f"{c}::SMALLINT AS {c}" for c in SURVEY_SCORE_RANGES)
        + ")",
    )

    # SUR-06 — surveys per participant vs expected study days (report).
    rows = con.execute(
        f"""SELECT p.participant_id, count(s.date) FROM c_participants p
            LEFT JOIN {t} s USING (participant_id)
            WHERE p.participant_id IS NOT NULL GROUP BY 1"""
    ).fetchall()
    off = [pid for pid, k in rows if k != EXPECTED_STUDY_DAYS]
    ctx.record("SUR-06", SRC, rows_checked=len(rows), violations=len(off))
