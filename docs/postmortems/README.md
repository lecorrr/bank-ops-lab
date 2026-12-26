# Postmortems

What went wrong in the lab, written down after the repair: what clients saw, when it was noticed, the cause, and
what has changed since. They ask what let it happen, not who did it.

Some of the incidents were [drills](../drills.md), and those say so. `make drill-check` writes the draft of
their postmortem. One that was real gets the same headings.

| Day | Incident | | First alert after | Over after |
|---|---|---|---|---|
| 2026-12-22 | [The desktop froze when log01 started again](2026-12-22-desktop-froze.md) | real | none | 4 minutes |
| 2026-12-23 | [Every shutdown ended the databases like a power cut](2026-12-23-unclean-shutdowns.md) | real | none | 12 days |
| 2026-12-24 | [The certificate of the edge had expired](2026-12-24-no-connection.md) | drill | none | 2 minutes |
| 2026-12-24 | [A report locked the payments table, and bo-web stopped answering](2026-12-24-uploads-hang.md) | drill | 2 minutes | 10 minutes |
| 2026-12-24 | [The tablespace of Business Online was full](2026-12-24-uploads-refused.md) | drill | 5 minutes | 11 minutes |
| 2026-12-24 | [A message that nobody could read held a payment up](2026-12-24-payment-stuck.md) | drill | 4 minutes | 26 minutes |
| 2026-12-24 | [A release broke sending a file again](2026-12-24-resend-fails.md) | drill | none | 7 minutes |
| 2026-12-24 | [A report locked the payments table again, and only uploads failed](2026-12-24-uploads-hang-2.md) | drill | 1 minute | 1 minute |
| 2026-12-25 | [A new lab could not be built](2026-12-25-no-new-lab.md) | real | none | 2 hours |
| 2026-12-26 | [Two accounts got no statement](2026-12-26-no-statements.md) | real | 27 minutes | 7 hours |
