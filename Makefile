UV        := uv run --frozen
PROFILING := analysis/0_profiling/scripts

.PHONY: setup manifest profile audit fetch-data ingest bronze dq run query unlock test lint docker-build docker-run docker-query docker-test

# --- Environment ----------------------------------------------------------------

# Project .venv from uv.lock (D-007 A-22).
setup:
	uv sync --frozen

# --- Analysis (not part of the pipeline) ----------------------------------------

# Re-pin the raw snapshot from S3. Run on purpose only; `profile` never calls it.
manifest:
	$(UV) python $(PROFILING)/build_manifest.py

# Re-measure the audit findings on the current lake (analysis only; after `make run`).
audit:
	PYTHONPATH=src $(UV) python analysis/3_audit/scripts/measure.py

# Run every profiling script in numeric order. Stops at the first failure.
profile:
	@set -e; for s in $(PROFILING)/[0-9][0-9]_*.py; do \
		echo "==> $$s"; \
		$(UV) python "$$s"; \
	done

# --- Pipeline (stage order: DECISIONS.md D-009) ----------------------------------------

PIPELINE := PYTHONPATH=src $(UV) python -m pipeline.cli
# Run window of `run` / `docker-run`: RUN_DATE, START + END, or a full refresh.
RUN_ARGS = $(if $(RUN_DATE),--run-date $(RUN_DATE),$(if $(START),--start $(START) --end $(END),--full-refresh)) $(if $(SOURCE),--source $(SOURCE))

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
	$(PIPELINE) run $(RUN_ARGS)

# Deliverable query (D-005 A-12, A-13, D-026 AU-09) against the published gold tables;
# QUERY=<file> for another.
QUERY_FILE = $(or $(QUERY),sql/gold/chronotype_comparison.sql)
query:
	@$(PIPELINE) query $(QUERY_FILE)

# Remove the lake lock left by a run that died (D-026 AU-01; a lock older than LOCK_STALE_HOURS
# is replaced automatically).
unlock:
	$(PIPELINE) unlock

test:  # D-007 A-28
	$(UV) pytest

lint:  # D-007 A-28
	$(UV) ruff check src tests
	$(UV) ruff format --check src tests

# --- Container (D-007 A-26, D-024) -------------------------------------------------------

IMAGE := wearable-health-pipeline

docker-build:
	docker build --target runtime -t $(IMAGE) .

# Same arguments as `make run`; ./data is mounted, so the lake stays on the host. Runs as the host
# user so the files it writes are yours.
docker-run: docker-build
	docker run --rm --user $$(id -u):$$(id -g) -v "$(CURDIR)/data:/app/data" $(IMAGE) run $(RUN_ARGS)

# The deliverable query in the container, against the lake in ./data (no local Python needed).
docker-query: docker-build
	@docker run --rm --user $$(id -u):$$(id -g) -v "$(CURDIR)/data:/app/data" $(IMAGE) query $(QUERY_FILE)

# The test image: pytest inside the container (what CI runs).
docker-test:
	docker build --target test -t $(IMAGE):test .
	docker run --rm $(IMAGE):test
