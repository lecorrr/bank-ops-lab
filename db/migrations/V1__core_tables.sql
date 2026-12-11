-- Business Online core tables: the corporate clients, the accounts they own, the payment documents
-- they submit, every status change of a document, and the outbox that hands documents to B2-side
-- processing through RabbitMQ. Amounts are kopiykas in NUMBER(15); every moment is a TIMESTAMP
-- WITH TIME ZONE. Text columns use CHAR semantics because names and purposes are Ukrainian.

CREATE TABLE clients (
    id          NUMBER(19) GENERATED ALWAYS AS IDENTITY,
    code        VARCHAR2(8 CHAR) NOT NULL,
    name        VARCHAR2(200 CHAR) NOT NULL,
    created_at  TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    CONSTRAINT clients_pk PRIMARY KEY (id),
    CONSTRAINT clients_one_per_code UNIQUE (code),
    CONSTRAINT clients_code_is_edrpou CHECK (REGEXP_LIKE(code, '^[0-9]{8}$'))
);

COMMENT ON COLUMN clients.code IS 'EDRPOU code of the company';

CREATE TABLE client_tokens (
    id            NUMBER(19) GENERATED ALWAYS AS IDENTITY,
    client_id     NUMBER(19) NOT NULL,
    label         VARCHAR2(40 CHAR) NOT NULL,
    token_sha256  RAW(32) NOT NULL,
    created_at    TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    revoked_at    TIMESTAMP WITH TIME ZONE,
    CONSTRAINT client_tokens_pk PRIMARY KEY (id),
    CONSTRAINT client_tokens_client_fk FOREIGN KEY (client_id) REFERENCES clients (id),
    CONSTRAINT client_tokens_one_per_hash UNIQUE (token_sha256),
    CONSTRAINT client_tokens_one_label_per_client UNIQUE (client_id, label)
);

COMMENT ON COLUMN client_tokens.token_sha256 IS 'SHA-256 of the API token; the token itself is never stored';
COMMENT ON COLUMN client_tokens.revoked_at IS 'NULL while the token may be used';

CREATE TABLE accounts (
    iban       VARCHAR2(29 CHAR) NOT NULL,
    client_id  NUMBER(19) NOT NULL,
    currency   VARCHAR2(3 CHAR) DEFAULT 'UAH' NOT NULL,
    status     VARCHAR2(10 CHAR) DEFAULT 'ACTIVE' NOT NULL,
    CONSTRAINT accounts_pk PRIMARY KEY (iban),
    CONSTRAINT accounts_client_fk FOREIGN KEY (client_id) REFERENCES clients (id),
    -- Target of the documents' ownership key: a document's payer account belongs to its client.
    CONSTRAINT accounts_iban_with_owner UNIQUE (iban, client_id),
    CONSTRAINT accounts_iban_is_ukrainian CHECK (REGEXP_LIKE(iban, '^UA[0-9]{27}$')),
    CONSTRAINT accounts_currency_is_uah CHECK (currency = 'UAH'),
    CONSTRAINT accounts_status_known CHECK (status IN ('ACTIVE', 'BLOCKED', 'CLOSED'))
);

CREATE INDEX accounts_by_client ON accounts (client_id);

CREATE TABLE submissions (
    id              NUMBER(19) GENERATED ALWAYS AS IDENTITY,
    client_id       NUMBER(19) NOT NULL,
    msg_id          VARCHAR2(35 CHAR) NOT NULL,
    request_sha256  RAW(32) NOT NULL,
    created_at      TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    CONSTRAINT submissions_pk PRIMARY KEY (id),
    CONSTRAINT submissions_client_fk FOREIGN KEY (client_id) REFERENCES clients (id),
    -- The pain.001 MsgId is the client's idempotency key: a retried upload returns the first result.
    CONSTRAINT submissions_one_per_msg_id UNIQUE (client_id, msg_id),
    CONSTRAINT submissions_id_with_client UNIQUE (id, client_id)
);

COMMENT ON COLUMN submissions.request_sha256 IS 'SHA-256 of the uploaded document, to tell a retry from a reused MsgId';

