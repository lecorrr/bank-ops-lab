package lab.bankops.bo.jdbc;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.api.Assertions.tuple;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.CallableStatement;
import java.sql.Clob;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Duration;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import javax.sql.DataSource;
import lab.bankops.bo.domain.Amount;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Iban;
import lab.bankops.bo.domain.PaymentBatch;
import lab.bankops.bo.domain.PaymentOrder;
import lab.bankops.bo.domain.Priority;
import lab.bankops.bo.domain.TaxId;
import lab.bankops.bo.store.Account;
import lab.bankops.bo.store.AccountNotAllowedException;
import lab.bankops.bo.store.DocumentView;
import lab.bankops.bo.store.DuplicateMessageException;
import lab.bankops.bo.store.HistoryEntry;
import lab.bankops.bo.store.ReviewConflictException;
import lab.bankops.bo.store.ReviewOutcome;
import lab.bankops.bo.store.StatementView;
import lab.bankops.bo.store.StoreException;
import lab.bankops.bo.store.SubmissionResult;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.testcontainers.containers.Container;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.wait.strategy.Wait;
import org.testcontainers.images.builder.Transferable;
import org.testcontainers.utility.DockerImageName;

/**
 * Runs the real admin script and migrations against Oracle Database Free, then drives the store
 * and the workflow packages as each application user, so grants are tested along with behaviour.
 */
class OracleStoreIT {

    private static final String IMAGE = System.getProperty("oracle.test.image", "gvenzl/oracle-free:23.26.4-slim-faststart");
    private static final Path DB_DIR = Path.of(System.getProperty("db.dir", "../../db"));
    private static final String PDB = "FREEPDB1";
    private static final String SYSTEM_PASSWORD = "ItSystem1";
    private static final String OWNER_PASSWORD = "ItOwner1";
    private static final String WEB_PASSWORD = "ItWeb1";
    private static final String BACKOFFICE_PASSWORD = "ItBackoffice1";
    private static final String B2_PASSWORD = "ItB2";
    private static final String SUPPORT_PASSWORD = "ItSupport1";
    private static final String MONITOR_PASSWORD = "ItMonitor1";

    private static final String OWN_ACCOUNT = "UA593999990000000002600100001";
    private static final String OTHER_CLIENTS_ACCOUNT = "UA543999990000000002600200001";
    private static final String PAYEE = "UA963888880000000002600900001";

    private static GenericContainer<?> oracle;
    /** ORA-01031 before Oracle 23ai; since then a missing object privilege is ORA-41900. */
    private static final List<Integer> MISSING_PRIVILEGE = List.of(1031, 41900);
    /** ORA-00054 or ORA-30006, which say that somebody else keeps the lock. */
    private static final List<Integer> LOCKED = List.of(54, 30006);
    /** A table the user holds no privilege on is one it cannot see. */
    private static final int NOT_VISIBLE = 942;
    /** A tablespace that the user may not write to. */
    private static final int NO_QUOTA = 1950;

    private static DataSource owner;
    private static DataSource web;
    private static DataSource backoffice;
    private static DataSource b2;
    private static DataSource support;
    /** Holds bo_monitor_role, as Zabbix's monitoring user does in the lab's databases. */
    private static DataSource monitor;
    private static long clientId;

