# A report locked the payments table again, and only uploads failed

INC-0007, 2026-12-24. A [drill](../drills.md), and the same one as [INC-0003](2026-12-24-uploads-hang.md), to see
what the changes since then are worth.

| | |
|---|---|
| Environment | prod, Business Online 0.3.0 |
| Reported | 19:12, by a client |
| First alert | 19:12, 1 minute after it began: Clients get errors: 7 of 34 requests in 5 minutes |
| Over | 19:12, 1 minute after it began |

## What the client saw

> Our accounting program cannot send payments. Each time it hangs for some seconds, and then the bank asks us
> to try later. The payments that we sent before are all there when we look them up.

## Timeline

- 19:11 The job BO_DAILY_STATEMENT starts and locks the documents table.
- 19:12 The client reports it (INC-0007).
- 19:12 Both nodes answer their readiness check with `"database":"UP"`.
- 19:12 `make smoke ENV=prod` gets 503 from bo-web after five seconds.
- 19:12 bo-web's log on app01 has ORA-00054 six times, and nothing about the pool of connections.
- 19:12 Zabbix, High: Clients get errors: 7 of 34 requests in 5 minutes (edge01).
- 19:12 Zabbix, High: Oracle: Tables of Business Online are locked: DOCUMENTS exclusively by the job
  BO_DAILY_STATEMENT (session 69,62790) in BOPROD (Oracle Database).
- 19:12 The job is stopped, and the client is served again.

## Cause

The same as in INC-0003: a database job, BO_DAILY_STATEMENT, held the table documents in exclusive mode while it
ran. This time every upload waited for it for five seconds, gave up (ORA-00054) and returned its connection, and
bo-web answered with 503. What only reads needs no lock, so the rest of bo-web went on.

## How it was found

Nobody had to look for it, because the drill was chosen for its cause. The minute from the first failure to the
last says nothing about finding one. What counts is the difference to the first time:

| | INC-0003, 0.2.0 | INC-0007, 0.3.0 |
|---|---|---|
| What failed | everything: both nodes left the load balancer | uploads |
| What a client got | no answer at first, then 404 | 503 after five seconds, with "retry later" |
| Readiness of both nodes | `"database":"DOWN"` | `"database":"UP"` |
| bo-web's log | no connection to be had (IJ000453) | the reason, a table that is locked (ORA-00054) |
| Alert about the lock | after 5 minutes, the number of sessions that wait | after 1 minute, the table, the job and its session |

No session was waiting when the alert came. The one from the first time would have stayed silent: it counts
sessions that wait for over a minute, and an upload now gives up after five seconds.

## Repair

`DBMS_SCHEDULER.STOP_JOB` ended the job, as in INC-0003. The alert has its name and the runbook the command. Both
nodes had stayed ready, so there was nothing to repair in bo-web.

## What changes

- [x] The 503 says when to try again (`Retry-After`). Until now each client's program decided that for itself.

What is done about the job that takes the lock is a point of INC-0003.
