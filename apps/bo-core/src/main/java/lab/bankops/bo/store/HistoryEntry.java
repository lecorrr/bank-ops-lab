package lab.bankops.bo.store;

import java.time.OffsetDateTime;
import lab.bankops.bo.domain.DocumentStatus;

/**
 * One status change of a document.
 *
 * @param from the previous status; null for the entry that records the upload
 * @param reason why the change was made; null when nobody said
 */
public record HistoryEntry(DocumentStatus from, DocumentStatus to, String actor, String reason, OffsetDateTime at) {}
