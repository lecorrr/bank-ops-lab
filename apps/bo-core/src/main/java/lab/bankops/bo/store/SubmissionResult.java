package lab.bankops.bo.store;

import java.util.List;

/**
 * The outcome of storing a pain.001 upload.
 *
 * @param replayed true when the same document had already been stored under this MsgId, in which
 *     case nothing new was written and the documents of the first upload are returned
 */
public record SubmissionResult(long submissionId, boolean replayed, List<SubmittedDocument> documents) {

    public SubmissionResult {
        documents = List.copyOf(documents);
    }
}
