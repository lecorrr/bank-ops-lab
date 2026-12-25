from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bodrill.errors import DrillError
from bodrill.records import Records, SavedFacts

NOON = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


@pytest.fixture
def records(tmp_path: Path) -> Records:
    return Records(tmp_path / "drills", lambda: NOON)


def test_one_drill_at_a_time_is_open(records: Records) -> None:
    assert records.current() is None
    first = records.start("uploads-hang", "prod", "0.2.0")
    records.end(first, "resolved")
    second = records.start("payments-wait", "test", "0.2.0")
    records.report(second)

    assert [drill.ticket for drill in records.all()] == ["INC-0001", "INC-0002"]
    assert records.current() == second


def test_a_new_lab_goes_on_after_the_incidents_that_are_written_up(tmp_path: Path) -> None:
    records = Records(tmp_path / "drills", lambda: NOON, written_up=lambda: 7)
    records.end(records.start("uploads-hang", "prod", "0.2.0"), "resolved")
    records.start("payments-wait", "test", "0.2.0")

    assert [drill.ticket for drill in records.all()] == ["INC-0008", "INC-0009"]


def test_a_start_that_broke_off_with_the_desktop_is_not_over(records: Records) -> None:
    records.start("uploads-hang", "prod", "0.2.0")

    current = records.current()
    assert current is not None
    assert (current.state, current.reported) == ("starting", NOON)
    with pytest.raises(ValueError, match="INC-0001 is not over"):
        _ = current.over


def test_each_fact_is_on_the_disk_at_once(records: Records) -> None:
    drill = records.start("payments-wait", "test", "0.2.0")
    facts = SavedFacts(records, drill)
    facts["relay"] = "stopped"
    facts["document_id"] = "85"
    assert records.all()[0].facts == dict(facts) == {"relay": "stopped", "document_id": "85"}

    del facts["relay"]
    assert records.all()[0].facts == dict(facts) == {"document_id": "85"}
    assert len(facts) == 1


def test_a_record_reaches_the_disk_with_its_content_and_its_name(
    records: Records, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced = []

    def fsync(descriptor: int) -> None:
        path = Path(f"/proc/self/fd/{descriptor}").readlink()
        content = (
            sorted(p.name for p in path.iterdir()) if path.is_dir() else path.read_text(encoding="utf-8")
        )
        synced.append((path.name, content))

    monkeypatch.setattr(os, "fsync", fsync)
    records.start("payments-wait", "test", "0.2.0")

    record = (records.directory / "0001.json").read_text(encoding="utf-8")
    assert synced == [("0001.new", record), ("drills", ["0001.json"])]


@pytest.mark.parametrize("content", ["", '{"number": 1}', '{"weather": "fine"}'])
def test_a_file_that_is_no_record_is_named(records: Records, content: str) -> None:
    records.start("payments-wait", "test", "0.2.0")
    (records.directory / "0001.json").write_text(content, encoding="utf-8")

    with pytest.raises(DrillError, match=r"0001\.json is not a drill's record"):
        records.current()


def test_a_record_with_a_field_from_nowhere_is_refused(records: Records) -> None:
    records.start("payments-wait", "test", "0.2.0")
    path = records.directory / "0001.json"
    path.write_text(path.read_text(encoding="utf-8").replace("{", '{"weather": "fine",', 1), encoding="utf-8")

    with pytest.raises(DrillError, match="is not a drill's record"):
        records.current()


def test_times_are_whole_seconds_of_the_clock(tmp_path: Path) -> None:
    before = datetime.now(tz=UTC)
    began = Records(tmp_path).start("payments-wait", "test", "0.2.0").began_at

    assert before - timedelta(seconds=1) < began <= datetime.now(tz=UTC)
    assert began.microsecond == 0
