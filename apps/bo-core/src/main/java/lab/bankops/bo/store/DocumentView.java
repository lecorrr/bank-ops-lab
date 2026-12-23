package lab.bankops.bo.store;

import java.time.OffsetDateTime;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Priority;

/**
 * A stored payment document as the client and the back office see it.
 *
 * @param statusReason why a rule or an operator gave the current status; null when nobody said
 * @param decidedBy {@code rule:<id>} or {@code operator:<login>}; null while SUBMITTED
 * @param cbsReference the core banking posting reference; null until POSTED
 */
public record DocumentView(
        long id,
        long clientId,
        String endToEndId,
        String payerIban,
        String payeeIban,
        String payeeName,
        String payeeTaxId,
        long amountMinor,
        String currency,
        String purpose,
        Priority priority,
        DocumentStatus status,
        String statusReason,
        String decidedBy,
        String cbsReference,
        OffsetDateTime createdAt,
        OffsetDateTime updatedAt) {}
