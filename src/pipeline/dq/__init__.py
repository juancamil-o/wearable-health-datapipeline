"""
Stage 3 (and again after 5) - dq. PLACEHOLDER: not implemented yet.

Purpose:  Check catalog keyed by the `Checks.md` IDs. Stage 3: input checks + cleaning rules + quarantine, before silver. After stage 5: output invariants (PK, not null, FK, reconciliation), always ERROR. Writes the DQ report.
Inputs:   Bronze tables (stage 3); silver and gold tables (after stage 5).
Outputs:  Cleaned rows, quarantine table, `dq_flags`, DQ report (JSON + Markdown), `dq_results`.
Decisions: D-002; D-003; D-004 A-07; D-006 A-21; D-007 A-24; analysis/1_data_quality/Checks.md
"""
