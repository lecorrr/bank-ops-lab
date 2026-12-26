"""How Oracle's errors read in the log. The rest of the adapter is tested against a real one."""

from __future__ import annotations

import oracledb

from b2side.errors import StoreUnavailableError
from b2side.oracle_store import _translate

BROKEN_FILE = """\
ORA-01187: cannot read from file  because it failed verification tests
ORA-01110: data file 1027: '/opt/oracle/oradata/FREE/BOPROD/temp01.dbf'
ORA-06512: at line 1
Help: https://docs.oracle.com/error-help/db/ora-01187/"""


def test_an_error_names_the_file_that_it_is_about() -> None:
    error = _translate(oracledb.DatabaseError(BROKEN_FILE))

    assert isinstance(error, StoreUnavailableError)
    assert str(error) == (
        "database call failed: ORA-01187: cannot read from file  because it failed verification tests"
        " ORA-01110: data file 1027: '/opt/oracle/oradata/FREE/BOPROD/temp01.dbf'"
    )
