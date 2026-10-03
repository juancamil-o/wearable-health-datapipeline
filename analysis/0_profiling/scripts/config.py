"""
Profiling configuration.

Purpose:  Single home for paths and for every expectation taken from
          docs/data_dictionary.pdf. These are the *claims under test*, not
          cleaning thresholds: profiling scripts compare the data against them
          and report, they never act on them.
Inputs:   none
Outputs:  none
Findings: none
"""

from pathlib import Path

# --- Paths ---------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[3]
RAW_DIR = REPO_ROOT / "data" / "raw"
MANIFEST_PATH = REPO_ROOT / "data" / "raw_manifest.json"
PROFILING_DIR = REPO_ROOT / "analysis" / "0_profiling"
OUTPUT_DIR = PROFILING_DIR / "output"

# Snapshot source (PROFILING_PLAN.md, "Inputs").
S3_BUCKET = "example-wearable-raw-bucket"
S3_PREFIX = "data/"

# --- Study constants (dictionary, page 1 and page 4) ---------------------------

STUDY_START = "2026-01-08"
STUDY_END = "2026-02-04"  # inclusive
STUDY_DAYS = 28
PARTICIPANT_IDS = [f"P{i:03d}" for i in range(1, 51)]
LOCAL_UTC_OFFSET = "-05:00"
MINUTES_PER_DAY = 1440

# --- Expected inventory (paths relative to RAW_DIR) ----------------------------

CSV_FILES = {
    "participants": "participants/participants.csv",
    "device_metadata": "health_summaries/device_metadata.csv",
    "wellness_survey": "health_summaries/wellness_survey.csv",
}
JSON_SOURCES = ["sleep", "steps", "heart_rate"]
JSON_PATH_TEMPLATE = "wearable_events/{participant_id}/{source}.json"

# --- Documented schemas (column/key -> documented type) ------------------------

CSV_SCHEMAS = {
    "participants": {
        "participant_id": "string",
        "device_id": "string",
        "age": "integer",
        "height_cm": "integer",
        "gender": "string",
        "chronotype": "string",
        "max_heart_rate": "integer",
    },
    "device_metadata": {
        "participant_id": "string",
        "device_id": "string",
        "wear_site": "string",
        "calibration_date": "date",
        "firmware_version": "string",
        "device_label": "string",
    },
    "wellness_survey": {
        "participant_id": "string",
        "date": "date",
        "fatigue_score": "integer",
        "stress_score": "integer",
        "readiness_score": "integer",
        "sleep_quality_score": "integer",
    },
}

JSON_SCHEMAS = {
    "sleep": {
        "participant_id": "string",
        "date": "date",
        "sleep_onset": "timestamp",
        "sleep_end": "timestamp",
        "efficiency_pct": "float",
        "restlessness": "float",
        "stages": "array",
    },
    "steps": {
        "timestamp": "timestamp",
        "steps": "integer",
        "participant_id": "string",
    },
    "heart_rate": {
        "timestamp": "timestamp",
        "heart_rate_bpm": "integer",
        "participant_id": "string",
    },
}

SLEEP_STAGE_SCHEMA = {
    "stage": "string",
    "start_time": "timestamp",
    "end_time": "timestamp",
    "duration_min": "integer",
}

# --- Nominal record counts -----------------------------------------------------
# None = the dictionary states no number for this file.

NOMINAL_RECORDS = {
    "participants": 50,          # "One row per participant", P001-P050
    "device_metadata": None,     # "One row per device" (no number stated)
    "wellness_survey": None,     # no count stated
    "sleep": 28,                 # "28 entries per file"
    "steps": STUDY_DAYS * MINUTES_PER_DAY,       # 40 320 (nominal)
    "heart_rate": STUDY_DAYS * MINUTES_PER_DAY,  # 40 320 (nominal)
}

# --- Mapping from documented types to acceptable DuckDB / JSON parsed types ----

DUCKDB_TYPES_FOR = {
    "string": {"VARCHAR"},
    "integer": {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT",
                "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT"},
    "float": {"FLOAT", "DOUBLE", "DECIMAL"},
    "date": {"DATE"},
    "timestamp": {"TIMESTAMP", "TIMESTAMP WITH TIME ZONE", "TIMESTAMP_NS",
                  "TIMESTAMP_MS", "TIMESTAMP_S"},
}

# JSON has no date/timestamp type: those are expected to arrive as strings.
JSON_TYPES_FOR = {
    "string": {"VARCHAR"},
    "date": {"VARCHAR"},
    "timestamp": {"VARCHAR"},
    "integer": {"BIGINT", "UBIGINT"},
    "float": {"DOUBLE"},
    "array": {"ARRAY"},
}

# --- Documented string formats for date / timestamp fields ---------------------
# DuckDB's CAST to TIMESTAMP silently accepts and drops "Z" / "+hh:mm" suffixes,
# so conformity to the documented format is checked with exact patterns instead.

DOCUMENTED_FORMATS = {
    "date": r"^\d{4}-\d{2}-\d{2}$",                                 # ISO 8601 date
    "timestamp_ms": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.000$",  # "ISO 8601 + .000"
    "timestamp_no_ms": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$",    # "ISO 8601 (no ms)"
}

