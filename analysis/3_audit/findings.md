# Audit findings

- **Audited:** commit `8e53ab1` ("24. Include sql/ in the image; README: AI usage section reviewed"),
  read end to end against the brief and the data dictionary, as a project seen for the first time.
- **Date:** 2026-10-06.
- **Data:** the pinned snapshot (`make fetch-data`: 154 objects, byte-identical to
  `data/raw_manifest.json`).
- **Reproduce:** `bash analysis/3_audit/scripts/scenarios.sh` (operational scenarios on copies of the
  e2e fixture, AUD-01 to AUD-03) and `make run && make audit` (measurements on the study data,
  AUD-04 to AUD-06 and AUD-09). Each finding below gives the value at `8e53ab1` and after the fix.
- **Status:** every finding was decided (`Decision_Record_Audit.md`, DECISIONS.md D-026) and fixed,
  except where the decision was to keep and document.

Conventions as in `analysis/0_profiling/findings.md`. "Finding X" = profiling finding; "check X" =
`Checks.md` ID; AUD-xx = audit finding, AU-xx = its decision in D-026.

---

## Part 1 — What was verified and holds

| # | Claim | How it was verified | Result |
|---|---|---|---|
| 1 | Lint and tests pass | `make lint`, `make test`; CI on `main` | Clean; 136 passed; CI green |
| 2 | The README's DQ numbers are reproducible | `make fetch-data` + `make run` on the study data (53 s) | Identical: 91/91 checks, 24 with violations, 135,442 values changed, 382 quarantined, 11,580 duplicates removed |
| 3 | The README's query output is reproducible | `make query` | Identical to the README table |
| 4 | The container runs the same pipeline | `make docker-build`, `docker run … run --full-refresh` on the same lake, `make docker-test` | Ingest skipped 154 unchanged files; DQ report identical to the host run; 136 tests pass in the image |
| 5 | Re-running does not duplicate or corrupt | Content checksums of `silver_minute`, `gold_daily_participant`, `gold_chronotype_comparison` across the host and container runs | Identical row counts and checksums |
| 6 | "The data shows no chronotype difference" is a property of the data, not a pipeline bug | Raw JSON read without the pipeline (`measure.py`, AUD-09 sections) | Mean sleep onset 53.3 vs 53.6 min before midnight (A vs B); hourly step profiles overlap at every hour |

---

## Part 2 — Operations

