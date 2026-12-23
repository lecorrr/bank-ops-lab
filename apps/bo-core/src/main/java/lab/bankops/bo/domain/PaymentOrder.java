package lab.bankops.bo.domain;

import java.util.Objects;

/** One credit transfer from a pain.001 document, already validated. */
public record PaymentOrder(
        String endToEndId,
        Iban payer,
        Iban payee,
        String payeeName,
        TaxId payeeTaxId,
        Amount amount,
        String purpose,
        Priority priority) {

    public PaymentOrder {
        Objects.requireNonNull(endToEndId, "endToEndId");
        Objects.requireNonNull(payer, "payer");
        Objects.requireNonNull(payee, "payee");
        Objects.requireNonNull(payeeName, "payeeName");
        Objects.requireNonNull(payeeTaxId, "payeeTaxId");
        Objects.requireNonNull(amount, "amount");
        Objects.requireNonNull(purpose, "purpose");
        Objects.requireNonNull(priority, "priority");
    }
}
