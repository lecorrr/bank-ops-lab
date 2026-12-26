# A statement is missing

A client asks for yesterday's statement and gets 404. Or Zabbix: "Statements have been missing for over 30m".

b2-worker fetches the statements of a day from core banking, within ten minutes after midnight in Kyiv or after
the lab has been switched on, and asks again every ten minutes for what it could not get. Until then the day has
none. There never is one for today, nor for days before the account was added to Business Online.

## Which ones

In the database (`make sql ENV=prod`, or `ENV=test`):

```sql
SELECT iban, business_day FROM bo_owner.missing_statements ORDER BY business_day, iban;
```

- **Every account has a day missing:** the worker, or something that it needs.
- **One account only:** core banking has no statement of it, or one that does not add up.

A day that the client misses and this query does not show is there, or never will be. The first line says from
which day on the account has statements, the others which ones it has:

```sql
SELECT iban, statements_from FROM bo_owner.accounts WHERE iban = 'UA593999990000000002600100001';
SELECT business_day, entries, created_at
  FROM bo_owner.statements
 WHERE iban = 'UA593999990000000002600100001'
 ORDER BY business_day DESC;
```

## Why

The worker's log says what it got:

```bash
journalctl --user -u b2-worker-prod --since -1h -o cat | grep -E 'statement'
```

- **"statements have to wait", or three in a row that "has to wait":** the database or core banking does not
  answer. The worker tries again every minute. `systemctl --user status oracle cbs-sim-prod` shows which of the
  two it is.
- **"the statement of *0001 for 2026-12-25 has to wait: database call failed":** it is about this one alone, as the
  others are there. What follows is all that Oracle says about it. With ORA-01691 there is no room for it
  ([tablespace-full.md](tablespace-full.md)). With ORA-01187, ORA-01157 or ORA-25153 Oracle has no temporary
  files that it can use, and only a long statement needs them. The repair is below.
- **"no statement of *0001 for 2026-12-24: core banking answered 404":** core banking does not know the account,
  or did not have it on that day. In the lab the accounts of both come from
  [config/lab-data.yml](../../config/lab-data.yml), and `make site` gives them to both.
- **"does not add up", "breaks the contract":** the bank's books and its answer differ. That is for the people of
  core banking, with the account and the day. Do not write a statement by hand: a client's accountant relies on it.
- **Nothing about statements at all:** the worker does not run, or it is a release before 1.0.0
  (`make releases`).

## Repair

There is nothing to repair in Business Online. Once the reason is gone the worker writes every statement that is
missing, up to two months back. To make it look at once:

```bash
systemctl --user restart b2-worker-prod
```

### Temporary files that Oracle cannot use

They hold nothing that anybody needs, so a new one takes the place of the old while the database runs. The first
query names the file, and the second fails for as long as Oracle cannot use it:

```sql
SELECT name FROM v$tempfile;
SELECT file_name, status FROM dba_temp_files;
```

As the DBA (`make dba ENV=prod`), with that name:

```sql
ALTER DATABASE TEMPFILE '/opt/oracle/oradata/FREE/BOPROD/temp01.dbf' DROP INCLUDING DATAFILES;
ALTER TABLESPACE temp ADD TEMPFILE '/opt/oracle/oradata/FREE/BOPROD/temp01.dbf'
  SIZE 20M REUSE AUTOEXTEND ON NEXT 10M MAXSIZE 4G;
```

Every database has files of its own, so look at test as well. They came from a restore into a new lab before 1.0.0
([postmortem](../postmortems/2026-12-26-no-statements.md)).

## Check

The first query returns no rows, and the client's request brings the document.
