from __future__ import annotations

from pathlib import Path

import pytest
from borelease.environments import Environments

from bodrill.errors import DrillError
from bodrill.incidents import (
    INCIDENTS,
    Access,
    DiskAlarm,
    ExpiredCertificate,
    FaultyRelease,
    FullTablespace,
    Incident,
    LockedTable,
    LostHistory,
)
from bodrill.lab import REPO

from .fakes import Bank, FakeBoRelease, FakeEdge, release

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
    for word in (
        "lock",
        "job",
        "tablespace",
        "disk",
        "alarm",
        "rabbit",
        "message",
        "release",
        "nginx",
        "typo",
        "table",
        "backup",
        "delete",
    ):
        assert word not in told


@each
def test_its_runbook_is_there(incident: Incident) -> None:
    assert (REPO / "docs/runbooks" / incident.runbook).is_file()


def test_a_locked_table_stops_uploads_and_nothing_else(access: Access) -> None:
    earlier = access.client.pay()
    LockedTable().begin(access, {})

    assert LockedTable().remains(access, {}) == ["a payment: the bank answers with error 503"]
    assert access.client.status(earlier) == "POSTED"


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


def test_every_payment_waits_while_rabbitmq_has_an_alarm(access: Access) -> None:
    facts: dict[str, str] = {}
    DiskAlarm().begin(access, facts)
    another = access.client.upload(access.client.file())

    number = facts["document_id"]
    assert DiskAlarm().remains(access, facts) == [f"payment {number} still says 'submitted'"]
    assert f"number {number} for example" in DiskAlarm().complaint(facts)
    assert DiskAlarm().clean_up(access, facts) == [
        "the limit for free disk space of rabbit-test, which is 1 GB again"
    ]
    assert [access.client.status(waiting) for waiting in (int(number), *another)] == ["POSTED"] * 2


def test_a_limit_that_somebody_has_chosen_stays(access: Access, bank: Bank) -> None:
    facts: dict[str, str] = {}
    DiskAlarm().begin(access, facts)
    access.broker.set_disk_limit(2_000_000_000)

    assert DiskAlarm().remains(access, facts) == []
    assert DiskAlarm().clean_up(access, facts) == []
    assert bank.disk_limit == 2_000_000_000


def test_somebody_elses_alarm_is_left_alone(access: Access, bank: Bank) -> None:
    bank.disk_limit = 50_000_000_000

    with pytest.raises(DrillError, match="has an alarm already"):
        DiskAlarm().begin(access, {})
    assert DiskAlarm().clean_up(access, {}) == []
    assert bank.disk_limit == 50_000_000_000


def test_a_payment_that_goes_through_is_not_the_incident(
    access: Access, bank: Bank, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(access.broker, "set_disk_limit", lambda limit: None)

    with pytest.raises(DrillError, match="payment 1 was decided, although RabbitMQ should take no messages"):
        DiskAlarm().begin(access, {})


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
    access.client.wait_for_decision(document_id, 1)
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


def test_what_came_in_since_has_to_stay(access: Access, bank: Bank) -> None:
    earlier = access.client.pay()
    facts: dict[str, str] = {}
    LostHistory().begin(access, facts)
    assert f"Payment {facts['document_id']} was decided today" in LostHistory().complaint(facts)
    assert LostHistory().remains(access, facts) == ["the history: 2 of 2 older entries are missing"]

    # The whole database put back to the moment before, with everything that came in later gone.
    bank.history.update((earlier, int(facts["document_id"])))
    del bank.statuses[int(facts["newer"])]
    assert LostHistory().remains(access, facts) == [
        "payment 3, which came in after the others had lost their history, is gone"
    ]


def test_a_history_with_other_entries_is_no_repair(access: Access, bank: Bank) -> None:
    access.client.pay()
    facts: dict[str, str] = {}
    LostHistory().begin(access, facts)
    bank.history.update((0, 2))
    assert LostHistory().remains(access, facts) == ["the history: the older entries are not what they were"]


def test_the_copy_goes_with_the_drill(access: Access, bank: Bank) -> None:
    facts: dict[str, str] = {}
    LostHistory().begin(access, facts)
    bank.history.add(int(facts["document_id"]))
    bank.copy_runs = True

    assert LostHistory().remains(access, facts) == []
    assert LostHistory().clean_up(access, facts) == ["the restored copy, which make copy-end removes"]
    assert not list(access.directory.glob("*.dmp"))


def test_without_a_backup_nothing_is_lost(access: Access, bank: Bank) -> None:
    bank.backed_up = False
    with pytest.raises(DrillError, match="needs one: make backup"):
        LostHistory().begin(access, {})
    assert bank.statuses == {}
