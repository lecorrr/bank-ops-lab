# A message that nobody could read held a payment up

INC-0005, 2026-12-24. A [drill](../drills.md): the lab caused the incident itself, and the rest is what
happened then.

| | |
|---|---|
| Environment | test, Business Online 0.2.0 |
| Reported | 13:38, by a client |
| First alert | 13:42, 4 minutes after it began: RabbitMQ node: Too many messages in queue [bo][b2.dead-letter] (over 0 for 5m) |
| Over | 14:04, 26 minutes after it began |

## What the client saw

> Payment 1725 still says 'submitted'. The payments that we sent after it were decided within seconds.

## Timeline

- 13:38 The message about the payment reaches RabbitMQ with a field that b2-worker does not know.
- 13:38 The client reports it (INC-0005).
- 13:39 The payment waits as SUBMITTED, and the database has its event as sent at 13:38:30. So the relay has done
  its part, and the worker has not.
- 13:39 The worker's log says why: `message dead-lettered (bad-message): not a Business Online event: priority:
  Extra inputs are not permitted`.
- 13:42 Zabbix, Warning: RabbitMQ node: Too many messages in queue [bo][b2.dead-letter] (over 0 for 5m).
- 13:44 Zabbix, High: Payments wait for B2's rules for over 5m (Payment workflow test).
- 14:01 The event is marked as not sent. The relay sends it again, and the payment is posted within seconds.
- 14:04 The broken message is purged from `b2.dead-letter`.
- 14:04 The client is served again.

Two more alerts came in that time and had nothing to do with it: Oracle's redo logs, as in INC-0003, and the
swap of the desktop.

## Cause

The message about this payment had a field that b2-worker does not know. The worker refuses what it cannot
read, and RabbitMQ moved the message to the queue b2.dead-letter. The outbox counted it as sent, so nobody
sent it again.

## How it was found

Later payments went through, so every part of the chain worked, and it was about this one message. The time in
`published_at` split the chain in two: the relay had sent it, so the loss was behind the relay. The worker's log
then gave the reason and the whole message. That took a minute, before the first alert.

The alert named the right queue. The last step took a detour through RabbitMQ's web page, which asks for a
password, although one command in the terminal does the same.

## Repair

`published_at` was emptied, and the relay sent the event again. It writes the message anew from the database, so
nothing of the broken one was used, and the worker would have skipped the payment if somebody had decided it in
the meantime. The broken message was purged only after the payment had moved on, because until then it was the
only trace of what had gone wrong. Moving it back to its queue would not have helped: the worker would have
refused it again.

## What changes

- [x] The runbook looks into the queues and purges one from the terminal.
- [x] The worker ignores a field that it does not know, and logs it. A sender that is one version ahead then holds
      up no payments.
- [x] The relay sends an event again when its payment has not moved for three minutes. The worker skips what is
      decided, so a second message does no harm, and a lost one repairs itself.
- [x] The alert for `b2.dead-letter` comes with the first message. Nothing leaves that queue by itself, so there is
      no reason to wait five minutes.
