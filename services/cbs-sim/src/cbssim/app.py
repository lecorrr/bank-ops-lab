"""The simulator's HTTP API. It behaves like the bank's core system as far as Business Online
can tell, and it can be told to be slow or to fail, for incident drills.

No `from __future__ import annotations` here: FastAPI reads the route signatures at runtime.
"""

import logging
import random
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from cbssim.settings import Settings
from cbssim.store import DayNotOverError, KeyReusedError, Ledger

LOG = logging.getLogger(__name__)
_IBAN = r"^UA\d{27}$"
_BEARER = HTTPBearer(auto_error=False)


class PostingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payer_iban: str = Field(pattern=_IBAN)
    payee_iban: str = Field(pattern=_IBAN)
    payee_name: str = Field(min_length=1, max_length=140)
    payee_tax_id: str = Field(pattern=r"^(\d{8}|\d{10})$")
    amount_minor: int = Field(gt=0, le=999_999_999_999_999)
    currency: Literal["UAH"]
    purpose: str = Field(min_length=1, max_length=140)


class Faults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latency_ms: int = Field(default=0, ge=0, le=30_000)
    error_rate: float = Field(default=0.0, ge=0.0, le=1.0)


@dataclass
class _State:
    ledger: Ledger
    faults: Faults
    admin_token: str
    postings: Counter
    faults_injected: Counter
    registry: CollectorRegistry


def create_app(settings: Settings, ledger: Ledger | None = None) -> FastAPI:
    registry = CollectorRegistry()
    state = _State(
        ledger=ledger or Ledger(settings.database),
        faults=Faults(),
        admin_token=settings.admin_token.get_secret_value(),
        postings=Counter("cbs_postings_total", "Posting answers", ["result"], registry=registry),
        faults_injected=Counter("cbs_faults_injected_total", "Requests failed on purpose", registry=registry),
        registry=registry,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        added = state.ledger.seed(settings.accounts_file)
        LOG.info("cbs-sim for %s started, %d new lab accounts", settings.environment, added)
        yield
        state.ledger.close()

    app = FastAPI(title="cbs-sim", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    _banking_routes(app, state)
    _admin_routes(app, state)
    _operations_routes(app, state)
    return app


def _disturb(state: _State) -> None:
    """Is slow or fails, as the drill has asked for. The routes are not async: they run in the thread pool."""
    faults = state.faults
    if faults.latency_ms:
        time.sleep(faults.latency_ms / 1000)
    if faults.error_rate and random.random() < faults.error_rate:  # noqa: S311 - drill noise, not security
        state.faults_injected.inc()
        raise HTTPException(status_code=503, detail="injected failure")


def _banking_routes(app: FastAPI, state: _State) -> None:
    @app.post("/v1/postings")
    def post(
        request: PostingRequest,
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9._-]{8,80}$")],
    ) -> JSONResponse:
        _disturb(state)
        try:
            answer = state.ledger.post(idempotency_key, request.model_dump())
        except KeyReusedError as e:
            raise HTTPException(
                status_code=409, detail=f"idempotency key {e} was used for another request"
            ) from e
        state.postings.labels(result=answer.body["status"].lower()).inc()
        return JSONResponse(answer.body, status_code=answer.http_status)

    @app.get("/v1/accounts/{iban}")
    def account(iban: str) -> dict[str, object]:
        found = state.ledger.balance(iban)
        if found is None:
            raise HTTPException(status_code=404, detail="no such account")
        return {"iban": iban, "balance_minor": found[0], "status": found[1]}

    @app.get("/v1/accounts/{iban}/statements/{day}")
    def statement(iban: str, day: date) -> dict[str, object]:
        _disturb(state)
        try:
            found = state.ledger.statement(iban, day)
        except DayNotOverError as e:
            raise HTTPException(status_code=409, detail=f"{e} is not over yet") from e
        if found is None:
            raise HTTPException(status_code=404, detail="no such account on that day")
        return {"iban": iban, "day": day.isoformat(), "currency": "UAH", **asdict(found)}


def _admin_routes(app: FastAPI, state: _State) -> None:
    def require_admin(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER)]) -> None:
        if credentials is None or not secrets.compare_digest(credentials.credentials, state.admin_token):
            raise HTTPException(
                status_code=401, detail="admin token required", headers={"WWW-Authenticate": "Bearer"}
            )

    @app.get("/admin/faults", dependencies=[Depends(require_admin)])
    def show_faults() -> Faults:
        return state.faults

    @app.put("/admin/faults", dependencies=[Depends(require_admin)])
    def set_faults(faults: Faults) -> Faults:
        state.faults = faults
        LOG.warning("faults set: latency %d ms, error rate %.2f", faults.latency_ms, faults.error_rate)
        return faults


def _operations_routes(app: FastAPI, state: _State) -> None:
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"service": "cbs-sim", "status": "UP"}

    @app.get("/health/ready")
    def ready(response: Response) -> dict[str, str]:
        up = state.ledger.is_up()
        response.status_code = 200 if up else 503
        return {"service": "cbs-sim", "status": "UP" if up else "DOWN"}

    @app.get("/metrics")
    def metrics() -> PlainTextResponse:
        return PlainTextResponse(generate_latest(state.registry), media_type=CONTENT_TYPE_LATEST)