    @BeforeAll
    static void startDatabase() throws Exception {
        oracle = new GenericContainer<>(DockerImageName.parse(IMAGE))
                .withEnv("ORACLE_PASSWORD", SYSTEM_PASSWORD)
                .withExposedPorts(1521)
                .waitingFor(Wait.forLogMessage(".*DATABASE IS READY TO USE!.*\\s", 1)
                        .withStartupTimeout(Duration.ofMinutes(5)));
        oracle.start();

        runAdminScript();
        Flyway.configure()
                .dataSource(jdbcUrl(), "bo_owner", OWNER_PASSWORD)
                .locations("filesystem:" + DB_DIR.resolve("migrations").toAbsolutePath())
                .load()
                .migrate();

        owner = new SchemaDataSource(jdbcUrl(), "bo_owner", OWNER_PASSWORD);
        clientId = seedClient(owner, "40000001", OWN_ACCOUNT, "it-token-1");
        seedClient(owner, "40000002", OTHER_CLIENTS_ACCOUNT, "it-token-2");

        web = new SchemaDataSource(jdbcUrl(), "bo_web", WEB_PASSWORD);
        backoffice = new SchemaDataSource(jdbcUrl(), "bo_backoffice", BACKOFFICE_PASSWORD);
        b2 = new SchemaDataSource(jdbcUrl(), "bo_b2", B2_PASSWORD);
        support = new SchemaDataSource(jdbcUrl(), "bo_support", SUPPORT_PASSWORD);

        DataSource system = new SchemaDataSource(jdbcUrl(), "system", SYSTEM_PASSWORD);
        execute(system, "CREATE USER it_monitor IDENTIFIED BY \"" + MONITOR_PASSWORD + "\"");
        execute(system, "GRANT CREATE SESSION, bo_monitor_role TO it_monitor");
        monitor = new SchemaDataSource(jdbcUrl(), "it_monitor", MONITOR_PASSWORD);
    }

    @AfterAll
    static void stopDatabase() {
        if (oracle != null) {
            oracle.stop();
        }
    }

    @Test
    void aTokenFindsItsClient() throws Exception {
        assertThat(new JdbcClients(web).findByToken(sha256("it-token-1"))).hasValueSatisfying(client -> {
            assertThat(client.id()).isEqualTo(clientId);
            assertThat(client.code()).isEqualTo("40000001");
        });
        assertThat(new JdbcClients(web).findByToken(sha256("unknown"))).isEmpty();
    }

    @Test
    void anUploadStoresDocumentsHistoryAndOutboxEvents() throws Exception {
        SubmissionResult result = submit("MSG-STORE", "E2E-1", "100.00");

        assertThat(result.replayed()).isFalse();
        long documentId = result.documents().get(0).id();
        DocumentView stored = new JdbcDocuments(web).findForClient(clientId, documentId).orElseThrow();
        assertThat(stored.status()).isEqualTo(DocumentStatus.SUBMITTED);
        assertThat(stored.amountMinor()).isEqualTo(10_000);
        assertThat(stored.payeeName()).isEqualTo("ТОВ «Постачальник»");
        assertThat(pendingEvents(documentId)).containsExactly("document.submitted");
        assertThat(new JdbcDocuments(web).findForClient(clientId + 1, documentId)).isEmpty();
    }

    @Test
    void aRetriedUploadReturnsTheFirstResultAndAReusedMsgIdIsRefused() throws Exception {
        SubmissionResult first = submit("MSG-RETRY", "E2E-1", "10.00");
        SubmissionResult retry = submit("MSG-RETRY", "E2E-1", "10.00");

        assertThat(retry.replayed()).isTrue();
        assertThat(retry.documents()).isEqualTo(first.documents());
        assertThatThrownBy(() -> submit("MSG-RETRY", "E2E-1", "11.00")).isInstanceOf(DuplicateMessageException.class);
    }

    @Test
    void anUploadThatWaitsForALockGivesUpAndLeavesNothingBehind() throws Exception {
        long earlier = submit("MSG-BEFORE-LOCK", "E2E-1", "1.00").documents().get(0).id();
        // The upload has a thread of its own. If it never gave up, that would fail this test and not hang the run.
        try (ExecutorService client = Executors.newSingleThreadExecutor();
                Connection report = owner.getConnection();
                Statement statement = report.createStatement()) {
            report.setAutoCommit(false);
            statement.execute("LOCK TABLE documents IN EXCLUSIVE MODE");

            long start = System.nanoTime();
            Future<SubmissionResult> upload = client.submit(() -> submit("MSG-LOCKED", "E2E-1", "1.00"));
            ExecutionException failure = assertThrows(ExecutionException.class, () -> upload.get(30, TimeUnit.SECONDS));
            Duration waited = Duration.ofNanos(System.nanoTime() - start);

            assertThat(failure.getCause()).isInstanceOf(StoreException.class).hasCauseInstanceOf(SQLException.class);
            SQLException refused = (SQLException) failure.getCause().getCause();
            assertThat(refused.getErrorCode()).as(refused.getMessage()).isIn(LOCKED);
            assertThat(waited).isGreaterThan(Duration.ofSeconds(4));
            // Whoever only asks for a payment does not wait for the lock.
            assertThat(new JdbcDocuments(web).findForClient(clientId, earlier)).isPresent();
            report.rollback();
        }

        assertThat(submit("MSG-LOCKED", "E2E-1", "1.00").replayed()).isFalse();
    }

