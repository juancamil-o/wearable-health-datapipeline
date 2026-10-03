# Profiling findings

- **Manifest:** `data/raw_manifest.json`, SHA-256
  `ac2bb1b7cd4431248da3bcaa00e922980f5a24ce6b788ffa6487df644b914c44`
  (155 objects under `s3://example-wearable-raw-bucket/data/`,
  listed 2026-10-02T03:18:08Z)
- **Run date:** 2026-10-01 (local), 2026-10-02 (UTC)
- **Reproduce:** `make venv` (once), then `make profile` from the repo root.
  Raw results land in `analysis/0_profiling/output/<script_name>/`.
- **Status:** Phases 1, 2 and 3 complete (Checkpoint 3). Profiling done; 17 open decisions in Part 4.

Conventions: record locations are 0-based positions in the file's top-level JSON
array (`record 24480`); CSV locations are 1-based file lines, header = line 1.
Percentages are of the records of that source unless stated otherwise.
Dictionary paths `data/...` correspond to `data/raw/...` on disk (the snapshot root).

---

## Part 1 — File level

### [INV-01] Local snapshot is a byte-exact copy of the pinned S3 manifest
- **Scope:** file
- **Observation:** Every one of the 154 files in the manifest exists on disk with the same size and an MD5 equal to its S3 ETag (all ETags are single-part). No file on disk is missing from the manifest. The 155th manifest object is the `data/` folder marker (0 bytes). All 50 participant folders `P001`–`P050` exist, each with exactly `sleep.json`, `steps.json`, `heart_rate.json`; no expected file is missing and no unexpected folder exists.
- **Magnitude:** 154/154 files match (100 %); 0 missing, 0 extra, 0 size or MD5 mismatches; 50/50 participant folders; 405,013,210 bytes.
- **Example:** `data/raw/wearable_events/P001/steps.json`: 3,800,387 bytes, MD5 = ETag. Full table: `output/00_inventory/inventory.csv`.
- **Expected:** 3 CSV files and 50 participant folders with 3 JSON files each (PROFILING_PLAN.md; dictionary file list).
- **Script:** `analysis/0_profiling/scripts/00_inventory.py`
- **Decision needed:** no

### [INV-02] Undocumented file `data_dictionary.md` inside the raw snapshot
- **Scope:** file
- **Observation:** The snapshot contains `data/raw/data_dictionary.md`, which is not one of the 153 expected data files. It is also in S3 (`data/data_dictionary.md`) and matches it byte for byte. Its S3 last-modified date is 2026-08-31T08:53:04Z; all 153 data files are dated 2026-07-22. Per instructions, its contents were **not** read during profiling. Whether it agrees with `docs/data_dictionary.pdf` is unknown.
- **Magnitude:** 1 file, 6,580 bytes; 0 participants (not participant-specific).
- **Example:** `data/raw/data_dictionary.md`, ETag `b96f6e731ef21ddb2e28f45cd3b192e9`.
- **Expected:** not part of the expected inventory; no documented expectation.
- **Script:** `analysis/0_profiling/scripts/00_inventory.py`
- **Possible explanation:** *Hypothesis:* a newer, Markdown copy of the data dictionary that was uploaded after the data.
- **Decision needed:** yes. What is the role of `data/raw/data_dictionary.md`? Options observed: (a) ignore it; the PDF is the only reference; (b) read it and record where it differs from the PDF; (c) treat it as the authoritative dictionary (it is newer than the PDF and lives with the data).

### [INV-03] All 153 data files are UTF-8, LF-terminated and parse cleanly
- **Scope:** file
- **Observation:**
  - **Encoding:** all files are valid UTF-8 with no BOM (UTF-8 or UTF-16), no NUL bytes, no CR or CRLF line endings.
  - **Non-ASCII:** found only in `device_metadata.csv`: 100 × U+00B7 `·`, two in every one of its 50 data lines, inside `device_label`. This matches the dictionary's example `Fitbit Charge 5 · fw2.2.1 · SN:…`.
  - **CSV:** comma delimiter, no quoting, header present, no blank lines, and every data line has as many fields as the header. The stdlib parser and DuckDB agree on row counts.
  - **JSON:** all 150 files are valid strict JSON (no `NaN`/`Infinity`), each a top-level array of objects only, with no duplicate keys in any object.
  - **Trailing newline:** the 3 CSVs end with a newline; the 150 JSON files do not.
- **Magnitude:** 153/153 files (100 %) decodable and parseable; 0 malformed lines or records; 50/50 participants.
- **Example:** `data/raw/health_summaries/device_metadata.csv` line 2 contains `·` (U+00B7); `data/raw/wearable_events/P001/sleep.json` is a 28-element array, 29,800 bytes, no trailing newline.
- **Expected:** valid CSV/JSON; the dictionary does not specify encoding or line endings.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`bytes.csv`, `csv_structure.csv`, `json_strict_parse.csv`)
- **Decision needed:** no

### [INV-04] CSV headers and parsed column types match the dictionary
- **Scope:** file
- **Observation:**
  - **Headers:** in all three CSVs the header has exactly the documented columns, in the documented order, with no case or whitespace variants, missing columns or extra columns.
  - **Types:** with whole-file type detection (`sample_size=-1`), DuckDB parses every column as its documented type: integer columns as `BIGINT`, `calibration_date` and `date` as `DATE`, strings as `VARCHAR`.
  - **Date strings:** all 50 `calibration_date` and 1,414 `date` values match `YYYY-MM-DD` and are valid calendar dates.
- **Magnitude:** 3/3 files, 19/19 columns conform; 0 non-conforming date strings.
- **Example:** `data/raw/participants/participants.csv` header `participant_id,device_id,age,height_cm,gender,chronotype,max_heart_rate`.
- **Expected:** dictionary column tables for `participants.csv`, `device_metadata.csv`, `wellness_survey.csv`.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`csv_structure.csv`, `csv_types.csv`, `format_checks.csv`)
- **Decision needed:** no. Note: types conforming at file level does not rule out out-of-range or sentinel values; those are Phase 2 column checks.

### [INV-05] Steps and heart-rate record counts differ from the nominal 40,320 for 8 participants
- **Scope:** file
- **Observation:** In both `steps.json` and `heart_rate.json`, 42 participants have exactly 40,320 records. Five have 40,326 (+6): P005, P010, P034, P040, P050. Three have 39,960 (−360): P020, P028, P041. The affected participants, and the size of each deviation, are identical in the two sources. Every `sleep.json` has exactly 28 records.
- **Magnitude:** per source, 8/50 files (16 %), 8 participants. Records: +30 (5 × 6) and −1,080 (3 × 360) against a nominal 2,016,000, giving 2,014,950 (−0.052 %). In total, 16 of the 100 time-series files.
- **Example:** `data/raw/wearable_events/P020/steps.json` and `.../P020/heart_rate.json`: 39,960 records each. `.../P005/steps.json` and `.../P005/heart_rate.json`: 40,326 records each.
- **Expected:** "28 days × 1 440 minutes = 40 320 records per file (nominal)" for steps and heart rate; "28 entries per file" for sleep.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`record_counts.csv`)
- **Possible explanation:** *Hypothesis:* the +6 files contain 6 duplicated minutes, and the −360 files are missing a contiguous 6-hour block (360 = 6 × 60). Not verified at file level.
- **Decision needed:** no, not at file level. Phase 2 (STP, HR) will locate the extra and missing minutes (duplicate keys, grid gaps) and raise the handling decision there.

### [INV-06] `wellness_survey.csv` has 1,414 rows; the dictionary states no count
- **Scope:** file
- **Observation:** 1,414 data rows. The dictionary gives no nominal count for this file.
- **Magnitude:** 1,414 rows; 14 more than 50 participants × 28 days = 1,400.
- **Example:** `data/raw/health_summaries/wellness_survey.csv`, 1,415 lines including the header.
- **Expected:** no documented expectation ("Daily self-reported wellness scores collected each morning"; no count given).
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`record_counts.csv`)
- **Possible explanation:** *Hypothesis:* if one survey per participant per study day is intended (1,400), the 14 extra rows could be duplicates or out-of-window dates. Phase 2 (WEL) will check key duplicates and the date window.
- **Decision needed:** no, not at file level.

### [INV-07] Undocumented key `_unit = "steps_per_hour"` in the steps files of 3 participants
- **Scope:** file
- **Observation:** Each record should have the keys `timestamp`, `steps`, `participant_id`. In 3 participants' `steps.json`, records also carry `_unit`, always with the value `"steps_per_hour"`. In P033 and P038 every record has it. In P005, 40,323 of 40,326 records have it; the 3 without are at records 3715, 9163 and 22363. No other undocumented key exists in any JSON file, at record level or in `stages[]`. Because of the extra column, DuckDB infers a different schema for these 3 files than for the other 47.
- **Magnitude:** 120,963 records (6.00 % of 2,014,950 steps records); 3/50 participants (P005, P033, P038).
- **Example:** `data/raw/wearable_events/P005/steps.json` record 0: `_unit = "steps_per_hour"`; `.../P005/steps.json` record 3715 has no `_unit`.
- **Expected:** `steps` is the "Step count recorded during this minute"; schema `timestamp`, `steps`, `participant_id`; `_unit` is not documented.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`json_unexpected_keys.csv`, `examples.json`)
- **Possible explanation:** *Hypothesis:* these 3 devices report `steps` as an hourly rate instead of a per-minute count. Phase 2 (STP) will compare these files' value distribution with the other 47.
- **Decision needed:** yes. How should `steps` values in records tagged `_unit = "steps_per_hour"` be interpreted? Options observed: (a) ignore the tag and treat the values as per-minute counts, as documented; (b) treat them as hourly rates and convert to per-minute; (c) exclude or flag the affected records or files. A second question: how to treat the 3 untagged records in P005.

### [INV-08] Heart-rate timestamps with a `Z` suffix: one full day in each of 2 participants
- **Scope:** file
- **Observation:** All 2,014,950 `steps.timestamp` values match the documented `YYYY-MM-DDTHH:MM:SS` (no ms, no offset). In `heart_rate.json`, 2,880 values carry a `Z` suffix instead. Each affected file has one contiguous block of exactly 1,440 records:
  - **P018:** records 24480–25919, `2026-01-25T05:00:00Z` … `2026-01-26T04:59:00Z`
  - **P044:** records 12960–14399, `2026-01-17T05:00:00Z` … `2026-01-18T04:59:00Z`

  All 2,880 are exactly the documented format plus `Z`. Each block is contiguous: its record span equals its count. Both files still have exactly 40,320 records. Because of this block, DuckDB infers `timestamp` as `VARCHAR` for these 2 files and as `TIMESTAMP` for the other 48. A plain DuckDB `CAST(... AS TIMESTAMP)` accepts the `Z` values but silently drops the offset. This was observed while developing the script and is not recorded in its output. No timestamp in any file has fractional seconds, any other offset form, or an invalid calendar value.
