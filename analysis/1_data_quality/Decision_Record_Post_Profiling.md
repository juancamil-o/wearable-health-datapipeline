# Decision record — After profiling

Record of the post-profiling decision form, decided on 2026-10-03 (DECISIONS.md D-010). Sources:
`Profiling_Crosscheck.md` (same folder) and `analysis/0_profiling/findings.md`. "Finding X" =
profiling finding; "check X" = `Checks.md` ID. Each entry shows the decision taken, the rejected
alternatives with the one-line trade-off considered at the time, and where it is recorded.
*(recommended)* marks the option the form recommended; every decision here took it. Follow-up
questions asked after the form (PF-02 rounding, PF-08 detection) are included. The binding text is
`DECISIONS.md`: if this record and `DECISIONS.md` differ, `DECISIONS.md` wins. The form was
originally written in Spanish.

---

## Part 1 — No rule yet

### PF-01 · `data/raw/data_dictionary.md` (finding INV-02)
Undocumented file inside the snapshot, newer than the data (2026-08-31 vs 2026-07-22); unread at the
time.

**Decision:** A. Read it now and compare it with the PDF; the PDF stays the reference until the
differences are reviewed. Ingest copies it to raw (exact copy) but does not load it into bronze — it
may clarify or contradict rules already decided; better to know before implementing.
*(recommended)*
Outcome (2026-10-03): read and compared; same content as the PDF, no differences. The PDF stays
the reference.

**Rejected alternatives:**
- B. Ignore it: the PDF is the only reference — simplest; risks missing newer information.
- C. Treat it as the authoritative dictionary — newer and travels with the data; its content was
  unknown.

**Recorded in:** DECISIONS.md D-010 PF-01.

### PF-02 · `steps` with `_unit = "steps_per_hour"` (findings INV-07, STP-04)
3 participants (P005, P033, P038), 120,966 records (6 % of steps). Every non-zero value is a
multiple of 60; daily totals are ≈ 52 times the others'.

**Decision:** A. Convert to steps per minute (÷ 60), count the conversion and flag the records
WARNING — the ×60 structure is clear and makes the 3 participants comparable; it is a hypothesis
the source does not confirm, hence the flag. *(recommended)*

**Rejected alternatives:**
- B. Keep the values and flag WARNING; exclude those participants from step metrics — does not
  invent a conversion; loses 3 participants for steps.
- C. Records to QUARANTINE — the most conservative; the 3 files' quarantine rate would be 100 % and
  escalate to ERROR (XS-05), so the pipeline would never finish.
- D. Leave them unchanged — contaminates step totals and the cohort comparison.

**Decision (the 3 P005 records without `_unit`, all with seconds ≠ `00`):** A. The tag applies to
the whole file: treat them like the tagged records — their values are also multiples of 60.
*(recommended)*

**Rejected alternatives:**
- B. Treat them by their own tag (no conversion).

**Decision (follow-up: a non-integer result of ÷ 60):** Round half up, as in SL-07 / S-01; `steps`
stays an integer column; counted. *(recommended)*

**Rejected alternatives:**
- Floor (as M-01) — slightly undercounts steps.
- Keep decimals — exact, but `steps` becomes a decimal column (schema change).

**Recorded in:** DECISIONS.md D-010 PF-02; check STP-11.

### PF-03 · Which minutes belong to a sleep stage / session (finding XF-10)
Stages carry seconds (e.g. `22:54:29`); steps and heart rate are whole minutes. Used by resting HR
(D-005) and checks XS-02 and XS-03.

**Decision:** A. Minute `T` belongs to the stage if `start_time ≤ T < end_time` — no rounding at
all; each minute falls in exactly one stage; the rule used in profiling. *(recommended)*

**Rejected alternatives:**
- B. Floor the stage bounds to the minute — consistent with M-01; shifts the stage up to 59 s
  earlier.
- C. Round the bounds to the nearest minute.
- D. Assign the minute to the stage covering most of it — the most precise; the most complex.

**Recorded in:** DECISIONS.md D-010 PF-03.

### PF-04 · Heart rate of the 3 `steps_per_hour` participants (finding HR-06)
P005, P033, P038: heart rate ≈ 55 bpm higher every day from 07:00 to 21:59 (≈ 75,600 records);
normal at night. All within 40–200, so no range check catches it.

**Decision:** A. New check: WARNING on all those participants' heart rate and exclude them from HR
cohort aggregates — does not invent a correction; avoids biasing the chronotype comparison; follows
the M-03 precedent (exception to A-12a). *(recommended)*

**Rejected alternatives:**
- B. WARNING only (enters the aggregates, per A-12a) — visible but biases HR means.
- C. Those participants' heart rate to QUARANTINE — 100 % quarantine rate in 3 files → would
  escalate to ERROR (XS-05).
- D. No action.

**Recorded in:** DECISIONS.md D-010 PF-04; check XS-06.

---

## Part 2 — Accepted decisions that profiling contradicts

