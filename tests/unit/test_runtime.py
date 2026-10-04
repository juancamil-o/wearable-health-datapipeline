import json
import logging
import re

from pipeline.runtime import Run, get_logger


def test_run_id_has_utc_timestamp_and_random_suffix():
    a, b = Run(), Run()
    assert re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", a.run_id)
    assert a.run_id != b.run_id
    assert a.ingest_date == a.started_at.date()


def test_logs_are_json_lines_carrying_run_id_and_fields(capsys):
    run = Run()
    logging.getLogger("pipeline.json").handlers.clear()
    get_logger("pipeline.json", run).info("copied", fields={"source_key": "a.csv"})
    record = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert record["msg"] == "copied"
    assert record["run_id"] == run.run_id
    assert record["source_key"] == "a.csv"
    assert record["level"] == "INFO"
