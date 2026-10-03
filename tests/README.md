# `tests/` (placeholders)

- `unit/`: one test per cleaning rule (CLAUDE.md; D-007 A-28).
- `fixtures/`: one fixture reproducing each defect, plus the small fixture dataset used by
  tests and CI (D-006 A-15a).
- `integration/`: end-to-end run on the fixture dataset, and the idempotency test (two runs →
  identical row counts and checksums).

Every cleaning rule also needs a count in the DQ report (CLAUDE.md).
