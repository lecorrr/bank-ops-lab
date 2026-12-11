package lab.bankops.bo.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;

class TaxIdAndTextsTest {

    @ParameterizedTest
    @ValueSource(strings = {"12345678", "1234567890"})
    void acceptsEdrpouAndRnokpp(String value) {
        assertThat(new TaxId(value).value()).isEqualTo(value);
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {"1234567", "123456789", "12345678901", "1234567A"})
    void refusesOtherTaxIds(String value) {
        assertThatThrownBy(() -> new TaxId(value))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("8-digit EDRPOU or a 10-digit RNOKPP");
    }

    @Test
    void stripsSurroundingWhitespaceAndKeepsUkrainianText() {
        assertThat(Texts.required("  Оплата за зерно ", "Ustrd", 140)).isEqualTo("Оплата за зерно");
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {"   "})
    void refusesMissingText(String text) {
        assertThatThrownBy(() -> Texts.required(text, "Nm", 140))
                .isInstanceOf(ValidationException.class)
                .hasMessage("Nm: is required");
    }

    @Test
    void countsCharactersNotBytes() {
        String ukrainian = "Ї".repeat(140);
        assertThat(Texts.required(ukrainian, "Nm", 140)).hasSize(140);
        assertThatThrownBy(() -> Texts.required(ukrainian + "Ї", "Nm", 140))
                .isInstanceOf(ValidationException.class)
                .hasMessage("Nm: must be at most 140 characters");
    }

    @Test
    void refusesControlCharacters() {
        assertThatThrownBy(() -> Texts.required("line one\nline two", "Ustrd", 140))
                .isInstanceOf(ValidationException.class)
                .hasMessage("Ustrd: must not contain control characters");
    }
}
