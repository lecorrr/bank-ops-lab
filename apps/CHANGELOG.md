# Business Online

What each release of the applications brings, for the clients, the operators and whoever installs it.
The lab around them has its own changelog. The section of a version becomes the release notes in its
package.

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
