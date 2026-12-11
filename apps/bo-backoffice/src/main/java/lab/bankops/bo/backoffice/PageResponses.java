package lab.bankops.bo.backoffice;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;

final class PageResponses {

    private PageResponses() {}

    static void page(HttpServletRequest request, HttpServletResponse response, int status, String title, String body)
            throws IOException {
        response.setStatus(status);
        response.setContentType("text/html;charset=UTF-8");
        response.setHeader("Cache-Control", "no-store");
        response.getWriter().write(Pages.layout(request.getContextPath(), OperatorFilter.operator(request), title, body));
    }

    static void error(HttpServletRequest request, HttpServletResponse response, int status, String message)
            throws IOException {
        page(request, response, status, "Request not completed", Pages.error(message));
    }
}
