package lab.bankops.bo.jdbc;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Objects;
import java.util.Optional;
import javax.sql.DataSource;
import lab.bankops.bo.store.Client;
import lab.bankops.bo.store.Clients;
import lab.bankops.bo.store.StoreException;

public final class JdbcClients implements Clients {

    private static final String FIND_BY_TOKEN = """
            SELECT c.id, c.code, c.name
              FROM client_tokens t
              JOIN clients c ON c.id = t.client_id
             WHERE t.token_sha256 = ?
               AND t.revoked_at IS NULL""";

    private final DataSource dataSource;

    public JdbcClients(DataSource dataSource) {
        this.dataSource = Objects.requireNonNull(dataSource, "dataSource");
    }

    @Override
    public Optional<Client> findByToken(byte[] tokenSha256) {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement statement = Statements.prepare(connection, FIND_BY_TOKEN)) {
            statement.setBytes(1, tokenSha256);
            try (ResultSet row = statement.executeQuery()) {
                return row.next()
                        ? Optional.of(new Client(row.getLong("id"), row.getString("code"), row.getString("name")))
                        : Optional.empty();
            }
        } catch (SQLException e) {
            throw new StoreException("could not look up a client token", e);
        }
    }
}
