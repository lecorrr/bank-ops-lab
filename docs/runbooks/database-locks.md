# Sessions wait for a lock

Uploads get no answer, and a while later nothing on bo-web does. An upload that waits for a lock keeps its
database connection. Once all 20 connections of a node wait, its readiness check gets none either, and
Traefik takes the node out. bo-web's log then says `IJ000453: Unable to get managed connection`, which is the
effect and not the cause.

Zabbix: "Oracle: Sessions wait for a lock", about a minute after the first session began to wait. The alert names
the session in front, what it is and what it holds, for example "40 in BOPROD behind the job BO_DAILY_STATEMENT
(session 214,60233), which holds DOCUMENTS exclusively". With that in hand, go on to [Repair](#repair).

## Who waits, and for whom

Without the alert, or to see each session that waits, ask the database (`make sql ENV=prod`, or `ENV=test`):

```sql
SELECT sid, username, event, seconds_in_wait, blocking_session, final_blocking_session
  FROM v$session
 WHERE blocking_session IS NOT NULL
 ORDER BY seconds_in_wait DESC;
```

`final_blocking_session` is the one at the front of the queue. Who is it, and what does it hold?

```sql
SELECT s.sid, s.serial#, s.username, s.program, s.module, s.action, s.status, s.logon_time,
       o.object_name, DECODE(l.locked_mode, 6, 'exclusive', 3, 'rows', l.locked_mode) AS held
  FROM v$session s
  LEFT JOIN v$locked_object l ON l.session_id = s.sid
  LEFT JOIN dba_objects o ON o.object_id = l.object_id
 WHERE s.sid IN (SELECT final_blocking_session FROM v$session WHERE final_blocking_session IS NOT NULL);
```

Keep both results for the postmortem: they are gone after the repair.

## Repair

What the session is decides how to end it. Everything it has not committed is rolled back.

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

Do not restart WildFly instead. The lock stays, and the next uploads fill the new pool.

## Check

The first query returns no rows, and `make smoke ENV=prod` passes. bo-web needs no restart, because every
upload gives its connection back as soon as it is through.

The uploads that waited are stored now, although their clients have given up on them. A client that sends the
same file again gets the payments it already has, and no second ones.
