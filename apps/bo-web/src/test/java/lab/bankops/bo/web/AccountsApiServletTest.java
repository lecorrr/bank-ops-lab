package lab.bankops.bo.web;

import static org.assertj.core.api.Assertions.assertThat;

import java.sql.SQLException;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import lab.bankops.bo.store.Account;
import lab.bankops.bo.store.StatementView;
import lab.bankops.bo.store.Statements;
import lab.bankops.bo.store.StoreException;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class AccountsApiServletTest {

    private static final String FOREIGN = "UA543999990000000002600200001";
    private static final LocalDate DAY = LocalDate.of(2026, 12, 24);
    private static final String DOCUMENT = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<Document>Оплата</Document>\n";

    private boolean down;
    private int askedLimit;

    private final Statements statements = new Statements() {
        @Override
        public List<Account> accounts(long clientId) {
            requireDatabase();
            return clientId == Fixtures.CLIENT.id() ? List.of(new Account(Fixtures.PAYER, "UAH", "ACTIVE")) : List.of();
        }

        @Override
        public Optional<List<StatementView>> recent(long clientId, String iban, int limit) {
            requireDatabase();
            askedLimit = limit;
            return owns(clientId, iban)
                    ? Optional.of(List.of(new StatementView(DAY, 100_050, 0, 2, OffsetDateTime.parse("2026-12-25T00:05:01+02:00"))))
                    : Optional.empty();
        }

        @Override
        public Optional<String> document(long clientId, String iban, LocalDate day) {
            requireDatabase();
            return owns(clientId, iban) && day.equals(DAY) ? Optional.of(DOCUMENT) : Optional.empty();
        }

        private boolean owns(long clientId, String iban) {
            return clientId == Fixtures.CLIENT.id() && iban.equals(Fixtures.PAYER);
        }

        private void requireDatabase() {
            if (down) {
                throw new StoreException("no connection", new SQLException("IJ000453"));
            }
        }
    };

    private FakeHttp.Response get(String pathInfo, String limit) throws Exception {
        FakeHttp.Request request = new FakeHttp.Request();
        request.servletPath = "/api/v1/accounts";
        request.pathInfo = pathInfo;
        if (limit != null) {
            request.parameters.put("limit", limit);
        }
        request.attributes.put(ApiAuthFilter.CLIENT_ATTRIBUTE, Fixtures.CLIENT);
        FakeHttp.Response response = new FakeHttp.Response();
        new AccountsApiServlet(statements).service(request.build(), response.build());
        return response;
    }

    @Test
    void listsTheAccountsOfTheClient() throws Exception {
        FakeHttp.Response response = get(null, null);

        assertThat(response.status).isEqualTo(200);
        assertThat(response.text())
                .isEqualTo("{\"accounts\":[{\"iban\":\"" + Fixtures.PAYER + "\",\"currency\":\"UAH\",\"status\":\"ACTIVE\"}]}");
    }

    @Test
    void listsTheNewestStatementsOfAnAccount() throws Exception {
        FakeHttp.Response response = get("/" + Fixtures.PAYER + "/statements", "5");

        assertThat(response.status).isEqualTo(200);
        assertThat(response.text()).isEqualTo("{\"iban\":\"" + Fixtures.PAYER + "\",\"statements\":[{\"day\":\"2026-12-24\","
                + "\"opening_balance\":\"1000.50\",\"closing_balance\":\"0.00\",\"entries\":2,"
                + "\"created_at\":\"2026-12-25T00:05:01+02:00\"}]}");
        assertThat(askedLimit).isEqualTo(5);
    }

    @Test
    void sendsAStatementAsAFile() throws Exception {
        FakeHttp.Response response = get("/" + Fixtures.PAYER + "/statements/2026-12-24", null);

        assertThat(response.status).isEqualTo(200);
        assertThat(response.contentType).isEqualTo("application/xml;charset=UTF-8");
        assertThat(response.headers)
                .containsEntry("Content-Disposition", "attachment; filename=\"" + Fixtures.PAYER + "-2026-12-24.xml\"")
                .containsEntry("Cache-Control", "no-store");
        assertThat(response.text()).isEqualTo(DOCUMENT);
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "/" + FOREIGN + "/statements",
        "/" + FOREIGN + "/statements/2026-12-24",
        "/" + Fixtures.PAYER + "/statements/2026-12-23",
        "/" + Fixtures.PAYER + "/statements/2026-02-30",
        "/" + Fixtures.PAYER + "/statements/latest",
        "/" + Fixtures.PAYER,
        "/../documents"
    })
    void answers404ForWhatIsNotThereAndForWhatIsAnotherClients(String path) throws Exception {
        FakeHttp.Response response = get(path, null);

        assertThat(response.status).isEqualTo(404);
        assertThat(response.text()).contains("\"error\":\"not_found\"").doesNotContain(FOREIGN);
    }

    @Test
    void refusesALimitThatIsNone() throws Exception {
        assertThat(get("/" + Fixtures.PAYER + "/statements", "0").status).isEqualTo(400);
    }

    @ParameterizedTest
    @ValueSource(strings = {"/", "/" + Fixtures.PAYER + "/statements", "/" + Fixtures.PAYER + "/statements/2026-12-24"})
    void answers503AndWhenToAskAgainWithoutADatabase(String path) throws Exception {
        down = true;

        FakeHttp.Response response = get(path, null);

        assertThat(response.status).isEqualTo(503);
        assertThat(response.headers).containsEntry("Retry-After", "30");
        assertThat(response.text()).contains("\"error\":\"unavailable\"").doesNotContain("IJ000453");
    }
}