- **Magnitude:** 2,880 records (0.143 % of 2,014,950 heart-rate records); 2/50 participants (P018, P044); 1 day per participant.
- **Example:** `data/raw/wearable_events/P018/heart_rate.json` record 24480: `"2026-01-25T05:00:00Z"`.
- **Expected:** "Almost all timestamps in this file are naive local ISO 8601 … a device can occasionally emit timestamps as explicit UTC (`Z`-suffixed)"; local timezone UTC-05:00.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`format_checks.csv`, `format_mismatch_by_file.csv`, `json_inferred_types.csv`)
- **Possible explanation:** *Hypothesis:* each block is one local calendar day (00:00–23:59 at UTC-05:00) written in UTC. In both files the block starts at a multiple of 1,440 (24480 = 17 × 1440, 12960 = 9 × 1440) and at 05:00Z, which is 00:00 local. Phase 2 (HR) and Phase 3 (time alignment) will check this against neighbouring records and `steps.json`.
- **Decision needed:** yes. How should `Z`-suffixed heart-rate timestamps be normalised relative to the naive local timestamps? Options observed: (a) treat them as UTC and convert to local UTC-05:00 (shift −5 h, drop `Z`); (b) drop the `Z` and treat them as naive local; (c) exclude or flag the affected records.

### [INV-09] Negative integer values in steps and heart rate (2 participants)
- **Scope:** file (type level; value-level checks are Phase 2)
- **Observation:** `steps` and `heart_rate_bpm` are non-negative JSON integers everywhere except 4 records: 2 steps records with `-1` and 2 heart-rate records with `-10`, all in P029 and P037. These values are still integers, so they match the documented type. Because of them, DuckDB infers `HUGEINT` instead of `BIGINT` for the 4 files concerned.
- **Magnitude:** steps: 2 records (0.0001 %), 2 participants; heart rate: 2 records (0.0001 %), 2 participants. Same participants in both sources (P029, P037).
- **Example:** `data/raw/wearable_events/P029/steps.json` record 38910: `steps = -1`; `.../P037/steps.json` record 11562: `-1`; `.../P029/heart_rate.json` record 12647: `heart_rate_bpm = -10`; `.../P037/heart_rate.json` record 14182: `-10`.
- **Expected:** `steps` integer, expected rate 0–30 steps/min (bursts higher); `heart_rate_bpm` integer, expected range 40–200 bpm.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`json_key_types.csv`, `json_inferred_types.csv`, `examples.json`)
- **Possible explanation:** *Hypothesis:* sentinel values (`-1`, `-10`). Phase 2 (STP, HR) will run the range and sentinel checks.
- **Decision needed:** no, not at file level. Raised in Phase 2 with the full out-of-range picture.

### [INV-10] Sleep timestamps all match the documented format, but DuckDB auto-detection reads them as VARCHAR
- **Scope:** file
- **Observation:** Every sleep date and timestamp matches its documented format and is a valid calendar value:
  - `date` (1,400 values) matches `YYYY-MM-DD`.
  - `sleep_onset` and `sleep_end` (1,400 each) and `stages[].start_time` and `stages[].end_time` (7,000 each) match `YYYY-MM-DDTHH:MM:SS.000`.

  Even so, DuckDB's JSON auto-detection (`sample_size=-1`) infers the timestamp fields as `VARCHAR` in all 50 files, while it infers `date` as `DATE` and `steps.timestamp` as `TIMESTAMP`. This is a property of the tool, not of the data.
- **Magnitude:** 0 non-conforming values out of 16,800 sleep timestamp strings; 50/50 files show the `VARCHAR` inference.
- **Example:** `data/raw/wearable_events/P001/sleep.json`: DuckDB infers `sleep_onset VARCHAR` and `stages STRUCT(stage VARCHAR, start_time VARCHAR, end_time VARCHAR, duration_min BIGINT)[]`.
- **Expected:** sleep timestamps "ISO 8601 + .000".
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`format_checks.csv`, `json_inferred_types.csv`)
- **Possible explanation:** *Hypothesis:* DuckDB's timestamp auto-detection does not try the `T…\.000` pattern. Reading these fields as timestamps will need an explicit format.
- **Decision needed:** no

### [INV-11] `participant_id` inside every JSON record matches its folder
- **Scope:** file
- **Observation:** In every record of all 150 JSON files, `participant_id` is a string equal to the folder name. No record has it missing, null, of another type, with a case or whitespace variant, or set to another participant.
- **Magnitude:** 4,031,300 records checked (1,400 sleep + 2,014,950 steps + 2,014,950 heart rate); 0 mismatches; 50/50 participants.
- **Example:** `data/raw/wearable_events/P001/steps.json` record 0: `participant_id = "P001"`.
- **Expected:** `participant_id` "Matches participants.csv"; one file per participant in `wearable_events/{participant_id}/`.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`participant_id_match.csv`)
- **Decision needed:** no

### [INV-12] Every documented JSON key is present in every record with the documented JSON type
- **Scope:** file
- **Observation:**
  - **Keys:** every documented key is present in every record of its source, never `null`, and of the documented JSON type. The only exceptions are the signed integers in INV-09; the one undocumented key is `_unit` (INV-07).
  - **JSON types:** sleep `efficiency_pct` and `restlessness` are JSON floats in all 1,400 sessions. `stages` is an array in all 1,400 sessions. All stage elements have `stage`, `start_time`, `end_time` and `duration_min`, the last always a non-negative integer.
  - **Stage counts:** there are 7,000 stage elements across 1,400 sessions, a mean of 5.0. The per-session distribution and stage order are Phase 2 (SLP) checks.
- **Magnitude:** 0 missing or null documented keys across 4,031,300 records and 7,000 stage elements; 50/50 participants.
- **Example:** `data/raw/wearable_events/P001/sleep.json` record 0 has `participant_id`, `date`, `sleep_onset`, `sleep_end`, `efficiency_pct`, `restlessness`, `stages` (5 elements).
- **Expected:** dictionary field tables for `sleep.json`, `steps.json`, `heart_rate.json`.
- **Script:** `analysis/0_profiling/scripts/01_file_structure.py` (`json_key_types.csv`, `json_unexpected_keys.csv`)
- **Decision needed:** no

---

## Part 2 — Column and row level

### 2.1 `participants.csv`

Key assumed: `participant_id` (one row per participant). Every value was profiled as
the raw string; nothing was trimmed or cast before checking.

### [PAR-01] `participant_id` is complete, unique and well-formed
- **Scope:** column
- **Observation:** All 50 values match `^P\d{3}$` and are distinct, and together they are exactly the set P001–P050. There are no empty values, no whitespace padding and no case variants. Rows appear in ascending `participant_id` order.
- **Magnitude:** 50/50 rows conform (100 %); 0 missing or extra IDs; 50 participants.
- **Example:** `data/raw/participants/participants.csv` line 2 = `P001`, line 51 = `P050`.
- **Expected:** "Unique participant identifier (P001 – P050)".
- **Script:** `analysis/0_profiling/scripts/10_participants.py` (`column_profile.csv`, `checks.json` → `participant_id`)
- **Decision needed:** no

