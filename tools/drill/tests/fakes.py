"""A lab that only pretends, with the behaviour that the incidents count on: an upload needs the documents
table, a database connection and room in the tablespace, and B2 decides about a payment once its message
arrives. The real parts are tested against real ones: test_edge.py, test_oracle.py and test_rabbitmq.py."""

from __future__ import annotations

import io
import json
import threading
import zipfile
from collections.abc import Mapping, MutableMapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx
import oracledb
from borelease import manifest
from borelease.environments import Environments
from borelease.store import Package, Store

from bodrill.broker import DEAD_LETTERS
from bodrill.desktop import Desktop
from bodrill.edge import Edge
from bodrill.errors import DrillError
from bodrill.lab import Environment
from bodrill.oracle import COPY, JOB, Database

CONNECTIONS = 40
STATEMENT = (
    b"SELECT id FROM documents WHERE client_id = ? ORDER BY created_at DESC, id DESC FETCH FIRST ? ROWS ONLY"
)


class Bank:
    def __init__(self) -> None:
        self.files: dict[bytes, list[int]] = {}
        self.statuses: dict[int, str] = {}
        self.locked = False
        self.waiting = 0
        self.grows = True
        self.room = 250
        self.expired = False
        self.list_fails = False
        self.errors = 0
        self.stopped: set[str] = set()
        self.sent_unread: set[int] = set()
        self.dead_letters = 0
        self.commands: list[list[str]] = []
        self._turn = threading.Lock()

    @property
    def relay_runs(self) -> bool:
        return "b2-relay-test.service" not in self.stopped

    def web(self, request: httpx.Request) -> httpx.Response:
        with self._turn:
            answer = self._answer(request)
            self.errors += answer.is_server_error
            return answer

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if self.expired:
            raise httpx.ConnectError("certificate verify failed: certificate has expired (_ssl.c:1081)")
        if self.waiting >= CONNECTIONS:
            return httpx.Response(503, json={"error": "unavailable"})
        if request.method == "GET":
            return self._show(request.url.path.rpartition("/")[2])
        return self._take(request.content)

    def _show(self, what: str) -> httpx.Response:
        if what != "documents":
            return httpx.Response(200, json={"status": self.statuses[int(what)]})
        if self.list_fails:
            return httpx.Response(503, json={"error": "unavailable"})
        return self._documents(200, sorted(self.statuses, reverse=True))

    def _take(self, file: bytes) -> httpx.Response:
        if self.locked:
            self.waiting += 1
            raise httpx.ReadTimeout("no answer")
        if file in self.files:
            return self._documents(200, self.files[file])
        count = file.count(b"<CdtTrfTxInf>")
        if not self.grows:
            if count > self.room:
                return httpx.Response(503, json={"error": "unavailable"})
            self.room -= count
        first = len(self.statuses) + 1
        self.files[file] = list(range(first, first + count))
        self.statuses |= dict.fromkeys(self.files[file], "SUBMITTED")
        self.decide()
        return self._documents(201, self.files[file])

    def _documents(self, status: int, ids: list[int]) -> httpx.Response:
        return httpx.Response(status, json={"documents": [{"id": number} for number in ids]})

    def decide(self) -> None:
        """B2, in no time: every payment whose message the relay has sent."""
        if self.relay_runs:
            for number in self.statuses.keys() - self.sent_unread:
                self.statuses[number] = "POSTED"

    def rabbit(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        if path.endswith("/publish"):
            message = json.loads(json.loads(request.content)["payload"])
            assert message.keys() > {"event_id", "event_type", "document_id", "environment"}
            self.dead_letters += 1
            return httpx.Response(200, json={"routed": True})
        assert DEAD_LETTERS in path
        if request.method == "DELETE":
            self.dead_letters = 0
            return httpx.Response(204)
        return httpx.Response(200, json={"messages": self.dead_letters})

    def run(self, argv: Sequence[str], stdin: bytes | None) -> str:
        self.commands.append(list(argv))
        if argv[:2] == ["systemctl", "--user"]:
            verb, unit = argv[2], argv[-1]
            if verb == "show":
                return "inactive\n" if unit in self.stopped else "active\n"
            (self.stopped.discard if verb == "start" else self.stopped.add)(unit)
            self.decide()
        return ""


class FakeDatabase(Database):
    def __init__(self, bank: Bank) -> None:
        super().__init__(self._no_connection)
        self.bank = bank
        self.copied = False

    @staticmethod
    def _no_connection() -> oracledb.Connection:
        raise AssertionError("there is no database in this test")

    def hold_documents(self, within_s: float = 120) -> None:
        self.bank.locked = True

    def release_documents(self) -> list[str]:
        found = self.bank.locked
        self.bank.locked, self.bank.waiting = False, 0
        return [f"the job BO_OWNER.{JOB}"] if found else []

    def fill(self, facts: MutableMapping[str, str]) -> None:
        facts["file_id"], facts["autoextend"] = "12", "ON NEXT 10485760 MAXSIZE 34359721984"
        self.bank.grows, self.copied = False, True

    def free_share(self) -> float:
        return 0.99 if self.bank.grows else self.bank.room / 1000

    def give_room_back(self, facts: Mapping[str, str]) -> list[str]:
        found = [f"the table BO_OWNER.{COPY}"] if self.copied else []
        if "autoextend" in facts and not self.bank.grows:
            found.append("AUTOEXTEND")
        self.bank.grows, self.copied = True, False
        return found

    def lose_event(self, document_id: int) -> int:
        if self.bank.relay_runs:
            raise DrillError("the relay was faster")
        self.bank.sent_unread.add(document_id)
        return document_id * 10

    def send_event_again(self, document_id: int) -> bool:
        waits = self.bank.statuses[document_id] == "SUBMITTED"
        self.bank.sent_unread.discard(document_id)
        self.bank.decide()
        return waits


class FakeEdge(Edge):
    def __init__(self, environment: Environment, pki: Path, bank: Bank) -> None:
        super().__init__(environment, pki, Desktop(bank.run))
        self.bank = bank
        self.installed: list[str] = []

    def certificate(self) -> str:
        return "a good certificate"

    def let_expire(self) -> None:
        self.bank.expired = True

    def install(self, certificate: str) -> None:
        self.installed.append(certificate)
        self.bank.expired = False

    def complaints(self) -> list[str]:
        return ["https://bo.localhost:8443: certificate has expired"] if self.bank.expired else []


def jar(entries: Mapping[str, bytes]) -> bytes:
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as file:
        for name, data in entries.items():
            file.writestr(name, data)
    return content.getvalue()


def release(packages: Path, version: str, statement: bytes = STATEMENT) -> Package:
    """A package as the pipeline builds it, as far as a drill looks into it."""
    directory = packages / f"bo-{version}"
    core = {
        "lab/bankops/bo/version.properties": f"version={version}\n".encode(),
        "lab/bankops/bo/jdbc/JdbcDocuments.class": b"\xca\xfe\xba\xbe" + statement,
        "lab/bankops/bo/domain/Amount.class": b"\xca\xfe\xba\xbe",
    }
    war = {f"WEB-INF/lib/bo-core-{version}.jar": jar(core), "WEB-INF/lib/other.jar": b"another library"}
    files = {
        manifest.NOTES: b"# Notes\n",
        manifest.WEB_WAR: jar(war),
        manifest.BACKOFFICE_WAR: jar(war),
        manifest.B2_IMAGE: b"an OCI archive",
        f"{manifest.MIGRATIONS}/V1__core_tables.sql": b"CREATE TABLE documents (id NUMBER);\n",
    }
    for name, data in files.items():
        (directory / name).parent.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes(data)
    content = manifest.describe(
        directory, version, "4f" * 20, datetime(2026, 12, 23, 14, 0, tzinfo=UTC), "c0" * 32
    )
    manifest.write(directory, content)
    return Package(directory, content)


def core_of(package: Package) -> dict[str, bytes]:
    """The library that both applications share, as bo-web has it."""
    with zipfile.ZipFile(package.directory / manifest.WEB_WAR) as war:
        name = f"WEB-INF/lib/bo-core-{package.manifest.version}.jar"
        with zipfile.ZipFile(io.BytesIO(war.read(name))) as core:
            return {entry: core.read(entry) for entry in core.namelist()}


class FakeBoRelease:
    """bo-release deploy and rollback, without a deployment."""

    def __init__(self, state: Path, bank: Bank) -> None:
        self._store = Store(state / "releases")
        self._environments = Environments(state / "releases")
        self.bank = bank
        self.calls: list[str] = []
        self.exit_code = 0

    def __call__(self, argv: Sequence[str], directory: Path, log: Path) -> int:
        arguments = list(argv[argv.index("bo-release") + 1 :])
        self.calls.append(arguments[0])
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("output\n", encoding="utf-8")
        if self.exit_code == 0:
            package = self._store.add(Path(arguments[2])) if arguments[0] == "deploy" else self._first()
            self._environments.point("test", package)
            documents = core_of(package)["lab/bankops/bo/jdbc/JdbcDocuments.class"]
            self.bank.list_fails = not documents.endswith(STATEMENT)
        return self.exit_code

    def _first(self) -> Package:
        package = self._environments.current("prod")
        assert package is not None
        return package
