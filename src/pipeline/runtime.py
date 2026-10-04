"""
Run context and structured logging shared by every stage.

- `Run`: identity of one pipeline execution (`run_id`, start time). The `run_id` format is
  `YYYYMMDDTHHMMSSZ-<8 hex>` (DECISIONS.md D-012).
- `get_logger`: JSON-lines logs on stderr, every record carrying the `run_id`
  (DECISIONS.md D-007 A-29).
"""

import json
import logging
import secrets
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime


@dataclass(frozen=True)
class Run:
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    run_id: str = ""

    def __post_init__(self) -> None:
        if not self.run_id:
            stamp = self.started_at.strftime("%Y%m%dT%H%M%SZ")
            object.__setattr__(self, "run_id", f"{stamp}-{secrets.token_hex(4)}")

    @property
    def ingest_date(self) -> date:
        """UTC date of the run start (D-012)."""
        return self.started_at.date()


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}))
        return json.dumps(payload, default=str)


class _RunAdapter(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        fields = {"run_id": self.extra["run_id"], **kwargs.pop("fields", {})}
        kwargs["extra"] = {"fields": fields}
        return msg, kwargs


def get_logger(name: str, run: Run) -> logging.LoggerAdapter:
    """Logger whose records are JSON lines with the run's `run_id`.
    Extra key/values go in `fields=`: `log.info("copied", fields={"key": k})`."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return _RunAdapter(logger, {"run_id": run.run_id})
