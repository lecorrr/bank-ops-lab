package lab.bankops.bo.store;

/** What an approve or reject request did to the document. */
public enum ReviewOutcome {
    CHANGED,
    /** The document already had the requested status, for example after a double click. */
    ALREADY_DONE
}
