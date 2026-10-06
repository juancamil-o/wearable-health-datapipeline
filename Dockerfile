# One image that runs the pipeline locally and on ECS Fargate (DECISIONS.md D-007 A-26, A-30; D-024).
#
#   runtime (`--target runtime`): the pipeline CLI, runtime dependencies only, non-root user.
#                             Data lives in a mounted /app/data (`make docker-run`).
#   test:                     runtime + dev tools + tests; its default command runs pytest (CI).
#
# DuckDB's httpfs extension is not installed: nothing uses it (S3 is read with the standard
# library, D-012 IG-04), see D-024.

FROM python:3.12-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.7.21 /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY sql ./sql
RUN useradd --create-home --uid 1000 pipeline && mkdir -p /app/data && chown pipeline /app/data
USER pipeline
ENTRYPOINT ["python", "-m", "pipeline.cli"]
CMD ["run", "--full-refresh"]

FROM runtime AS test
USER root
RUN uv sync --frozen --no-install-project
COPY tests ./tests
COPY analysis/1_data_quality/Checks.md ./analysis/1_data_quality/Checks.md
USER pipeline
ENTRYPOINT []
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
