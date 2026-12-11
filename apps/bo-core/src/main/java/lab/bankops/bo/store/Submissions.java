package lab.bankops.bo.store;

import lab.bankops.bo.domain.PaymentBatch;

public interface Submissions {

    /**
     * Stores every document of the batch in one transaction, with its history entry and a
     * document.submitted outbox event.
     *
     * @throws AccountNotAllowedException a payer account is not an active account of this client
     * @throws DuplicateMessageException the MsgId was already used for a different document
     */
    SubmissionResult submit(long clientId, PaymentBatch batch, byte[] requestSha256);
}
