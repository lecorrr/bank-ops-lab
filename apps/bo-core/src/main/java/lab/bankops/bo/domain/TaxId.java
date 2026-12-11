package lab.bankops.bo.domain;

import java.util.regex.Pattern;

/** A Ukrainian tax identifier: an 8-digit EDRPOU company code or a 10-digit personal RNOKPP. */
public record TaxId(String value) {

    private static final Pattern FORMAT = Pattern.compile("\\d{8}|\\d{10}");

    public TaxId {
        if (value == null || !FORMAT.matcher(value).matches()) {
            throw new ValidationException("tax id", "must be an 8-digit EDRPOU or a 10-digit RNOKPP");
        }
    }

    @Override
    public String toString() {
        return value;
    }
}
