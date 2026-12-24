from __future__ import annotations

import pytest

from bobackup.compare import contents, differences
from bobackup.errors import BackupError
from bobackup.oracle import Instance

from .fakes import FakePodman


def test_the_contents_are_counted_and_hashed_as_they_were_at_a_moment(podman: FakePodman) -> None:
    podman.on(
        "oracle",
        "dba_tab_columns",
        '"DOCUMENTS","ID","NUMBER"\n"DOCUMENTS","CREATED_AT","TIMESTAMP(6) WITH TIME ZONE"\n'
        '"STATEMENTS","CONTENT","CLOB"\n"flyway_schema_history","installed_on","TIMESTAMP(6)"',
    )
    podman.on(
        "oracle", "ORA_HASH", '"DOCUMENTS","12","77"\n"STATEMENTS","0","0"\n"flyway_schema_history","6","5"'
    )

    found = contents(Instance(podman, "oracle"), "BOPROD", scn=4999)

    assert found == {"DOCUMENTS": (12, 77), "STATEMENTS": (0, 0), "flyway_schema_history": (6, 5)}
    query = podman.scripts("oracle")[-1]
    assert query.count("AS OF SCN 4999") == 3
    assert (
        "TO_CHAR(\"ID\")\n || '|' || TO_CHAR(SYS_EXTRACT_UTC(\"CREATED_AT\"), 'YYYYMMDDHH24MISSFF')" in query
    )
    assert 'TO_CHAR(DBMS_LOB.GETLENGTH("CONTENT"))' in query
    assert 'FROM BO_OWNER."flyway_schema_history"' in query


def test_a_type_that_the_comparison_does_not_know_is_named(podman: FakePodman) -> None:
    podman.on("oracle", "dba_tab_columns", '"DOCUMENTS","PLACE","SDO_GEOMETRY"')
    with pytest.raises(BackupError, match='SDO_GEOMETRY of "PLACE"'):
        contents(Instance(podman, "oracle"), "BOPROD")


def test_a_database_without_the_application_is_no_proof(podman: FakePodman) -> None:
    podman.on("oracle", "dba_tab_columns", "")
    with pytest.raises(BackupError, match="BOPROD in oracle has no tables"):
        contents(Instance(podman, "oracle"), "BOPROD")


def test_every_difference_is_told() -> None:
    before = {"A": (1, 1), "B": (2, 2), "C": (3, 3), "D": (4, 4)}
    after = {"A": (1, 1), "B": (1, 9), "C": (3, 9), "E": (5, 5)}
    assert differences(before, after) == [
        "B has 1 rows instead of 2",
        "C has other contents in its 3 rows",
        "D is only in the running database",
        "E is only in the restored database",
    ]
    assert differences(before, before) == []
