"""
Command-line entry point: `python -m pipeline.cli <command>` (run through `make`).

Implemented:
  fetch-data            download the public study bucket into data/raw/ (D-006 A-15a)
  ingest [--source S]   stage 1: copy the source into the raw layer (D-006 A-16, D-012);
                        S is a local directory (default data/raw/) or an s3:// URI
  bronze                stage 2: load the current raw copies into bronze (D-013)
  dq                    stage 3: data-quality checks and cleaning (D-014); exit 1 on ERROR
Planned (D-006 A-17, A-18): `run` with --run-date / --full-refresh / --start --end, running
stages 1-6 in the order of DECISIONS.md D-009.
"""

import argparse
import sys
from pathlib import Path

from pipeline.bronze.load import run_bronze
from pipeline.config import LAKE_DIR, RAW_MANIFEST_PATH, SOURCE_DIR, SOURCE_S3_URI
from pipeline.dq.context import DQError
from pipeline.dq.stage import run_dq
from pipeline.ingest.fetch import fetch
from pipeline.ingest.raw import ingest
from pipeline.ingest.sources import S3PublicSource, make_source
from pipeline.runtime import Run, get_logger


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
    sub.add_parser("run", help="run the whole pipeline (not implemented yet)")
    args = parser.parse_args(argv)

    run = Run()
    log = get_logger(f"pipeline.{args.command}", run)
    if args.command == "fetch-data":
        fetch(S3PublicSource(args.source), args.dest, RAW_MANIFEST_PATH, log)
    elif args.command == "ingest":
        ingest(make_source(args.source), args.lake, run, log)
    elif args.command == "bronze":
        run_bronze(args.lake, run, log)
    elif args.command == "dq":
        try:
            run_dq(args.lake, run, log)
        except DQError as e:
            log.error("run failed: nothing is published", fields={"reason": str(e)})
            return 1
    else:
        log.error("not implemented yet; see DECISIONS.md D-009 for the stage order")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
