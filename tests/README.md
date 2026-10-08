# `tests/`

- `unit/`: one test per cleaning rule (CLAUDE.md; D-007 A-28), plus the stage modules.
- `fixtures/rules/`: `_base/` (3 clean participants) and one folder per rule whose overlay reproduces
  the defect, with `expected.json` (counts in the DQ report, resulting values).
- `fixtures/e2e/`: the small fixture dataset used by the integration tests and CI (D-006 A-15a,
  D-024): 4 participants × 28 days with one injected defect per family. `generate.py` documents the
  defects and regenerates `source/` (versioned).
- `integration/`: end-to-end CLI runs on that dataset (full refresh → daily run → backfill; exact DQ
  report counts, output invariants, gold), the OUT-05 idempotency test (two runs → identical row
  counts and checksums), the run lock and the deliverable query vs the materialized comparison.
- Audit regressions (D-026): `unit/test_lock.py`, and in `unit/test_gold.py`,
  `unit/test_output_publish.py`, `unit/test_dq_context.py` the tests marked with their AU-xx ID.
- Rule fixtures assert flags with `dq_flags` (must be present) and `dq_flags_absent` (must not be).

Every cleaning rule also needs a count in the DQ report (CLAUDE.md).
