# Business Online

What each release of the applications brings, for the clients, the operators and whoever installs it.
The lab around them has its own changelog. The section of a version becomes the release notes in its
package.

## 0.1.0 (2026-12-11)

The first release.

- Clients upload payment orders as ISO 20022 pain.001.001.09 documents to `POST /api/v1/documents` and
  read their status there. A repeated upload with the same MsgId returns the first result.
- B2 rules accept a payment, reject it or send it to manual review. Operators approve or reject what
  waits there in the back office, and accepted payments are posted to the core banking system.
- Database schema 4: the core tables, the document workflow in PL/SQL packages, the grants of each
  application, and the view that monitoring reads.
