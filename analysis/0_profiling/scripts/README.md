# Profiling scripts

Run everything, in numeric order, from the repo root:

```bash
make venv      # once: project-local .venv with requirements.txt (duckdb)
make profile   # runs every NN_*.py below; stops at the first failure
```

`make manifest` re-pins the raw snapshot from S3 (`build_manifest.py`). It is
never called by `make profile`, so profiling runs offline against the pinned
snapshot.

Raw results go to `analysis/0_profiling/output/<script_name>/`. Findings are written up in
`analysis/0_profiling/findings.md`. Outputs are deterministic: two consecutive runs give
byte-identical output folders.

## Support files

| File | Purpose |
|---|---|
| `config.py` | Paths, study constants, and every expectation taken from `docs/data_dictionary.pdf` (schemas, nominal counts, documented formats). These are the claims under test, not cleaning thresholds. |
| `common.py` | Shared helpers: raw CSV loader (every value kept as the exact string, with its file line), column profile, numeric summary, duplicate report, output writers. |
| `timeseries.py` | Shared per-minute checks for steps and heart rate (formats, window, values, duplicates, grid gaps, order, run lengths). `Z` timestamps are evaluated under two readings, stripped and converted, side by side. |
| `build_manifest.py` | Lists `s3://example-wearable-raw-bucket/data/` (read-only) and writes `data/raw_manifest.json` (key, size, ETag, last-modified). |

## Scripts

| Script | Phase | What it checks | Findings |
|---|---|---|---|
| `00_inventory.py` | 1 | Disk versus manifest (keys, sizes, MD5 versus ETag); expected inventory (3 CSV + 50 folders × 3 JSON); missing and unexpected files and folders. Exits non-zero if disk and manifest disagree. | INV-01, INV-02 |
| `01_file_structure.py` | 1 | Encoding, BOM, line endings; CSV field counts and dialect; strict JSON validity, duplicate keys, top-level shape; record counts versus nominal; headers and keys versus documented schema (incl. `stages[]`); DuckDB-inferred types and JSON value types versus documented types; date/timestamp strings versus documented format; `participant_id` versus folder name. | INV-03 – INV-12 |
| `10_participants.py` | 2 | `participants.csv`: per-column empties, padding, distinct counts, type parse failures; identifier patterns, coverage and uniqueness; categorical distributions; numeric percentiles and sentinels; `max_heart_rate` versus `220 − age`; `max_heart_rate` versus the documented heart-rate range; duplicates on exact row, `participant_id`, `device_id`. | PAR-01 – PAR-07 |
| `20_device_metadata.py` | 2 | `device_metadata.csv`: column profile; identifiers; `wear_site`; `calibration_date` versus study start; `firmware_version` blanks; `device_label` template, regex extraction, firmware and serial consistency; duplicates. | DEV-01 – DEV-06 |
| `30_wellness_survey.py` | 2 | `wellness_survey.csv`: column profile; unknown participant IDs; date window; score distributions versus documented ranges; duplicates on (`participant_id`, `date`); 28-day coverage per participant; file order. | WEL-01 – WEL-04 |
| `40_sleep.py` | 2 | `sleep.json`: date window and coverage; onset and end order, length and seconds; `efficiency_pct` and `restlessness`; stage values, count, sequence, continuity, `duration_min` versus timestamps; session versus stage bounds; date versus wake-up; efficiency versus two stage-based candidates; duplicates, order, overlaps. | SLP-01 – SLP-07 |
| `50_steps.py` | 2 | `steps.json`: timeseries.py checks plus tagged (`_unit`) versus untagged value scales. | STP-01 – STP-07 |
| `60_heart_rate.py` | 2 | `heart_rate.json`: timeseries.py checks plus readings versus per-participant `max_heart_rate`; the neighbours of the `Z` blocks; hour-of-day median per participant. | HR-01 – HR-06 |
| `70_referential_integrity.py` | 3 | `participant_id` per source (orphans both ways); `device_id` pairing across `participants.csv`, `device_metadata.csv` and `device_label`. | XF-01, XF-02 |
| `71_coverage.py` | 3 | Participant × day matrix per source (survey, sleep, steps and heart-rate minutes, duplicates; both `Z` readings); completeness per source. | XF-03 |
| `72_coherence.py` | 3 | Shared steps/HR grid; HR by steps bucket and steps–HR correlation; HR and zero steps by sleep stage; survey dates and scores versus sleep nights. | XF-04 – XF-07 |
| `73_time_alignment.py` | 3 | Steps–HR lag scan; `Z` blocks under both readings; sleep stage shift scan; displaced first-day block test. | XF-08 – XF-11 |
| `74_concentration.py` | 3 | Issue counts per participant recomputed from raw; distribution by firmware, wear site, calibration month, gender, chronotype and date. | XF-12 |
