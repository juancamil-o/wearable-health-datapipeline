"""
Stage 1 - ingest. Implemented.

Purpose:  Copy every source object into the immutable raw layer, partitioned by ingestion date;
          skip a copy whose MD5 matches the last ingested one (`raw.py`). Also `fetch-data`, which
          downloads the public study bucket into data/raw/ (`fetch.py`).
Inputs:   Source location: local `data/raw/` (default) or an s3:// URI (`sources.py`).
Outputs:  `data/lake/raw/ingest_date=<date>/run_id=<run_id>/<key>` + `raw_ingestion_log`
          (`data/lake/raw/_ingestion_log/run_id=<run_id>.parquet`).
Decisions: D-006 A-15, A-15a, A-16; D-012.
"""
