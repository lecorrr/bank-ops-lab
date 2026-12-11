package lab.bankops.bo.domain;

/** Checks for the free-text fields of a payment: names and the purpose. */
public final class Texts {

    private Texts() {}

    /**
     * Returns the text without surrounding whitespace, refusing it when it is missing, too long or
     * holds control characters (they break statements, CSV exports and terminals downstream).
     */
    public static String required(String text, String field, int maxLength) {
        if (text == null || text.isBlank()) {
            throw new ValidationException(field, "is required");
        }
        String stripped = text.strip();
        if (stripped.codePointCount(0, stripped.length()) > maxLength) {
            throw new ValidationException(field, "must be at most " + maxLength + " characters");
        }
        if (stripped.codePoints().anyMatch(Character::isISOControl)) {
            throw new ValidationException(field, "must not contain control characters");
        }
        return stripped;
    }
}
