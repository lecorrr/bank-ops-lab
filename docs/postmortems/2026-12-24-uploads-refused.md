# The tablespace of Business Online was full

INC-0004, 2026-12-24. A [drill](../drills.md): the lab caused the incident itself, and the rest is what
happened then.

| | |
|---|---|
| Environment | test, Business Online 0.2.0 |
| Reported | 13:19, by a client |
| First alert | 13:24, 5 minutes after it began: Oracle: 'BOTEST' TBS 'USERS': Tablespace utilization is too high (over 90% for 5m). |
| Over | 13:30, 11 minutes after it began |

## What the client saw

> The bank refuses our payment files with an error that asks us to try later. We did, several times, with the
> same result. We can still look up the payments that we sent before.

## Timeline

- 13:19 The data file stops growing, and DOCUMENTS_COPY takes the room that is left.
- 13:19 The client reports it (INC-0004).
- 13:21 The client's file, sent again as that client, gets 503 and "retry later".
- 13:21 bo-web's log on test01 has the reason: ORA-01654, an index cannot be extended in tablespace USERS.
- 13:21 The data file has 11 MB, may not grow, and has nothing free. DOCUMENTS_COPY takes 8 of the 11 MB, is not
  one of the application's tables, and was made at 13:19.
- 13:22 The disk has 427 GB free.
- 13:24 Zabbix, High: Oracle: 'BOTEST' TBS 'USERS': Tablespace utilization is too high (over 90% for 5m).
- 13:24 Zabbix, Warning: RabbitMQ node: Too many messages in queue [bo][b2.submitted] (over 0 for 5m).
- 13:25 Zabbix, High: Payments wait for B2's rules for over 5m (Payment workflow test).
- 13:28 Zabbix, Warning: Oracle: Number of REDO logs available for switching is too low (Oracle Database).
- 13:30 The data file may grow again, up to 4 GB. DOCUMENTS_COPY has no rows and is dropped.
- 13:30 The client is served again.

## Cause

The data file behind the application's tables was not allowed to grow any more (AUTOEXTEND OFF), and a copy of
the documents table, DOCUMENTS_COPY, had taken the room that was left. Oracle could not extend the tables and
their indexes (ORA-01653, ORA-01654), so bo-web refused every file.

## How it was found

The client's words separated writing from reading: files were refused, and payments could still be looked up. So
bo-web had its connections, and something refused to store. bo-web tells a client only to try later, but its log
named the tablespace, and two queries showed that the file could not grow and what had filled it. That took three
minutes. The first alert came two minutes later and named the right tablespace. The two alerts about B2 had the
same cause, because its worker could not store its decisions either.

The repair was one statement and still took eight more minutes. The console had been closed after the queries, and
the runbook did not say there how to open it again.

## Repair

Room first: `ALTER DATABASE DATAFILE 32 AUTOEXTEND ON NEXT 10M MAXSIZE 4G`, after a look at the disk. That serves
the client and takes nothing away, so nobody had to be asked. The limit keeps the next mistake of this kind from
filling the disk.

Dropping the copy first would have served the client too, but not for long, because the file could still not
grow. It could also have been somebody's only copy of something. It had no rows, so it was dropped at the end.

## What changes

- [x] The runbooks say at their first query how to open the console, and `make sql` opens it in one step.
- [x] An alert when a data file of the application may not grow. The one for utilization waits until the room is
      nearly gone.
- [x] Copies and exports go into a tablespace of their own, where they cannot take the room of the payments.
      `make sql` opens the database as a user who can write nowhere else, and no longer as its DBA.
- [x] More redo log groups for Oracle, as in INC-0003. The same alert came again and pointed nowhere.
