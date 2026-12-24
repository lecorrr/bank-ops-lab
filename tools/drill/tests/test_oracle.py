"""What does not need a database; the rest is in integration/test_oracle.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import oracledb
import pytest

from bodrill.errors import OracleError
from bodrill.oracle import Database


def refusing(code: int, message: str) -> Database:
    class Refusal(SimpleNamespace):
        def __str__(self) -> str:
            return message

    def connect() -> oracledb.Connection:
        raise oracledb.DatabaseError(Refusal(code=code))

    return Database(connect)


def test_an_error_of_oracle_keeps_its_number_and_fits_on_one_line() -> None:
    message = "ORA-01017: invalid credential\nHelp: https://docs.oracle.com/error-help/db/ora-01017/"

    with pytest.raises(OracleError, match=r"^Oracle: ORA-01017: invalid credential$") as caught:
        refusing(1017, message).free_share()
    assert caught.value.code == 1017


def test_a_database_that_is_away_says_why() -> None:
    message = "DPY-6005: cannot connect to database.\n[Errno 111] Connection refused"

    with pytest.raises(OracleError, match=r"cannot connect to database\. \[Errno 111\] Connection refused$"):
        refusing(0, message).release_documents()


@pytest.mark.parametrize(
    ("found", "repair"),
    [
        (("NO", 0, 0), ["ALTER DATABASE DATAFILE 32 AUTOEXTEND ON NEXT 10485760 MAXSIZE 34359721984"]),
        (("YES", 4 * 2**30, 10 * 2**20), []),
        (("YES", 34359721984, 10 * 2**20), []),
    ],
    ids=["nobody has repaired it", "repaired with another limit", "as it was"],
)
def test_a_repair_of_the_data_file_is_left_alone(found: tuple[Any, ...], repair: list[str]) -> None:
    connection = MagicMock()
    cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [(32, *found)]

    left = Database(lambda: connection).give_room_back(
        {"file_id": "32", "autoextend": "ON NEXT 10485760 MAXSIZE 34359721984"}
    )

    statements = [call.args[0] for call in cursor.execute.call_args_list]
    assert [text for text in statements if text.startswith("ALTER")] == repair
    assert len(left) == 1 + len(repair)


def test_only_a_missing_table_is_no_error_when_the_room_is_given_back() -> None:
    assert refusing(942, "ORA-00942: table or view does not exist").give_room_back({}) == []
    with pytest.raises(OracleError, match="ORA-00054"):
        refusing(54, "ORA-00054: resource busy").give_room_back({})
