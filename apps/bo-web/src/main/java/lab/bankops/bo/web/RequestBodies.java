package lab.bankops.bo.web;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.io.InputStream;

/** Reads request bodies without trusting the declared length. */
final class RequestBodies {

    static final class TooLargeException extends Exception {
        private static final long serialVersionUID = 1L;

        TooLargeException(int maxBytes) {
            super("the request body is larger than " + maxBytes + " bytes");
        }
    }

    private RequestBodies() {}

    static byte[] read(HttpServletRequest request, int maxBytes) throws IOException, TooLargeException {
        if (request.getContentLengthLong() > maxBytes) {
            throw new TooLargeException(maxBytes);
        }
        try (InputStream in = request.getInputStream()) {
            byte[] body = in.readNBytes(maxBytes + 1);
            if (body.length > maxBytes) {
                throw new TooLargeException(maxBytes);
            }
            return body;
        }
    }
}
