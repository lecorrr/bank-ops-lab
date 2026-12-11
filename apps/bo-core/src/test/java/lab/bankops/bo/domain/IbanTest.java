package lab.bankops.bo.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;

class IbanTest {

    static final String VALID = "UA593999990000000002600100001";

    @Test
    void acceptsAUkrainianIbanWithMatchingCheckDigits() {
        assertThat(new Iban(VALID).value()).isEqualTo(VALID);
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {
        "UA59399999000000000260010000",   // 28 characters
        "UA5939999900000000026001000011", // 30 characters
        "PL593999990000000002600100001",  // another country
        "ua593999990000000002600100001",  // lower case
        "UA59 3999990000000002600100001", // space inside
        "UA59399999000000000260010000A"   // letter in the account number
    })
    void refusesAnythingThatIsNotUaAndTwentySevenDigits(String value) {
        assertThatThrownBy(() -> new Iban(value))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("must be UA followed by 27 digits");
    }

    @Test
    void refusesWrongCheckDigits() {
        assertThatThrownBy(() -> new Iban("UA583999990000000002600100001"))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("check digits do not match");
    }

    @Test
    void refusesASingleMistypedDigit() {
        assertThatThrownBy(() -> new Iban("UA593999990000000002600100007"))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("check digits");
    }

    @Test
    void masksAllButTheLastFourDigits() {
        assertThat(new Iban(VALID).masked()).isEqualTo("UA**0001");
    }
}
