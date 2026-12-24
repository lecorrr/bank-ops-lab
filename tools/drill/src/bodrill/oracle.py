"""What a drill does to the database of one environment, and what it asks there. It connects as SYSTEM, the
way a DBA would, through the port that Oracle has on the desktop's loopback.

Two faults: a job that keeps the documents table to itself, and a copy of that table which takes all the
room the tablespace has. Both are things that people do to databases.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from typing import Any

import oracledb

from bodrill.errors import DrillError, OracleError

JOB = "BO_DAILY_STATEMENT"
COPY = "DOCUMENTS_COPY"
#: The statement job keeps its lock this long, so a drill that nobody ends is over by itself.
_HOLD_MIN = 6 * 60

# In the schema of the application, where a report on its tables belongs.
_START_JOB = f"""
BEGIN
  DBMS_SCHEDULER.CREATE_JOB(
    job_name   => 'BO_OWNER.{JOB}',
    job_type   => 'PLSQL_BLOCK',
    job_action => 'BEGIN LOCK TABLE bo_owner.documents IN EXCLUSIVE MODE; '
                  || 'FOR i IN 1 .. {_HOLD_MIN} LOOP DBMS_SESSION.SLEEP(60); END LOOP; END;',
    comments   => 'Daily statement for the accounting department',
    enabled    => TRUE);
END;"""
_JOBS = "SELECT COUNT(*) FROM dba_scheduler_jobs WHERE owner = 'BO_OWNER' AND job_name = :job"
_JOB_STATE = """
SELECT NVL(MAX(state), 'gone')
  FROM dba_scheduler_jobs
 WHERE owner = 'BO_OWNER' AND job_name = :job"""
_STOP_JOB = f"""
DECLARE
  unknown_job EXCEPTION;
  not_running EXCEPTION;
  PRAGMA EXCEPTION_INIT(unknown_job, -27475);
  PRAGMA EXCEPTION_INIT(not_running, -27366);
BEGIN
  BEGIN
    DBMS_SCHEDULER.STOP_JOB(job_name => 'BO_OWNER.{JOB}', force => TRUE);
  EXCEPTION
    WHEN unknown_job OR not_running THEN NULL;
  END;
  BEGIN
    DBMS_SCHEDULER.DROP_JOB(job_name => 'BO_OWNER.{JOB}', force => TRUE);
  EXCEPTION
    WHEN unknown_job THEN NULL;
  END;
END;"""
_LOCKED = """
SELECT COUNT(*)
  FROM v$locked_object l
  JOIN dba_objects o ON o.object_id = l.object_id
 WHERE o.owner = 'BO_OWNER' AND o.object_name = 'DOCUMENTS' AND l.locked_mode = 6"""

_FILES = """
SELECT f.file_id, f.autoextensible, f.maxbytes, f.increment_by * t.block_size
  FROM dba_data_files f
  JOIN dba_tablespaces t ON t.tablespace_name = f.tablespace_name
  JOIN dba_users u ON u.default_tablespace = f.tablespace_name
 WHERE u.username = 'BO_OWNER'
 ORDER BY f.file_id"""
_TABLESPACE = "SELECT default_tablespace FROM dba_users WHERE username = 'BO_OWNER'"
# The room that is left, against all the room there can be.
_FREE_SHARE = """
SELECT (files.growth + NVL(gaps.bytes, 0)) / files.most
  FROM (SELECT SUM(CASE autoextensible WHEN 'YES' THEN GREATEST(maxbytes - bytes, 0) ELSE 0 END) AS growth,
               SUM(CASE autoextensible WHEN 'YES' THEN GREATEST(maxbytes, bytes) ELSE bytes END) AS most
          FROM dba_data_files
         WHERE tablespace_name = :tablespace) files
 CROSS JOIN (SELECT SUM(bytes) AS bytes
               FROM dba_free_space
              WHERE tablespace_name = :tablespace) gaps"""
_CREATE_COPY = f"CREATE TABLE bo_owner.{COPY} AS SELECT * FROM bo_owner.documents WHERE 1 = 0"
_DROP_COPY = f"DROP TABLE bo_owner.{COPY} PURGE"
# Extents of three sizes, the large ones first, until not even the smallest fits. A new table has no
# segment yet, and Oracle has an error of its own for the first extent of one.
_TAKE_THE_ROOM = f"""
DECLARE
  no_room_for_more  EXCEPTION;
  no_room_for_first EXCEPTION;
  PRAGMA EXCEPTION_INIT(no_room_for_more, -1653);
  PRAGMA EXCEPTION_INIT(no_room_for_first, -1658);
BEGIN
  FOR piece IN (SELECT column_value AS amount FROM TABLE(sys.odcivarchar2list('8M', '1M', '64K'))) LOOP
    BEGIN
      LOOP
        EXECUTE IMMEDIATE 'ALTER TABLE bo_owner.{COPY} ALLOCATE EXTENT (SIZE ' || piece.amount || ')';
      END LOOP;
    EXCEPTION
      WHEN no_room_for_more OR no_room_for_first THEN NULL;
    END;
  END LOOP;
