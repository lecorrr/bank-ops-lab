package lab.bankops.bo.web;

import static java.nio.charset.StandardCharsets.UTF_8;

import jakarta.servlet.annotation.WebServlet;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import lab.bankops.bo.store.Client;
import lab.bankops.bo.store.StatementView;
import lab.bankops.bo.store.Statements;
import lab.bankops.bo.store.StoreException;

/**
 * {@code GET /api/v1/accounts} lists the client's accounts, {@code /api/v1/accounts/{iban}/statements}
 * the newest statements of one, and {@code .../statements/{yyyy-mm-dd}} is the statement of that day as
 * camt.053.001.08. An account of another client answers 404, the same as one that does not exist.
 */
@WebServlet(urlPatterns = "/api/v1/accounts/*")
public final class AccountsApiServlet extends HttpServlet {

    private static final long serialVersionUID = 1L;
    private static final System.Logger LOG = System.getLogger(AccountsApiServlet.class.getName());
    private static final Pattern STATEMENTS = Pattern.compile("/(UA\\d{27})/statements(?:/(\\d{4}-\\d{2}-\\d{2}))?");

    private transient Statements statements;

    public AccountsApiServlet() {}

    AccountsApiServlet(Statements statements) {
        this.statements = statements;
    }

    @Override
    public void init() {
        if (statements == null) {
            statements = Wiring.require(getServletContext(), Statements.class);
        }
    }

    @Override
    protected void doGet(HttpServletRequest request, HttpServletResponse response) throws IOException {
        Client client = ApiAuthFilter.client(request);
        String path = request.getPathInfo();
        try {
            if (path == null || "/".equals(path)) {
                ApiResponses.json(response, 200, ApiResponses.accounts(statements.accounts(client.id())));
                return;
            }
            Matcher asked = STATEMENTS.matcher(path);
            if (!asked.matches()) {
                ApiResponses.error(response, 404, "not_found", "no such account");
            } else if (asked.group(2) == null) {
                list(response, client, asked.group(1), request.getParameter("limit"));
            } else {
                download(response, client, asked.group(1), asked.group(2));
            }
        } catch (StoreException e) {
            LOG.log(System.Logger.Level.ERROR, "request failed: database unavailable", e);
            ApiResponses.unavailable(response, "the bank cannot look up accounts right now; retry later");
        }
    }

    private void list(HttpServletResponse response, Client client, String iban, String limitText) throws IOException {
        Optional<Integer> limit = DocumentsApiServlet.limit(limitText);
        if (limit.isEmpty()) {
            ApiResponses.invalidLimit(response);
            return;
        }
        Optional<List<StatementView>> found = statements.recent(client.id(), iban, limit.get());
        if (found.isEmpty()) {
            ApiResponses.error(response, 404, "not_found", "no such account");
            return;
        }
        ApiResponses.json(response, 200, ApiResponses.statements(iban, found.get()));
    }

    private void download(HttpServletResponse response, Client client, String iban, String dayText) throws IOException {
        Optional<LocalDate> day = day(dayText);
        Optional<String> document = day.isEmpty() ? Optional.empty() : statements.document(client.id(), iban, day.get());
        if (document.isEmpty()) {
            // The day may be over and its statement not written yet, or the account another client's.
            ApiResponses.error(response, 404, "not_found", "no statement of that account and day");
            return;
        }
        byte[] body = document.get().getBytes(UTF_8);
        response.setStatus(200);
        response.setContentType("application/xml;charset=UTF-8");
        response.setHeader("Cache-Control", "no-store");
        response.setHeader("Content-Disposition", "attachment; filename=\"" + iban + "-" + dayText + ".xml\"");
        response.setContentLength(body.length);
        response.getOutputStream().write(body);
    }

    private static Optional<LocalDate> day(String text) {
        try {
            return Optional.of(LocalDate.parse(text));
        } catch (DateTimeParseException e) {
            return Optional.empty();
        }
    }
}
