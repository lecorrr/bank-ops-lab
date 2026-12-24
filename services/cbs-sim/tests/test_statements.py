from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cbssim import store
from cbssim.store import DayNotOverError, Ledger
from tests.test_api import EXTERNAL_PAYEE, INTERNAL_PAYEE, PAYER, POOR_PAYER, posting

DAY = date(2026, 12, 9)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock(datetime(2026, 12, 8, 12, 0, tzinfo=UTC))


@pytest.fixture
def ledger(tmp_path: Path, clock: Clock) -> Iterator[Ledger]:
    accounts = tmp_path / "accounts.json"
    accounts.write_text(
        json.dumps(
            [
                {"iban": PAYER, "balance": "1000.00"},
                {"iban": POOR_PAYER, "balance": "1.00"},
                {"iban": INTERNAL_PAYEE, "balance": "0.00"},
            ]
        )
    )
    opened = Ledger(tmp_path / "cbs.db", clock)
    opened.seed(accounts)
    yield opened
    opened.close()


@pytest.fixture
def pay(ledger: Ledger, clock: Clock) -> Callable[..., str]:
    count = iter(range(1, 100))

    def pay(at: datetime, amount_minor: int, payer: str = PAYER, payee: str = EXTERNAL_PAYEE) -> str:
        clock.now = at
        answer = ledger.post(f"bo-test-{next(count):08d}", posting(payer, payee, amount_minor))
        return answer.body.get("reference", answer.body["status"])

    return pay


def test_a_statement_covers_a_day_in_kyiv(ledger: Ledger, clock: Clock, pay: Callable[..., str]) -> None:
    pay(datetime(2026, 12, 8, 21, 59, 59, 999_999, tzinfo=UTC), 100)
    first = pay(datetime(2026, 12, 8, 22, 0, tzinfo=UTC), 2_00)
    last = pay(datetime(2026, 12, 9, 21, 59, 59, tzinfo=UTC), 3_00)
    pay(datetime(2026, 12, 9, 22, 0, tzinfo=UTC), 4_00)

    statement = ledger.statement(PAYER, DAY)

    assert statement is not None
    assert [entry.reference for entry in statement.entries] == [first, last]
    assert (statement.opening_minor, statement.closing_minor) == (1000_00 - 1_00, 1000_00 - 6_00)


def test_the_day_on_which_the_clocks_go_back_has_25_hours(ledger: Ledger, pay: Callable[..., str]) -> None:
    pay(datetime(2027, 10, 30, 21, 0, tzinfo=UTC), 1_00)
    pay(datetime(2027, 10, 31, 21, 59, tzinfo=UTC), 1_00)
    pay(datetime(2027, 10, 31, 22, 0, tzinfo=UTC), 1_00)

    statement = ledger.statement(PAYER, date(2027, 10, 31))

    assert statement is not None
    assert len(statement.entries) == 2


def test_both_accounts_of_the_bank_have_the_entry(
    ledger: Ledger, clock: Clock, pay: Callable[..., str]
) -> None:
    reference = pay(datetime(2026, 12, 9, 8, 0, tzinfo=UTC), 250_00, payee=INTERNAL_PAYEE)
    clock.now += timedelta(days=1)

    debited, credited = ledger.statement(PAYER, DAY), ledger.statement(INTERNAL_PAYEE, DAY)

    assert debited is not None
    assert credited is not None
    (debit,), (credit,) = debited.entries, credited.entries
    assert (debit.reference, debit.direction, debit.counterparty_iban) == (reference, "DBIT", INTERNAL_PAYEE)
    assert (credit.reference, credit.direction, credit.counterparty_iban) == (reference, "CRDT", PAYER)
    assert (debit.counterparty_name, credit.counterparty_name) == ("ТОВ «Постачальник»", None)
    assert (credited.opening_minor, credited.closing_minor) == (0, 250_00)


def test_a_refused_posting_leaves_no_entry(ledger: Ledger, clock: Clock, pay: Callable[..., str]) -> None:
    assert pay(datetime(2026, 12, 9, 8, 0, tzinfo=UTC), 2_00, payer=POOR_PAYER) == "FAILED"
    clock.now += timedelta(days=1)

    statement = ledger.statement(POOR_PAYER, DAY)

    assert statement == store.Statement(opening_minor=1_00, closing_minor=1_00, entries=())


def test_there_is_no_statement_before_the_day_is_over(ledger: Ledger, clock: Clock) -> None:
    clock.now = datetime(2026, 12, 9, 21, 59, 59, tzinfo=UTC)
    with pytest.raises(DayNotOverError, match="2026-12-09"):
        ledger.statement(PAYER, DAY)

    clock.now = datetime(2026, 12, 9, 22, 0, tzinfo=UTC)
    assert ledger.statement(PAYER, DAY) is not None


def test_the_bank_has_no_statement_of_an_account_that_it_did_not_have(ledger: Ledger, clock: Clock) -> None:
    clock.now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

    assert ledger.statement(EXTERNAL_PAYEE, DAY) is None
    assert ledger.statement(PAYER, date(2026, 12, 7)) is None
    assert ledger.statement(PAYER, date(2026, 12, 8)) is not None


def test_a_ledger_without_entries_gets_them_from_its_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "old.db"
    with monkeypatch.context() as patch:
        patch.setattr(store, "_MIGRATIONS", store._MIGRATIONS[:1])
        Ledger(path).close()
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO accounts VALUES (?, 50000, 'ACTIVE')", (PAYER,))
    connection.close()

    tomorrow = Clock(datetime.now(tz=UTC) + timedelta(days=2))
    ledger = Ledger(path, tomorrow)
    try:
        today = datetime.now(tz=store.BANK_ZONE).date()
        assert ledger.balance(PAYER) == (500_00, "ACTIVE")
        assert ledger.statement(PAYER, today) == store.Statement(500_00, 500_00, ())
        assert ledger.statement(PAYER, today - timedelta(days=1)) is None
    finally:
        ledger.close()


def test_the_api_answers_with_a_statement_or_says_why_there_is_none(client: TestClient) -> None:
    today = datetime.now(tz=store.BANK_ZONE).date()

    assert client.get(f"/v1/accounts/{PAYER}/statements/{today}").status_code == 409
    assert client.get(f"/v1/accounts/{PAYER}/statements/{today - timedelta(days=1)}").status_code == 404
    assert client.get(f"/v1/accounts/{PAYER}/statements/yesterday").status_code == 422


def test_the_api_passes_the_whole_statement_on(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = store.Entry(
        "CBS-00000001", "DBIT", 5_00, EXTERNAL_PAYEE, "ТОВ", "12345678", "за зерно", "2026-12-09T08:00"
    )
    monkeypatch.setattr(Ledger, "statement", lambda *_: store.Statement(10_00, 5_00, (entry,)))

    body = client.get(f"/v1/accounts/{PAYER}/statements/{DAY}").json()

    assert body == {
        "iban": PAYER,
        "day": "2026-12-09",
        "currency": "UAH",
        "opening_minor": 10_00,
        "closing_minor": 5_00,
        "entries": [
            {
                "reference": "CBS-00000001",
                "direction": "DBIT",
                "amount_minor": 5_00,
                "counterparty_iban": EXTERNAL_PAYEE,
                "counterparty_name": "ТОВ",
                "counterparty_tax_id": "12345678",
                "purpose": "за зерно",
                "booked_at": "2026-12-09T08:00",
            }
        ],
    }
