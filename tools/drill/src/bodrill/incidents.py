"""The incidents, one per area of the lab. Each knows how to cause itself, what a client runs into while it
lasts, and how to put everything back. It also has the words: what the client reports, and for the postmortem
what had happened."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal

from bodrill.broker import Broker
from bodrill.clients import Client
from bodrill.desktop import Desktop
from bodrill.edge import Edge
from bodrill.errors import DrillError, NotServedError
from bodrill.history import TABLE as HISTORY
from bodrill.history import History
from bodrill.lab import Environment
from bodrill.oracle import COPY, JOB, Database
from bodrill.releases import Releases, faulty_release, next_version

#: What a drill has to remember of the lab, so that it can put it back later, after a power cut as well.
Facts = MutableMapping[str, str]


@dataclass(frozen=True)
class Access:
    """What a drill can reach of one environment."""

    environment: Environment
    client: Client
    database: Database
    broker: Broker
    edge: Edge
    desktop: Desktop
    releases: Releases
    history: History
    #: Where it keeps its files.
    directory: Path

    @property
    def log(self) -> Path:
        """What bo-release printed when a drill called it."""
        return self.directory / "bo-release.log"

    def attach(self, incident: Incident, file: bytes) -> str:
        """Keeps the client's file where whoever works on the ticket finds it, and returns its path."""
        path = self.directory / f"{incident.key}.xml"
        path.write_bytes(file)
        return str(path)


class Incident(ABC):
    """A fact named file is the path of the file that the client attaches to the ticket."""

    key: ClassVar[str]
    environment: ClassVar[str]
    #: What it looks like from the outside. A list of drills shows no more than that.
    symptom: ClassVar[str]
    #: The rest is for the postmortem.
    title: ClassVar[str]
    start: ClassVar[str]
    cause: ClassVar[str]
    runbook: ClassVar[str]
    #: Who has the trouble. Of the bank's own people it is somebody in the back office.
    reporter: ClassVar[Literal["client", "operator"]] = "client"

    @abstractmethod
    def complaint(self, facts: Facts) -> str:
        """What the client or the operator reports, without the time."""

    @abstractmethod
    def begin(self, lab: Access, facts: Facts) -> None:
        """Causes the incident. Facts are written down before the change that they describe."""

    @abstractmethod
    def remains(self, lab: Access, facts: Facts) -> list[str]:
        """What a client still runs into. The incident is over when that is nothing."""

    @abstractmethod
    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        """Puts back what the drill has changed, also when begin() broke off half way, and says what was
        still to do."""


