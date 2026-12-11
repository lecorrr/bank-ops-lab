from __future__ import annotations

import json

import httpx
import pytest

from b2side.cbs_client import CbsClient
from b2side.contracts import Posting
from b2side.errors import CbsContractError, CbsUnavailableError
from tests.conftest import make_document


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
