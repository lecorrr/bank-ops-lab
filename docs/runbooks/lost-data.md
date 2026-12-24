# Something in the database is gone

An operator or a client misses what was there before: payments, their history, a statement. Or bo-web gets
ORA-00942, because a whole table is missing. Nothing in Zabbix says so. For the database a DELETE is work like any
other.

Take your time. Nothing here gets worse by waiting, unless somebody repeats the mistake: every moment of the last
week can be had back, and whatever comes in now stays.

## What is missing, and since when

In the database (`make sql ENV=prod`, or `ENV=test`). The clock is UTC, two hours behind the desktop, three in
summer:

```sql
SELECT COUNT(*) AS entries, MIN(changed_at) AS oldest, MAX(changed_at) AS newest FROM bo_owner.document_history;

SELECT object_name, created, last_ddl_time
  FROM dba_objects
 WHERE owner = 'BO_OWNER' AND object_type = 'TABLE'
 ORDER BY last_ddl_time DESC;
```

- **A table is younger than the rest, or its `last_ddl_time` fits the complaint:** somebody has emptied it with
  TRUNCATE, or dropped it and made it again. That moment is the one to go back behind.
- **Nothing of the kind:** rows were deleted or changed. Oracle can look back for a while, at least 15 minutes and
  mostly for hours, as long as it still has the old versions (ORA-01555 when not). Only the DBA may do that
  (`make dba ENV=prod`). Move the time until the rows are there:

  ```sql
  SELECT COUNT(*) FROM bo_owner.documents AS OF TIMESTAMP SYSTIMESTAMP - INTERVAL '10' MINUTE;
  ```

Find out who it was before you repair anything, and make sure that it does not happen again meanwhile.

## Which way back

| What is gone | Way | What it costs |
|---|---|---|
| Rows of one or of a few tables | [a copy, and the rows from it](#a-copy-and-the-rows-from-it) | some minutes of your time |
| The database itself: files damaged or deleted, Oracle does not open it | [the whole database](#the-whole-database) | prod and test stand still for some minutes |

Putting the whole database back to a moment in the past is no way at all while it works. It would take away every
payment that has come in since, and core banking has booked those.

## A copy, and the rows from it

Restore the database as it was a minute before, into a container of its own. The time is the desktop's:

```bash
make copy AT='2026-12-24 14:02'
```

Look whether it has what is missing. `make copy-sql ENV=prod` opens it, and the queries from above work there too.
If the moment was too late, `make copy` with an earlier one replaces the copy.

Bring the rows back, table by table. What is there now stays as it is:

```bash
make copy-rows ENV=prod TABLE=document_history
```

A table comes before those that refer to it: `clients`, `accounts`, `submissions`, `documents`, and then
`document_history`, `document_events` and `statements`. Rows that were changed and not removed are still there, so
this does not touch them. Write their old values back by hand, from what the copy shows.

Then remove the copy, which holds 2 GB of memory:

```bash
make copy-end
```

## The whole database

```bash
make restore
```

It starts Oracle over from the last backup, applies every log since, those included that Oracle was still writing,
and backs the result up. B2, bo-web and the back office find the database again by themselves. When the files of the
backup are damaged as well, there is your copy on another disk: `make restore FROM=/media/you/disk/FILE.tar.gpg`.

## Check

The first query shows the old entries and the new ones. `make smoke ENV=prod` passes. For a drill,
`make drill-check`.

Keep the time of the mistake, and the time at which everything was back, for the postmortem. The first is how much
could have been lost, the second is how long it takes.