### PF-05 · Sleep session window: revise SL-08 (finding SLP-02, check SLP-18)
In 1,397 of 1,400 sessions, `sleep_end` = end of the last non-awake stage = start of `awake`; the
`awake` stage lasts 19–149 min **after** `sleep_end`. SL-08 (recompute `sleep_end` from the last
stage) would move it 19–149 min later and the session would absorb the `awake` stage.

**Decision:** A. Revert SL-08: keep the reported `sleep_onset` / `sleep_end` (`sleep_end` =
wake-up). SLP-18 now checks that the first stage starts at `sleep_onset` and the last non-awake stage
ends at `sleep_end` (WARNING if not) — matches the dictionary and 1,397 sessions; resting HR and the
sleep midpoint exclude time awake. *(recommended)*

**Rejected alternatives:**
- B. Keep SL-08 as is (session runs to the end of the last stage, `awake` included) — session =
  time in bed; `sleep_end` stops being the wake-up time.
- C. Keep both: `sleep_end` (wake-up) and `in_bed_end` (end of the last stage) — loses nothing; adds
  a column (schema change, needs approval).

**Recorded in:** DECISIONS.md D-010 PF-05 (D-003 SL-08 superseded).

### PF-06 · `sleep_end` 12–15.5 h after the end of sleep (finding SLP-03, 3 sessions)
P026 2026-01-23, P035 2026-01-20, P039 2026-01-14: `sleep_end` in the afternoon / evening of the
wake-up day; the stages end in the morning.

**Decision:** A. If `sleep_end` is later than the end of the last non-awake stage, replace it with
that end; count and flag WARNING — in the other 1,397 sessions they are the same instant; avoids
12–15 h of wakefulness inside resting HR. *(recommended)*

**Rejected alternatives:**
- B. WARNING only, no correction (SLP-08 flags them by duration) — resting HR would include hours
  awake.
- C. Session to QUARANTINE.

**Recorded in:** DECISIONS.md D-010 PF-06; check SLP-18.

### PF-07 · Check SLP-19 (reported vs recomputed `efficiency_pct`) and the value 50.0 (finding SLP-05)
With the SL-09 formula, the reported efficiency matches (± 0.1) in only 2 of 1,400 sessions; median
difference 12.2, p95 19.2. The reported value follows no formula derivable from the stages.

**Decision:** A. Keep SL-09 (publish the recomputed value; keep the reported one as
`reported_efficiency_pct`) and turn SLP-19 into a DQ-report metric, with no per-row flag — a flag on
almost every row says nothing. *(recommended)*

**Rejected alternatives:**
- B. Keep SLP-19 with `EFFICIENCY_TOLERANCE_PCT` = 20 — flags 54 sessions (3.9 %).
- C. Keep SLP-19 with a low tolerance (e.g. 5) — flags almost all.

**Decision (`efficiency_pct` exactly 50.0: 16 sessions, 13 participants; anomalous spike):** A. Treat
it as a valid value — it is in range and, with A above, feeds no metric. *(recommended)*

**Rejected alternatives:**
- B. Null + WARNING (suspected default value).

**Recorded in:** DECISIONS.md D-010 PF-07.

---

## Part 3 — Confirm effects of accepted rules

### PF-08 · First day stamped 2026-01-10 (findings STP-01, XF-11; P010, P019, P022, P025)
With G-03 + P-02 the later 2026-01-10 block wins and the first block is dropped; 2026-01-08 stays
empty (0 % coverage, flagged by M-03). The data cannot tell whether the first block belonged to
01-08.

**Decision:** A. Confirm the G-03 outcome and add a report check (WARNING) "repeated day block", so
it shows in the DQ report — explicit and verifiable; does not invent a day. *(recommended)*

**Rejected alternatives:**
- B. Re-date the first block to 2026-01-08 (−2 days) as a cleaning rule — recovers a day; no
  evidence supports it (XF-11).
- C. Both 2026-01-10 blocks to QUARANTINE — more conservative; loses 2 days per participant.

**Decision (follow-up: how the check detects a repeated block):** A calendar day whose records appear
in more than one contiguous block of the source file, evaluated after `Z` conversion. Today it
catches exactly the 4 participants, in both sources, and nothing else. *(recommended)*

**Rejected alternatives:**
- Any participant-day with minutes superseded by G-03 — simpler, but also reports P034's 2 repeated
  minutes as a "repeated day".

**Recorded in:** DECISIONS.md D-010 PF-08; checks STP-12, HR-13.

### PF-09 · Records with seconds ≠ `00` (findings STP-03, HR-02)
With M-01 (floor) + G-03 (last in the file wins): 25 colliding minutes per source. In heart rate, 23
of 25 have different values and **in 13 the injected value wins** because it appears later in the
file.

**Decision:** A. Before G-03: if a whole-minute record exists for the same minute (seconds = 00),
drop the record with seconds ≠ 00 (counted); otherwise apply M-01 — keeps the grid value; the
injected steps records only repeat the previous minute. *(recommended)*

