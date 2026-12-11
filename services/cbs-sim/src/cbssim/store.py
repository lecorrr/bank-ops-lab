"""The simulator's ledger in SQLite: accounts with balances and every posting answer, keyed by
the caller's idempotency key so a retried request gets the first answer back."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

#: Schema versions, applied in order and recorded in PRAGMA user_version.
_MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE accounts (
        iban           TEXT PRIMARY KEY CHECK (iban GLOB 'UA[0-9]*' AND length(iban) = 29),
        balance_minor  INTEGER NOT NULL CHECK (balance_minor >= 0),
        status         TEXT NOT NULL CHECK (status IN ('ACTIVE', 'BLOCKED', 'CLOSED'))
    );
    CREATE TABLE postings (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        idempotency_key  TEXT NOT NULL UNIQUE,
        request_sha256   TEXT NOT NULL,
        http_status      INTEGER NOT NULL,
        answer           TEXT NOT NULL,
        created_at       TEXT NOT NULL
    );
    """,
)


class SeedAccount(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    iban: str = Field(pattern=r"^UA\d{27}$")
    balance: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    status: Literal["ACTIVE", "BLOCKED", "CLOSED"] = "ACTIVE"


_SEED = TypeAdapter(list[SeedAccount])


@dataclass(frozen=True)
class Answer:
    http_status: int
    body: dict[str, str]


class KeyReusedError(Exception):
    """The idempotency key was used before for a different request."""


class Ledger:
    def __init__(self, path: Path) -> None:
        self._connection = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.Lock()
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            (version,) = self._connection.execute("PRAGMA user_version").fetchone()
            for number, script in enumerate(_MIGRATIONS[version:], start=version + 1):
                self._connection.executescript(f"BEGIN; {script} PRAGMA user_version = {number}; COMMIT;")

    def close(self) -> None:
        self._connection.close()

    def seed(self, accounts_file: Path) -> int:
        """Adds lab accounts that are not there yet; existing balances are never reset."""
        accounts = _SEED.validate_json(accounts_file.read_bytes())
        with self._lock:
            before = self._connection.total_changes
            self._connection.executemany(
                "INSERT OR IGNORE INTO accounts (iban, balance_minor, status) VALUES (?, ?, ?)",
                [(a.iban, int(a.balance * 100), a.status) for a in accounts],
            )
            return self._connection.total_changes - before

    def is_up(self) -> bool:
        with self._lock:
            return bool(self._connection.execute("SELECT 1").fetchone() == (1,))

    def balance(self, iban: str) -> tuple[int, str] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT balance_minor, status FROM accounts WHERE iban = ?", (iban,)
            ).fetchone()
        return None if row is None else (int(row[0]), str(row[1]))

    def post(self, key: str, request: dict[str, object]) -> Answer:
        """Debits the payer and credits the payee when it is a lab account, all or nothing."""
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                answer = self._replay(key, digest) or self._apply(key, digest, request)
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            self._connection.execute("COMMIT")
        return answer

    def _replay(self, key: str, digest: str) -> Answer | None:
        row = self._connection.execute(
            "SELECT request_sha256, http_status, answer FROM postings WHERE idempotency_key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        if row[0] != digest:
            raise KeyReusedError(key)
        return Answer(http_status=int(row[1]), body=json.loads(row[2]))

    def _apply(self, key: str, digest: str, request: dict[str, object]) -> Answer:
        payer, payee, amount = (
            str(request["payer_iban"]),
            str(request["payee_iban"]),
            int(str(request["amount_minor"])),
        )
        refusal = self._refusal(payer, amount)
        cursor = self._connection.execute(
            "INSERT INTO postings (idempotency_key, request_sha256, http_status, answer, created_at)"
            " VALUES (?, ?, 0, '', ?)",
            (key, digest, datetime.now(tz=UTC).isoformat()),
        )
        if refusal is None:
            self._connection.execute(
                "UPDATE accounts SET balance_minor = balance_minor - ? WHERE iban = ?", (amount, payer)
            )
            self._connection.execute(
                "UPDATE accounts SET balance_minor = balance_minor + ? WHERE iban = ? AND status = 'ACTIVE'",
                (amount, payee),
            )
            answer = Answer(201, {"status": "POSTED", "reference": f"CBS-{cursor.lastrowid:08d}"})
        else:
            answer = Answer(422, {"status": "FAILED", "reason_code": refusal[0], "reason": refusal[1]})
        self._connection.execute(
            "UPDATE postings SET http_status = ?, answer = ? WHERE id = ?",
            (answer.http_status, json.dumps(answer.body), cursor.lastrowid),
        )
        return answer

    def _refusal(self, payer: str, amount: int) -> tuple[str, str] | None:
        """ISO 20022 reason codes, as the core banking system would answer them."""
        row = self._connection.execute(
            "SELECT balance_minor, status FROM accounts WHERE iban = ?", (payer,)
        ).fetchone()
        if row is None:
            return ("AC01", "payer account is unknown to the bank")
        if row[1] == "CLOSED":
            return ("AC04", "payer account is closed")
        if row[1] == "BLOCKED":
            return ("AC06", "payer account is blocked")
        if int(row[0]) < amount:
            return ("AM04", "insufficient funds")
        return None
