# The backups need somebody

Payments go on in all of these cases but one, [Oracle cannot archive](#oracle-cannot-archive-its-logs). What is at
stake is the way back when something else goes wrong.

What there is, and what the last runs did:

```bash
make backups
systemctl --user list-timers 'lab-*'
journalctl --user -u lab-backup -u lab-trial-restore --since -2d --no-pager | tail -40
```

## No backup for over 30h

lab-backup.timer looks every hour whether the last backup is older than 20 hours. The journal has the reason why
there is none, and `make backup` shows it again:

- **"Oracle does not run":** `systemctl --user status oracle`.
- **RMAN-06059, "expected archived log not found":** somebody has deleted a log that is in no backup yet. The
  moments that it covers cannot be had back any more. Tell RMAN so, and make a new full backup at once:

  ```bash
  podman exec -i oracle rman target / <<< 'CROSSCHECK ARCHIVELOG ALL;'
  make backup
  ```

- **ORA-19809, "limit exceeded for recovery files":** [the backup area is full](#the-backup-area-is-nearly-full).
- **ORA-01578, or a corrupt block:** RMAN reads every block, so it finds what no query has touched. RMAN repairs
  it from the backup before, while the database is in use, with the numbers from the message:

  ```bash
  podman exec -i oracle rman target / <<< 'RECOVER DATAFILE 12 BLOCK 345;'
  ```

## The backup cannot be restored

A trial restore has failed, and the alert has the reason. This is the most serious of them: until one succeeds
nobody can count on the backups.

`make trial-restore` tries it again and shows each step. When it says that the restored database is another one,
compare the two by hand: `make copy AT=...` with a moment some minutes ago, then the same query in `make sql` and in
`make copy-sql`. When RMAN misses a file, `make backup` makes a new full backup, and the next trial uses that.

## No trial restore for over 9d

The timer tries one every week, and needs about 4 GiB of free memory for it. `journalctl --user -u lab-trial-restore`
says "Not now" with what is missing. Close what you can do without, or stop OKD, and run `make trial-restore`.

## The backup area is nearly full

Oracle may use 20 GB there. In the database, as its DBA (`make dba ENV=prod`):

```sql
SELECT file_type, percent_space_used, percent_space_reclaimable, number_of_files
  FROM v$recovery_area_usage
 WHERE number_of_files > 0;
```

- **Mostly archived logs:** something has written a lot, or no backup has been made for a while, since Oracle deletes
  a log by itself only once it is in a backup. `make backup` helps against both.
- **Mostly backups:** the database has grown. With enough room on the disk (`df -h ~`), give the area more, in
  `db/admin/backup_area.sql` for good and here for now:

  ```sql
  ALTER SYSTEM SET db_recovery_file_dest_size = 30G;
  ```

Never delete files of the area by hand. RMAN would look for them later, and Oracle would not know that there is
room again.

## Oracle cannot archive its logs

ORA-00257 for whoever connects, and "archiver error" in the alert log. Changes go on until every redo log is full,
and then each COMMIT waits. Make room first, with the statement above: it works at once, and the archiver goes on by
itself within a minute. Then find out what has filled the area.

## Check

`make backups` has a new backup, `make trial-restore` succeeds, and the alerts close within ten minutes.
