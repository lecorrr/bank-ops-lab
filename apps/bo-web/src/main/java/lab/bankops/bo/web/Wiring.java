package lab.bankops.bo.web;

import jakarta.servlet.ServletContext;
import jakarta.servlet.ServletContextEvent;
import jakarta.servlet.ServletContextListener;
import jakarta.servlet.annotation.WebListener;
import javax.naming.InitialContext;
import javax.naming.NamingException;
import javax.sql.DataSource;
import lab.bankops.bo.Version;
import lab.bankops.bo.domain.Pain001Parser;
import lab.bankops.bo.jdbc.DatabaseHealth;
import lab.bankops.bo.jdbc.JdbcClients;
import lab.bankops.bo.jdbc.JdbcDocuments;
import lab.bankops.bo.jdbc.JdbcStatements;
import lab.bankops.bo.jdbc.JdbcSubmissions;
import lab.bankops.bo.store.Clients;
import lab.bankops.bo.store.Documents;
import lab.bankops.bo.store.Statements;
import lab.bankops.bo.store.Submissions;

/** The only place where bo-web's parts are built and connected to the server's datasource. */
@WebListener
public final class Wiring implements ServletContextListener {

    static final String DATASOURCE = "java:comp/env/jdbc/bo";
    private static final System.Logger LOG = System.getLogger(Wiring.class.getName());

    @Override
    public void contextInitialized(ServletContextEvent event) {
        DataSource dataSource = lookupDataSource();
        ServletContext context = event.getServletContext();
        context.setAttribute(Clients.class.getName(), new JdbcClients(dataSource));
        context.setAttribute(Submissions.class.getName(), new JdbcSubmissions(dataSource));
        context.setAttribute(Documents.class.getName(), new JdbcDocuments(dataSource));
        context.setAttribute(Statements.class.getName(), new JdbcStatements(dataSource));
        context.setAttribute(DatabaseHealth.class.getName(), new DatabaseHealth(dataSource));
        context.setAttribute(Pain001Parser.class.getName(), new Pain001Parser());
        LOG.log(System.Logger.Level.INFO, "bo-web {0} started", Version.current());
    }

    /** Fetches a part built here; a missing one means the listener did not run, which is a deployment error. */
    static <T> T require(ServletContext context, Class<T> type) {
        Object part = context.getAttribute(type.getName());
        if (part == null) {
            throw new IllegalStateException(type.getSimpleName() + " is not wired; did " + Wiring.class.getName() + " run?");
        }
        return type.cast(part);
    }

    private static DataSource lookupDataSource() {
        try {
            return (DataSource) new InitialContext().lookup(DATASOURCE);
        } catch (NamingException e) {
            throw new IllegalStateException(DATASOURCE + " is not bound; check the server's datasource for bo-web", e);
        }
    }
}