    @Test
    void anotherClientsAccountCannotBeThePayer() {
        PaymentBatch batch = batch("MSG-FOREIGN", OTHER_CLIENTS_ACCOUNT, "E2E-1", "1.00", Priority.NORM);

        assertThatThrownBy(() -> new JdbcSubmissions(web).submit(clientId, batch, new byte[32]))
                .isInstanceOf(AccountNotAllowedException.class)
                .hasMessageContaining("UA**0001");
    }

    @Test
    void theOwnershipKeyStopsAForeignPayerEvenWithoutTheApplicationCheck() {
        assertThatThrownBy(() -> {
            try (Connection connection = web.getConnection();
                    PreparedStatement statement = connection.prepareStatement("""
                            INSERT INTO documents (submission_id, client_id, end_to_end_id, payer_iban, payee_iban,
                                                   payee_name, payee_tax_id, amount_minor, currency, purpose)
                            SELECT id, client_id, 'E2E-X', ?, ?, 'X', '12345678', 100, 'UAH', 'X'
                              FROM submissions WHERE client_id = ? AND ROWNUM = 1""")) {
                submit("MSG-FK", "E2E-1", "1.00");
                statement.setString(1, OTHER_CLIENTS_ACCOUNT);
                statement.setString(2, PAYEE);
                statement.setLong(3, clientId);
                statement.executeUpdate();
            }
        }).isInstanceOf(SQLException.class).hasMessageContaining("DOCUMENTS_PAYER_OWNED_BY_CLIENT");
    }

    @Test
    void anAutomaticAcceptanceQueuesTheDocumentForCoreBankingOnce() throws Exception {
        long documentId = submit("MSG-ACCEPT", "E2E-1", "5.00").documents().get(0).id();

        decide(documentId, "ACCEPTED", "routine-payments");
        decide(documentId, "MANUAL", "large-amount");

        DocumentView document = new JdbcDocuments(web).find(documentId).orElseThrow();
        assertThat(document.status()).isEqualTo(DocumentStatus.ACCEPTED);
        assertThat(document.decidedBy()).isEqualTo("rule:routine-payments");
        assertThat(allEvents(documentId)).containsExactly("document.submitted", "document.accepted");
    }

    @Test
    void anOperatorApprovesOnceAndCannotRejectAfterwards() throws Exception {
        long documentId = submit("MSG-REVIEW", "E2E-1", "500000.00").documents().get(0).id();
        decide(documentId, "MANUAL", "large-amount");
        JdbcReview review = new JdbcReview(backoffice);

        assertThat(new JdbcDocuments(backoffice).awaitingReview(100)).extracting(DocumentView::id).contains(documentId);
        assertThat(review.approve(documentId, "operator1")).isEqualTo(ReviewOutcome.CHANGED);
        assertThat(review.approve(documentId, "operator1")).isEqualTo(ReviewOutcome.ALREADY_DONE);
        assertThatThrownBy(() -> review.reject(documentId, "operator2", "too late"))
                .isInstanceOf(ReviewConflictException.class)
                .hasMessage("BO-0002 document " + documentId + " is ACCEPTED, not MANUAL");

        List<HistoryEntry> history = new JdbcDocuments(backoffice).history(documentId);
        assertThat(history).extracting(HistoryEntry::to)
                .containsExactly(DocumentStatus.SUBMITTED, DocumentStatus.MANUAL, DocumentStatus.ACCEPTED);
        assertThat(history.get(2).actor()).isEqualTo("operator:operator1");
    }

