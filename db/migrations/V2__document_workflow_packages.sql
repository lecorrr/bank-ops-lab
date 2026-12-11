-- The document workflow lives in the database, so every path that changes a status (the B2 rules
-- worker, the core banking answer, an operator in the back office) goes through one set of rules
-- and leaves one history. bo_workflow stays private to the owner; the applications get
-- bo_processing or bo_review, which expose only the moves each of them may make.
--
-- Errors are raised with RAISE_APPLICATION_ERROR and mapped by the applications:
--   -20001  the document does not exist
--   -20002  the document is not in the status the move starts from
--   -20003  an argument is missing or out of range
--
-- No procedure commits: the caller owns the transaction.

CREATE OR REPLACE PACKAGE bo_workflow AUTHID DEFINER AS
    -- Locks the document row for the rest of the transaction and returns its status.
    FUNCTION lock_status(p_document_id IN documents.id%TYPE) RETURN documents.status%TYPE;

    -- Moves a document from p_from to p_to, records the move in document_history and queues a
    -- document.accepted event when the document becomes ACCEPTED. Returns FALSE and changes
    -- nothing when the document already has status p_to, so a repeated request is harmless.
    FUNCTION move(
        p_document_id    IN documents.id%TYPE,
        p_from           IN documents.status%TYPE,
        p_to             IN documents.status%TYPE,
        p_actor          IN document_history.actor%TYPE,
        p_reason         IN document_history.reason%TYPE,
        p_cbs_reference  IN documents.cbs_reference%TYPE DEFAULT NULL
    ) RETURN BOOLEAN;
END bo_workflow;
/

CREATE OR REPLACE PACKAGE BODY bo_workflow AS
    FUNCTION lock_status(p_document_id IN documents.id%TYPE) RETURN documents.status%TYPE IS
        l_status documents.status%TYPE;
    BEGIN
        SELECT status INTO l_status FROM documents WHERE id = p_document_id FOR UPDATE;
        RETURN l_status;
    EXCEPTION
        WHEN NO_DATA_FOUND THEN
            RAISE_APPLICATION_ERROR(-20001, 'BO-0001 document ' || p_document_id || ' does not exist');
    END lock_status;

    FUNCTION move(
        p_document_id    IN documents.id%TYPE,
        p_from           IN documents.status%TYPE,
        p_to             IN documents.status%TYPE,
        p_actor          IN document_history.actor%TYPE,
        p_reason         IN document_history.reason%TYPE,
        p_cbs_reference  IN documents.cbs_reference%TYPE DEFAULT NULL
    ) RETURN BOOLEAN IS
        l_current documents.status%TYPE := lock_status(p_document_id);
    BEGIN
        IF l_current = p_to THEN
            RETURN FALSE;
        END IF;
        IF l_current <> p_from THEN
            RAISE_APPLICATION_ERROR(-20002, 'BO-0002 document ' || p_document_id || ' is ' || l_current
                || ', not ' || p_from);
        END IF;

        UPDATE documents
           SET status = p_to,
               status_reason = p_reason,
               decided_by = CASE WHEN p_to IN ('MANUAL', 'ACCEPTED', 'REJECTED') THEN p_actor ELSE decided_by END,
               cbs_reference = COALESCE(p_cbs_reference, cbs_reference),
               updated_at = SYSTIMESTAMP,
               version = version + 1
         WHERE id = p_document_id;

        INSERT INTO document_history (document_id, from_status, to_status, actor, reason)
        VALUES (p_document_id, l_current, p_to, p_actor, p_reason);

        IF p_to = 'ACCEPTED' THEN
            INSERT INTO document_events (document_id, event_type) VALUES (p_document_id, 'document.accepted');
        END IF;
        RETURN TRUE;
    END move;
END bo_workflow;
/

CREATE OR REPLACE PACKAGE bo_processing AUTHID DEFINER AS
    -- Records the B2 rules decision for a SUBMITTED document: p_status is ACCEPTED, MANUAL or
    -- REJECTED. A document that already left SUBMITTED is left alone, because an earlier delivery
    -- of the same message recorded the decision.
    PROCEDURE decide(
        p_document_id  IN documents.id%TYPE,
        p_status       IN documents.status%TYPE,
        p_rule_id      IN VARCHAR2,
        p_reason       IN document_history.reason%TYPE);

    -- Records the core banking answer for an ACCEPTED document: POSTED with the posting
    -- reference, or FAILED with the reason. Repeating it changes nothing.
    PROCEDURE record_posting(
        p_document_id    IN documents.id%TYPE,
        p_status         IN documents.status%TYPE,
        p_cbs_reference  IN documents.cbs_reference%TYPE,
        p_reason         IN document_history.reason%TYPE);
