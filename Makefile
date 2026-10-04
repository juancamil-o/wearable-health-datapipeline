UV        := uv run --frozen
PROFILING := analysis/0_profiling/scripts

.PHONY: setup manifest profile fetch-data ingest bronze run test lint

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

run:  # D-007 A-26; stages 3-6 not implemented yet
	@echo "run: not implemented yet (stages 1-2: 'make ingest bronze')"; exit 1

test:  # D-007 A-28
	$(UV) pytest

lint:  # D-007 A-28
	$(UV) ruff check src tests
	$(UV) ruff format --check src tests