**Rejected alternatives:**
- B. Confirm M-01 + G-03 as is — one rule fewer; the outcome depends on file order.
- C. Every record with seconds ≠ 00 to QUARANTINE (changes M-01).

**Recorded in:** DECISIONS.md D-010 PF-09 (amends D-003 M-01); checks STP-04, HR-05.

---

## Part 4 — Threshold values (D-003 C-01)

Values observed in profiling in parentheses. Every threshold took the recommended option.

| ID | Key (check; observed) | Decision | Rejected alternatives |
|---|---|---|---|
| T-01 | `AGE_MIN` / `AGE_MAX` (PAR-05; 25–59) | 18 / 100 — adult study; flags nobody today *(recommended)* | 18 / 90; 25 / 59 (observed range: any new participant outside it is flagged) |
| T-02 | `HEIGHT_CM_MIN` / `HEIGHT_CM_MAX` (PAR-06; 163–195) | 100 / 250 — catches only impossible errors (units, digits) *(recommended)* | 140 / 220 |
| T-03 | `MAX_HR_MIN` / `MAX_HR_MAX` (PAR-09; 157–203) | 120 / 230 — covers 220 − age for ages 18–100 with margin; flags nobody today *(recommended)* | 140 / 220 (also flags nobody today; stricter for future data) |
| T-04 | `MAX_HR_OFFSET_TOLERANCE` (PAR-10, flag only; offsets −28 to +37) | 40 — 0 flags today; catches only gross errors *(recommended)* | 20 (flags 9 participants); 10 (flags 20) |
| T-05 | `SLEEP_DURATION_MIN_H` / `SLEEP_DURATION_MAX_H` (SLP-08; 2.8–11.7 h without the 3 PF-06 sessions, which are 18.6–22.1 h) | 2 / 16 — flags no normal session; flags the 3 PF-06 sessions if uncorrected *(recommended)* | 3 / 12 (flags 2 short sessions, 2.8 h and 2.98 h); 4 / 11 |
| T-06 | `STEPS_HARD_MAX` (STP-08, QUARANTINE, per minute after PF-02; max 55 untagged, 2,460 tagged = 41/min after ÷ 60, sentinel 1,000,000) | 300 — above any human cadence; catches only the 1,000,000s (would quarantine most tagged data if PF-02 did not convert) *(recommended)* | 1,000; 10,000 |
| T-07 | `HR_HARD_MIN` / `HR_HARD_MAX` (HR-08, QUARANTINE; valid 42–136; sentinels −10, 999) | 25 / 250 — catches only the sentinels *(recommended)* | 30 / 220; 0 / 300 (also catches the sentinels but would accept 0 bpm) |
| T-08 | `STUCK_SENSOR_MIN_RUN_MINUTES` (HR-11; longest ordinary run 8 min; stuck runs 180 min) | 30 — 30 min of identical bpm is not physiological; catches shorter failures in future *(recommended)* | 60; 120 ("for hours", per the dictionary) |
| T-09 | `MIN_DAY_COVERAGE` (STP-10, HR-12; incomplete days 0 % or 75 %, the rest 100 %) | 0.80 — the 3 days with the 6-hour gap are flagged and left out of cohort aggregates *(recommended)* | 0.70 (those 3 days count as complete); 0.95 |
| T-10 | `STEPS_DURING_SLEEP_MAX` (XS-02; per session, mean steps/min in non-awake stages: median 0.16, p95 1.17, p99 1.81, max 4.35) | Mean steps per minute during sleep ≤ 2.0 — flags 9 of 1,312 sessions (0.7 %) *(recommended)* | Mean ≤ 1.0 (flags 89 sessions, 6.8 %); total steps per session ≤ 1,000 (median 63, p99 992) |
| T-11 | `QUARANTINE_RATE_MAX` (XS-05; max today ≈ 0.99 %, survey, P999) | 5 % — 5 times today's max; a source format change exceeds it easily *(recommended)* | 2 %; 10 % |
| T-12 | `ACTIVE_MINUTE_STEPS_THRESHOLD` (D-005; untagged steps: median 5, p95 18, p99 31, max 55; literature thresholds of ≈ 100 steps/min would give 0 active minutes) | 19 (≥ 20 steps/min) — 3.7 % of minutes, ≈ 54 min/day *(recommended)* | 9 (≥ 10 steps/min; 28 % of minutes, ≈ 400 min/day); 30 (= `STEPS_SOFT_MAX`, bursts only; 1 %, ≈ 15 min/day) |
| T-13 | `LOOKBACK_DAYS` (D-006 A-18) | 3 — covers the sleep session that needs D−1 heart rate and short late arrivals *(recommended)* | 7; 1 |
| T-14 | `RUN_RETENTION_DAYS` (D-006 A-20; weekly snapshots are never deleted) | 30 *(recommended)* | 7; 90 |

**Recorded in:** DECISIONS.md D-010, "Threshold values".
