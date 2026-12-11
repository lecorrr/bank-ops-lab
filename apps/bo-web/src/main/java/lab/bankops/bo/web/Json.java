package lab.bankops.bo.web;

import java.util.ArrayList;
import java.util.List;

/**
 * A small JSON object builder for the API's flat responses. Values are escaped per RFC 8259;
 * nested objects and arrays are passed in already built.
 */
final class Json {

    private final List<String> members = new ArrayList<>();

    Json put(String name, String value) {
        members.add(quote(name) + ":" + (value == null ? "null" : quote(value)));
        return this;
    }

    Json put(String name, long value) {
        members.add(quote(name) + ":" + value);
        return this;
    }

    Json put(String name, boolean value) {
        members.add(quote(name) + ":" + value);
        return this;
    }

    Json put(String name, Json value) {
        members.add(quote(name) + ":" + value);
        return this;
    }

    Json putArray(String name, List<Json> values) {
        List<String> items = values.stream().map(Json::toString).toList();
        members.add(quote(name) + ":[" + String.join(",", items) + "]");
        return this;
    }

    @Override
    public String toString() {
        return "{" + String.join(",", members) + "}";
    }

    static String quote(String text) {
        StringBuilder out = new StringBuilder(text.length() + 2).append('"');
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            switch (c) {
                case '"' -> out.append("\\\"");
                case '\\' -> out.append("\\\\");
                case '\n' -> out.append("\\n");
                case '\r' -> out.append("\\r");
                case '\t' -> out.append("\\t");
                case '\b' -> out.append("\\b");
                case '\f' -> out.append("\\f");
                default -> {
                    if (c < 0x20 || c == ' ' || c == ' ') {
                        out.append(String.format("\\u%04x", (int) c));
                    } else {
                        out.append(c);
                    }
                }
            }
        }
        return out.append('"').toString();
    }
}
