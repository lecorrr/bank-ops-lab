# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.29.0", "pyyaml==6.0.3"]
# ///
"""End-to-end check of one lab environment through its public edge.

Uploads a pain.001 with one routine payment, marked urgent, and one to the blocked payee, then
follows both documents. The blocked one must be rejected by the B2 rules. The routine one must reach the core
banking simulator (POSTED); where the rules send it to manual review instead (outside business
hours in prod), the script approves it in the back office as operator1, the way a person would.
At the end it sends the same file again, as a client does that got no answer, and must get the same
two payments back.

    uv run tools/smoke.py --env prod

--release also requires both applications to be of that version, and --ready sends no payment.
--okd checks the environment whose bo-web runs on OKD, and reaches bo-web through OKD's router
instead of the edge. Everything behind it is the same environment.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import NotRequired, TypedDict
from xml.sax.saxutils import escape

import httpx
import yaml

REPO = Path(__file__).resolve().parent.parent
LAB_VARS = REPO / "infra/ansible/inventories/lab/group_vars/all/lab.yml"
OKD_VARS = REPO / "infra/ansible/inventories/lab/group_vars/all/okd.yml"
LAB_DATA = REPO / "config/lab-data.yml"
STATE = Path(os.environ.get("BANKOPS_LAB_STATE", Path.home() / ".local/share/bank-ops-lab"))

ROUTINE_AMOUNT = "1500.00"
BLOCKED_AMOUNT = "100.00"
TERMINAL = {"POSTED", "FAILED", "REJECTED"}
# An application that has just started or changed answers through the edge only after Consul's next
# check has passed, and that comes every ten seconds.
READY_WAIT_S = 30
CSRF_FIELD = re.compile(r'name="csrf" value="([^"]+)"')


class Document(TypedDict):
    """The fields of GET /bo-web/api/v1/documents/{id} this check reads; priority since 0.2.0."""

    id: int
    status: str
    status_reason: str | None
    decided_by: str | None
    cbs_reference: str | None
    priority: NotRequired[str]


class SmokeError(Exception):
    """A step of the check failed; the message says which and what came back."""


@dataclass(frozen=True)
class Environment:
    name: str
    web: str
    web_way: str
    backoffice: str
    client_code: str
    payer_iban: str
    payee: dict[str, str]
    blocked_payee: dict[str, str]


def load_environment(name: str, okd: bool = False) -> Environment:
    lab = yaml.safe_load(LAB_VARS.read_text(encoding="utf-8"))["bo_environments"]
    if name not in lab:
        raise SmokeError(f"unknown environment {name!r}; the lab has {', '.join(lab)}")
    env = lab[name]
    web_port, web_way = env["edge_port"], "Nginx and Traefik"
    if okd:
        okd_vars = yaml.safe_load(OKD_VARS.read_text(encoding="utf-8"))
        web_port, web_way = okd_vars["okd_ingress_https_port"], "OKD's router"
    data = yaml.safe_load(LAB_DATA.read_text(encoding="utf-8"))
    rules = json.loads((REPO / f"config/rules/{name}.json").read_text(encoding="utf-8"))
    blocked = {
        iban
        for rule in rules["rules"]
        if rule["action"] == "REJECT"
        for iban in rule["when"].get("payee_iban_in", [])
    }
    client = data["clients"][0]
    payees = data["payees"]
    return Environment(
        name=name,
        web=f"https://{env['web_host']}:{web_port}",
        web_way=web_way,
        backoffice=f"https://{env['backoffice_host']}:{env['edge_port']}",
        client_code=client["code"],
        payer_iban=client["accounts"][0]["iban"],
        payee=next(p for p in payees if p["iban"] not in blocked),
        blocked_payee=next(p for p in payees if p["iban"] in blocked),
    )


def read_secret(name: str) -> str:
    path = STATE / "secrets" / name
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as e:
        raise SmokeError(f"{path} is missing; run the lab playbook first") from e


@dataclass(frozen=True)
class Transfer:
    """One payment of a file."""

    end_to_end_id: str
    amount: str
    payee: dict[str, str]
    purpose: str
    urgent: bool = False

    def xml(self) -> str:
        tax_id = self.payee["tax_id"]
        party = "OrgId" if len(tax_id) == 8 else "PrvtId"
        return f"""
      <CdtTrfTxInf>
        <PmtId><EndToEndId>{self.end_to_end_id}</EndToEndId></PmtId>
        <PmtTpInf><InstrPrty>{"HIGH" if self.urgent else "NORM"}</InstrPrty></PmtTpInf>
        <Amt><InstdAmt Ccy="UAH">{self.amount}</InstdAmt></Amt>
        <Cdtr><Nm>{escape(self.payee["name"])}</Nm><Id><{party}><Othr><Id>{tax_id}</Id></Othr></{party}></Id></Cdtr>
        <CdtrAcct><Id><IBAN>{self.payee["iban"]}</IBAN></Id></CdtrAcct>
        <RmtInf><Ustrd>{escape(self.purpose)}</Ustrd></RmtInf>
      </CdtTrfTxInf>"""


def pain001(env: Environment, msg_id: str, payer: str, transfers: list[Transfer]) -> bytes:
    total = sum(Decimal(transfer.amount) for transfer in transfers)
    now = datetime.now(tz=UTC)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.09">
  <CstmrCdtTrfInitn>
    <GrpHdr>
      <MsgId>{msg_id}</MsgId>
      <CreDtTm>{now.isoformat(timespec="seconds")}</CreDtTm>
      <NbOfTxs>{len(transfers)}</NbOfTxs>
      <CtrlSum>{total}</CtrlSum>
      <InitgPty><Nm>{escape(payer)}</Nm></InitgPty>
    </GrpHdr>
    <PmtInf>
      <PmtInfId>{msg_id}-1</PmtInfId>
      <PmtMtd>TRF</PmtMtd>
      <ReqdExctnDt><Dt>{now.date().isoformat()}</Dt></ReqdExctnDt>
      <Dbtr><Nm>{escape(payer)}</Nm></Dbtr>
      <DbtrAcct><Id><IBAN>{env.payer_iban}</IBAN></Id></DbtrAcct>
      <DbtrAgt><FinInstnId><Othr><Id>399999</Id></Othr></FinInstnId></DbtrAgt>
      {"".join(transfer.xml() for transfer in transfers)}
    </PmtInf>
  </CstmrCdtTrfInitn>
</Document>
""".encode()