class LockedTable(Incident):
    key = "uploads-hang"
    environment = "prod"
    symptom = "Uploads hang for some seconds and fail"
    title = "A report locked the payments table"
    start = f"The job {JOB} starts and locks the documents table"
    cause = (
        f"A database job, {JOB}, held the table documents in exclusive mode while it ran. Every upload waited"
        " for the table until its five seconds were over (ORA-00054), and bo-web answered with 503. What only"
        " reads needs no lock, so the rest of bo-web went on."
    )
    runbook = "database-locks.md"

    def complaint(self, facts: Facts) -> str:
        return (
            "Our accounting program cannot send payments. Each time it hangs for some seconds, and then the"
            " bank asks us to try later. The payments that we sent before are all there when we look them up."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        lab.database.hold_documents()

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        try:
            lab.client.pay()
        except NotServedError as e:
            return [f"a payment: {e}"]
        return []

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        return lab.database.release_documents()


class FullTablespace(Incident):
    key = "uploads-refused"
    environment = "test"
    symptom = "The bank refuses payment files"
    title = "The tablespace of Business Online was full"
    start = f"The data file stops growing, and {COPY} takes the room that is left"
    cause = (
        "The data file behind the application's tables was not allowed to grow any more (AUTOEXTEND OFF), and"
        f" a copy of the documents table, {COPY}, had taken the room that was left. Oracle could not extend"
        " the tables and their indexes (ORA-01653, ORA-01654), so bo-web refused every file."
    )
    runbook = "tablespace-full.md"

    _FILES = 60
    _PAYMENTS = 100
    #: Less than this is no repair: the next files would be refused again.
    _ENOUGH = 0.1

    def complaint(self, facts: Facts) -> str:
        return (
            "The bank refuses our payment files with an error that asks us to try later. We did, several"
            " times, with the same result. We can still look up the payments that we sent before."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        lab.database.fill(facts)
        for _ in range(self._FILES):
            file = lab.client.file(self._PAYMENTS, blocked=True)
            try:
                lab.client.upload(file)
            except NotServedError:
                facts["file"] = lab.attach(self, file)
                return
        raise DrillError(f"the full tablespace still took {self._FILES * self._PAYMENTS} payments")

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        try:
            lab.client.upload(Path(facts["file"]).read_bytes())
        except NotServedError as e:
            return [f"their file with {self._PAYMENTS} payments: {e}"]
        free = lab.database.free_share()
        if free >= self._ENOUGH:
            return []
        return [f"files are taken again, but only {free:.0%} of the room is left, so not for long"]

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        return lab.database.give_room_back(facts)


class DiskAlarm(Incident):
    key = "payments-wait"
    environment = "test"
    symptom = "The bank takes payments, and they stay submitted"
    title = "RabbitMQ took no messages"
    start = "The limit for free space on the disk of rabbit-test is raised to 10000 GB"
    cause = (
        "RabbitMQ stops reading from everybody who publishes when less of its disk is free than its limit"
        " asks for. Somebody had raised the limit of rabbit-test to 10000 GB while it ran, and no disk of the"
        " lab has that. b2-relay got no confirmation for what it sent, so every event stayed in the outbox,"
        " and B2 heard of no payment."
    )
    runbook = "stuck-payment.md"

    #: In bytes, and more than any disk of the lab has.
    LIMIT = 10_000 * 10**9
    #: B2 usually needs one or two.
    _DECIDED_WITHIN_S = 10

    def complaint(self, facts: Facts) -> str:
        return (
            "The bank takes our payments, and then nothing happens to them. All that we have sent in the"
            f" last minutes still say 'submitted', number {facts['document_id']} for example. Until today"
            " that never took more than a few seconds."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        if not lab.broker.takes_messages():
            raise DrillError("RabbitMQ in test has an alarm already; find out about that first")
        facts["limit"] = str(lab.broker.disk_limit())
        lab.broker.set_disk_limit(self.LIMIT)
        (document_id,) = lab.client.upload(lab.client.file(blocked=True))
        facts["document_id"] = str(document_id)
        try:
            lab.client.wait_for_decision(document_id, self._DECIDED_WITHIN_S)
        except NotServedError:
            return
        raise DrillError(f"payment {document_id} was decided, although RabbitMQ should take no messages")

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        document_id = int(facts["document_id"])
        if lab.client.status(document_id) == "SUBMITTED":
            return [f"payment {document_id} still says 'submitted'"]
        return []

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        """A limit that RabbitMQ can meet is somebody's repair and stays."""
        if "limit" not in facts or lab.broker.takes_messages():
            return []
        lab.broker.set_disk_limit(int(facts["limit"]))
        return [
            f"the limit for free disk space of rabbit-test, which is {int(facts['limit']) / 10**9:g} GB again"
        ]


class ExpiredCertificate(Incident):
    key = "no-connection"
    environment = "prod"
    symptom = "Programs and browsers do not connect"
    title = "The certificate of the edge had expired"
    start = "The renewal is off, and the edge begins to serve an expired certificate"
    cause = (
        "The timer that renews the lab's certificates had stopped, and Nginx on the edge served one that had"
        " expired. bo-web and the back office share it, so neither clients nor operators could connect."
    )
    runbook = "edge-certificate.md"

    _RENEWAL = "lab-certificates.timer"

    def complaint(self, facts: Facts) -> str:
        return (
            "Our accounting program does not connect to the bank any more. It says: certificate has expired."
            " Nothing has changed on our side."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        facts["certificate"] = lab.edge.certificate()
        lab.desktop.stop(self._RENEWAL)
        lab.edge.let_expire()

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        return lab.edge.complaints()

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        if "certificate" not in facts:
            return []
        found = []
        if lab.edge.complaints():
            lab.edge.install(facts["certificate"])
            found.append("the certificate that the edge had before")
        if not lab.desktop.runs(self._RENEWAL):
            lab.desktop.start(self._RENEWAL)
            found.append(f"the stop of {self._RENEWAL}, which renews the certificates")
        return found


class FaultyRelease(Incident):
    key = "list-fails"
    environment = "test"
    symptom = "The list of payments does not open"
    title = "A release broke the list of payments"
    start = "The release with the fault is installed, and passes"
    cause = (
        "The new release had a typo in the query behind the list of a client's payments (ORA-00904), and"
        " bo-web answers every error of the database with 503. The smoke test at the end of a deployment"
        " sends payments and asks for each of them, but never for the list, so the release passed."
    )
    runbook = "bad-release.md"

    def complaint(self, facts: Facts) -> str:
        return (
            "Our program shows a list of our latest payments, and since today it does not open. The bank asks"
            " us each time to try later. New payments go through, and we can ask for each one by its number."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        package = lab.releases.current()
        facts["release"] = package.name
        facts["faulty"] = next_version(package.manifest.version)
        archive = faulty_release(package, lab.directory)
        try:
            lab.releases.install(archive, lab.log)
        finally:
            archive.unlink()

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        try:
            lab.client.newest()
        except NotServedError as e:
            return [f"the list of their payments: {e}"]
        return []

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        if "faulty" not in facts:
            return []
        current = lab.releases.current()
        if current.name == facts["release"] or current.manifest.version != facts["faulty"]:
            return []
        lab.releases.roll_back(lab.log)
        return [f"release {current.name}, which is taken back"]


class LostHistory(Incident):
    key = "history-gone"
    environment = "test"
    reporter = "operator"
    symptom = "The back office does not say any more who has decided a payment"
    title = "A cleanup emptied the history of the payments"
    start = f"The table {HISTORY} is emptied with TRUNCATE"
    cause = (
        f"Somebody had emptied the table {HISTORY}, from which the back office shows who has decided what."
        " TRUNCATE takes effect at once, without a COMMIT, and leaves nothing behind that Oracle could look"
        " back at. So only the backup still had the entries, while new ones came in with every payment."
    )
    runbook = "lost-data.md"

    def complaint(self, facts: Facts) -> str:
        return (
            f"The history of the payments is empty. Payment {facts['document_id']} was decided today. Its"
            " page still says how, but not who did it, when and why. It is the same with all the older ones,"
            " and only those of the last minutes have a history. The auditors ask for these lists on Monday."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        if not lab.history.has_a_backup():
            raise DrillError("there is no backup of Oracle yet, and this drill needs one: make backup")
        facts["document_id"] = str(lab.client.pay())
        entries = lab.history.entries()
        facts["last"], facts["digest"] = str(entries.last), str(entries.digest)
        facts["rows"] = str(entries.rows)
        lab.history.save(self._saved(lab))
        lab.history.lose()
        facts["newer"] = str(lab.client.pay())

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        if missing := self._missing(lab, facts):
            return [missing]
        newer = facts["newer"]
        try:
            lab.client.status(int(newer))
        except NotServedError:
            return [f"payment {newer}, which came in after the others had lost their history, is gone"]
        return []

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        saved = self._saved(lab)
        if "rows" not in facts or not saved.exists():
            return []
        found = []
        if self._missing(lab, facts):
            lab.history.put_back(saved)
            found.append(f"the entries that {HISTORY} had before")
        if lab.history.remove_copy():
            found.append("the restored copy, which make copy-end removes")
        saved.unlink()
        return found

    def _missing(self, lab: Access, facts: Facts) -> str | None:
        kept = lab.history.entries(int(facts["last"]))
        rows = int(facts["rows"])
        if kept.rows < rows:
            return f"the history: {rows - kept.rows} of {rows} older entries are missing"
        if str(kept.digest) != facts["digest"]:
            return "the history: the older entries are not what they were"
        return None

    def _saved(self, lab: Access) -> Path:
        """What the drill puts back when nobody else does."""
        return lab.directory / f"{self.key}.dmp"


INCIDENTS: tuple[Incident, ...] = (
    LockedTable(),
    FullTablespace(),
    DiskAlarm(),
    ExpiredCertificate(),
    FaultyRelease(),
    LostHistory(),
)
