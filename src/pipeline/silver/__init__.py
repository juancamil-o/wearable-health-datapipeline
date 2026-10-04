"""
Stage 4 - silver. Implemented.

Purpose:  Typed relational model of D-011 built from the stage-3 outputs; coverage and
          cross-source checks; Parquet partitions per study_date staged for publishing.
Inputs:   The run's work database (`c_*` tables from stage 3).
Outputs:  `data/lake/silver/<table>/[study_date=<d>/]run_id=<id>/part.parquet`.
Decisions: D-004, D-011, D-003 SL-09, D-010 PF-03 / PF-04, D-014 DQ-02, D-020.
"""
