# Runbooks

Where to begin when something in the lab does not work, by the alert or by what a client says. Each
runbook goes from there to the cause, and repairs what it has found.

| Alert, or complaint | Runbook |
|---|---|
| bo-web or the back office does not answer through the edge; Consul keeps an instance out of service; nothing works for clients | [bo-web-down.md](bo-web-down.md) |
| Uploads fail after some seconds; Oracle: Tables of Business Online are locked | [database-locks.md](database-locks.md) |
| Files are refused with 503; Oracle: A data file of Business Online may not grow; Oracle: Tablespace usage or utilization is too high | [tablespace-full.md](tablespace-full.md) |
| A payment does not move; payments or outbox events wait for over 5m; RabbitMQ: B2 has given a message up, free disk space alarm, memory alarm | [stuck-payment.md](stuck-payment.md) |
| A client has no statement of a day that is over; Statements have been missing for over 30m | [missing-statement.md](missing-statement.md) |
| "Certificate has expired"; The edge certificate ends in less than 21 days, and nothing has renewed it | [edge-certificate.md](edge-certificate.md) |
| Oracle: It had not been shut down and had to recover | [unclean-end.md](unclean-end.md) |
| Something that was in the database is gone: payments, their history, a whole table | [lost-data.md](lost-data.md) |
| Oracle: No backup, no trial restore, The backup cannot be restored, The backup area is nearly full, It cannot archive its logs | [backups.md](backups.md) |
| Something fails since a deployment; Clients get errors | [bad-release.md](bad-release.md) |
| Zabbix cannot read some checks of a host for over 30m | [unread-checks.md](unread-checks.md) |

"A payment waits for an operator's review for over 1h" needs an operator, not a runbook: it is in the
back office's queue.

## Every time

1. Note when it was reported, by whom, and the exact words of the error.
2. See it yourself, as a client. `make smoke ENV=prod` sends a payment and says where it stops, and the
   command below sends a file that the client has given you.
3. Look at what is open in Zabbix, and at what changed last: `make releases`, `git log`.
4. Serve the clients again first, then look for the cause, but save what the repair would destroy: the
   sessions of the database, the messages in a queue, the log of a process before its restart.
5. Write down what you do and when. The [postmortem](../postmortems) needs it.

## Ways in

```bash
make sql ENV=prod                                 # SQL*Plus in the environment's database, to look
make dba ENV=prod                                 # the same as its DBA, for a repair
make copy AT='2026-12-24 14:02'                   # the database as it was then, beside the lab
podman exec -it app01 journalctl -u wildfly -f    # a service on a host
journalctl --user -u b2-worker-prod -f            # a service on the desktop
```

`make sql` reads the tables of Business Online and the dictionary, and changes nothing. A copy that you make there
(`CREATE TABLE my_copy AS SELECT ...`) lies in a tablespace of its own, apart from the clients' tables.

The clock of the database is UTC, also in what it says about sessions and tables. The logs have Kyiv time, which
is two hours later, three in summer. Kibana has the logs of every part in one place. Its address and those of the
other web interfaces are in [setup.md](../setup.md), section 6, with their logins.

A 503 has two senders. `no available server` is what Traefik says while no node is ready:
[bo-web-down.md](bo-web-down.md). An answer in JSON comes from bo-web, which says "unavailable" for every error of
the database and leaves the reason to its log. In prod it runs on app01 and app02, in test on test01. This prints
what the database and the pool of connections have said, and how often:

```bash
podman exec app01 journalctl -u wildfly --since '-5 min' --no-pager -o cat |
    grep -oE '(IJ0|ORA-)[0-9]+: ([^"\\]|\\")*' | sort | uniq -c
```

A client's file, sent as that client:

```bash
S=~/.local/share/bank-ops-lab
curl -i --cacert $S/pki/ca.crt -H @<(echo "Authorization: Bearer $(cat $S/secrets/test-client-40000001)") \
     -H 'Content-Type: application/xml' --data-binary @file.xml \
     https://bo-test.localhost:9443/bo-web/api/v1/documents
```

Sending a file twice does not pay twice: the bank knows it by its `MsgId` and answers with the payments that it
has made of it. An `X-Request-Id` in the answer finds the request in every log.
