package lab.bankops.bo.web;

import jakarta.servlet.annotation.WebServlet;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import lab.bankops.bo.Version;
import lab.bankops.bo.jdbc.DatabaseHealth;

/**
 * Liveness answers while the JVM serves requests; readiness also needs the database. Consul's
 * check and Traefik's health check call readiness, so a node that loses the database, or a
 * WildFly that is suspended for a release (it answers 503 itself), stops getting traffic.
 */
@WebServlet(urlPatterns = {"/health/live", "/health/ready"})
public final class HealthServlet extends HttpServlet {

    private static final long serialVersionUID = 1L;

    private transient DatabaseHealth database;

    public HealthServlet() {}

    HealthServlet(DatabaseHealth database) {
        this.database = database;
    }

    @Override
    public void init() {
        if (database == null) {
            database = Wiring.require(getServletContext(), DatabaseHealth.class);
        }
    }

    @Override
    protected void doGet(HttpServletRequest request, HttpServletResponse response) throws IOException {
        Json body = new Json().put("service", "bo-web").put("version", Version.current());
        if ("/health/live".equals(request.getServletPath())) {
            ApiResponses.json(response, 200, body.put("status", "UP"));
            return;
        }
        boolean databaseUp = database.isUp();
        body.put("status", databaseUp ? "UP" : "DOWN")
                .put("checks", new Json().put("database", databaseUp ? "UP" : "DOWN"));
        ApiResponses.json(response, databaseUp ? 200 : 503, body);
    }
}
