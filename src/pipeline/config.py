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
