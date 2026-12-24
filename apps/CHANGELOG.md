# Business Online

What each release of the applications brings, for the clients, the operators and whoever installs it.
The lab around them has its own changelog. The section of a version becomes the release notes in its
package.

## 0.3.0 (2026-12-24)

Smaller outages. The incidents of 24 December had one thing in common: a small cause stopped far more than it
had to.

- An upload that waits for the database gives up after five seconds. The client gets 503 and can send the same
  file again. Until now it waited for as long as somebody else kept a lock.
- No more than 12 uploads of a node are at the database at a time, and one that has not had its turn after two
  seconds gets 503 as well. The node keeps the rest of its 20 connections for everything else, so payments can
  still be looked up, and it stays in service.
- The other statements of bo-web and of the back office give up after five seconds too.
- b2-relay publishes an event again when its payment has not moved for three minutes, and then after twice as
  long each time. A message that got lost behind RabbitMQ no longer leaves its payment where it was.
- b2-worker passes over fields that it does not know, and names them in its log.
- While RabbitMQ takes no messages, b2-relay waits and says why in its log. It used to send the same event
  every few seconds, and all of these arrived later.
- The database stays at schema 5. 0.2.0 works on it, so going back needs nothing else.

## 0.2.0 (2026-12-23)

Urgent payments.

- A client marks a payment as urgent with the instruction priority `HIGH` in its pain.001: in
  `PmtTpInf/InstrPrty` of a payment information block for all its transfers, or of one transfer. Any
  other value than `HIGH` or `NORM` is refused.
- The back office lists urgent payments first, then the oldest, and marks them. `GET /api/v1/documents`
  gives every document's `priority`.
- Database schema 5 adds the column `documents.priority`. Payments stored so far count as normal. The
  applications of 0.1.0 keep working on this schema, so going back needs no change to the database.

## 0.1.0 (2026-12-11)

The first release.

- Clients upload payment orders as ISO 20022 pain.001.001.09 documents to `POST /api/v1/documents` and
  read their status there. A repeated upload with the same MsgId returns the first result.
- B2 rules accept a payment, reject it or send it to manual review. Operators approve or reject what
  waits there in the back office, and accepted payments are posted to the core banking system.
- Database schema 4: the core tables, the document workflow in PL/SQL packages, the grants of each
  application, and the view that monitoring reads.
