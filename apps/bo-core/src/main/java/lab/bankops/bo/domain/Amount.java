package lab.bankops.bo.domain;

import java.math.BigDecimal;
import java.util.regex.Pattern;

/** A positive hryvnia amount, held in kopiykas. */
public record Amount(long minorUnits) {

    /** The largest amount the schema stores: NUMBER(15) kopiykas. */
    public static final long MAX_MINOR_UNITS = 999_999_999_999_999L;

    /** ISO 20022 amounts are plain decimals; exponents and signs are not part of the format. */
    private static final Pattern DECIMAL = Pattern.compile("\\d{1,13}(\\.\\d{1,2})?");

    public Amount {
        if (minorUnits <= 0 || minorUnits > MAX_MINOR_UNITS) {
            throw new ValidationException("amount", "must be between 0.01 and 9999999999999.99");
        }
    }

    /** Parses an amount such as {@code 1250}, {@code 1250.5} or {@code 1250.50}. */
    public static Amount parse(String text) {
        if (text == null || !DECIMAL.matcher(text).matches()) {
            throw new ValidationException("amount", "must be a decimal number with at most two fraction digits");
        }
        return new Amount(new BigDecimal(text).movePointRight(2).longValueExact());
    }

    public String toDecimalString() {
        return decimal(minorUnits);
    }

    /** Kopiykas as hryvnias, for a balance, which can be anything an amount cannot: 0 or less. */
    public static String decimal(long minorUnits) {
        return BigDecimal.valueOf(minorUnits, 2).toPlainString();
    }
}
