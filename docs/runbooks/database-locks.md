# A lock on the payments

Uploads take some seconds and then end with 503, while everything else on bo-web works. An upload that needs a
table that another session has locked waits for five seconds and gives up: bo-web's log
([how to read it](README.md#ways-in)) has ORA-00054. What only reads does not wait for locks. B2 and the decisions
in the back office wait as long as it takes, so payments stay as they are until the lock is gone.

Zabbix: "Oracle: Tables of Business Online are locked", within a minute, whether or not somebody waits. The alert
says what is locked and by whom, for example "DOCUMENTS exclusively by the job BO_MONTHLY_TOTALS (session
214,60233) in BOPROD, and 3 wait". With that in hand, go on to [Repair](#repair).

## Who holds it

Without the alert, or for the details, ask the database (`make sql ENV=prod`, or `ENV=test`):

```sql
SELECT s.sid, s.serial#, s.username, s.program, s.module, s.action, s.status, s.logon_time,
       o.object_name, DECODE(l.locked_mode, 6, 'exclusive', 3, 'rows', l.locked_mode) AS held
  FROM v$locked_object l
  JOIN v$session s ON s.sid = l.session_id
  JOIN dba_objects o ON o.object_id = l.object_id
 WHERE o.owner = 'BO_OWNER';
```

The lab's own services show up here too, but only for a moment. A session that is still there when you ask a second
time is the one. Who waits for it right now:

```sql
SELECT sid, username, event, seconds_in_wait, final_blocking_session
  FROM v$session
 WHERE blocking_session IS NOT NULL
 ORDER BY seconds_in_wait DESC;
```

That can be nobody at all between two uploads. Keep both results for the postmortem: they are gone after the
repair.

## Repair

What the session is decides how to end it. That takes the DBA (`make dba ENV=prod`), and everything the session
has not committed is rolled back.

- **A job** (`module` is `DBMS_SCHEDULER`, `action` its name; `username` is only who created it). What does it
  do, and does it come back?

  ```sql
  SELECT owner, job_name, job_action, comments, repeat_interval FROM dba_scheduler_jobs WHERE state = 'RUNNING';
  ```

  Ask who needs it, then stop it:

  ```sql
  EXEC DBMS_SCHEDULER.STOP_JOB('BO_OWNER.JOB_NAME', force => TRUE)
  ```

  Oracle removes a job that was to run only once. One with a `repeat_interval` would start again, so disable it
  until it has been changed:

  ```sql
  EXEC DBMS_SCHEDULER.DISABLE('BO_OWNER.JOB_NAME')
  ```

- **Somebody's SQL tool** (`program` and `username` tell, `status` is mostly `INACTIVE`): a transaction that
  nobody has ended. Ask that person to commit or to roll back. If nobody answers:

  ```sql
  ALTER SYSTEM KILL SESSION 'sid,serial#' IMMEDIATE;
  ```

- **One of the lab's own services**, bo-web, the back office or B2, that hangs inside a transaction: save its
  log, then restart that service.

Do not restart WildFly instead. The lock stays, and the next upload waits for it again.

A lock can outlive the session that you have ended, because Oracle cleans up behind it in the background. That
takes a few seconds once somebody waits for the lock, as `make smoke` does, and longer while nobody does.

## Check

The first query returns no rows, or others than before, and `make smoke ENV=prod` passes.

An upload that ended with 503 has stored nothing. Its client sends the same file again, which is safe at any time:
the bank knows a file by its `MsgId` and takes it once.
