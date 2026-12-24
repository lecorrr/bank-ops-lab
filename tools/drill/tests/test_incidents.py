from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from borelease.environments import Environments

from bodrill.broker import DEAD_LETTERS
from bodrill.clients import Client
from bodrill.errors import DrillError, NotServedError
from bodrill.incidents import (
    INCIDENTS,
    Access,
    ExpiredCertificate,
    FaultyRelease,
    FullTablespace,
    Incident,
    LockedTable,
    UnreadableMessage,
)
from bodrill.lab import REPO

from .fakes import CONNECTIONS, Bank, FakeBoRelease, FakeEdge, release


def impatient(client: Client) -> Callable[[int, float], None]:
    """wait_for_decision without the waiting."""
    wait = client.wait_for_decision
    return lambda document_id, within_s: wait(document_id, 0)


each = pytest.mark.parametrize("incident", INCIDENTS, ids=lambda incident: incident.key)


@each
def test_an_incident_lasts_until_it_is_repaired(incident: Incident, access: Access) -> None:
    facts: dict[str, str] = {}
    incident.begin(access, facts)

    assert incident.remains(access, facts)
    assert incident.clean_up(access, facts)
    assert incident.remains(access, facts) == []
    assert incident.clean_up(access, facts) == []


@each
def test_nothing_is_put_back_that_was_never_changed(incident: Incident, access: Access) -> None:
    assert incident.clean_up(access, {}) == []


@each
def test_the_ticket_does_not_give_the_cause_away(incident: Incident) -> None:
    told = incident.complaint({"document_id": "7"}).lower() + incident.symptom.lower()

    # A client whose program names the certificate says so, and has no idea about the rest.
    for word in ("lock", "job", "tablespace", "queue", "message", "release", "nginx", "typo"):
        assert word not in told


@each
def test_its_runbook_is_there(incident: Incident) -> None:
    assert (REPO / "docs/runbooks" / incident.runbook).is_file()


def test_a_locked_table_takes_every_connection_of_both_nodes(access: Access, bank: Bank) -> None:
    LockedTable().begin(access, {})

    assert bank.waiting == CONNECTIONS
    assert LockedTable().remains(access, {}) == ["a payment: the bank answers with error 503"]


def test_a_node_that_still_answers_is_not_the_incident(access: Access, bank: Bank) -> None:
    access.client.pay()
    bank.waiting = -20

    with pytest.raises(DrillError, match="bo-web still answers"):
        LockedTable().begin(access, {})


def test_a_little_room_is_no_repair(access: Access, bank: Bank) -> None:
    facts: dict[str, str] = {}
    FullTablespace().begin(access, facts)
    bank.room = 160

    assert FullTablespace().remains(access, facts) == [
        "files are taken again, but only 6% of the room is left, so not for long"
    ]


def test_a_tablespace_that_does_not_fill_up_is_not_the_incident(access: Access, bank: Bank) -> None:
    bank.room = 1_000_000

    with pytest.raises(DrillError, match="still took 6000 payments"):
        FullTablespace().begin(access, {})


def test_what_a_repair_of_a_stuck_payment_left_out_is_named(access: Access) -> None:
    facts: dict[str, str] = {}
    UnreadableMessage().begin(access, facts)
    access.broker.purge(DEAD_LETTERS)
    assert UnreadableMessage().clean_up(access, facts) == [
        f"the event of payment {facts['document_id']}, which is sent again"
    ]

    facts.clear()
    UnreadableMessage().begin(access, facts)
    access.database.send_event_again(int(facts["document_id"]))
    assert UnreadableMessage().clean_up(access, facts) == [f"the message in {DEAD_LETTERS}"]


