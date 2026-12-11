package lab.bankops.bo.store;

public interface Review {

    /**
     * @throws DocumentNotFoundException there is no such document
     * @throws ReviewConflictException the document no longer waits for review
     */
    ReviewOutcome approve(long documentId, String operator);

    /**
     * @throws DocumentNotFoundException there is no such document
     * @throws ReviewConflictException the document no longer waits for review
     */
    ReviewOutcome reject(long documentId, String operator, String reason);
}
