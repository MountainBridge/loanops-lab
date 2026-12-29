/**
 * Thin HTTP client for the two LoanOps services.
 *
 * Every call returns a discriminated union instead of throwing, so the tool layer can turn a
 * failure into an MCP `isError` result with enough detail for the model to decide what to do next
 * (retry? fix the input? tell the human the service is down?). Errors are never swallowed.
 */

export type ServiceName = "origination-svc" | "payments-svc";

export type ErrorCategory =
  | "validation" // 400 / 422: the input is wrong; retrying the same call will fail again
  | "not_found" // 404
  | "conflict" // 409: e.g. payment reference reused with different details
  | "server" // 5xx: the service broke; maybe retry once, then report
  | "unreachable"; // connection refused / timeout: the service is not running

export interface ServiceError {
  service: ServiceName;
  method: string;
  path: string;
  status: number | null;
  category: ErrorCategory;
  retryable: boolean;
  detail: unknown;
}

export type CallResult<T = unknown> =
  | { ok: true; status: number; body: T }
  | { ok: false; error: ServiceError };

export interface ServiceConfig {
  originationUrl: string;
  paymentsUrl: string;
  timeoutMs: number;
}

export function configFromEnv(env: NodeJS.ProcessEnv = process.env): ServiceConfig {
  return {
    originationUrl: (env.ORIGINATION_URL ?? "http://localhost:8000").replace(/\/$/, ""),
    paymentsUrl: (env.PAYMENTS_URL ?? "http://localhost:8081").replace(/\/$/, ""),
    timeoutMs: Number(env.LOANOPS_HTTP_TIMEOUT_MS ?? 5000),
  };
}

function categorise(status: number): ErrorCategory {
  if (status === 404) return "not_found";
  if (status === 409) return "conflict";
  if (status >= 500) return "server";
  return "validation";
}

export async function callService<T = unknown>(
  cfg: ServiceConfig,
  service: ServiceName,
  method: "GET" | "POST",
  path: string,
  body?: unknown,
): Promise<CallResult<T>> {
  const base = service === "origination-svc" ? cfg.originationUrl : cfg.paymentsUrl;
  let res: Response;
  try {
    res = await fetch(base + path, {
      method,
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(cfg.timeoutMs),
    });
  } catch (e) {
    const cause = e instanceof Error ? (e.cause instanceof Error ? e.cause.message : e.message) : String(e);
    return {
      ok: false,
      error: {
        service, method, path, status: null, category: "unreachable", retryable: true,
        detail: `${service} not reachable at ${base} (${cause}). Is it running? Try \`make stack-start\`.`,
      },
    };
  }

  const text = await res.text();
  let parsed: unknown = text;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    /* non-JSON body: keep the raw text so the caller still sees it */
  }

  if (!res.ok) {
    const category = categorise(res.status);
    return {
      ok: false,
      error: { service, method, path, status: res.status, category, retryable: category === "server", detail: parsed },
    };
  }
  return { ok: true, status: res.status, body: parsed as T };
}
