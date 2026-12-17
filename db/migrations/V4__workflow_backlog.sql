-- What monitoring reads about the payment flow: for each stage, how many documents or outbox events
-- wait there and how long the oldest has waited, in seconds. A document waits in SUBMITTED for
-- B2's rules, in MANUAL for an operator, in ACCEPTED for core banking; an outbox event waits for
-- the B2 relay. Every status change sets updated_at, so a document's age counts from when it
-- reached its current status. Counts and ages only: the monitoring role sees no amount, account
-- or name. Every stage has its row, with 0 and 0 when nothing waits there.

CREATE VIEW workflow_backlog AS
WITH stages AS (
    SELECT CAST('SUBMITTED' AS VARCHAR2(10 CHAR)) AS stage, COUNT(*) AS waiting, MIN(updated_at) AS oldest
      FROM documents
     WHERE status = 'SUBMITTED'
    UNION ALL
    SELECT 'MANUAL', COUNT(*), MIN(updated_at)
      FROM documents
     WHERE status = 'MANUAL'
    UNION ALL
    SELECT 'ACCEPTED', COUNT(*), MIN(updated_at)
      FROM documents
     WHERE status = 'ACCEPTED'
    UNION ALL
    -- The relay's own condition, so the small index of pending events serves this count too.
    SELECT 'OUTBOX', COUNT(*), MIN(created_at)
      FROM document_events
     WHERE CASE WHEN published_at IS NULL THEN id END IS NOT NULL
),
ages AS (
    SELECT stage, waiting, SYSTIMESTAMP - oldest AS age
      FROM stages
)
SELECT stage,
       waiting,
       NVL(ROUND(EXTRACT(DAY FROM age) * 86400 + EXTRACT(HOUR FROM age) * 3600
                 + EXTRACT(MINUTE FROM age) * 60 + EXTRACT(SECOND FROM age)), 0) AS oldest_seconds
  FROM ages;

COMMENT ON TABLE workflow_backlog IS 'Documents and outbox events waiting per stage, with the age of the oldest in seconds; read by monitoring';

-- READ, not SELECT: the monitoring role cannot lock rows with SELECT ... FOR UPDATE.
GRANT READ ON workflow_backlog TO bo_monitor_role;
