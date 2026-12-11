from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cbssim.app import create_app
from cbssim.settings import Settings
from cbssim.store import Ledger

PAYER = "UA593999990000000002600100001"
POOR_PAYER = "UA323999990000000002600100002"
BLOCKED_PAYER = "UA543999990000000002600200001"
INTERNAL_PAYEE = "UA273999990000000002600200002"
EXTERNAL_PAYEE = "UA963888880000000002600900001"
ADMIN = "admin-token-0123456789abcdef"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    accounts = tmp_path / "accounts.json"
    accounts.write_text(
        json.dumps(
            [
                {"iban": PAYER, "balance": "2500000.00"},
                {"iban": POOR_PAYER, "balance": "10.00"},
                {"iban": BLOCKED_PAYER, "balance": "500.00", "status": "BLOCKED"},
                {"iban": INTERNAL_PAYEE, "balance": "0.00"},
            ]
        )
    )
    settings = Settings(
        environment="test",
        database=tmp_path / "cbs.db",
        accounts_file=accounts,
        admin_token=ADMIN,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def posting(
    payer: str = PAYER, payee: str = EXTERNAL_PAYEE, amount_minor: int = 125_050
) -> dict[str, object]:
    return {
        "payer_iban": payer,
        "payee_iban": payee,
        "payee_name": "ТОВ «Постачальник»",
        "payee_tax_id": "12345678",
        "amount_minor": amount_minor,
        "currency": "UAH",
        "purpose": "Оплата за зерно",
    }


def post(
    client: TestClient, body: dict[str, object], key: str = "bo-test-00000001"
) -> tuple[int, dict[str, object]]:
    response = client.post("/v1/postings", json=body, headers={"Idempotency-Key": key})
    return response.status_code, response.json()


def balance(client: TestClient, iban: str) -> int:
    return int(client.get(f"/v1/accounts/{iban}").json()["balance_minor"])


def test_a_posting_moves_money_between_lab_accounts(client: TestClient) -> None:
    status, body = post(client, posting(payee=INTERNAL_PAYEE, amount_minor=100_00))

    assert (status, body["status"]) == (201, "POSTED")
    assert str(body["reference"]).startswith("CBS-")
    assert balance(client, PAYER) == 250_000_000 - 100_00
    assert balance(client, INTERNAL_PAYEE) == 100_00


def test_a_retried_posting_gets_the_first_answer_and_debits_once(client: TestClient) -> None:
    first = post(client, posting(amount_minor=500))
    second = post(client, posting(amount_minor=500))

    assert first == second
    assert balance(client, PAYER) == 250_000_000 - 500


def test_a_reused_key_with_another_request_is_refused(client: TestClient) -> None:
    post(client, posting(amount_minor=500))

    status, body = post(client, posting(amount_minor=501))

    assert status == 409
    assert "used for another request" in str(body["detail"])


@pytest.mark.parametrize(
    ("payer", "amount", "code"),
    [
        (POOR_PAYER, 1001, "AM04"),
        (BLOCKED_PAYER, 100, "AC06"),
        ("UA693888880000000002600900002", 100, "AC01"),
    ],
    ids=["insufficient-funds", "blocked", "unknown"],
)
def test_a_refusal_carries_an_iso_reason_code_and_moves_nothing(
    client: TestClient, payer: str, amount: int, code: str
) -> None:
    status, body = post(client, posting(payer=payer, amount_minor=amount))

    assert (status, body["status"], body["reason_code"]) == (422, "FAILED", code)
    assert balance(client, INTERNAL_PAYEE) == 0


@pytest.mark.parametrize(
    "changes",
    [{"currency": "EUR"}, {"amount_minor": 0}, {"payer_iban": "DE00"}, {"extra": 1}],
    ids=["currency", "zero", "iban", "unknown-field"],
)
def test_an_invalid_request_is_refused_before_touching_the_ledger(
    client: TestClient, changes: dict[str, object]
) -> None:
    status, _ = post(client, {**posting(), **changes})

    assert status == 422
    assert balance(client, PAYER) == 250_000_000


def test_a_posting_needs_an_idempotency_key(client: TestClient) -> None:
    assert client.post("/v1/postings", json=posting()).status_code == 422
    assert client.post("/v1/postings", json=posting(), headers={"Idempotency-Key": "x"}).status_code == 422


def test_faults_need_the_admin_token_and_then_fail_postings(client: TestClient) -> None:
    assert client.put("/admin/faults", json={"error_rate": 1.0}).status_code == 401
    assert (
        client.put(
            "/admin/faults", json={"error_rate": 1.0}, headers={"Authorization": "Bearer wrong"}
        ).status_code
        == 401
    )

    set_faults = client.put(
        "/admin/faults", json={"error_rate": 1.0}, headers={"Authorization": f"Bearer {ADMIN}"}
    )
    status, _ = post(client, posting())

    assert set_faults.status_code == 200
    assert status == 503
    assert "cbs_faults_injected_total 1.0" in client.get("/metrics").text


def test_health_and_unknown_accounts(client: TestClient) -> None:
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").json()["status"] == "UP"
    assert client.get(f"/v1/accounts/{EXTERNAL_PAYEE}").status_code == 404


def test_reseeding_on_restart_keeps_existing_balances(tmp_path: Path) -> None:
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([{"iban": PAYER, "balance": "100.00"}]))
    ledger = Ledger(tmp_path / "cbs.db")
    assert ledger.seed(accounts) == 1
    ledger.post("bo-test-00000009", posting(amount_minor=700))
    ledger.close()

    restarted = Ledger(tmp_path / "cbs.db")
    try:
        assert restarted.seed(accounts) == 0
        assert restarted.balance(PAYER) == (100_00 - 700, "ACTIVE")
    finally:
        restarted.close()
