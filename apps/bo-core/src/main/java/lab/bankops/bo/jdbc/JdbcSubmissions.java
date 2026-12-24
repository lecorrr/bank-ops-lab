package lab.bankops.bo.jdbc;

import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import javax.sql.DataSource;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Iban;
import lab.bankops.bo.domain.PaymentBatch;
import lab.bankops.bo.domain.PaymentOrder;
import lab.bankops.bo.store.AccountNotAllowedException;
import lab.bankops.bo.store.DuplicateMessageException;
import lab.bankops.bo.store.StoreException;
import lab.bankops.bo.store.SubmissionResult;
import lab.bankops.bo.store.SubmittedDocument;
import lab.bankops.bo.store.Submissions;

public final class JdbcSubmissions implements Submissions {

    private static final System.Logger LOG = System.getLogger(JdbcSubmissions.class.getName());

    /**
     * The locks that the inserts take anyway, on what they write to and refer to. An insert waits for a
     * locked table for as long as it is locked, with its connection in hand; this gives up. JDBC's query
     * timeout would not do: it sends a break, and an Oracle that is set up like the lab's
     * (DISABLE_OOB and BREAK_POLL_SKIP in sqlnet.ora) does not notice one while it waits for a lock.
     */
    private static final String LOCK_TABLES = """
            LOCK TABLE clients, accounts, submissions, documents, document_history, document_events
              IN ROW EXCLUSIVE MODE WAIT 5""";
    private static final String INSERT_SUBMISSION =
            "INSERT INTO submissions (client_id, msg_id, request_sha256) VALUES (?, ?, ?)";
    private static final String INSERT_DOCUMENT = """
            INSERT INTO documents (submission_id, client_id, end_to_end_id, payer_iban, payee_iban,
                                   payee_name, payee_tax_id, amount_minor, currency, purpose, priority)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'UAH', ?, ?)""";
    private static final String INSERT_HISTORY =
            "INSERT INTO document_history (document_id, from_status, to_status, actor) VALUES (?, NULL, 'SUBMITTED', ?)";
    private static final String INSERT_EVENT =
            "INSERT INTO document_events (document_id, event_type) VALUES (?, 'document.submitted')";
    private static final String FIND_SUBMISSION =
            "SELECT id, request_sha256 FROM submissions WHERE client_id = ? AND msg_id = ?";
    private static final String DOCUMENTS_OF_SUBMISSION =
            "SELECT id, end_to_end_id, status FROM documents WHERE submission_id = ? ORDER BY id";
    private static final String[] GENERATED_ID = {"ID"};

    private final DataSource dataSource;

    public JdbcSubmissions(DataSource dataSource) {
        this.dataSource = Objects.requireNonNull(dataSource, "dataSource");
    }

    @Override
    public SubmissionResult submit(long clientId, PaymentBatch batch, byte[] requestSha256) {
        try (Connection connection = dataSource.getConnection()) {
            connection.setAutoCommit(false);
            try {
                lockTables(connection);
                requireActiveAccountsOf(connection, clientId, batch.payers());
                long submissionId = insertSubmission(connection, clientId, batch.msgId(), requestSha256);
                List<SubmittedDocument> documents = insertDocuments(connection, submissionId, clientId, batch);
                connection.commit();
                return new SubmissionResult(submissionId, false, documents);
            } catch (SQLException e) {
                connection.rollback();
                if (OracleErrors.isUniqueViolation(e, "SUBMISSIONS_ONE_PER_MSG_ID")) {
                    return replay(connection, clientId, batch.msgId(), requestSha256);
                }
                throw e;
            } catch (RuntimeException e) {
                connection.rollback();
                throw e;
            } finally {
                restoreAutoCommit(connection);
            }
        } catch (SQLException e) {
            throw new StoreException("could not store the document with MsgId " + batch.msgId(), e);
        }
    }

    private static void lockTables(Connection connection) throws SQLException {
        try (Statement statement = connection.createStatement()) {
            statement.execute(LOCK_TABLES);
        }
    }

