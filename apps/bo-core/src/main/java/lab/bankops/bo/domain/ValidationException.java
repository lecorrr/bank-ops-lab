package lab.bankops.bo.domain;

/**
 * A payment instruction the bank refuses before storing anything. The field names where the
 * problem is (an XML path inside a pain.001 document), the problem says what to fix.
 */
public final class ValidationException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    private final String field;
    private final String problem;

    public ValidationException(String field, String problem) {
        super(field + ": " + problem);
        this.field = field;
        this.problem = problem;
    }

    public String field() {
        return field;
    }

    public String problem() {
        return problem;
    }

    /** The same problem reported at a more precise location. */
    public ValidationException at(String location) {
        return new ValidationException(location, problem);
    }
}
