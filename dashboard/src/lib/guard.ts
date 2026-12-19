// The request gate of the dashboard, kept free of Next so it is unit tested without a server. `src/proxy.ts` is the
// thin glue that feeds it the Host header and the method and turns the answer into a response.
//
// Three rules, in this order:
//   1. Host: only 127.0.0.1, localhost and [::1] (any port) plus the names in DASHBOARD_ALLOWED_HOSTS. A DNS
//      rebinding page reaches this server under its own name, so the name is what gives it away (421).
//   2. Method: GET and HEAD pass; OPTIONS answers 204 with no CORS headers; anything else is 405 with Allow.
//   3. Security headers on every answer that comes through here, the ones produced here and the ones of the pages and routes it lets through.

export const ALLOWED_METHODS = ["GET", "HEAD", "OPTIONS"] as const;

const ALLOW = ALLOWED_METHODS.join(", ");

// Only frame-ancestors: the page has no HTML sink and no third-party origin, so a full policy would add inline-script
// handling (nonces) for no gain. This directive is the one that stops another site from framing the dashboard.
export const SECURITY_HEADERS: Readonly<Record<string, string>> = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
  "Content-Security-Policy": "frame-ancestors 'none'",
};

const LOOPBACK_HOSTNAMES: readonly string[] = ["127.0.0.1", "localhost", "[::1]"];

// A bracketed IPv6 literal or a plain name (letters, digits, dot, hyphen, underscore), then an optional numeric port.
// No userinfo, path, query, fragment, space or backslash can match, so none of them can smuggle a name past the check.
const HOST_SHAPE = /^(\[[0-9a-f:.]+\]|[a-z0-9][a-z0-9._-]*)(?::(\d{1,5}))?$/i;

export type ParsedHost = { hostname: string; port: string | null };

/** `host[:port]` as a Host header carries it, or null when the value is anything else. The name is lower-cased and loses one trailing dot. */
export function parseHost(value: string | null | undefined): ParsedHost | null {
  if (!value) return null;
  const match = HOST_SHAPE.exec(value);
  if (!match) return null;
  let hostname = match[1].toLowerCase();
  const port = match[2] ?? null;
  if (port !== null && Number(port) > 65535) return null;
  if (hostname.endsWith(".")) hostname = hostname.slice(0, -1);
  if (hostname === "" || hostname.endsWith(".")) return null;
  return { hostname, port };
}

// The env var is read on each request but parsed only when its text changes.
let parsedFor: string | undefined;
let parsedExtra: ReadonlySet<string> = new Set();

function extraHostnames(raw: string | undefined): ReadonlySet<string> {
  if (raw === parsedFor) return parsedExtra;
  const names = new Set<string>();
  for (const entry of (raw ?? "").split(",")) {
    const parsed = parseHost(entry.trim());
    if (parsed && parsed.port === null) names.add(parsed.hostname); // exact names only: a port, a wildcard or a url is not an entry
  }
  parsedFor = raw;
  parsedExtra = names;
  return names;
}

export type Verdict =
  | { kind: "pass"; headers: Readonly<Record<string, string>> }
  | { kind: "respond"; status: 204 | 405 | 421; body: string | null; headers: Readonly<Record<string, string>> };

export type GateInput = {
  /** The Host header, null when absent. */
  host: string | null;
  method: string;
  /** DASHBOARD_ALLOWED_HOSTS: comma separated host names. */
  extraHosts?: string;
};

export function decide({ host, method, extraHosts }: GateInput): Verdict {
  const parsed = parseHost(host);
  if (!parsed || !(LOOPBACK_HOSTNAMES.includes(parsed.hostname) || extraHostnames(extraHosts).has(parsed.hostname))) {
    return { kind: "respond", status: 421, body: "Misdirected Request", headers: { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8" } };
  }
  if (method === "GET" || method === "HEAD") return { kind: "pass", headers: SECURITY_HEADERS };
  if (method === "OPTIONS") return { kind: "respond", status: 204, body: null, headers: { ...SECURITY_HEADERS, Allow: ALLOW } };
  return {
    kind: "respond",
    status: 405,
    body: "Method Not Allowed",
    headers: { ...SECURITY_HEADERS, Allow: ALLOW, "Content-Type": "text/plain; charset=utf-8" },
  };
}
