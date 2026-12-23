# A payment does not move

A payment passes four stages, and each has one part of the lab that moves it on:

| It waits as | For | Log |
|---|---|---|
| an outbox event | the relay, which sends it to RabbitMQ | `journalctl --user -u b2-relay-prod` |
| `SUBMITTED` | the worker, which applies the rules | `journalctl --user -u b2-worker-prod` |
| `MANUAL` | an operator in the back office | none, this is normal |
| `ACCEPTED` | the worker again, which posts it to core banking | the same worker, and `cbs-sim-prod` |

Zabbix alerts when the oldest one of a stage has waited for more than five minutes. It also alerts when a
queue has held messages for that long, which for `b2.dead-letter` means that one waits for a person.

## Is it one payment or all of them

```sql
SELECT stage, waiting, oldest_seconds FROM bo_owner.workflow_backlog;
```

Many that wait at one stage: the part of the lab in that row is down or cannot reach the next one, and its log
says so. It takes everything up again once it works.

One, while others pass:

```sql
SELECT status, status_reason, created_at, updated_at FROM bo_owner.documents WHERE id = 85;
SELECT id, event_type, created_at, published_at FROM bo_owner.document_events WHERE document_id = 85;
```

- `published_at` is empty: the relay has not sent it.
- `published_at` has a time: RabbitMQ has the message, and the worker has not dealt with it. Look into the
  dead-letter queue.

## The dead-letter queue

A message lands in `b2.dead-letter` when the worker cannot read it, when the payment that it names cannot be
processed, or when it has failed five times for a reason that the worker does not know. An outage does not put it
there: the worker keeps the message and tries again until the database or core banking is back. Its log says why
it gave a message up:

```bash
journalctl --user -u b2-worker-prod | grep dead-lettered
```

The message itself is in RabbitMQ's web interface (http://127.0.0.1:15672 for prod, port 15673 for test):
Queues, `b2.dead-letter`, Get messages. Leave the ack mode on "Nack message requeue true", which puts it back.
The header `x-death` names the queue it comes from and the reason.

## Repair

First the reason, for example a sender and a worker whose versions do not fit together. Then let the relay send
the event again. It writes a new message from the database, so nothing of the broken one is used:

```sql
UPDATE bo_owner.document_events
   SET published_at = NULL
 WHERE document_id = 85 AND event_type = 'document.submitted';
COMMIT;
```

For a payment that waits as `ACCEPTED` the event is `document.accepted`. Sending an event twice does no harm:
the worker looks at the payment first and skips what has been decided or posted.

Then purge `b2.dead-letter`, but only once every payment that has a message in it has moved on.

## Check

The payment has its next status within seconds, `b2.dead-letter` is empty, and `make smoke` passes.
