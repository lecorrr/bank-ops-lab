package lab.bankops.bo.store;

public final class DocumentNotFoundException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public DocumentNotFoundException(long documentId) {
        super("document " + documentId + " does not exist");
    }
}
