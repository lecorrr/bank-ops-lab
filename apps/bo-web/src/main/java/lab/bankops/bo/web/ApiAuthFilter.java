package lab.bankops.bo.web;

import static java.nio.charset.StandardCharsets.US_ASCII;

import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.FilterConfig;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.annotation.WebFilter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import lab.bankops.bo.store.Client;
import lab.bankops.bo.store.Clients;
import lab.bankops.bo.store.StoreException;

/**
 * Every API request carries a client's token; the filter turns it into the {@link Client} the
 * request acts for. Nothing in the request body or path can choose another client.
 */
@WebFilter(urlPatterns = "/api/*")
public final class ApiAuthFilter implements Filter {

    static final String CLIENT_ATTRIBUTE = ApiAuthFilter.class.getName() + ".client";
    private static final Pattern BEARER = Pattern.compile("(?i)Bearer ([A-Za-z0-9_-]{20,200})");
    private static final System.Logger LOG = System.getLogger(ApiAuthFilter.class.getName());

    private Clients clients;

    public ApiAuthFilter() {}

    ApiAuthFilter(Clients clients) {
        this.clients = clients;
    }

    @Override
    public void init(FilterConfig config) {
        if (clients == null) {
            clients = Wiring.require(config.getServletContext(), Clients.class);
        }
    }

    @Override
    public void doFilter(ServletRequest servletRequest, ServletResponse servletResponse, FilterChain chain)
            throws IOException, ServletException {
        HttpServletRequest request = (HttpServletRequest) servletRequest;
        HttpServletResponse response = (HttpServletResponse) servletResponse;
        String header = request.getHeader("Authorization");
        Matcher bearer = BEARER.matcher(header == null ? "" : header);
        if (!bearer.matches()) {
            unauthorized(response);
            return;
        }
        Optional<Client> client;
        try {
            client = clients.findByToken(Hashes.sha256(bearer.group(1).getBytes(US_ASCII)));
        } catch (StoreException e) {
            LOG.log(System.Logger.Level.ERROR, "token check failed: database unavailable", e);
            ApiResponses.error(response, 503, "unavailable", "the bank cannot check credentials right now");
            return;
        }
        if (client.isEmpty()) {
            unauthorized(response);
            return;
        }
        request.setAttribute(CLIENT_ATTRIBUTE, client.get());
        chain.doFilter(request, response);
    }

    /** The client the filter authenticated; reaching the API without the filter is a wiring error. */
    static Client client(HttpServletRequest request) {
        if (request.getAttribute(CLIENT_ATTRIBUTE) instanceof Client client) {
            return client;
        }
        throw new IllegalStateException("request reached the API without " + ApiAuthFilter.class.getSimpleName());
    }

    private static void unauthorized(HttpServletResponse response) throws IOException {
        response.setHeader("WWW-Authenticate", "Bearer realm=\"bo-web\"");
        ApiResponses.error(response, 401, "unauthorized", "send a valid API token as Authorization: Bearer <token>");
    }
}
