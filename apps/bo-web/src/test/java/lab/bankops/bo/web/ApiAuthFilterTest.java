package lab.bankops.bo.web;

import static org.assertj.core.api.Assertions.assertThat;

import jakarta.servlet.FilterChain;
import java.util.Arrays;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicReference;
import lab.bankops.bo.store.Client;
import lab.bankops.bo.store.Clients;
import lab.bankops.bo.store.StoreException;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class ApiAuthFilterTest {

    private final Clients clients = tokenSha256 -> Arrays.equals(tokenSha256, Hashes.sha256(Fixtures.TOKEN.getBytes()))
            ? Optional.of(Fixtures.CLIENT)
            : Optional.empty();

    @ParameterizedTest
    @ValueSource(strings = {"", "Basic dXNlcjpwYXNz", "Bearer short", "Bearer has spaces in it 123456", "Bearer unknown-token-0123456789"})
    void refusesRequestsWithoutAKnownToken(String authorization) throws Exception {
        FakeHttp.Response response = new FakeHttp.Response();
        AtomicReference<Object> passed = new AtomicReference<>();

        new ApiAuthFilter(clients).doFilter(
                new FakeHttp.Request().header("Authorization", authorization).build(), response.build(),
                (request, ignored) -> passed.set(request));

        assertThat(passed.get()).isNull();
        assertThat(response.status).isEqualTo(401);
        assertThat(response.headers).containsEntry("WWW-Authenticate", "Bearer realm=\"bo-web\"");
        assertThat(response.text()).contains("\"error\":\"unauthorized\"");
    }

    @Test
    void passesTheTokensClientToTheApi() throws Exception {
        FakeHttp.Request request = new FakeHttp.Request().header("Authorization", "bearer " + Fixtures.TOKEN);
        AtomicReference<Client> client = new AtomicReference<>();
        FilterChain chain = (passed, ignored) -> client.set(ApiAuthFilter.client((jakarta.servlet.http.HttpServletRequest) passed));

        new ApiAuthFilter(clients).doFilter(request.build(), new FakeHttp.Response().build(), chain);

        assertThat(client.get()).isEqualTo(Fixtures.CLIENT);
    }

    @Test
    void answers503WhenTheDatabaseCannotCheckTheToken() throws Exception {
        Clients down = tokenSha256 -> {
            throw new StoreException("database down", new java.sql.SQLException("ORA-12541"));
        };
        FakeHttp.Response response = new FakeHttp.Response();

        new ApiAuthFilter(down).doFilter(new FakeHttp.Request().header("Authorization", "Bearer " + Fixtures.TOKEN).build(),
                response.build(), (request, ignored) -> { });

        assertThat(response.status).isEqualTo(503);
        assertThat(response.headers).containsEntry("Retry-After", "30");
    }
}
