"""
Stage 6 - publish (DECISIONS.md D-006 A-20, D-005 A-08a, D-014 DQ-01, D-022).

Purpose:  Atomic publish: partitions are written to run-specific paths by stages 4-5; publishing
          replaces the single manifest that maps every table partition to its current version.
          Retention of unreferenced versions and of work databases.
Inputs:   The run's catalog (published manifest + staged partitions), after the output
          invariants passed.
Outputs:  `data/lake/_manifest.json`, `data/lake/_manifests/run_id=<id>.json` (rollback).
"""