    @Test
    void urgentPaymentsAreReviewedFirstThenTheOldest() throws Exception {
        long older = submit("MSG-QUEUE-1", "E2E-1", "500000.00").documents().get(0).id();
        long urgent = submit("MSG-QUEUE-2", "E2E-1", "500000.00", Priority.HIGH).documents().get(0).id();
        long newer = submit("MSG-QUEUE-3", "E2E-1", "500000.00").documents().get(0).id();
        for (long id : List.of(newer, urgent, older)) {
            decide(id, "MANUAL", "large-amount");
        }

        List<DocumentView> queue = new JdbcDocuments(backoffice).awaitingReview(100);

        assertThat(queue).extracting(DocumentView::id).filteredOn(List.of(older, urgent, newer)::contains)
                .containsExactly(urgent, older, newer);
        assertThat(new JdbcDocuments(web).find(urgent).orElseThrow().priority()).isEqualTo(Priority.HIGH);
        assertThat(new JdbcDocuments(web).find(older).orElseThrow().priority()).isEqualTo(Priority.NORM);
    }

    /** What makes a rollback possible: the applications of 0.1.0 insert without the new column. */
    @Test
    void theInsertOfTheReleaseBeforeStoresANormalPayment() throws Exception {
        long submission = submit("MSG-BEFORE", "E2E-1", "1.00").submissionId();
        execute(web, """
                INSERT INTO documents (submission_id, client_id, end_to_end_id, payer_iban, payee_iban,
                                       payee_name, payee_tax_id, amount_minor, currency, purpose)
                VALUES (%d, %d, 'E2E-2', '%s', '%s', 'X', '12345678', 100, 'UAH', 'X')"""
                .formatted(submission, clientId, OWN_ACCOUNT, PAYEE));

        assertThat(new JdbcDocuments(web).recentForClient(clientId, 1))
                .extracting(DocumentView::endToEndId, DocumentView::priority)
                .containsExactly(tuple("E2E-2", Priority.NORM));
    }

    @Test
    void theCoreBankingAnswerIsRecordedOnce() throws Exception {
        long posted = submit("MSG-POST", "E2E-1", "7.00").documents().get(0).id();
        long failed = submit("MSG-FAIL", "E2E-1", "8.00").documents().get(0).id();
        decide(posted, "ACCEPTED", "routine-payments");
        decide(failed, "ACCEPTED", "routine-payments");

        recordPosting(posted, "POSTED", "CBS-1", null);
        recordPosting(posted, "POSTED", "CBS-1", null);
        recordPosting(failed, "FAILED", null, "AM04 insufficient funds");

        assertThat(new JdbcDocuments(web).find(posted).orElseThrow().cbsReference()).isEqualTo("CBS-1");
        DocumentView refused = new JdbcDocuments(web).find(failed).orElseThrow();
        assertThat(refused.status()).isEqualTo(DocumentStatus.FAILED);
        assertThat(refused.statusReason()).isEqualTo("AM04 insufficient funds");
    }

    @Test
    void eachApplicationUserCanDoOnlyItsOwnPart() throws Exception {
        long documentId = submit("MSG-GRANTS", "E2E-1", "9.00").documents().get(0).id();

        // ojdbc chains an OracleDatabaseException under each SQLException, so the check is on the
        // direct cause: bo_web cannot even see bo_review, and the call fails to compile.
        StoreException refused = assertThrows(StoreException.class,
                () -> new JdbcReview(web).approve(documentId, "operator1"));
        assertThat(refused.getCause()).isInstanceOf(SQLException.class).hasMessageContaining("ORA-06550");
        SQLException update = assertThrows(SQLException.class,
                () -> execute(b2, "UPDATE documents SET status = 'POSTED' WHERE id = " + documentId));
        assertThat(update.getErrorCode()).as(update.getMessage()).isIn(MISSING_PRIVILEGE);
        SQLException delete = assertThrows(SQLException.class,
                () -> execute(backoffice, "DELETE FROM document_history WHERE document_id = " + documentId));
        assertThat(delete.getErrorCode()).as(delete.getMessage()).isIn(MISSING_PRIVILEGE);

        assertThat(new JdbcDocuments(web).find(documentId).orElseThrow().status()).isEqualTo(DocumentStatus.SUBMITTED);
        assertThat(new JdbcDocuments(backoffice).history(documentId)).hasSize(1);
    }

