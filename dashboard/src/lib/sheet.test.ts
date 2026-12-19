import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createSheetClient, sheetTabsFromConfig, sheetUrlFromConfig } from "./sheet";
import type { Job } from "./types";

const TOKEN = "T".repeat(48);
const SHEET_URL = "https://script.google.com/macros/s/AKfycbxTEST/exec";
const FIXTURES = join(import.meta.dirname, "__fixtures__");

let tmp = "";
beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "dashboard-sheet-"));
});
afterEach(() => {
  rmSync(tmp, { recursive: true, force: true });
});

function writeConfig(content: string | object = { url: SHEET_URL, token: TOKEN }, name = "jobs.json"): string {
  const path = join(tmp, name);
  writeFileSync(path, typeof content === "string" ? content : JSON.stringify(content), "utf8");
  return path;
}

function fixture(name: string): string {
  return join(FIXTURES, name);
}

function answer(body: unknown, init?: ResponseInit): Response {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), init);
}

interface Call {
  url: string;
  init: RequestInit;
  body: { token: string; action: string };
}
type Respond = (action: string, call: Call) => Response | Promise<Response>;

/** A fake web app. `respond` can be swapped between calls; `calls` records every request. */
function webApp(respond?: Respond) {
  const app = {
    calls: [] as Call[],
    respond: respond ?? ((action: string): Response => {
      const file = { list: "sheet-jobs.json", queue_list: "sheet-queue.json", control_get: "sheet-control.json" }[action] ?? "missing";
      return answer(JSON.parse(readFileSync(fixture(file), "utf8")));
    }),
    fetchImpl: undefined as unknown as typeof fetch,
  };
  app.fetchImpl = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
    const call: Call = { url: String(input), init: init ?? {}, body: JSON.parse(String(init?.body)) };
    app.calls.push(call);
    return app.respond(call.body.action, call);
  }) as unknown as typeof fetch;
  return app;
}

function clock(start = 1_700_000_000_000) {
  let t = start;
  return {
    now: () => t,
    advance: (ms: number) => {
      t += ms;
    },
  };
}

describe("the request", () => {
  it("posts {token, action} as JSON to the url in the config, following the Apps Script redirect", async () => {
    const app = webApp();
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl });
    await Promise.all([sheet.jobs(), sheet.queue(), sheet.control()]);

    expect(app.calls.map((c) => c.body.action).sort()).toEqual(["control_get", "list", "queue_list"]);
    for (const call of app.calls) {
      expect(call.url).toBe(SHEET_URL);
      expect(call.init.method).toBe("POST");
      expect(new Headers(call.init.headers).get("content-type")).toBe("application/json");
      expect(call.init.redirect).toBe("follow");
      expect(Object.keys(call.body).sort()).toEqual(["action", "token"]);
      expect(call.body.token).toBe(TOKEN);
    }
  });

  it("reads the config again on every request, so a rotated token needs no restart", async () => {
    const config = writeConfig();
    const app = webApp();
    const time = clock();
    const sheet = createSheetClient({ configPath: config, fetchImpl: app.fetchImpl, now: time.now });
    await sheet.jobs();
    writeConfig({ url: SHEET_URL, token: "N".repeat(48) });
    time.advance(20_000);
    await sheet.jobs();
    expect(app.calls.map((c) => c.body.token)).toEqual([TOKEN, "N".repeat(48)]);
  });
});