END bo_processing;
/

CREATE OR REPLACE PACKAGE BODY bo_processing AS
    PROCEDURE decide(
        p_document_id  IN documents.id%TYPE,
        p_status       IN documents.status%TYPE,
        p_rule_id      IN VARCHAR2,
        p_reason       IN document_history.reason%TYPE
    ) IS
        l_moved BOOLEAN;
    BEGIN
        IF p_status IS NULL OR p_status NOT IN ('ACCEPTED', 'MANUAL', 'REJECTED') THEN
            RAISE_APPLICATION_ERROR(-20003, 'BO-0003 a rules decision is ACCEPTED, MANUAL or REJECTED, not '
                || NVL(p_status, 'empty'));
        END IF;
        IF p_rule_id IS NULL OR LENGTH(p_rule_id) > 55 THEN
            RAISE_APPLICATION_ERROR(-20003, 'BO-0003 the rule id is missing or longer than 55 characters');
        END IF;
        IF bo_workflow.lock_status(p_document_id) <> 'SUBMITTED' THEN
            RETURN;
        END IF;
        l_moved := bo_workflow.move(p_document_id, 'SUBMITTED', p_status, 'rule:' || p_rule_id, p_reason);
    END decide;

    PROCEDURE record_posting(
        p_document_id    IN documents.id%TYPE,
        p_status         IN documents.status%TYPE,
        p_cbs_reference  IN documents.cbs_reference%TYPE,
        p_reason         IN document_history.reason%TYPE
    ) IS
        l_moved BOOLEAN;
    BEGIN
        IF p_status IS NULL OR p_status NOT IN ('POSTED', 'FAILED') THEN
            RAISE_APPLICATION_ERROR(-20003, 'BO-0003 a core banking answer is POSTED or FAILED, not '
                || NVL(p_status, 'empty'));
        END IF;
        IF p_status = 'POSTED' AND p_cbs_reference IS NULL THEN
            RAISE_APPLICATION_ERROR(-20003, 'BO-0003 a POSTED answer needs the core banking reference');
        END IF;
        IF bo_workflow.lock_status(p_document_id) IN ('POSTED', 'FAILED') THEN
            RETURN;
        END IF;
        l_moved := bo_workflow.move(p_document_id, 'ACCEPTED', p_status, 'cbs', p_reason, p_cbs_reference);
    END record_posting;
END bo_processing;
/

CREATE OR REPLACE PACKAGE bo_review AUTHID DEFINER AS
    -- Accepts a document that waits in MANUAL. Returns 1 when it changed the document and 0 when
    -- the document was already ACCEPTED, for example after a double click.
    FUNCTION approve(p_document_id IN documents.id%TYPE, p_operator IN VARCHAR2) RETURN NUMBER;

    -- Rejects a document that waits in MANUAL. The reason is shown to the client, so it is required.
    FUNCTION reject(
        p_document_id  IN documents.id%TYPE,
        p_operator     IN VARCHAR2,
        p_reason       IN document_history.reason%TYPE
    ) RETURN NUMBER;
END bo_review;
/

CREATE OR REPLACE PACKAGE BODY bo_review AS
    PROCEDURE require_operator(p_operator IN VARCHAR2) IS
    BEGIN
        IF p_operator IS NULL OR NOT REGEXP_LIKE(p_operator, '^[A-Za-z0-9._-]{1,40}$') THEN
            RAISE_APPLICATION_ERROR(-20003, 'BO-0003 the operator login is missing or malformed');
        END IF;
    END require_operator;

    FUNCTION approve(p_document_id IN documents.id%TYPE, p_operator IN VARCHAR2) RETURN NUMBER IS
    BEGIN
        require_operator(p_operator);
        RETURN CASE
            WHEN bo_workflow.move(p_document_id, 'MANUAL', 'ACCEPTED', 'operator:' || p_operator, NULL) THEN 1
            ELSE 0
        END;
    END approve;

    FUNCTION reject(
        p_document_id  IN documents.id%TYPE,
        p_operator     IN VARCHAR2,
        p_reason       IN document_history.reason%TYPE
    ) RETURN NUMBER IS
    BEGIN
        require_operator(p_operator);
        IF TRIM(p_reason) IS NULL OR LENGTH(p_reason) > 200 THEN
            RAISE_APPLICATION_ERROR(-20003, 'BO-0003 a rejection needs a reason of at most 200 characters');
        END IF;
        RETURN CASE
            WHEN bo_workflow.move(p_document_id, 'MANUAL', 'REJECTED', 'operator:' || p_operator, p_reason) THEN 1
            ELSE 0
        END;
    END reject;
END bo_review;
/
