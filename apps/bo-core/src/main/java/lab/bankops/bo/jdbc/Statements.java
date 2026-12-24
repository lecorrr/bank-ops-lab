package lab.bankops.bo.jdbc;

import java.sql.CallableStatement;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.sql.Statement;

/**
 * Prepares statements that give up. One that waits for a lock keeps its connection, and with enough
 * of them the pool has none left for anything else. Every statement of the applications takes
 * milliseconds, so one that is not done after {@value #PATIENCE_SECONDS} seconds is waiting; Oracle
 * then ends it with ORA-01013.
 */
final class Statements {

    static final int PATIENCE_SECONDS = 5;

    private Statements() {}

    static PreparedStatement prepare(Connection connection, String sql) throws SQLException {
        return patient(connection.prepareStatement(sql));
    }

    static PreparedStatement prepareReturning(Connection connection, String sql, String... generatedColumns)
            throws SQLException {
        return patient(connection.prepareStatement(sql, generatedColumns));
    }

    static CallableStatement prepareCall(Connection connection, String sql) throws SQLException {
        return patient(connection.prepareCall(sql));
    }

    private static <S extends Statement> S patient(S statement) throws SQLException {
        try {
            statement.setQueryTimeout(PATIENCE_SECONDS);
            return statement;
        } catch (SQLException e) {
            statement.close();
            throw e;
        }
    }
}
