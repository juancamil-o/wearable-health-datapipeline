# Profiling Plan

## Purpose

Understand the raw data before any cleaning rule is written. This phase produces
**evidence, not fixes**. Every data quality decision in `DECISIONS.md` must be
traceable to a finding produced here.

## Ground rules

- **Read-only.** Never modify, move, or rewrite anything under `data/raw/`.
- **No fixing, no deciding.** Do not clean, impute, or transform data. Do not choose
  thresholds, tie-break rules, or metric definitions. When a finding needs a decision,
  record it under "Decision needed" with the options you observe, without recommending one.
- **Pinned snapshot.** Profile only the files listed in `data/raw_manifest.json`.
  If the files on disk do not match the manifest, stop and report.
- **Quantify everything.** Every finding states an absolute count, a percentage of rows,
  and the number of participants affected.
- **Show evidence.** Every finding cites the script that produced it and at least one
  concrete example (file path plus record index or key).
- **Distrust the dictionary.** Verify every explicit claim in `docs/data_dictionary.pdf`,
  and actively look for issues it does not mention.
- **Keep output small.** Print aggregates and samples (at most ~10 example rows),
  never full files.
- **Tooling.** Use DuckDB for profiling. Do not add other
  dependencies without asking.
- **Checkpoints.** Stop at every checkpoint below, summarize what you found,
  and wait for my go-ahead before continuing.

## Inputs

- `data/raw/` — snapshot of `s3://example-wearable-raw-bucket/data/`
- `data/raw_manifest.json` — object keys, sizes, ETags, last-modified dates
- `docs/data_dictionary.pdf`
- Study constants (from the dictionary, to be verified):
  - Window: 2026-01-08 to 2026-02-04 inclusive (28 days)
  - Participants: 50 (P001–P050)
  - Local timezone: UTC-05:00

## Script conventions

- Location: `profiling/scripts/`, numbered in execution order
  (e.g. `00_inventory.py`, `10_participants.py`, `20_device_metadata.py`, ...).
- Each script starts with a header docstring containing:
  - **Purpose**: what it checks
  - **Inputs**: which files it reads
  - **Outputs**: which files it writes
  - **Findings**: the finding IDs it produces
- Each script writes its raw results to `profiling/output/<script_name>/` (CSV or JSON).
- Scripts are deterministic. No random sampling without a fixed seed.
- A single entrypoint runs everything in order: `make profile`.
- `profiling/scripts/README.md` lists every script, what it checks, and which findings
  it produced.

## Phase 1 — File level

Expected inventory: 3 CSV files and 50 participant folders with 3 JSON files each.

For every file, check:

- Exists where expected; flag missing and unexpected files
- Size and record count versus the nominal count in the dictionary
- Parseable (valid CSV / valid JSON) and encoding
- Header or top-level keys versus the dictionary schema
- Types as parsed versus documented types
- Per-participant JSON files: the `participant_id` inside matches the folder name

**Checkpoint 1.**

## Phase 2 — Column and row level, per file

Order (reference tables first, then dependent sources):

1. `participants.csv`
2. `device_metadata.csv`
3. `wellness_survey.csv`
4. `sleep.json`
5. `steps.json`
6. `heart_rate.json`

Profile per-participant JSON files across all 50 participants together,
breaking down by participant wherever counts differ between them.

### Column checks (apply all that fit the column's type)

- **All columns:** null/empty count, distinct count, values that do not parse as the
  documented type
- **Identifiers:** pattern conformity, uniqueness where expected, case and whitespace variants
- **Categorical:** full value distribution, including case, spacing, and spelling variants
- **Numeric:** min, max, percentiles (p1, p5, p50, p95, p99), values outside documented
  ranges, suspicious sentinel values (e.g. 0, -1, 999)
- **Dates and timestamps:** every format variant present (with/without milliseconds,
  `Z` suffix, explicit offsets), values outside the study window, non-whole-minute values
  where minute grain is expected
- **Free text:** recurring patterns, what can be extracted, and how often extraction fails

### Row checks

- Exact duplicates, and duplicates on the expected key (state the key you assume per file)
- Internal consistency between fields of the same row (derived fields versus their inputs,
  start before end)
- **Time series** (steps, heart rate): gaps in the expected per-minute grid, duplicate
  timestamps, runs of identical consecutive values (report the run-length distribution,
  not a judgment), plausibility versus documented ranges
- **Nested arrays** (sleep stages): stage order, continuity between stages (gaps or
  overlaps), `duration_min` versus timestamps, session bounds versus stage bounds,
  sessions per participant versus the expected 28
- Timestamp order versus file position: report any record whose timestamp is
  out of order relative to its neighbours in the file
- For every duplicated key: the file position of each copy and whether their values differ

### Dictionary contract

Close each file's section with a checklist of every explicit claim the dictionary makes
about that file, each marked **Confirmed**, **Violated** (with counts), or **Not verifiable**.

**Checkpoint 2 after each file** (six stops in total).

## Phase 3 — Cross-file and general

- **Referential integrity:** `participant_id` and `device_id` across all files;
  orphans in both directions; conflicts between files that carry the same attribute
- **Coverage:** participant × day matrix showing which sources have data; completeness
  per source
- **Cross-source coherence:**
  - Steps and heart rate share the same per-minute grid
  - Heart rate tracks step bursts and dips during deep/REM sleep, as documented
  - Sleep `date` is consistent with wake-up timestamps
  - Survey dates align with sleep nights
- **Time alignment:** taking every timestamp format variant into account, do sources
  line up in time?
- **Concentration:** are issues concentrated in specific participants, devices,
  firmware versions, or dates?

**Checkpoint 3.**

## Finding format

Every finding in `profiling/findings.md` uses this template:

```markdown
### [ID] Short title
- **Scope:** file | column | row | cross-file
- **Observation:** what was found
- **Magnitude:** count, % of rows, participants affected
- **Example:** file path + record key, value(s)
- **Expected:** what the dictionary says, or "no documented expectation"
- **Script:** profiling/scripts/NN_name.py
- **Possible explanation:** optional, explicitly marked as a hypothesis
- **Decision needed:** yes/no. If yes: the question and the options observed (no recommendation)
```

ID prefixes: `INV` (inventory), `PAR` (participants), `DEV` (device metadata),
`WEL` (wellness survey), `SLP` (sleep), `STP` (steps), `HR` (heart rate),
`XF` (cross-file). Number sequentially within each prefix (`HR-01`, `HR-02`, ...).

## Structure of `profiling/findings.md`

1. **Header:** manifest hash, run date, how to reproduce (`make profile`)
2. **Part 1 — File level**
3. **Part 2 — Column and row level:** one section per file, each ending with its
   dictionary contract checklist
4. **Part 3 — Cross-file**
5. **Part 4 — General summary:**
   - Top issues by magnitude
   - Issues not mentioned in the data dictionary
   - Open decisions: a list linking to every finding with "Decision needed: yes"
