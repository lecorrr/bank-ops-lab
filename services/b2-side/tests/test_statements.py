from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import xmlschema
from hypothesis import given
from hypothesis import strategies as st

from b2side import camt053
from b2side.contracts import Direction, Entry, Statement
from b2side.errors import CbsContractError, CbsUnavailableError, StoreUnavailableError
from b2side.metrics import Metrics
from b2side.statements import GIVE_UP_AFTER, StatementWriter
from tests.conftest import PAYEE, PAYER

DAY = date(2026, 12, 9)
CREATED = datetime(2026, 12, 9, 22, 5, tzinfo=UTC)
NS = {"c": camt053.NAMESPACE}
#: As ISO 20022 publishes it.
SCHEMA = xmlschema.XMLSchema(Path(__file__).with_name("camt.053.001.08.xsd"))

PAID = Entry(
    reference="CBS-00000015",
    direction=Direction.DEBIT,
    amount_minor=125_050,
    counterparty_iban=PAYEE,
    counterparty_name="ТОВ «Постачальник & Ко»",
    counterparty_tax_id="12345678",
    purpose="Оплата за зерно <рахунок 17>",
    booked_at=datetime(2026, 12, 9, 7, 30, 15, 250_000, tzinfo=UTC),
)
RECEIVED = replace(
    PAID,
    reference="CBS-00000016",
    direction=Direction.CREDIT,
    amount_minor=5,
    counterparty_name=None,
    counterparty_tax_id=None,
)
STATEMENT = Statement(PAYER, DAY, opening_minor=250_000, closing_minor=124_955, entries=(PAID, RECEIVED))


def parse(document: str) -> ET.Element:
    return ET.fromstring(document)  # noqa: S314 - what the test has just built


def text(document: str, path: str) -> str | None:
    return parse(document).findtext(path, namespaces=NS)


def test_a_statement_is_valid_camt_053_and_has_the_day_the_balances_and_the_entries() -> None:
    document = camt053.build(STATEMENT, CREATED)

    SCHEMA.validate(document)
    root = parse(document)
    assert text(document, ".//c:Stmt/c:Acct/c:Id/c:IBAN") == PAYER
    assert text(document, ".//c:Stmt/c:FrToDt/c:FrDtTm") == "2026-12-09T00:00:00+02:00"
    assert text(document, ".//c:Stmt/c:FrToDt/c:ToDtTm") == "2026-12-09T23:59:59+02:00"
    balances = {
        b.findtext("c:Tp/c:CdOrPrtry/c:Cd", namespaces=NS): b.findtext("c:Amt", namespaces=NS)
        for b in root.iterfind(".//c:Bal", NS)
    }
    assert balances == {"OPBD": "2500.00", "CLBD": "1249.55"}
    debit, credit = root.iterfind(".//c:Ntry", NS)
    assert [e.findtext("c:Amt", namespaces=NS) for e in (debit, credit)] == ["1250.50", "0.05"]
    assert debit.findtext("c:BookgDt/c:DtTm", namespaces=NS) == "2026-12-09T09:30:15+02:00"
    assert debit.findtext("c:AcctSvcrRef", namespaces=NS) == "CBS-00000015"
    parties = "c:NtryDtls/c:TxDtls/c:RltdPties"
    assert debit.findtext(f"{parties}/c:Cdtr/c:Pty/c:Nm", namespaces=NS) == "ТОВ «Постачальник & Ко»"
    assert credit.findtext(f"{parties}/c:DbtrAcct/c:Id/c:IBAN", namespaces=NS) == PAYEE
    assert credit.find(f"{parties}/c:Dbtr", NS) is None


def test_a_day_without_entries_has_a_statement_too() -> None:
    document = camt053.build(Statement(PAYER, DAY, 0, 0, ()), CREATED)

    SCHEMA.validate(document)
    assert text(document, ".//c:TxsSummry/c:TtlNtries/c:NbOfNtries") == "0"
    assert parse(document).find(".//c:Ntry", NS) is None


@pytest.mark.parametrize(("tax_id", "element"), [("12345678", "OrgId"), ("1234567890", "PrvtId")])
def test_a_tax_id_says_whether_it_is_a_company_or_a_person(tax_id: str, element: str) -> None:
    entry = replace(PAID, counterparty_tax_id=tax_id)
    document = camt053.build(Statement(PAYER, DAY, 125_050, 0, (entry,)), CREATED)

    SCHEMA.validate(document)
    assert text(document, f".//c:Cdtr/c:Pty/c:Id/c:{element}/c:Othr/c:Id") == tax_id


@given(
    opening=st.integers(min_value=0, max_value=10**14),
    moves=st.lists(
        st.tuples(st.sampled_from(Direction), st.integers(min_value=1, max_value=10**12)), max_size=5
    ),
)
def test_the_totals_explain_the_difference_of_the_balances(
    opening: int, moves: list[tuple[Direction, int]]
) -> None:
    entries = tuple(replace(PAID, direction=direction, amount_minor=amount) for direction, amount in moves)
    closing = opening + sum(a if d is Direction.CREDIT else -a for d, a in moves)
    document = camt053.build(Statement(PAYER, DAY, opening, closing, entries), CREATED)

    def minor(value: str | None) -> int:
        return int((value or "").replace(".", ""))

    signed = {
        b.findtext("c:Tp/c:CdOrPrtry/c:Cd", namespaces=NS): minor(b.findtext("c:Amt", namespaces=NS))
        * (1 if b.findtext("c:CdtDbtInd", namespaces=NS) == "CRDT" else -1)
        for b in parse(document).iterfind(".//c:Bal", NS)
    }
    credits = minor(text(document, ".//c:TxsSummry/c:TtlCdtNtries/c:Sum"))
    debits = minor(text(document, ".//c:TxsSummry/c:TtlDbtNtries/c:Sum"))
    assert signed["CLBD"] - signed["OPBD"] == credits - debits


