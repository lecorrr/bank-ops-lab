package lab.bankops.bo.jdbc;

import java.sql.SQLException;
import java.util.Locale;

/** Oracle error codes the store reacts to, including the BO- codes raised by the workflow packages. */
final class OracleErrors {

    static final int UNIQUE_VIOLATION = 1;
    static final int DOCUMENT_NOT_FOUND = 20001;
    static final int WRONG_STATUS = 20002;
    static final int INVALID_ARGUMENT = 20003;

    private OracleErrors() {}

    static boolean isUniqueViolation(SQLException e, String constraint) {
        return e.getErrorCode() == UNIQUE_VIOLATION
                && e.getMessage() != null
                && e.getMessage().toUpperCase(Locale.ROOT).contains(constraint);
    }

    /** The text given to RAISE_APPLICATION_ERROR, without the ORA- prefix and the PL/SQL call stack. */
    static String applicationMessage(SQLException e) {
        String firstLine = e.getMessage() == null ? "" : e.getMessage().lines().findFirst().orElse("");
        int start = firstLine.indexOf("BO-");
        return start >= 0 ? firstLine.substring(start) : firstLine;
    }
}
