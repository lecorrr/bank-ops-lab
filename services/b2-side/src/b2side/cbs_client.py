"""Adapter for the core banking system's posting API. Every document is posted with an
idempotency key, so a repeated call after a timeout cannot post it twice."""

from __future__ import annotations

from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from b2side.contracts import Document, Posting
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
