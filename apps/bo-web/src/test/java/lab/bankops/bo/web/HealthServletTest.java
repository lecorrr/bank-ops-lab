package lab.bankops.bo.web;

import static org.assertj.core.api.Assertions.assertThat;

import java.lang.reflect.Proxy;
import java.sql.Connection;
import java.sql.SQLException;
import javax.sql.DataSource;
import lab.bankops.bo.Version;
import lab.bankops.bo.jdbc.DatabaseHealth;
import org.junit.jupiter.api.Test;

class HealthServletTest {

    private static DataSource dataSource(boolean up) {
        Connection connection = (Connection) Proxy.newProxyInstance(HealthServletTest.class.getClassLoader(),
                new Class<?>[] {Connection.class}, (proxy, call, args) -> switch (call.getName()) {
                    case "isValid" -> up;
                    case "close" -> null;
                    default -> throw new UnsupportedOperationException(call.getName());
                });
        return (DataSource) Proxy.newProxyInstance(HealthServletTest.class.getClassLoader(),
                new Class<?>[] {DataSource.class}, (proxy, call, args) -> {
                    if (!"getConnection".equals(call.getName())) {
                        throw new UnsupportedOperationException(call.getName());
                    }
                    if (!up) {
                        throw new SQLException("ORA-12541: listener refused the connection");
                    }
                    return connection;
                });
    }

    private static FakeHttp.Response call(String path, boolean databaseUp) throws Exception {
        FakeHttp.Request request = new FakeHttp.Request();
        request.servletPath = path;
        FakeHttp.Response response = new FakeHttp.Response();
        new HealthServlet(new DatabaseHealth(dataSource(databaseUp))).service(request.build(), response.build());
        return response;
    }

    @Test
    void readinessFollowsTheDatabase() throws Exception {
        assertThat(call("/health/ready", true).status).isEqualTo(200);
        FakeHttp.Response down = call("/health/ready", false);
        assertThat(down.status).isEqualTo(503);
        assertThat(down.text()).contains("\"database\":\"DOWN\"");
    }

    @Test
    void livenessDoesNotDependOnTheDatabase() throws Exception {
        FakeHttp.Response live = call("/health/live", false);

        assertThat(live.status).isEqualTo(200);
        assertThat(live.text())
                .contains("\"service\":\"bo-web\"", "\"version\":\"" + Version.current() + "\"", "\"status\":\"UP\"");
    }
}
