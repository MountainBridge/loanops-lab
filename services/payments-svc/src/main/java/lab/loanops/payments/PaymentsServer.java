package lab.loanops.payments;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;

/**
 * payments-svc HTTP layer on the JDK's built-in HttpServer (no framework).
 *
 * <p>Why not Spring Boot (as the plan doc suggests)? The build sandbox could not reach Maven Central,
 * so M1 keeps the runtime to the JDK + Jackson. The domain lives in {@link Ledger}; swapping
 * this class for Spring {@code @RestController}s later does not touch the business logic.
 *
 * <pre>
 *   POST /payments          {loanId, amountMinor, reference} -> 201 new | 200 idempotent replay | 409 conflict
 *   GET  /payments/{id}
 *   GET  /ledger?loanId=X   entries (+ totalRepaidMinor when loanId given)
 *   POST /reconciliation    {statement:[{reference, amountMinor}]} -> report
 *   GET  /health
 * </pre>
 */
public final class PaymentsServer {

    private static final ObjectMapper JSON = new ObjectMapper()
            .registerModule(new JavaTimeModule())
            .disable(SerializationFeature.WRITE_DATES_AS_TIMESTAMPS);

    private final Ledger ledger;
    private final HttpServer server;

    public PaymentsServer(int port, Ledger ledger) throws IOException {
        this.ledger = ledger;
        this.server = HttpServer.create(new InetSocketAddress(port), 0);
        server.createContext("/", this::route);
        server.setExecutor(Executors.newFixedThreadPool(8));
    }

    public void start() { server.start(); }

    public void stop() { server.stop(0); }

    public int port() { return server.getAddress().getPort(); }

    public static void main(String[] args) throws IOException {
        int port = Integer.parseInt(System.getenv().getOrDefault("PORT", "8081"));
        PaymentsServer s = new PaymentsServer(port, new Ledger());
        s.start();
        System.out.println("payments-svc listening on :" + s.port());
    }

    private void route(HttpExchange ex) throws IOException {
        String method = ex.getRequestMethod();
        String path = ex.getRequestURI().getPath();
        try {
            if (method.equals("GET") && path.equals("/health")) {
                send(ex, 200, Map.of("status", "UP"));
            } else if (method.equals("POST") && path.equals("/payments")) {
                postPayment(ex);
            } else if (method.equals("GET") && path.startsWith("/payments/")) {
                String id = path.substring("/payments/".length());
                var p = ledger.payment(id);
                if (p.isPresent()) send(ex, 200, p.get());
                else send(ex, 404, error("payment " + id + " not found"));
            } else if (method.equals("GET") && path.equals("/ledger")) {
                String loanId = queryParam(ex.getRequestURI(), "loanId");
                var body = new java.util.LinkedHashMap<String, Object>();
                body.put("entries", ledger.entries(loanId));
                if (loanId != null) body.put("totalRepaidMinor", ledger.totalRepaidMinor(loanId));
                body.put("balanced", ledger.trialBalance());
                send(ex, 200, body);
            } else if (method.equals("POST") && path.equals("/reconciliation")) {
                reconcile(ex);
            } else {
                send(ex, 404, error("no route for " + method + " " + path));
            }
        } catch (Ledger.LedgerException e) {
            send(ex, e.status, error(e.getMessage()));
        } catch (IllegalArgumentException | IOException e) {
            // Malformed JSON or wrong types: a client error, reported, never swallowed.
            send(ex, 400, error("bad request: " + e.getMessage()));
        } catch (RuntimeException e) {
            e.printStackTrace();
            send(ex, 500, error("internal error"));
        }
    }

    private void postPayment(HttpExchange ex) throws IOException {
        JsonNode in = JSON.readTree(ex.getRequestBody());
        if (in == null || !in.hasNonNull("amountMinor") || !in.get("amountMinor").canConvertToLong()) {
            throw new IllegalArgumentException("amountMinor (integer) is required");
        }
        var result = ledger.postPayment(text(in, "loanId"), in.get("amountMinor").asLong(), text(in, "reference"));
        send(ex, result.created() ? 201 : 200, Map.of("payment", result.payment(), "entries", result.entries()));
    }

    private void reconcile(HttpExchange ex) throws IOException {
        JsonNode in = JSON.readTree(ex.getRequestBody());
        if (in == null || !in.path("statement").isArray()) {
            throw new IllegalArgumentException("statement array is required");
        }
        List<Ledger.StatementLine> lines = new ArrayList<>();
        for (JsonNode n : in.get("statement")) {
            lines.add(new Ledger.StatementLine(text(n, "reference"), n.path("amountMinor").asLong()));
        }
        send(ex, 200, ledger.reconcile(lines));
    }

    private static String text(JsonNode n, String field) {
        return n.hasNonNull(field) ? n.get(field).asText() : null;
    }

    private static String queryParam(URI uri, String name) {
        String q = uri.getQuery();
        if (q == null) return null;
        for (String pair : q.split("&")) {
            String[] kv = pair.split("=", 2);
            if (kv[0].equals(name) && kv.length == 2) return java.net.URLDecoder.decode(kv[1], StandardCharsets.UTF_8);
        }
        return null;
    }

    private static Map<String, String> error(String message) {
        return Map.of("error", message);
    }

    private static void send(HttpExchange ex, int status, Object body) throws IOException {
        byte[] bytes = JSON.writeValueAsBytes(body);
        ex.getResponseHeaders().set("Content-Type", "application/json");
        ex.getResponseHeaders().set("Access-Control-Allow-Origin", "*");
        ex.sendResponseHeaders(status, bytes.length);
        try (OutputStream os = ex.getResponseBody()) {
            os.write(bytes);
        }
    }
}