def expect(response: httpx.Response, status: int, step: str) -> httpx.Response:
    if response.status_code != status:
        detail = response.text[:300]
        raise SmokeError(f"{step}: expected HTTP {status}, got {response.status_code}: {detail}")
    return response


def wait_for_status(
    api: httpx.Client, document_id: int, wanted: set[str], deadline: float
) -> Document:
    while True:
        response = expect(api.get(f"/bo-web/api/v1/documents/{document_id}"), 200, "read document")
        document: Document = response.json()
        if document["status"] in wanted:
            return document
        if time.monotonic() > deadline:
            status = document["status"]
            raise SmokeError(
                f"document {document_id} is still {status}, expected one of {sorted(wanted)}"
            )
        time.sleep(1)


def upload(api: httpx.Client, file: bytes, status: int, step: str) -> dict[str, int]:
    """Sends a payment file and returns the bank's number of each payment, by its end-to-end id."""
    response = api.post(
        "/bo-web/api/v1/documents", content=file, headers={"Content-Type": "application/xml"}
    )
    documents = expect(response, status, step).json()["documents"]
    return {document["end_to_end_id"]: document["id"] for document in documents}


def approve(backoffice: httpx.Client, document_id: int) -> None:
    page = expect(
        backoffice.get(f"/backoffice/documents/{document_id}"), 200, "open document in back office"
    )
    match = CSRF_FIELD.search(page.text)
    if match is None:
        raise SmokeError(f"document {document_id} has no approve form; is it still in MANUAL?")
    response = backoffice.post(
        f"/backoffice/documents/{document_id}/approve", data={"csrf": match.group(1)}
    )
    expect(response, 303, "approve in back office")


def lab_ca() -> ssl.SSLContext:
    path = STATE / "pki/ca.crt"
    try:
        return ssl.create_default_context(cafile=str(path))
    except FileNotFoundError as e:
        raise SmokeError(f"{path} is missing; run the lab playbook first") from e


def answering_version(client: httpx.Client, path: str, name: str, deadline: float) -> str:
    """The version of an application, once it answers that it is ready."""
    while True:
        response = client.get(f"{path}/health/ready")
        if response.status_code == 200 or time.monotonic() > deadline:
            break
        time.sleep(1)
    return str(expect(response, 200, f"{name} readiness").json()["version"])