### [AUD-01] Two runs at the same time lose one run's publication
- **Scope:** run / publish
- **Observation:** `Catalog` reads the manifest when silver starts (`lake/catalog.py`) and `publish`
  writes that view plus the run's partitions. Two daily runs started together (`--run-date
  2026-01-15` and `--run-date 2026-01-30`) both exited 0, but the final manifest held only the
  second run's partitions: 2026-01-12 .. 2026-01-15 still pointed at the previous full refresh. Both
  runs would also write the same weekly snapshot path. Nothing prevented two writers.
- **Magnitude:** every partition of the first run to publish; D-007 A-27 schedules a daily and a
  weekly trigger, so overlaps are expected in operation.
- **Example:** `scenarios.sh` AUD-01. At `8e53ab1`: exit codes 0 / 0, the full refresh owns 24
  partitions, the 01-30 run 4, the 01-15 run none. After AU-01: the run that does not get the lock
  exits 1 at once and writes nothing; the other publishes its 4 partitions.
- **Expected:** D-006 A-20 (atomic publish); the brief: re-running "must not duplicate or corrupt".
- **Decision needed:** yes → AU-01.

### [AUD-02] Weekly snapshot versions are decided by listing the disk, not by the manifest
- **Scope:** gold (`gold_weekly_participant`)
- **Observation:** `_write_weekly` compared a frozen week with the highest `snapshot_version=*` folder
  on disk. A version written by a run that did not publish (`--until gold`, or a run that failed
  after gold) counted as the latest. Scenario: full refresh (v1); change a week-1 survey and run
  `--until gold` (writes v2, publishes nothing); restore the source and run again → v3 published,
  identical in content to v1, with an unpublished v2 kept forever.
- **Magnitude:** one spurious version per unpublished change; biostatistics sees a version bump with
  no content change. Contradicts D-006 A-20 ("readers go through the manifest, never by listing
  directories").
- **Example:** `scenarios.sh` AUD-02. At `8e53ab1`: manifest → `snapshot_version=3`, MD5 of v3 = v1.
  After AU-02: manifest → `snapshot_version=1`.
- **Decision needed:** no new design question (fix of A-08a as written) → AU-02, recorded as an
  implementation detail.

### [AUD-03] One stuck sensor stops publication for every participant
- **Scope:** check XS-05 (D-002 rule 2)
- **Observation:** XS-05 escalates to ERROR when a file's quarantine rate exceeds 5 %, to catch format
  changes. It counted every quarantine reason, including HR-11 (stuck sensor), which the dictionary
  names as a known failure ("a stuck sensor repeats its last reading for hours"). In the study data a
  file has ~40,320 minutes, so a sensor stuck for ≈ 34 h (2,016 minutes) in one participant fails the
  run: nothing is published for anyone, and clinical loses daily freshness.
- **Magnitude:** at `8e53ab1` the worst file was at 0.99 % (survey, P999), so the study data does not
  trigger it; the risk is operational.
- **Example:** `scenarios.sh` AUD-03 (e2e files are short, so 300 stuck minutes = 6.8 % of P002's
  file). At `8e53ab1`: XS-05 ERROR, exit 1, manifest unchanged. After AU-03: exit 0, published, the
  300 minutes quarantined by HR-11.
- **Decision needed:** yes → AU-03.

### [AUD-10] Rollback accepts a manifest whose partitions were deleted
- **Scope:** `pipeline.cli rollback`
- **Observation:** `rollback` copied any history manifest over `_manifest.json` without checking that
  its partitions still exist; after `RUN_RETENTION_DAYS` it would publish views over deleted files.
  An unknown run ID ended in a traceback.
- **Decision needed:** no → AU-10 (implementation detail).

---

## Part 3 — Data quality and metrics

### [AUD-04] Row flags are dominated by benign step bursts (check STP-09)
- **Scope:** check STP-09, `flagged_value_count`, `dq_flags`
- **Observation:** STP-09 flagged every minute above 30 steps, although the dictionary says "burst
  windows may reach higher values". 20,579 minutes were flagged; in `gold_daily_participant` 952 of
  1,400 participant-days had `flagged_value_count > 0`, 854 of them only because of STP-09. A
  clinician filtering `flagged_value_count = 0` would drop 68 % of the days.
- **Magnitude:** at `8e53ab1`: 952 flagged days (854 STP-09 only). After AU-04: 98 flagged days (0
  STP-09 only); STP-09 still reports its 20,579 minutes.
- **Script:** `measure.py` AUD-04.
- **Decision needed:** yes → AU-04.

### [AUD-05] The PF-04 exclusion of `resting_hr` (the 3 `steps_per_hour` participants)
- **Scope:** gold cohort comparison (D-010 PF-04)
- **Observation:** finding HR-06 puts the +55 bpm elevation of P005, P033 and P038 at 07:00–21:59,
  while `resting_hr` is measured in the sleep window. Measured: 4.9 % of their in-session minutes
  (1,709 of 34,912) fall at 07:00–21:59; their in-session heart rate is 70.0 bpm on all minutes and
  67.6 bpm before 07:00 (others: 65.9 vs 65.8). So the exclusion does avoid a ≈ 2.4 bpm daytime
  leak, at the cost of 3 participants in cohort A (n 28 → 25). Daily `mean_hr` of the 3 (99.6 vs
  68.0) is published with the XS-06 flag only.
- **Script:** `measure.py` AUD-05.
- **Decision needed:** yes → AU-05 (kept; evidence documented).

### [AUD-06] `resting_hr` is gated by the calendar day's coverage, not the sleep window's
- **Scope:** gold (`resting_hr`, M-03, SC-05)
- **Observation:** `resting_hr` entered the weekly mart and the comparison when the wake-up day's
  heart-rate coverage was ≥ 80 %, but it is computed over the sleep window, most of which belongs to
  the evening before. Example: P003, 2026-01-09: 87.5 % day coverage, 69.2 % of the sleep window
  (a stuck-sensor run at night) → used. The first night is also partial: onsets on 2026-01-07 fall
  before the study's first minute.
- **Magnitude:** with the window measured (AU-06): 12 nights below 80 % that the day rule kept (11 of
  them first nights; 10 of non-`steps_per_hour` participants), and 3 nights the day rule dropped (a
  75 % day: a 6-hour daytime gap) whose window is 100 % covered. Cohort `resting_hr` moves by
  < 0.001 bpm on this data; the rule matters for nights with sensor loss.
- **Script:** `measure.py` AUD-06.
- **Decision needed:** yes → AU-06.

---

## Part 4 — Modeling and consumers

### [AUD-07] Weekly and cohort marts could diverge from the daily mart
- **Scope:** gold (D-021)
- **Observation:** a daily run rewrites `gold_daily_participant` for D and the 3 days before, but
  computed `gold_weekly_participant` and `gold_chronotype_comparison` from the run's work database,
  i.e. from all of bronze. A late change to a day outside the window reached the weekly mart (a new
  frozen version) while the daily row of that day stayed as published: biostatistics and clinical
  disagreed until a backfill. "Single source of truth" held only within a full refresh.
- **Example:** `tests/unit/test_gold.py::test_weekly_mart_aggregates_the_published_daily_mart`
  (a survey change on 2026-01-08, then `--run-date 2026-02-04`).
- **Decision needed:** yes → AU-07.

### [AUD-08] Clinical cannot segment by participant attributes
- **Scope:** gold model vs the access design (README "Security", D-008 A-32, D-011 SC-07)
- **Observation:** the access design lets clinical read only `gold_daily_participant`; SC-07 removed
  chronotype, age and gender from that table and asks consumers to join `silver_participants`,
  which clinical cannot read.
- **Decision needed:** yes → AU-08.

### [AUD-09] The deliverable query hides the analysis; activity timing is not compared
- **Scope:** `sql/gold/chronotype_comparison.sql`, metrics (D-005 A-13)
- **Observation:** the deliverable query was a `SELECT` over the precomputed
  `gold_chronotype_comparison`; the method (per participant, then per cohort, with exclusions) lived
  in SQL generated by Python. The brief asks to compare cohorts on "sleep and activity": sleep timing
  is compared (`sleep_midpoint_min`), activity only by volume (steps, active minutes), not by timing,
  where a chronotype difference would show.
- **Magnitude:** the raw data has no timing difference either (Part 1, row 6), so no conclusion
  changes; after AU-09, `activity_midpoint_min` is 840.45 (A) vs 840.15 (B) minutes, i.e. 14:00.
- **Decision needed:** yes → AU-09.

### [AUD-11] Deploying a gold schema change (raised while fixing AUD-06 / AUD-09)
- **Scope:** `gold_daily_participant` partitions published by earlier runs
- **Observation:** AU-06 and AU-09 add columns to the daily mart. With AU-07 the weekly mart reads the
  published daily partitions, so a daily run after the deployment would mix partitions of two
  schemas.
- **Decision needed:** yes → AU-11.

---

## Part 5 — Delivery and documentation

### [AUD-12] The cloud mapping reads as drop-in, but lake I/O is local only
- **Observation:** every lake read and write uses the local filesystem (`pathlib`, `os.replace`,
  `rglob`, `unlink`); only the source can be read from S3. Running "the same image on Fargate" needs
  either a mounted filesystem (EFS) or a storage layer for S3 (writes, conditional PUT for the
  manifest and the lock, listing for retention). Glue partition updates are not atomic with the
  manifest, so Athena readers could see a mix of two runs; Iceberg (the documented evolution path)
  solves exactly that.
- **Decision needed:** no → README section "Running on AWS: what changes".

### [AUD-14] Documentation drift and small gaps
- `config.py` docstring: "Still to come … T-01 to T-14" (all present); `dq/stage.py`: "Parts 3c-3f
  add theirs".
- `DECISIONS.md` D-006 A-15 and D-012 still say DuckDB `httpfs` reads S3 (superseded by D-024 DL-01);
  D-009 R-04 still describes "not implemented yet" placeholders.
- `sql/bronze/` and `sql/silver/` held only `.gitkeep` (stage SQL lives next to the Python).
- The rule-fixture harness checked `dq_flags` as a subset, so `"dq_flags": []` asserted nothing
  (SLP-19's "no per-row flag" was not actually tested).
- No way to run the deliverable query with Docker only (`make query` needs uv).
- `CLAUDE.md`: template bracket `[English]`.
- README: "48 WARNING checks (17 of them report-only)"; the catalog has 12 report-only checks at
  `8e53ab1` (13 after AU-04).
- The remote branch `profiling-and-repo-layout` points at the same commit as `main` (not changed:
  deleting a remote branch is the author's call).

---

## Part 6 — Summary

| # | Finding | Severity | Decision |
|---|---|---|---|
| AUD-01 | Concurrent runs lose a publication | High (operation) | AU-01 lock + publish check |
| AUD-02 | Snapshot versions from the disk listing | Medium | AU-02 compare with the published version |
| AUD-03 | One stuck sensor blocks every participant | Medium | AU-03 HR-11 out of the XS-05 rate |
| AUD-04 | STP-09 flags dominate `flagged_value_count` | Medium | AU-04 STP-09 report only |
| AUD-05 | PF-04 exclusion of `resting_hr` | Judgment | AU-05 kept, evidence documented |
| AUD-06 | `resting_hr` gated by day coverage | Low | AU-06 `resting_hr_coverage_pct` |
| AUD-07 | Weekly / cohort vs daily divergence | Medium | AU-07 derive from the published daily mart |
| AUD-08 | Clinical cannot segment | Low | AU-08 `gold_participant` |
| AUD-09 | Opaque query; no activity timing | Low | AU-09 SQL from the daily mart + `activity_midpoint_min` |
| AUD-10 | Unvalidated rollback | Low | AU-10 refuse missing manifests / partitions |
| AUD-11 | Schema change deployment | — | AU-11 fail, ask for a full refresh |
| AUD-12 | Cloud path is design only | Documentation | README |
| AUD-14 | Drift and small gaps | Documentation | Fixed (remote branch left to the author) |
