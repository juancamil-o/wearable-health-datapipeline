# `analysis/` — study work, not part of the pipeline

Numbered in the order the phases were done. Nothing here runs in `make run`.

| Folder | Content |
|---|---|
| `0_profiling/` | `PROFILING_PLAN.md`, `findings.md` (findings + open decisions), `scripts/` (`make profile`), `output/` |
| `1_data_quality/` | `Checks.md` (check catalog, IDs used by the pipeline's DQ); `Profiling_Crosscheck.md` (profiling findings vs decisions); decision records `Decision_Record_Data_Quality.md` (→ D-003) and `Decision_Record_Post_Profiling.md` (→ D-010) |
| `2_architecture/` | Decision records `Decision_Record_Architecture.md` (→ D-004 – D-008) and `Decision_Record_Schemas.md` (→ D-011) |

Each decision record lists, per decision, the option taken, the rejected alternatives with the
trade-off considered, and where it is recorded in `DECISIONS.md` (which is the binding text).

ID prefixes overlap: profiling findings (`findings.md`, e.g. finding SLP-02) and checks
(`Checks.md`, e.g. check SLP-18) both use `PAR`, `DEV`, `SLP`, `STP`, `HR`. Always say which
one you mean ("finding SLP-02", "check SLP-18").
