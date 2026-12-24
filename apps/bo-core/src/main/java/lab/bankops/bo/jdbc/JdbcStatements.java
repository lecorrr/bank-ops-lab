package lab.bankops.bo.jdbc;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.Optional;
import javax.sql.DataSource;
import lab.bankops.bo.store.Account;
import lab.bankops.bo.store.StatementView;
import lab.bankops.bo.store.Statements;
import lab.bankops.bo.store.StoreException;

public final class JdbcStatements implements Statements {

    private static final String ACCOUNTS = "SELECT iban, currency, status FROM accounts WHERE client_id = ? ORDER BY iban";
    /** The client's account has a row even without a statement, and another client's has none. */
    private static final String RECENT = """
            SELECT s.business_day, s.opening_minor, s.closing_minor, s.entries, s.created_at
              FROM accounts a
              LEFT JOIN statements s ON s.iban = a.iban
             WHERE a.client_id = ? AND a.iban = ?
             ORDER BY s.business_day DESC
             FETCH FIRST ? ROWS ONLY""";
    private static final String DOCUMENT = """
            SELECT s.content
              FROM accounts a
              JOIN statements s ON s.iban = a.iban
             WHERE a.client_id = ? AND a.iban = ? AND s.business_day = ?""";

    private final DataSource dataSource;

    public JdbcStatements(DataSource dataSource) {
        this.dataSource = Objects.requireNonNull(dataSource, "dataSource");
    }

    @Override
    public List<Account> accounts(long clientId) {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement statement = connection.prepareStatement(ACCOUNTS)) {
            statement.setLong(1, clientId);
            List<Account> accounts = new ArrayList<>();
            try (ResultSet rows = statement.executeQuery()) {
                while (rows.next()) {
                    accounts.add(new Account(rows.getString("iban"), rows.getString("currency"), rows.getString("status")));
                }
            }
            return accounts;
        } catch (SQLException e) {
            throw new StoreException("could not read the accounts of client " + clientId, e);
        }
    }

    @Override
    public Optional<List<StatementView>> recent(long clientId, String iban, int limit) {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement statement = connection.prepareStatement(RECENT)) {
            statement.setLong(1, clientId);
            statement.setString(2, iban);
            statement.setInt(3, limit);
            try (ResultSet rows = statement.executeQuery()) {
                if (!rows.next()) {
                    return Optional.empty();
                }
                List<StatementView> statements = new ArrayList<>();
                do {
                    LocalDate day = rows.getObject("business_day", LocalDate.class);
                    if (day != null) {
                        statements.add(new StatementView(
                                day,
                                rows.getLong("opening_minor"),
                                rows.getLong("closing_minor"),
                                rows.getInt("entries"),
                                rows.getObject("created_at", OffsetDateTime.class)));
                    }
                } while (rows.next());
                return Optional.of(statements);
            }
        } catch (SQLException e) {
            throw new StoreException("could not read the statements of client " + clientId, e);
        }
    }

    @Override
    public Optional<String> document(long clientId, String iban, LocalDate day) {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement statement = connection.prepareStatement(DOCUMENT)) {
            statement.setLong(1, clientId);
            statement.setString(2, iban);
            statement.setObject(3, day);
            try (ResultSet rows = statement.executeQuery()) {
                return rows.next() ? Optional.of(rows.getString("content")) : Optional.empty();
            }
        } catch (SQLException e) {
            throw new StoreException("could not read a statement of client " + clientId, e);
        }
    }
}
