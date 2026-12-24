# A payment does not move

A payment passes four stages, and each has one part of the lab that moves it on:

| It waits as | For | Log |
|---|---|---|
| an outbox event | the relay, which sends it to RabbitMQ | `journalctl --user -u b2-relay-prod` |
| `SUBMITTED` | the worker, which applies the rules | `journalctl --user -u b2-worker-prod` |
| `MANUAL` | an operator in the back office | none, this is normal |
| `ACCEPTED` | the worker again, which posts it to core banking | the same worker, and `cbs-sim-prod` |

Zabbix alerts when the oldest one of a stage has waited for more than five minutes, and when a queue has held
messages for that long. The first message in `b2.dead-letter` raises an alert at once, "B2 has given a message up",
because nothing takes it out again but a person.

## Is it one payment or all of them

In the database (`make sql ENV=prod`, or `ENV=test`):

```sql
SELECT stage, waiting, oldest_seconds FROM bo_owner.workflow_backlog;
```

Many that wait at one stage: the part of the lab in that row is down or cannot reach the next one, and its log
says so. It takes everything up again once it works. The relay is the first of them, so payments that wait as
outbox events show up as `SUBMITTED` too: [RabbitMQ takes no messages](#rabbitmq-takes-no-messages).

One, while others pass:

```sql
SELECT status, status_reason, created_at, updated_at FROM bo_owner.documents WHERE id = 85;
SELECT id, event_type, created_at, published_at FROM bo_owner.document_events WHERE document_id = 85;
```

- `published_at` is empty: the relay has not sent it.
- `published_at` has a time: RabbitMQ has the message, and the worker has not dealt with it. Look into the
  dead-letter queue. A time long after `created_at` means that the relay has sent the event again: it does so
  three minutes after the first time, and then after twice as long each time.

## RabbitMQ takes no messages

Outbox events wait, and the relay runs. Its log tells the two cases apart:

```bash
journalctl --user -u b2-relay-prod --since -1h -o cat | grep -iE 'blocked|not confirmed|unreachable|lost'
```

- **unreachable, or lost**: RabbitMQ is down. `systemctl --user status rabbit1`, for test `rabbit-test`.
- **was blocked by: 'low on disk'** (or on memory), and then every ten seconds that the node **has blocked the
  connection**: RabbitMQ runs and has an alarm. While it lasts, no node of the cluster reads anything from a
  connection that publishes. The queues are still served.

Zabbix says "Free disk space alarm" or "Memory alarm" for the node. RabbitMQ has the numbers:

```bash
podman exec rabbit1 rabbitmqctl status | grep -iE 'alarm|watermark|disk space'
```

- **The free disk space is really below its watermark.** Every node keeps its data in a volume in your home, so
  look with `df -h ~`, and make room there.
- **The watermark is higher than it should be.** The lab's is 1 GB (`roles/rabbitmq_cluster`). Somebody has set
  another one while RabbitMQ ran, which lasts until the node restarts. Put it back:

  ```bash
  podman exec rabbit1 rabbitmqctl set_disk_free_limit 1GB
  ```

- **Memory**: find the queue that nobody empties, with `list_queues` below, and then the worker that should.

The alarm ends by itself as soon as its reason is gone, and the relay then sends everything that has waited.

## The dead-letter queue

A message lands in `b2.dead-letter` when the worker cannot read it, when the payment that it names cannot be
processed, or when it has failed five times for a reason that the worker does not know. An outage does not put it
there: the worker keeps the message and tries again until the database or core banking is back. Its log says why
it gave a message up, and has the message:

```bash
journalctl --user -u b2-worker-prod --since -1h -o cat | grep dead-lettered
```

How many wait in each queue (`rabbit1` for prod, `rabbit-test` for test):

```bash
podman exec rabbit1 rabbitmqctl -p bo list_queues name messages
```

RabbitMQ's web interface (http://127.0.0.1:15672 for prod, port 15673 for test) shows the messages themselves:
Queues and Streams, `b2.dead-letter`, Get messages. Leave the ack mode on "Nack message requeue true", which puts
them back. The header `x-death` names the queue they come from and the reason.

## Repair

First the reason, for example a sender and a worker whose versions do not fit together. The relay then sends the
event again when its next time has come. Empty `published_at` as the DBA (`make dba ENV=prod`), and it does so
within a second. It writes a new message from the database, so nothing of the broken one is used:

```sql
UPDATE bo_owner.document_events
   SET published_at = NULL
 WHERE document_id = 85 AND event_type = 'document.submitted';
COMMIT;
```

For a payment that waits as `ACCEPTED` the event is `document.accepted`. Sending an event twice does no harm:
the worker looks at the payment first and skips what has been decided or posted.

Then throw the broken messages away, but only once every payment that has one in the queue has moved on. Until then
they are the only trace of what went wrong:

```bash
podman exec rabbit1 rabbitmqctl -p bo purge_queue b2.dead-letter
```

## Check

The payment has its next status within seconds, `b2.dead-letter` is empty, and `make smoke` passes.
