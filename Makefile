UV        := uv run --frozen
PROFILING := analysis/0_profiling/scripts

.PHONY: setup manifest profile

# Project .venv from uv.lock (D-007 A-22).
setup:
	uv sync --frozen

# Re-pin the raw snapshot from S3. Run on purpose only; `profile` never calls it.
manifest:
	$(UV) python $(PROFILING)/build_manifest.py

# Run every profiling script in numeric order. Stops at the first failure.
profile:
	@set -e; for s in $(PROFILING)/[0-9][0-9]_*.py; do \
		echo "==> $$s"; \
		$(UV) python "$$s"; \
	done
