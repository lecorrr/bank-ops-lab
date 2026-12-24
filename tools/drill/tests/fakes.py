"""A lab that only pretends, with the behaviour that the incidents count on: an upload needs the documents
table and room in the tablespace, and B2 decides about a payment once RabbitMQ has taken its event. The real
parts are tested against real ones: test_edge.py, test_oracle.py and test_rabbitmq.py."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Mapping, MutableMapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx
import oracledb
from borelease import manifest
from borelease.environments import Environments
from borelease.store import Package, Store

from bodrill.desktop import Desktop
from bodrill.edge import Edge
from bodrill.history import Entries, History
from bodrill.lab import Environment
from bodrill.oracle import COPY, JOB, Database

FREE_DISK = 41_322_631_168
STATEMENT = (
    b"SELECT id FROM documents WHERE client_id = ? ORDER BY created_at DESC, id DESC FETCH FIRST ? ROWS ONLY"
)


class Bank:
    def __init__(self) -> None:
        self.files: dict[bytes, list[int]] = {}
        self.statuses: dict[int, str] = {}
        self.down = False
        self.locked = False
        self.grows = True
        self.room = 250
        self.expired = False
        self.list_fails = False
        self.errors = 0
        self.stopped: set[str] = set()
        self.disk_limit = 1_000_000_000
        #: The payments that have a history.
        self.history: set[int] = set()
        self.backed_up = True
        self.copy_runs = False

    @property
    def rabbit_has_an_alarm(self) -> bool:
        return self.disk_limit > FREE_DISK

    def web(self, request: httpx.Request) -> httpx.Response:
        answer = self._answer(request)
        self.errors += answer.is_server_error
        return answer

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if self.expired:
            raise httpx.ConnectError("certificate verify failed: certificate has expired (_ssl.c:1081)")
        if self.down:
            return httpx.Response(503, text="no available server")
        if request.method == "GET":
            return self._show(request.url.path.rpartition("/")[2])
        return self._take(request.content)

    def _show(self, what: str) -> httpx.Response:
        if what != "documents":
            if int(what) not in self.statuses:
                return httpx.Response(404, json={"error": "not_found"})
            return httpx.Response(200, json={"status": self.statuses[int(what)]})
        if self.list_fails:
            return httpx.Response(503, json={"error": "unavailable"})
        return self._documents(200, sorted(self.statuses, reverse=True))

    def _take(self, file: bytes) -> httpx.Response:
        if self.locked:
            return httpx.Response(503, json={"error": "unavailable"})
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
        self.history.update(self.files[file])
        self.decide()
        return self._documents(201, self.files[file])

    def _documents(self, status: int, ids: list[int]) -> httpx.Response:
        return httpx.Response(status, json={"documents": [{"id": number} for number in ids]})

    def decide(self) -> None:
        """B2, in no time, about every payment whose event RabbitMQ takes."""
        if not self.rabbit_has_an_alarm:
            self.statuses |= dict.fromkeys(self.statuses, "POSTED")

    def run(self, argv: Sequence[str], stdin: bytes | None) -> str:
        match argv:
            case ["systemctl", "--user", "show", *_, unit]:
                return "inactive\n" if unit in self.stopped else "active\n"
            case ["systemctl", "--user", "start", unit]:
                self.stopped.discard(unit)
            case ["systemctl", "--user", "stop", unit]:
                self.stopped.add(unit)
            case ["podman", "exec", "rabbit-test", "rabbitmqctl", "set_disk_free_limit", limit]:
                self.disk_limit = int(limit)
                self.decide()
            case ["podman", "exec", "rabbit-test", "rabbitmqctl", "--quiet", "status", *_]:
                alarm = {"node": "rabbit@rabbit-test", "type": "resource_limit", "resource": "disk"}
                alarms = [alarm] if self.rabbit_has_an_alarm else []
                return json.dumps({"alarms": alarms, "disk_free_limit": self.disk_limit})
            case _:
                raise AssertionError(f"the lab knows no command {argv}")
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
        self.bank.locked = False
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


class FakeHistory(History):
    """One entry for each payment, with its number."""

    def __init__(self, bank: Bank) -> None:
        self.bank = bank

    def has_a_backup(self) -> bool:
        return self.bank.backed_up

    def entries(self, until: int | None = None) -> Entries:
        found = [entry for entry in self.bank.history if until is None or entry <= until]
        return Entries(len(found), max(found, default=0), sum(found))

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(sorted(self.bank.history)))

    def lose(self) -> None:
        self.bank.history.clear()

    def put_back(self, path: Path) -> None:
        self.bank.history.update(json.loads(path.read_text()))

    def remove_copy(self) -> bool:
        found, self.bank.copy_runs = self.bank.copy_runs, False
        return found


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
