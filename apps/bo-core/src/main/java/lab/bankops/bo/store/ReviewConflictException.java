package lab.bankops.bo.store;

/** An operator acted on a document that is no longer waiting for review. */
public final class ReviewConflictException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public ReviewConflictException(String message) {
        super(message);
    }
}
