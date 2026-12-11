package lab.bankops.bo.backoffice;

import java.util.Objects;
import lab.bankops.bo.domain.Texts;
import lab.bankops.bo.domain.ValidationException;
import lab.bankops.bo.store.DocumentNotFoundException;
import lab.bankops.bo.store.Review;
import lab.bankops.bo.store.ReviewConflictException;
import lab.bankops.bo.store.ReviewOutcome;

/** Turns an operator's approve or reject request into a review call and the page to show next. */
final class Decisions {

    static final int MAX_REASON_LENGTH = 200;

    /** Either a path to redirect to (relative to the context) or an error page with its status. */
    record Result(String redirectPath, int status, String message) {

        static Result redirect(String path) {
            return new Result(path, 303, null);
        }

        static Result error(int status, String message) {
            return new Result(null, status, message);
        }

        boolean isRedirect() {
            return redirectPath != null;
        }
    }

    private final Review review;

    Decisions(Review review) {
        this.review = Objects.requireNonNull(review, "review");
    }

    Result decide(long documentId, String action, String operator, String reason) {
        try {
            ReviewOutcome outcome;
            String done;
            switch (action) {
                case "approve" -> {
                    outcome = review.approve(documentId, operator);
                    done = "approved";
                }
                case "reject" -> {
                    outcome = review.reject(documentId, operator, Texts.required(reason, "reason", MAX_REASON_LENGTH));
                    done = "rejected";
                }
                default -> {
                    return Result.error(404, "There is no action \"" + action + "\".");
                }
            }
            return Result.redirect("/documents/" + documentId + "?done="
                    + (outcome == ReviewOutcome.CHANGED ? done : "unchanged"));
        } catch (DocumentNotFoundException e) {
            return Result.error(404, "Document " + documentId + " does not exist.");
        } catch (ReviewConflictException e) {
            return Result.error(409, "The document is no longer waiting for review: " + e.getMessage());
        } catch (ValidationException e) {
            return Result.error(400, "The " + e.field() + " " + e.problem() + ".");
        }
    }
}
