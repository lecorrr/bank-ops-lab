# The tablespace is full

bo-web refuses files with 503 and "retry later", while everything that only reads still works. Its log
([how to read it](README.md#ways-in)) has ORA-01653 or ORA-01654: Oracle cannot extend a table or an index.

Zabbix: "A data file of Business Online may not grow" comes within five minutes after somebody has stopped it from
growing, and names the file. Clients notice nothing until the room in it is used up, so this is the alert that
leaves time. "Tablespace utilization is too high" compares the size of the data files with the size they may grow
to. The alerts with "from MAX" compare what is stored in them. When nothing at all is free, these can read 0%:
Zabbix then finds no free extent to subtract.

## How full is it, and may it grow

In the database (`make sql ENV=prod`, or `ENV=test`):

```sql
SELECT f.file_id, f.file_name, ROUND(f.bytes / 1048576) AS mb, f.autoextensible,
       ROUND(f.maxbytes / 1048576) AS may_grow_to_mb, ROUND(NVL(SUM(s.bytes), 0) / 1048576) AS free_mb
  FROM dba_data_files f
  LEFT JOIN dba_free_space s ON s.file_id = f.file_id
 WHERE f.tablespace_name = 'USERS'
 GROUP BY f.file_id, f.file_name, f.bytes, f.autoextensible, f.maxbytes;
```

## What takes the room

```sql
SELECT owner, segment_name, segment_type, ROUND(bytes / 1048576, 1) AS mb
  FROM dba_segments
 WHERE tablespace_name = 'USERS'
 ORDER BY bytes DESC
 FETCH FIRST 10 ROWS ONLY;

SELECT object_name, created
  FROM dba_objects
 WHERE owner = 'BO_OWNER' AND object_type = 'TABLE'
 ORDER BY created DESC;
```

The tables of the application are in [db/migrations](../../db/migrations), and `flyway_schema_history` belongs to
Flyway. Any other table was made by hand, and by a DBA: whoever has come in with `make sql` can fill nothing but
the tablespace `BO_SUPPORT`. Did it appear when the trouble began?

## Repair

Give the clients room first, as the DBA (`make dba ENV=prod`). It is one statement and takes nothing away. Look
at the disk before, in another terminal: `podman exec oracle df -h /opt/oracle/oradata`.

```sql
ALTER DATABASE DATAFILE 12 AUTOEXTEND ON NEXT 10M MAXSIZE 4G;
```

or, if the file is to keep a fixed size, `ALTER DATABASE DATAFILE 12 RESIZE 500M`. The number is the
`file_id` from above.

Then deal with what took the room. For a table that does not belong there, find out who made it and whether
anybody needs it; if not, `DROP TABLE bo_owner.table_name PURGE`. There is no way back from that.

Oracle Database Free stores 12 GB of user data at most and then answers ORA-12954. More room does not help
against that.

## Check

The client's file is taken, and the first query shows AUTOEXTEND on, or room for months. A small payment is no
proof, because one or two rows fit into a full table for a while. Payments that B2 could not update meanwhile go
on by themselves: the worker keeps trying for as long as the database refuses.
