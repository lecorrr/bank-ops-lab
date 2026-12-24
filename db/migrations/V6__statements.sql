-- Statements: what the core banking system has booked on an account on one of the bank's days, with the balance
-- before and after it, as the camt.053 document that the client downloads. B2 asks for one once the day is over
-- and stores it here. It comes from the core banking system's entries and not from documents: those know nothing
-- of what others have paid to the account, and nobody has to lock or even read them.
--
-- Only adds, so the release before keeps working on this schema.

ALTER SESSION SET DDL_LOCK_TIMEOUT = 30;

-- An account has statements from the day on which it was added here. For the accounts that are there already
-- it is the day of this migration. The bank's days begin at midnight in Kyiv; the database's clock is UTC.
ALTER TABLE accounts ADD (
    statements_from DATE DEFAULT TRUNC(CAST(SYSTIMESTAMP AT TIME ZONE 'Europe/Kyiv' AS DATE)) NOT NULL
        CONSTRAINT accounts_statements_from_day CHECK (statements_from = TRUNC(statements_from))
);

COMMENT ON COLUMN accounts.statements_from IS 'First of the bank''s days that the account has a statement of';

CREATE TABLE statements (
    id             NUMBER(19) GENERATED ALWAYS AS IDENTITY,
    iban           VARCHAR2(29 CHAR) NOT NULL,
    business_day   DATE NOT NULL,
    opening_minor  NUMBER(15) NOT NULL,
    closing_minor  NUMBER(15) NOT NULL,
    entries        NUMBER(9) NOT NULL,
    content        CLOB NOT NULL,
    created_at     TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    CONSTRAINT statements_pk PRIMARY KEY (id),
    CONSTRAINT statements_account_fk FOREIGN KEY (iban) REFERENCES accounts (iban),
    -- Its index also serves the foreign key and the client's list, newest first.
    CONSTRAINT statements_one_per_day UNIQUE (iban, business_day),
    CONSTRAINT statements_business_day_is_a_day CHECK (business_day = TRUNC(business_day)),
    CONSTRAINT statements_entries_not_negative CHECK (entries >= 0)
);

COMMENT ON COLUMN statements.content IS 'The camt.053 document as the client downloads it';

-- What B2 still has to fetch: every account and every day of it that is over and has no statement. The lab
-- may be off for a while, so it looks two months back and no further.
CREATE VIEW missing_statements AS
WITH days AS (
    SELECT TRUNC(CAST(SYSTIMESTAMP AT TIME ZONE 'Europe/Kyiv' AS DATE)) - LEVEL AS business_day
      FROM dual
   CONNECT BY LEVEL <= 62
)
SELECT a.iban, d.business_day
  FROM accounts a
  JOIN days d ON d.business_day >= a.statements_from
 WHERE a.status <> 'CLOSED'
   AND NOT EXISTS (SELECT NULL FROM statements s WHERE s.iban = a.iban AND s.business_day = d.business_day);

CREATE OR REPLACE PACKAGE bo_statements AUTHID DEFINER AS
    -- Stores the statement of one day. A day that has one keeps it, and the call changes nothing: two workers
    -- may have fetched the same day, and what a client has downloaded does not change afterwards.
    --   -20003  the day is not over
    -- Does not commit: the caller owns the transaction.
    PROCEDURE publish(
        p_iban           IN statements.iban%TYPE,
        p_business_day   IN statements.business_day%TYPE,
        p_opening_minor  IN statements.opening_minor%TYPE,
        p_closing_minor  IN statements.closing_minor%TYPE,
        p_entries        IN statements.entries%TYPE,
        p_content        IN statements.content%TYPE
    );
END bo_statements;
/

CREATE OR REPLACE PACKAGE BODY bo_statements AS
    PROCEDURE publish(
        p_iban           IN statements.iban%TYPE,
        p_business_day   IN statements.business_day%TYPE,
        p_opening_minor  IN statements.opening_minor%TYPE,
        p_closing_minor  IN statements.closing_minor%TYPE,
        p_entries        IN statements.entries%TYPE,
        p_content        IN statements.content%TYPE
    ) IS
    BEGIN
        IF p_business_day >= TRUNC(CAST(SYSTIMESTAMP AT TIME ZONE 'Europe/Kyiv' AS DATE)) THEN
            RAISE_APPLICATION_ERROR(-20003, 'BO-0003 ' || TO_CHAR(p_business_day, 'YYYY-MM-DD') || ' is not over');
        END IF;
        INSERT INTO statements (iban, business_day, opening_minor, closing_minor, entries, content)
        VALUES (p_iban, p_business_day, p_opening_minor, p_closing_minor, p_entries, p_content);
    EXCEPTION
        WHEN DUP_VAL_ON_INDEX THEN
            NULL;
    END publish;
END bo_statements;
/

-- Monitoring sees missing statements as one more stage of the flow. A day's statement waits from the end of
-- that day.
CREATE OR REPLACE VIEW workflow_backlog AS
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
    UNION ALL
    SELECT 'STATEMENT', COUNT(*), FROM_TZ(CAST(MIN(business_day) + 1 AS TIMESTAMP), 'Europe/Kyiv')
      FROM missing_statements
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

COMMENT ON TABLE workflow_backlog IS 'Documents, outbox events and statements waiting per stage, with the age of the oldest in seconds; read by monitoring';

GRANT READ ON statements TO bo_web_role;
GRANT READ ON missing_statements TO bo_b2_role;
GRANT EXECUTE ON bo_statements TO bo_b2_role;

-- The people who support the clients look things up and change nothing. They see everything but the tokens. READ
-- is the only right on a table that does not come with LOCK TABLE, so FLASHBACK, to look at old rows, is not
-- theirs: with it one session could keep the payments of every client waiting.
GRANT READ ON clients TO bo_support_role;
GRANT READ ON accounts TO bo_support_role;
GRANT READ ON submissions TO bo_support_role;
GRANT READ ON documents TO bo_support_role;
GRANT READ ON document_history TO bo_support_role;
GRANT READ ON document_events TO bo_support_role;
GRANT READ ON statements TO bo_support_role;
GRANT READ ON missing_statements TO bo_support_role;
GRANT READ ON workflow_backlog TO bo_support_role;
