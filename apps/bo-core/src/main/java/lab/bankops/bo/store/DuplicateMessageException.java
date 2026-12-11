package lab.bankops.bo.store;

/** The client already used this MsgId for a different document. */
public final class DuplicateMessageException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public DuplicateMessageException(String msgId) {
        super("MsgId " + msgId + " was already used for a different document");
    }
}
