# Two accounts got no statement

2026-12-26, the morning after the lab had been built again from a backup.

| | |
|---|---|
| Environment | prod; test had the same fault, and no statement that was long enough to meet it |
| Began | 16:01 on 25 December, when the backup was restored into the new lab |
| Noticed | 06:53, by the alert |
| First alert | "Statements have been missing for over 30m", 27 minutes after the first attempt |
| Over | 13:06, with both statements in the database |
| Lost | nothing; two accounts had their statement of 25 December 6 hours and 40 minutes late |

## Timeline

- 25 December, 16:01 `make restore` ends in the new lab. Every row is there, and a payment goes through in prod and in
  test. By the evening two accounts have more than 400 entries of that day each.
- 26 December, 06:26 The lab is on again, and the worker fetches the statements of the day before. It stores two
  without entries, and fails at the first long one. From then on it tries again every minute.
- 06:53 The alert.
- 07:47 The worker's log has the reason: ORA-01187, Oracle cannot read a file. It does not say which.
- 08:00 The cause is found, and the repair is written. It runs five hours later.
- 13:05 Both databases get new temporary files, while they run.
- 13:06 The worker stores both statements, with 429 and 451 entries.

## Cause

RMAN leaves the temporary files out of a backup, as they hold nothing that anybody needs again, and Oracle makes
those that are missing when it opens the database. In the new lab none was missing: `make site` had just built an
empty database there, and its files had the same names. They belonged to another database, so Oracle did not use
them, and it said nothing about that before somebody needed one.

A payment never does. A sort does that is too large for the memory, and so does a long text on its way into a
table. These two statements were half a megabyte each, and the others one kilobyte.

The worker took the first error for an outage and ended its round there. This time that changed nothing, as the
other long one would have failed too. In another order of the accounts it would have held up statements that had
nothing wrong with them.

## How it was found

The log had only the first line of Oracle's error, and the name of the file comes in the second. But
`dba_temp_files` could not be read either, in any of the databases, so it was not about the statements.

Nothing else had noticed it: not the comparison of every row after the restore, not the payments, and not the
trial restore, which has no old files in its way. Zabbix asks for the size of the temporary tablespaces every minute,
and it got numbers all the time.

## Repair

New files in the place of the old, as in the
[runbook](../runbooks/missing-statement.md#temporary-files-that-oracle-cannot-use). Oracle's template database cannot be
changed, so its file was deleted, and Oracle made a new one at the next start.

## What changes

- [x] `make restore` deletes the temporary files that it finds, and ends well only when every database has some that
      work (69673a6).
- [x] The pipeline needs temporary space after every restore (995dbfa). Without the repair it failed with the same
      error. It also repairs a broken file with the commands of the runbook (54e9783).
- [x] The worker goes on when one statement has to wait, and takes three in a row for an outage (82b63ea). Its log has
      all that Oracle says (a81f566). Both came with Business Online 1.0.1 on the same day.
