"""
Pipeline configuration.

Every threshold and constant lives here, never hardcoded (CLAUDE.md): the D-003 "Confirmed
constants", the D-010 thresholds T-01 to T-14 and the audit settings of D-026.

The profiling constants in analysis/0_profiling/scripts/config.py are not reused here:
they describe claims under test, not pipeline rules.
"""

from pathlib import Path

# --- Paths (D-012 IG-01) ---------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"

# Downloaded source snapshot: the default ingest source (D-006 A-15) and the target of
# `make fetch-data` (A-15a). Pinned by data/raw_manifest.json (D-009).
SOURCE_DIR = DATA_DIR / "raw"
RAW_MANIFEST_PATH = DATA_DIR / "raw_manifest.json"

# Pipeline layers.
LAKE_DIR = DATA_DIR / "lake"
RAW_LAYER = "raw"
INGESTION_LOG_SUBDIR = "_ingestion_log"  # under the raw layer (D-012)

# --- Source ------------------------------------------------------------------------------

# Public study bucket (brief); `make fetch-data` downloads it into SOURCE_DIR (A-15a).
SOURCE_S3_URI = "s3://example-wearable-raw-bucket/data/"

# --- I/O -------------------------------------------------------------------------------

HTTP_TIMEOUT_SECONDS = 60
COPY_CHUNK_BYTES = 1 << 20  # 1 MiB

# --- Bronze contract (D-011 "Bronze", D-013) -------------------------------------------
# table → (source key pattern, format, documented columns in D-011 order). Only matching
# source files are loaded into bronze; everything else stays in raw only (D-012 IG-03).

BRONZE_LAYER = "bronze"
BRONZE_CONTRACT = {
    "bronze_participants": (
        "participants/participants.csv",
        "csv",
        [
            "participant_id",
            "device_id",
            "age",
            "height_cm",
            "gender",
            "chronotype",
            "max_heart_rate",
        ],
    ),
    "bronze_device_metadata": (
        "health_summaries/device_metadata.csv",
        "csv",
        [
            "participant_id",
            "device_id",
            "wear_site",
            "calibration_date",
            "firmware_version",
            "device_label",
        ],
    ),
    "bronze_wellness_survey": (
        "health_summaries/wellness_survey.csv",
        "csv",
        [
            "participant_id",
            "date",
            "fatigue_score",
            "stress_score",
            "readiness_score",
            "sleep_quality_score",
        ],
    ),
    "bronze_sleep": (
        "wearable_events/*/sleep.json",
        "json",
        [
            "participant_id",
            "date",
            "sleep_onset",
            "sleep_end",
            "efficiency_pct",
            "restlessness",
            "stages",
        ],
    ),
    "bronze_steps": (
        "wearable_events/*/steps.json",
        "json",
        ["participant_id", "timestamp", "steps"],
    ),
    "bronze_heart_rate": (
        "wearable_events/*/heart_rate.json",
        "json",
        ["participant_id", "timestamp", "heart_rate_bpm"],
    ),
}
# Lineage columns appended to every bronze table (D-006 A-16, D-011).
BRONZE_LINEAGE = {
    "extra_fields": "VARCHAR",
    "source_file": "VARCHAR",
    "source_position": "INTEGER",
    "ingested_at": "TIMESTAMP",
    "run_id": "VARCHAR",
}
MAX_JSON_FILE_BYTES = 1 << 28  # DuckDB reads each JSON file as one value
PARSE_ERRORS_SUBDIR = "_parse_errors"  # under the bronze layer (D-015 FC-02)

# --- Data quality (D-002, D-014) -------------------------------------------------------

DQ_LAYER = "dq"
WORK_SUBDIR = "_work"  # per-run DuckDB work area (D-014 DQ-01)
QUARANTINE_RATE_MAX = 0.05  # XS-05 escalation threshold (D-010 T-11)
# Quarantine checks left out of the XS-05 rate (D-026 AU-03): a stuck sensor is a known physical
# failure of one device, not a sign that the source format changed.
QUARANTINE_RATE_EXCLUDED_CHECKS = ("HR-11",)

# FS-07 text normalization (D-003 G-02, D-015).
LOWERCASE_COLUMNS = ("gender", "wear_site", "stage")
UPPERCASE_COLUMNS = ("chronotype", "participant_id", "device_id")
NOT_NORMALIZED_COLUMNS = (
    "stages",
)  # nested JSON: stage values are normalized in part 3e
WEARABLE_FILES = ("sleep", "steps", "heart_rate")  # FS-02: per participant

# --- Confirmed constants (D-003 "Confirmed constants") ---------------------------------

STUDY_START = "2026-01-08"
STUDY_END = "2026-02-04"  # inclusive
STUDY_UTC_OFFSET_HOURS = -5
EXPECTED_PARTICIPANTS = 50
EXPECTED_STUDY_DAYS = 28
MINUTES_PER_DAY = 1440
PARTICIPANT_ID_PATTERN = r"^P\d{3}$"
DEVICE_ID_PATTERN = r"^FBT-\d{4}-[0-9A-F]{8}$"
FIRMWARE_PATTERN = r"^\d+\.\d+\.\d+$"
GENDER_VALUES = ("male", "female")
CHRONOTYPE_VALUES = ("A", "B")
WEAR_SITE_VALUES = ("wrist_dominant", "wrist_nondominant")

