package lab.bankops.bo.domain;

import java.math.BigInteger;
import java.util.regex.Pattern;

/** A Ukrainian IBAN: UA, two check digits and 25 digits, valid under the ISO 13616 mod-97 check. */
public record Iban(String value) {

    private static final Pattern FORMAT = Pattern.compile("UA\\d{27}");
    private static final BigInteger MODULUS = BigInteger.valueOf(97);
    /** "UA" as ISO 13616 digits: U = 30, A = 10. */
    private static final String COUNTRY_DIGITS = "3010";

    public Iban {
        if (value == null || !FORMAT.matcher(value).matches()) {
            throw new ValidationException("IBAN", "must be UA followed by 27 digits");
        }
        String rearranged = value.substring(4) + COUNTRY_DIGITS + value.substring(2, 4);
        if (new BigInteger(rearranged).mod(MODULUS).intValue() != 1) {
            throw new ValidationException("IBAN", "check digits do not match the account number");
        }
    }

    /** Hides all but the last four digits, for logs and lists. */
    public String masked() {
        return "UA**" + value.substring(value.length() - 4);
    }

    @Override
    public String toString() {
        return value;
    }
}
