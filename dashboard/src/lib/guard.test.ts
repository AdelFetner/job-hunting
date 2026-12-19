import { describe, expect, it } from "vitest";
import { SECURITY_HEADERS, decide, parseHost } from "./guard";

const GOOD_HOSTS = [
  "127.0.0.1",
  "127.0.0.1:4310",
  "127.0.0.1:4311",
  "127.0.0.1:4312",
  "localhost",
  "localhost:4310",
  "[::1]",
  "[::1]:4310",
  "[::1]:4312",
  "LOCALHOST:4310", // host names are case-insensitive
  "Localhost",
  "localhost.", // a trailing dot names the same host
  "localhost.:4310",
  "127.0.0.1.:4310",
];

const BAD_HOSTS: Array<[string, string | null]> = [
  ["a foreign name", "evil.example"],
  ["a foreign name with the port of the dashboard", "evil.example:4312"],
  ["localhost as a prefix of a foreign name", "localhost.evil.example"],
  ["localhost as a prefix of a foreign name with a port", "localhost.evil.example:4310"],
  ["the loopback address as a prefix of a foreign name", "127.0.0.1.evil.example"],
  ["the loopback address as a prefix of a foreign name with a port", "127.0.0.1.evil.example:4310"],
  ["localhost as a suffix", "evillocalhost"],
  ["a subdomain of localhost", "evil.localhost"],
  ["userinfo before the allowed host", "evil.example@127.0.0.1"],
  ["userinfo before the allowed host and port", "evil.example@localhost:4310"],
  ["userinfo that looks like a host and port", "127.0.0.1:4310@evil.example"],
  ["userinfo with a password", "user:pass@127.0.0.1"],
  ["a path after the host", "127.0.0.1/evil.example"],
  ["a query after the host", "localhost?.evil.example"],
  ["a fragment after the host", "localhost#.evil.example"],
  ["a backslash", "localhost\\@evil.example"],
  ["whitespace inside", "local host"],
  ["a second host in the same value", "localhost, evil.example"],
  ["a space before a second host", "localhost evil.example"],
  ["a port that is not a number", "localhost:abc"],
  ["a port with letters after digits", "localhost:4310x"],
  ["an empty port", "localhost:"],
  ["a port too large", "localhost:65536"],
  ["a port with a sign", "localhost:+4310"],
  ["two ports", "localhost:4310:4310"],
  ["another loopback address", "127.0.0.2"],
  ["another loopback address with a port", "127.0.0.2:4310"],
  ["the unspecified address", "0.0.0.0"],
  ["the unspecified address with a port", "0.0.0.0:4310"],
  ["an IPv6 address that is not the loopback one", "[::2]"],
  ["the long form of the IPv6 loopback", "[0:0:0:0:0:0:0:1]"],
  ["an unbracketed IPv6 loopback", "::1"],
  ["IPv6 with a foreign tail", "[::1].evil.example"],
  ["IPv6 with a foreign tail and a port", "[::1].evil.example:4310"],
  ["IPv6 with no closing bracket", "[::1"],
  ["IPv6 with a bracket in the middle", "[::1]]"],
  ["a decimal spelling of the loopback address", "2130706433"],
  ["an empty value", ""],
  ["only spaces", "   "],
  ["no Host header at all", null],
  ["a lone dot", "."],
  ["a double trailing dot", "localhost.."],
];

describe("parseHost", () => {
  it("splits the name from the port, lower-cases it and drops one trailing dot", () => {
    expect(parseHost("LocalHost:4310")).toEqual({ hostname: "localhost", port: "4310" });
    expect(parseHost("127.0.0.1")).toEqual({ hostname: "127.0.0.1", port: null });
    expect(parseHost("[::1]:4312")).toEqual({ hostname: "[::1]", port: "4312" });
    expect(parseHost("localhost.:80")).toEqual({ hostname: "localhost", port: "80" });
  });

  it("returns null for anything that is not a plain host with an optional numeric port", () => {
    expect(parseHost(null)).toBeNull();
    expect(parseHost("")).toBeNull();
    expect(parseHost("a@b")).toBeNull();
    expect(parseHost("a/b")).toBeNull();
    expect(parseHost("a b")).toBeNull();
    expect(parseHost("host:")).toBeNull();
    expect(parseHost("host:99999")).toBeNull();
  });
});

