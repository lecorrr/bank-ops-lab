package lab.bankops.bo.domain;

import java.util.List;
import java.util.Objects;

/** A validated pain.001 upload: the client's message id and its transfers in document order. */
public record PaymentBatch(String msgId, List<PaymentOrder> orders) {

    public PaymentBatch {
        Objects.requireNonNull(msgId, "msgId");
        orders = List.copyOf(orders);
        if (orders.isEmpty()) {
            throw new IllegalArgumentException("a batch holds at least one order");
        }
    }

    /** The distinct payer accounts, in the order they first appear. */
    public List<Iban> payers() {
        return orders.stream().map(PaymentOrder::payer).distinct().toList();
    }

    public long totalMinorUnits() {
        return orders.stream().mapToLong(order -> order.amount().minorUnits()).sum();
    }
}
