package lab.bankops.bo.backoffice;

import jakarta.servlet.annotation.WebServlet;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import lab.bankops.bo.Version;
import lab.bankops.bo.jdbc.DatabaseHealth;

/** The same contract as bo-web's: liveness for the JVM, readiness also for the database. */
@WebServlet(urlPatterns = {"/health/live", "/health/ready"})
public final class HealthServlet extends HttpServlet {

    private static final long serialVersionUID = 1L;

    private transient DatabaseHealth database;

    @Override
    public void init() {
        database = Wiring.require(getServletContext(), DatabaseHealth.class);
    }

    @Override
    protected void doGet(HttpServletRequest request, HttpServletResponse response) throws IOException {
        boolean ready = "/health/live".equals(request.getServletPath()) || database.isUp();
        response.setStatus(ready ? 200 : 503);
        response.setContentType("application/json");
        response.setHeader("Cache-Control", "no-store");
        response.getWriter().write("{\"service\":\"bo-backoffice\",\"version\":\"" + Version.current()
                + "\",\"status\":\"" + (ready ? "UP" : "DOWN") + "\"}");
    }
}
