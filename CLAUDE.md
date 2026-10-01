# Rules for this repo

- DECISIONS.md is binding. Do not make design decisions that are not recorded there.
- If you find an ambiguity that is not covered (a threshold, a tie-break rule,
  a metric definition), STOP and ask me. Do not assume.
- Do not add dependencies or change schemas without asking first.
- Every cleaning rule needs: a unit test, a fixture that reproduces the defect,
  and a count in the data quality report.
- Thresholds and constants live in config.py, never hardcoded.
- During profiling: only report findings. Do not fix anything.
- Code and documentation language: [English]