    @Test
    void theMonitoringRoleReadsTheBacklogOfEachStageAndNoPayment() throws Exception {
        long waiting = submit("MSG-BACKLOG", "E2E-1", "600000.00").documents().get(0).id();
        decide(waiting, "MANUAL", "large-amount");
        execute(owner, "UPDATE documents SET updated_at = SYSTIMESTAMP - INTERVAL '10' MINUTE WHERE id = " + waiting);

        Map<String, Stage> backlog = backlog();

        assertThat(backlog).containsOnlyKeys("SUBMITTED", "MANUAL", "ACCEPTED", "OUTBOX", "STATEMENT");
        assertThat(backlog.get("MANUAL").waiting()).isPositive();
        assertThat(backlog.get("MANUAL").oldestSeconds()).isBetween(600L, 660L);
        // The upload's own event waits for the relay, which does not run here.
        assertThat(backlog.get("OUTBOX").waiting()).isPositive();
        SQLException refused = assertThrows(SQLException.class,
                () -> execute(monitor, "SELECT COUNT(*) FROM documents"));
        assertThat(refused.getErrorCode()).as(refused.getMessage()).isEqualTo(NOT_VISIBLE);
    }

    @Test
    void theSupportReadsPaymentsButNoTokenAndChangesNothing() throws Exception {
        long documentId = submit("MSG-SUPPORT", "E2E-1", "9.00").documents().get(0).id();

        assertThat(new JdbcDocuments(support).find(documentId)).isPresent();
        SQLException update = assertThrows(SQLException.class,
                () -> execute(support, "UPDATE documents SET amount_minor = 1 WHERE id = " + documentId));
        assertThat(update.getErrorCode()).as(update.getMessage()).isIn(MISSING_PRIVILEGE);
        SQLException lock = assertThrows(SQLException.class,
                () -> execute(support, "LOCK TABLE documents IN EXCLUSIVE MODE NOWAIT"));
        assertThat(lock.getErrorCode()).as(lock.getMessage()).isIn(MISSING_PRIVILEGE);
        SQLException tokens = assertThrows(SQLException.class,
                () -> execute(support, "SELECT COUNT(*) FROM client_tokens"));
        assertThat(tokens.getErrorCode()).as(tokens.getMessage()).isEqualTo(NOT_VISIBLE);
    }

    @Test
    void whatTheSupportCopiesTakesNoRoomFromThePayments() throws Exception {
        execute(support, "CREATE TABLE bo_support.documents_copy AS SELECT * FROM documents");

        assertThat(text(support, "SELECT tablespace_name FROM dba_tables WHERE table_name = 'DOCUMENTS_COPY'"))
                .isEqualTo("BO_SUPPORT");
        SQLException refused = assertThrows(SQLException.class, () -> execute(support,
                "CREATE TABLE bo_support.elsewhere (id NUMBER) SEGMENT CREATION IMMEDIATE TABLESPACE users"));
        assertThat(refused.getErrorCode()).as(refused.getMessage()).isEqualTo(NO_QUOTA);
    }

