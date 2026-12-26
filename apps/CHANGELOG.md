# Business Online

What each release of the applications brings, for the clients, the operators and whoever installs it.
The lab around them has its own changelog. The section of a version becomes the release notes in its
package.

## 1.0.1 (2026-12-26)

A statement that has to wait no longer holds up the others.

- On 26 December the database could not take the statement of one account, and the accounts after it got none
  either. b2-worker goes on with the next one now, and a minute later tries those that had to wait once more,
  after all the others. Only when three in a row have to wait does it take that for an outage.
- When the database refuses something, the logs of b2-relay and b2-worker have all that it says about it, such as
  the name of the file, and not only the first line.
- The API stays as it is, and the database at schema 6, so going back to 1.0.0 needs nothing else.

## 1.0.0 (2026-12-25)

Daily statements.

- Every account has a statement of each day since it was added: a camt.053.001.08 document with the balance
  before and after and every entry, the payments that others have made to it included. `GET /api/v1/accounts`
  lists a client's accounts, `GET /api/v1/accounts/{iban}/statements` the days, newest first, and the day
  behind that address (`/2026-12-24`) downloads the document.
- b2-worker fetches the statements from core banking within ten minutes after midnight. Days on which it did not
  run follow as soon as it does.
- Every 503 of the API says in `Retry-After` when to send the request again.
- Database schema 6 adds `statements`, the first day of each account and the view of what is missing, and it
  gives the support a role that only reads. The applications of 0.3.0 keep working on this schema, so going
  back needs nothing else.
- Before the installation, the database needs the role `bo_support_role`, and core banking has to answer
  `GET /v1/accounts/{iban}/statements/{day}`. In the lab `make site` brings both.

## 0.3.0 (2026-12-24)

Smaller outages. The incidents of 24 December had one thing in common: a small cause stopped far more than it
had to.

- An upload that needs a table which somebody else has locked gives up after five seconds. The client gets 503
  and can send the same file again. Until now it waited for as long as the lock was there.
- No more than 12 uploads of a node are at the database at a time, and one that has not had its turn after two
  seconds gets 503 as well. The node keeps the rest of its 20 connections for everything else, so payments can
  still be looked up, and it stays in service.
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
