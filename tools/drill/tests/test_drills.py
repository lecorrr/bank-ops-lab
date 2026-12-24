from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bodrill.drills import Drills
from bodrill.errors import DrillError, NotServedError
from bodrill.incidents import (
    INCIDENTS,
    Access,
    Facts,
    FaultyRelease,
    FullTablespace,
    Incident,
    UnreadableMessage,
)
from bodrill.monitoring import Alert
from bodrill.oracle import COPY
from bodrill.records import Records

from .fakes import Bank

pytestmark = pytest.mark.usefixtures("kyiv")

ALERT = Alert(
    datetime(2026, 12, 24, 12, 8, tzinfo=UTC), "High", "Payments wait for B2's rules", "workflow-test"
)


class Desk:
    """Somebody with a terminal, a clock that moves a minute per look, and the pretended lab."""

    def __init__(self, access: Access, directory: Path) -> None:
        self.access = access
        self.clock = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
        self.printed: list[str] = []
        self.slept: list[float] = []
        self.asked: list[str] = []
        self.zabbix_answers = True
        self.records = Records(directory / "drills", self.now)
        self.drills = Drills(
            records=self.records,
            reach=self.reach,
            alerts=self.alerts,
            postmortems=directory / "postmortems",
            say=self.printed.append,
            choose=lambda incidents: incidents[0],
            sleep=self.slept.append,
        )

    def now(self) -> datetime:
        self.clock += timedelta(minutes=1)
        return self.clock

    def reach(self, environment: str) -> Access:
        self.asked.append(environment)
        return self.access

    def alerts(self, group: str, since: datetime, until: datetime) -> Sequence[Alert]:
        if not self.zabbix_answers:
            raise DrillError("Zabbix does not answer")
        assert group == "bankops/test"
        assert since < until
        return [ALERT]

    def read(self) -> str:
        text = "\n".join(self.printed)
        self.printed.clear()
        return text

    def postmortem(self) -> str:
        (path,) = (self.records.directory.parent / "postmortems").iterdir()
        return path.read_text(encoding="utf-8")


@pytest.fixture
def desk(access: Access, tmp_path: Path) -> Desk:
    return Desk(access, tmp_path)


def test_a_drill_from_its_ticket_to_its_postmortem(desk: Desk, bank: Bank) -> None:
    desk.drills.start("payment-stuck")

    ticket = desk.read()
    (number,) = bank.sent_unread
    assert "INC-0001, 2026-12-24 14:02, test" in ticket
    assert "ТОВ «Лаб Зерно» (40000001), who uses https://bo-test.localhost:9443:" in ticket
    assert f"Payment {number} still says 'submitted'." in ticket
    assert UnreadableMessage.cause.split(".", maxsplit=1)[0] not in ticket

    desk.drills.check()
    unresolved = desk.read()
    assert "INC-0001 is open, reported 1 minute ago." in unresolved
    assert f"  - payment {number} still says 'submitted'" in unresolved
    assert "dead-letter" in unresolved
    assert "the worker does not know" not in unresolved

    desk.access.database.send_event_again(number)
    desk.access.broker.purge("b2.dead-letter")
    desk.drills.check()
    resolved = desk.read()
    assert "INC-0001 is resolved, 3 minutes after it began." in resolved
    assert "a field that b2-worker does not know" in resolved
    assert "docs/runbooks/stuck-payment.md" in resolved
    assert "Left over" not in resolved
    assert "- 14:08 Zabbix, High: Payments wait for B2's rules (workflow-test)." in desk.postmortem()
    assert desk.records.current() is None


def test_the_clients_file_comes_with_the_ticket(desk: Desk, bank: Bank) -> None:
    desk.drills.start("uploads-refused")

    file = desk.access.directory / "uploads-refused.xml"
    assert f"Attached: {file}" in desk.read()
    with pytest.raises(NotServedError, match="error 503"):
        desk.access.client.upload(file.read_bytes())


