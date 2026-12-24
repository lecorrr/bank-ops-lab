"""An Oracle instance in a container, and what its DBA asks SQL*Plus and RMAN to do there."""

from __future__ import annotations

import csv
import re

from bobackup.errors import OracleError
from bobackup.podman import Done, Podman

_STOP_AT_AN_ERROR = "WHENEVER OSERROR EXIT FAILURE\nWHENEVER SQLERROR EXIT FAILURE\n"
_ROWS_ONLY = "SET MARKUP CSV ON QUOTE ON\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0 TAB OFF\n"
# RMAN's own frame around the messages that matter.
_FRAME = ("RMAN-00569", "RMAN-00571")
_RMAN_FAILED = "ERROR MESSAGE STACK FOLLOWS"


class Instance:
    def __init__(self, podman: Podman, container: str) -> None:
        self._podman = podman
        self.container = container

    def sql(self, script: str, pdb: str | None = None) -> str:
        """Runs SQL*Plus as SYSDBA, in the root or in a pluggable database, and stops at the first error."""
        done = self._podman.exec(
            self.container,
            ["sqlplus", "-s", "-l", "/", "as", "sysdba"],
            f"{_STOP_AT_AN_ERROR}{script}\n",
            {"ORACLE_PDB_SID": pdb} if pdb else None,
        )
        if done.code != 0:
            raise OracleError(_messages("SQL*Plus", done))
        return done.out

    def rows(self, query: str, pdb: str | None = None) -> list[list[str]]:
        printed = self.sql(f"{_ROWS_ONLY}{query};", pdb)
        return [row for row in csv.reader(printed.splitlines()) if row]

    def row(self, query: str, pdb: str | None = None) -> list[str]:
        """The one row of an answer. A row with nothing but a NULL is an empty line, and none here."""
        found = self.rows(query, pdb)
        if len(found) != 1:
            raise OracleError(f"{len(found)} rows instead of one for {' '.join(query.split())}")
        return found[0]

    def rman(self, script: str) -> str:
        done = self._podman.exec(
            self.container,
            ["rman", "target", "/"],
            f"{script}\n",
            {"NLS_DATE_FORMAT": "YYYY-MM-DD HH24:MI:SS"},
        )
        if done.code != 0 or _RMAN_FAILED in done.out:
            raise OracleError(_messages("RMAN", done))
        return done.out

    def write(self, path: str, text: str) -> None:
        done = self._podman.exec(self.container, ["sh", "-c", f"cat > {path}"], text)
        if done.code != 0:
            raise OracleError(f"{self.container} does not take {path}: {done.err.strip()}")

    def shell(self, command: str) -> str:
        done = self._podman.exec(self.container, ["sh", "-c", command])
        if done.code != 0:
            raise OracleError(f"{self.container}: {done.err.strip() or f'exit {done.code}'}")
        return done.out


def _messages(tool: str, done: Done) -> str:
    """The lines with an error number. What stands around them is in the log."""
    lines = [
        line.strip()
        for line in done.out.splitlines()
        if re.match(r"\s*(ORA|RMAN|SP2)-\d+", line) and not line.strip().startswith(_FRAME)
    ]
    return f"{tool}: {' '.join(lines) or done.err.strip() or done.out.strip()[-500:] or f'exit {done.code}'}"
