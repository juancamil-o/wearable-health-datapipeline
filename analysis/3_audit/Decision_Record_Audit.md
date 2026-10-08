# Decision record — Audit

Record of the audit decisions, decided on 2026-10-06 (DECISIONS.md D-026). Source: `findings.md`
(same folder). "AUD-xx" = audit finding; "AU-xx" = its decision; "finding X" = profiling finding;
"check X" = `Checks.md` ID. Each entry shows the decision taken, the rejected alternatives with the
one-line trade-off considered at the time, and where it is recorded. *(recommended)* marks the
option the questions recommended; every decision here took it. Entries marked "not asked
separately" were fixes of an existing decision's intent, proposed during implementation. The binding
text is `DECISIONS.md`: if this record and `DECISIONS.md` differ, `DECISIONS.md` wins. The questions
were originally asked in Spanish.

---

## Part 1 — Operations

### AU-01 · Concurrent runs (finding AUD-01)
Two runs started together both exited 0 and one run's partitions disappeared from the manifest.

**Decision:** A. A lake lock plus a publish check. Every command that writes the lake holds
`_lock.json`, created atomically (`O_CREAT | O_EXCL`; in S3 a conditional PUT `If-None-Match: *`) and
removed at the end; a second writer fails at once. A lock older than `LOCK_STALE_HOURS` belongs to a
dead run and is replaced. Before publishing, the run checks that the manifest is still the one it
read, and fails without publishing otherwise. *(recommended)*

**Rejected alternatives:**
- B. Publish check only (optimistic) — the second run does all the work and then fails; two runs can
  still write the same weekly snapshot path.
- C. Document "concurrency 1" in the scheduler only — no protection against a manual run.

**Decision (follow-up: `LOCK_STALE_HOURS`):** 6 hours — a wide margin over a run's duration (~1 min
today) that still recovers on the same day. *(recommended)* A `pipeline.cli unlock` command (`make
unlock`) removes a lock by hand.

**Rejected alternatives:**
- 2 hours — faster recovery; little margin if runs grow with the study.
- 24 hours — a crash blocks the next daily run unless someone unlocks.

**Recorded in:** DECISIONS.md D-026 AU-01.

### AU-02 · Weekly snapshot versions (finding AUD-02)
Not asked separately: A-08a already says a frozen week gets a new version when its content changes,
and A-20 that readers go through the manifest. The fix compares with the version the manifest
publishes; a changed week gets the number after the highest version ever published (manifest
history), so published numbers are contiguous; an unpublished file at that path is replaced.

**Recorded in:** DECISIONS.md D-026 AU-02.

### AU-03 · Quarantine-rate escalation and stuck sensors (finding AUD-03)
A sensor stuck ≈ 34 h in one file escalated XS-05 and stopped publication for all 50 participants.

**Decision:** A. Quarantines by HR-11 do not count toward the XS-05 rate
(`QUARANTINE_RATE_EXCLUDED_CHECKS`). A stuck sensor is a known physical failure, not a format
change; its minutes still leave silver. Every other quarantine reason still escalates.
*(recommended)*

**Rejected alternatives:**
- B. XS-05 becomes an alert (WARNING): report and alert, but publish — loses the protection against
  format changes that D-002 rule 2 exists for.
- C. Keep it and document the risk.

**Recorded in:** DECISIONS.md D-026 AU-03; `Checks.md` XS-05.

### AU-10 · Rollback validation (finding AUD-10)
Not asked separately: `rollback` refuses an unknown run ID and a manifest whose partitions no longer
exist (retention), with a clear error and exit code 1; it also takes the lake lock.

**Recorded in:** DECISIONS.md D-026 AU-10.

---

## Part 2 — Data quality and metrics

### AU-04 · STP-09 flags (finding AUD-04)
854 of 1,400 participant-days carried flags only because of step bursts the dictionary allows.

**Decision:** A. STP-09 becomes report-only: its minutes are counted in the DQ report, no row is
flagged (as SLP-19 after PF-07). `flagged_value_count` stops counting bursts. *(recommended)*

**Rejected alternatives:**
- B. Keep the flag in `dq_flags` but leave it out of `flagged_value_count` (a list of informational
  checks in config) — two meanings for one column.
