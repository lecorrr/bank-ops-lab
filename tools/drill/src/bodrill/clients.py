"""A client of the bank: a company whose accounting program sends payments through the public address, the
way the smoke test does. What goes wrong is told in the client's words, because that is all a drill may say.
"""

from __future__ import annotations

import secrets
import ssl
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

import httpx

from bodrill.errors import NotServedError
from bodrill.lab import Environment, Payee

DOCUMENTS = "/bo-web/api/v1/documents"
#: What a client's program waits for an answer. Nginx gives up after 30 seconds.
PATIENCE_S = 15.0
AMOUNT = Decimal("150.00")


def trusting(ca_file: Path) -> ssl.SSLContext:
    """What a client of the bank trusts: certificates of the lab CA."""
    return ssl.create_default_context(cafile=str(ca_file))


def _transfer(name: str, payee: Payee) -> str:
    party = "OrgId" if len(payee.tax_id) == 8 else "PrvtId"
    return f"""
      <CdtTrfTxInf>
        <PmtId><EndToEndId>{name}</EndToEndId></PmtId>
        <Amt><InstdAmt Ccy="UAH">{AMOUNT}</InstdAmt></Amt>
        <Cdtr><Nm>{escape(payee.name)}</Nm><Id><{party}><Othr><Id>{payee.tax_id}</Id></Othr></{party}></Id></Cdtr>
        <CdtrAcct><Id><IBAN>{payee.iban}</IBAN></Id></CdtrAcct>
        <RmtInf><Ustrd>Payment {name}</Ustrd></RmtInf>
      </CdtTrfTxInf>"""


def payment_file(payer_iban: str, payee: Payee, count: int = 1) -> bytes:
    """A pain.001 with this many payments, under a name that no other file has."""
    now = datetime.now(tz=UTC)
    name = f"C-{now:%y%m%d%H%M%S}-{secrets.token_hex(4)}"
    transfers = "".join(_transfer(f"{name}-{number:03}", payee) for number in range(1, count + 1))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.09">
  <CstmrCdtTrfInitn>
    <GrpHdr>
      <MsgId>{name}</MsgId>
      <CreDtTm>{now.isoformat(timespec="seconds")}</CreDtTm>
      <NbOfTxs>{count}</NbOfTxs>
      <CtrlSum>{AMOUNT * count}</CtrlSum>
      <InitgPty><Nm>Accounting</Nm></InitgPty>
    </GrpHdr>
    <PmtInf>
      <PmtInfId>{name}</PmtInfId>
      <PmtMtd>TRF</PmtMtd>
      <ReqdExctnDt><Dt>{now.date().isoformat()}</Dt></ReqdExctnDt>
      <Dbtr><Nm>Accounting</Nm></Dbtr>
      <DbtrAcct><Id><IBAN>{payer_iban}</IBAN></Id></DbtrAcct>
      <DbtrAgt><FinInstnId><Othr><Id>399999</Id></Othr></FinInstnId></DbtrAgt>{transfers}
    </PmtInf>
  </CstmrCdtTrfInitn>
</Document>
""".encode()


class Client:
    def __init__(
        self,
        environment: Environment,
        token: str,
        trust: ssl.SSLContext,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._environment = environment
        self._headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/xml"}
        self._trust = trust
        self._transport = transport
        self._sleep = sleep

    def file(self, count: int = 1, blocked: bool = False) -> bytes:
        env = self._environment
        return payment_file(env.payer_iban, env.blocked_payee if blocked else env.payee, count)

    def upload(self, file: bytes, patience_s: float = PATIENCE_S) -> list[int]:
        """Sends a file, or sends it again, and returns the numbers the bank gave its payments."""
        answer = self._ask("POST", DOCUMENTS, patience_s, file)
        return [int(document["id"]) for document in answer.json()["documents"]]

    def status(self, document_id: int) -> str:
        return str(self._ask("GET", f"{DOCUMENTS}/{document_id}", PATIENCE_S).json()["status"])

    def newest(self) -> list[int]:
        """The numbers of the client's newest payments, which their program shows as a list."""
        answer = self._ask("GET", DOCUMENTS, PATIENCE_S)
        return [int(document["id"]) for document in answer.json()["documents"]]

    def wait_for_decision(self, document_id: int, within_s: float) -> None:
        deadline = time.monotonic() + within_s
        while self.status(document_id) == "SUBMITTED":
            if time.monotonic() > deadline:
                raise NotServedError(f"payment {document_id} still waits after {within_s:.0f} seconds")
            self._sleep(1)

    def pay(self, within_s: float = 60) -> int:
        """One payment from the upload to the bank's decision, and its number. It goes to the blocked payee,
        so the rules decide it at any hour and no operator finds it in the review queue."""
        (document_id,) = self.upload(self.file(blocked=True))
        self.wait_for_decision(document_id, within_s)
        return document_id

    def flood(self, uploads: int, patience_s: float) -> int:
        """Many uploads at nearly the same time; returns how many of them the bank did not take."""

        def one(number: int) -> bool:
            # The edge takes 20 requests a second from one address.
            self._sleep(number / 15)
            try:
                self.upload(self.file(blocked=True), patience_s)
            except NotServedError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=uploads) as pool:
            return list(pool.map(one, range(uploads))).count(False)

    def _ask(self, method: str, path: str, patience_s: float, content: bytes | None = None) -> httpx.Response:
        try:
            with httpx.Client(
                base_url=self._environment.web,
                verify=self._trust,
                transport=self._transport,
                headers=self._headers,
                timeout=patience_s,
                trust_env=False,  # everything is on the loopback, whatever proxy the desktop has
            ) as http:
                answer = http.request(method, path, content=content)
        except httpx.TimeoutException as e:
            raise NotServedError(f"no answer within {patience_s:.0f} seconds") from e
        except httpx.TransportError as e:
            raise NotServedError(f"no connection: {_reason(e)}") from e
        if not answer.is_success:
            raise NotServedError(f"the bank answers with error {answer.status_code}")
        return answer


def _reason(error: Exception) -> str:
    """The end of OpenSSL's message is what a client's program shows: certificate has expired."""
    text = str(error).partition("certificate verify failed: ")[2] or str(error)
    return text.partition(" (_ssl")[0]
