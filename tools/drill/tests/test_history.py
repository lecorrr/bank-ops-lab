from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from bobackup.podman import Done, Podman

from bodrill.errors import DrillError
from bodrill.history import Entries, History


class Oracle(Podman):
    """Answers every query with one row, and keeps what it was asked."""

    def __init__(self, answer: Done) -> None:
        super().__init__(self._run)
        self.answer = answer
        self.asked: list[str] = []

    def _run(self, argv: Sequence[str], stdin: str) -> Done:
        self.asked.append(f"{' '.join(argv)}\n{stdin}")
        return self.answer

    def save(self, container: str, argv: Sequence[str], path: Path) -> None:
        path.write_text(f"{' '.join(argv)} in {container}")

    def load(self, container: str, argv: Sequence[str], path: Path) -> None:
        self.asked.append(f"{container} reads {path.read_text()}")


def test_the_entries_up_to_a_number_are_counted_in_the_right_database() -> None:
    oracle = Oracle(Done(0, '"240","255","77"\n'))
    history = History(oracle, "BOTEST")

    assert history.entries(255) == Entries(rows=240, last=255, digest=77)
    assert "--env ORACLE_PDB_SID=BOTEST oracle sqlplus" in oracle.asked[-1]
    assert "WHERE id <= 255" in oracle.asked[-1]
    history.entries()
    assert "WHERE" not in oracle.asked[-1]


def test_the_history_goes_into_a_file_and_comes_back(tmp_path: Path) -> None:
    oracle = Oracle(Done(0, ""))
    history = History(oracle, "BOTEST")
    history.save(tmp_path / "saved.dmp")
    history.lose()
    history.put_back(tmp_path / "saved.dmp")

    asked = "\n".join(oracle.asked)
    assert (
        asked.index("expdp") < asked.index("TRUNCATE TABLE bo_owner.DOCUMENT_HISTORY;") < asked.index("impdp")
    )
    assert "oracle reads cat /opt/oracle/oradata/rows/rows.dmp in oracle" in asked


def test_a_copy_that_runs_is_removed() -> None:
    assert History(Oracle(Done(0, "true\n")), "BOTEST").remove_copy()
    assert not History(Oracle(Done(1, "", "no such container")), "BOTEST").remove_copy()


def test_a_backup_there_is_or_there_is_not() -> None:
    assert History(Oracle(Done(0, '"5"\n')), "BOTEST").has_a_backup()
    assert not History(Oracle(Done(0, '"never"\n')), "BOTEST").has_a_backup()


def test_what_oracle_says_is_what_the_drill_says() -> None:
    oracle = Oracle(Done(1, "ORA-01034: ORACLE not available\n"))
    with pytest.raises(DrillError, match=r"^SQL\*Plus: ORA-01034"):
        History(oracle, "BOTEST").entries()
