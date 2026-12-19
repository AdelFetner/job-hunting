import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { STATE_SERVICE_KEY } from "../../lib/service";
import type { DashboardState } from "../../lib/state";

// The route modules are imported inside each test on purpose: `vi.resetModules()` in `beforeEach` gives every test
// fresh route modules that read the environment set for that test. The process-wide service lives on `globalThis`,
// so `beforeEach` drops it too.
const loadRoute = { state: () => import("./state/route"), events: () => import("./events/route") };

const TOKEN = "ROUTE-TOKEN-".concat("k9Z".repeat(12));
const LIB_FIXTURES = join(import.meta.dirname, "..", "..", "lib", "__fixtures__");

let tmp = "";
beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "dashboard-routes-"));
  const fixtures = join(tmp, "fixtures");
  mkdirSync(fixtures);
  for (const [from, to] of [["sheet-jobs.json", "jobs.json"], ["sheet-queue.json", "queue.json"], ["sheet-control.json", "control.json"]]) {
    copyFileSync(join(LIB_FIXTURES, from), join(fixtures, to));
  }
  writeFileSync(join(tmp, "jobs.json"), JSON.stringify({ url: "https://script.google.com/macros/s/AKfycbxTEST/exec", token: TOKEN }), "utf8");
  mkdirSync(join(tmp, "data", "send"), { recursive: true });
  writeFileSync(
    join(tmp, "data", "send", "log.jsonl"),
    `${JSON.stringify({ ts: "2026-11-27T10:00:00", id: "abc123", kind: "sent", reason: "", detail: "" })}\n`,
    "utf8",
  );
  vi.stubEnv("JOBS_DATA_DIR", join(tmp, "data"));
  vi.stubEnv("JOBS_CONFIG", join(tmp, "jobs.json"));
  vi.stubEnv("DASHBOARD_FIXTURES", join(tmp, "fixtures"));
  vi.spyOn(console, "warn").mockImplementation(() => {});
  Reflect.deleteProperty(globalThis, STATE_SERVICE_KEY); // each test gets its own service, so no Sheet data carries over
  vi.resetModules();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  rmSync(tmp, { recursive: true, force: true });
});

describe("the route modules are read-only", () => {
  it.each(["state", "events"] as const)("/api/%s exports GET and nothing that writes", async (name) => {
    const route: Record<string, unknown> = await loadRoute[name]();
    expect(typeof route.GET).toBe("function");
    expect(route.dynamic).toBe("force-dynamic");
    for (const method of ["POST", "PUT", "PATCH", "DELETE"]) expect(route[method]).toBeUndefined();
    expect(Object.keys(route).sort()).toEqual(["GET", "dynamic"]);
  });
});

describe("GET /api/state", () => {
  it("answers 200 JSON that is never cached, with the state", async () => {
    const { GET } = await loadRoute.state();
    const response = await GET();

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toMatch(/^application\/json/);
    expect(response.headers.get("cache-control")).toBe("no-store");
    const state: DashboardState = await response.json();
    expect(state.sheet).toMatchObject({ ok: true, error: null });
    expect(state.recent.map((e) => e.text)).toEqual(["Sent abc123"]);
    expect(state.best.length).toBeGreaterThan(0);
  });

  it("keeps one Sheet service for the process: the fixtures warning is printed once for any number of requests", async () => {
    const { GET } = await loadRoute.state();
    await GET();
    await GET();
    expect(console.warn).toHaveBeenCalledTimes(1);
    expect(console.warn).toHaveBeenCalledWith("dashboard: serving fixtures, not live data");
  });

  it("answers 200 with sheet.ok false and no token when the Sheet fails", async () => {
    vi.stubEnv("DASHBOARD_FIXTURES", "");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw Object.assign(new Error(`connect failed for ${TOKEN}`), { code: "ECONNREFUSED" });
      }),
    );
    const { GET } = await loadRoute.state();
    const response = await GET();
    const body = await response.text();

    expect(response.status).toBe(200);
    expect(body).not.toContain(TOKEN);
    expect(JSON.parse(body).sheet).toMatchObject({ ok: false, error: "network error (ECONNREFUSED)" });
  });
});

describe("GET /api/events", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  it("answers an event stream that starts with the backlog and ends, with its timers cleared, when the request aborts", async () => {
    const { GET } = await loadRoute.events();
    const controller = new AbortController();
    const response = await GET(new Request("http://127.0.0.1:4310/api/events", { signal: controller.signal }));

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/event-stream; charset=utf-8");
    expect(response.headers.get("cache-control")).toBe("no-store, no-transform");
    const reader = response.body!.getReader();
    const first = new TextDecoder().decode((await reader.read()).value);
    expect(first.startsWith("event: backlog\ndata: [")).toBe(true);
    expect(first).toContain("Sent abc123");
    expect(vi.getTimerCount()).toBeGreaterThan(0);

    controller.abort();
    expect((await reader.read()).done).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("answers HEAD with the headers and no stream, so nothing polls for a client that never reads", async () => {
    const { GET } = await loadRoute.events();
    const response = await GET(new Request("http://127.0.0.1:4310/api/events", { method: "HEAD" }));

    expect(response.headers.get("content-type")).toBe("text/event-stream; charset=utf-8");
    expect(response.body).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });
});
