from __future__ import annotations

import ssl
import xml.etree.ElementTree as ET
from collections.abc import Callable

import httpx
import pytest

from bodrill.clients import DOCUMENTS, Client, payment_file
from bodrill.errors import NotServedError
from bodrill.lab import Environment

NS = {"p": "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09"}


class Bank:
    """Answers like bo-web: stores each file once, and decides about a payment when asked often enough."""

    def __init__(self, decides_after: int = 1) -> None:
        self.files: dict[bytes, list[int]] = {}
        self.asked: dict[int, int] = {}
        self.decides_after = decides_after
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST":
            again = request.content in self.files
            count = request.content.count(b"<CdtTrfTxInf>")
            first = 1 + sum(len(ids) for ids in self.files.values())
            ids = self.files.setdefault(request.content, list(range(first, first + count)))
            return httpx.Response(200 if again else 201, json={"documents": [{"id": i} for i in ids]})
        if request.url.path == DOCUMENTS:
            newest = sorted((i for ids in self.files.values() for i in ids), reverse=True)
            return httpx.Response(200, json={"documents": [{"id": i} for i in newest]})
        document = int(request.url.path.rsplit("/", 1)[1])
        self.asked[document] = self.asked.get(document, 0) + 1
        decided = self.asked[document] >= self.decides_after
        return httpx.Response(200, json={"status": "REJECTED" if decided else "SUBMITTED"})


def client(
    environment: Environment,
    handler: Callable[[httpx.Request], httpx.Response],
    slept: list[float] | None = None,
) -> Client:
    return Client(
        environment,
        "token",
        ssl.create_default_context(),
        httpx.MockTransport(handler),
        (slept if slept is not None else []).append,
    )


def test_a_file_holds_what_its_header_says(environment: Environment) -> None:
    root = ET.fromstring(payment_file(environment.payer_iban, environment.payee, count=3))  # noqa: S314

    names = [e.text or "" for e in root.iterfind(".//p:EndToEndId", NS)]
    amounts = [float(e.text or 0) for e in root.iterfind(".//p:InstdAmt", NS)]
    assert root.findtext(".//p:NbOfTxs", None, NS) == "3"
    assert float(root.findtext(".//p:CtrlSum", "", NS)) == sum(amounts) == 450
    assert len(set(names)) == 3
    # The bank takes names of 35 characters at most.
    assert max(map(len, names)) <= 35
    assert root.findtext(".//p:Cdtr/p:Nm", None, NS) == "ПрАТ «Постачальник & Агро»"


def test_a_company_and_a_person_are_named_by_their_own_kind_of_number(environment: Environment) -> None:
    company = payment_file(environment.payer_iban, environment.payee).decode()
    person = payment_file(environment.payer_iban, environment.blocked_payee).decode()

    # EDRPOU has 8 digits, the tax number of a person 10.
    assert "<OrgId><Othr><Id>12345678</Id></Othr></OrgId>" in company
    assert "<PrvtId><Othr><Id>3012345678</Id></Othr></PrvtId>" in person


def test_no_two_files_have_the_same_name(environment: Environment) -> None:
    files = [payment_file(environment.payer_iban, environment.payee) for _ in range(50)]

    assert len(set(files)) == 50


def test_a_payment_is_followed_to_the_banks_decision(environment: Environment) -> None:
    bank, slept = Bank(decides_after=3), list[float]()
    client(environment, bank, slept).pay()

    (sent, *asked) = bank.requests
    assert sent.url == f"https://bo-test.localhost:9443{DOCUMENTS}"
    assert sent.headers["Authorization"] == "Bearer token"
    assert environment.blocked_payee.iban.encode() in sent.content
    assert [request.url.path for request in asked] == [f"{DOCUMENTS}/1"] * 3
    assert slept == [1, 1]


def test_a_payment_without_a_decision_is_a_complaint(environment: Environment) -> None:
    with pytest.raises(NotServedError, match=r"payment 1 still waits after 0 seconds"):
        client(environment, Bank(decides_after=1000)).pay(within_s=0)


def test_sending_a_file_again_returns_the_same_payments(environment: Environment) -> None:
    accounting = client(environment, Bank())
    file = accounting.file(count=2)

    assert accounting.upload(file) == accounting.upload(file) == [1, 2]


def test_the_list_has_the_newest_payments_first(environment: Environment) -> None:
    bank = Bank()
    company = client(environment, bank)
    company.upload(company.file(count=2))
    company.upload(company.file())

    assert company.newest() == [3, 2, 1]


@pytest.mark.parametrize(
    ("trouble", "complaint"),
    [
        (httpx.ReadTimeout("slow"), r"no answer within 15 seconds"),
        (
            httpx.ConnectError("[Errno 111] Connection refused"),
            r"no connection: \[Errno 111\] Connection refused",
        ),
        (
            httpx.ConnectError("[SSL] certificate verify failed: certificate has expired (_ssl.c:1081)"),
            r"no connection: certificate has expired$",
        ),
    ],
)
def test_what_goes_wrong_is_told_in_a_clients_words(
    environment: Environment, trouble: Exception, complaint: str
) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise trouble

    with pytest.raises(NotServedError, match=complaint):
        client(environment, broken).pay()


def test_an_error_of_the_bank_is_told_with_its_number(environment: Environment) -> None:
    with pytest.raises(NotServedError, match=r"the bank answers with error 503"):
        client(environment, lambda request: httpx.Response(503, json={"error": "unavailable"})).pay()


def test_a_flood_counts_the_uploads_that_the_bank_did_not_take(environment: Environment) -> None:
    bank, slept = Bank(), list[float]()

    def every_second_one(request: httpx.Request) -> httpx.Response:
        answer = bank(request)
        return answer if len(bank.requests) % 2 else httpx.Response(503)

    assert client(environment, every_second_one, slept).flood(uploads=10, patience_s=1) == 5
    # Spread out, so that the edge's limit of 20 a second does not refuse them.
    assert max(slept) == pytest.approx(9 / 15)
