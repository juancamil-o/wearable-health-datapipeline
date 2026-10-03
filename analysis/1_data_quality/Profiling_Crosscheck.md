# Profiling ↔ decisions cross-check

Maps every open question raised by profiling (`analysis/0_profiling/findings.md`, Part 4)
to the accepted rules in `DECISIONS.md` and the checks in `Checks.md`, and says what is still open.
This document decides nothing; it prepared the post-profiling decision form, now recorded in `Decision_Record_Post_Profiling.md`.

**Resolved:** every open item and threshold below was decided in `DECISIONS.md` D-010 (2026-10-03).

"Finding X" = profiling finding; "check X" = `Checks.md` ID; D-003 rule IDs (G-03, SL-08, …) are
written as-is.

**Status legend**
- **Covered:** an accepted rule handles it; profiling confirms the rule works on this data.
- **Covered, side effect:** an accepted rule handles it, but profiling shows an outcome worth
  confirming.
- **Covered, threshold pending:** the rule exists; only its config value is missing (D-003 C-01).
- **Conflict:** an accepted rule contradicts what profiling shows. These are already listed in
  DECISIONS.md "Pending".
- **Not covered:** no rule exists.

## 1. The 17 open questions from profiling

| # | Findings | Question | Rule(s) | Status | What profiling shows under the rule / what remains |
|---|---|---|---|---|---|
| 1 | INV-02 | Role of `data/raw/data_dictionary.md` | — | **Not covered** | Not read. Open: ignore, diff against the PDF, or treat as authoritative. Also: does ingest (D-006 A-16) copy it? |
| 2 | INV-07, STP-04 | Meaning of `steps` tagged `_unit = "steps_per_hour"` | Check FS-05 (WARNING on an unexpected key) | **Not covered** (Pending) | FS-05 only detects the key (120,963 records, 3 participants). Open: keep, ÷60, flag or exclude, and how to treat the 3 untagged records in P005. |
| 3 | INV-08, HR-01, XF-09 | Normalising `Z` heart-rate timestamps | Checks STP-03, HR-03 (convert to UTC−05:00), HR-04 / M-02 (collisions → G-03) | **Covered** | Converting fits the grid exactly and is the only reading that correlates with steps (r 0.63–0.74 vs ≈0.1). 0 collisions after conversion (XF-04), so M-02 never triggers. |
| 4 | PAR-06, HR-04 | Upper bound for plausible heart rate | Checks HR-09 (soft 40–200, WARNING), HR-10 (> `max_heart_rate`, WARNING), HR-08 (hard range, QUARANTINE) | **Covered, threshold pending** | Both soft bounds apply and flag the same 2 readings (999). `HR_HARD_MIN` / `HR_HARD_MAX` decide whether −10 and 999 are quarantined (see §2). |
| 5 | DEV-02 | Firmware source | D-03 (label always wins); checks DEV-09, DEV-11 | **Covered** | 15 blanks filled with 2.1.8; 0 overwrites of a differing value (35/35 already agree). |
| 6 | WEL-01, XF-01 | Survey rows of non-enrolled `P999` | Check SUR-01 (QUARANTINE) | **Covered** | 14 rows quarantined (0.99 % of the file); P999 appears in no other source. |
| 7 | SLP-02 | Session window: onset → `sleep_end`, or → end of last stage | SL-08 (recompute `sleep_onset` / `sleep_end` from stages); check SLP-18 | **Conflict** (Pending) | SL-08 moves `sleep_end` later by 19–149 min (median 59) in 1,397 sessions, so the session absorbs the `awake` stage; `sleep_end` would no longer be the wake-up time the dictionary describes. Also affects resting HR (D-005) and sleep midpoint. |
| 8 | SLP-03 | `sleep_end` 12–15 h after the stages (3 sessions) | SL-08; check SLP-08 (duration plausibility, WARNING) | **Depends on #7** | With SL-08 as written, the 3 are corrected (end replaced by last stage end, which moves it 11.3–14.4 h earlier). If SL-08 changes, they need a rule; with `SLEEP_DURATION_MAX_H` below 18.6 h, SLP-08 flags them. |
| 9 | SLP-04 | `duration_min` ≠ timestamps (4 `deep` stages) | SL-07 (timestamps win; recompute); check SLP-17 | **Covered** | 4 stages recomputed; the 4 implausible `deep_sleep_pct` values (69.8–71.8 %) disappear. |
| 10 | SLP-05 | `sleep_efficiency_pct` definition; role of `efficiency_pct`; is 50.0 real? | SL-09 (= candidate B: non-awake ÷ all stage minutes; publish recomputed, keep `reported_efficiency_pct`); check SLP-19 (WARNING, `EFFICIENCY_TOLERANCE_PCT`); check SLP-10 (range) | **Conflict** (Pending) for SLP-19; **Not covered** for 50.0 | The reported value matches candidate B within 0.1 in only 2/1,400 sessions. The absolute difference has median 12.2 and p95 19.2, so any tolerance below ≈ 19 flags almost every session. The 16 sessions at exactly 50.0 are in range, so SLP-10 does not catch them. |
| 11 | STP-01, HR-02, XF-11 | First-day block stamped 2026-01-10 (4 participants) | G-03 (last occurrence wins) + P-02 (drop exact duplicates); M-03 (coverage) | **Covered, side effect** (Pending lists "recovering the mis-dated first day") | In effect G-03 already decides "drop block A". The later 2026-01-10 block wins every minute (steps: 2,175 identical copies dropped, 3,585 differing copies superseded; heart rate: 582 and 5,178), and 2026-01-08 stays empty: a 0 %-coverage day flagged by M-03. No rule re-dates; XF-11 finds no evidence that re-dating would be right. Open: confirm, or add an explicit rule. |
| 12 | STP-02, HR-02 | Missing minutes (6-hour gaps) | M-03 (`coverage_pct`, flag below `MIN_DAY_COVERAGE`, excluded from cohort aggregates); checks STP-10, HR-12 | **Covered, threshold pending** | 3 participant-days at 75 % coverage per source (see §2). |
| 13 | STP-03, HR-02 | Off-minute and repeated records; tie-break when copies differ | M-01 (floor to the minute) + G-03 (last occurrence wins); checks STP-04, STP-06, HR-05, HR-07 | **Covered, side effect** | Simulated (scratch script, not profiling): 25 colliding minutes and 30 records removed per source. Steps: 19 groups identical, 6 differ. **Heart rate: 23 of 25 groups differ, and in 13 the injected off-minute value wins**, because it comes after the whole-minute record in the file. Open: accept, or prefer the whole-minute record. |
| 14 | STP-05, HR-03 | Sentinel-like values | Checks STP-07 (≥ `STEPS_HARD_MIN` = 0), STP-08 (≤ `STEPS_HARD_MAX`), HR-08 (hard range) | **Covered, threshold pending** | STP-07 quarantines the 2 `-1`s. The 2 `1,000,000`s, 2 `-10`s and 2 `999`s are quarantined only if the hard bounds exclude them (§2). |
| 15 | HR-05 | Stuck-sensor detection and treatment | M-04 (QUARANTINE whole run); check HR-11 (`STUCK_SENSOR_MIN_RUN_MINUTES`) | **Covered, threshold pending** | Any value from 9 to 180 min selects the same 2 runs, 360 minutes (P003, P042). |
| 16 | XF-10 | Mapping second-precision sleep stages to minutes | — | **Not covered** (Pending: "which minutes belong to a sleep session") | Used by resting HR (D-005) and checks XS-02 and XS-03. Options are in finding XF-10. |
| 17 | HR-06 | Heart rate of the 3 `steps_per_hour` participants (+55 bpm by day) | Checks HR-09, HR-10 do not catch it (values in range) | **Not covered** (Pending: "HR inflated by it") | About 75,600 records in P005, P033 and P038. It barely affects resting HR (normal at night) but inflates daytime HR metrics. |