def run(env: Environment, timeout_s: float, release: str | None, payment: bool) -> list[str]:
    ca = lab_ca()
    token = read_secret(f"{env.name}-client-{env.client_code}")
    operator = ("operator1", read_secret(f"{env.name}-operator1"))
    deadline = time.monotonic() + timeout_s
    report = []
    bearer = {"Authorization": f"Bearer {token}"}
    with (
        httpx.Client(base_url=env.web, verify=ca, timeout=10, headers=bearer) as api,
        httpx.Client(base_url=env.backoffice, verify=ca, timeout=10, auth=operator) as backoffice,
    ):
        ready_by = time.monotonic() + READY_WAIT_S
        web = answering_version(api, "/bo-web", "bo-web", ready_by)
        office = answering_version(backoffice, "/backoffice", "back office", ready_by)
        report.append(
            f"bo-web {web} answers through {env.web_way}, the back office {office} through Nginx and Traefik"
        )
        if release is not None and (web, office) != (release, release):
            raise SmokeError(
                f"expected version {release}, but bo-web is {web} and the back office {office}"
            )
        if not payment:
            return report

        msg_id = f"SMOKE-{datetime.now(tz=UTC):%Y%m%d%H%M%S}"
        routine_id, blocked_id = f"{msg_id}-OK", f"{msg_id}-BLK"
        file = pain001(
            env,
            msg_id,
            "Smoke test",
            [
                Transfer(
                    routine_id, ROUTINE_AMOUNT, env.payee, f"Smoke test {routine_id}", urgent=True
                ),
                Transfer(blocked_id, BLOCKED_AMOUNT, env.blocked_payee, f"Smoke test {blocked_id}"),
            ],
        )
        ids = upload(api, file, 201, "upload pain.001")
        report.append(f"uploaded {msg_id}: documents {sorted(ids.values())}")

        blocked = wait_for_status(api, ids[blocked_id], TERMINAL, deadline)
        if blocked["status"] != "REJECTED":
            raise SmokeError(
                f"the payment to the blocked payee ended {blocked['status']}, not REJECTED"
            )
        report.append(f"blocked payee: REJECTED by {blocked['decided_by']}")

        routine = wait_for_status(api, ids[routine_id], TERMINAL | {"MANUAL"}, deadline)
        # 0.1.0 has no such field: it ignores the priority.
        if routine.get("priority", "HIGH") != "HIGH":
            raise SmokeError(f"the urgent payment is stored as {routine['priority']}")
        if routine["status"] == "MANUAL":
            approve(backoffice, routine["id"])
            report.append(
                f"routine payment: MANUAL ({routine['status_reason']}), approved as operator1"
            )
            routine = wait_for_status(api, routine["id"], TERMINAL, deadline)
        if routine["status"] != "POSTED":
            raise SmokeError(
                f"the routine payment ended {routine['status']}: {routine['status_reason']}"
            )
        report.append(
            f"routine payment: POSTED in the core banking simulator as {routine['cbs_reference']}"
        )

        again = upload(api, file, 200, "the same file again")
        if again != ids:
            raise SmokeError(f"the same file again became {again}, and was {ids}")
        report.append("the same file again: the same two payments, and no new ones")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="End-to-end check of one lab environment.")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--env", default="prod", help="lab environment (default: prod)")
    where.add_argument(
        "--okd", action="store_true", help="the environment on OKD, bo-web through OKD's router"
    )
    parser.add_argument("--release", help="the version that both applications must have")
    parser.add_argument(
        "--ready", action="store_true", help="only ask whether both applications answer"
    )
    parser.add_argument(
        "--timeout", type=float, default=120, help="seconds to wait for the documents"
    )
    args = parser.parse_args(argv)
    name = args.env
    if args.okd:
        name = yaml.safe_load(OKD_VARS.read_text(encoding="utf-8"))["okd_bo_env"]
    label = f"{name} on OKD" if args.okd else name
    try:
        report = run(
            load_environment(name, args.okd), args.timeout, args.release, payment=not args.ready
        )
    except (SmokeError, httpx.HTTPError) as e:
        print(f"FAIL [{label}] {e}", file=sys.stderr)
        return 1
    for line in report:
        print(f"ok   [{label}] {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
