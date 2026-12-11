-- Least privilege per application. The roles are created by db/admin/app_users.sql before the
-- first migration; this file decides what each of them may touch.

-- bo-web: authenticates clients, stores uploaded documents with their history and outbox rows,
-- and shows the client their documents. It cannot change a status after the upload.
GRANT SELECT ON clients TO bo_web_role;
GRANT SELECT ON client_tokens TO bo_web_role;
GRANT SELECT ON accounts TO bo_web_role;
GRANT SELECT, INSERT ON submissions TO bo_web_role;
GRANT SELECT, INSERT ON documents TO bo_web_role;
GRANT INSERT ON document_history TO bo_web_role;
GRANT INSERT ON document_events TO bo_web_role;

-- bo-backoffice: reads documents and approves or rejects the ones in MANUAL, through bo_review only.
GRANT SELECT ON clients TO bo_backoffice_role;
GRANT SELECT ON documents TO bo_backoffice_role;
GRANT SELECT ON document_history TO bo_backoffice_role;
GRANT EXECUTE ON bo_review TO bo_backoffice_role;

-- b2-side: reads documents, claims outbox rows (SELECT ... FOR UPDATE needs SELECT, not READ),
-- marks them published, and records decisions and postings through bo_processing only.
GRANT SELECT ON documents TO bo_b2_role;
GRANT SELECT, UPDATE (published_at) ON document_events TO bo_b2_role;
GRANT EXECUTE ON bo_processing TO bo_b2_role;
