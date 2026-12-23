# Every shutdown ended the databases like a power cut

2026-12-23.

| | |
|---|---|
| Environment | prod and test: Oracle, Zabbix's PostgreSQL, Elasticsearch |
| Began | 2026-12-11, with the first installation |
| Noticed | twelve days later, while `make down` was built |
| First alert | none |
| Over | 2026-12-23 19:22, the first shutdown that waited for the lab |
| Lost | nothing that we know of: all three recover by themselves |

## Timeline

- 2026-12-11 The lab runs as services of a desktop user, without root.
- 2026-12-23 `make down` needs an order in which the lab stops, and with it comes the question what an ordinary
  shutdown does. Ubuntu gives a user's session 5 seconds
  (`/usr/lib/systemd/system/user@.service.d/timeout.conf`) and then kills what is left. The lab needs about a
  minute.
- 17:00 A system service stops the lab before the session ends.
- 19:21:07 The first shutdown with it begins. The hosts have stopped after 61 seconds, everything after 74.

## Cause

systemd stops a user's services together with the session, and Ubuntu shortens the time for that to 5 seconds,
which is right for desktop programs. Nothing in the lab said that it needs longer, and nobody had looked.

## How it was found

By reading, not by a symptom. The databases came up after every boot, so nothing looked wrong. The desktop also
has frequent power cuts, and a recovery at the start was nothing unusual.

## Repair

A longer timeout for the whole session would have held up every logout. A system service that belongs to the lab
(`infra/systemd/bank-ops-lab-stop@.service`) is ordered so that the shutdown waits for it, and stops the lab's
target. It needs root once, to be installed.

## What changes

- [x] The service, with its installation in the setup guide (5ce2c51).
- [x] `make down` and the shutdown stop the hosts with the same script, which writes down how each one ended
      (5ce2c51).
- [ ] An alert when a database had to recover: a start after a crash should not look like any other.
