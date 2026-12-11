package lab.bankops.bo.web;

import static java.nio.charset.StandardCharsets.UTF_8;

import jakarta.servlet.ReadListener;
import jakarta.servlet.ServletInputStream;
import jakarta.servlet.ServletOutputStream;
import jakarta.servlet.WriteListener;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.lang.reflect.Proxy;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Request and response doubles built on dynamic proxies: they answer the calls the servlets make
 * and fail loudly on any other, so a test cannot pass by accident on an unstubbed method.
 */
final class FakeHttp {

    private FakeHttp() {}

    static final class Request {
        String method = "GET";
        String servletPath = "/api/v1/documents";
        String pathInfo;
        String contentType;
        byte[] body = new byte[0];
        Long declaredLength;
        final Map<String, String> headers = new HashMap<>();
        final Map<String, String> parameters = new HashMap<>();
        final Map<String, Object> attributes = new HashMap<>();

        Request header(String name, String value) {
            headers.put(name.toLowerCase(Locale.ROOT), value);
            return this;
        }

        HttpServletRequest build() {
            ByteArrayInputStream in = new ByteArrayInputStream(body);
            ServletInputStream stream = new ServletInputStream() {
                @Override
                public int read() {
                    return in.read();
                }

                @Override
                public boolean isFinished() {
                    return in.available() == 0;
                }

                @Override
                public boolean isReady() {
                    return true;
                }

                @Override
                public void setReadListener(ReadListener listener) {
                    throw new UnsupportedOperationException("async reads");
                }
            };
            return (HttpServletRequest) Proxy.newProxyInstance(
                    FakeHttp.class.getClassLoader(), new Class<?>[] {HttpServletRequest.class}, (proxy, call, args) ->
                            switch (call.getName()) {
                                case "getMethod" -> method;
                                case "getServletPath" -> servletPath;
                                case "getPathInfo" -> pathInfo;
                                case "getContentType" -> contentType;
                                case "getContentLengthLong" -> declaredLength != null ? declaredLength : (long) body.length;
                                case "getInputStream" -> stream;
                                case "getHeader" -> headers.get(((String) args[0]).toLowerCase(Locale.ROOT));
                                case "getParameter" -> parameters.get((String) args[0]);
                                case "getAttribute" -> attributes.get((String) args[0]);
                                case "setAttribute" -> {
                                    attributes.put((String) args[0], args[1]);
                                    yield null;
                                }
                                case "getRemoteUser" -> headers.get("x-test-remote-user");
                                case "toString" -> "FakeHttp.Request " + method + " " + servletPath;
                                default -> throw new UnsupportedOperationException("request." + call.getName());
                            });
        }
    }

    static final class Response {
        int status = 200;
        String contentType;
        final Map<String, String> headers = new HashMap<>();
        final ByteArrayOutputStream body = new ByteArrayOutputStream();

        String text() {
            return body.toString(UTF_8);
        }

        HttpServletResponse build() {
            ServletOutputStream stream = new ServletOutputStream() {
                @Override
                public void write(int b) {
                    body.write(b);
                }

                @Override
                public boolean isReady() {
                    return true;
                }

                @Override
                public void setWriteListener(WriteListener listener) {
                    throw new UnsupportedOperationException("async writes");
                }
            };
            return (HttpServletResponse) Proxy.newProxyInstance(
                    FakeHttp.class.getClassLoader(), new Class<?>[] {HttpServletResponse.class}, (proxy, call, args) ->
                            switch (call.getName()) {
                                case "setStatus" -> {
                                    status = (Integer) args[0];
                                    yield null;
                                }
                                case "setContentType" -> {
                                    contentType = (String) args[0];
                                    yield null;
                                }
                                case "setHeader" -> {
                                    headers.put((String) args[0], (String) args[1]);
                                    yield null;
                                }
                                case "setContentLength" -> null;
                                case "getOutputStream" -> stream;
                                case "toString" -> "FakeHttp.Response " + status;
                                default -> throw new UnsupportedOperationException("response." + call.getName());
                            });
        }
    }
}