def test_the_client_has_tried_several_times_before_there_is_a_ticket(desk: Desk, bank: Bank) -> None:
    desk.drills.start("list-fails")

    assert bank.errors >= 5


def test_the_check_waits_for_the_load_balancer(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.drills.start("list-fails")
    desk.access.releases.roll_back(desk.access.log)
    looks = iter([["not yet"], ["not yet"], []])
    monkeypatch.setattr(FaultyRelease, "remains", lambda *_: next(looks))
    desk.slept.clear()
    desk.drills.check()

    assert "INC-0001 is resolved" in desk.read()
    assert desk.slept == [5, 5]


def test_the_check_does_not_wait_for_ever(desk: Desk) -> None:
    desk.drills.start("payment-stuck")
    desk.slept.clear()
    desk.drills.check()

    assert sum(desk.slept) == 45


def test_a_client_who_does_not_get_through_has_trouble_too(desk: Desk, bank: Bank) -> None:
    desk.drills.start("payment-stuck")
    bank.waiting = 1000
    desk.read()
    desk.drills.check()

    assert "  - the bank answers with error 503" in desk.read()


def test_what_the_repair_forgot_is_named_and_removed(desk: Desk, bank: Bank) -> None:
    desk.drills.start("uploads-refused")
    # The file may grow again, and the copy that took the room is still there.
    bank.grows = True
    desk.read()
    desk.drills.check()

    assert f"Left over from the incident, and gone now: the table BO_OWNER.{COPY}" in desk.read()


def test_only_one_drill_at_a_time(desk: Desk) -> None:
    desk.drills.start("payment-stuck")

    with pytest.raises(DrillError, match="INC-0001 is not over: make drill-check"):
        desk.drills.start("uploads-refused")


def test_there_is_no_drill_on_an_environment_that_is_down(desk: Desk, bank: Bank) -> None:
    bank.waiting = 1000

    with pytest.raises(DrillError, match="test does not serve its clients as it is"):
        desk.drills.start("uploads-refused")
    assert desk.records.all() == []


def test_a_start_that_fails_puts_everything_back(desk: Desk, bank: Bank) -> None:
    bank.room = 1_000_000

    with pytest.raises(DrillError, match="still took 6000 payments"):
        desk.drills.start("uploads-refused")
    assert bank.grows
    assert "Putting everything back" in desk.read()
    (drill,) = desk.records.all()
    assert drill.state == "broke off"


def test_ctrl_c_puts_everything_back(desk: Desk, bank: Bank, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(desk.access.client, "upload", interrupted)
    monkeypatch.setattr(desk.access.client, "pay", lambda: 1)
    with pytest.raises(KeyboardInterrupt):
        desk.drills.start("uploads-refused")
    assert bank.grows
    assert desk.records.current() is None


def test_a_fault_that_nobody_sees_is_no_drill(
    desk: Desk, bank: Bank, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FullTablespace, "remains", lambda *_: [])

    with pytest.raises(DrillError, match="the fault does not show from the outside"):
        desk.drills.start("uploads-refused")
    assert sum(desk.slept) == 60
    assert bank.grows


def test_when_not_even_that_works_the_drill_stays_open(
    desk: Desk, bank: Bank, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(message: str) -> object:
        def raise_it(*_: object) -> None:
            raise DrillError(message)

        return raise_it

    monkeypatch.setattr(desk.access.database, "fill", fail("Oracle: ORA-03113"))
    monkeypatch.setattr(desk.access.database, "give_room_back", fail("Oracle: ORA-12541"))
    with pytest.raises(
        DrillError, match=r"ORA-03113\. Not everything is back either: .*ORA-12541\. make drill-end"
    ):
        desk.drills.start("uploads-refused")
    monkeypatch.undo()

    with pytest.raises(DrillError, match="the start of INC-0001 broke off; make drill-end"):
        desk.drills.check()
    desk.read()
    assert not desk.access.database.give_room_back({"autoextend": "ON"})
    bank.grows = False
    desk.drills.end()
    assert bank.grows
    assert "INC-0001 never began. The lab is as it was before." in desk.read()
    assert desk.records.current() is None


def test_ending_a_drill_repairs_it_and_tells(desk: Desk, bank: Bank) -> None:
    desk.drills.start("list-fails")
    desk.read()
    desk.drills.end()

    told = desk.read()
    assert not bank.list_fails
    assert "INC-0001 is given up, 2 minutes after it began." in told
    assert "a typo in the query" in told
    assert told.endswith(
        "docs/runbooks/bad-release.md leads to this cause and repairs it. To do that yourself:\n\n"
        "    make drill DRILL=list-fails"
    )
    assert not desk.drills.postmortems.exists()


def test_a_client_that_is_still_not_served_keeps_the_drill_open(desk: Desk, bank: Bank) -> None:
    desk.drills.start("uploads-refused")
    bank.waiting = 1000

    with pytest.raises(DrillError, match=r"the client still has trouble: .*error 503\. make smoke ENV=test"):
        desk.drills.end()
    assert desk.records.current() is not None


def test_a_postmortem_without_zabbix_says_what_is_missing(desk: Desk) -> None:
    desk.zabbix_answers = False
    desk.drills.start("list-fails")
    desk.access.releases.roll_back(desk.access.log)
    desk.drills.check()

    assert "The alerts are missing in it: Zabbix does not answer" in desk.read()
    assert "| First alert | none |" in desk.postmortem()


def test_nothing_to_check_or_to_end(desk: Desk) -> None:
    with pytest.raises(DrillError, match="no drill is open; make drill starts one"):
        desk.drills.check()
    with pytest.raises(DrillError, match="no drill is open; make drill starts one"):
        desk.drills.end()
    with pytest.raises(DrillError, match="there is no incident coffee; make drills lists them"):
        desk.drills.start("coffee")


class Quick(Incident):
    """An incident that is over at the next look."""

    environment = "test"
    symptom, title, start, cause, runbook = "s", "t", "b", "c", "r.md"

    def __init__(self, key: str) -> None:
        self.key = key  # type: ignore[misc]
        self.lasts = False

    def complaint(self, facts: Facts) -> str:
        return "something"

    def begin(self, lab: Access, facts: Facts) -> None:
        self.lasts = True

    def remains(self, lab: Access, facts: Facts) -> list[str]:
        remains, self.lasts = self.lasts, False
        return ["trouble"] if remains else []

    def clean_up(self, lab: Access, facts: Facts) -> list[str]:
        return []


def test_the_next_drill_is_a_new_one_and_later_the_oldest(desk: Desk) -> None:
    desk.drills.incidents = [Quick("a"), Quick("b")]
    for _ in range(5):
        desk.drills.start()
        desk.drills.check()

    assert [drill.incident for drill in desk.records.all()] == ["a", "b", "a", "b", "a"]


def test_an_incident_that_was_given_up_comes_again(desk: Desk) -> None:
    desk.drills.incidents = [Quick("a"), Quick("b")]
    desk.drills.start()
    desk.drills.end()
    desk.drills.start()

    assert [drill.incident for drill in desk.records.all()] == ["a", "a"]


def test_the_list_tells_symptoms_and_results_only(desk: Desk) -> None:
    desk.drills.start("list-fails")
    desk.drills.end()
    desk.drills.start("payment-stuck")
    desk.read()
    desk.drills.show()

    text = desk.read()
    assert "list-fails       test  The list of payments does not open" in text
    assert "INC-0001, 2026-12-24: given up" in text
    assert "INC-0002, 2026-12-24: open" in text

    number = int(desk.records.all()[1].facts["document_id"])
    desk.access.database.send_event_again(number)
    desk.access.broker.purge("b2.dead-letter")
    desk.drills.check()
    desk.read()
    desk.drills.show()
    assert "INC-0002, 2026-12-24: resolved after 2 minutes" in desk.read()
    assert text.count("not tried yet") == len(INCIDENTS) - 2
    assert all(incident.cause not in text and incident.title not in text for incident in INCIDENTS)
