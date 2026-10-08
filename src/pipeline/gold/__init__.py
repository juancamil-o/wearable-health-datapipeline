"""
Stage 5 - gold. Implemented.

Purpose:  Consumer marts: daily participant-day (clinical), participant dimension (both teams),
          weekly snapshot participant-week (biostatistics), chronotype cohort comparison
          (`build.py`). Weekly and comparison aggregate the daily mart as published (D-026 AU-07).
Inputs:   The run's work database (silver work tables of stage 4) and the published daily mart.
Outputs:  `data/lake/gold/gold_daily_participant/study_date=<d>/run_id=<id>/part.parquet`,
          `data/lake/gold/gold_participant/run_id=<id>/part.parquet`,
          `data/lake/gold/gold_weekly_participant/study_week=<w>/snapshot_version=<v>/part.parquet`,
          `data/lake/gold/gold_chronotype_comparison/run_id=<id>/part.parquet`.
Decisions: D-005, D-011, D-021, D-026.
"""