def test_a_stuck_payment_is_the_incident_only_if_the_others_go_through(
    access: Access, bank: Bank, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(access.desktop, "start", lambda service: None)
    monkeypatch.setattr(access.client, "wait_for_decision", impatient(access.client))

    with pytest.raises(NotServedError, match="payment 2 still waits"):
        UnreadableMessage().begin(access, {})


def test_a_stuck_payment_needs_its_event_and_an_empty_queue(access: Access, bank: Bank) -> None:
    facts: dict[str, str] = {}
    UnreadableMessage().begin(access, facts)
    stuck = f"payment {facts['document_id']} still says 'submitted'"
    message = f"1 message in {DEAD_LETTERS} still waits for somebody"

    assert UnreadableMessage().complaint(facts).startswith(f"Payment {facts['document_id']} still says")
    assert UnreadableMessage().remains(access, facts) == [stuck, message]
    access.broker.purge(DEAD_LETTERS)
    assert UnreadableMessage().remains(access, facts) == [stuck]
    access.database.send_event_again(int(facts["document_id"]))
    assert UnreadableMessage().remains(access, facts) == []


def test_the_relay_is_stopped_only_while_the_event_is_taken(access: Access, bank: Bank) -> None:
    UnreadableMessage().begin(access, {})

    assert bank.commands == [
        ["systemctl", "--user", "stop", "b2-relay-test.service"],
        ["systemctl", "--user", "start", "b2-relay-test.service"],
    ]


def test_a_start_that_broke_off_leaves_no_relay_stopped(access: Access, bank: Bank) -> None:
    bank.stopped.add("b2-relay-test.service")
    UnreadableMessage().clean_up(access, {"relay": "stopped"})

    assert bank.relay_runs


def test_somebody_elses_dead_letters_are_not_touched(access: Access, bank: Bank) -> None:
    bank.dead_letters = 2

    with pytest.raises(DrillError, match="holds messages already"):
        UnreadableMessage().begin(access, {})
    assert UnreadableMessage().clean_up(access, {}) == []
    assert bank.dead_letters == 2


def test_the_edge_gets_its_own_certificate_back(access: Access, bank: Bank) -> None:
    facts: dict[str, str] = {}
    ExpiredCertificate().begin(access, facts)

    assert ExpiredCertificate().clean_up(access, facts) == [
        "the certificate that the edge had before",
        "the stop of lab-certificates.timer, which renews the certificates",
    ]
    assert isinstance(access.edge, FakeEdge)
    assert access.edge.installed == ["a good certificate"]
    assert not bank.stopped


def test_a_renewed_certificate_stays_and_the_timer_is_named(access: Access, bank: Bank) -> None:
    facts: dict[str, str] = {}
    ExpiredCertificate().begin(access, facts)
    access.edge.install("the renewed one")

    # The client is served again, and the next certificate would end the same way.
    assert ExpiredCertificate().remains(access, facts) == []
    assert ExpiredCertificate().clean_up(access, facts) == [
        "the stop of lab-certificates.timer, which renews the certificates"
    ]
    assert isinstance(access.edge, FakeEdge)
    assert access.edge.installed == ["the renewed one"]


def test_the_faulty_release_is_the_next_one(access: Access) -> None:
    facts: dict[str, str] = {}
    FaultyRelease().begin(access, facts)

    assert facts == {"release": "0.2.0", "faulty": "0.2.1"}
    assert access.releases.current().name.startswith("0.2.1-local.")
    assert FaultyRelease().remains(access, facts) == [
        "the list of their payments: the bank answers with error 503"
    ]
    # The package itself is only in bo-release's store.
    assert [path.name for path in access.directory.iterdir()] == ["bo-release.log"]


def test_what_the_smoke_test_asks_for_still_works(access: Access) -> None:
    FaultyRelease().begin(access, {})

    file = access.client.file(blocked=True)
    (document_id,) = access.client.upload(file)
    access.client.wait_for_decision(document_id, 0)
    assert access.client.upload(file) == [document_id]


def test_a_release_that_was_taken_back_already_is_left_alone(
    access: Access, bo_release: FakeBoRelease
) -> None:
    facts: dict[str, str] = {}
    FaultyRelease().begin(access, facts)
    access.releases.roll_back(access.log)

    assert FaultyRelease().clean_up(access, facts) == []
    assert bo_release.calls == ["deploy", "rollback"]


def test_a_release_that_somebody_installed_since_is_left_alone(access: Access, state: Path) -> None:
    facts: dict[str, str] = {}
    FaultyRelease().begin(access, facts)
    corrected = release(state / "releases/packages", "0.2.2")
    Environments(state / "releases").point("test", corrected)

    assert FaultyRelease().clean_up(access, facts) == []
    assert access.releases.current().name == "0.2.2"


def test_a_deployment_that_fails_is_not_the_incident(access: Access, bo_release: FakeBoRelease) -> None:
    bo_release.exit_code = 1

    with pytest.raises(
        DrillError, match=r"bo-release deploy test .*bo-0\.2\.1\.tar\.gz failed; .*bo-release\.log"
    ):
        FaultyRelease().begin(access, {})
    assert access.releases.current().name == "0.2.0"


def test_a_message_that_the_worker_refuses(access: Access, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, dict[str, object], str]] = []
    monkeypatch.setattr(
        access.broker, "publish", lambda key, body, name: sent.append((key, json.loads(body), name))
    )
    facts: dict[str, str] = {}
    UnreadableMessage().begin(access, facts)

    number = int(facts["document_id"])
    assert sent == [
        (
            "document.submitted",
            {
                "event_id": number * 10,
                "event_type": "document.submitted",
                "document_id": number,
                "environment": "test",
                "priority": "HIGH",
            },
            f"bo-test-event-{number * 10}",
        )
    ]
