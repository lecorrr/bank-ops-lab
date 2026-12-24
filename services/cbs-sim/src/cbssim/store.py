"""The simulator's ledger in SQLite: accounts with balances, the entries on them, and every posting
answer, keyed by the caller's idempotency key so a retried request gets the first answer back."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

#: The bank's day, which a statement covers, runs from midnight to midnight in Kyiv.
BANK_ZONE = ZoneInfo("Europe/Kyiv")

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
    # What each posting did to the accounts of the bank. A ledger that is older than this table has none
    # of its earlier entries, so an account remembers since when they are complete.
    """
    ALTER TABLE accounts ADD COLUMN entries_since TEXT NOT NULL DEFAULT '';
    UPDATE accounts SET entries_since = strftime('%Y-%m-%dT%H:%M:%f000+00:00', 'now');
    CREATE TABLE entries (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        posting_id           INTEGER NOT NULL REFERENCES postings (id),
        iban                 TEXT NOT NULL REFERENCES accounts (iban),
        direction            TEXT NOT NULL CHECK (direction IN ('DBIT', 'CRDT')),
        amount_minor         INTEGER NOT NULL CHECK (amount_minor > 0),
        counterparty_iban    TEXT NOT NULL,
        counterparty_name    TEXT,
        counterparty_tax_id  TEXT,
        purpose              TEXT NOT NULL,
        booked_at            TEXT NOT NULL
    );
    CREATE INDEX entries_by_account ON entries (iban, booked_at, id);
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


@dataclass(frozen=True)
class Entry:
    reference: str
    direction: str
    amount_minor: int
    counterparty_iban: str
    #: Only the name and the tax id of a payee are in a posting. Of a payer the bank knows the account.
    counterparty_name: str | None
    counterparty_tax_id: str | None
    purpose: str
    booked_at: str


@dataclass(frozen=True)
class Statement:
    opening_minor: int
    closing_minor: int
    entries: tuple[Entry, ...]


class KeyReusedError(Exception):
    """The idempotency key was used before for a different request."""


class DayNotOverError(Exception):
    """There is no statement of a day before its end."""


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _stamp(moment: datetime) -> str:
    """Always the same length, so that the text sorts like the moments do."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _reference(posting_id: int) -> str:
    return f"CBS-{posting_id:08d}"


class Ledger:
    def __init__(self, path: Path, clock: Callable[[], datetime] = _utc_now) -> None:
        self._clock = clock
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
        now = _stamp(self._clock())
        with self._lock:
            before = self._connection.total_changes
            self._connection.executemany(
                "INSERT OR IGNORE INTO accounts (iban, balance_minor, status, entries_since)"
                " VALUES (?, ?, ?, ?)",
                [(a.iban, int(a.balance * 100), a.status, now) for a in accounts],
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

    def statement(self, iban: str, day: date) -> Statement | None:
        """The entries of one of the bank's days, with the balance before and after them. None for an account
        that the bank does not have, or did not have on that day."""
        begin = datetime.combine(day, time.min, tzinfo=BANK_ZONE)
        end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=BANK_ZONE)
        if end > self._clock():
            raise DayNotOverError(day.isoformat())
        with self._lock:
            account = self._connection.execute(
                "SELECT balance_minor, entries_since FROM accounts WHERE iban = ?", (iban,)
            ).fetchone()
            if account is None or account[1] >= _stamp(end):
                return None
            rows = self._connection.execute(
                "SELECT posting_id, direction, amount_minor, counterparty_iban, counterparty_name,"
                " counterparty_tax_id, purpose, booked_at"
                " FROM entries WHERE iban = ? AND booked_at >= ? AND booked_at < ? ORDER BY booked_at, id",
                (iban, _stamp(begin), _stamp(end)),
            ).fetchall()
            # What the account has now, without everything that came after the day.
            (later,) = self._connection.execute(
                "SELECT COALESCE(SUM(CASE direction WHEN 'CRDT' THEN amount_minor ELSE -amount_minor END), 0)"
                " FROM entries WHERE iban = ? AND booked_at >= ?",
                (iban, _stamp(end)),
            ).fetchone()
        entries = tuple(Entry(_reference(row[0]), *row[1:]) for row in rows)
        closing = int(account[0]) - int(later)
        moved = sum(e.amount_minor if e.direction == "CRDT" else -e.amount_minor for e in entries)
        return Statement(opening_minor=closing - moved, closing_minor=closing, entries=entries)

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
        now = _stamp(self._clock())
        cursor = self._connection.execute(
            "INSERT INTO postings (idempotency_key, request_sha256, http_status, answer, created_at)"
            " VALUES (?, ?, 0, '', ?)",
            (key, digest, now),
        )
        posting_id = int(cursor.lastrowid or 0)
        if refusal is None:
            self._connection.execute(
                "UPDATE accounts SET balance_minor = balance_minor - ? WHERE iban = ?", (amount, payer)
            )
            self._book(posting_id, payer, "DBIT", request, now)
            credited = self._connection.execute(
                "UPDATE accounts SET balance_minor = balance_minor + ? WHERE iban = ? AND status = 'ACTIVE'",
                (amount, payee),
            )
            if credited.rowcount:
                self._book(posting_id, payee, "CRDT", request, now)
            answer = Answer(201, {"status": "POSTED", "reference": _reference(posting_id)})
        else:
            answer = Answer(422, {"status": "FAILED", "reason_code": refusal[0], "reason": refusal[1]})
        self._connection.execute(
            "UPDATE postings SET http_status = ?, answer = ? WHERE id = ?",
            (answer.http_status, json.dumps(answer.body), posting_id),
        )
        return answer

    def _book(self, posting_id: int, iban: str, direction: str, request: dict[str, object], now: str) -> None:
        """Notes on an account what a posting does to its balance."""
        payee = (request["payee_iban"], request["payee_name"], request["payee_tax_id"])
        counterparty = payee if direction == "DBIT" else (request["payer_iban"], None, None)
        self._connection.execute(
            "INSERT INTO entries (posting_id, iban, direction, amount_minor, counterparty_iban,"
            " counterparty_name, counterparty_tax_id, purpose, booked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (posting_id, iban, direction, request["amount_minor"], *counterparty, request["purpose"], now),
        )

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
