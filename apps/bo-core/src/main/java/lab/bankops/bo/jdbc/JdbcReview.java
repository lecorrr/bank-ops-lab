package lab.bankops.bo.jdbc;

import java.sql.CallableStatement;
import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Types;
import java.util.Objects;
import javax.sql.DataSource;
import lab.bankops.bo.domain.ValidationException;
import lab.bankops.bo.store.DocumentNotFoundException;
import lab.bankops.bo.store.Review;
import lab.bankops.bo.store.ReviewConflictException;
import lab.bankops.bo.store.ReviewOutcome;
import lab.bankops.bo.store.StoreException;

/** Approve and reject go through the bo_review package, which owns the workflow rules. */
public final class JdbcReview implements Review {

    private static final String APPROVE = "{? = call bo_review.approve(?, ?)}";
    private static final String REJECT = "{? = call bo_review.reject(?, ?, ?)}";

    private final DataSource dataSource;

    public JdbcReview(DataSource dataSource) {
        this.dataSource = Objects.requireNonNull(dataSource, "dataSource");
    }

    @Override
    public ReviewOutcome approve(long documentId, String operator) {
        return call(APPROVE, documentId, operator, null);
    }

    @Override
    public ReviewOutcome reject(long documentId, String operator, String reason) {
        return call(REJECT, documentId, operator, reason);
    }

    private ReviewOutcome call(String sql, long documentId, String operator, String reason) {
        try (Connection connection = dataSource.getConnection();
                CallableStatement statement = Statements.prepareCall(connection, sql)) {
            statement.registerOutParameter(1, Types.INTEGER);
            statement.setLong(2, documentId);
            statement.setString(3, operator);
            if (reason != null) {
                statement.setString(4, reason);
            }
            statement.execute();
            if (!connection.getAutoCommit()) {
                connection.commit();
            }
            return statement.getInt(1) == 1 ? ReviewOutcome.CHANGED : ReviewOutcome.ALREADY_DONE;
        } catch (SQLException e) {
            throw translate(e, documentId);
        }
    }

    private static RuntimeException translate(SQLException e, long documentId) {
        return switch (e.getErrorCode()) {
            case OracleErrors.DOCUMENT_NOT_FOUND -> new DocumentNotFoundException(documentId);
            case OracleErrors.WRONG_STATUS -> new ReviewConflictException(OracleErrors.applicationMessage(e));
            case OracleErrors.INVALID_ARGUMENT -> new ValidationException("review", OracleErrors.applicationMessage(e));
            default -> new StoreException("could not record the review of document " + documentId, e);
        };
    }
}