describe("converting the answers", () => {
  it("keeps only the Job columns as text, fills missing ones with an empty string and drops rows that are not objects", async () => {
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: webApp().fetchImpl });
    const { data, error } = await sheet.jobs();
    expect(error).toBeNull();
    expect(data).toHaveLength(3);
    expect(data?.[0]).toEqual<Job>({
      id: "a1b2c3d4e5",
      tier: "top",
      rank: "94",
      url: "https://boards.example.test/acme/1",
      company: "Acme",
      title: "Senior Platform Engineer",
      location: "Remote, LATAM",
      status: "triaged",
      score: "4.6",
      decision: "apply",
      posted: "2026-11-20",
      notes: "triage PASS 4.6: strong fit",
    });
    expect(data?.[1]).toEqual<Job>({
      id: "f6a7b8c9d0",
      tier: "high",
      rank: "81",
      url: "https://boards.example.test/globex/7",
      company: "Globex",
      title: "Backend Engineer",
      location: "",
      status: "found",
      score: "4.2",
      decision: "",
      posted: "",
      notes: "",
    });
  });

  it("passes untrusted text through untouched (escaping is the renderer's job)", async () => {
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: webApp().fetchImpl });
    const { data } = await sheet.jobs();
    expect(data?.[2].title).toBe("<script>alert('x')</script> Staff Engineer");
  });

  it("reads a tier case-insensitively and turns anything outside the known tiers into an empty tier", async () => {
    const app = webApp(() => answer({ ok: true, jobs: [{ id: "a", tier: " Top " }, { id: "b", tier: "ignore" }, { id: "c", tier: "bogus" }, { id: "d" }] }));
    const { data } = await createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl }).jobs();
    expect(data?.map((j) => j.tier)).toEqual(["top", "ignore", "", ""]);
  });

  it("converts the queue to QueueRow with every column present", async () => {
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: webApp().fetchImpl });
    const { data, error } = await sheet.queue();
    expect(error).toBeNull();
    expect(data).toEqual([
      {
        ts: "2026-11-27T10:15:00-03:00",
        id: "a1b2c3d4e5",
        company: "Acme",
        title: "Senior Platform Engineer",
        url: "https://boards.example.test/acme/1",
        reason: "unknown required field",
        detail: "Field: Why do you want to work at Acme?",
        options: "",
        decision: "",
        row: 2,
      },
      {
        ts: "2026-11-27T10:40:00-03:00",
        id: "f6a7b8c9d0",
        company: "Globex",
        title: "Backend Engineer",
        url: "",
        reason: "captcha",
        detail: "",
        options: "",
        decision: "",
        row: 3,
      },
    ]);
  });

  it("numbers each queue row as the tab does, counting rows it could not read", async () => {
    const sheet = createSheetClient({
      configPath: writeConfig(),
      fetchImpl: webApp(() => answer({ ok: true, queue: [{ id: "a" }, "junk", { id: "c" }] })).fetchImpl,
    });
    const { data } = await sheet.queue();
    expect(data?.map((row) => [row.id, row.row])).toEqual([["a", 2], ["c", 4]]);
  });

  it("converts control to the four numbers, the flag and the window, and keeps no raw map", async () => {
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: webApp().fetchImpl });
    const { data, error } = await sheet.control();
    expect(error).toBeNull();
    expect(data).toEqual({
      enabled: false,
      capLow: 25,
      capMid: 15,
      perHour: 6,
      window: "09:00 a 20:00",
    });
  });

  async function controlFor(control: Record<string, unknown>) {
    const app = webApp(() => answer({ ok: true, control }));
    return (await createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl }).control()).data!;
  }

  it("opens the gate only with the text yes, whatever its case or spaces", async () => {
    for (const [value, expected] of [["yes", true], [" YES ", true], ["Yes", true], ["no", false], ["", false], ["si", false], ["yes please", false], ["true", false], [true, false], [1, false]] as const) {
      expect((await controlFor({ enabled: value })).enabled, String(value)).toBe(expected);
    }
    expect((await controlFor({})).enabled).toBe(false);
  });

  it("reads the numbers like the server and gives 0 to anything unreadable, which closes the gate", async () => {
    expect(await controlFor({ cap_low: " 40 ", cap_mid: 7, per_hour: "12" })).toMatchObject({ capLow: 40, capMid: 7, perHour: 12 });
    for (const bad of ["abc", "", "-1", "2.5", "1e2", "12abc", "99999", null, {}, [3]]) {
      expect(await controlFor({ cap_low: bad, cap_mid: bad }), JSON.stringify(bad)).toMatchObject({ capLow: 0, capMid: 0 });
    }
    expect((await controlFor({ per_hour: "1000000" })).perHour).toBe(0);
    expect(await controlFor({})).toEqual({ enabled: false, capLow: 0, capMid: 0, perHour: 0, window: "" });
  });
});