CREATE TABLE documents (
    id             NUMBER(19) GENERATED ALWAYS AS IDENTITY,
    submission_id  NUMBER(19) NOT NULL,
    client_id      NUMBER(19) NOT NULL,
    end_to_end_id  VARCHAR2(35 CHAR) NOT NULL,
    payer_iban     VARCHAR2(29 CHAR) NOT NULL,
    payee_iban     VARCHAR2(29 CHAR) NOT NULL,
    payee_name     VARCHAR2(140 CHAR) NOT NULL,
    payee_tax_id   VARCHAR2(10 CHAR) NOT NULL,
    amount_minor   NUMBER(15) NOT NULL,
    currency       VARCHAR2(3 CHAR) NOT NULL,
    purpose        VARCHAR2(140 CHAR) NOT NULL,
    status         VARCHAR2(10 CHAR) DEFAULT 'SUBMITTED' NOT NULL,
    status_reason  VARCHAR2(200 CHAR),
    decided_by     VARCHAR2(60 CHAR),
    cbs_reference  VARCHAR2(40 CHAR),
    created_at     TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    updated_at     TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    version        NUMBER(10) DEFAULT 0 NOT NULL,
    CONSTRAINT documents_pk PRIMARY KEY (id),
    CONSTRAINT documents_submission_of_client FOREIGN KEY (submission_id, client_id)
        REFERENCES submissions (id, client_id),
    CONSTRAINT documents_payer_owned_by_client FOREIGN KEY (payer_iban, client_id)
        REFERENCES accounts (iban, client_id),
    CONSTRAINT documents_one_per_end_to_end_id UNIQUE (submission_id, end_to_end_id),
    CONSTRAINT documents_amount_positive CHECK (amount_minor > 0),
    CONSTRAINT documents_currency_is_uah CHECK (currency = 'UAH'),
    CONSTRAINT documents_payee_iban_is_ukrainian CHECK (REGEXP_LIKE(payee_iban, '^UA[0-9]{27}$')),
    CONSTRAINT documents_payee_tax_id_format CHECK (REGEXP_LIKE(payee_tax_id, '^([0-9]{8}|[0-9]{10})$')),
    CONSTRAINT documents_status_known CHECK (
        status IN ('SUBMITTED', 'MANUAL', 'ACCEPTED', 'REJECTED', 'POSTED', 'FAILED')),
    CONSTRAINT documents_posted_has_reference CHECK (status <> 'POSTED' OR cbs_reference IS NOT NULL)
);

COMMENT ON COLUMN documents.status_reason IS 'Why a rule or an operator gave the current status; NULL when nobody said';
COMMENT ON COLUMN documents.decided_by IS 'rule:<id> or operator:<login> once the document left SUBMITTED';
COMMENT ON COLUMN documents.cbs_reference IS 'Core banking posting reference, set when POSTED';

-- Client's document list, newest first.
CREATE INDEX documents_by_client_recent ON documents (client_id, created_at DESC, id DESC);
-- Back-office review queue and the "documents stuck in a status" checks.
CREATE INDEX documents_by_status_age ON documents (status, created_at);
-- Support the two composite foreign keys.
CREATE INDEX documents_by_payer ON documents (payer_iban, client_id);
CREATE INDEX documents_by_submission ON documents (submission_id, client_id);

CREATE TABLE document_history (
    id           NUMBER(19) GENERATED ALWAYS AS IDENTITY,
    document_id  NUMBER(19) NOT NULL,
    from_status  VARCHAR2(10 CHAR),
    to_status    VARCHAR2(10 CHAR) NOT NULL,
    actor        VARCHAR2(60 CHAR) NOT NULL,
    reason       VARCHAR2(200 CHAR),
    changed_at   TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    CONSTRAINT document_history_pk PRIMARY KEY (id),
    CONSTRAINT document_history_document_fk FOREIGN KEY (document_id) REFERENCES documents (id)
);

COMMENT ON COLUMN document_history.from_status IS 'NULL for the entry that records the upload';

CREATE INDEX document_history_by_document ON document_history (document_id, id);

CREATE TABLE document_events (
    id            NUMBER(19) GENERATED ALWAYS AS IDENTITY,
    document_id   NUMBER(19) NOT NULL,
    event_type    VARCHAR2(30 CHAR) NOT NULL,
    created_at    TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    published_at  TIMESTAMP WITH TIME ZONE,
    CONSTRAINT document_events_pk PRIMARY KEY (id),
    CONSTRAINT document_events_document_fk FOREIGN KEY (document_id) REFERENCES documents (id),
    CONSTRAINT document_events_type_known CHECK (event_type IN ('document.submitted', 'document.accepted'))
);

COMMENT ON TABLE document_events IS 'Transactional outbox: written with the state change, published to RabbitMQ by the B2 relay';
COMMENT ON COLUMN document_events.published_at IS 'NULL until the relay got a publisher confirm from RabbitMQ';

-- Oracle has no partial indexes, but it does not index rows whose key is entirely NULL, so this
-- index holds only the events that still wait for the relay and stays small however big the table grows.
CREATE INDEX document_events_pending ON document_events (CASE WHEN published_at IS NULL THEN id END);
CREATE INDEX document_events_by_document ON document_events (document_id);
