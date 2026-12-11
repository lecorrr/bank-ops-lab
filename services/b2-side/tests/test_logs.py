from __future__ import annotations

import json
import logging

import pytest

from b2side import logs
from b2side.app import _as_check


def test_a_log_line_is_one_json_object_with_the_service_fields() -> None:
    formatter = logs.JsonFormatter("b2-worker", "prod", "0.1.0")
    record = logging.LogRecord(
        "b2side.worker", logging.INFO, __file__, 1, "document %d decided %s", (7, "ACCEPT"), None
    )
    record.document_id = 7

    entry = json.loads(formatter.format(record))

    assert entry["message"] == "document 7 decided ACCEPT"
    assert (entry["service"], entry["environment"], entry["version"], entry["level"]) == (
        "b2-worker",
        "prod",
        "0.1.0",
        "INFO",
    )
    assert entry["document_id"] == 7
    assert entry["time"].endswith("+00:00")


def test_an_exception_is_kept_in_the_same_line() -> None:
    formatter = logs.JsonFormatter("b2-relay", "test", "0.1.0")
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord(
            "x", logging.ERROR, __file__, 1, "failed", (), __import__("sys").exc_info()
        )

    line = formatter.format(record)

    assert "\n" not in line
    assert "ValueError: boom" in json.loads(line)["exception"]


def test_configure_installs_one_json_handler(capsys: pytest.CaptureFixture[str]) -> None:
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        logs.configure("b2-worker", "test", "0.1.0")
        logging.getLogger("b2side.test").info("hello")
        assert json.loads(capsys.readouterr().out.strip())["message"] == "hello"
    finally:
        root.handlers[:], level = saved
        root.setLevel(level)


async def test_a_readiness_check_wraps_a_predicate() -> None:
    assert await _as_check(lambda: True)()
    assert not await _as_check(lambda: False)()
    with pytest.raises(TypeError):
        _as_check("not callable")
