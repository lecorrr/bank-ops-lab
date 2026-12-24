package lab.bankops.bo.web;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.assertj.core.api.Assertions.assertThat;

import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Iban;
import lab.bankops.bo.domain.PaymentBatch;
import lab.bankops.bo.domain.Pain001Parser;
import lab.bankops.bo.store.AccountNotAllowedException;
import lab.bankops.bo.store.DocumentView;
import lab.bankops.bo.store.Documents;
import lab.bankops.bo.store.DuplicateMessageException;
import lab.bankops.bo.store.HistoryEntry;
import lab.bankops.bo.store.StoreException;
import lab.bankops.bo.store.SubmissionResult;
import lab.bankops.bo.store.SubmittedDocument;
import lab.bankops.bo.store.Submissions;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class DocumentsApiServletTest {

    private final List<PaymentBatch> stored = new ArrayList<>();
    private RuntimeException submitFailure;
    private boolean replay;

    private final Submissions submissions = (clientId, batch, sha256) -> {
        if (submitFailure != null) {
            throw submitFailure;
        }
        stored.add(batch);
        return new SubmissionResult(11, replay, List.of(new SubmittedDocument(21, "E2E-1", DocumentStatus.SUBMITTED)));
    };

    private final Documents documents = new Documents() {
        @Override
        public Optional<DocumentView> findForClient(long clientId, long documentId) {
            return clientId == Fixtures.CLIENT.id() && documentId == 21
                    ? Optional.of(Fixtures.document(21, DocumentStatus.POSTED))
                    : Optional.empty();
        }

        @Override
        public List<DocumentView> recentForClient(long clientId, int limit) {
            return List.of(Fixtures.document(21, DocumentStatus.POSTED), Fixtures.document(20, DocumentStatus.MANUAL))
                    .subList(0, Math.min(limit, 2));
        }

        @Override
        public Optional<DocumentView> find(long documentId) {
            throw new AssertionError("the client API must not look documents up without the client");
        }

        @Override
        public List<DocumentView> awaitingReview(int limit) {
            throw new AssertionError("not part of the client API");
        }

        @Override
        public List<HistoryEntry> history(long documentId) {
            throw new AssertionError("not part of the client API");
        }
    };

    private final DocumentsApiServlet servlet = servlet(submissions);

    private DocumentsApiServlet servlet(Submissions submissions) {
        return new DocumentsApiServlet(submissions, documents, new Pain001Parser(), 2, 50);
    }

    private FakeHttp.Response post(String contentType, byte[] body) throws Exception {
        return post(servlet, contentType, body);
    }

    private static FakeHttp.Response post(DocumentsApiServlet servlet, String contentType, byte[] body) throws Exception {
        FakeHttp.Request request = new FakeHttp.Request();
        request.method = "POST";
        request.contentType = contentType;
        request.body = body;
        request.attributes.put(ApiAuthFilter.CLIENT_ATTRIBUTE, Fixtures.CLIENT);
        FakeHttp.Response response = new FakeHttp.Response();
        servlet.service(request.build(), response.build());
        return response;
    }

    private FakeHttp.Response get(String pathInfo, String limit) throws Exception {
        FakeHttp.Request request = new FakeHttp.Request();
        request.pathInfo = pathInfo;
        if (limit != null) {
            request.parameters.put("limit", limit);
        }
        request.attributes.put(ApiAuthFilter.CLIENT_ATTRIBUTE, Fixtures.CLIENT);
        FakeHttp.Response response = new FakeHttp.Response();
        servlet.service(request.build(), response.build());
        return response;
    }

    @Test
    void storesAnUploadAndAnswers201WithTheNewDocuments() throws Exception {
        FakeHttp.Response response = post("application/xml; charset=UTF-8", Fixtures.pain001("MSG-1", "1250.50"));

        assertThat(response.status).isEqualTo(201);
        assertThat(response.contentType).isEqualTo("application/json;charset=UTF-8");
        assertThat(response.text()).isEqualTo("{\"submission_id\":11,\"replayed\":false,"
                + "\"documents\":[{\"id\":21,\"end_to_end_id\":\"E2E-1\",\"status\":\"SUBMITTED\"}]}");
        assertThat(stored).extracting(PaymentBatch::msgId).containsExactly("MSG-1");
    }

    @Test
    void answers200ForARetriedUpload() throws Exception {
        replay = true;

        assertThat(post("application/xml", Fixtures.pain001("MSG-1", "1.00")).status).isEqualTo(200);
    }

    @ParameterizedTest
    @ValueSource(strings = {"application/json", "multipart/form-data; boundary=x"})
    void refusesAnythingButXml(String contentType) throws Exception {
        FakeHttp.Response response = post(contentType, Fixtures.pain001("MSG-1", "1.00"));

        assertThat(response.status).isEqualTo(415);
        assertThat(stored).isEmpty();
    }

    @Test
    void refusesABodyOverTheLimitEvenWhenItsDeclaredLengthIsSmall() throws Exception {
        FakeHttp.Request request = new FakeHttp.Request();
        request.method = "POST";
        request.contentType = "application/xml";
        request.body = new byte[DocumentsApiServlet.MAX_BODY_BYTES + 1];
        request.declaredLength = 10L;
        request.attributes.put(ApiAuthFilter.CLIENT_ATTRIBUTE, Fixtures.CLIENT);
        FakeHttp.Response response = new FakeHttp.Response();

        servlet.service(request.build(), response.build());

        assertThat(response.status).isEqualTo(413);
        assertThat(stored).isEmpty();
    }

    @Test
    void namesTheInvalidFieldOfARefusedDocument() throws Exception {
        FakeHttp.Response response = post("application/xml", Fixtures.pain001("MSG-1", "1.001"));

        assertThat(response.status).isEqualTo(422);
        assertThat(response.text()).contains("\"field\":\"PmtInf[1]/CdtTrfTxInf[1]/Amt/InstdAmt\"");
    }

    @Test
    void answers403WithoutNamingTheAccountWhenThePayerIsNotTheClients() throws Exception {
        submitFailure = new AccountNotAllowedException(new Iban(Fixtures.PAYER));

        FakeHttp.Response response = post("application/xml", Fixtures.pain001("MSG-1", "1.00"));

        assertThat(response.status).isEqualTo(403);
        assertThat(response.text()).doesNotContain(Fixtures.PAYER).doesNotContain("0001");
    }

    @Test
    void answers409ForAReusedMessageId() throws Exception {
        submitFailure = new DuplicateMessageException("MSG-1");

        assertThat(post("application/xml", Fixtures.pain001("MSG-1", "1.00")).status).isEqualTo(409);
    }

    @Test
    void answers503WhenTheDatabaseIsDown() throws Exception {
        submitFailure = new StoreException("down", new SQLException("ORA-12541"));

        FakeHttp.Response response = post("application/xml", Fixtures.pain001("MSG-1", "1.00"));
        assertThat(response.status).isEqualTo(503);
        assertThat(response.headers).containsEntry("Retry-After", "30");
    }

    @Test
    void uploadsThatWaitLeaveConnectionsForEverythingElse() throws Exception {
        CountDownLatch waiting = new CountDownLatch(2);
        CountDownLatch unlocked = new CountDownLatch(1);
        DocumentsApiServlet busy = servlet((clientId, batch, sha256) -> {
            waiting.countDown();
            await(unlocked);
            return new SubmissionResult(11, false, List.of());
        });
        try (ExecutorService clients = Executors.newFixedThreadPool(2)) {
            List<Future<FakeHttp.Response>> uploads = new ArrayList<>();
            for (String msgId : List.of("MSG-1", "MSG-2")) {
                uploads.add(clients.submit(() -> post(busy, "application/xml", Fixtures.pain001(msgId, "1.00"))));
            }
            await(waiting);

            // Two of them are the limit here. The third one does not wait for a connection.
            FakeHttp.Response turnedAway = post(busy, "application/xml", Fixtures.pain001("MSG-3", "1.00"));
            unlocked.countDown();

            assertThat(turnedAway.status).isEqualTo(503);
            for (Future<FakeHttp.Response> upload : uploads) {
                assertThat(upload.get(10, TimeUnit.SECONDS).status).isEqualTo(201);
            }
        }
        // Each one has given its turn back.
        assertThat(post(busy, "application/xml", Fixtures.pain001("MSG-3", "1.00")).status).isEqualTo(201);
    }

    private static void await(CountDownLatch latch) {
        try {
            assertThat(latch.await(10, TimeUnit.SECONDS)).isTrue();
        } catch (InterruptedException e) {
            throw new AssertionError(e);
        }
    }

    @Test
    void anUploadThatFailsGivesItsTurnBack() throws Exception {
        submitFailure = new StoreException("down", new SQLException("ORA-12541"));
        for (int i = 0; i < 3; i++) {
            post("application/xml", Fixtures.pain001("MSG-1", "1.00"));
        }
        submitFailure = null;

        assertThat(post("application/xml", Fixtures.pain001("MSG-1", "1.00")).status).isEqualTo(201);
    }

    @Test
    void refusesPostingToADocument() throws Exception {
        FakeHttp.Request request = new FakeHttp.Request();
        request.method = "POST";
        request.pathInfo = "/21";
        request.contentType = "application/xml";
        request.attributes.put(ApiAuthFilter.CLIENT_ATTRIBUTE, Fixtures.CLIENT);
        FakeHttp.Response response = new FakeHttp.Response();

        servlet.service(request.build(), response.build());

        assertThat(response.status).isEqualTo(405);
    }

    @Test
    void showsOneOfTheClientsDocuments() throws Exception {
        FakeHttp.Response response = get("/21", null);

        assertThat(response.status).isEqualTo(200);
        assertThat(response.text())
                .contains("\"id\":21", "\"status\":\"POSTED\"", "\"amount\":\"1250.50\"", "\"status_reason\":null")
                .contains("\"priority\":\"HIGH\"")
                .contains("\"payee_name\":\"ТОВ «Постачальник»\"");
    }

    @ParameterizedTest
    @ValueSource(strings = {"/22", "/0", "/abc", "/21/history", "/-1"})
    void answers404ForAnythingThatIsNotTheClientsDocument(String path) throws Exception {
        FakeHttp.Response response = get(path, null);

        assertThat(response.status).isEqualTo(404);
        assertThat(new String(response.body.toByteArray(), UTF_8)).contains("\"error\":\"not_found\"");
    }

    @Test
    void listsTheNewestDocumentsUpToTheLimit() throws Exception {
        assertThat(get(null, null).text()).contains("\"id\":21", "\"id\":20");
        assertThat(get("/", "1").text()).contains("\"id\":21").doesNotContain("\"id\":20");
    }

    @ParameterizedTest
    @ValueSource(strings = {"0", "101", "ten", "-5", "1000000"})
    void refusesALimitOutsideOneToAHundred(String limit) throws Exception {
        assertThat(get(null, limit).status).isEqualTo(400);
    }
}
