"""
Pipeline configuration. PLACEHOLDER: no values defined yet.

Every threshold and constant lives here, never hardcoded (CLAUDE.md).
To be filled from:
  - DECISIONS.md D-003 "Confirmed constants (from the data dictionary)";
  - thresholds pending after profiling (DECISIONS.md "Pending"), e.g.
    QUARANTINE_RATE_MAX, ACTIVE_MINUTE_STEPS_THRESHOLD, MIN_DAY_COVERAGE,
    STUCK_SENSOR_MIN_RUN_MINUTES, EFFICIENCY_TOLERANCE_PCT;
  - operational values: LOOKBACK_DAYS, RUN_RETENTION_DAYS, default data source (D-006).

The profiling constants in analysis/0_profiling/scripts/config.py are not reused here:
they describe claims under test, not pipeline rules.
"""
