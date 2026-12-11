package lab.bankops.bo.store;

import lab.bankops.bo.domain.DocumentStatus;

/** A document created by an upload, with its current status. */
public record SubmittedDocument(long id, String endToEndId, DocumentStatus status) {}
