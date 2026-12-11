package lab.bankops.bo.backoffice;

import jakarta.servlet.annotation.WebServlet;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Map;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import lab.bankops.bo.store.DocumentView;
import lab.bankops.bo.store.Documents;
import lab.bankops.bo.store.StoreException;

/**
 * {@code GET /documents/{id}} shows a document with its history and, while it is in MANUAL, the
 * approve and reject forms. {@code POST /documents/{id}/approve|reject} records the decision.
 */
@WebServlet(urlPatterns = "/documents/*")
public final class DocumentServlet extends HttpServlet {

    private static final long serialVersionUID = 1L;
    private static final System.Logger LOG = System.getLogger(DocumentServlet.class.getName());
    private static final Pattern VIEW = Pattern.compile("/([1-9]\\d{0,17})");
    private static final Pattern ACTION = Pattern.compile("/([1-9]\\d{0,17})/(approve|reject)");
    private static final Map<String, String> NOTES = Map.of(
            "approved", "Document approved; it is queued for the core banking system.",
            "rejected", "Document rejected; the client sees the reason.",
            "unchanged", "Nothing changed: the document already had that status.");

    private transient Documents documents;
    private transient Decisions decisions;

    @Override
    public void init() {
        documents = Wiring.require(getServletContext(), Documents.class);
        decisions = Wiring.require(getServletContext(), Decisions.class);
    }

    @Override
    protected void doGet(HttpServletRequest request, HttpServletResponse response) throws IOException {
        Matcher view = VIEW.matcher(String.valueOf(request.getPathInfo()));
        if (!view.matches()) {
            PageResponses.error(request, response, 404, "No such page.");
            return;
        }
        long id = Long.parseLong(view.group(1));
        try {
            Optional<DocumentView> document = documents.find(id);
            if (document.isEmpty()) {
                PageResponses.error(request, response, 404, "Document " + id + " does not exist.");
                return;
            }
            String token = CsrfTokens.issue(request.getSession(true));
            String note = NOTES.get(String.valueOf(request.getParameter("done")));
            String body = Pages.document(request.getContextPath(), document.get(), documents.history(id), token, note);
            PageResponses.page(request, response, 200, "Document " + id, body);
        } catch (StoreException e) {
            LOG.log(System.Logger.Level.ERROR, "document page failed: database unavailable", e);
            PageResponses.error(request, response, 503, "The database is not available. Try again in a minute.");
        }
    }

    @Override
    protected void doPost(HttpServletRequest request, HttpServletResponse response) throws IOException {
        Matcher action = ACTION.matcher(String.valueOf(request.getPathInfo()));
        if (!action.matches()) {
            PageResponses.error(request, response, 404, "No such action.");
            return;
        }
        if (!CsrfTokens.isValid(request.getSession(false), request.getParameter(CsrfTokens.FIELD))) {
            PageResponses.error(request, response, 403, "The form expired. Open the document again and repeat.");
            return;
        }
        long id = Long.parseLong(action.group(1));
        String operator = OperatorFilter.operator(request);
        try {
            Decisions.Result result = decisions.decide(id, action.group(2), operator, request.getParameter("reason"));
            if (result.isRedirect()) {
                LOG.log(System.Logger.Level.INFO, "review: document={0} action={1} operator={2} result={3}",
                        id, action.group(2), operator, result.redirectPath());
                response.setStatus(HttpServletResponse.SC_SEE_OTHER);
                response.setHeader("Location", request.getContextPath() + result.redirectPath());
                return;
            }
            PageResponses.error(request, response, result.status(), result.message());
        } catch (StoreException e) {
            LOG.log(System.Logger.Level.ERROR, "review failed: database unavailable", e);
            PageResponses.error(request, response, 503, "The database is not available; nothing was changed.");
        }
    }
}
