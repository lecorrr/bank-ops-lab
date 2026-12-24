# A report locked the payments table, and bo-web stopped answering

INC-0003, 2026-12-24. A [drill](../drills.md): the lab caused the incident itself, and the rest is what
happened then.

| | |
|---|---|
| Environment | prod, Business Online 0.2.0 |
| Reported | 13:08, by a client |
| First alert | 13:10, 2 minutes after it began: bo-web does not answer through the edge (status 404) |
| Over | 13:18, 10 minutes after it began |

## What the client saw

> Our accounting program cannot send payments. At first it got no answer at all. Now every request ends with
> an error, also when it only asks for the status of a payment that we sent before.

## Timeline

- 13:07 The job BO_DAILY_STATEMENT starts and locks the documents table.
- 13:08 The client reports it (INC-0003).
- 13:09 `make smoke ENV=prod` gets 404 from Traefik: the edge works and knows no node of bo-web that is ready.
- 13:10 Zabbix, High: bo-web does not answer through the edge (status 404) (edge01).
- 13:10 Zabbix, Warning: Oracle: Number of REDO logs available for switching is too low (Oracle Database).
- 13:11 Zabbix, Warning: Oracle: Too many locked sessions (over 20% for 5 min) (Oracle Database).
- 13:12 Zabbix, Warning: Oracle: Too many sessions locked over 60s (over 0 for 5 min) (Oracle Database).
- 13:13 Zabbix, Warning: Consul keeps out of service: bo-web on app01 and on app02, whose readiness checks time
  out (Consul prod).
- 13:14 Both nodes answer their readiness check with `"database":"DOWN"`.
- 13:15 Oracle is up, and WildFly gets no connection to it (IJ000453).
- 13:16 `v$session` shows 40 sessions of bo-web, the whole pool of both nodes. All of them wait for session 36,
  the scheduler job BO_DAILY_STATEMENT, which holds `documents` exclusively.
- 13:17 The job is stopped. The 40 uploads get the lock one after the other and finish.
- 13:18 `make smoke ENV=prod` passes. The client is served again.

## Cause

A database job, BO_DAILY_STATEMENT, held the table documents in exclusive mode while it ran. Every upload
waited for the table and kept its database connection. With all 20 connections of a node waiting, nothing else
on it reached the database either: its readiness check failed, and Traefik took the node out.

## How it was found

The client's words were the best pointer: no answer at first, and errors later. That is how waiting looks from
outside until something runs out. From there each step ruled out one layer: the edge answered, both nodes ran,
Oracle was up. Only the connections were left, and `v$session` named the one session that all of them waited for.

It took eight minutes from the call to the job. bo-web's log cost some of them, because its lines are JSON and
the reason stands at their end. The alerts did not help to find the cause. The one about locks came five minutes
after the first session had begun to wait, and it counts sessions without naming the one in front.

## Repair

`DBMS_SCHEDULER.STOP_JOB` ended the job, after a look at what it does and whether it would come back. A restart of
WildFly would have emptied the pool and left the lock, so the next uploads would have filled the pool again. It
would also have broken off the 40 uploads, which now went through.

## What changes

- [x] An upload gives up after some seconds of waiting for the database and returns its connection. A lock then
      stops the uploads and leaves the rest of bo-web alone.
- [x] A client gets 503 while no node is ready. 404 reads like "there is no such payment", and that invites
      somebody to send it again.
- [x] The alert about locks names the session in front and what it holds.
- [x] The statement job reads in a read-only transaction. That gives it a consistent picture without any lock.
      Business Online 1.0.0 went further: B2 makes the statements from what core banking has booked, and does
      not read the payments table at all.
- [x] Oracle gets a third and a fourth redo log group, and 100 MB for each. That alert came in the middle of the incident and had
      nothing to do with it: the image has two groups of 10 MB, one is always being written, and the other is not
      free until the checkpoint has passed it.
