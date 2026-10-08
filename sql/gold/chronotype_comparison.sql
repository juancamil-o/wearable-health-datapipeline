-- Deliverable query (DECISIONS.md D-005 A-12, A-13; D-026 AU-09): chronotype A vs B on every gold
-- metric, computed here from the analytical layer itself — the clinical daily mart
-- (gold_daily_participant) and the participant dimension (gold_participant). Run with
-- `make query`; every published table is a view over the current manifest, and
-- getvariable('min_day_coverage') is MIN_DAY_COVERAGE from config.py.
-- It reproduces the materialized gold_chronotype_comparison (a test checks they agree).
--
-- Method (A-12): mean per participant first, then per cohort; descriptive only (no test, no
-- intervals). A day counts for a metric only when that metric's own source is covered (M-03,
-- SC-05, AU-06); resting_hr leaves out the steps_per_hour participants (PF-04); participants
-- without a chronotype are left out.
WITH days AS (
    SELECT
        d.participant_id,
        p.chronotype,
        CASE WHEN NOT d.steps_low_coverage THEN d.steps_total END::DOUBLE          AS steps_total,
        CASE WHEN NOT d.steps_low_coverage THEN d.active_minutes END::DOUBLE       AS active_minutes,
        CASE WHEN NOT d.steps_low_coverage THEN d.activity_midpoint_min END::DOUBLE
                                                                                   AS activity_midpoint_min,
        CASE WHEN d.resting_hr_coverage_pct >= 100 * getvariable('min_day_coverage')
              AND NOT p.steps_unit_per_hour THEN d.resting_hr END::DOUBLE          AS resting_hr,
        d.total_sleep_min::DOUBLE                                                  AS total_sleep_min,
        d.sleep_efficiency_pct::DOUBLE                                             AS sleep_efficiency_pct,
        d.deep_sleep_pct::DOUBLE                                                   AS deep_sleep_pct,
        d.sleep_midpoint_min::DOUBLE                                               AS sleep_midpoint_min,
        d.readiness_score::DOUBLE                                                  AS readiness_score,
        d.fatigue_score::DOUBLE                                                    AS fatigue_score
    FROM gold_daily_participant d
    JOIN gold_participant p USING (participant_id)
    WHERE p.chronotype IS NOT NULL
),
per_participant AS (            -- one mean per participant and metric
    SELECT participant_id, chronotype, metric, round(avg(value), 6) AS value
    FROM days
    UNPIVOT INCLUDE NULLS (value FOR metric IN (
        steps_total, active_minutes, activity_midpoint_min, resting_hr, total_sleep_min,
        sleep_efficiency_pct, deep_sleep_pct, sleep_midpoint_min, readiness_score, fatigue_score))
    GROUP BY ALL
)
SELECT
    metric,
    count(value) FILTER (WHERE chronotype = 'A')                        AS n_a,
    round(avg(value) FILTER (WHERE chronotype = 'A'), 2)                AS mean_a,
    round(median(value) FILTER (WHERE chronotype = 'A'), 2)             AS median_a,
    round(stddev_samp(value) FILTER (WHERE chronotype = 'A'), 2)        AS sd_a,
    count(value) FILTER (WHERE chronotype = 'B')                        AS n_b,
    round(avg(value) FILTER (WHERE chronotype = 'B'), 2)                AS mean_b,
    round(median(value) FILTER (WHERE chronotype = 'B'), 2)             AS median_b,
    round(stddev_samp(value) FILTER (WHERE chronotype = 'B'), 2)        AS sd_b,
    round(avg(value) FILTER (WHERE chronotype = 'B')
          - avg(value) FILTER (WHERE chronotype = 'A'), 2)              AS diff_mean_b_minus_a,
    round(median(value) FILTER (WHERE chronotype = 'B')
          - median(value) FILTER (WHERE chronotype = 'A'), 2)           AS diff_median_b_minus_a,
    (SELECT count(*) FROM gold_participant) - count(value)              AS excluded
FROM per_participant
GROUP BY metric
ORDER BY list_position(
    ['steps_total', 'active_minutes', 'activity_midpoint_min', 'resting_hr', 'total_sleep_min',
     'sleep_efficiency_pct', 'deep_sleep_pct', 'sleep_midpoint_min', 'readiness_score',
     'fatigue_score'],
    metric
);
