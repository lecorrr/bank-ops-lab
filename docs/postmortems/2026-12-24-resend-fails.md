# A release broke sending a file again

INC-0006, 2026-12-24. A [drill](../drills.md): the lab caused the incident itself, and the rest is what
happened then.

| | |
|---|---|
| Environment | test, Business Online 0.2.0, for seven minutes with a faulty 0.2.1 |
| Reported | 14:06, by a client |
| First alert | none that had to do with it |
| Over | 14:12, 7 minutes after it began; the check confirmed it at 14:19 |

## What the client saw

> Our program got no answer to a payment file today and sent the same file again, which always worked before.
> The bank asks us each time to try later. New files are taken.

## Timeline

- 14:05 The release with the fault is installed, and passes.
- 14:06 The client reports it (INC-0006).
- 14:09 `make releases` shows a deployment on test at 14:05. The client's file, sent again, gets 503.
- 14:10 bo-web's log on test01 has the reason: `ORA-00904: "IX": invalid identifier`.
- 14:12 `make rollback ENV=test` brings 0.2.0 back within 39 seconds. The file can be sent again.
- 14:19 `make rollback` runs a second time and takes test one release further back, to 0.1.0.
- 14:19 The check sends the client's file again, and it is answered.
- 14:25 `make deploy ENV=test RELEASE=0.2.0` brings test back to the release that it had before.

Zabbix only had an alert about Oracle's redo logs in that time, as in INC-0003.

## Cause

The new release had a typo in the query that finds a file which was sent before (ORA-00904), and bo-web
answers every error of the database with 503. The payment at the end of a deployment is a new file, so the
release passed. Zabbix does not look at the answers that clients get.

## How it was found

"Which always worked before" pointed to a change, and `make releases` showed one a minute before the client's
call. New files were taken and repeated ones were not, so it was one statement and not the database. The log
named it: a column that does not exist, which is a mistake in the application. That took four minutes.

Without the client nobody would have known. Zabbix watches whether the applications answer and whether payments
move on, and both were fine.

## Repair

The mistake was in the package, so nothing on the servers could repair it, and the release went back. That was
quick and safe, because a rollback leaves the database as it is.

The second rollback was the same command, run once more. The tool took it as the wish to go further back and
removed a good release without asking. Test had no urgent payments for six minutes. In prod, clients would have
noticed.

## What changes

- [x] `make rollback` right after another rollback stops, and wants the name of the release to go back to.
- [x] `make smoke` sends its file twice and wants the same payments back. This release would not have passed.
- [ ] An alert when clients get errors, by the share of 5xx answers at the edge.