    @Test
    void aClientReadsTheStatementsOfItsOwnAccounts() throws Exception {
        LocalDate today = LocalDate.now(ZoneId.of("Europe/Kyiv"));
        String document = "<Document>" + "Оплата за зерно. ".repeat(4_000) + "</Document>";
        publish(OWN_ACCOUNT, today.minusDays(2), 100_050, 0, 2, document);
        publish(OWN_ACCOUNT, today.minusDays(1), 0, 0, 0, "<Document/>");
        JdbcStatements statements = new JdbcStatements(web);

        assertThat(statements.accounts(clientId)).containsExactly(new Account(OWN_ACCOUNT, "UAH", "ACTIVE"));
        assertThat(statements.recent(clientId, OWN_ACCOUNT, 5).orElseThrow())
                .extracting(StatementView::day, StatementView::openingMinor, StatementView::closingMinor, StatementView::entries)
                .containsExactly(tuple(today.minusDays(1), 0L, 0L, 0), tuple(today.minusDays(2), 100_050L, 0L, 2));
        assertThat(statements.recent(clientId, OWN_ACCOUNT, 1).orElseThrow()).hasSize(1);
        assertThat(statements.document(clientId, OWN_ACCOUNT, today.minusDays(2))).contains(document);
        assertThat(statements.document(clientId, OWN_ACCOUNT, today.minusDays(3))).isEmpty();
    }

    @Test
    void anotherClientsStatementsAreNotThere() throws Exception {
        LocalDate day = LocalDate.now(ZoneId.of("Europe/Kyiv")).minusDays(1);
        publish(OTHER_CLIENTS_ACCOUNT, day, 0, 0, 0, "<Document/>");
        JdbcStatements statements = new JdbcStatements(web);

        assertThat(statements.recent(clientId, OTHER_CLIENTS_ACCOUNT, 5)).isEmpty();
        assertThat(statements.document(clientId, OTHER_CLIENTS_ACCOUNT, day)).isEmpty();
    }

    private static void publish(String iban, LocalDate day, long opening, long closing, int entries, String content)
            throws SQLException {
        try (Connection connection = b2.getConnection();
                CallableStatement call = connection.prepareCall("{call bo_statements.publish(?, ?, ?, ?, ?, ?)}")) {
            Clob text = connection.createClob();
            text.setString(1, content);
            call.setString(1, iban);
            call.setObject(2, day);
            call.setLong(3, opening);
            call.setLong(4, closing);
            call.setInt(5, entries);
            call.setClob(6, text);
            call.execute();
        }
    }

    private static String text(DataSource dataSource, String sql) throws SQLException {
        try (Connection connection = dataSource.getConnection();
                Statement statement = connection.createStatement();
                ResultSet rows = statement.executeQuery(sql)) {
            rows.next();
            return rows.getString(1);
        }
    }

    private record Stage(long waiting, long oldestSeconds) {}

    private static Map<String, Stage> backlog() throws SQLException {
        try (Connection connection = monitor.getConnection();
                Statement statement = connection.createStatement();
                ResultSet rows = statement.executeQuery("SELECT stage, waiting, oldest_seconds FROM workflow_backlog")) {
            Map<String, Stage> stages = new HashMap<>();
            while (rows.next()) {
                stages.put(rows.getString(1), new Stage(rows.getLong(2), rows.getLong(3)));
            }
            return stages;
        }
    }

    private static SubmissionResult submit(String msgId, String endToEndId, String amount) throws Exception {
        return submit(msgId, endToEndId, amount, Priority.NORM);
    }

    private static SubmissionResult submit(String msgId, String endToEndId, String amount, Priority priority)
            throws Exception {
        PaymentBatch batch = batch(msgId, OWN_ACCOUNT, endToEndId, amount, priority);
        return new JdbcSubmissions(web).submit(clientId, batch, sha256(msgId + endToEndId + amount));
    }

    private static PaymentBatch batch(String msgId, String payer, String endToEndId, String amount, Priority priority) {
        PaymentOrder order = new PaymentOrder(endToEndId, new Iban(payer), new Iban(PAYEE), "ТОВ «Постачальник»",
                new TaxId("12345678"), Amount.parse(amount), "Оплата за зерно", priority);
        return new PaymentBatch(msgId, List.of(order));
    }

    private static void decide(long documentId, String status, String ruleId) throws SQLException {
        try (Connection connection = b2.getConnection();
                CallableStatement call = connection.prepareCall("{call bo_processing.decide(?, ?, ?, ?)}")) {
            call.setLong(1, documentId);
            call.setString(2, status);
            call.setString(3, ruleId);
            call.setString(4, "decided by " + ruleId);
            call.execute();
        }
    }

