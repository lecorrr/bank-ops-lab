package lab.bankops.bo.backoffice;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.OffsetDateTime;
import java.util.List;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Priority;
import lab.bankops.bo.store.DocumentView;
import org.junit.jupiter.api.Test;

class PagesTest {

    private static DocumentView waiting(long id, Priority priority) {
        OffsetDateTime at = OffsetDateTime.parse("2026-12-28T10:15:30+02:00");
        return new DocumentView(id, 1, "E2E-" + id, "UA593999990000000002600100001", "UA963888880000000002600900001",
                "ТОВ «Постачальник»", "12345678", 50000000, "UAH", "Оплата за зерно", priority, DocumentStatus.MANUAL,
                "Over the limit", "rule:large-amount", null, at, at);
    }

    @Test
    void theQueueKeepsItsOrderAndMarksTheUrgentPayments() {
        String queue = Pages.queue("/backoffice", List.of(waiting(8, Priority.HIGH), waiting(7, Priority.NORM)));

        assertThat(queue.indexOf("/documents/8")).isLessThan(queue.indexOf("/documents/7"));
        assertThat(queue).contains(">8</a> <strong class=\"urgent\">Urgent</strong></td>").contains(">7</a></td>");
    }

    @Test
    void aDocumentShowsItsPriority() {
        assertThat(Pages.document("/backoffice", waiting(8, Priority.HIGH), List.of(), "token", null))
                .contains("<th>Priority</th><td>Urgent</td>");
        assertThat(Pages.document("/backoffice", waiting(7, Priority.NORM), List.of(), "token", null))
                .contains("<th>Priority</th><td>Normal</td>");
    }
}
