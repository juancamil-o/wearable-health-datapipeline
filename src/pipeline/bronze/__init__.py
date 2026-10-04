"""
Stage 2 - bronze. Implemented.

Purpose:  Load the current raw copy of every contract file into a bronze table with the values as
          text, `extra_fields` for undocumented content, and lineage (`load.py`).
Inputs:   `data/lake/raw/` + `raw_ingestion_log` (latest ingest run).
Outputs:  `data/lake/bronze/<table>/<raw path>.parquet`, one partition per raw copy, reused while the
          raw copy is current.
Decisions: D-006 A-16; D-011 "Bronze"; D-013.
"""
