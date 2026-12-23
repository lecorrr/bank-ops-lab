-- Urgent payments: a client marks one with the instruction priority HIGH in its pain.001, and the
-- back office lists it first. Only adds a column with a default, so the release before keeps working
-- on this schema: its inserts leave the column out and store a normal payment.
--
-- Oracle keeps the default of a new NOT NULL column in its dictionary instead of rewriting the rows,
-- so the table is locked for a moment only. For that moment every open transaction on it has to end:
-- wait for them up to half a minute rather than fail at the first one (ORA-00054).

ALTER SESSION SET DDL_LOCK_TIMEOUT = 30;

ALTER TABLE documents ADD (
    priority VARCHAR2(4 CHAR) DEFAULT 'NORM' NOT NULL
        CONSTRAINT documents_priority_known CHECK (priority IN ('HIGH', 'NORM'))
);

COMMENT ON COLUMN documents.priority IS 'ISO 20022 instruction priority: HIGH for an urgent payment, otherwise NORM';
