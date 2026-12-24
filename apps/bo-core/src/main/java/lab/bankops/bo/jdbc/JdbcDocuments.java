package lab.bankops.bo.jdbc;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.Optional;
import javax.sql.DataSource;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Priority;
import lab.bankops.bo.store.DocumentView;
import lab.bankops.bo.store.Documents;
import lab.bankops.bo.store.HistoryEntry;
import lab.bankops.bo.store.StoreException;

public final class JdbcDocuments implements Documents {

    private static final String COLUMNS = """
            SELECT id, client_id, end_to_end_id, payer_iban, payee_iban, payee_name, payee_tax_id,
                   amount_minor, currency, purpose, priority, status, status_reason, decided_by,
                   cbs_reference, created_at, updated_at
              FROM documents
            """;
    private static final String FIND_FOR_CLIENT = COLUMNS + " WHERE id = ? AND client_id = ?";
    private static final String RECENT_FOR_CLIENT = COLUMNS
            + " WHERE client_id = ? ORDER BY created_at DESC, id DESC FETCH FIRST ? ROWS ONLY";
    private static final String FIND = COLUMNS + " WHERE id = ?";
    private static final String AWAITING_REVIEW = COLUMNS + """
             WHERE status = 'MANUAL'
             ORDER BY CASE priority WHEN 'HIGH' THEN 0 ELSE 1 END, created_at, id
             FETCH FIRST ? ROWS ONLY""";
    private static final String HISTORY = """
            SELECT from_status, to_status, actor, reason, changed_at
              FROM document_history
             WHERE document_id = ?
             ORDER BY id""";

    private final DataSource dataSource;

    public JdbcDocuments(DataSource dataSource) {
        this.dataSource = Objects.requireNonNull(dataSource, "dataSource");
    }

    @Override
    public Optional<DocumentView> findForClient(long clientId, long documentId) {
        return queryDocuments(FIND_FOR_CLIENT, documentId, clientId).stream().findFirst();
    }

    @Override
    public List<DocumentView> recentForClient(long clientId, int limit) {
        return queryDocuments(RECENT_FOR_CLIENT, clientId, limit);
    }

    @Override
    public Optional<DocumentView> find(long documentId) {
        return queryDocuments(FIND, documentId).stream().findFirst();
    }

    @Override
    public List<DocumentView> awaitingReview(int limit) {
        return queryDocuments(AWAITING_REVIEW, limit);
    }

    @Override
    public List<HistoryEntry> history(long documentId) {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement statement = Statements.prepare(connection, HISTORY)) {
            statement.setLong(1, documentId);
            List<HistoryEntry> entries = new ArrayList<>();
            try (ResultSet rows = statement.executeQuery()) {
                while (rows.next()) {
                    String from = rows.getString("from_status");
                    entries.add(new HistoryEntry(
                            from == null ? null : DocumentStatus.valueOf(from),
                            DocumentStatus.valueOf(rows.getString("to_status")),
                            rows.getString("actor"),
                            rows.getString("reason"),
                            rows.getObject("changed_at", OffsetDateTime.class)));
                }
            }
            return entries;
        } catch (SQLException e) {
            throw new StoreException("could not read the history of document " + documentId, e);
        }
    }

    private List<DocumentView> queryDocuments(String sql, long... parameters) {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement statement = Statements.prepare(connection, sql)) {
            for (int i = 0; i < parameters.length; i++) {
                statement.setLong(i + 1, parameters[i]);
            }
            List<DocumentView> documents = new ArrayList<>();
            try (ResultSet rows = statement.executeQuery()) {
                while (rows.next()) {
                    documents.add(document(rows));
                }
            }
            return documents;
        } catch (SQLException e) {
            throw new StoreException("could not read documents", e);
        }
    }

    private static DocumentView document(ResultSet row) throws SQLException {
        return new DocumentView(
                row.getLong("id"),
                row.getLong("client_id"),
                row.getString("end_to_end_id"),
                row.getString("payer_iban"),
                row.getString("payee_iban"),
                row.getString("payee_name"),
                row.getString("payee_tax_id"),
                row.getLong("amount_minor"),
                row.getString("currency"),
                row.getString("purpose"),
                Priority.valueOf(row.getString("priority")),
                DocumentStatus.valueOf(row.getString("status")),
                row.getString("status_reason"),
                row.getString("decided_by"),
                row.getString("cbs_reference"),
                row.getObject("created_at", OffsetDateTime.class),
                row.getObject("updated_at", OffsetDateTime.class));
    }
}