END;"""

_NO_GROWTH = "OFF"
_UNKNOWN_TABLE = 942


class Database:
    def __init__(
        self, connect: Callable[[], oracledb.Connection], sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self._connect = connect
        self._sleep = sleep

    @classmethod
    def of(cls, pdb: str, password: str, address: str = "127.0.0.1:1521") -> Database:
        return cls(lambda: oracledb.connect(user="system", password=password, dsn=f"{address}/{pdb}"))

    # The table that nobody else gets

    def hold_documents(self, within_s: float = 120) -> None:
        """Starts the statement job and waits until it has the table. The lab's image lets one job run at a
        time (JOB_QUEUE_PROCESSES=1), so one of Oracle's own may have to finish first."""
        self._run(_START_JOB)
        deadline = time.monotonic() + within_s
        while not self.documents_are_held():
            if time.monotonic() > deadline:
                state = self._value(_JOB_STATE, {"job": JOB})
                raise DrillError(f"{JOB} has no lock after {within_s:.0f} seconds; the job is {state}")
            self._sleep(1)

    def documents_are_held(self) -> bool:
        return bool(self._value(_LOCKED))

    def release_documents(self) -> list[str]:
        """Ends the job, and says so if there was one."""
        found = self._value(_JOBS, {"job": JOB})
        self._run(_STOP_JOB)
        return [f"the job BO_OWNER.{JOB}"] if found else []

    # The tablespace without room

    def fill(self, facts: MutableMapping[str, str]) -> None:
        """Stops the data file from growing, then lets a copy of the documents take the room that is left."""
        files = self._rows(_FILES)
        if len(files) != 1:
            raise DrillError(f"the tablespace of BO_OWNER has {len(files)} data files; the drill knows one")
        facts["file_id"] = str(files[0][0])
        facts["autoextend"] = _growth(files[0])
        self._run(f"ALTER DATABASE DATAFILE {int(facts['file_id'])} AUTOEXTEND OFF")
        self._run(_CREATE_COPY)
        self._run(_TAKE_THE_ROOM)

    def free_share(self) -> float:
        """How much of the room that the tablespace can ever have is left, from 0 to 1."""
        tablespace = self._value(_TABLESPACE)
        return float(self._value(_FREE_SHARE, {"tablespace": tablespace}))

    def give_room_back(self, facts: Mapping[str, str]) -> list[str]:
        """Puts back what fill() has changed and nobody has repaired, and says what that was. A file that may
        grow again, only up to another limit than before, is somebody's repair and stays."""
        found = []
        try:
            self._run(_DROP_COPY)
            found.append(f"the table BO_OWNER.{COPY}")
        except OracleError as e:
            if e.code != _UNKNOWN_TABLE:
                raise
        if "autoextend" in facts:
            file_id, before = int(facts["file_id"]), facts["autoextend"]
            now = next((_growth(file) for file in self._rows(_FILES) if file[0] == file_id), before)
            if now == _NO_GROWTH != before:
                self._run(f"ALTER DATABASE DATAFILE {file_id} AUTOEXTEND {before}")
                found.append(f"AUTOEXTEND of data file {file_id}, which was {now} and is {before} again")
        return found

    # The event of one payment

    def lose_event(self, document_id: int) -> int:
        """Marks the event of a payment as sent, though nobody has sent it. Returns the event's number."""
        with self._session() as cursor:
            event = cursor.var(int)
            cursor.execute(
                "UPDATE bo_owner.document_events SET published_at = SYSTIMESTAMP"
                " WHERE document_id = :document_id AND event_type = 'document.submitted'"
                "   AND published_at IS NULL"
                " RETURNING id INTO :event",
                {"document_id": document_id, "event": event},
            )
            if cursor.rowcount != 1:
                raise DrillError(f"payment {document_id} has no event that still waits to be sent")
            return int(event.getvalue()[0])

    def send_event_again(self, document_id: int) -> bool:
        """What the runbook says: the relay sends every event that has no time of sending. False when the
        payment has been decided since, so that nothing is left to send."""
        with self._session() as cursor:
            cursor.execute(
                "UPDATE bo_owner.document_events SET published_at = NULL"
                " WHERE document_id = :document_id AND event_type = 'document.submitted'"
                "   AND document_id IN (SELECT id FROM bo_owner.documents WHERE status = 'SUBMITTED')",
                {"document_id": document_id},
            )
            return bool(cursor.rowcount)

    @contextmanager
    def _session(self) -> Iterator[oracledb.Cursor]:
        """One transaction, which is committed unless something goes wrong in it."""
        try:
            with self._connect() as connection, connection.cursor() as cursor:
                yield cursor
                connection.commit()
        except oracledb.Error as e:
            lines = [line for line in str(e).splitlines() if not line.startswith("Help: ")]
            raise OracleError(_code(e), f"Oracle: {' '.join(lines)}") from e

    def _run(self, statement: str) -> None:
        with self._session() as cursor:
            cursor.execute(statement)

    def _rows(self, query: str, parameters: Mapping[str, Any] | None = None) -> list[tuple[Any, ...]]:
        with self._session() as cursor:
            cursor.execute(query, dict(parameters or {}))
            return list(cursor.fetchall())

    def _value(self, query: str, parameters: Mapping[str, Any] | None = None) -> Any:
        ((value,),) = self._rows(query, parameters)
        return value


def _growth(file: tuple[Any, ...]) -> str:
    """The AUTOEXTEND clause that a data file has. Unlimited is a number too, the largest there is."""
    _, autoextensible, maxbytes, increment = file
    return f"ON NEXT {int(increment)} MAXSIZE {int(maxbytes)}" if autoextensible == "YES" else _NO_GROWTH


def _code(error: oracledb.Error) -> int:
    detail = error.args[0] if error.args else None
    return int(getattr(detail, "code", 0) or 0)
