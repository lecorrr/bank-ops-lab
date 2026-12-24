from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from b2side.cbs_client import CbsClient
from b2side.contracts import Direction, Posting
from b2side.errors import CbsContractError, CbsUnavailableError
from tests.conftest import PAYEE, PAYER, make_document


def client_answering(
    status: int, body: object = None, error: Exception | None = None
) -> tuple[CbsClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if error is not None:
            raise error
        return httpx.Response(status, json=body)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://cbs-sim:8080")
    return CbsClient(http, "prod"), seen


async def test_a_posted_answer_carries_the_reference_and_the_request_is_idempotent() -> None:
    client, seen = client_answering(201, {"status": "POSTED", "reference": "CBS-000042"})

    posting = await client.post(make_document(42, amount_minor=125_050))

    assert posting == Posting(posted=True, reference="CBS-000042", reason=None)
    request = seen[0]
    assert request.url.path == "/v1/postings"
    assert request.headers["Idempotency-Key"] == "bo-prod-42"
    assert json.loads(request.content)["amount_minor"] == 125_050


async def test_a_refusal_carries_the_reason_code() -> None:
    client, _ = client_answering(
        422, {"status": "FAILED", "reason_code": "AM04", "reason": "insufficient funds"}
    )

    assert await client.post(make_document()) == Posting(
        posted=False, reference=None, reason="AM04 insufficient funds"
    )


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_overload_and_server_errors_are_transient(status: int) -> None:
    client, _ = client_answering(status, {"detail": "busy"})

    with pytest.raises(CbsUnavailableError, match=str(status)):
        await client.post(make_document())


@pytest.mark.parametrize(
    "error", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")], ids=["connect", "timeout"]
)
async def test_network_failures_are_transient(error: Exception) -> None:
    client, _ = client_answering(0, error=error)

    with pytest.raises(CbsUnavailableError, match="unreachable"):
        await client.post(make_document())


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (409, {"detail": "idempotency key reused with a different payload"}),
        (400, {"detail": "bad request"}),
        (201, {"status": "POSTED"}),
        (422, {"status": "FAILED", "reason_code": "lower", "reason": "x"}),
    ],
    ids=["key-reused", "bad-request", "posted-without-reference", "malformed-refusal"],
)
async def test_answers_outside_the_contract_are_permanent(status: int, body: object) -> None:
    client, _ = client_answering(status, body)

    with pytest.raises(CbsContractError):
        await client.post(make_document())


DAY = date(2026, 12, 9)
ENTRY = {
    "reference": "CBS-00000015",
    "direction": "DBIT",
    "amount_minor": 500,
    "counterparty_iban": PAYEE,
    "counterparty_name": "ТОВ «Постачальник»",
    "counterparty_tax_id": "12345678",
    "purpose": "Оплата за зерно",
    "booked_at": "2026-12-09T07:30:00.000000+00:00",
}
STATEMENT = {
    "iban": PAYER,
    "day": "2026-12-09",
    "currency": "UAH",
    "opening_minor": 1500,
    "closing_minor": 1000,
    "entries": [ENTRY],
}


async def test_a_statement_is_asked_for_by_account_and_day() -> None:
    client, seen = client_answering(200, STATEMENT)

    statement = await client.statement(PAYER, DAY)

    assert seen[0].url.path == f"/v1/accounts/{PAYER}/statements/2026-12-09"
    assert (statement.iban, statement.day) == (PAYER, DAY)
    assert (statement.opening_minor, statement.closing_minor) == (1500, 1000)
    (entry,) = statement.entries
    assert (entry.reference, entry.direction, entry.amount_minor) == ("CBS-00000015", Direction.DEBIT, 500)


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_a_statement_can_be_asked_for_again_after_an_outage(status: int) -> None:
    client, _ = client_answering(status, {"detail": "busy"})

    with pytest.raises(CbsUnavailableError, match=str(status)):
        await client.statement(PAYER, DAY)


async def test_an_unreachable_core_banking_system_has_no_statements() -> None:
    client, _ = client_answering(200, error=httpx.ConnectError("refused"))

    with pytest.raises(CbsUnavailableError, match="unreachable for a statement of 2026-12-09"):
        await client.statement(PAYER, DAY)


@pytest.mark.parametrize(
    ("status", "body", "problem"),
    [
        (404, {"detail": "no such account on that day"}, "answered 404"),
        (409, {"detail": "2026-12-09 is not over yet"}, "answered 409"),
        (200, {**STATEMENT, "closing_minor": 1001}, "does not add up"),
        (200, {**STATEMENT, "iban": PAYEE}, "another statement"),
        (200, {**STATEMENT, "day": "2026-12-08"}, "another statement"),
        (200, {**STATEMENT, "currency": "EUR"}, "breaks the contract"),
        (
            200,
            {**STATEMENT, "entries": [{**ENTRY, "booked_at": "2026-12-09T07:30:00"}]},
            "breaks the contract",
        ),
    ],
    ids=["unknown", "not-over", "sum", "other-account", "other-day", "currency", "time-without-zone"],
)
async def test_a_statement_that_cannot_be_right_is_not_passed_on(
    status: int, body: dict[str, object], problem: str
) -> None:
    client, _ = client_answering(status, body)

    with pytest.raises(CbsContractError, match=problem):
        await client.statement(PAYER, DAY)
