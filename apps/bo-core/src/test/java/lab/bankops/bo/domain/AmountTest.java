package lab.bankops.bo.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;

class AmountTest {

    @ParameterizedTest
    @CsvSource({
        "1, 100",
        "0.01, 1",
        "1250.5, 125050",
        "1250.50, 125050",
        "0012.30, 1230",
        "9999999999999.99, 999999999999999"
    })
    void parsesPlainDecimalsIntoKopiykas(String text, long minorUnits) {
        assertThat(Amount.parse(text).minorUnits()).isEqualTo(minorUnits);
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {"-1.00", "+1.00", "1.001", "1e3", "1,50", " 1.00", "1.", ".50", "12345678901234"})
    void refusesAnythingButAPlainDecimalWithTwoFractionDigitsAtMost(String text) {
        assertThatThrownBy(() -> Amount.parse(text))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("at most two fraction digits");
    }

    @ParameterizedTest
    @ValueSource(strings = {"0", "0.00"})
    void refusesZero(String text) {
        assertThatThrownBy(() -> Amount.parse(text))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("between 0.01 and");
    }

    @Test
    void refusesMoreThanTheSchemaStores() {
        assertThatThrownBy(() -> new Amount(Amount.MAX_MINOR_UNITS + 1))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("between 0.01 and");
    }

    @Test
    void printsTwoFractionDigits() {
        assertThat(new Amount(125050).toDecimalString()).isEqualTo("1250.50");
        assertThat(new Amount(1).toDecimalString()).isEqualTo("0.01");
        assertThat(Amount.decimal(0)).isEqualTo("0.00");
        assertThat(Amount.decimal(-50)).isEqualTo("-0.50");
    }
}
