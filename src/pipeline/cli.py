"""
Command-line entry point: `python -m pipeline.cli <command>` (run through `make`).

Implemented:
  fetch-data            download the public study bucket into data/raw/ (D-006 A-15a)
  ingest [--source S]   stage 1: copy the source into the raw layer (D-006 A-16, D-012);
                        S is a local directory (default data/raw/) or an s3:// URI
  bronze                stage 2: load the current raw copies into bronze (D-013)
  dq                    stage 3: data-quality checks and cleaning (D-014); exit 1 on ERROR
  run (--run-date D | --full-refresh | --start S --end E) [--until STAGE] [--source S]
                        stages 1-6 in one run with one DQ report (D-009 order:
                        ingest … gold, output invariants, publish).
                        --start / --end: range backfill of exactly S..E in one run (D-023).
  rollback RUN_ID       make the manifest published by RUN_ID current again (D-006 A-20);
                        refused if any partition it references is gone (D-026 AU-10)
  unlock                remove the lake lock left by a run that died (D-026 AU-01)
  query FILE            run a SQL file against the published tables (one view per table)

Commands that write the lake (ingest, bronze, dq, run, rollback) hold the lake lock: a second
writer fails at once with exit code 1 (D-026 AU-01).
"""

import argparse
import sys
from datetime import date
from pathlib import Path

import duckdb

from pipeline.bronze.load import run_bronze
from pipeline.config import LAKE_DIR, RAW_MANIFEST_PATH, SOURCE_DIR, SOURCE_S3_URI
from pipeline.dq.context import DQError
from pipeline.dq.stage import run_dq
from pipeline.gold.build import SchemaChanged
from pipeline.ingest.fetch import fetch
from pipeline.ingest.raw import ingest
from pipeline.ingest.sources import S3PublicSource, make_source
from pipeline.lake.catalog import create_views
from pipeline.lake.lock import LockHeld, run_lock, unlock
from pipeline.publish.manifest import PublishConflict, RollbackError, rollback
from pipeline.run import STAGES, run_pipeline
from pipeline.runtime import Run, get_logger


def markdown_table(rel: duckdb.DuckDBPyRelation) -> str:
    rows = [[("" if v is None else str(v)) for v in r] for r in rel.fetchall()]
    lines = ["| " + " | ".join(rel.columns) + " |", "|" + "---|" * len(rel.columns)]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rows])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    p_fetch = sub.add_parser(
        "fetch-data", help="download the study bucket into data/raw/"
    )
    p_fetch.add_argument("--source", default=SOURCE_S3_URI)
    p_fetch.add_argument("--dest", type=Path, default=SOURCE_DIR)
    p_ingest = sub.add_parser(
        "ingest", help="stage 1: copy the source into the raw layer"
    )
    p_ingest.add_argument("--source", default=str(SOURCE_DIR))
    p_ingest.add_argument("--lake", type=Path, default=LAKE_DIR)
    p_bronze = sub.add_parser("bronze", help="stage 2: load raw copies into bronze")
    p_bronze.add_argument("--lake", type=Path, default=LAKE_DIR)
    p_dq = sub.add_parser("dq", help="stage 3: data-quality checks and cleaning")
    p_dq.add_argument("--lake", type=Path, default=LAKE_DIR)
    p_run = sub.add_parser("run", help="run stages 1-6 in one run")
    p_run.add_argument("--source", default=str(SOURCE_DIR))
    p_run.add_argument("--lake", type=Path, default=LAKE_DIR)
    window = p_run.add_mutually_exclusive_group(required=True)
    window.add_argument("--run-date", type=date.fromisoformat)
    window.add_argument("--full-refresh", action="store_true")
    window.add_argument("--start", type=date.fromisoformat)
    p_run.add_argument("--end", type=date.fromisoformat)
    p_run.add_argument("--until", choices=STAGES, default=STAGES[-1])
    p_rollback = sub.add_parser(
        "rollback", help="restore a previously published manifest"
    )
    p_rollback.add_argument("run_id")
    p_rollback.add_argument("--lake", type=Path, default=LAKE_DIR)
    p_unlock = sub.add_parser("unlock", help="remove a lake lock left by a dead run")
    p_unlock.add_argument("--lake", type=Path, default=LAKE_DIR)
    p_query = sub.add_parser(
        "query", help="run a SQL file against the published tables"
    )
    p_query.add_argument("sql_file", type=Path)
    p_query.add_argument("--lake", type=Path, default=LAKE_DIR)
    args = parser.parse_args(argv)
    if args.command == "run" and (args.start is None) != (args.end is None):
        parser.error("--start and --end go together")

    run = Run()
    log = get_logger(f"pipeline.{args.command}", run)
    if args.command == "fetch-data":
        fetch(S3PublicSource(args.source), args.dest, RAW_MANIFEST_PATH, log)
    elif args.command == "query":
        con = duckdb.connect()
        create_views(con, args.lake)
        print(markdown_table(con.sql(args.sql_file.read_text(encoding="utf-8"))))
    elif args.command == "unlock":
        log.info("lock removed", fields={"held": unlock(args.lake)})
    else:
        try:
            with run_lock(args.lake, run, log):
                _write_command(args, run, log)
        except (DQError, LockHeld, PublishConflict, RollbackError, SchemaChanged) as e:
            log.error("run failed: nothing is published", fields={"reason": str(e)})
            return 1
    return 0


def _write_command(args, run: Run, log) -> None:
    """The commands that write the lake; the caller holds the lake lock."""
    if args.command == "ingest":
        ingest(make_source(args.source), args.lake, run, log)
    elif args.command == "bronze":
        run_bronze(args.lake, run, log)
    elif args.command == "dq":
        run_dq(args.lake, run, log)
    elif args.command == "run":
        run_pipeline(
            make_source(args.source),
            args.lake,
            run,
            log,
            run_date=args.run_date,
            full_refresh=args.full_refresh,
            backfill=(args.start, args.end) if args.start else None,
            until=args.until,
        )
    elif args.command == "rollback":
        rollback(args.lake, args.run_id)
        log.info("rolled back", fields={"manifest_of": args.run_id})


if __name__ == "__main__":
    sys.exit(main())
