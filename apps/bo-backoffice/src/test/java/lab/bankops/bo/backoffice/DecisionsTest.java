package lab.bankops.bo.backoffice;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.ArrayList;
import java.util.List;
import lab.bankops.bo.store.DocumentNotFoundException;
import lab.bankops.bo.store.Review;
import lab.bankops.bo.store.ReviewConflictException;
import lab.bankops.bo.store.ReviewOutcome;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;

class DecisionsTest {

    private final List<String> calls = new ArrayList<>();
    private ReviewOutcome outcome = ReviewOutcome.CHANGED;
    private RuntimeException failure;

    private final Review review = new Review() {
        @Override
        public ReviewOutcome approve(long documentId, String operator) {
            return record("approve " + documentId + " by " + operator);
        }

        @Override
        public ReviewOutcome reject(long documentId, String operator, String reason) {
            return record("reject " + documentId + " by " + operator + ": " + reason);
        }

        private ReviewOutcome record(String call) {
            calls.add(call);
            if (failure != null) {
                throw failure;
            }
            return outcome;
        }
    };

    private final Decisions decisions = new Decisions(review);

    @Test
    void approvesAndRedirectsToTheDocument() {
        Decisions.Result result = decisions.decide(5, "approve", "operator1", null);

        assertThat(calls).containsExactly("approve 5 by operator1");
        assertThat(result.isRedirect()).isTrue();
        assertThat(result.redirectPath()).isEqualTo("/documents/5?done=approved");
    }

    @Test
    void rejectsWithTheTrimmedReason() {
        Decisions.Result result = decisions.decide(5, "reject", "operator1", "  payee not verified ");

        assertThat(calls).containsExactly("reject 5 by operator1: payee not verified");
        assertThat(result.redirectPath()).isEqualTo("/documents/5?done=rejected");
    }

    @Test
    void tellsTheOperatorWhenNothingChanged() {
        outcome = ReviewOutcome.ALREADY_DONE;

        assertThat(decisions.decide(5, "approve", "operator1", null).redirectPath()).isEqualTo("/documents/5?done=unchanged");
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {"   "})
    void refusesARejectionWithoutAReasonBeforeCallingTheDatabase(String reason) {
        Decisions.Result result = decisions.decide(5, "reject", "operator1", reason);

        assertThat(calls).isEmpty();
        assertThat(result.status()).isEqualTo(400);
        assertThat(result.message()).isEqualTo("The reason is required.");
    }

    @Test
    void refusesAnOverlongReason() {
        Decisions.Result result = decisions.decide(5, "reject", "operator1", "x".repeat(201));

        assertThat(result.status()).isEqualTo(400);
        assertThat(calls).isEmpty();
    }

    @Test
    void answers409WhenAnotherOperatorWasFaster() {
        failure = new ReviewConflictException("BO-0002 document 5 is REJECTED, not MANUAL");

        Decisions.Result result = decisions.decide(5, "approve", "operator1", null);

        assertThat(result.status()).isEqualTo(409);
        assertThat(result.message()).contains("is REJECTED, not MANUAL");
    }

    @Test
    void answers404ForAMissingDocumentOrAction() {
        failure = new DocumentNotFoundException(5);

        assertThat(decisions.decide(5, "approve", "operator1", null).status()).isEqualTo(404);
        assertThat(decisions.decide(5, "delete", "operator1", null).status()).isEqualTo(404);
    }
}
