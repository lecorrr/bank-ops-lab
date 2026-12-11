package lab.bankops.bo.backoffice;

import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.annotation.WebFilter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.regex.Pattern;

/**
 * Apache authenticates operators and passes the login over AJP. A request without one (for
 * example straight to Tomcat's local HTTP port) is refused rather than served anonymously.
 */
@WebFilter(urlPatterns = "/*")
public final class OperatorFilter implements Filter {

    static final String OPERATOR_ATTRIBUTE = OperatorFilter.class.getName() + ".operator";
    private static final Pattern LOGIN = Pattern.compile("[A-Za-z0-9._-]{1,40}");

    @Override
    public void doFilter(ServletRequest servletRequest, ServletResponse servletResponse, FilterChain chain)
            throws IOException, ServletException {
        HttpServletRequest request = (HttpServletRequest) servletRequest;
        if (request.getServletPath().startsWith("/health/")) {
            chain.doFilter(servletRequest, servletResponse);
            return;
        }
        String operator = request.getRemoteUser();
        if (operator == null || !LOGIN.matcher(operator).matches()) {
            HttpServletResponse response = (HttpServletResponse) servletResponse;
            response.sendError(HttpServletResponse.SC_FORBIDDEN, "Sign in through the back-office portal.");
            return;
        }
        request.setAttribute(OPERATOR_ATTRIBUTE, operator);
        chain.doFilter(servletRequest, servletResponse);
    }

    static String operator(HttpServletRequest request) {
        if (request.getAttribute(OPERATOR_ATTRIBUTE) instanceof String operator) {
            return operator;
        }
        throw new IllegalStateException("request reached the back office without " + OperatorFilter.class.getSimpleName());
    }
}