describe("decide: the Host allowlist", () => {
  it.each(GOOD_HOSTS)("lets %s through on a GET", (host) => {
    expect(decide({ host, method: "GET" }).kind).toBe("pass");
  });

  it.each(BAD_HOSTS)("answers 421 for %s", (_label, host) => {
    const verdict = decide({ host, method: "GET" });
    expect(verdict.kind).toBe("respond");
    if (verdict.kind === "respond") {
      expect(verdict.status).toBe(421);
      expect(verdict.body).toBe("Misdirected Request");
    }
  });

  it("checks the Host before the method: a foreign host gets 421 even for POST and OPTIONS", () => {
    for (const method of ["GET", "POST", "OPTIONS", "DELETE", "HEAD"]) {
      const verdict = decide({ host: "evil.example:4312", method });
      expect(verdict.kind === "respond" && verdict.status).toBe(421);
    }
  });
});

describe("decide: DASHBOARD_ALLOWED_HOSTS", () => {
  const extra = " phone.tailnet.example , Laptop.Home.Example., [fd00::5] ,, ";

  it("adds exact host names, with any port, trimmed and lower-cased", () => {
    for (const host of ["phone.tailnet.example", "phone.tailnet.example:4310", "LAPTOP.home.example:8080", "[fd00::5]:4310"]) {
      expect(decide({ host, method: "GET", extraHosts: extra }).kind).toBe("pass");
    }
  });

  it("does not match by prefix, suffix or subdomain", () => {
    for (const host of ["tailnet.example", "x.phone.tailnet.example", "phone.tailnet.example.evil.example", "phone.tailnet.examples"]) {
      expect(decide({ host, method: "GET", extraHosts: extra }).kind).toBe("respond");
    }
  });

  it("keeps the loopback names allowed", () => {
    expect(decide({ host: "localhost:4310", method: "GET", extraHosts: extra }).kind).toBe("pass");
  });

  it("ignores entries that are not plain host names (no wildcards, no ports, no urls)", () => {
    const junk = "*, *.example, evil.example:4310, http://evil.example, evil.example/x, a@b";
    for (const host of ["evil.example", "evil.example:4310", "anything.example", "*", "b"]) {
      expect(decide({ host, method: "GET", extraHosts: junk }).kind).toBe("respond");
    }
  });

  it("changes nothing when unset or empty", () => {
    for (const value of [undefined, "", "  ", ","]) {
      expect(decide({ host: "evil.example", method: "GET", extraHosts: value }).kind).toBe("respond");
      expect(decide({ host: "127.0.0.1:4310", method: "GET", extraHosts: value }).kind).toBe("pass");
    }
  });
});

describe("decide: methods", () => {
  it.each(["GET", "HEAD"])("passes %s on an allowed host", (method) => {
    expect(decide({ host: "127.0.0.1:4310", method }).kind).toBe("pass");
  });

  it.each(["POST", "PUT", "PATCH", "DELETE", "PROPFIND"])("answers 405 with Allow for %s", (method) => {
    const verdict = decide({ host: "127.0.0.1:4310", method });
    expect(verdict.kind).toBe("respond");
    if (verdict.kind === "respond") {
      expect(verdict.status).toBe(405);
      expect(verdict.headers.Allow).toBe("GET, HEAD, OPTIONS");
      expect(verdict.body).toBe("Method Not Allowed");
    }
  });

  it("answers OPTIONS with 204, an empty body, Allow, and no CORS header", () => {
    const verdict = decide({ host: "localhost:4311", method: "OPTIONS" });
    expect(verdict.kind).toBe("respond");
    if (verdict.kind === "respond") {
      expect(verdict.status).toBe(204);
      expect(verdict.body).toBeNull();
      expect(verdict.headers.Allow).toBe("GET, HEAD, OPTIONS");
      const names = Object.keys(verdict.headers).map((key) => key.toLowerCase());
      expect(names.filter((name) => name.startsWith("access-control-"))).toEqual([]);
    }
  });
});

describe("decide: security headers", () => {
  it("are on a pass, a 421, a 405 and a 204", () => {
    const verdicts = [
      decide({ host: "127.0.0.1:4310", method: "GET" }),
      decide({ host: "evil.example", method: "GET" }),
      decide({ host: "127.0.0.1:4310", method: "POST" }),
      decide({ host: "127.0.0.1:4310", method: "OPTIONS" }),
    ];
    for (const verdict of verdicts) {
      expect(verdict.headers).toMatchObject(SECURITY_HEADERS);
    }
  });
});