describe("the cache", () => {
  it("answers a second call inside the TTL from memory and asks again after it", async () => {
    const app = webApp();
    const time = clock();
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: time.now });

    const first = await sheet.jobs();
    time.advance(19_999);
    const second = await sheet.jobs();
    expect(app.calls).toHaveLength(1);
    expect(second).toEqual({ data: first.data, fetchedAt: first.fetchedAt, error: null });

    time.advance(1);
    const third = await sheet.jobs();
    expect(app.calls).toHaveLength(2);
    expect(third.fetchedAt).toBe(time.now());
    expect(third.fetchedAt).toBeGreaterThan(first.fetchedAt!);
  });

  it("honours a custom ttlMs", async () => {
    const app = webApp();
    const time = clock();
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: time.now, ttlMs: 1_000 });
    await sheet.queue();
    time.advance(999);
    await sheet.queue();
    expect(app.calls).toHaveLength(1);
    time.advance(1);
    await sheet.queue();
    expect(app.calls).toHaveLength(2);
  });

  it("keeps jobs, queue and control in separate slots", async () => {
    const app = webApp();
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: clock().now });
    await sheet.jobs();
    await sheet.queue();
    await sheet.control();
    await sheet.jobs();
    await sheet.queue();
    await sheet.control();
    expect(app.calls.map((c) => c.body.action)).toEqual(["list", "queue_list", "control_get"]);
  });

  it("shares one request between simultaneous calls", async () => {
    let release: (response: Response) => void = () => {};
    const app = webApp(() => new Promise<Response>((resolve) => (release = resolve)));
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: clock().now });

    const pending = [sheet.jobs(), sheet.jobs(), sheet.jobs()];
    await Promise.resolve();
    release(answer({ ok: true, jobs: [{ id: "x" }] }));
    const results = await Promise.all(pending);

    expect(app.calls).toHaveLength(1);
    expect(results[1]).toBe(results[0]);
    expect(results[2]).toBe(results[0]);
    expect(results[0].data?.[0].id).toBe("x");
  });

  it("makes a new request once a shared one has finished and its data is stale", async () => {
    const app = webApp();
    const time = clock();
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: time.now });
    await Promise.all([sheet.jobs(), sheet.jobs()]);
    time.advance(20_000);
    await Promise.all([sheet.jobs(), sheet.jobs()]);
    expect(app.calls).toHaveLength(2);
  });
});

type Failure = { name: string; respond: Respond; expected: RegExp };
const hangUntilAborted: Respond = (_action, call) =>
  new Promise<Response>((_resolve, reject) => {
    call.init.signal?.addEventListener("abort", () => reject(new DOMException("This operation was aborted", "AbortError")));
  });
const FAILURES: Failure[] = [
  { name: "the request rejects", respond: () => Promise.reject(new TypeError(`fetch failed for ${TOKEN}`, { cause: Object.assign(new Error(`bad ${TOKEN}`), { code: "ENOTFOUND" }) })), expected: /network error \(ENOTFOUND\)/ },
  { name: "the request rejects with a message only", respond: () => Promise.reject(new Error(`boom ${TOKEN}`)), expected: /network error/ },
  { name: "the answer says ok false", respond: () => answer({ ok: false, error: "auth" }), expected: /auth/ },
  { name: "the answer says ok false and echoes the token", respond: () => answer({ ok: false, error: `bad token ${TOKEN}` }), expected: /refused/ },
  { name: "the answer is not JSON", respond: () => answer(`<html>Sign in ${TOKEN}</html>`), expected: /JSON/ },
  { name: "the answer is an HTTP error", respond: () => answer(`oops ${TOKEN}`, { status: 502 }), expected: /502/ },
  { name: "the answer has no list", respond: () => answer({ ok: true }), expected: /unexpected answer/ },
  { name: "the request times out and honours the abort signal", respond: hangUntilAborted, expected: /timed out/ },
  { name: "the request times out and ignores the abort signal", respond: () => new Promise<Response>(() => {}), expected: /timed out/ },
];

