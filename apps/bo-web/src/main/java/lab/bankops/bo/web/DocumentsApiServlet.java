package lab.bankops.bo.web;

import jakarta.servlet.annotation.WebServlet;
import jakarta.servlet.http.HttpServlet;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Locale;
import java.util.Optional;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;
import lab.bankops.bo.domain.PaymentBatch;
import lab.bankops.bo.domain.Pain001Parser;
import lab.bankops.bo.domain.ValidationException;
import lab.bankops.bo.store.AccountNotAllowedException;
import lab.bankops.bo.store.Client;
import lab.bankops.bo.store.DocumentView;
import lab.bankops.bo.store.Documents;
import lab.bankops.bo.store.DuplicateMessageException;
import lab.bankops.bo.store.StoreException;
import lab.bankops.bo.store.SubmissionResult;
import lab.bankops.bo.store.Submissions;

/**
 * {@code POST /api/v1/documents} takes a pain.001.001.09 upload; {@code GET /api/v1/documents}
 * lists the client's newest documents and {@code GET /api/v1/documents/{id}} shows one. A
 * document of another client answers 404, the same as one that does not exist.
 */
@WebServlet(urlPatterns = "/api/v1/documents/*")
public final class DocumentsApiServlet extends HttpServlet {

    static final int MAX_BODY_BYTES = 256 * 1024;
    static final int DEFAULT_LIMIT = 20;
    static final int MAX_LIMIT = 100;
    /**
     * Uploads that may be at the database at the same time, on each node. Its pool has 20 connections
     * (roles/wildfly): when uploads wait for a lock, the rest of them still serve everybody who asks for
     * a payment, and the readiness check.
     */
    static final int MAX_UPLOADS = 12;
    /** A burst passes in this time. After it an upload is turned away, and the client sends it again. */
    static final long UPLOAD_TURN_MILLIS = 2_000;

    private static final long serialVersionUID = 1L;
    private static final System.Logger LOG = System.getLogger(DocumentsApiServlet.class.getName());
    private static final Pattern ID = Pattern.compile("/([1-9]\\d{0,17})");

    private final transient Semaphore uploads;
    private final long uploadTurnMillis;
    private transient Submissions submissions;
    private transient Documents documents;
    private transient Pain001Parser parser;

    public DocumentsApiServlet() {
        this(null, null, null, MAX_UPLOADS, UPLOAD_TURN_MILLIS);
    }

    DocumentsApiServlet(Submissions submissions, Documents documents, Pain001Parser parser, int maxUploads,
            long uploadTurnMillis) {
        this.submissions = submissions;
        this.documents = documents;
        this.parser = parser;
        this.uploads = new Semaphore(maxUploads, true);
        this.uploadTurnMillis = uploadTurnMillis;
    }

    @Override
    public void init() {
        if (submissions == null) {
            submissions = Wiring.require(getServletContext(), Submissions.class);
            documents = Wiring.require(getServletContext(), Documents.class);
            parser = Wiring.require(getServletContext(), Pain001Parser.class);
        }
    }

    @Override
    protected void doPost(HttpServletRequest request, HttpServletResponse response) throws IOException {
        if (!isCollection(request)) {
            ApiResponses.error(response, 405, "method_not_allowed", "upload documents to /api/v1/documents");
            return;
        }
        if (!isXml(request.getContentType())) {
            ApiResponses.error(response, 415, "unsupported_media_type",
                    "send a pain.001.001.09 document as application/xml");
            return;
        }
        byte[] body;
        try {
            body = RequestBodies.read(request, MAX_BODY_BYTES);
        } catch (RequestBodies.TooLargeException e) {
            ApiResponses.error(response, 413, "too_large", e.getMessage());
            return;
        }
        Client client = ApiAuthFilter.client(request);
        try {
            PaymentBatch batch = parser.parse(body);
            SubmissionResult result = submitInTurn(client, batch, body);
            LOG.log(System.Logger.Level.INFO, "upload stored: client={0} msg_id={1} documents={2} replayed={3}",
                    client.code(), batch.msgId(), result.documents().size(), result.replayed());
            ApiResponses.json(response, result.replayed() ? 200 : 201, ApiResponses.submission(result));
        } catch (ValidationException e) {
            ApiResponses.json(response, 422, new Json()
                    .put("error", "invalid_document")
                    .put("field", e.field())
                    .put("message", e.problem()));
        } catch (AccountNotAllowedException e) {
            LOG.log(System.Logger.Level.WARNING, "upload refused: client={0} {1}", client.code(), e.getMessage());
            ApiResponses.error(response, 403, "account_not_allowed", "a payer account is not available to this client");
        } catch (DuplicateMessageException e) {
            ApiResponses.error(response, 409, "duplicate_message", e.getMessage());
        } catch (StoreException e) {
            unavailable(response, e);
        }
    }

    @Override
    protected void doGet(HttpServletRequest request, HttpServletResponse response) throws IOException {
        Client client = ApiAuthFilter.client(request);
        try {
            if (isCollection(request)) {
                Optional<Integer> limit = limit(request.getParameter("limit"));
                if (limit.isEmpty()) {
                    ApiResponses.error(response, 400, "invalid_limit", "limit must be a whole number from 1 to " + MAX_LIMIT);
                    return;
                }
                ApiResponses.json(response, 200, ApiResponses.documents(documents.recentForClient(client.id(), limit.get())));
                return;
            }
            var id = ID.matcher(request.getPathInfo());
            if (!id.matches()) {
                ApiResponses.error(response, 404, "not_found", "no such document");
                return;
            }
            Optional<DocumentView> document = documents.findForClient(client.id(), Long.parseLong(id.group(1)));
            if (document.isEmpty()) {
                ApiResponses.error(response, 404, "not_found", "no such document");
                return;
            }
            ApiResponses.json(response, 200, ApiResponses.document(document.get()));
        } catch (StoreException e) {
            unavailable(response, e);
        }
    }

    private SubmissionResult submitInTurn(Client client, PaymentBatch batch, byte[] body) {
        try {
            if (!uploads.tryAcquire(uploadTurnMillis, TimeUnit.MILLISECONDS)) {
                throw new StoreException("too many uploads wait for the database already", null);
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new StoreException("interrupted before the upload had its turn", e);
        }
        try {
            return submissions.submit(client.id(), batch, Hashes.sha256(body));
        } finally {
            uploads.release();
        }
    }

    private static boolean isCollection(HttpServletRequest request) {
        String path = request.getPathInfo();
        return path == null || "/".equals(path);
    }

    private static boolean isXml(String contentType) {
        if (contentType == null) {
            return false;
        }
        String type = contentType.split(";", 2)[0].strip().toLowerCase(Locale.ROOT);
        return "application/xml".equals(type) || "text/xml".equals(type);
    }

    static Optional<Integer> limit(String text) {
        if (text == null) {
            return Optional.of(DEFAULT_LIMIT);
        }
        if (!text.matches("\\d{1,3}")) {
            return Optional.empty();
        }
        int limit = Integer.parseInt(text);
        return limit >= 1 && limit <= MAX_LIMIT ? Optional.of(limit) : Optional.empty();
    }

    private static void unavailable(HttpServletResponse response, StoreException e) throws IOException {
        LOG.log(System.Logger.Level.ERROR, "request failed: database unavailable", e);
        ApiResponses.error(response, 503, "unavailable", "the bank cannot process documents right now; retry later");
    }
}