    private static void recordPosting(long documentId, String status, String reference, String reason)
            throws SQLException {
        try (Connection connection = b2.getConnection();
                CallableStatement call = connection.prepareCall("{call bo_processing.record_posting(?, ?, ?, ?)}")) {
            call.setLong(1, documentId);
            call.setString(2, status);
            call.setString(3, reference);
            call.setString(4, reason);
            call.execute();
        }
    }

    private static List<String> pendingEvents(long documentId) throws SQLException {
        return events("SELECT event_type FROM document_events WHERE document_id = ? AND published_at IS NULL ORDER BY id",
                documentId);
    }

    private static List<String> allEvents(long documentId) throws SQLException {
        return events("SELECT event_type FROM document_events WHERE document_id = ? ORDER BY id", documentId);
    }

    private static List<String> events(String sql, long documentId) throws SQLException {
        try (Connection connection = b2.getConnection(); PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setLong(1, documentId);
            try (ResultSet rows = statement.executeQuery()) {
                List<String> types = new ArrayList<>();
                while (rows.next()) {
                    types.add(rows.getString(1));
                }
                return types;
            }
        }
    }

    private static void execute(DataSource dataSource, String sql) throws SQLException {
        try (Connection connection = dataSource.getConnection(); Statement statement = connection.createStatement()) {
            statement.execute(sql);
        }
    }

    private static long seedClient(DataSource owner, String code, String iban, String token) throws Exception {
        try (Connection connection = owner.getConnection()) {
            long id;
            try (PreparedStatement statement = connection.prepareStatement(
                    "INSERT INTO clients (code, name) VALUES (?, ?)", new String[] {"ID"})) {
                statement.setString(1, code);
                statement.setString(2, "ТОВ «Клієнт " + code + "»");
                statement.executeUpdate();
                try (ResultSet keys = statement.getGeneratedKeys()) {
                    keys.next();
                    id = keys.getLong(1);
                }
            }
            try (PreparedStatement statement = connection.prepareStatement(
                    "INSERT INTO accounts (iban, client_id) VALUES (?, ?)")) {
                statement.setString(1, iban);
                statement.setLong(2, id);
                statement.executeUpdate();
            }
            try (PreparedStatement statement = connection.prepareStatement(
                    "INSERT INTO client_tokens (client_id, label, token_sha256) VALUES (?, 'it', ?)")) {
                statement.setLong(1, id);
                statement.setBytes(2, sha256(token));
                statement.executeUpdate();
            }
            return id;
        }
    }

    private static void runAdminScript() throws Exception {
        String script = """
                DEFINE owner_password = '%s'
                DEFINE web_password = '%s'
                DEFINE backoffice_password = '%s'
                DEFINE b2_password = '%s'
                DEFINE support_password = '%s'
                """.formatted(OWNER_PASSWORD, WEB_PASSWORD, BACKOFFICE_PASSWORD, B2_PASSWORD, SUPPORT_PASSWORD)
                + Files.readString(DB_DIR.resolve("admin/app_users.sql"), UTF_8);
        oracle.copyFileToContainer(Transferable.of(script.getBytes(UTF_8)), "/tmp/app_users.sql");
        for (int run = 1; run <= 2; run++) {
            Container.ExecResult result = oracle.execInContainer(
                    "sqlplus", "-s", "-l", "system/" + SYSTEM_PASSWORD + "@//localhost:1521/" + PDB, "@/tmp/app_users.sql");
            assertThat(result.getExitCode())
                    .as("app_users.sql run %d: %s %s", run, result.getStdout(), result.getStderr())
                    .isZero();
        }
    }

    private static String jdbcUrl() {
        return "jdbc:oracle:thin:@//" + oracle.getHost() + ":" + oracle.getMappedPort(1521) + "/" + PDB;
    }

    private static byte[] sha256(String text) throws NoSuchAlgorithmException {
        return MessageDigest.getInstance("SHA-256").digest(text.getBytes(UTF_8));
    }
}