describe.each(FAILURES)("when $name", ({ respond, expected }) => {
  const options = { timeoutMs: 25 };
  const actions = ["jobs", "queue", "control"] as const;
  const good = { jobs: [{ id: "good" }], queue: [{ id: "good" }], control: { enabled: "no" } };

  it.each(actions)("%s: gives the last good data with its old fetchedAt and an error without the token", async (action) => {
    const app = webApp(() => answer({ ok: true, ...good }));
    const time = clock();
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: time.now, ...options });
    const before = await sheet[action]();
    expect(before.error).toBeNull();

    app.respond = respond;
    time.advance(60_000);
    const after = await sheet[action]();

    expect(after.data).toEqual(before.data);
    expect(after.fetchedAt).toBe(before.fetchedAt);
    expect(after.error).toMatch(expected);
    expect(JSON.stringify(after)).not.toContain(TOKEN);
  });

  it("gives null data and an error without the token when nothing was fetched before", async () => {
    const app = webApp(respond);
    const result = await createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: clock().now, ...options }).jobs();
    expect(result).toEqual({ data: null, fetchedAt: null, error: expect.stringMatching(expected) });
    expect(JSON.stringify(result)).not.toContain(TOKEN);
  });

  it("asks again on the next call and recovers", async () => {
    const app = webApp(respond);
    const time = clock();
    const sheet = createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, now: time.now, ...options });
    expect((await sheet.jobs()).error).not.toBeNull();
    app.respond = () => answer({ ok: true, jobs: [{ id: "back" }] });
    const recovered = await sheet.jobs();
    expect(recovered.error).toBeNull();
    expect(recovered.data?.[0].id).toBe("back");
    expect(recovered.fetchedAt).toBe(time.now());
  });
});

describe("a token that comes back in a failure", () => {
  // Shorter than the 40 characters the server's code is cut to, so only the token removal can hide it.
  const SHORT = "ABCDEFGHIJKLMNOPQRSTUVWXYZ123456";

  it("is removed from the error code the server answers", async () => {
    const app = webApp(() => answer({ ok: false, error: `bad ${SHORT}` }));
    const result = await createSheetClient({ configPath: writeConfig({ url: SHEET_URL, token: SHORT }), fetchImpl: app.fetchImpl }).jobs();
    expect(result.error).toMatch(/refused/);
    expect(JSON.stringify(result)).not.toContain(SHORT);
  });
});

