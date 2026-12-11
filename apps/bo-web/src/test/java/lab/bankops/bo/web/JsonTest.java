package lab.bankops.bo.web;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import org.junit.jupiter.api.Test;

class JsonTest {

    @Test
    void escapesQuotesBackslashesAndControlCharacters() {
        assertThat(Json.quote("a\"b\\c\nd\te\u0001")).isEqualTo("\"a\\\"b\\\\c\\nd\\te\\u0001\"");
    }

    @Test
    void keepsUkrainianTextAsIs() {
        assertThat(Json.quote("ТОВ «Зерно»")).isEqualTo("\"ТОВ «Зерно»\"");
    }

    @Test
    void buildsNestedObjectsArraysAndNulls() {
        String json = new Json()
                .put("id", 7)
                .put("ok", true)
                .put("reason", (String) null)
                .put("inner", new Json().put("x", "y"))
                .putArray("items", List.of(new Json().put("n", 1), new Json().put("n", 2)))
                .toString();

        assertThat(json).isEqualTo("{\"id\":7,\"ok\":true,\"reason\":null,\"inner\":{\"x\":\"y\"},"
                + "\"items\":[{\"n\":1},{\"n\":2}]}");
    }
}
