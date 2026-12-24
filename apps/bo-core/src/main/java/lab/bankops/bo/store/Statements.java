package lab.bankops.bo.store;

import java.time.LocalDate;
import java.util.List;
import java.util.Optional;

/** A client's accounts, and what the bank has booked on them day by day. */
public interface Statements {

    List<Account> accounts(long clientId);

    /** The newest statements first. Empty when the account is not the client's or does not exist. */
    Optional<List<StatementView>> recent(long clientId, String iban, int limit);

    /** The camt.053 document of a day, if the account is the client's and the day has one. */
    Optional<String> document(long clientId, String iban, LocalDate day);
}
