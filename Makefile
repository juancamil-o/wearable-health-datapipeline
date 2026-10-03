UV        := uv run --frozen
PROFILING := analysis/0_profiling/scripts

.PHONY: setup manifest profile fetch-data run test lint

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

# --- Pipeline (placeholders until implemented; order in DECISIONS.md D-009) -------

fetch-data:  # D-006 A-15a
	@echo "fetch-data: not implemented yet (D-006 A-15a)"; exit 1

run:  # D-007 A-26
	@echo "run: not implemented yet (D-009 stage order)"; exit 1

test:  # D-007 A-28
	@echo "test: not implemented yet (D-007 A-28)"; exit 1

lint:  # D-007 A-28
	@echo "lint: not implemented yet (D-007 A-28)"; exit 1