describe("the timeout", () => {
  it("aborts the request after timeoutMs and defaults to 20 seconds", async () => {
    const app = webApp(hangUntilAborted);
    const started = Date.now();
    await createSheetClient({ configPath: writeConfig(), fetchImpl: app.fetchImpl, timeoutMs: 30 }).jobs();
    expect(Date.now() - started).toBeLessThan(5_000);
    expect(app.calls[0].init.signal?.aborted).toBe(true);

    vi.useFakeTimers();
    try {
      const slow = webApp(hangUntilAborted);
      const pending = createSheetClient({ configPath: writeConfig(), fetchImpl: slow.fetchImpl }).jobs();
      await vi.advanceTimersByTimeAsync(19_999);
      expect(slow.calls[0].init.signal?.aborted).toBe(false);
      await vi.advanceTimersByTimeAsync(1);
      expect((await pending).error).toMatch(/timed out/);
      expect(slow.calls[0].init.signal?.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("a bad config", () => {
  const CONTENT_MARKER = "do-not-print-this-fragment";
  const cases: [string, () => string][] = [
    ["a missing file", () => join(tmp, "nope.json")],
    ["invalid JSON that contains the token", () => writeConfig(`{"url": "${SHEET_URL}", "token": "${TOKEN}", "${CONTENT_MARKER}": `)],
    ["a JSON array", () => writeConfig(`["${TOKEN}", "${CONTENT_MARKER}"]`)],
    ["no url", () => writeConfig({ token: TOKEN, note: CONTENT_MARKER })],
    ["no token", () => writeConfig({ url: SHEET_URL, note: CONTENT_MARKER })],
    ["an empty token", () => writeConfig({ url: SHEET_URL, token: "", note: CONTENT_MARKER })],
    ["a token that is not text", () => writeConfig({ url: SHEET_URL, token: 12345, note: CONTENT_MARKER })],
  ];

  it.each(cases)("%s: an error that names the file and not its content, with no request", async (_name, make) => {
    const configPath = make();
    const app = webApp();
    const result = await createSheetClient({ configPath, fetchImpl: app.fetchImpl }).queue();
    expect(result.data).toBeNull();
    expect(result.error).toContain(configPath);
    expect(JSON.stringify(result)).not.toContain(TOKEN);
    expect(JSON.stringify(result)).not.toContain(CONTENT_MARKER);
    expect(app.calls).toHaveLength(0);
  });

  const GUARDED: [string, object][] = [
    ["a plain http url", { url: "http://script.google.com/macros/s/AKfycbxTEST/exec", token: TOKEN }],
    ["another host", { url: "https://script.google.com.evil.example/macros/s/AKfycbxTEST/exec", token: TOKEN }],
    ["a local url", { url: "http://127.0.0.1:4320/ok/exec", token: TOKEN }],
    ["a url that is not text", { url: 42, token: TOKEN }],
    ["a token of 31 characters", { url: SHEET_URL, token: "T".repeat(31) }],
  ];

  it.each(GUARDED)("%s: refused before any request, naming the file and not the url or the token", async (_name, config) => {
    const configPath = writeConfig(config);
    const app = webApp();
    const result = await createSheetClient({ configPath, fetchImpl: app.fetchImpl }).jobs();
    expect(result.data).toBeNull();
    expect(result.error).toContain(configPath);
    expect(result.error).toContain("script.google.com");
    expect(result.error).toContain("32");
    const shown = JSON.stringify(result);
    expect(shown).not.toContain("AKfycb");
    expect(shown).not.toContain("127.0.0.1");
    expect(shown).not.toContain("evil.example");
    expect(shown).not.toContain("T".repeat(31));
    expect(app.calls).toHaveLength(0);
  });

  it("accepts a script.google.com web app url and a token of exactly 32 characters", async () => {
    const app = webApp();
    const result = await createSheetClient({ configPath: writeConfig({ url: SHEET_URL, token: "T".repeat(32) }), fetchImpl: app.fetchImpl }).jobs();
    expect(result.error).toBeNull();
    expect(app.calls).toHaveLength(1);
  });

  it("keeps the last good data when the config goes bad later", async () => {
    const config = writeConfig();
    const app = webApp();
    const time = clock();
    const sheet = createSheetClient({ configPath: config, fetchImpl: app.fetchImpl, now: time.now });
    const before = await sheet.control();
    writeConfig("{ not json");
    time.advance(30_000);
    const after = await sheet.control();
    expect(after.data).toEqual(before.data);
    expect(after.fetchedAt).toBe(before.fetchedAt);
    expect(after.error).toContain(config);
  });
});

describe("with a fixtures folder", () => {
  function fixturesDir(files: Record<string, string> = { "jobs.json": "sheet-jobs.json", "queue.json": "sheet-queue.json", "control.json": "sheet-control.json" }): string {
    const dir = join(tmp, "fixtures");
    mkdirSync(dir, { recursive: true });
    for (const [name, source] of Object.entries(files)) copyFileSync(fixture(source), join(dir, name));
    return dir;
  }

  it("reads jobs.json, queue.json and control.json from it without the network or the config", async () => {
    const app = webApp();
    const sheet = createSheetClient({ configPath: join(tmp, "no-config.json"), fixturesDir: fixturesDir(), fetchImpl: app.fetchImpl, now: clock().now });
    const [jobs, queue, control] = await Promise.all([sheet.jobs(), sheet.queue(), sheet.control()]);

    expect(app.calls).toHaveLength(0);
    expect(jobs.error).toBeNull();
    expect(jobs.data?.map((j) => j.id)).toEqual(["a1b2c3d4e5", "f6a7b8c9d0", "0e1f2a3b4c"]);
    expect(queue.data?.map((q) => q.reason)).toEqual(["unknown required field", "captcha"]);
    expect(control.data).toMatchObject({ enabled: false, capLow: 25, capMid: 15, perHour: 6 });
    expect(jobs.fetchedAt).not.toBeNull();
  });

  it("reports a missing file as an error naming the file, per action", async () => {
    const dir = fixturesDir({ "jobs.json": "sheet-jobs.json" });
    const sheet = createSheetClient({ configPath: join(tmp, "no-config.json"), fixturesDir: dir });
    expect((await sheet.jobs()).error).toBeNull();
    const queue = await sheet.queue();
    expect(queue).toEqual({ data: null, fetchedAt: null, error: expect.stringContaining(join(dir, "queue.json")) });
  });

  it("reports a fixture that is not the API's shape as an error", async () => {
    const dir = fixturesDir();
    writeFileSync(join(dir, "queue.json"), "not json", "utf8");
    writeFileSync(join(dir, "control.json"), JSON.stringify({ ok: false, error: "auth" }), "utf8");
    const sheet = createSheetClient({ configPath: join(tmp, "no-config.json"), fixturesDir: dir });
    expect((await sheet.queue()).error).toMatch(/JSON/);
    expect((await sheet.control()).error).toMatch(/auth/);
  });

  it("treats an empty, null or missing fixturesDir as no fixtures", async () => {
    const app = webApp();
    for (const fixturesDir of ["", null, undefined]) {
      await createSheetClient({ configPath: writeConfig(), fixturesDir, fetchImpl: app.fetchImpl }).jobs();
    }
    expect(app.calls).toHaveLength(3);
  });
});

describe("sheetUrlFromConfig", () => {
  const SHEET = "https://docs.google.com/spreadsheets/d/1AbCdEf/edit";

  it("returns sheetUrl when it points at a Google spreadsheet", () => {
    expect(sheetUrlFromConfig(writeConfig({ url: SHEET_URL, token: TOKEN, sheetUrl: SHEET }))).toBe(SHEET);
  });

  it("returns null without the field or with a value that is not a Google spreadsheet link", () => {
    expect(sheetUrlFromConfig(writeConfig({ url: SHEET_URL, token: TOKEN }))).toBeNull();
    for (const bad of ["http://docs.google.com/spreadsheets/d/1", "https://evil.example.test/https://docs.google.com/spreadsheets/", "javascript:alert(1)", "", 7, null, [SHEET]]) {
      expect(sheetUrlFromConfig(writeConfig({ url: SHEET_URL, token: TOKEN, sheetUrl: bad })), JSON.stringify(bad)).toBeNull();
    }
  });

  it("never throws, whatever the file", () => {
    expect(sheetUrlFromConfig(join(tmp, "missing.json"))).toBeNull();
    expect(sheetUrlFromConfig(writeConfig("{ broken"))).toBeNull();
    expect(sheetUrlFromConfig(writeConfig("null"))).toBeNull();
    expect(sheetUrlFromConfig(writeConfig("[1]"))).toBeNull();
    expect(sheetUrlFromConfig(tmp)).toBeNull();
  });
});

describe("sheetTabsFromConfig", () => {
  it("reads the queue and control tab ids, as numbers or digit strings", () => {
    const path = writeConfig({ url: SHEET_URL, token: TOKEN, sheetTabs: { queue: 123456, control: "0" } });
    expect(sheetTabsFromConfig(path)).toEqual({ queue: 123456, control: 0 });
  });

  it("leaves out a missing or unusable tab id and never throws", () => {
    expect(sheetTabsFromConfig(writeConfig({ url: SHEET_URL, token: TOKEN }))).toEqual({ queue: null, control: null });
    for (const bad of [-1, 1.5, "12a", "", null, [], { gid: 1 }, "#gid=3"]) {
      expect(sheetTabsFromConfig(writeConfig({ sheetTabs: { queue: bad, control: 7 } })), JSON.stringify(bad)).toEqual({ queue: null, control: 7 });
    }
    expect(sheetTabsFromConfig(writeConfig({ sheetTabs: "queue" }))).toEqual({ queue: null, control: null });
    expect(sheetTabsFromConfig(join(tmp, "missing.json"))).toEqual({ queue: null, control: null });
    expect(sheetTabsFromConfig(writeConfig("{ broken"))).toEqual({ queue: null, control: null });
  });
});
