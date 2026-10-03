"""
Command-line entry point. PLACEHOLDER: not implemented yet.

Planned interface (D-006 A-17, A-18):
  --run-date D        reprocess and overwrite partition D (plus LOOKBACK_DAYS)
  --full-refresh      rebuild everything
  --start / --end     backfill a date range
Runs stages 1-6 in the order of DECISIONS.md D-009.
"""


def main() -> None:
    raise NotImplementedError("Pipeline not implemented yet; see DECISIONS.md D-009.")


if __name__ == "__main__":
    main()
