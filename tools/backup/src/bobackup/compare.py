"""Whether a restored database holds what the running one held: how many rows each table of Business Online
had at one moment, and a hash over all of them."""

from __future__ import annotations

import re
from itertools import groupby

from bobackup.errors import BackupError
from bobackup.oracle import Instance

_COLUMNS = """
SELECT c.table_name, c.column_name, c.data_type
  FROM dba_tab_columns c
  JOIN dba_tables t ON t.owner = c.owner AND t.table_name = c.table_name
 WHERE c.owner = 'BO_OWNER'
 ORDER BY c.table_name, c.column_id"""

# How a value becomes the same text in both databases, whatever their sessions are set to.
_TEXTS = (
    (r"VARCHAR2|CHAR", "{}"),
    (r"NUMBER", "TO_CHAR({})"),
    (r"DATE", "TO_CHAR({}, 'YYYYMMDDHH24MISS')"),
    (r"TIMESTAMP\(\d\)", "TO_CHAR({}, 'YYYYMMDDHH24MISSFF')"),
    (r"TIMESTAMP\(\d\) WITH TIME ZONE", "TO_CHAR(SYS_EXTRACT_UTC({}), 'YYYYMMDDHH24MISSFF')"),
    (r"RAW", "RAWTOHEX({})"),
    (r"CLOB", "TO_CHAR(DBMS_LOB.GETLENGTH({}))"),
)

#: For each table how many rows it has, and their hash.
type Contents = dict[str, tuple[int, int]]


def contents(instance: Instance, pdb: str, scn: int | None = None) -> Contents:
    """What the tables hold now, or held at a moment that the database can still look back to."""
    columns = [(table, name, kind) for table, name, kind in instance.rows(_COLUMNS, pdb)]
    if not columns:
        raise BackupError(f"{pdb} in {instance.container} has no tables of Business Online")
    counts = [
        _count(table, [(name, kind) for _, name, kind in group], scn)
        for table, group in groupby(columns, key=lambda column: column[0])
    ]
    found = instance.rows("\nUNION ALL\n".join(counts), pdb)
    return {table: (int(rows), int(digest)) for table, rows, digest in found}


def differences(expected: Contents, restored: Contents) -> list[str]:
    found = []
    for table in sorted(expected.keys() | restored.keys()):
        before, after = expected.get(table), restored.get(table)
        if before == after:
            continue
        if before is None or after is None:
            found.append(f"{table} is only in the {'running' if after is None else 'restored'} database")
        elif before[0] != after[0]:
            found.append(f"{table} has {after[0]} rows instead of {before[0]}")
        else:
            found.append(f"{table} has other contents in its {before[0]} rows")
    return found


def _count(table: str, columns: list[tuple[str, str]], scn: int | None) -> str:
    # A line for each column, because SQL*Plus takes only so much in one.
    row = "\n || '|' || ".join(_as_text(f'"{name}"', kind) for name, kind in columns)
    moment = "" if scn is None else f" AS OF SCN {scn}"
    return (
        f"SELECT '{table}', TO_CHAR(COUNT(*)), TO_CHAR(NVL(SUM(ORA_HASH(\n{row}\n)), 0))"
        f'\n  FROM BO_OWNER."{table}"{moment}'
    )


def _as_text(column: str, kind: str) -> str:
    for known, text in _TEXTS:
        if re.fullmatch(known, kind):
            return text.format(column)
    raise BackupError(f"the comparison does not know the type {kind} of {column}")
