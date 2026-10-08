# `sql/`

The stage SQL lives next to the Python that runs it in `src/pipeline/` (DuckDB, D-007 A-23).
This folder holds the SQL meant for readers:

- `gold/chronotype_comparison.sql`: the deliverable query (D-005 A-12, A-13; D-025; D-026 AU-09),
  run with `make query` (or `make docker-query`) against the published tables (one DuckDB view per
  table, built from the manifest). It computes the cohort comparison from `gold_daily_participant`
  and `gold_participant`; thresholds come from `config.py` as DuckDB variables
  (`getvariable('min_day_coverage')`). `make query QUERY=<file>` runs any other SQL file the same way.
