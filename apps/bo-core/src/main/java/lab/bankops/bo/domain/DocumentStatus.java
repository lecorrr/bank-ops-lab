package lab.bankops.bo.domain;

/**
 * Where a payment document is in its life. The allowed moves are enforced by the database
 * package bo_workflow; the applications only read and request them.
 */
public enum DocumentStatus {
    /** Uploaded by the client, waiting for the B2 rules. */
    SUBMITTED,
    /** A rule asked for an operator's review in the back office. */
    MANUAL,
    /** Cleared by a rule or an operator, waiting for the core banking system. */
    ACCEPTED,
    /** Refused by a rule or an operator. Final. */
    REJECTED,
    /** Posted by the core banking system. Final. */
    POSTED,
    /** Refused by the core banking system, for example for lack of funds. Final. */
    FAILED
}
