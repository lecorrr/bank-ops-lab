package lab.bankops.bo.backoffice;

import static lab.bankops.bo.backoffice.Html.escape;

import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.time.temporal.TemporalAccessor;
import java.util.List;
import lab.bankops.bo.domain.Amount;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Priority;
import lab.bankops.bo.store.DocumentView;
import lab.bankops.bo.store.HistoryEntry;

/** Renders the back-office pages. Every value from the database goes through {@link Html#escape}. */
final class Pages {

    private static final DateTimeFormatter TIME =
            DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss").withZone(ZoneId.of("Europe/Kyiv"));
    private static final String URGENT = " <strong class=\"urgent\">Urgent</strong>";

    private Pages() {}

    static String layout(String contextPath, String operator, String title, String body) {
        return """
                <!DOCTYPE html>
                <html lang="en">
                <head>
                <meta charset="utf-8">
                <title>%2$s · Business Online back office</title>
                <link rel="stylesheet" href="%1$s/static/app.css">
                </head>
                <body>
                <header><a href="%1$s/">Review queue</a><span>Signed in as %3$s</span></header>
                <main>
                <h1>%2$s</h1>
                %4$s
                </main>
                </body>
                </html>
                """.formatted(escape(contextPath), escape(title), escape(operator), body);
    }

    static String queue(String contextPath, List<DocumentView> documents) {
        if (documents.isEmpty()) {
            return "<p>No documents are waiting for review.</p>";
        }
        StringBuilder rows = new StringBuilder();
        for (DocumentView d : documents) {
            rows.append("<tr><td><a href=\"").append(escape(contextPath)).append("/documents/").append(d.id()).append("\">")
                    .append(d.id()).append("</a>").append(d.priority() == Priority.HIGH ? URGENT : "").append("</td>")
                    .append(cell(d.payerIban()))
                    .append(cell(d.payeeName() + " (" + d.payeeTaxId() + ")"))
                    .append("<td class=\"amount\">").append(amount(d)).append("</td>")
                    .append(cell(d.purpose()))
                    .append(cell(d.statusReason()))
                    .append(cell(time(d.createdAt())))
                    .append("</tr>\n");
        }
        return "<table><tr><th>Document</th><th>Payer</th><th>Payee</th><th>Amount</th><th>Purpose</th>"
                + "<th>Why it is here</th><th>Submitted</th></tr>\n" + rows + "</table>";
    }

    static String document(String contextPath, DocumentView d, List<HistoryEntry> history, String csrfToken, String note) {
        StringBuilder body = new StringBuilder();
        if (note != null) {
            body.append("<p class=\"note\">").append(escape(note)).append("</p>");
        }
        body.append("<table>")
                .append(row("Status", d.status().name()))
                .append(row("Reason", d.statusReason()))
                .append(row("Decided by", d.decidedBy()))
                .append(row("End-to-end id", d.endToEndId()))
                .append(row("Payer account", d.payerIban()))
                .append(row("Payee", d.payeeName()))
                .append(row("Payee tax id", d.payeeTaxId()))
                .append(row("Payee account", d.payeeIban()))
                .append(row("Amount", amount(d)))
                .append(row("Purpose", d.purpose()))
                .append(row("Priority", d.priority() == Priority.HIGH ? "Urgent" : "Normal"))
                .append(row("Core banking reference", d.cbsReference()))
                .append("</table>");
        if (d.status() == DocumentStatus.MANUAL) {
            body.append(actions(contextPath, d.id(), csrfToken));
        }
        body.append("<h2>History</h2><table><tr><th>When</th><th>From</th><th>To</th><th>By</th><th>Reason</th></tr>");
        for (HistoryEntry entry : history) {
            body.append("<tr>")
                    .append(cell(time(entry.at())))
                    .append(cell(entry.from() == null ? "" : entry.from().name()))
                    .append(cell(entry.to().name()))
                    .append(cell(entry.actor()))
                    .append(cell(entry.reason()))
                    .append("</tr>");
        }
        return body.append("</table>").toString();
    }

    static String error(String message) {
        return "<p class=\"note error\">" + escape(message) + "</p>";
    }

    private static String actions(String contextPath, long id, String csrfToken) {
        String base = escape(contextPath) + "/documents/" + id;
        String csrf = "<input type=\"hidden\" name=\"" + CsrfTokens.FIELD + "\" value=\"" + escape(csrfToken) + "\">";
        return "<div class=\"actions\">"
                + "<form method=\"post\" action=\"" + base + "/approve\">" + csrf + "<button>Approve</button></form>"
                + "<form method=\"post\" action=\"" + base + "/reject\">" + csrf
                + "<label>Reason <input name=\"reason\" maxlength=\"" + Decisions.MAX_REASON_LENGTH + "\" required></label>"
                + "<button>Reject</button></form>"
                + "</div>";
    }

    private static String row(String label, String value) {
        return "<tr><th>" + escape(label) + "</th>" + cell(value) + "</tr>";
    }

    private static String cell(String value) {
        return "<td>" + escape(value) + "</td>";
    }

    private static String amount(DocumentView d) {
        return escape(new Amount(d.amountMinor()).toDecimalString() + " " + d.currency());
    }

    private static String time(TemporalAccessor at) {
        return at == null ? "" : TIME.format(at);
    }
}
