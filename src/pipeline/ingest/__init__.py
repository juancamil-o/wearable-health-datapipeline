"""
Stage 1 - ingest. PLACEHOLDER: not implemented yet.

Purpose:  Copy the source files into immutable raw storage, partitioned by ingestion date; skip a copy whose checksum matches the last ingested one.
Inputs:   Source location: local `data/raw/` (default) or S3 URI.
Outputs:  Raw file copies + checksums.
Decisions: D-006 A-15, A-15a, A-16 (and its consequence on checksums)
"""