## 2. Thresholds still to set, with what profiling observed

Values not given by the dictionary (D-003 C-01). Observations only; no value is proposed.

| Config key | Check | Observed in profiling | Findings |
|---|---|---|---|
| `AGE_MIN`, `AGE_MAX` | PAR-05 | 25–59 | PAR-04 |
| `HEIGHT_CM_MIN`, `HEIGHT_CM_MAX` | PAR-06 | 163–195 | PAR-04 |
| `MAX_HR_MIN`, `MAX_HR_MAX` | PAR-09 | 157–203 | PAR-04, PAR-06 |
| `MAX_HR_OFFSET_TOLERANCE` | PAR-10 | Implied offset −28 to +37; \|offset\| ≥ 20 for 10 participants | PAR-05 |
| `SLEEP_DURATION_MIN_H`, `SLEEP_DURATION_MAX_H` | SLP-08 | onset → `sleep_end`: 2.8–11.7 h without the 3 outliers (p1–p99 3.98–9.97); outliers at 18.6–22.1 h. Under SL-08 (onset → last stage end): 3.28–14.05 h (p1–p99 4.62–11.6). The value depends on #7. | SLP-02, SLP-03 |
| `EFFICIENCY_TOLERANCE_PCT` | SLP-19 | \|reported − candidate B\|: median 12.2, p95 19.2, max 39.4 | SLP-05 |
| `STEPS_HARD_MAX` | STP-08 | Untagged files max 55; tagged files max 2,460; sentinel 1,000,000 | STP-04, STP-05, STP-06 |
| `HR_HARD_MIN`, `HR_HARD_MAX` | HR-08 | Valid range 42–136; sentinels −10 and 999 | HR-03 |
| `STUCK_SENSOR_MIN_RUN_MINUTES` | HR-11 | Longest ordinary run 8 min; the two stuck runs 180 min; nothing in between | HR-05 |
| `MIN_DAY_COVERAGE` | STP-10, HR-12 | Incomplete days are 0 % (2026-01-08 for 4 participants) or 75 % (3 days); every other day 100 % | XF-03 |
| `STEPS_DURING_SLEEP_MAX` | XS-02 | Share of zero-step minutes while asleep, per participant: 0.85–0.95 | XF-06 |
| `ACTIVE_MINUTE_STEPS_THRESHOLD` | D-005 | Untagged steps/min: 0 in 35.2 %, median 5, p95 18, p99 31, max 55 (tagged files ×60) | STP-06 |
| `QUARANTINE_RATE_MAX` | XS-05 | Highest per-file quarantine rate under the current rules ≈ 0.99 % (survey, P999). Heart-rate files with a stuck run ≈ 0.45 % (180 / 40,320). | WEL-01, HR-05 |
| `LOOKBACK_DAYS`, `RUN_RETENTION_DAYS` | D-006 | Not informed by the data | — |

## 3. Accepted decisions that profiling confirms

- **D-003 confirmed constants:** all hold on this snapshot, including `DEVICE_ID_PATTERN` with a hex suffix (50/50), the stage count of 5 and the stage order (1,400/1,400).
- **D-02 / D-04 (device tiebreak):** never triggers. `participants.csv`, `device_metadata.csv` and the label SN agree 50/50 (XF-02).
- **D-004 A-06 consequence:** verified. Minute data starts at 2026-01-08 00:00, so the first night (onset 2026-01-07) has no minute data before midnight.
- **SL-02 (`sleep_end` date ≠ `date`):** with the reported `sleep_end` it never triggers (1,400/1,400 match). Under SL-08 the date stays the same, because the last stage ends the same morning.
- **Checks SLP-12/13/15, SUR-03, SUR-05, PAR-01/02/07/08, DEV-01 to DEV-08:** 0 violations in this snapshot. They stay as guards.

## 4. Left for the next decision form

#1, #2, #7 (with #8 and the `SLEEP_DURATION_*` values), #10, #11 (confirm), #13 (confirm), #16, #17, and the threshold values in §2.
