package lab.bankops.bo.store;

import java.time.LocalDate;
import java.time.OffsetDateTime;

/** What a list says about a statement; the statement itself is a document of its own. */
public record StatementView(
        LocalDate day, long openingMinor, long closingMinor, int entries, OffsetDateTime createdAt) {}