# (source, level, field) -> key in DOCUMENTED_FORMATS
FIELD_FORMATS = {
    ("device_metadata", "row", "calibration_date"): "date",
    ("wellness_survey", "row", "date"): "date",
    ("sleep", "record", "date"): "date",
    ("sleep", "record", "sleep_onset"): "timestamp_ms",
    ("sleep", "record", "sleep_end"): "timestamp_ms",
    ("sleep", "stages[]", "start_time"): "timestamp_ms",
    ("sleep", "stages[]", "end_time"): "timestamp_ms",
    ("steps", "record", "timestamp"): "timestamp_no_ms",
    ("heart_rate", "record", "timestamp"): "timestamp_no_ms",
}

# --- Tooling -------------------------------------------------------------------

# Pin DuckDB's session timezone so results do not depend on the machine's locale.
DUCKDB_TIMEZONE = "UTC"

# Report-size guard (PROFILING_PLAN.md, "Keep output small").
MAX_EXAMPLES = 10

# --- Phase 2: column-level expectations (dictionary claims under test) --------

PARTICIPANT_ID_PATTERN = r"^P\d{3}$"                 # "P001 – P050"
# Literal reading of "FBT-NNNN-XXXXXXXX": N = digit, X = any uppercase alphanumeric.
# The dictionary example (FBT-0001-9D79801C) uses hex; shapes are reported in full.
DEVICE_ID_PATTERN = r"^FBT-\d{4}-[A-Z0-9]{8}$"

CATEGORY_VALUES = {
    ("participants", "gender"): ["male", "female"],
    ("participants", "chronotype"): ["A", "B"],
    ("device_metadata", "wear_site"): ["wrist_dominant", "wrist_nondominant"],
}

# device_label: "Fitbit Charge 5 · fw2.2.1 · SN:FBT-0001-9D79801C" (dictionary example).
# Firmware is "regex-parsed out"; these capture groups are the extraction under test.
DEVICE_LABEL_FIRMWARE_RE = r"fw(\d+\.\d+\.\d+)"
DEVICE_LABEL_SERIAL_RE = r"SN:(\S+)"
FIRMWARE_VERSION_PATTERN = r"^\d+\.\d+\.\d+$"   # e.g. "2.2.1"

# sleep.json
SLEEP_STAGE_VALUES = ["light", "deep", "rem", "awake"]
SLEEP_STAGE_ORDER = ["light", "deep", "rem", "light", "awake"]   # "within every session"
SLEEP_SESSIONS_PER_PARTICIPANT = 28
RESTLESSNESS_RANGE = (0.0, 1.0)
SLEEP_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%g"   # DuckDB strptime for "ISO 8601 + .000"

# steps.json / heart_rate.json
TS_NAIVE_FORMAT = "%Y-%m-%dT%H:%M:%S"   # "ISO 8601 (no ms)"
# Hours to add to a Z-suffixed (UTC) timestamp to express it in local UTC-05:00.
# Used only to report the "converted" reading side by side with the "stripped" one.
UTC_TO_LOCAL_HOURS = -5

# Reporting buckets for run lengths of identical consecutive values (lower bounds).
# Presentation only: no bucket is a threshold for anything.
RUN_LENGTH_BUCKETS = [1, 2, 5, 10, 30, 60, 120, 240, 480, 1440]

# wellness_survey.csv documented score ranges (inclusive)
SCORE_RANGES = {
    "fatigue_score": (1, 5),
    "stress_score": (1, 5),
    "readiness_score": (0, 10),
    "sleep_quality_score": (1, 5),
}

# max_heart_rate "derived as 220 − age + individual offset"
MAX_HR_BASE = 220

# heart_rate.json "Expected range: 40–200 bpm" (inclusive)
HR_EXPECTED_RANGE = (40, 200)
# steps.json "Expected step rate: 0–30 steps/minute ... burst windows may reach higher"
STEPS_EXPECTED_RATE = (0, 30)

# --- Phase 2: generic profiling knobs (reporting only, never applied) ---------

PERCENTILES = [0.01, 0.05, 0.50, 0.95, 0.99]
# Values reported as possible sentinels wherever they occur in a numeric column.
SENTINEL_VALUES = [-999, -99, -10, -9, -1, 0, 99, 999, 9999]

# --- Phase 3: cross-file evidence knobs (reporting only, never applied) -------

# Values identified as sentinel-like in Phase 2 (STP-05, HR-03). They are left out
# of correlation / mean evidence only, so one 1,000,000 cannot dominate a statistic.
EVIDENCE_EXCLUDE = {"steps": [-1, 1000000], "heart_rate": [-10, 999]}

# Lags (minutes) at which heart rate is compared with steps: HR(t + lag) vs steps(t).
HR_STEPS_LAGS_MIN = [-360, -300, -240, -180, -120, -60, -30, -10, -5, -2, -1, 0,
                     1, 2, 5, 10, 30, 60, 120, 180, 240, 300, 360]
# Shifts (hours) applied to sleep stage intervals when testing sleep vs steps/HR alignment.
SLEEP_SHIFT_HOURS = list(range(-6, 7))
# Lower bounds of the steps buckets used to tabulate mean heart rate by activity.
STEPS_BUCKETS = [0, 1, 10, 20, 31]
# Minimum run length used to mark a participant as "has a long identical-value run"
# in the concentration table. Any value from 9 to 180 marks the same participants (HR-05).
CONCENTRATION_RUN_MIN = 10
