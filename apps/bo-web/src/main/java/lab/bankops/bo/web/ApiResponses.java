package lab.bankops.bo.web;

import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import lab.bankops.bo.domain.Amount;
import lab.bankops.bo.store.Account;
import lab.bankops.bo.store.DocumentView;
import lab.bankops.bo.store.StatementView;
import lab.bankops.bo.store.SubmissionResult;
import lab.bankops.bo.store.SubmittedDocument;

/** Writes the API's JSON bodies; one shape per resource, used by every endpoint that returns it. */
final class ApiResponses {

    /** What a 503 asks the client to wait. Whoever holds a lock is usually gone by then. */
    static final int RETRY_AFTER_SECONDS = 30;

    private ApiResponses() {}

    static void json(HttpServletResponse response, int status, Json body) throws IOException {
        byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
        response.setStatus(status);
        response.setContentType("application/json;charset=UTF-8");
        response.setHeader("Cache-Control", "no-store");
        response.setContentLength(bytes.length);
        response.getOutputStream().write(bytes);
    }

    static void error(HttpServletResponse response, int status, String code, String message) throws IOException {
        json(response, status, new Json().put("error", code).put("message", message));
    }

    /** The request was fine and the bank could not serve it: 503, and when to try again. */
    static void unavailable(HttpServletResponse response, String message) throws IOException {
        response.setHeader("Retry-After", Integer.toString(RETRY_AFTER_SECONDS));
        error(response, 503, "unavailable", message);
    }

    static void invalidLimit(HttpServletResponse response) throws IOException {
        error(response, 400, "invalid_limit",
                "limit must be a whole number from 1 to " + DocumentsApiServlet.MAX_LIMIT);
    }

    static Json accounts(List<Account> accounts) {
        return new Json().putArray("accounts", accounts.stream()
                .map(account -> new Json()
                        .put("iban", account.iban())
                        .put("currency", account.currency())
                        .put("status", account.status()))
                .toList());
    }

    static Json statements(String iban, List<StatementView> statements) {
        return new Json().put("iban", iban).putArray("statements", statements.stream()
                .map(statement -> new Json()
                        .put("day", statement.day().toString())
                        .put("opening_balance", Amount.decimal(statement.openingMinor()))
                        .put("closing_balance", Amount.decimal(statement.closingMinor()))
                        .put("entries", statement.entries())
                        .put("created_at", statement.createdAt().toString()))
                .toList());
    }

    static Json submission(SubmissionResult result) {
        List<Json> documents = result.documents().stream().map(ApiResponses::submitted).toList();
        return new Json()
                .put("submission_id", result.submissionId())
                .put("replayed", result.replayed())
                .putArray("documents", documents);
    }

    static Json document(DocumentView document) {
        return new Json()
                .put("id", document.id())
                .put("end_to_end_id", document.endToEndId())
                .put("status", document.status().name())
                .put("status_reason", document.statusReason())
                .put("decided_by", document.decidedBy())
                .put("cbs_reference", document.cbsReference())
                .put("payer_iban", document.payerIban())
                .put("payee_iban", document.payeeIban())
                .put("payee_name", document.payeeName())
                .put("payee_tax_id", document.payeeTaxId())
                .put("amount", new Amount(document.amountMinor()).toDecimalString())
                .put("currency", document.currency())
                .put("purpose", document.purpose())
                .put("priority", document.priority().name())
                .put("created_at", document.createdAt().toString())
                .put("updated_at", document.updatedAt().toString());
    }

    static Json documents(List<DocumentView> documents) {
        return new Json().putArray("documents", documents.stream().map(ApiResponses::document).toList());
    }

    private static Json submitted(SubmittedDocument document) {
        return new Json()
                .put("id", document.id())
                .put("end_to_end_id", document.endToEndId())
                .put("status", document.status().name());
    }
}
