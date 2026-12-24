"""The incidents, one per area of the lab. Each knows how to cause itself, what a client runs into while it
lasts, and how to put everything back. It also has the words: what the client reports, and for the postmortem
what had happened."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from bodrill.broker import DEAD_LETTERS, Broker
from bodrill.clients import Client
from bodrill.desktop import Desktop
from bodrill.edge import Edge
from bodrill.errors import DrillError, NotServedError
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

    @abstractmethod
    def complaint(self, facts: Facts) -> str:
        """What the client reports, without the time."""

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
    symptom = "Uploads get no answer, and soon nothing does"
    title = "A report locked the payments table, and bo-web stopped answering"
    start = f"The job {JOB} starts and locks the documents table"
    cause = (
        f"A database job, {JOB}, held the table documents in exclusive mode while it ran. Every upload waited"
        " for the table and kept its database connection. With all 20 connections of a node waiting, nothing"
        " else on it reached the database either: its readiness check failed, and Traefik took the node out."
    )
    runbook = "database-locks.md"

    def complaint(self, facts: Facts) -> str:
        return (
            "Our accounting program cannot send payments. At first it got no answer at all. Now every request"
            " ends with an error, also when it only asks for the status of a payment that we sent before."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        earlier = lab.client.pay()
        lab.database.hold_documents()
        # An upload waits with its connection in hand, and the two nodes have 40 of them together.
        lab.client.flood(uploads=50, patience_s=8)
        try:
            lab.client.status(earlier)
        except NotServedError:
            return
        raise DrillError("bo-web still answers, although 50 uploads wait for the table")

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


class UnreadableMessage(Incident):
    key = "payment-stuck"
    environment = "test"
    symptom = "One payment stays submitted, and the others go through"
    title = "A message that nobody could read held a payment up"
    start = "The message about the payment reaches RabbitMQ with a field that b2-worker does not know"
    cause = (
        "The message about this payment had a field that b2-worker does not know. The worker refuses what it"
        f" cannot read, and RabbitMQ moved the message to the queue {DEAD_LETTERS}. The outbox counted it as"
        " sent, so nobody sent it again."
    )
    runbook = "stuck-payment.md"

    _RELAY = "b2-relay-test.service"
    _EVENT = "document.submitted"

    def complaint(self, facts: Facts) -> str:
        return (
            f"Payment {facts['document_id']} still says 'submitted'. The payments that we sent after it were"
            " decided within seconds."
        )

    def begin(self, lab: Access, facts: Facts) -> None:
        if lab.broker.waiting(DEAD_LETTERS):
            raise DrillError(f"{DEAD_LETTERS} in test holds messages already; find out about them first")
        facts["relay"] = "stopped"
        lab.desktop.stop(self._RELAY)
        (document_id,) = lab.client.upload(lab.client.file())
        facts["document_id"] = str(document_id)
        event_id = lab.database.lose_event(document_id)
        message = {
            "event_id": event_id,
            "event_type": self._EVENT,
            "document_id": document_id,
            "environment": self.environment,
            "priority": "HIGH",
        }
        lab.broker.publish(
            self._EVENT, json.dumps(message, separators=(",", ":")), f"bo-{self.environment}-event-{event_id}"
        )
        lab.desktop.start(self._RELAY)
        lab.client.pay()

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        document_id = int(facts["document_id"])
        found = []
        if lab.client.status(document_id) == "SUBMITTED":
            found.append(f"payment {document_id} still says 'submitted'")
        if left := lab.broker.waiting(DEAD_LETTERS):
            found.append(f"{left} message in {DEAD_LETTERS} still waits for somebody")
        return found

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        if "relay" not in facts:
            return []  # nothing was changed yet, and what is in the queue is somebody else's
        lab.desktop.start(self._RELAY)
        found = []
        if "document_id" in facts and lab.database.send_event_again(int(facts["document_id"])):
            found.append(f"the event of payment {facts['document_id']}, which is sent again")
        if lab.broker.waiting(DEAD_LETTERS):
            lab.broker.purge(DEAD_LETTERS)
            found.append(f"the message in {DEAD_LETTERS}")
        return found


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


INCIDENTS: tuple[Incident, ...] = (
    LockedTable(),
    FullTablespace(),
    UnreadableMessage(),
    ExpiredCertificate(),
    FaultyRelease(),
)
