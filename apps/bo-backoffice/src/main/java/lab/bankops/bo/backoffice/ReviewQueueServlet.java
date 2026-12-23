package lab.bankops.bo.backoffice;

import jakarta.servlet.annotation.WebServlet;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import lab.bankops.bo.store.Documents;
import lab.bankops.bo.store.StoreException;

/** The context root: documents the B2 rules sent to manual review, urgent payments first. */
@WebServlet(urlPatterns = "")
public final class ReviewQueueServlet extends HttpServlet {

    static final int QUEUE_LIMIT = 100;
    private static final long serialVersionUID = 1L;
    private static final System.Logger LOG = System.getLogger(ReviewQueueServlet.class.getName());

    private transient Documents documents;

    @Override
    public void init() {
        documents = Wiring.require(getServletContext(), Documents.class);
    }

    @Override
    protected void doGet(HttpServletRequest request, HttpServletResponse response) throws IOException {
        try {
            String body = Pages.queue(request.getContextPath(), documents.awaitingReview(QUEUE_LIMIT));
            PageResponses.page(request, response, 200, "Documents waiting for review", body);
        } catch (StoreException e) {
            LOG.log(System.Logger.Level.ERROR, "review queue failed: database unavailable", e);
            PageResponses.error(request, response, 503, "The database is not available. Try again in a minute.");
        }
    }
}
