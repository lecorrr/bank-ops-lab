package lab.bankops.bo.store;

/** A corporate client of the bank, as identified by one of its API tokens. */
public record Client(long id, String code, String name) {}
