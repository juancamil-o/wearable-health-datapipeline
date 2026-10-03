# `analysis/` — study work, not part of the pipeline

Numbered in the order the phases were done. Nothing here runs in `make run`.

| Folder | Content |
|---|---|
| `0_profiling/` | `PROFILING_PLAN.md`, `findings.md` (findings + open decisions), `scripts/` (`make profile`), `output/` |
| `1_data_quality/` | `Checks.md` (check catalog, IDs used by the pipeline's DQ), `Open_Decisions.md` (decision form → DECISIONS.md D-002, D-003) |
| `2_architecture/` | `Open_Decisions.md` (decision form → DECISIONS.md D-004 – D-008) |

ID prefixes overlap: profiling findings (`findings.md`, e.g. finding SLP-02) and checks
(`Checks.md`, e.g. check SLP-18) both use `PAR`, `DEV`, `SLP`, `STP`, `HR`. Always say which
one you mean ("finding SLP-02", "check SLP-18").
