"""A statement as the ISO 20022 document that a client's accounting program reads: camt.053.001.08."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Sequence
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from b2side.contracts import Direction, Entry, Statement

NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"
#: The bank's days run from midnight to midnight there.
BANK_ZONE = ZoneInfo("Europe/Kyiv")

_CURRENCY = "UAH"
#: Payments, then a credit transfer that the client has issued or received, inside the country.
_FAMILY = {Direction.DEBIT: "ICDT", Direction.CREDIT: "RCDT"}


def build(statement: Statement, created_at: datetime) -> str:
    identifier = f"{statement.day:%Y%m%d}-{statement.iban[4:]}"
    created = _moment(created_at)

    document = ET.Element("Document", {"xmlns": NAMESPACE})
    message = ET.SubElement(document, "BkToCstmrStmt")
    header = ET.SubElement(message, "GrpHdr")
    _text(header, "MsgId", identifier)
    _text(header, "CreDtTm", created)

    body = ET.SubElement(message, "Stmt")
    _text(body, "Id", identifier)
    _text(body, "CreDtTm", created)
    period = ET.SubElement(body, "FrToDt")
    _text(period, "FrDtTm", _moment(datetime.combine(statement.day, time.min, tzinfo=BANK_ZONE)))
    _text(period, "ToDtTm", _moment(datetime.combine(statement.day, time(23, 59, 59), tzinfo=BANK_ZONE)))
    _account(body, "Acct", statement.iban, currency=_CURRENCY)
    _balance(body, "OPBD", statement.opening_minor, statement.day)
    _balance(body, "CLBD", statement.closing_minor, statement.day)
    _summary(body, statement.entries)
    for entry in statement.entries:
        _entry(body, entry)

    ET.indent(document)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(document, encoding="unicode") + "\n"


def _text(parent: ET.Element, name: str, value: str) -> ET.Element:
    element = ET.SubElement(parent, name)
    element.text = value
    return element


def _nested(parent: ET.Element, path: str) -> ET.Element:
    for name in path.split("/"):
        parent = ET.SubElement(parent, name)
    return parent


def _moment(at: datetime) -> str:
    return at.astimezone(BANK_ZONE).isoformat(timespec="seconds")


def _decimal(minor: int) -> str:
    return f"{Decimal(minor).scaleb(-2):.2f}"


def _amount(parent: ET.Element, minor: int) -> None:
    _text(parent, "Amt", _decimal(minor)).set("Ccy", _CURRENCY)


def _account(parent: ET.Element, name: str, iban: str, currency: str | None = None) -> None:
    account = ET.SubElement(parent, name)
    _text(_nested(account, "Id"), "IBAN", iban)
    if currency:
        _text(account, "Ccy", currency)


def _balance(parent: ET.Element, kind: str, minor: int, day: date) -> None:
    balance = ET.SubElement(parent, "Bal")
    _text(_nested(balance, "Tp/CdOrPrtry"), "Cd", kind)
    _amount(balance, abs(minor))
    _text(balance, "CdtDbtInd", Direction.CREDIT if minor >= 0 else Direction.DEBIT)
    _text(_nested(balance, "Dt"), "Dt", day.isoformat())


def _summary(parent: ET.Element, entries: Sequence[Entry]) -> None:
    summary = ET.SubElement(parent, "TxsSummry")
    _text(_nested(summary, "TtlNtries"), "NbOfNtries", str(len(entries)))
    for name, direction in (("TtlCdtNtries", Direction.CREDIT), ("TtlDbtNtries", Direction.DEBIT)):
        amounts = [entry.amount_minor for entry in entries if entry.direction is direction]
        total = ET.SubElement(summary, name)
        _text(total, "NbOfNtries", str(len(amounts)))
        _text(total, "Sum", _decimal(sum(amounts)))


def _entry(parent: ET.Element, entry: Entry) -> None:
    element = ET.SubElement(parent, "Ntry")
    _amount(element, entry.amount_minor)
    _text(element, "CdtDbtInd", entry.direction)
    _text(_nested(element, "Sts"), "Cd", "BOOK")
    _text(_nested(element, "BookgDt"), "DtTm", _moment(entry.booked_at))
    _text(_nested(element, "ValDt"), "Dt", entry.booked_at.astimezone(BANK_ZONE).date().isoformat())
    _text(element, "AcctSvcrRef", entry.reference)
    domain = _nested(element, "BkTxCd/Domn")
    _text(domain, "Cd", "PMNT")
    family = _nested(domain, "Fmly")
    _text(family, "Cd", _FAMILY[entry.direction])
    _text(family, "SubFmlyCd", "DMCT")

    details = _nested(element, "NtryDtls/TxDtls")
    _text(_nested(details, "Refs"), "AcctSvcrRef", entry.reference)
    _counterparty(_nested(details, "RltdPties"), entry)
    _text(_nested(details, "RmtInf"), "Ustrd", entry.purpose)


def _counterparty(parties: ET.Element, entry: Entry) -> None:
    """Whom the client has paid, or who has paid the client."""
    role = "Cdtr" if entry.direction is Direction.DEBIT else "Dbtr"
    if entry.counterparty_name:
        party = _nested(parties, f"{role}/Pty")
        _text(party, "Nm", entry.counterparty_name)
        if tax_id := entry.counterparty_tax_id:
            # A company has eight digits, a person ten.
            kind = "OrgId" if len(tax_id) == 8 else "PrvtId"
            _text(_nested(party, f"Id/{kind}/Othr"), "Id", tax_id)
    _account(parties, f"{role}Acct", entry.counterparty_iban)