    private static void requireActiveAccountsOf(Connection connection, long clientId, List<Iban> payers)
            throws SQLException {
        // Only the number of placeholders is built here; every value is bound.
        String placeholders = String.join(", ", Collections.nCopies(payers.size(), "?"));
        String sql = "SELECT iban FROM accounts WHERE client_id = ? AND status = 'ACTIVE' AND iban IN ("
                + placeholders + ")";
        Set<String> found = new HashSet<>();
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setLong(1, clientId);
            for (int i = 0; i < payers.size(); i++) {
                statement.setString(i + 2, payers.get(i).value());
            }
            try (ResultSet rows = statement.executeQuery()) {
                while (rows.next()) {
                    found.add(rows.getString(1));
                }
            }
        }
        for (Iban payer : payers) {
            if (!found.contains(payer.value())) {
                throw new AccountNotAllowedException(payer);
            }
        }
    }

    private static long insertSubmission(Connection connection, long clientId, String msgId, byte[] requestSha256)
            throws SQLException {
        try (PreparedStatement statement = connection.prepareStatement(INSERT_SUBMISSION, GENERATED_ID)) {
            statement.setLong(1, clientId);
            statement.setString(2, msgId);
            statement.setBytes(3, requestSha256);
            statement.executeUpdate();
            return generatedId(statement);
        }
    }

    private static List<SubmittedDocument> insertDocuments(
            Connection connection, long submissionId, long clientId, PaymentBatch batch) throws SQLException {
        List<SubmittedDocument> documents = new ArrayList<>(batch.orders().size());
        try (PreparedStatement statement = connection.prepareStatement(INSERT_DOCUMENT, GENERATED_ID)) {
            for (PaymentOrder order : batch.orders()) {
                statement.setLong(1, submissionId);
                statement.setLong(2, clientId);
                statement.setString(3, order.endToEndId());
                statement.setString(4, order.payer().value());
                statement.setString(5, order.payee().value());
                statement.setString(6, order.payeeName());
                statement.setString(7, order.payeeTaxId().value());
                statement.setLong(8, order.amount().minorUnits());
                statement.setString(9, order.purpose());
                statement.setString(10, order.priority().name());
                statement.executeUpdate();
                documents.add(new SubmittedDocument(generatedId(statement), order.endToEndId(), DocumentStatus.SUBMITTED));
            }
        }
        try (PreparedStatement history = connection.prepareStatement(INSERT_HISTORY);
                PreparedStatement events = connection.prepareStatement(INSERT_EVENT)) {
            String actor = "client:" + clientId;
            for (SubmittedDocument document : documents) {
                history.setLong(1, document.id());
                history.setString(2, actor);
                history.addBatch();
                events.setLong(1, document.id());
                events.addBatch();
            }
            history.executeBatch();
            events.executeBatch();
        }
        return documents;
    }

    private static SubmissionResult replay(Connection connection, long clientId, String msgId, byte[] requestSha256)
            throws SQLException {
        long submissionId;
        try (PreparedStatement statement = connection.prepareStatement(FIND_SUBMISSION)) {
            statement.setLong(1, clientId);
            statement.setString(2, msgId);
            try (ResultSet row = statement.executeQuery()) {
                if (!row.next()) {
                    throw new SQLException("submission " + msgId + " vanished after a unique key violation");
                }
                if (!MessageDigest.isEqual(row.getBytes("request_sha256"), requestSha256)) {
                    throw new DuplicateMessageException(msgId);
                }
                submissionId = row.getLong("id");
            }
        }
        List<SubmittedDocument> documents = new ArrayList<>();
        try (PreparedStatement statement = connection.prepareStatement(DOCUMENTS_OF_SUBMISSION)) {
            statement.setLong(1, submissionId);
            try (ResultSet rows = statement.executeQuery()) {
                while (rows.next()) {
                    documents.add(new SubmittedDocument(
                            rows.getLong("id"), rows.getString("end_to_end_id"), DocumentStatus.valueOf(rows.getString("status"))));
                }
            }
        }
        connection.rollback();
        return new SubmissionResult(submissionId, true, documents);
    }

    /** Pools hand the connection to the next request as it is, so the default comes back here. */
    private static void restoreAutoCommit(Connection connection) {
        try {
            connection.setAutoCommit(true);
        } catch (SQLException e) {
            // Not rethrown: it would hide the exception that ended the transaction.
            LOG.log(System.Logger.Level.WARNING, "could not restore autocommit on a pooled connection", e);
        }
    }

    private static long generatedId(PreparedStatement statement) throws SQLException {
        try (ResultSet keys = statement.getGeneratedKeys()) {
            if (!keys.next()) {
                throw new SQLException("the database returned no generated id");
            }
            return keys.getLong(1);
        }
    }
}