### [PAR-02] `device_id` is unique, matches `FBT-NNNN-XXXXXXXX`, and NNNN equals the participant number
- **Scope:** column
- **Observation:** All 50 values match `^FBT-\d{4}-[A-Z0-9]{8}$` (the dictionary's `X` is not defined; this is the literal reading). In all 50, the 8-character suffix is uppercase hexadecimal, and `NNNN` is the zero-padded participant number. This relationship is undocumented. The values are distinct, with no empty values, padding or case variants.
- **Magnitude:** 50/50 rows (100 %) conform; 50/50 have NNNN = participant number; 0 duplicates.
- **Example:** line 2: `P001` → `FBT-0001-9D79801C`; line 3: `P002` → `FBT-0002-D11AD6BD`.
- **Expected:** "Fitbit device serial number (FBT-NNNN-XXXXXXXX)"; the PDF example uses hex (`9D79801C`).
- **Script:** `analysis/0_profiling/scripts/10_participants.py` (`checks.json` → `device_id`, `value_distributions.csv`)
- **Decision needed:** no

### [PAR-03] `gender` and `chronotype` contain only documented values
- **Scope:** column
- **Observation:** `gender` has 2 distinct values: `male` 38 and `female` 12. `chronotype` has 2: `A` 28 and `B` 22. There are no case, spacing or spelling variants and no empty values.
- **Magnitude:** 50/50 rows conform in each column (100 %).
- **Example:** line 2: `gender = male`, `chronotype = B`.
- **Expected:** `gender` "male or female"; `chronotype` "A = morning type, B = evening type".
- **Script:** `analysis/0_profiling/scripts/10_participants.py` (`value_distributions.csv`)
- **Decision needed:** no

### [PAR-04] `age`, `height_cm`, `max_heart_rate`: clean integers, no sentinels
- **Scope:** column
- **Observation:** All values in the three columns are strict integers, with no empty values, padding, negatives or sentinel candidates (-999, -99, -10, -9, -1, 0, 99, 999, 9999).

  | column | min | p1 | p5 | p50 | p95 | p99 | max | mean | distinct |
  |---|---|---|---|---|---|---|---|---|---|
  | age | 25 | 25 | 25 | 29 | 55 | 59 | 59 | 34.22 | 22 |
  | height_cm | 163 | 163 | 169 | 179 | 191 | 195 | 195 | 179.84 | 23 |
  | max_heart_rate | 157 | 157 | 157 | 188 | 203 | 203 | 203 | 186.58 | 28 |
- **Magnitude:** 150/150 values parse (100 %); 0 sentinel candidates.
- **Example:** extremes: `age` 25 (line 8, P007), 59 (line 14, P013); `height_cm` 163 (line 27, P026), 195 (line 49, P048); `max_heart_rate` 157 (line 38, P037), 203 (line 21, P020).
- **Expected:** integers; no ranges documented for `age` or `height_cm`.
- **Script:** `analysis/0_profiling/scripts/10_participants.py` (`numeric_summary.csv`, `checks.json` → `numeric_extremes`)
- **Decision needed:** no

### [PAR-05] `max_heart_rate` implies an "individual offset" from −28 to +37 bpm
- **Scope:** row (derived field versus its inputs)
- **Observation:** The implied offset is `max_heart_rate − (220 − age)`. It ranges from −28 to +37 (mean 0.8, median −1, p5 −24, p95 +26) and is exactly 0 for only 1 participant. The dictionary gives no bound or source for the offset, so any integer satisfies the stated formula; it cannot be verified from the data.
- **Magnitude:** 50/50 rows evaluated. |offset| ≥ 20 in 10 rows (20 %): 5 with offset ≤ −20 and 5 with ≥ +20.
- **Example:** line 30, P029: age 26, `max_heart_rate` 166, offset −28. Line 22, P021: age 55, `max_heart_rate` 202, offset +37.
- **Expected:** "derived as 220 − age + individual offset" (offset not specified).
- **Script:** `analysis/0_profiling/scripts/10_participants.py` (`max_hr_offset.csv`, `checks.json` → `max_hr_offset`)
- **Decision needed:** no

### [PAR-06] 11 participants have `max_heart_rate` above the documented heart-rate range (200 bpm)
- **Scope:** column versus another file's documented range
- **Observation:** `max_heart_rate` is 201–203 for 11 participants. That is above the 40–200 bpm "expected range" the dictionary gives for `heart_rate_bpm` in `heart_rate.json`. None is below 40.
- **Magnitude:** 11/50 rows (22 %), 11 participants: P015 (202), P020 (203), P021 (202), P022 (201), P023 (203), P026 (203), P032 (202), P034 (202), P043 (202), P044 (203), P050 (201).
- **Example:** `data/raw/participants/participants.csv` line 21: `P020`, `max_heart_rate = 203`.
- **Expected:** `heart_rate.json` "Expected range: 40–200 bpm"; no range documented for `max_heart_rate`.
- **Script:** `analysis/0_profiling/scripts/10_participants.py` (`checks.json` → `max_heart_rate_vs_hr_expected_range`)
- **Possible explanation:** *Hypothesis:* the 40–200 range is a generic sensor range, while `max_heart_rate` is a per-person estimate, so the two were not designed to agree.
- **Decision needed:** yes. Which upper bound defines a plausible `heart_rate_bpm` reading? Options observed: (a) the fixed documented range 40–200; (b) the participant's `max_heart_rate` (157–203); (c) both, applied separately. Phase 2 (HR) will count readings affected under each.

### [PAR-07] No duplicate rows, participants or devices
- **Scope:** row
- **Observation:** There are no exact duplicate rows, no duplicate `participant_id`, and no duplicate `device_id`. Every participant has exactly one device in this file.
- **Magnitude:** 0 duplicate groups for each of the 3 keys; 50 rows.
- **Example:** n/a (no duplicates).
- **Expected:** "One row per participant enrolled in the study."
- **Script:** `analysis/0_profiling/scripts/10_participants.py` (`checks.json` → `duplicates`)
- **Decision needed:** no

#### Dictionary contract — `participants.csv`

| # | Claim | Status |
|---|---|---|
| 1 | One row per participant enrolled | **Confirmed**: 50 rows, 50 unique IDs (PAR-01, PAR-07) |
| 2 | Columns `participant_id, device_id, age, height_cm, gender, chronotype, max_heart_rate` with the documented types | **Confirmed** (INV-04, PAR-04) |
| 3 | `participant_id` unique, P001–P050 | **Confirmed** (PAR-01) |
| 4 | `device_id` format `FBT-NNNN-XXXXXXXX` | **Confirmed** under the literal reading (PAR-02) |
| 5 | `age` = age in years at study enrolment | **Not verifiable**: no enrolment date or birth date; values 25–59 are plausible adult ages |
| 6 | `height_cm` in centimetres | **Confirmed** as plausible: 163–195 is consistent with adult heights in cm; units cannot be proven |
| 7 | `gender` ∈ {male, female} | **Confirmed** (PAR-03) |
| 8 | `chronotype` ∈ {A, B} | **Confirmed** (PAR-03) |
| 9 | `chronotype` A = morning type, B = evening type | **Not verifiable** at file level; Phase 3 can compare sleep onset times by chronotype |
| 10 | `max_heart_rate` = 220 − age + individual offset | **Not verifiable**: the offset is unspecified, so any value satisfies it; implied offsets −28 to +37 (PAR-05) |

---

### 2.2 `device_metadata.csv`

Key assumed: `device_id` (one row per device); `participant_id` is checked for uniqueness too.
Whether participants and devices pair the same way in this file and in `participants.csv` is a Phase 3 check.

### [DEV-01] Identifiers are complete, unique and well-formed; one device per participant
- **Scope:** column
- **Observation:**
  - `participant_id` covers P001–P050 exactly once, in ascending order.
  - `device_id` is unique, matches `^FBT-\d{4}-[A-Z0-9]{8}$` in all rows, and its NNNN equals the participant number in all 50.
  - There are no empty values, no whitespace padding and no case variants.
- **Magnitude:** 50/50 rows conform (100 %); 0 duplicates; 50 participants.
- **Example:** `data/raw/health_summaries/device_metadata.csv` line 2: `P001`, `FBT-0001-9D79801C`.
- **Expected:** `participant_id` and `device_id` are foreign keys to `participants.csv`; "One row per device".
- **Script:** `analysis/0_profiling/scripts/20_device_metadata.py` (`column_profile.csv`, `checks.json` → `participant_id`, `device_id`, `duplicates`)
- **Decision needed:** no

### [DEV-02] `firmware_version` is blank for 15 devices; their labels all say `fw2.1.8`
- **Scope:** column / row
- **Observation:** `firmware_version` is the empty string in 15 rows. In every one of those rows, `device_label` contains `fw2.1.8`. The value `2.1.8` never appears in the `firmware_version` column itself, whose non-blank values are only `2.2.0` (23) and `2.2.1` (12). In all 35 rows where the column is filled, it equals the version in the label.
- **Magnitude:** 15/50 rows (30 %), 15 participants.
- **Example:** line 7, `P006`: `firmware_version = ""`, `device_label = "Fitbit Charge 5 · fw2.1.8 · SN:FBT-0006-6D2D9CBD"`.
- **Expected:** "`device_label` … Always carries the true firmware version — including for rows where `firmware_version` is blank — but it has to be regex-parsed out."
- **Script:** `analysis/0_profiling/scripts/20_device_metadata.py` (`label_extraction.csv`, `checks.json` → `device_label`)
- **Possible explanation:** *Hypothesis:* firmware 2.1.8 was not recorded in the structured field.
- **Decision needed:** yes. Where should firmware come from? Options observed: (a) the version parsed from `device_label` for every row; (b) `firmware_version` where filled and the label where blank. In this snapshot (a) and (b) give identical values because the 35 filled rows all agree with the label. (c) Leave the blanks as unknown.

### [DEV-03] `device_label` follows a single template; firmware and serial extract in every row
- **Scope:** column (free text)
- **Observation:** With the serial masked, all 50 labels have the form `Fitbit Charge 5 · fw<x.y.z> · SN:<serial>`: 3 distinct texts, one per firmware version. `fw(\d+\.\d+\.\d+)` and `SN:(\S+)` each match exactly once in every label. The extracted serial equals `device_id` in 50/50 rows. The separator is U+00B7 `·` (INV-03).
- **Magnitude:** 0 extraction failures out of 50 for each pattern; 0 serial mismatches.
- **Example:** line 2: `Fitbit Charge 5 · fw2.2.0 · SN:FBT-0001-9D79801C` gives firmware `2.2.0` and serial `FBT-0001-9D79801C` (= `device_id`).
- **Expected:** "Free-text device description, e.g. `Fitbit Charge 5 · fw2.2.1 · SN:FBT-0001-9D79801C`".
- **Script:** `analysis/0_profiling/scripts/20_device_metadata.py` (`value_distributions.csv`, `label_extraction.csv`)
- **Decision needed:** no

### [DEV-04] `wear_site` contains only documented values
- **Scope:** column
- **Observation:** `wrist_dominant` 30, `wrist_nondominant` 20. No variants and no blanks.
- **Magnitude:** 50/50 rows conform.
- **Example:** line 2: `wrist_nondominant`.
- **Expected:** "`wrist_dominant` or `wrist_nondominant`".
- **Script:** `analysis/0_profiling/scripts/20_device_metadata.py` (`value_distributions.csv`)
- **Decision needed:** no

### [DEV-05] Every device was calibrated 1–35 days before the study start
- **Scope:** column
- **Observation:** All `calibration_date` values are valid ISO dates from 2025-12-04 to 2026-01-07 (median 2025-12-21). None is on or after the study start, 2026-01-08.
- **Magnitude:** 50/50 rows; 0 on or after the start; 29 distinct dates.
- **Example:** line 14, `P013`: `2026-01-07` (latest); earliest `2025-12-04`.
- **Expected:** "Date the device was calibrated before deployment".
- **Script:** `analysis/0_profiling/scripts/20_device_metadata.py` (`checks.json` → `calibration_date`)
- **Decision needed:** no

### [DEV-06] No duplicate rows, participants or devices
- **Scope:** row
- **Observation:** There are 0 exact duplicate rows, 0 duplicate `participant_id` values and 0 duplicate `device_id` values.
- **Magnitude:** 0 duplicate groups for each key; 50 rows.
- **Example:** n/a.
- **Expected:** "One row per device".
- **Script:** `analysis/0_profiling/scripts/20_device_metadata.py` (`checks.json` → `duplicates`)
- **Decision needed:** no

#### Dictionary contract — `device_metadata.csv`

| # | Claim | Status |
|---|---|---|
| 1 | One row per device | **Confirmed**: 50 rows, 50 distinct `device_id` (DEV-01, DEV-06) |
| 2 | `participant_id` is a foreign key to `participants.csv` | **Not verifiable** in this file; Phase 3. All 50 values are in P001–P050 |
| 3 | `device_id` is a foreign key to `participants.csv` and matches the device serial | **Partly confirmed**: it equals the serial in `device_label` 50/50 (DEV-03); the foreign key itself is Phase 3 |
| 4 | `wear_site` ∈ {wrist_dominant, wrist_nondominant} | **Confirmed** (DEV-04) |
| 5 | `calibration_date` is an ISO 8601 date | **Confirmed** (INV-04) |
| 6 | Calibrated before deployment | **Confirmed**, reading "deployment" as the study start: all dates are before 2026-01-08 (DEV-05) |
| 7 | `firmware_version` like `2.2.1` | **Confirmed** for the 35 filled rows; **15 blank** (DEV-02) |
| 8 | `device_label` always carries the true firmware, also where `firmware_version` is blank | **Confirmed** that it is always present and parseable (50/50) and agrees with the column wherever the column is filled (35/35). Whether it is the *true* version is not verifiable |

---

### 2.3 `wellness_survey.csv`

Key assumed: (`participant_id`, `date`), one survey per participant per day.

### [WEL-01] 14 rows belong to an unknown participant `P999`
- **Scope:** column / row
- **Observation:** `participant_id = P999` appears in 14 rows. It is outside P001–P050 and absent from `participants.csv` (the full orphan check across files is Phase 3). The 14 rows form one contiguous block at the end of the file (lines 1402–1415) and have 14 distinct dates between 2026-01-09 and 2026-02-02. Their scores are all within range. They are not a copy of any known participant: no known participant has more than 1 same-date row with identical scores.
- **Magnitude:** 14/1,414 rows (0.99 %); 1 unknown participant ID. This explains INV-06 (1,414 = 50 × 28 + 14).
- **Example:** line 1402: `P999,2026-01-09,1,2,3,3`.
- **Expected:** `participant_id` is a "Foreign key → participants.csv".
- **Script:** `analysis/0_profiling/scripts/30_wellness_survey.py` (`checks.json` → `participant_id.unknown_ids`)
- **Possible explanation:** *Hypothesis:* a test or demo account.
- **Decision needed:** yes. How should rows whose `participant_id` is not in `participants.csv` be handled? Options observed: (a) exclude them; (b) keep them in a quarantine or rejected output with a reason; (c) keep them in the main output and flag them.

### [WEL-02] Every enrolled participant has exactly one survey for each of the 28 study days
- **Scope:** row
- **Observation:**
  - Each of P001–P050 has exactly 28 rows, one per date from 2026-01-08 to 2026-02-04.
  - No date is outside the window, and there are no exact duplicates or duplicates on (`participant_id`, `date`).
  - Rows are sorted by (`participant_id`, `date`) with 0 out-of-order rows; P999 sorts after P050.
- **Magnitude:** 1,400/1,400 expected participant-dates present (100 %); 0 missing; 0 duplicates.
- **Example:** lines 2–29: `P001` from `2026-01-08` to `2026-02-04`.
- **Expected:** "Daily self-reported wellness scores collected each morning".
- **Script:** `analysis/0_profiling/scripts/30_wellness_survey.py` (`coverage_by_participant.csv`, `checks.json` → `coverage`, `duplicates`, `order`)
- **Decision needed:** no

### [WEL-03] All scores are integers within their documented ranges
- **Scope:** column
- **Observation:** All four score columns are strict integers with no blanks, padding or negatives, and none is outside its documented range. The only sentinel-list hit is `readiness_score = 0` (13 rows), which is a documented value ("0 = not ready").

  | column | range | distribution (value: rows) |
  |---|---|---|
  | fatigue_score | 1–5 | 1: 49, 2: 521, 3: 704, 4: 133, 5: 7 |
  | stress_score | 1–5 | 1: 30, 2: 371, 3: 714, 4: 275, 5: 24 |
  | readiness_score | 0–10 | 0: 13, 1: 45, 2: 89, 3: 180, 4: 266, 5: 274, 6: 260, 7: 175, 8: 74, 9: 25, 10: 13 |
  | sleep_quality_score | 1–5 | 1: 0, 2: 686, 3: 520, 4: 162, 5: 46 |
- **Magnitude:** 5,656/5,656 score values in range (100 %).
- **Example:** line 2: `P001,2026-01-08,3,3,8,3`.
- **Expected:** fatigue 1–5, stress 1–5, readiness 0–10, sleep quality 1–5.
- **Script:** `analysis/0_profiling/scripts/30_wellness_survey.py` (`score_distributions.csv`, `numeric_summary.csv`)
- **Decision needed:** no

### [WEL-04] `sleep_quality_score` never takes the value 1
- **Scope:** column
- **Observation:** Of 1,414 rows, none has `sleep_quality_score = 1` ("very poor"). The observed minimum is 2. All other scores use their full documented range, though `fatigue_score = 5` is rare (7 rows, 0.5 %).
- **Magnitude:** 0/1,414 rows with value 1.
- **Example:** n/a (absence). Distribution in WEL-03.
- **Expected:** 1–5 (1 = very poor).
- **Script:** `analysis/0_profiling/scripts/30_wellness_survey.py` (`score_distributions.csv`)
- **Possible explanation:** *Hypothesis:* an artefact of how the synthetic data was generated (a floor at 2).
- **Decision needed:** no

#### Dictionary contract — `wellness_survey.csv`

| # | Claim | Status |
|---|---|---|
| 1 | Columns and types as documented | **Confirmed** (INV-04, WEL-03) |
| 2 | `participant_id` is a foreign key to `participants.csv` | **Violated**: 14 rows with `P999` (WEL-01) |
| 3 | `date` is an ISO 8601 date the survey was submitted | **Confirmed** format; all within the study window |
| 4 | Daily: one survey per participant per day | **Confirmed** for P001–P050: 28/28 days each, no duplicates (WEL-02) |
| 5 | Collected each morning | **Not verifiable**: there is no time component |
| 6 | fatigue 1–5, stress 1–5, readiness 0–10, sleep quality 1–5 | **Confirmed**: 0 out of range; sleep quality 1 unused (WEL-03, WEL-04) |

---

### 2.4 `sleep.json` (50 files)

Key assumed: (`participant_id`, `date`), one session per participant per wake-up date.
Locations are written `P007#13` = `data/raw/wearable_events/P007/sleep.json` record 13.

### [SLP-01] Session and stage structure matches the dictionary in every session
- **Scope:** row (nested arrays)
- **Observation:**
  - **Sessions:** each participant has 28 sessions, one per date from 2026-01-08 to 2026-02-04, in ascending date order. There are no duplicate (`participant_id`, `date`) pairs, no exact duplicates, and no session starts before the previous one ends.
  - **Stages:** every session has exactly 5 stages in the documented order `light > deep > rem > light > awake`, with only documented stage values.
  - **Continuity:** each stage's `start_time` equals the previous stage's `end_time` at all 5,600 internal boundaries (0 gaps, 0 overlaps), and the first stage starts exactly at `sleep_onset` in all 1,400 sessions.
  - **Timing:** every stage spans a whole number of minutes, and `start_time < end_time` everywhere.
- **Magnitude:** 1,400/1,400 sessions and 7,000/7,000 stages conform on these checks; 50 participants.
- **Example:** `P001#0`: date 2026-01-08, onset `2026-01-07T22:54:29.000`, stages light 141, deep 92, rem 115, light 142, awake 71 minutes.
- **Expected:** "28 entries per file (one per study night)"; "Stage order within every session: light → deep → rem → light → awake"; "`end_time` (= next stage's `start_time`)".
- **Script:** `analysis/0_profiling/scripts/40_sleep.py` (`stage_sequences.csv`, `per_participant.csv`, `checks.json` → `stage_timing`, `duplicates`, `order`, `overlap_with_previous_session`, `coverage`)
- **Decision needed:** no

### [SLP-02] The `awake` stage lies entirely after `sleep_end`
- **Scope:** row (session bounds versus stage bounds)
- **Observation:**
  - In 1,397 sessions, `sleep_end` equals the end of the second `light` stage, which is also the start of the `awake` stage. The `awake` stage then runs 19–149 minutes (median 59) beyond `sleep_end`.
  - The last stage never ends at `sleep_end` (0/1,400).
  - As a result, `sleep_end − sleep_onset` equals the sum of the non-awake stages in 1,393 sessions. The 7 others are SLP-03 and SLP-04.
- **Magnitude:** 1,400/1,400 sessions have stages extending past `sleep_end`; 86,126 awake minutes in total (mean 61.5 per session).
- **Example:** `P001#0`: `sleep_end = 2026-01-08T07:04:29`; the awake stage runs 07:04:29 → 08:15:29.
- **Expected:** no documented expectation on how session bounds relate to stage bounds; "`sleep_end` = Timestamp when the participant woke up".
- **Script:** `analysis/0_profiling/scripts/40_sleep.py` (`sessions.csv`, `checks.json` → `bounds`)
- **Possible explanation:** *Hypothesis:* `sleep_end` marks waking, and the `awake` stage records time in bed after waking.
- **Decision needed:** yes. What time window is "the session" for metrics? Options observed: (a) `sleep_onset` → `sleep_end`, which excludes the awake stage; (b) `sleep_onset` → end of the last stage, which includes it. The choice drives any efficiency or time-in-bed metric (see SLP-05).

### [SLP-03] 3 sessions end 12–15.5 hours after the last sleep stage
- **Scope:** row
- **Observation:** In 3 sessions, `sleep_end` lies far beyond the stages, in the evening of the wake-up date. In each, the stages end in the morning and `sleep_end` falls 12.3–15.5 h after the last non-awake stage. Their `sleep_end` seconds also differ from `sleep_onset` seconds, unlike the other 1,397 sessions, so these are the only 3 sessions whose length is not a whole number of minutes. Session lengths are 1,116–1,328 minutes, against a p99 of 598 minutes for all sessions.

  | location | date | onset | sleep_end | last non-awake stage end | gap |
  |---|---|---|---|---|---|
  | P026#15 | 2026-01-23 | 00:52:28 | 19:28:46 | 07:11:28 | 12.29 h |
  | P035#12 | 2026-01-20 | 01-19 23:17:51 | 20:30:03 | 04:59:51 | 15.50 h |
  | P039#6 | 2026-01-14 | 01-13 21:30:39 | 19:38:10 | 04:31:39 | 15.11 h |
- **Magnitude:** 3/1,400 sessions (0.21 %), 3 participants.
- **Example:** `P039#6`: `sleep_end = 2026-01-14T19:38:10.000`; stages end at 05:17:39.
- **Expected:** "`sleep_end` = Timestamp when the participant woke up".
- **Script:** `analysis/0_profiling/scripts/40_sleep.py` (`checks.json` → `bounds.sleep_end_not_at_last_non_awake_end`, `timestamps.longest`)
- **Possible explanation:** *Hypothesis:* a corrupted `sleep_end`, perhaps the device's next sync time.
- **Decision needed:** yes. When `sleep_end` and the stage bounds disagree, which is used? Options observed: (a) `sleep_end` as given; (b) the end of the last non-awake stage; (c) flag or exclude the session.

### [SLP-04] 4 `deep` stages have `duration_min` about double their timestamp span
- **Scope:** row (derived field versus its inputs)
- **Observation:** `duration_min` equals `end_time − start_time` in 6,996 of 7,000 stages. The 4 exceptions are all the `deep` stage (second position). In each, `duration_min` exceeds the timestamp span by 152–194 minutes, roughly twice the span. The timestamps themselves stay contiguous (SLP-01). Any metric built from `duration_min` is inflated by the same amount in these sessions. The 4 largest `deep_sleep_pct` values in the data (69.8–71.8 %) are exactly these 4 sessions; the next largest is 44.3 %.

  | location | duration_min | span from timestamps (min) |
  |---|---|---|
  | P007#13 | 372 | 194 |
  | P010#12 | 307 | 144 |
  | P024#3 | 394 | 200 |
  | P035#9 | 302 | 150 |
- **Magnitude:** 4/7,000 stages (0.06 %); 4/1,400 sessions (0.29 %); 4 participants.
- **Example:** `P007#13` stage 1 (`deep`): 2026-01-21 00:04:21 → 03:18:21 (194 min), `duration_min = 372`.
- **Expected:** "`duration_min` … should equal `end_time − start_time` in whole minutes".
- **Script:** `analysis/0_profiling/scripts/40_sleep.py` (`checks.json` → `stage_timing.duration_mismatch_examples`)
- **Decision needed:** yes. When `duration_min` and the timestamps disagree, which is used for stage minutes? Options observed: (a) `duration_min` as given; (b) recompute from `end_time − start_time`; (c) flag or exclude the session.

### [SLP-05] `efficiency_pct` is integer-valued, 100 in 81 % of sessions, and is not reproduced by the stages
- **Scope:** column / row
- **Observation:**
  - **Values:** every `efficiency_pct` is a whole number (serialised `xx.0`) between 50.0 and 100.0. 1,132 sessions (80.9 %) are exactly 100.0. The other 268 sessions (19.1 %) cover all 50 participants.
  - **Spike at 50:** 50.0 is the 4th most frequent value (16 sessions, 13 participants), while the 29 values strictly between 50 and 80 hold 41 sessions in total.
  - **Comparison with stages:** two ratios built from the stages were compared, as evidence only, without choosing a definition:
    - **(A)** `100 × non-awake minutes / (sleep_end − sleep_onset)` is within 0.1 of `efficiency_pct` in 1,127 sessions. Because of SLP-02, (A) is 100 in almost every session, so it agrees only where `efficiency_pct` is 100.
    - **(B)** `100 × non-awake minutes / all stage minutes` is within 0.1 in only 2 sessions.
  - **Below 100:** for the 268 sessions below 100, neither ratio tracks `efficiency_pct`.
- **Magnitude:** 268/1,400 sessions (19.1 %) not explained by (A); 1,398/1,400 not explained by (B); 16 sessions at exactly 50.0.
- **Example:** `P010#5`: `efficiency_pct = 50.0`, (A) = 100.0, (B) = 84.81; `P001#0`: `efficiency_pct = 100.0`, (A) = 100.0, (B) = 87.34.
- **Expected:** `efficiency_pct` "Session-level sleep efficiency" (float, no formula). The dictionary also asks to "compute … `sleep_efficiency_pct` from the stages array", without a formula.
- **Script:** `analysis/0_profiling/scripts/40_sleep.py` (`sessions.csv` columns `cand_a`, `cand_b`; `checks.json` → `efficiency_pct`, `derived`)
- **Possible explanation:** *Hypothesis:* `efficiency_pct` is a device-reported value computed independently of the stage array, and 50.0 may be a default or sentinel.
- **Decision needed:** yes. How is `sleep_efficiency_pct` defined, and what role does the supplied `efficiency_pct` play? Options observed: (a) compute from the stages with (A); (b) compute with (B); (c) use `efficiency_pct` as given; (d) compute one and keep `efficiency_pct` only for reference. Also: is `efficiency_pct = 50.0` treated as a real value?

### [SLP-06] `date` is the wake-up date, and `restlessness` is within 0–1
- **Scope:** row / column
- **Observation:**
  - **Wake-up date:** the calendar date of `sleep_end` equals `date` in all 1,400 sessions. `sleep_onset` falls on `date − 1` in 1,245 sessions and on `date` itself (after midnight) in 155.
  - **Onset and wake times:** onset hours range from 20:00 to 01:59. Wake hours range from 01:00 to 10:59, except the 3 SLP-03 sessions.
  - **Restlessness:** values range from 0.026 to 0.225 (median 0.087), all inside the documented 0–1.
- **Magnitude:** 1,400/1,400 dates consistent; 0 restlessness values out of range.
- **Example:** `P001#0`: date 2026-01-08, onset 2026-01-07 22:54:29, end 2026-01-08 07:04:29, restlessness 0.077604.
- **Expected:** "Wake-up date (session spans the night before `date`)"; "restlessness index (0–1)".
- **Script:** `analysis/0_profiling/scripts/40_sleep.py` (`checks.json` → `date_vs_timestamps`, `timestamps`, `restlessness`)
- **Decision needed:** no

### [SLP-07] Sleep timestamps carry real seconds; stage boundaries are whole minutes from onset
- **Scope:** column
- **Observation:** `sleep_onset` has non-zero seconds in 1,379 of 1,400 sessions (98.5 %). The `.000` milliseconds are always zero. Every stage boundary sits a whole number of minutes after `sleep_onset`, so all timestamps in a session share the onset's seconds; the exceptions are the 3 SLP-03 `sleep_end` values. Steps and heart rate use whole-minute timestamps, so aligning sleep with them needs a rounding rule (Phase 3).
- **Magnitude:** 1,379/1,400 sessions with non-zero seconds; 3 sessions whose `sleep_end` seconds differ from onset.
- **Example:** `P001#0`: all boundaries end in `:29.000`.
- **Expected:** "ISO 8601 + .000"; no minute-grain expectation documented for sleep.
- **Script:** `analysis/0_profiling/scripts/40_sleep.py` (`checks.json` → `timestamps`)
- **Decision needed:** no (alignment is a Phase 3 question)

#### Dictionary contract — `sleep.json`

| # | Claim | Status |
|---|---|---|
| 1 | One file per participant; 28 entries per file, one per study night | **Confirmed** (INV-05, SLP-01) |
| 2 | `participant_id` matches `participants.csv` | **Confirmed** against the folder (INV-11); cross-file in Phase 3 |
| 3 | `date` = wake-up date; the session spans the night before | **Confirmed** 1,400/1,400 (SLP-06) |
| 4 | `sleep_onset` / `sleep_end` are ISO 8601 + `.000` | **Confirmed** (INV-10) |
| 5 | `sleep_end` = when the participant woke up | **Not verifiable** directly; 3 sessions are implausible (SLP-03) |
| 6 | `efficiency_pct` is a float | **Confirmed** as JSON floats, though always integer-valued (SLP-05) |
| 7 | `restlessness` in 0–1 | **Confirmed** (SLP-06) |
| 8 | `stages[].stage` ∈ {light, deep, rem, awake} | **Confirmed** (SLP-01) |
| 9 | `end_time` = next stage's `start_time` | **Confirmed**: 5,600/5,600 boundaries (SLP-01) |
| 10 | `duration_min` = `end_time − start_time` in whole minutes | **Violated**: 4 stages (SLP-04) |
| 11 | Stage order light → deep → rem → light → awake in every session | **Confirmed**: 1,400/1,400 (SLP-01) |
| 12 | `total_sleep_min`, `deep_sleep_pct`, `sleep_efficiency_pct` computable from `stages` | **Partly**: `total_sleep_min` (168–700 min, median 412) and `deep_sleep_pct` (median 17.6 % of non-awake) are computable; `sleep_efficiency_pct` has no formula (SLP-05) |
| 13 | No pre-computed summary CSV | **Confirmed** (INV-01) |

---

### 2.5 `steps.json` (50 files)

Key assumed: (`participant_id`, `timestamp`), one record per participant per minute.
Steps timestamps contain no `Z`, so the "stripped" and "converted" readings are identical.

### [STP-01] For 4 participants the first day is stamped 2026-01-10: 2026-01-08 is missing and 2026-01-10 appears twice
- **Scope:** row
- **Observation:**
  - **The block:** in P010, P019, P022 and P025, records 0–1439 carry timestamps 2026-01-10T00:00 → 23:59. Records 1440–2879 are 2026-01-09, and records 2880–4319 are 2026-01-10 again; from there the file runs in order.
  - **Effect on the grid:** 2026-01-08 has no records, and each 2026-01-10 minute has two copies exactly 2,880 positions apart.
  - **Copies differ:** in 3,585 of the 5,760 duplicated minutes (62 %) the two copies have different values, so the first block is not a copy of the second.
  - **Heart rate:** the same block structure appears in `heart_rate.json` of the same 4 participants (HR-02).
- **Magnitude:** 5,760 records (0.29 % of 2,014,950); 4 participants; 4 × 1,440 missing minutes on 2026-01-08.
- **Example:** `data/raw/wearable_events/P010/steps.json` record 0 = `2026-01-10T00:00:00` (0 steps) and record 2880 = `2026-01-10T00:00:00` (0 steps). Record 1 = `2026-01-10T00:01:00` (0) versus record 2881 (1).
- **Expected:** a per-minute series from 2026-01-08 00:00 to 2026-02-04 23:59.
- **Script:** `analysis/0_profiling/scripts/50_steps.py` (`grid_gaps.csv`, `checks.json` → `duplicates.key_stripped`, `order`)
- **Possible explanation:** *Hypothesis:* the first day's records (2026-01-08) were stamped with the wrong date, +2 days.
- **Decision needed:** yes. How should the displaced first block be handled? Options observed: (a) re-date records 0–1439 to 2026-01-08; (b) drop records 0–1439 and treat 2026-01-08 as missing; (c) drop both copies of 2026-01-10; (d) keep both and flag.

### [STP-02] 6-hour gap (10:00–15:59) on one day for 3 participants
- **Scope:** row (time series)
- **Observation:** Three participants are each missing one contiguous block of exactly 360 minutes, from 10:00 to 15:59: P020 on 2026-01-27, P028 on 2026-01-15, and P041 on 2026-01-29. These gaps account for the −360 record counts (INV-05). Apart from STP-01 there are no other gaps in the grid. The same gaps appear in `heart_rate.json` (HR-02).
- **Magnitude:** 1,080 missing minutes (0.054 % of the 2,016,000-minute grid); 3 participants; 1 day each.
- **Example:** `data/raw/wearable_events/P020/steps.json` jumps from `2026-01-27T09:59:00` to `2026-01-27T16:00:00`.
- **Expected:** "28 days × 1 440 minutes = 40 320 records per file (nominal)".
- **Script:** `analysis/0_profiling/scripts/50_steps.py` (`grid_gaps.csv`, `checks.json` → `grid`)
- **Decision needed:** yes. How should missing minutes be treated in daily aggregates? Options observed: (a) leave them missing and aggregate what exists; (b) mark the affected day incomplete or exclude it; (c) impute.

### [STP-03] 28 off-minute records with seconds, plus 2 repeated minutes, explain the +6 files
- **Scope:** row / column
- **Observation:**
  - **Where:** P005, P010, P034, P040 and P050 contain records whose timestamp has non-zero seconds: 28 records, 6 per file except P034 with 4.
  - **Placement:** each is inserted right after the on-minute record of the same minute (for example `13:54:00`, then `13:55:22`). They come either as the same `hh:mm:ss` twice in a row, or as two records one minute apart sharing the same seconds.
  - **Values:** in steps, every one repeats the value of the record before it.
  - **P034:** it also has 2 adjacent repeats of an on-minute timestamp (records 36012 and 36015, `2026-02-02T00:07:00` and `00:09:00`).
  - **Effect:** these extra records make up exactly the +6 per file in INV-05, and they produce every timestamp that is lower than or equal to its predecessor, apart from STP-01.
  - **`_unit`:** in P005, the 3 records without `_unit` (INV-07) are the first off-minute record of each of its 3 events.
  - **Heart rate:** `heart_rate.json` has the same off-minute records at the same record indices (HR-02).
- **Magnitude:** 28 off-minute records + 2 on-minute repeats = 30 extra records (0.0015 %); 5 participants.
- **Example:** `data/raw/wearable_events/P005/steps.json` records 3715 and 3716 are both `2026-01-10T13:55:22`, value 240. Record 3717 is `2026-01-10T13:55:00`. The full list is in `output/50_steps/off_minute_records.csv`.
- **Expected:** "All timestamps should fall on whole-minute boundaries (seconds = 00)".
- **Script:** `analysis/0_profiling/scripts/50_steps.py` (`off_minute_records.csv`, `checks.json` → `timestamps`, `duplicates`, `order`)
- **Decision needed:** yes. How should off-minute and repeated records be handled? Options observed: (a) drop records with non-zero seconds; (b) floor them to the minute and resolve the resulting duplicate with a tie-break rule (first, last or mean); (c) keep and flag.

### [STP-04] Records tagged `steps_per_hour` are on a ×60 scale
- **Scope:** column (evidence for INV-07)
- **Observation:** In P005, P033 and P038 (`_unit = "steps_per_hour"`), every non-zero `steps` value is a multiple of 60 (76,045/76,045).

  | measure | tagged files | other 47 files |
  |---|---|---|
  | non-zero value median | 420 | 9 |
  | p95 | 1,080 | 20 |
  | daily total median | 481,860 | 9,266 |

  The tagged daily totals are about 52 times the others. The 3 P005 records without `_unit` (3715, 9163, 22363) are off-minute records (STP-03) and hold 240, 180 and 120, also multiples of 60.
- **Magnitude:** 120,966 records in 3 files (6.0 %); 3 participants.
- **Example:** `data/raw/wearable_events/P038/steps.json` record 550: `2026-01-08T09:10:00`, `steps = 2460`, `_unit = steps_per_hour` (= 41 × 60).
- **Expected:** `steps` = "Step count recorded during this minute"; 0–30/min typical.
- **Script:** `analysis/0_profiling/scripts/50_steps.py` (`per_participant_values.csv`, `checks.json` → `unit_tag`)
- **Possible explanation:** *Hypothesis:* these devices report a per-minute rate in steps/hour; dividing by 60 would bring them onto the per-minute scale. This is not verified.
- **Decision needed:** yes, the INV-07 decision. This finding adds the observed ×60 structure as evidence.

### [STP-05] Sentinel-like values `-1` and `1,000,000`, only in P029 and P037
- **Scope:** column
- **Observation:** There are 2 negative values (`-1`) and 2 values of `1,000,000`, and all 4 are in P029 and P037. Excluding these and the tagged files (STP-04), the maximum is 55.

  | participant | record | timestamp | steps |
  |---|---|---|---|
  | P029 | 38910 | 2026-02-04T00:30:00 | -1 |
  | P029 | 39197 | 2026-02-04T05:17:00 | 1,000,000 |
  | P037 | 11562 | 2026-01-16T00:42:00 | -1 |
  | P037 | 38765 | 2026-02-03T22:05:00 | 1,000,000 |

  The same two participants carry the heart-rate sentinels (HR-03).
- **Magnitude:** 4 records (0.0002 %); 2 participants.
- **Example:** `data/raw/wearable_events/P029/steps.json` record 39197: `steps = 1000000`.
- **Expected:** integer steps per minute, typically 0–30.
- **Script:** `analysis/0_profiling/scripts/50_steps.py` (`checks.json` → `values`)
- **Decision needed:** yes. How should sentinel-like values be treated? Options observed: (a) set them to missing; (b) drop the records; (c) keep and flag.

### [STP-06] Values above 30 steps/min outside the tagged files stay at or below 55
- **Scope:** column
- **Observation:** In the 47 untagged files, 19,852 records exceed 30 steps/min, excluding the two `1,000,000` values. They range from 31 to 55 (median 36, p99 52) and occur in 32 participants. Across all 1,893,984 untagged records the distribution is: 0 in 35.2 %, median 5, p95 18, p99 31.
- **Magnitude:** 19,852 records (1.05 % of 1,893,984 untagged records); 32 participants.
- **Example:** see `output/50_steps/per_participant_values.csv`, column `above_range`.
- **Expected:** "0–30 steps/minute at rest through moderate activity; burst windows may reach higher values".
- **Script:** `analysis/0_profiling/scripts/50_steps.py` (`checks.json` → `unit_tag.untagged_files_above_30_excluding_1e6`, `values`)
- **Decision needed:** no. These are consistent with the documented burst windows, and no upper bound is documented.

### [STP-07] No repeated-value runs suggesting a stuck counter
- **Scope:** row (time series)
- **Observation:** Run lengths of identical consecutive values, in file order:

  | run length | runs of 0 | runs of a non-zero value |
  |---|---|---|
  | 1 | 9,149 | 1,066,685 |
  | 2–4 | 9,750 | 110,532 |
  | 5–9 | 11,242 | 256 |
  | 10–29 | 18,515 | 0 |
  | 30–59 | 4,961 | 0 |
  | 60–119 | 952 | 0 |
  | 120–239 | 79 | 0 |
  | 240–479 | 2 | 0 |

  The longest non-zero run is 8 minutes. The longest zero run is 246 minutes (P026, 2026-01-14 02:19–06:24), at night.
- **Magnitude:** 0 non-zero runs ≥ 10 minutes.
- **Example:** `data/raw/wearable_events/P017/steps.json` records 11988–11995: value 2 for 8 minutes.
- **Expected:** no documented expectation for steps.
- **Script:** `analysis/0_profiling/scripts/50_steps.py` (`run_length_distribution.csv`, `longest_nonzero_runs.csv`)
- **Decision needed:** no

#### Dictionary contract — `steps.json`

| # | Claim | Status |
|---|---|---|
| 1 | One file per participant, an array of per-minute records | **Confirmed** (INV-01, INV-03) |
| 2 | 40,320 records per file (nominal) | **Violated**: 8 files (INV-05), explained by STP-01 (P010 also), STP-02 and STP-03 |
| 3 | `timestamp` is ISO 8601 with no ms | **Confirmed** format, 0 variants (INV-08) |
| 4 | All timestamps on whole-minute boundaries | **Violated**: 28 records in 5 files (STP-03) |
| 5 | One record per minute of the 28-day grid | **Violated**: 6,840 missing minutes in 7 participants and 5,767 duplicated minutes (STP-01, STP-02, STP-03) |
| 6 | `steps` is an integer step count during this minute | **Violated** in meaning for 3 tagged files (STP-04); type confirmed |
| 7 | 0–30 steps/min typical; bursts may go higher | **Violated** by 4 sentinel-like values (STP-05); otherwise ≤ 55 outside tagged files (STP-06) |
| 8 | `participant_id` matches `participants.csv` | **Confirmed** against the folder (INV-11) |

---

### 2.6 `heart_rate.json` (50 files)

Key assumed: (`participant_id`, `timestamp`). Where it matters, results are given for both readings of the `Z` timestamps (INV-08):
**stripped** (drop the `Z`, read as naive local) and **converted** (read as UTC, shift to UTC−05:00).

### [HR-01] The `Z` blocks fit the local grid exactly when converted, and break it when stripped
- **Scope:** row (time series)
- **Observation:** The two `Z` blocks (P018 records 24480–25919, P044 records 12960–14399) behave differently under the two readings:
  - **Converted:** each block becomes exactly one local day, 2026-01-25 00:00–23:59 for P018 and 2026-01-17 for P044. The record before the block is the previous day's 23:59 and the record after it is the next day's 00:00, so there are no gaps or duplicates.
  - **Stripped:** each file gets a 300-minute gap (00:00–04:59 on the block's first day) and 300 duplicated minutes (00:00–04:59 on the next day), with differing values in 535 of the 600 duplicate groups.
- **Magnitude:** 2,880 records; under the stripped reading, 600 missing and 600 duplicated minutes; 2 participants.
- **Example:** `data/raw/wearable_events/P018/heart_rate.json` record 24479 = `2026-01-24T23:59:00`, record 24480 = `2026-01-25T05:00:00Z`, record 25919 = `2026-01-26T04:59:00Z`, record 25920 = `2026-01-26T00:00:00`.
- **Expected:** "a device can occasionally emit timestamps as explicit UTC (`Z`-suffixed)"; local timezone UTC−05:00.
- **Script:** `analysis/0_profiling/scripts/60_heart_rate.py` (`grid_gaps.csv`, `checks.json` → `z_blocks`, `grid`, `duplicates`)
- **Decision needed:** yes, the INV-08 decision. This finding adds what each reading does to the grid as evidence.

### [HR-02] Heart rate has the same displaced day, 6-hour gaps and off-minute records as steps, at the same positions
- **Scope:** row (time series)
- **Observation:** Under the converted reading, the grid defects match steps one-to-one:
  - **Displaced day (STP-01):** P010, P019, P022 and P025, records 0–1439 stamped 2026-01-10. The copies differ in 5,178 of 5,760 duplicated minutes.
  - **6-hour gaps (STP-02):** P020, P028, P041, 10:00–15:59.
  - **Off-minute records (STP-03):** 28 records with seconds, plus P034's 2 repeated minutes, at exactly the same record indices and timestamps as in `steps.json`.

  Unlike steps, the heart-rate values of the off-minute records do not simply repeat the previous record. In all 5 cases where an `hh:mm:ss` appears twice, the two copies differ.
- **Magnitude:** identical to STP-01 to STP-03: 5,760 + 1,080 + 30 records; 11 participants in total (P005, P010, P019, P020, P022, P025, P028, P034, P040, P041, P050).
- **Example:** `data/raw/wearable_events/P005/heart_rate.json` records 3715 and 3716 are both `2026-01-10T13:55:22`, with values 127 and 123.
- **Expected:** per-minute grid as in `steps.json`.
- **Script:** `analysis/0_profiling/scripts/60_heart_rate.py` (`off_minute_records.csv`, `grid_gaps.csv`, `checks.json` → `duplicates`, `order`, `grid`)
- **Decision needed:** yes. The same questions as STP-01 to STP-03, with one more: when values differ between copies, which value wins? Options observed: (a) first in file; (b) last in file; (c) mean; (d) drop both.

### [HR-03] Sentinel-like values `-10` and `999`, only in P029 and P037
- **Scope:** column
- **Observation:** 2 values of `-10` and 2 of `999`; these are the only readings outside 40–200. Excluding them, the range is 42–136 bpm (p1 53, median 69, p99 125). The value `99` occurs 3 times, which is plausible and in range. These are the same 2 participants as the steps sentinels (STP-05).

  | participant | record | timestamp | bpm |
  |---|---|---|---|
  | P029 | 12647 | 2026-01-16T18:47:00 | -10 |
  | P029 | 22913 | 2026-01-23T21:53:00 | 999 |
  | P037 | 14182 | 2026-01-17T20:22:00 | -10 |
  | P037 | 18850 | 2026-01-21T02:10:00 | 999 |
- **Magnitude:** 4 records (0.0002 %); 2 participants.
- **Example:** `data/raw/wearable_events/P037/heart_rate.json` record 18850: `heart_rate_bpm = 999`.
- **Expected:** "Expected range: 40–200 bpm".
- **Script:** `analysis/0_profiling/scripts/60_heart_rate.py` (`checks.json` → `values`)
- **Decision needed:** yes. Same question as STP-05: set to missing, drop, or keep and flag.

### [HR-04] The 200 bpm cap and the per-participant `max_heart_rate` cap flag the same readings
- **Scope:** column versus `participants.csv` (evidence for PAR-06)
- **Observation:** Readings above 200: 2 (both `999`). Readings above the participant's `max_heart_rate`: the same 2. No reading lies between 200 and `max_heart_rate`, nor between `max_heart_rate` and 200. In this snapshot, the choice in PAR-06 does not change which readings are flagged.
- **Magnitude:** 2 readings, 2 participants, under every option.
- **Example:** `data/raw/wearable_events/P029/heart_rate.json` record 22913: 999 bpm against `max_heart_rate` 166.
- **Expected:** 40–200 bpm; `max_heart_rate` from `participants.csv`.
- **Script:** `analysis/0_profiling/scripts/60_heart_rate.py` (`checks.json` → `vs_max_heart_rate`)
- **Decision needed:** yes, the PAR-06 decision, now with no impact on current counts.

### [HR-05] Two "stuck sensor" runs: the same value for exactly 180 minutes
- **Scope:** row (time series)
- **Observation:** Run lengths of identical consecutive values, in file order:

  | run length | runs | participants |
  |---|---|---|
  | 1 | 1,614,667 | 50 |
  | 2–4 | 186,581 | 50 |
  | 5–9 | 381 | 50 |
  | 10–119 | 0 | 0 |
  | 120–239 | 2 | 2 |

  The two long runs are each exactly 180 minutes: P003 at 60 bpm (records 1724–1903, 2026-01-09 04:44–07:43) and P042 at 73 bpm (records 23596–23775, 2026-01-24 09:16–12:15). Apart from these, the longest run anywhere is 8 minutes. There are no zero values in heart rate.
- **Magnitude:** 360 records (0.018 %); 2 participants.
- **Example:** `data/raw/wearable_events/P042/heart_rate.json` records 23596–23775: 73 bpm for 180 consecutive minutes.
- **Expected:** "optical heart-rate sensors are prone to signal loss, where a stuck sensor repeats its last reading for hours".
- **Script:** `analysis/0_profiling/scripts/60_heart_rate.py` (`run_length_distribution.csv`, `longest_nonzero_runs.csv`)
- **Decision needed:** yes. How are stuck-sensor runs detected and treated? Options observed: (a) a minimum run length: nothing between 9 and 180 minutes occurs, so any threshold in that range gives the same result here; (b) treat flagged minutes as missing; (c) drop them; (d) keep and flag.

### [HR-06] The 3 participants with `steps_per_hour` steps have heart rate about 55 bpm higher from 07:00 to 21:59
- **Scope:** column (per participant, by hour of day)
- **Observation:** For each participant, take the median heart rate per local hour of day. The spread between the highest and lowest hourly median is 2–8 bpm for 47 participants, and exactly 55 bpm for P005, P033 and P038, the same 3 participants whose steps are tagged `steps_per_hour` (INV-07, STP-04).
  - **Daytime:** in those 3, the hourly median jumps at 07:00 and drops back at 22:00 every day: P005 72 → 126–127, P033 60 → 115, P038 64 → 118–119. A typical participant (P001) moves 58 → 63.
  - **Sleep:** during sleep their heart rate is close to the other participants'. Mean in deep sleep is 61–73 bpm, against 108–117 bpm outside sleep (`72_coherence` `per_participant.csv`).
  - **Range:** all values stay within 40–200, so no range check catches it.
- **Magnitude:** 3/50 participants; about 15 of 24 hours per day on all 28 days. That is about 75,600 records (about 3.8 % of heart-rate records, estimated as 3 × 28 × 15 × 60).
- **Example:** `output/60_heart_rate/hourly_median_by_participant.csv`, P005: hour 06 → 72, hour 07 → 126.
- **Expected:** "Expected range: 40–200 bpm"; values "track activity (correlated with `steps.json` bursts)". No per-participant level is documented.
- **Script:** `analysis/0_profiling/scripts/60_heart_rate.py` (`hourly_median_by_participant.csv`, `checks.json` → `hourly_median_spread`)
- **Possible explanation:** *Hypothesis:* heart rate was derived from the step values, so the ×60 steps scale (STP-04) inflated waking-hour heart rate for the same devices.
- **Decision needed:** yes. How should heart rate be treated for participants whose steps are tagged `steps_per_hour`? Options observed: (a) keep it as is (in range); (b) flag those participants' heart rate; (c) exclude it from HR metrics; (d) decide together with the INV-07 steps decision.

#### Dictionary contract — `heart_rate.json`

| # | Claim | Status |
|---|---|---|
| 1 | One file per participant; 40,320 records per file (nominal) | **Violated**: 8 files (INV-05; HR-02) |
| 2 | Same per-minute grid as `steps.json` | **Confirmed** in shape under the converted reading: identical gaps, duplicates and off-minute positions (HR-02); value-level alignment is Phase 3 |
| 3 | Almost always naive local time; occasionally `Z`-suffixed UTC | **Confirmed**: 2,880 `Z` records (0.14 %) in 2 one-day blocks (INV-08, HR-01) |
| 4 | Minute-boundary timestamps | **Violated**: 28 records (HR-02) |
| 5 | `heart_rate_bpm` integer | **Confirmed** (INV-12) |
| 6 | Expected range 40–200 bpm | **Violated**: 4 sentinel-like records (HR-03); inside the range, 3 participants run about 55 bpm high during the day (HR-06) |
| 7 | Values track steps bursts and dip in deep/REM sleep | **Not verifiable** in Phase 2; Phase 3 |
| 8 | Stuck sensors repeat the last reading for hours | **Confirmed**: 2 runs of 3 h (HR-05) |
| 9 | `participant_id` matches `participants.csv` | **Confirmed** against the folder (INV-11) |

## Part 3 — Cross-file

Evidence filters used in 72 and 73 (stated, not decisions):
- **Minutes used:** only minutes where steps and heart rate each have exactly one whole-minute record, with heart rate under the converted `Z` reading.
- **Values left out:** the Phase 2 sentinel-like values (`config.EVIDENCE_EXCLUDE`) are excluded, so they cannot dominate a statistic.
- **Stage membership:** a minute `T` belongs to a sleep stage when `start_time ≤ T < end_time`.

### [XF-01] Every enrolled participant is present in every source; the only orphan is `P999`
- **Scope:** cross-file
- **Observation:** The 50 IDs in `participants.csv` appear in `device_metadata.csv`, `wellness_survey.csv`, and in the records and folders of all three JSON sources. No enrolled participant is absent from any source. The only ID outside `participants.csv` is `P999`, which appears in `wellness_survey.csv` (14 rows) and nowhere else: no device, no sleep, no steps, no heart rate.
- **Magnitude:** 0 enrolled IDs missing from any of 9 source views; 1 orphan ID, 14 rows.
- **Example:** `output/70_referential_integrity/ids_by_source.csv`, row `P999`: only `wellness_survey.csv = 14`.
- **Expected:** every `participant_id` is a foreign key to `participants.csv`.
- **Script:** `analysis/0_profiling/scripts/70_referential_integrity.py`
- **Decision needed:** yes, the WEL-01 decision.

### [XF-02] The participant ↔ device pairing agrees across all three places it is stated
- **Scope:** cross-file
- **Observation:** For all 50 participants, `participants.device_id` = `device_metadata.device_id` = the serial in `device_label`. No device appears for more than one participant, and there is no orphan device in either direction.
- **Magnitude:** 50/50 agreements; 0 conflicts.
- **Example:** `P001`: `FBT-0001-9D79801C` in all three.
- **Expected:** `device_id` is a foreign key to `participants.csv` and matches the device serial.
- **Script:** `analysis/0_profiling/scripts/70_referential_integrity.py` (`device_pairing.csv`)
- **Decision needed:** no

### [XF-03] Coverage: 1,388 of 1,400 participant-days are complete in every source
- **Scope:** cross-file
- **Observation:** A cell is one participant × study day, counted as complete when it has 1 survey, 1 sleep session, and exactly 1,440 distinct whole minutes with no duplicates in both steps and heart rate.

  | source | complete cells | incomplete | participants affected |
  |---|---|---|---|
  | wellness survey | 1,400 | 0 | 0 |
  | sleep | 1,400 | 0 | 0 |
  | steps | 1,388 | 12 | 8 |
  | heart rate (converted) | 1,388 | 12 | 8 |
  | heart rate (stripped) | 1,384 | 16 | 10 |

  The 12 incomplete cells are the same in steps and heart rate:
  - 2026-01-08 and 2026-01-10 for P010, P019, P022 and P025 (STP-01);
  - one day each for P020, P028 and P041 (STP-02);
  - P034 on 2026-02-02 (2 repeated minutes, STP-03).

  The stripped reading adds P018 on 01-25 and 01-26 and P044 on 01-17 and 01-18 (HR-01). In all, 42 participants are complete on every day in every source.
- **Magnitude:** 12/1,400 cells (0.86 %), 8 participants.
- **Example:** `output/71_coverage/incomplete_cells.csv`, row `P020, 2026-01-27`: `steps_minutes = 1080`.
- **Expected:** 28 days per participant in every source.
- **Script:** `analysis/0_profiling/scripts/71_coverage.py` (`coverage_matrix.csv`, `incomplete_cells.csv`)
- **Decision needed:** no new decision (see STP-01 to STP-03, HR-01).

### [XF-04] Steps and heart rate share the same per-minute grid, record by record
- **Scope:** cross-file
- **Observation:** At every record position, `steps.json` and `heart_rate.json` have the same raw timestamp string, except the 2,880 `Z` records. After converting those, all 2,014,950 positions agree, and the minute sets of the two sources are identical. Under the stripped reading, 600 minutes exist only in steps (HR-01). Both sources therefore carry the same defects at the same positions (HR-02).
- **Magnitude:** 2,012,070/2,014,950 positions identical as raw strings; 2,014,950/2,014,950 after conversion.
- **Example:** `P018` record 24480: steps `2026-01-25T00:00:00`, heart rate `2026-01-25T05:00:00Z`.
- **Expected:** "on the same per-minute grid as `steps.json`".
- **Script:** `analysis/0_profiling/scripts/72_coherence.py` (`checks.json` → `grid_by_position`, `minute_sets_*`)
- **Decision needed:** no

### [XF-05] Heart rate tracks steps
- **Scope:** cross-file
- **Observation:** In untagged files, mean heart rate rises steadily with steps per minute:

  | steps/min | minutes | mean HR |
  |---|---|---|
  | 0 | 662,294 | 65.7 |
  | 1–9 | 688,740 | 67.7 |
  | 10–19 | 460,994 | 70.6 |
  | 20–30 | 50,659 | 74.3 |
  | 31+ | 19,743 | 79.1 |

  Per participant, the steps–heart-rate correlation at lag 0 is positive for all 50 (r = 0.35–0.80).
- **Magnitude:** 2,003,390 evidence minutes; 50/50 participants positive.
- **Example:** `output/72_coherence/hr_by_steps_bucket.csv`.
- **Expected:** "Values track activity (correlated with `steps.json` bursts)".
- **Script:** `analysis/0_profiling/scripts/72_coherence.py` (`hr_by_steps_bucket.csv`, `per_participant.csv`)
- **Decision needed:** no

### [XF-06] Heart rate is lowest in deep/REM sleep, but only slightly below light sleep
- **Scope:** cross-file
- **Observation:**

  | stage | minutes | mean HR | share of minutes with 0 steps |
  |---|---|---|---|
  | deep | 103,271 | 65.85 | 93.1 % |
  | rem | 115,631 | 65.95 | 93.2 % |
  | light | 350,832 | 66.29 | 87.9 % |
  | awake (stage) | 85,589 | 68.57 | 51.6 % |
  | outside sleep | 1,348,067 | 71.60 | 11.2 % |

  Per participant, deep < light in 44/50 (exceptions: P003, P007, P026, P037, P041, P050), REM < light in 45/50, and deep < outside sleep in 50/50. The dip relative to waking hours is clear (about 6 bpm). The dip of deep/REM relative to light sleep is small (about 0.4 bpm).
- **Magnitude:** 655,323 sleep-stage minutes; 50 participants.
- **Example:** `output/72_coherence/hr_by_sleep_stage.csv`.
- **Expected:** heart rate "dips during deep/REM sleep".
- **Script:** `analysis/0_profiling/scripts/72_coherence.py` (`hr_by_sleep_stage.csv`, `per_participant.csv`)
- **Decision needed:** no

### [XF-07] Survey dates and sleep dates pair one-to-one, but the scores do not relate to any sleep metric
- **Scope:** cross-file
- **Observation:** Every enrolled survey row has a sleep session with the same `date`, and every sleep session has a survey (1,400/1,400 both ways). Survey scores show no relation to the sleep of the same night, or of the night before or after:

  | sleep night offset | corr(sleep quality, total sleep) | corr(sleep quality, `efficiency_pct`) | corr(fatigue, total sleep) |
  |---|---|---|---|
  | −1 | 0.019 | −0.053 | 0.010 |
  | 0 | 0.002 | −0.001 | 0.042 |
  | +1 | 0.026 | −0.041 | −0.025 |
- **Magnitude:** 1,400 survey–sleep pairs; |r| ≤ 0.053 at every offset.
- **Example:** `output/72_coherence/survey_vs_sleep.csv`.
- **Expected:** survey "collected each morning"; sleep `date` = wake-up date. Pairing by equal date follows from these; no relation between scores and sleep is documented.
- **Script:** `analysis/0_profiling/scripts/72_coherence.py` (`checks.json` → `survey_vs_sleep`)
- **Possible explanation:** *Hypothesis:* survey scores were generated independently of the sensor data. The data cannot confirm which night a survey refers to beyond the date match.
- **Decision needed:** no

### [XF-08] Steps and heart rate are aligned to the minute
- **Scope:** cross-file (time alignment)
- **Observation:** The correlation of steps(t) with HR(t + lag) peaks at lag 0 for all 50 participants. The mean per-participant r is 0.650 at lag 0, 0.545 at ±1 minute and 0.402 at ±60 minutes, and is about 0 at ±6 hours. The curve is symmetric, which gives no sign of an offset between the two sources' clocks.
- **Magnitude:** 50/50 participants with best lag 0.
- **Example:** `output/73_time_alignment/hr_steps_lag_scan.csv`.
- **Expected:** same per-minute grid; heart rate correlated with steps.
- **Script:** `analysis/0_profiling/scripts/73_time_alignment.py`
- **Decision needed:** no

### [XF-09] The `Z` blocks line up with steps only when converted to UTC−05:00
- **Scope:** cross-file (time alignment; evidence for INV-08)
- **Observation:** For the `Z`-suffixed heart-rate blocks, the correlation with steps at the same minute is:

  | participant | converted (UTC → UTC−05:00) | stripped (Z dropped) |
  |---|---|---|
  | P018 | r = 0.632 | r = 0.062 |
  | P044 | r = 0.741 | r = 0.101 |

  An hourly lag scan around the converted reading peaks at 0 for both participants. The stripped reading corresponds to the +5 h point of that curve.
- **Magnitude:** 2 blocks, 1,440 minutes each.
- **Example:** `output/73_time_alignment/checks.json` → `z_blocks`.
- **Expected:** `Z` = explicit UTC; local timezone UTC−05:00.
- **Script:** `analysis/0_profiling/scripts/73_time_alignment.py`
- **Decision needed:** yes, the INV-08 decision. This is the strongest evidence for it: only the converted reading is consistent with the steps data.

### [XF-10] Sleep stages line up with inactivity to within about an hour; mapping stages to minutes needs a rule
- **Scope:** cross-file (time alignment)
- **Observation:**
  - **Shift scan:** shifting all sleep stage intervals by −6 h to +6 h, the share of zero-step minutes inside non-awake stages peaks at shift 0 (0.899), against 0.892 at −1 h, 0.854 at +1 h and about 0.40 at ±5 h. Mean HR inside sleep is lowest at shift 0.
  - **Per participant:** the best shift is 0 for 32 participants and −1 h for 18 by zero steps; it is 0 for 40 and −1 h for 10 by lowest HR.
  - **No large offset:** nothing points to a multi-hour offset (such as UTC versus local) between sleep and the minute data.
  - **Seconds:** sleep timestamps carry seconds (SLP-07) while steps and HR are whole minutes, so every cross-source use of sleep needs a rule for mapping stage intervals to minutes. This profile used `start_time ≤ T < end_time`.
- **Magnitude:** 569,734 minutes at shift 0; 50 participants.
- **Example:** `output/73_time_alignment/sleep_shift_scan.csv`, `sleep_shift_best.csv`.
- **Expected:** no documented expectation on alignment; all files are described as naive local time.
- **Script:** `analysis/0_profiling/scripts/73_time_alignment.py`
- **Possible explanation:** *Hypothesis:* the −1 h preference for some participants reflects inactivity in bed before `sleep_onset`, not a clock offset.
- **Decision needed:** yes. How should second-precision sleep stage intervals be mapped to the minute grid? Options observed: (a) minute `T` belongs to a stage if `start_time ≤ T < end_time` (used here); (b) floor stage bounds to the minute; (c) round stage bounds to the nearest minute; (d) assign each minute to the stage covering most of it.

### [XF-11] The data cannot tell whether the displaced first-day block belongs to 2026-01-08 or 2026-01-10
- **Scope:** cross-file (evidence for STP-01)
- **Observation:** For P010, P019, P022 and P025, block A is records 0–1439, stamped 2026-01-10. Block B is records 2880–4319, also stamped 2026-01-10.
  - **Fit with sleep:** block A fits the 2026-01-10 sleep night as stamped (zero-step share while asleep 0.88–0.94) about as well as the 2026-01-08 night after re-dating by −2 days (0.76–0.93). Block B fits the 2026-01-10 night at 0.91–0.97.
  - **Similarity:** minute-of-day correlation between A and B is 0.65–0.78 for steps. Two ordinary different days of the same participants (01-09 versus 01-11) correlate at 0.63–0.73, so A resembles B no more than any two days do.
- **Magnitude:** 4 participants, 5,760 records per source.
- **Example:** `output/73_time_alignment/checks.json` → `displaced_block`.
- **Expected:** one block per study day.
- **Script:** `analysis/0_profiling/scripts/73_time_alignment.py`
- **Decision needed:** yes, the STP-01 decision. This finding shows the data does not favour re-dating over dropping.

### [XF-12] Issues are spread thinly; no firmware, wear-site or date concentration
- **Scope:** cross-file (concentration)
- **Observation:** Issue types per participant: 14 participants have none, 18 have 1, 11 have 2, 5 have 3, 1 has 4 (P022) and 1 has 6 (P010).
  - **Participant clusters:**
    - P010 accumulates the displaced day, missing minutes, duplicated minutes, off-minute records, a `duration_min` mismatch and a 50.0 efficiency.
    - Sentinel values occur only in P029 and P037, in both steps and heart rate. These two also have among the most negative implied `max_heart_rate` offsets (−28 and −24, PAR-05).
  - **Steps and heart rate:** the 3 `steps_per_hour` participants (P005, P033, P038) are also the only ones with elevated daytime heart rate (HR-06).
  - **Firmware:** 2.1.8 is, by construction, exactly the 15 blank-`firmware_version` devices. Every other issue type spans several firmware versions roughly in proportion to the population (2.2.0: 23, 2.1.8: 15, 2.2.1: 12).
  - **Other attributes:** no issue type is confined to one wear site, calibration month, gender or chronotype.
  - **Dates:** the issue dates are spread across the window. The only shared dates are structural: 2026-01-08 and 2026-01-10 for the displaced day.
- **Magnitude:** 36/50 participants with at least one issue type; at most 5 participants per issue type, except `firmware_blank` (15) and `efficiency_50` (13).
- **Example:** `output/74_concentration/issues_by_participant.csv`, `by_attribute.csv`, `by_date.csv`.
- **Expected:** no documented expectation.
- **Script:** `analysis/0_profiling/scripts/74_concentration.py`
- **Decision needed:** no

---

## Part 4 — General summary

### Top issues by magnitude

| # | Issue | Source | Records / units affected | % | Participants | Findings |
|---|---|---|---|---|---|---|
| 1 | `awake` stage lies after `sleep_end` (structural) | sleep | 1,400 sessions | 100 % | 50 | SLP-02 |
| 2 | Firmware blank in the structured column | device_metadata | 15 devices | 30 % | 15 | DEV-02 |
| 3 | `efficiency_pct` not reproducible from stages; 16 at exactly 50.0 | sleep | 268 sessions | 19.1 % | 50 | SLP-05 |
| 4 | Steps tagged `steps_per_hour` (×60 scale) | steps | 120,966 records | 6.0 % | 3 | INV-07, STP-04 |
| 5 | Heart rate about 55 bpm high from 07:00 to 21:59 for the 3 `steps_per_hour` participants | HR | ≈ 75,600 records | ≈ 3.8 % | 3 | HR-06 |
| 6 | First day stamped 2026-01-10 (01-08 missing, 01-10 doubled) | steps + HR | 5,760 records each | 0.29 % | 4 | STP-01, HR-02, XF-11 |
| 7 | `Z`-suffixed (UTC) heart-rate day | HR | 2,880 records | 0.14 % | 2 | INV-08, HR-01, XF-09 |
| 8 | 6-hour gaps (10:00–15:59) | steps + HR | 1,080 minutes each | 0.05 % | 3 | STP-02 |
| 9 | Unknown participant `P999` | wellness | 14 rows | 0.99 % | — | WEL-01, XF-01 |
| 10 | Stuck heart-rate sensor (180 min constant) | HR | 360 records | 0.02 % | 2 | HR-05 |
| 11 | Off-minute and repeated records | steps + HR | 30 records each | < 0.01 % | 5 | STP-03, HR-02 |
| 12 | `sleep_end` 12–15 h after the stages | sleep | 3 sessions | 0.21 % | 3 | SLP-03 |
| 13 | `duration_min` ≈ 2× span in `deep` stage | sleep | 4 stages | 0.06 % | 4 | SLP-04 |
| 14 | Sentinel-like values (`-1`, `1,000,000`, `-10`, `999`) | steps + HR | 4 + 4 records | < 0.01 % | 2 | STP-05, HR-03 |

### Issues not mentioned in the data dictionary

The dictionary hints at three of the issues found: the `Z` timestamps, stuck sensors, and blank `firmware_version` with the firmware in the label. All of the following are undocumented:

- An undocumented `data_dictionary.md` inside the raw snapshot (INV-02).
- An undocumented `_unit = "steps_per_hour"` key and a ×60 value scale in 3 steps files (INV-07, STP-04), with daytime heart rate about 55 bpm higher for the same 3 participants (HR-06).
- An unknown participant `P999` in the survey (WEL-01).
- First-day blocks stamped two days late (STP-01), 6-hour gaps (STP-02), and off-minute and repeated records (STP-03). The dictionary only states the whole-minute and nominal-count expectations.
- Sentinel-like values and their concentration in P029 and P037 (STP-05, HR-03, XF-12).
- The `awake` stage placed after `sleep_end` (SLP-02), implausible `sleep_end` values (SLP-03), and `duration_min` mismatches. For the mismatches the dictionary only says "should equal" (SLP-04).
- The semantics of `efficiency_pct`: integer-valued, 100 in 81 % of sessions, a spike at 50.0 (SLP-05).
- `max_heart_rate` above the documented 200 bpm range for 11 participants (PAR-06).
- `sleep_quality_score` never 1 (WEL-04).
- Survey scores unrelated to any sleep metric (XF-07).
- `device_id` NNNN equal to the participant number (PAR-02), a benign undocumented regularity.

### Open decisions

Each linked finding lists the options observed; no option is recommended.

| # | Finding | Question |
|---|---|---|
| 1 | INV-02 | Role of `data/raw/data_dictionary.md` (ignore, diff against the PDF, or authoritative) |
| 2 | INV-07 / STP-04 | Interpretation of `steps` tagged `_unit = "steps_per_hour"` (×60 structure observed) |
| 3 | INV-08 / HR-01 / XF-09 | Normalisation of `Z`-suffixed heart-rate timestamps (only "converted" agrees with steps) |
| 4 | PAR-06 / HR-04 | Upper bound for plausible heart rate: fixed 200 or per-participant `max_heart_rate` (no impact on current counts) |
| 5 | DEV-02 | Source of firmware version (label for all rows, or column with label fallback; identical results here) |
| 6 | WEL-01 / XF-01 | Handling of rows whose `participant_id` is not enrolled (`P999`) |
| 7 | SLP-02 | Session window for metrics: onset → `sleep_end`, or onset → end of the last stage (awake included) |
| 8 | SLP-03 | Which end to trust when `sleep_end` is hours past the stages |
| 9 | SLP-04 | Stage minutes from `duration_min` or from timestamps when they disagree |
| 10 | SLP-05 | Definition of `sleep_efficiency_pct`, the role of the supplied `efficiency_pct`, and whether 50.0 is real |
| 11 | STP-01 / HR-02 / XF-11 | Handling of the first-day block stamped 2026-01-10 (re-date, drop, or flag; the data does not favour re-dating) |
| 12 | STP-02 / HR-02 | Treatment of missing minutes (6-hour gaps) in daily aggregates |
| 13 | STP-03 / HR-02 | Handling of off-minute and repeated records, and the tie-break when copies differ |
| 14 | STP-05 / HR-03 | Treatment of sentinel-like values (`-1`, `1,000,000`, `-10`, `999`) |
| 15 | HR-05 | Stuck-sensor detection (minimum run length; any value from 9 to 180 min gives the same result) and treatment |
| 16 | XF-10 | Rule for mapping second-precision sleep stage intervals to the minute grid |
| 17 | HR-06 | Treatment of heart rate for the 3 `steps_per_hour` participants (elevated during the day, in range) |