@dataclass
class FakeStatements:
    """The database and the core banking system, as far as statements go."""

    missing: list[tuple[str, date]] = field(default_factory=list)
    published: dict[tuple[str, date], str] = field(default_factory=dict)
    answers: dict[tuple[str, date], Exception] = field(default_factory=dict)
    database: list[Exception] = field(default_factory=list)
    complete: asyncio.Event = field(default_factory=asyncio.Event)

    async def missing_statements(self) -> list[tuple[str, date]]:
        if self.database:
            raise self.database.pop(0)
        return [key for key in self.missing if key not in self.published]

    async def publish_statement(self, statement: Statement, content: str) -> None:
        self.published[statement.iban, statement.day] = content
        if len(self.published) == len(self.missing):
            self.complete.set()

    async def statement(self, iban: str, day: date) -> Statement:
        if failure := self.answers.get((iban, day)):
            raise failure
        return Statement(iban, day, 100, 100, ())


@pytest.fixture
def statements() -> FakeStatements:
    return FakeStatements(missing=[(PAYER, DAY), (PAYEE, DAY), (PAYER, date(2026, 12, 10))])


@pytest.fixture
def writer(statements: FakeStatements, metrics: Metrics) -> StatementWriter:
    return StatementWriter(statements, statements, lambda: CREATED, metrics)


async def test_every_missing_statement_is_written_once(
    writer: StatementWriter, statements: FakeStatements, metrics: Metrics
) -> None:
    assert not await writer.write_missing()
    assert not await writer.write_missing()

    assert set(statements.published) == set(statements.missing)
    assert text(statements.published[PAYEE, DAY], ".//c:Acct/c:Id/c:IBAN") == PAYEE
    assert metrics.registry.get_sample_value("b2_statements_written_total") == 3
    assert metrics.registry.get_sample_value("b2_statements_missing") == 0


async def test_a_statement_that_is_wrong_does_not_hold_the_others_up(
    writer: StatementWriter, statements: FakeStatements, metrics: Metrics
) -> None:
    statements.answers[PAYER, DAY] = CbsContractError("does not add up")

    assert not await writer.write_missing()

    assert set(statements.missing) - set(statements.published) == {(PAYER, DAY)}
    assert metrics.registry.get_sample_value("b2_statements_missing") == 1


async def test_a_statement_that_has_to_wait_does_not_hold_the_others_up(
    writer: StatementWriter,
    statements: FakeStatements,
    metrics: Metrics,
    service_log: Callable[[], list[str]],
) -> None:
    statements.answers[PAYER, DAY] = StoreUnavailableError("database call failed: ORA-01187")

    assert await writer.write_missing()

    assert set(statements.missing) - set(statements.published) == {(PAYER, DAY)}
    assert metrics.registry.get_sample_value("b2_statements_missing") == 1
    assert (
        f"the statement of *{PAYER[-4:]} for {DAY} has to wait: database call failed: ORA-01187"
        in service_log()
    )


async def test_an_outage_is_not_tried_out_on_every_statement(
    writer: StatementWriter, statements: FakeStatements, service_log: Callable[[], list[str]]
) -> None:
    days = [date(2026, 11, day) for day in range(1, 11)]
    statements.missing = [(PAYER, day) for day in days]
    statements.answers = {(PAYER, day): CbsUnavailableError("core banking answered 503") for day in days[1:]}

    assert await writer.write_missing()

    assert list(statements.published) == [(PAYER, days[0])]
    assert sum("has to wait" in line for line in service_log()) == GIVE_UP_AFTER


async def test_statements_that_have_to_wait_come_last_the_next_time(
    writer: StatementWriter, statements: FakeStatements
) -> None:
    days = [date(2026, 11, day) for day in range(1, 11)]
    statements.missing = [(PAYER, day) for day in days]
    statements.answers = {(PAYER, day): StoreUnavailableError("too long") for day in days[:5]}

    assert await writer.write_missing()
    assert not statements.published
    assert await writer.write_missing()

    assert list(statements.published) == [(PAYER, day) for day in days[5:]]


async def test_the_writer_goes_on_after_an_outage_and_ends_when_it_is_told_to(
    writer: StatementWriter, statements: FakeStatements, service_log: Callable[[], list[str]]
) -> None:
    statements.database = [StoreUnavailableError("database call failed")]
    stop = asyncio.Event()
    running = asyncio.create_task(writer.run(0.01, stop))
    await asyncio.wait_for(statements.complete.wait(), 5)
    stop.set()
    await asyncio.wait_for(running, 5)

    assert "statements have to wait: database call failed" in service_log()
