"""Adapter for the core banking system's API: postings and statements. Every document is posted with an
idempotency key, so a repeated call after a timeout cannot post it twice."""

from __future__ import annotations

from datetime import date
from typing import Literal

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from b2side.contracts import Direction, Document, Entry, Posting, Statement
from b2side.errors import CbsContractError, CbsUnavailableError


class _Posted(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["POSTED"]
    reference: str = Field(min_length=1, max_length=40)


class _Refused(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["FAILED"]
    reason_code: str = Field(pattern=r"^[A-Z0-9]{2,8}$")
    reason: str = Field(min_length=1, max_length=150)


class _Entry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reference: str = Field(min_length=1, max_length=35)
    direction: Direction
    amount_minor: int = Field(gt=0)
    counterparty_iban: str = Field(pattern=r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")
    counterparty_name: str | None = Field(default=None, min_length=1, max_length=140)
    counterparty_tax_id: str | None = Field(default=None, pattern=r"^(\d{8}|\d{10})$")
    purpose: str = Field(min_length=1, max_length=140)
    booked_at: AwareDatetime


class _Statement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    iban: str
    day: date
    currency: Literal["UAH"]
    opening_minor: int
    closing_minor: int
    entries: list[_Entry]


def default_timeout(read_s: float) -> httpx.Timeout:
    return httpx.Timeout(read_s, connect=2.0)


class CbsClient:
    def __init__(self, client: httpx.AsyncClient, environment: str) -> None:
        self._client = client
        self._environment = environment

    async def post(self, document: Document) -> Posting:
        payload = {
            "payer_iban": document.payer_iban,
            "payee_iban": document.payee_iban,
            "payee_name": document.payee_name,
            "payee_tax_id": document.payee_tax_id,
            "amount_minor": document.amount_minor,
            "currency": "UAH",
            "purpose": document.purpose,
        }
        headers = {"Idempotency-Key": f"bo-{self._environment}-{document.id}"}
        try:
            response = await self._client.post("/v1/postings", json=payload, headers=headers)
        except httpx.TransportError as e:
            raise CbsUnavailableError(f"core banking unreachable for document {document.id}: {e!r}") from e
        return _answer(response, document.id)

    async def statement(self, iban: str, day: date) -> Statement:
        """What was booked on the account on a day that is over."""
        try:
            response = await self._client.get(f"/v1/accounts/{iban}/statements/{day.isoformat()}")
        except httpx.TransportError as e:
            raise CbsUnavailableError(f"core banking unreachable for a statement of {day}: {e!r}") from e
        return _statement(response, iban, day)


def _answer(response: httpx.Response, document_id: int) -> Posting:
    status = response.status_code
    if status == 429 or status >= 500:
        raise CbsUnavailableError(f"core banking answered {status} for document {document_id}")
    try:
        if status in (200, 201):
            posted = _Posted.model_validate_json(response.content)
            return Posting(posted=True, reference=posted.reference, reason=None)
        if status == 422:
            refused = _Refused.model_validate_json(response.content)
            return Posting(posted=False, reference=None, reason=f"{refused.reason_code} {refused.reason}")
    except ValidationError as e:
        raise CbsContractError(
            f"core banking answer {status} for document {document_id} breaks the contract"
        ) from e
    raise CbsContractError(f"core banking answered {status} for document {document_id}")


def _statement(response: httpx.Response, iban: str, day: date) -> Statement:
    status = response.status_code
    if status == 429 or status >= 500:
        raise CbsUnavailableError(f"core banking answered {status} for a statement of {day}")
    if status != 200:
        raise CbsContractError(f"core banking answered {status} for a statement of {day}")
    try:
        found = _Statement.model_validate_json(response.content)
    except ValidationError as e:
        raise CbsContractError(f"core banking's statement of {day} breaks the contract") from e
    if (found.iban, found.day) != (iban, day):
        raise CbsContractError(f"core banking sent another statement than the one of {day}")
    entries = tuple(Entry(**entry.model_dump()) for entry in found.entries)
    moved = sum(e.amount_minor if e.direction is Direction.CREDIT else -e.amount_minor for e in entries)
    if found.opening_minor + moved != found.closing_minor:
        raise CbsContractError(f"core banking's statement of {day} does not add up")
    return Statement(iban, day, found.opening_minor, found.closing_minor, entries)
