package lab.bankops.bo.jdbc;

import java.sql.Connection;
import java.sql.SQLException;
import java.util.Objects;
import javax.sql.DataSource;

/** Readiness probe: the pool can hand out a connection that the database answers on. */
public final class DatabaseHealth {

    private static final System.Logger LOG = System.getLogger(DatabaseHealth.class.getName());
    private static final int VALIDATION_TIMEOUT_SECONDS = 2;

    private final DataSource dataSource;

    public DatabaseHealth(DataSource dataSource) {
        this.dataSource = Objects.requireNonNull(dataSource, "dataSource");
    }

    public boolean isUp() {
        try (Connection connection = dataSource.getConnection()) {
            return connection.isValid(VALIDATION_TIMEOUT_SECONDS);
        } catch (SQLException e) {
            LOG.log(System.Logger.Level.WARNING, "database health check failed: {0}", e.getMessage());
            return false;
        }
    }
}
