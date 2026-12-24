from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from b2side import logs
from b2side.contracts import Document, DocumentStatus
from b2side.metrics import Metrics

REPO_ROOT = Path(__file__).resolve().parents[3]
PAYER = "UA593999990000000002600100001"
PAYEE = "UA963888880000000002600900001"
BLOCKED_PAYEE = "UA863888880000000002600900666"
# Wednesday 2026-12-09 12:00 in Kyiv (UTC+2): inside business hours.
NOON_KYIV = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def make_document(
    document_id: int = 1,
    amount_minor: int = 125_050,
    status: DocumentStatus = DocumentStatus.SUBMITTED,
    payee_iban: str = PAYEE,
    purpose: str = "Оплата за зерно згідно рахунку 17",
) -> Document:
    return Document(
        id=document_id,
        payer_iban=PAYER,
        payee_iban=payee_iban,
        payee_name="ТОВ «Постачальник»",
        payee_tax_id="12345678",
        amount_minor=amount_minor,
        purpose=purpose,
        status=status,
        created_at=NOON_KYIV,
    )


@pytest.fixture
def metrics() -> Metrics:
    return Metrics.create()


@pytest.fixture
def service_log() -> Iterator[Callable[[], list[str]]]:
    """Logs the way the services do, and returns the messages so far."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    logs.configure("b2-relay", "test", "0.1.0")
    (stdout,) = root.handlers
    assert isinstance(stdout, logging.StreamHandler)
    stdout.setStream(written := io.StringIO())
    yield lambda: [json.loads(line)["message"] for line in written.getvalue().splitlines()]
    root.handlers[:] = handlers
    root.setLevel(level)
