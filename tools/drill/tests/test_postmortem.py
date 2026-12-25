from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bodrill import postmortem
from bodrill.incidents import INCIDENTS, Incident, LockedTable
from bodrill.monitoring import Alert
from bodrill.records import Drill

BEGAN = datetime(2026, 12, 24, 12, 2, tzinfo=UTC)
OVER = BEGAN + timedelta(minutes=29)


pytestmark = pytest.mark.usefixtures("kyiv")


def drill() -> Drill:
    return Drill(
        number=3,
        incident="uploads-hang",
        environment="prod",
        release="0.2.0",
        state="resolved",
        began_at=BEGAN,
        reported_at=BEGAN + timedelta(minutes=1),
        ended_at=OVER,
    )


def alert(minute: int, name: str = "bo-web does not answer through the edge (status 503)") -> Alert:
    return Alert(BEGAN + timedelta(minutes=minute), "High", name, "edge01")


def test_the_draft_has_the_facts_in_their_order() -> None:
    text = postmortem.draft(drill(), LockedTable(), "Nothing works.", [alert(4)])

    assert text.startswith("# A report locked the payments table\n\nINC-0003, 2026-12-24")
    assert "| Environment | prod, Business Online 0.2.0 |" in text
    assert "| First alert | 14:06, 4 minutes after it began: bo-web does not answer" in text
    assert "| Over | 14:31, 29 minutes after it began |" in text
    assert "> Nothing works." in text
    timeline = text.partition("## Timeline\n\n")[2].partition("\n\n")[0]
    assert timeline.splitlines() == [
        "- 14:02 The job BO_MONTHLY_TOTALS starts and locks the documents table.",
        "- 14:03 The client reports it (INC-0003).",
        "- 14:06 Zabbix, High: bo-web does not answer through the edge (status 503) (edge01).",
        "- 14:31 The client is served again.",
    ]


def test_a_draft_says_when_nothing_was_noticed() -> None:
    assert "| First alert | none |" in postmortem.draft(drill(), LockedTable(), "Nothing works.", [])


def test_a_flood_of_alerts_is_cut_short() -> None:
    alerts = [alert(minute, f"alert {minute}") for minute in range(2, 17)]
    text = postmortem.draft(drill(), LockedTable(), "Nothing works.", alerts)

    assert "alert 13 (edge01)" in text
    assert "alert 14" not in text
    assert "- 3 more alerts, which Zabbix lists." in text
    assert "more alerts" not in postmortem.draft(drill(), LockedTable(), "Nothing works.", alerts[:12])


@pytest.mark.parametrize("incident", INCIDENTS, ids=lambda incident: incident.key)
def test_every_incident_has_the_words_for_its_draft(incident: Incident) -> None:
    text = postmortem.draft(drill(), incident, "Nothing works.", [])

    assert text.startswith(f"# {incident.title}\n")
    assert f"- 14:02 {incident.start}." in text
    cause = text.partition("## Cause\n\n")[2].partition("\n\n")[0]
    assert cause.replace("\n", " ") == incident.cause
    assert max(map(len, cause.splitlines())) <= 110


def test_the_postmortems_know_the_last_number_that_was_given(tmp_path: Path) -> None:
    assert postmortem.highest_number(tmp_path) == 0
    (tmp_path / "2026-12-24-uploads-hang-2.md").write_text("INC-0007, 2026-12-24. The same one as INC-0003.")
    (tmp_path / "2026-12-24-payment-stuck.md").write_text("INC-0005, 2026-12-24. A drill.")
    assert postmortem.highest_number(tmp_path) == 7


def test_a_postmortem_is_never_overwritten(tmp_path: Path) -> None:
    first = postmortem.save("first", tmp_path / "postmortems", drill())
    second = postmortem.save("second", tmp_path / "postmortems", drill())

    assert (first.name, second.name) == ("2026-12-24-uploads-hang.md", "2026-12-24-uploads-hang-2.md")
    assert first.read_text(encoding="utf-8") == "first"


@pytest.mark.parametrize(("seconds", "text"), [(10, "1 minute"), (89, "1 minute"), (91, "2 minutes")])
def test_minutes(seconds: int, text: str) -> None:
    assert postmortem.minutes(BEGAN, BEGAN + timedelta(seconds=seconds)) == text
