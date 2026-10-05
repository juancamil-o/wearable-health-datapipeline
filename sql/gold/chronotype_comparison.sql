-- Deliverable query (DECISIONS.md D-005 A-12, A-13): chronotype A vs B on every gold metric.
-- Run with `make query`; every published table is a view over the current manifest.
-- Per participant mean first, then per cohort; descriptive only (no test, no intervals).
-- Exclusions: low-coverage days (M-03) and, for resting_hr, the steps_per_hour participants (PF-04).
SELECT
    metric,
    n_a,
    round(mean_a, 2)                AS mean_a,
    round(median_a, 2)              AS median_a,
    round(sd_a, 2)                  AS sd_a,
    n_b,
    round(mean_b, 2)                AS mean_b,
    round(median_b, 2)              AS median_b,
    round(sd_b, 2)                  AS sd_b,
    round(diff_mean_b_minus_a, 2)   AS diff_mean_b_minus_a,
    round(diff_median_b_minus_a, 2) AS diff_median_b_minus_a,
    n_participants_excluded         AS excluded
FROM gold_chronotype_comparison
ORDER BY list_position(
    ['steps_total', 'active_minutes', 'resting_hr', 'total_sleep_min', 'sleep_efficiency_pct',
     'deep_sleep_pct', 'sleep_midpoint_min', 'readiness_score', 'fatigue_score'],
    metric
);