# device_label "Fitbit Charge 5 · fw2.2.1 · SN:FBT-0001-9D79801C" (DEV-10)
DEVICE_LABEL_MODEL_RE = r"^(.*?)\s*·"
DEVICE_LABEL_FIRMWARE_RE = r"fw(\d+\.\d+\.\d+)"
DEVICE_LABEL_SERIAL_RE = r"SN:(\S+)"

# --- Thresholds set after profiling (D-010 T-01 to T-14) -------------------------------

AGE_MIN, AGE_MAX = 18, 100  # T-01, PAR-05
HEIGHT_CM_MIN, HEIGHT_CM_MAX = 100, 250  # T-02, PAR-06
MAX_HR_MIN, MAX_HR_MAX = 120, 230  # T-03, PAR-09
MAX_HR_BASE = 220  # PAR-10: max_heart_rate ≈ 220 − age + offset (dictionary)
MAX_HR_OFFSET_TOLERANCE = 40  # T-04, PAR-10

# wellness_survey.csv documented scales, inclusive (D-003 confirmed constants, G-01).
SURVEY_SCORE_RANGES = {
    "fatigue_score": (1, 5),
    "stress_score": (1, 5),
    "readiness_score": (0, 10),
    "sleep_quality_score": (1, 5),
}

# sleep.json (D-003 confirmed constants; D-010 T-05).
STAGE_VALUES = ("light", "deep", "rem", "awake")
EXPECTED_STAGE_ORDER = ("light", "deep", "rem", "light", "awake")
EXPECTED_STAGE_COUNT = 5
EFFICIENCY_PCT_MIN, EFFICIENCY_PCT_MAX = 0.0, 100.0  # SLP-10
RESTLESSNESS_MIN, RESTLESSNESS_MAX = 0.0, 1.0  # SLP-11
SLEEP_DURATION_MIN_H, SLEEP_DURATION_MAX_H = 2, 16  # T-05, SLP-08

# steps.json / heart_rate.json (D-003 confirmed constants; D-010 T-06..T-08, PF-02).
STEPS_HARD_MIN = 0  # STP-07
STEPS_HARD_MAX = 300  # T-06, STP-08 (per minute, after the PF-02 conversion)
STEPS_SOFT_MAX = 30  # STP-09
STEPS_PER_HOUR_UNIT = "steps_per_hour"  # `_unit` tag of PF-02 / STP-11
STEPS_PER_HOUR_FACTOR = 60
HR_HARD_MIN, HR_HARD_MAX = 25, 250  # T-07, HR-08
HR_SOFT_MIN, HR_SOFT_MAX = 40, 200  # HR-09
STUCK_SENSOR_MIN_RUN_MINUTES = 30  # T-08, HR-11

# --- Silver and run scope (D-004, D-006 A-17..A-20, D-011, D-014 DQ-02) -----------------

SILVER_LAYER = "silver"
MANIFEST_FILE = (
    "_manifest.json"  # publish manifest at the lake root (A-20, D-012 IG-01)
)
MANIFEST_HISTORY_SUBDIR = "_manifests"  # every published manifest, for rollback (A-20)
# One writer at a time (D-026 AU-01): a run holds this lock file at the lake root; a lock older
# than LOCK_STALE_HOURS belongs to a run that died without releasing it and is replaced.
LOCK_FILE = "_lock.json"
LOCK_STALE_HOURS = 6
LOOKBACK_DAYS = 3  # T-13: a run for date D rewrites D and the 3 days before it
RUN_RETENTION_DAYS = 30  # T-14
MIN_DAY_COVERAGE = 0.80  # T-09, STP-10 / HR-12
STEPS_DURING_SLEEP_MAX = (
    2.0  # T-10, XS-02: mean steps per minute over non-awake minutes
)

# --- Gold (D-005, D-011, D-021) --------------------------------------------------------

GOLD_LAYER = "gold"
ACTIVE_MINUTE_STEPS_THRESHOLD = 19  # T-12: active minute = steps > 19
STUDY_WEEK_DAYS = 7  # A-11: study week 1 = days 1-7 from STUDY_START
# Computed DOUBLEs are rounded so that re-runs publish identical values: parallel aggregation can
# change the last bits of a mean or standard deviation (found by the weekly snapshot check).
GOLD_DECIMALS = 6
GOLD_METRICS = (  # A-13, D-011, D-026 AU-09: weekly and cohort metrics, in column order
    "steps_total",
    "active_minutes",
    "activity_midpoint_min",
    "resting_hr",
    "total_sleep_min",
    "sleep_efficiency_pct",
    "deep_sleep_pct",
    "sleep_midpoint_min",
    "readiness_score",
    "fatigue_score",
)
