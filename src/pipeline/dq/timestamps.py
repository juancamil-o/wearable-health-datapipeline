"""
Timestamp parsing shared by sleep and minute data (DECISIONS.md D-003 SL-01, M-02; D-010).

DuckDB's plain CAST to TIMESTAMP silently drops a `Z` or `+hh:mm` suffix (finding INV-08), so
values are classified first and converted explicitly to study-local time (UTC−05:00):
  dq_ts_kind(v)   'naive' | 'utc' (Z suffix) | 'offset' (±hh:mm) | 'invalid'
  dq_ts_local(v)  local TIMESTAMP, or NULL when the value is not a valid timestamp
"""

from pipeline.config import STUDY_UTC_OFFSET_HOURS

NAIVE = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?"


def install_macros(con) -> None:
    local = STUDY_UTC_OFFSET_HOURS
    con.execute(
        f"""
        CREATE OR REPLACE MACRO dq_ts_kind(v) AS CASE
            WHEN v IS NULL THEN 'invalid'
            WHEN regexp_full_match(v, '{NAIVE}') THEN 'naive'
            WHEN regexp_full_match(v, '{NAIVE}Z') THEN 'utc'
            WHEN regexp_full_match(v, '{NAIVE}[+-]\\d{{2}}:\\d{{2}}') THEN 'offset'
            ELSE 'invalid' END;
        CREATE OR REPLACE MACRO dq_ts_local(v) AS CASE dq_ts_kind(v)
            WHEN 'naive' THEN try_cast(v AS TIMESTAMP)
            WHEN 'utc' THEN try_cast(left(v, -1) AS TIMESTAMP) + INTERVAL ({local}) HOUR
            WHEN 'offset' THEN try_cast(left(v, -6) AS TIMESTAMP)
                - (CASE WHEN substr(v, -6, 1) = '-' THEN -1 ELSE 1 END)
                  * (substr(v, -5, 2)::INTEGER * 60 + substr(v, -2, 2)::INTEGER)
                  * INTERVAL 1 MINUTE
                + INTERVAL ({local}) HOUR
            END;
        """
    )
