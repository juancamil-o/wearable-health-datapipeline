"""
Pipeline configuration.

Every threshold and constant lives here, never hardcoded (CLAUDE.md). Values are added as the
stages that use them are implemented. Still to come, from DECISIONS.md: D-003 "Confirmed
constants" and D-010 T-01 to T-14 (thresholds, LOOKBACK_DAYS, RUN_RETENTION_DAYS).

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

# FS-07 text normalization (D-003 G-02, D-015).
LOWERCASE_COLUMNS = ("gender", "wear_site", "stage")
UPPERCASE_COLUMNS = ("chronotype", "participant_id", "device_id")
NOT_NORMALIZED_COLUMNS = (
    "stages",
)  # nested JSON: stage values are normalized in part 3e
WEARABLE_FILES = ("sleep", "steps", "heart_rate")  # FS-02: per participant