- C. Keep it as it is.

**Recorded in:** DECISIONS.md D-026 AU-04; `Checks.md` STP-09.

### AU-05 · PF-04 and `resting_hr` (finding AUD-05)
New evidence: 4.9 % of the 3 participants' in-session minutes fall at 07:00–21:59; their session
heart rate is 70.0 bpm vs 67.6 before 07:00 (others 65.9 vs 65.8): the exclusion avoids a ≈ 2.4 bpm
leak.

**Decision:** A. Keep PF-04 and document the evidence (README and this audit). Daily `mean_hr` of
those participants stays published with the XS-06 flag. *(recommended)*

**Rejected alternatives:**
- B. Include them in `resting_hr` — recovers n = 3 in cohort A, accepting the ≈ 2.4 bpm bias.
- C. Include them using only minutes before 07:00 — a participant-specific rule.

**Recorded in:** DECISIONS.md D-026 AU-05.

### AU-06 · Coverage of `resting_hr` (finding AUD-06)

**Decision:** A. New column `gold_daily_participant.resting_hr_coverage_pct`: heart-rate minutes of
the sleep window ÷ the window's minutes (PF-03: every whole minute T with onset ≤ T < end). In the
weekly mart and the cohort comparison, `resting_hr` counts on a day only when this coverage is at
least `MIN_DAY_COVERAGE`; it replaces the calendar-day test for this metric. Schema change approved.
*(recommended)*

**Rejected alternatives:**
- B. No new column; `resting_hr` NULL when the window is below the threshold — loses the value and
  hides why.
- C. Keep the day test and document it.

**Recorded in:** DECISIONS.md D-026 AU-06.

---

## Part 3 — Modeling and consumers

### AU-07 · One source of truth for the marts (finding AUD-07)

**Decision:** A. `gold_weekly_participant` and `gold_chronotype_comparison` are computed from
`gold_daily_participant` as the run will publish it (published partitions overlaid with the ones the
run writes). Biostatistics is the exact aggregation of what clinical sees; a late change outside
the daily window reaches both only through a backfill. *(recommended)*

**Rejected alternatives:**
- B. Keep computing from all of bronze and document the divergence.

**Recorded in:** DECISIONS.md D-026 AU-07 (amends D-021 "Gold is computed from the run's work
database").

### AU-08 · Participant attributes for clinical (finding AUD-08)

**Decision:** A. New table `gold_participant`, one row per participant: `participant_id`,
`chronotype`, `age`, `gender`, `height_cm`, `steps_unit_per_hour`; readable by both teams. No
`device_id` (A-14 stands). *(recommended)*

**Rejected alternatives:**
- B. Grant clinical read access to `silver_participants` — documentation only; a consumer reads the
  silver layer.
- C. Denormalize `chronotype`, `age`, `gender` into `gold_daily_participant` — reverses SC-07.

**Recorded in:** DECISIONS.md D-026 AU-08.

### AU-09 · Deliverable query and activity timing (finding AUD-09)
Multiple choice; both options taken.

**Decision 1:** the deliverable query recomputes the comparison in SQL from
`gold_daily_participant` + `gold_participant`; a test checks it equals
`gold_chronotype_comparison`.

**Decision 2:** new metric `activity_midpoint_min`: steps-weighted mean minute of the day (minutes
after local midnight), in the daily mart, the weekly mart (`_mean`, `_sd`, `_n_days`) and the
comparison; valid on days with enough step coverage. Schema change approved.

**Rejected alternative:** neither (keep the query and the metrics as they were).

**Recorded in:** DECISIONS.md D-026 AU-09.

### AU-11 · Deploying the schema change (finding AUD-11)

**Decision:** A. A run that finds published daily partitions with another column set fails with an
explicit error ("run --full-refresh"), publishing nothing; the first run after deploying this
version is a full refresh. Consistent with the explicit contract of A-33. *(recommended)*

**Rejected alternatives:**
- B. Read with `union_by_name`: old partitions give NULL in the new columns and those days silently
  drop out of the new metrics.

**Recorded in:** DECISIONS.md D-026 AU-11.

---

## Part 4 — Documentation (no decision)

and the code without a design question; see DECISIONS.md D-026 "Implementation details".
