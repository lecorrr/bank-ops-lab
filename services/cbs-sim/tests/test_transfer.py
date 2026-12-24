from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from cbssim.cli import main
from cbssim.store import Ledger
from cbssim.transfer import NotALedgerError, dump, load

PAYER = "UA593999990000000002600100001"


def ledger_with(path: Path, balance: str) -> Ledger:
    accounts = path.with_suffix(".json")
    accounts.write_text(json.dumps([{"iban": PAYER, "balance": balance}]))
    ledger = Ledger(path)
    ledger.seed(accounts)
    return ledger


def pay(ledger: Ledger, key: str) -> None:
    ledger.post(
        key,
        {
            "payer_iban": PAYER,
            "payee_iban": "UA963888880000000002600900001",
            "payee_name": "ТОВ «Постачальник»",
            "payee_tax_id": "12345678",
            "amount_minor": 2_500,
            "purpose": "Оплата",
        },
    )


def test_a_running_ledger_comes_back_as_it_was_dumped(tmp_path: Path) -> None:
    ledger = ledger_with(tmp_path / "ledger.db", "100.00")
    pay(ledger, "bo-test-1")
    content = dump(tmp_path / "ledger.db")
    pay(ledger, "bo-test-2")
    assert ledger.balance(PAYER) == (5_000, "ACTIVE")

    load(tmp_path / "ledger.db", content)

    assert ledger.balance(PAYER) == (7_500, "ACTIVE")
    pay(ledger, "bo-test-1")  # known since before the dump, so it moves nothing
    assert ledger.balance(PAYER) == (7_500, "ACTIVE")
    pay(ledger, "bo-test-2")
    assert ledger.balance(PAYER) == (5_000, "ACTIVE")
    ledger.close()


def test_a_dump_moves_into_a_new_ledger(tmp_path: Path) -> None:
    ledger = ledger_with(tmp_path / "old.db", "100.00")
    pay(ledger, "bo-test-1")
    ledger.close()
    new = ledger_with(tmp_path / "new.db", "0.00")

    load(tmp_path / "new.db", dump(tmp_path / "old.db"))

    assert new.balance(PAYER) == (7_500, "ACTIVE")
    new.close()


@pytest.mark.parametrize("content", [b"", b"not a ledger", b"SQLite format 3\x00" + b"\x00" * 4096])
def test_what_is_no_ledger_changes_nothing(tmp_path: Path, content: bytes) -> None:
    ledger = ledger_with(tmp_path / "ledger.db", "100.00")

    with pytest.raises(NotALedgerError):
        load(tmp_path / "ledger.db", content)

    assert ledger.balance(PAYER) == (10_000, "ACTIVE")
    ledger.close()


def test_the_command_line_dumps_and_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    ledger = ledger_with(tmp_path / "ledger.db", "100.00")
    monkeypatch.setenv("CBS_DATABASE", str(tmp_path / "ledger.db"))

    assert main(["dump"]) == 0
    content = capsysbinary.readouterr().out
    pay(ledger, "bo-test-1")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(content)))
    assert main(["load"]) == 0
    assert ledger.balance(PAYER) == (10_000, "ACTIVE")

    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"something else")))
    assert main(["load"]) == 1
    assert b"no SQLite database" in capsysbinary.readouterr().err
    ledger.close()
