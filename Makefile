UV        := uv run --frozen
PROFILING := analysis/0_profiling/scripts

.PHONY: setup manifest profile fetch-data ingest bronze dq run test lint

# --- Environment ----------------------------------------------------------------

# Project .venv from uv.lock (D-007 A-22).
setup:
	uv sync --frozen

# --- Analysis (not part of the pipeline) ----------------------------------------

# Re-pin the raw snapshot from S3. Run on purpose only; `profile` never calls it.
manifest:
	$(UV) python $(PROFILING)/build_manifest.py

# Run every profiling script in numeric order. Stops at the first failure.
profile:
	@set -e; for s in $(PROFILING)/[0-9][0-9]_*.py; do \
		echo "==> $$s"; \
		$(UV) python "$$s"; \
	done

# --- Pipeline (stage order: DECISIONS.md D-009) ----------------------------------------

PIPELINE := PYTHONPATH=src $(UV) python -m pipeline.cli

# Download the public study bucket into data/raw/ (D-006 A-15a, D-012 IG-04).
fetch-data:
	$(PIPELINE) fetch-data

# Stage 1: copy the source into data/lake/raw/ (D-006 A-16, D-012). SOURCE=s3://... optional.
ingest:
	$(PIPELINE) ingest $(if $(SOURCE),--source $(SOURCE))

# Stage 2: load the current raw copies into data/lake/bronze/ (D-013).
bronze:
	$(PIPELINE) bronze

# Stage 3: data-quality checks and cleaning; report under data/lake/dq/reports/ (D-014).
dq:
	$(PIPELINE) dq

# Stages 1-6 in one run. RUN_DATE=YYYY-MM-DD for a daily run (D and LOOKBACK_DAYS before it);
# START=... END=... for a range backfill (exactly START..END, D-023); otherwise a full refresh
# (D-006 A-17, A-18, D-014 DQ-02).
run:
	$(PIPELINE) run $(if $(RUN_DATE),--run-date $(RUN_DATE),$(if $(START),--start $(START) --end $(END),--full-refresh)) $(if $(SOURCE),--source $(SOURCE))

test:  # D-007 A-28
	$(UV) pytest

lint:  # D-007 A-28
	$(UV) ruff check src tests
	$(UV) ruff format --check src tests
