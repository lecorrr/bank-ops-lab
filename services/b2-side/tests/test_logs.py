from __future__ import annotations

import json
import logging
from collections.abc import Callable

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


def test_the_services_log_has_one_line_per_event(service_log: Callable[[], list[str]]) -> None:
    logging.getLogger("b2side.test").info("hello")

    assert service_log() == ["hello"]


def test_of_the_library_only_a_blocked_connection_is_news(service_log: Callable[[], list[str]]) -> None:
    library = logging.getLogger("aiormq.connection")
    library.warning("Connection attempt to %r failed", "rabbit1")
    library.warning("Connection %r was blocked by: %r", "rabbit1", "low on disk")
    library.error("Unexpected frame %r", "x")

    assert service_log() == ["Connection 'rabbit1' was blocked by: 'low on disk'", "Unexpected frame 'x'"]


async def test_a_readiness_check_wraps_a_predicate() -> None:
    assert await _as_check(lambda: True)()
    assert not await _as_check(lambda: False)()
    with pytest.raises(TypeError):
        _as_check("not callable")
