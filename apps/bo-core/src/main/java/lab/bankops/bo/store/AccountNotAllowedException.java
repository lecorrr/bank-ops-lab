package lab.bankops.bo.store;

import lab.bankops.bo.domain.Iban;

/** A payer account is not an active account of the client that sent the document. */
public final class AccountNotAllowedException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public AccountNotAllowedException(Iban account) {
        super("payer account " + account.masked() + " is not an active account of this client");
    }
}
