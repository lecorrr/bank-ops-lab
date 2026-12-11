package lab.bankops.bo.backoffice;

import jakarta.servlet.ServletContext;
import jakarta.servlet.ServletContextEvent;
import jakarta.servlet.ServletContextListener;
import jakarta.servlet.annotation.WebListener;
import javax.naming.InitialContext;
import javax.naming.NamingException;
import javax.sql.DataSource;
import lab.bankops.bo.Version;
import lab.bankops.bo.jdbc.DatabaseHealth;
import lab.bankops.bo.jdbc.JdbcDocuments;
import lab.bankops.bo.jdbc.JdbcReview;
import lab.bankops.bo.store.Documents;

/** The only place where the back office's parts are built and connected to Tomcat's datasource. */
@WebListener
public final class Wiring implements ServletContextListener {

    static final String DATASOURCE = "java:comp/env/jdbc/bo";
    private static final System.Logger LOG = System.getLogger(Wiring.class.getName());

    @Override
    public void contextInitialized(ServletContextEvent event) {
        DataSource dataSource = lookupDataSource();
        ServletContext context = event.getServletContext();
        context.setAttribute(Documents.class.getName(), new JdbcDocuments(dataSource));
        context.setAttribute(Decisions.class.getName(), new Decisions(new JdbcReview(dataSource)));
        context.setAttribute(DatabaseHealth.class.getName(), new DatabaseHealth(dataSource));
        LOG.log(System.Logger.Level.INFO, "bo-backoffice {0} started", Version.current());
    }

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
            throw new IllegalStateException(DATASOURCE + " is not bound; check conf/Catalina/localhost/backoffice.xml", e);
        }
    }
}
