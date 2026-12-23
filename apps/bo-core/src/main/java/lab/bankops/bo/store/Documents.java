package lab.bankops.bo.store;

import java.util.List;
import java.util.Optional;

public interface Documents {

    /** Finds a document only if it belongs to this client. */
    Optional<DocumentView> findForClient(long clientId, long documentId);

    /** The client's newest documents first. */
    List<DocumentView> recentForClient(long clientId, int limit);

    /** Back office: finds any document. */
    Optional<DocumentView> find(long documentId);

    /** Back office: documents in MANUAL, urgent payments first and among equals the oldest first. */
    List<DocumentView> awaitingReview(int limit);

    /** Every status change of the document, the oldest first. */
    List<HistoryEntry> history(long documentId);
}
