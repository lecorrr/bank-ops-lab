package lab.bankops.bo.store;

/** The database could not be reached or failed in a way the caller cannot fix. */
public final class StoreException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public StoreException(String message, Throwable cause) {
        super(message, cause);
    }
}
