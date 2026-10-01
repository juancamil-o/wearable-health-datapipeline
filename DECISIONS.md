# Design Decisions

Binding record of design decisions (see `CLAUDE.md`). If it is not here, it is not decided.

Format per decision: context, decision, rejected alternatives, consequences,
when to revisit.

---

## D-001 — Silver model and storage/query engine

**Date:** 2026-09-30
**Status:** Accepted

### Context
- Current volume: ~400 MB of raw JSON; ~4M minute-grain rows
  (50 participants × 40,320 minutes × 2 signals); ~1,400 sleep sessions,
  ~7,000 sleep stages, ~1,400 surveys, 50 participants.
- At this volume any engine performs well; the choice is driven by idempotency,
  how quality constraints are guaranteed, the local → cloud path, and the ability
  to scale without redesigning.

### Decision
1. **Silver logical model: relational.** Typed tables with explicit grain and
   primary key, related by keys. The model is engine-agnostic.
2. **Storage: Parquet** (columnar, file-based).
3. **Query/transformation engine: DuckDB (SQL).**

### Rejected alternatives
| Alternative | Why rejected |
|---|---|
| Postgres | Enforces PK/FK and offers `MERGE`/`ON CONFLICT`, but row-oriented storage is slow for the scans and aggregations that gold and biostatistics need, it requires an always-on server (RDS), and its scaling path is weak (> ~100M rows). |
| Iceberg/Delta + Spark/Athena | Atomic `MERGE`, time travel and horizontal scale, but oversized for ~4M rows and adds dependencies and operational complexity. It is the evolution path (see "When to revisit"). |

### Consequences
- **Constraints are not enforced by the engine** (PK uniqueness, referential
  integrity, not null): they are verified by tests and pipeline checks.
- **No transactions or `MERGE` on plain Parquet:** idempotency is achieved by
  overwriting whole partitions. The partition key is still pending.
- Natural cloud mapping: Parquet on S3, queried with Athena/Glue. The detailed
  local ↔ cloud mapping is pending (separate architecture decision).

### When to revisit
Reference: 1 participant-year ≈ 525k minutes ≈ 1M rows with two signals.
- **~1B rows** (≈ 1k–5k participants × 1 year): single-node DuckDB is at its
  limit; evaluate Iceberg + a distributed engine.
- **10B+ rows:** migrate to a distributed lakehouse. The silver logical model
  stays; the table format and engine change.
- If biostatistics needs native versioned snapshots, re-evaluate Iceberg/Delta
  (time travel) even if volume does not require it.

### Approved dependencies
- `duckdb` (approved by the user on 2026-09-30). Writes Parquet natively, without
  `pyarrow`. The exact version is pinned when the project is created.

---

## D-002 — Data quality severity levels

**Date:** 2026-09-30
**Status:** Accepted

### Context
The raw data is dirty by design. With only two levels (ERROR / WARNING), every bad
row forces a choice between stopping the whole pipeline and letting bad data
through. Severity must depend on the **scope** of the failure: does it make the
whole output untrustworthy, or only one row?

### Decision
Three severity levels:

| Level | When | Effect |
|---|---|---|
| **ERROR** | The failure makes the whole output untrustworthy (structural, contract, or output-invariant violation). | The run **fails and publishes nothing**; the last good version of the tables stays in place. The DQ report is still written for diagnosis. Non-zero exit code. |
| **QUARANTINE** | A single row is unusable. | The row is **excluded from silver** and written to a quarantine table with the reason. The run continues. |
| **WARNING** | A single row is suspicious but plausible. | The row **passes to silver with a flag** (`dq_flags`). Consumers decide whether to use it. |

Rules:
1. **Every level is counted in the DQ report**, including checks with 0 violations.
2. **Rate escalation:** if the share of quarantined rows in a source file exceeds a
   threshold, the check escalates to ERROR (likely a source format change, not
   dirty data). The threshold lives in `config.py`.
3. **Dimensions are never quarantined.** For `participants` and `device_metadata`,
   an invalid field is set to null and flagged; the row stays. Quarantining a
   dimension row would orphan all of that participant's events in cascade. The
   participant is excluded only from analyses that need the nulled field.
4. **Severity is separate from cleaning.** Corrections (e.g. converting `Z`
   timestamps, filling firmware from the label, dropping identical duplicates) are
   cleaning rules, each with a unit test, a fixture and a count (see `CLAUDE.md`).
   A check has two attributes: severity and cleaning action.

### Rejected alternatives
| Alternative | Why rejected |
|---|---|
| Two levels (ERROR / WARNING) | Forces stopping everything for one row or letting bad data through. |
| ERROR on any invalid row | The pipeline would never complete on this dataset. |
| Silent fix or drop | Not verifiable; the brief explicitly evaluates verifiability. |

### Consequences
- Publishing must be atomic (a failed run leaves the previous output intact).
- A quarantine table and a `dq_flags` column are part of the silver design.
- Each check in `1. Data Quality/Checks.md` needs a severity and a cleaning action.

---

## Pending (not decided — do not assume)
- How to serve clinical (daily) and biostatistics (weekly, different schema);
  what data each team needs.
- Week definition: study week vs ISO week.
- Layers (medallion or other) and partition key.
- DQ framework (custom checks vs a library — a library is a new dependency).
- Value of the quarantine-rate escalation threshold (D-002).
- Severity and cleaning action per check (proposals in `1. Data Quality/Checks.md`).
- Orchestration and local ↔ cloud mapping.
