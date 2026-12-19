import { appendFileSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resolvePaths, type Paths } from "./paths";
import { createStateService, eventStream, getState, STATE_SERVICE_KEY } from "./service";
import type { DashboardState } from "./state";
import type { OpsEvent } from "./types";

const TOKEN = "SECRET-TOKEN-".concat("x7Q".repeat(12));
const SHEET_URL = "https://script.google.com/macros/s/AKfycbxTEST/exec";
const OPEN_SHEET = "https://docs.google.com/spreadsheets/d/TESTSHEET/edit";
const FIXTURES = join(import.meta.dirname, "__fixtures__");

let tmp = "";
let paths: Paths;
beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "dashboard-service-"));
  writeFileSync(join(tmp, "jobs.json"), JSON.stringify({ url: SHEET_URL, token: TOKEN, sheetUrl: OPEN_SHEET }), "utf8");
  paths = resolvePaths({ JOBS_DATA_DIR: join(tmp, "data"), JOBS_CONFIG: join(tmp, "jobs.json") }, tmp);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  rmSync(tmp, { recursive: true, force: true });
});

function put(rel: string, text: string): void {
  const file = join(tmp, "data", rel);
  mkdirSync(join(file, ".."), { recursive: true });
  writeFileSync(file, text, "utf8");
}
function append(rel: string, text: string): void {
  const file = join(tmp, "data", rel);
  mkdirSync(join(file, ".."), { recursive: true });
  appendFileSync(file, text, "utf8");
}

// Everything is anchored at one local instant so ordering across sources never depends on the machine's zone.
const BASE = new Date(2026, 10, 27, 10, 0, 0).getTime();
const at = (minutes: number): Date => new Date(BASE + minutes * 60_000);
const pad = (n: number): string => String(n).padStart(2, "0");
const localIso = (d: Date): string =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
const sendLine = (minute: number, id = `id${minute}`, kind = "sent"): string =>
  `${JSON.stringify({ ts: localIso(at(minute)), id, kind, reason: "", detail: "" })}\n`;
const scanLine = (minute: number): string =>
  `${JSON.stringify({ at: at(minute).toISOString(), dry_run: false, company: "", note: "", receipt: { found: 10, added: 2, errors: [] } })}\n`;
const runEventLine = (minute: number, kind: string, extra: object = {}): string =>
  `${JSON.stringify({ ts: at(minute).toISOString(), kind, ...extra })}\n`;
function putRunMeta(id: string, extra: object = {}): void {
  put(
    `runs/${id}/meta.json`,
    JSON.stringify({ id, type: "triage", started: at(0).toISOString(), total: 27, status: "running", done: 0, ok: 0, fail: 0, updated: at(0).toISOString(), note: "", ...extra }),
  );
}

function answer(body: unknown, init?: ResponseInit): Response {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), init);
}
const sample = (action: string): unknown => {
  const file = { list: "sheet-jobs.json", queue_list: "sheet-queue.json", control_get: "sheet-control.json" }[action] ?? "missing";
  return JSON.parse(readFileSync(join(FIXTURES, file), "utf8"));
};

type Respond = (action: string) => Response | Promise<Response>;
/** A fake web app: `respond` can be swapped between calls and `calls` records the action of every request. */
function webApp(respond: Respond = (action) => answer(sample(action))) {
  const app = {
    calls: [] as string[],
    respond,
    fetchImpl: undefined as unknown as typeof fetch,
  };
  app.fetchImpl = vi.fn(async (_input: string | URL | Request, init?: RequestInit) => {
    const body: { action: string } = JSON.parse(String(init?.body));
    const action = body.action;
    app.calls.push(action);
    return app.respond(action);
  }) as unknown as typeof fetch;
  return app;
}

function clock(start = BASE) {
  let t = start;
  return {
    now: () => t,
    advance: (ms: number) => {
      t += ms;
    },
  };
}

describe("getState", () => {
  it("builds the whole state from the Sheet answers and the local files", async () => {
    put("send/log.jsonl", sendLine(5, "abc123", "sent"));
    putRunMeta("2026-11-27-triage-1", { done: 3 });
    put("runs/2026-11-27-triage-1/events.jsonl", runEventLine(1, "start"));
    const app = webApp();
    const state = await getState({ paths, fetchImpl: app.fetchImpl, now: () => BASE + 30 * 60_000 });

    expect(state.sheet).toEqual({ ok: true, ageSeconds: 0, error: null });
    expect(state.control).toMatchObject({ enabled: false, capLow: 25, capMid: 15 });
    expect(state.funnel.found + state.funnel.triaged + state.funnel.validated + state.funnel.applied).toBeGreaterThan(0);
    expect(state.needsYou.length).toBeGreaterThan(0);
    expect(state.best.length).toBeGreaterThan(0);
    expect(state.today.sent).toBe(1);
    expect(state.wave).toMatchObject({ active: true, run: { id: "2026-11-27-triage-1" } });
    expect(state.recent.map((e) => e.text)).toContain("Sent abc123");
    expect(JSON.stringify(state)).not.toContain('"raw"'); // neither the Control's raw map nor a send log kind leaves the server
    expect(state.sheetUrl).toBe(OPEN_SHEET);
    expect(state.generatedAt).toBe(new Date(BASE + 30 * 60_000).toISOString());
    expect(app.calls.sort()).toEqual(["control_get", "list", "queue_list"]);
  });

  it("answers with the error sentence, the local data and sheet.ok false when the Sheet fails; it never throws", async () => {
    put("send/log.jsonl", sendLine(5, "abc123"));
    const app = webApp(() => answer("boom", { status: 500 }));
    const state = await getState({ paths, fetchImpl: app.fetchImpl, now: () => BASE });

    expect(state.sheet.ok).toBe(false);
    expect(state.sheet.error).toBe("the Sheet answered HTTP 500");
    expect(state.status.sentence).toMatch(/^Couldn't read the Sheet/);
    expect(state.status.level).toBe("watch");
    expect(state.control).toBeNull();
    expect(state.funnel).toEqual({ found: 0, triaged: 0, validated: 0, applied: 0, ignored: 0 });
    expect(state.recent.map((e) => e.text)).toContain("Sent abc123");
  });

  it("answers the empty state when the Sheet and the local read both fail", async () => {
    const app = webApp(() => {
      throw new Error("down");
    });
    const state = await getState({
      paths,
      fetchImpl: app.fetchImpl,
      now: () => BASE,
      readLocal: () => {
        throw new Error("disk gone");
      },
    });

    expect(state.sheet.ok).toBe(false);
    expect(state.status.sentence).toMatch(/^Couldn't read the Sheet/);
    expect(state.status.level).toBe("watch");
    expect(state.recent).toEqual([]);
    expect(state.wave).toBeNull();
    expect(state.needsYou).toEqual([]);
    expect(state.best).toEqual([]);
    expect(state.today).toEqual({ sent: 0, queued: 0, ignored: 0, unknown: 0 });
    expect(state.breaker).toEqual({ tripped: false, fails: 0 });
  });

  it("keeps the Sheet data when only the local read fails", async () => {
    const app = webApp();
    const state = await getState({
      paths,
      fetchImpl: app.fetchImpl,
      now: () => BASE,
      readLocal: () => {
        throw new Error("disk gone");
      },
    });
    expect(state.sheet.ok).toBe(true);
    expect(state.best.length).toBeGreaterThan(0);
    expect(state.recent).toEqual([]);
  });

  it("gives an empty local part when the data folder does not exist", async () => {
    const app = webApp();
    const state = await getState({ paths: { ...paths, dataDir: join(tmp, "nope"), runsDir: join(tmp, "nope", "runs"), sendDir: join(tmp, "nope", "send") }, fetchImpl: app.fetchImpl });
    expect(state.recent).toEqual([]);
    expect(state.wave).toBeNull();
    expect(state.sheet.ok).toBe(true);
  });

  it("makes one request per action even for two calls at the same time", async () => {
    const app = webApp();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl });
    await Promise.all([service.getState(), service.getState()]);
    expect(app.calls.sort()).toEqual(["control_get", "list", "queue_list"]);
  });
});

describe("no token in the state", () => {
  const serialized = async (respond: Respond): Promise<string> => {
    const app = webApp(respond);
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const out = JSON.stringify(await getState({ paths, fetchImpl: app.fetchImpl, now: () => BASE }));
    const printed = JSON.stringify([...log.mock.calls, ...warn.mock.calls]);
    expect(printed).not.toContain(TOKEN);
    return out;
  };

  it("when fetch rejects with an error that carries the token", async () => {
    const out = await serialized(() => {
      throw Object.assign(new Error(`request failed for ${TOKEN}`), { code: "ECONNRESET", cause: new Error(TOKEN) });
    });
    expect(out).not.toContain(TOKEN);
    expect(out).toContain("network error (ECONNRESET)");
  });

  it("when the Sheet answers an error body that echoes the token", async () => {
    expect(await serialized(() => answer({ ok: false, error: `bad token ${TOKEN}` }))).not.toContain(TOKEN);
    expect(await serialized(() => answer(`denied ${TOKEN}`, { status: 403 }))).not.toContain(TOKEN);
  });

  it("with good answers", async () => {
    expect(await serialized((action) => answer(sample(action)))).not.toContain(TOKEN);
  });
});

describe("a Sheet that is slow", () => {
  /** Reads that stay open until `release` answers them. */
  function heldApp() {
    const held = new Map<string, (r: Response) => void>();
    const app = webApp((action) => new Promise<Response>((resolve) => held.set(action, resolve)));
    return {
      app,
      release: (action: string, body: unknown = sample(action)) => held.get(action)?.(answer(body)),
      releaseAll: () => ["list", "queue_list", "control_get"].forEach((a) => held.get(a)?.(answer(sample(a)))),
    };
  }
  /** Only the deadline's timer is faked; the injected clock moves by hand. */
  const fakeTimeouts = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });

  it("waits at most 4 seconds, then answers without data and with a timeout text (nothing known yet)", async () => {
    fakeTimeouts();
    const { app, releaseAll } = heldApp();
    const time = clock();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: time.now });
    let state: DashboardState | null = null;
    const pending = service.getState().then((s) => (state = s));

    await vi.advanceTimersByTimeAsync(3999);
    expect(state).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    await pending;

    expect(state).not.toBeNull();
    expect(state!.sheet).toEqual({ ok: false, ageSeconds: null, error: "Sheet read timed out" });
    expect(state!.control).toBeNull();
    expect(state!.best).toEqual([]);
    expect(state!.status.sentence).toMatch(/^Couldn't read the Sheet/);
    expect(state!.status.level).toBe("watch");
    releaseAll();
  });

  it("answers the last good data with no error while a read is only slow, and the late answer updates the cache", async () => {
    fakeTimeouts();
    const { app, release, releaseAll } = heldApp();
    const time = clock();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: time.now, deadlineMs: 500 });

    const first = service.getState();
    releaseAll();
    const good = await first;
    expect(good.sheet.ok).toBe(true);
    const goodBest = good.best;
    expect(goodBest.length).toBeGreaterThan(0);

    time.advance(30_000); // past the 20 s cache: the next read goes to the Sheet and hangs
    const second = service.getState();
    await vi.advanceTimersByTimeAsync(500);
    const slow = await second;
    // Slow is not failed: the old data stands as it is, with its age, and the headline does not claim a failure.
    expect(slow.sheet).toEqual({ ok: true, ageSeconds: 30, error: null });
    expect(slow.best).toEqual(goodBest);
    expect(slow.control).toEqual(good.control);
    expect(slow.needsYou).toEqual(good.needsYou);
    expect(slow.status).toEqual(good.status);
    expect(slow.status.sentence).not.toMatch(/Couldn't read the Sheet/);

    // The read that was still in flight finishes by itself; the next call sees its data and no new request.
    const requests = app.calls.length;
    const emptyJobs = { ok: true, jobs: [] };
    release("list", emptyJobs);
    release("queue_list", { ok: true, queue: [] });
    release("control_get");
    await vi.advanceTimersByTimeAsync(0);
    const third = await service.getState();
    expect(third.sheet).toMatchObject({ ok: true, error: null });
    expect(third.best).toEqual([]);
    expect(third.needsYou).toEqual([]);
    expect(app.calls.length).toBe(requests);
  });

  it("keeps the timeout error for a source that has never answered, while the others show their data", async () => {
    fakeTimeouts();
    const { app, release } = heldApp();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: clock().now, deadlineMs: 500 });
    const pending = service.getState();
    release("list");
    release("control_get");
    await vi.advanceTimersByTimeAsync(500); // the queue never answers
    const state = await pending;
    expect(state.sheet.ok).toBe(false);
    expect(state.sheet.error).toBe("Sheet read timed out");
    expect(state.best.length).toBeGreaterThan(0);
    expect(state.control).not.toBeNull();
    expect(state.needsYou).toEqual([]);
  });

  it("keeps a real failure as the error while the retry that follows it is slow", async () => {
    fakeTimeouts();
    let mode: "good" | "refuse" | "hang" = "good";
    const app = webApp((action) => {
      if (mode === "good") return answer(sample(action));
      if (mode === "refuse") return answer({ ok: false, error: "auth" });
      return new Promise<Response>(() => {});
    });
    const time = clock();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: time.now, deadlineMs: 500, backoffMs: 8_000 });
    await service.getState();

    mode = "refuse";
    time.advance(30_000);
    const failed = await service.getState();
    expect(failed.sheet.error).toMatch(/auth/);
    expect(failed.status.sentence).toMatch(/^Couldn't read the Sheet. Showing data from/);

    mode = "hang";
    time.advance(9_000); // the backoff is over, the retry hangs
    const retry = service.getState();
    await vi.advanceTimersByTimeAsync(500);
    const stillFailed = await retry;
    expect(stillFailed.sheet.ok).toBe(false);
    expect(stillFailed.sheet.error).toMatch(/auth/);
    expect(stillFailed.status.sentence).toMatch(/^Couldn't read the Sheet/);
  });

  it("does not ask again while a read is still in flight", async () => {
    fakeTimeouts();
    const { app, releaseAll } = heldApp();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: clock().now, deadlineMs: 100 });
    const first = service.getState();
    await vi.advanceTimersByTimeAsync(100);
    await first;
    const second = service.getState();
    await vi.advanceTimersByTimeAsync(100);
    await second;
    expect(app.calls.sort()).toEqual(["control_get", "list", "queue_list"]);
    releaseAll();
  });

  it("leaves no timer behind when the reads finish before the deadline", async () => {
    fakeTimeouts();
    const app = webApp();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: clock().now });
    await service.getState();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("failure backoff", () => {
  it("does not ask a failed source again for 8 seconds, and answers the last good data with the error", async () => {
    const app = webApp();
    const time = clock();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: time.now });

    const good = await service.getState();
    expect(good.sheet.ok).toBe(true);
    expect(app.calls).toHaveLength(3);

    time.advance(21_000); // the cache expires
    app.respond = () => answer("down", { status: 503 });
    const failed = await service.getState();
    expect(app.calls).toHaveLength(6);
    expect(failed.sheet).toMatchObject({ ok: false, error: "the Sheet answered HTTP 503" });
    expect(failed.best).toEqual(good.best);

    time.advance(7_999);
    const during = await service.getState();
    expect(app.calls).toHaveLength(6);
    expect(during.sheet).toMatchObject({ ok: false, error: "the Sheet answered HTTP 503" });
    expect(during.best).toEqual(good.best);
    expect(during.control).toEqual(good.control);

    time.advance(1);
    app.respond = (action) => answer(sample(action));
    const again = await service.getState();
    expect(app.calls).toHaveLength(9);
    expect(again.sheet).toMatchObject({ ok: true, error: null });
  });

  it("backs off each source on its own", async () => {
    const app = webApp((action) => (action === "queue_list" ? answer("down", { status: 502 }) : answer(sample(action))));
    const time = clock();
    const service = createStateService({ paths, fetchImpl: app.fetchImpl, now: time.now, backoffMs: 60_000 });
    const first = await service.getState();
    expect(first.sheet).toMatchObject({ ok: false, error: "the Sheet answered HTTP 502" });
    expect(first.best.length).toBeGreaterThan(0);

    time.advance(21_000);
    app.calls.length = 0;
    await service.getState();
    expect(app.calls.sort()).toEqual(["control_get", "list"]); // jobs and control expired and are read; the queue is backing off
  });
});

describe("serving fixtures", () => {
  function fixtureFolder(): string {
    const folder = join(tmp, "fixtures");
    mkdirSync(folder);
    for (const [from, to] of [["sheet-jobs.json", "jobs.json"], ["sheet-queue.json", "queue.json"], ["sheet-control.json", "control.json"]]) {
      copyFileSync(join(FIXTURES, from), join(folder, to));
    }
    return folder;
  }

  it("warns once, without secrets, and reads the fixtures instead of the network", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const app = webApp();
    const service = createStateService({ paths: { ...paths, fixturesDir: fixtureFolder() }, fetchImpl: app.fetchImpl });
    await service.getState();
    await service.getState();

    expect(warn).toHaveBeenCalledTimes(1);
    expect(warn).toHaveBeenCalledWith("dashboard: serving fixtures, not live data");
    expect(app.calls).toEqual([]);
  });

  it("is quiet when no fixtures are set", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    await createStateService({ paths, fetchImpl: webApp().fetchImpl }).getState();
    expect(warn).not.toHaveBeenCalled();
  });
});

// ---- the live stream ----

interface Frame {
  event: string | null;
  data: string | null;
  comment: string | null;
}

/** Reads a stream the way a browser would: frames end at a blank line. */
function connect(stream: ReadableStream<Uint8Array>) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  const frames: Frame[] = [];
  const chunks: string[] = [];
  let buffer = "";
  let closed = false;
  const pump = (async () => {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        closed = true;
        return;
      }
      const text = decoder.decode(value, { stream: true });
      chunks.push(text);
      buffer += text;
      let end: number;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        const frame: Frame = { event: null, data: null, comment: null };
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) frame.event = line.slice(7);
          else if (line.startsWith("data: ")) frame.data = line.slice(6);
          else if (line.startsWith(": ")) frame.comment = line.slice(2);
        }
        frames.push(frame);
      }
    }
  })();
  return {
    frames,
    chunks,
    get closed() {
      return closed;
    },
    pump,
    cancel: () => reader.cancel(),
    ops: (): OpsEvent[] => frames.filter((f) => f.event === "ops").map((f) => JSON.parse(f.data!) as OpsEvent),
    backlog: (): OpsEvent[] => JSON.parse(frames.find((f) => f.event === "backlog")!.data!) as OpsEvent[],
  };
}
const tick = (ms = 1000) => vi.advanceTimersByTimeAsync(ms);
/** Waits up to `seconds` of fake time, one poll at a time, until `done()` holds. */
async function until(done: () => boolean, seconds = 3): Promise<void> {
  await tick(0);
  for (let i = 0; i < seconds && !done(); i += 1) await tick(1000);
}

describe("eventStream", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  it("opens with one backlog event holding the last 20 events, oldest first", async () => {
    for (let minute = 0; minute < 25; minute += 1) append("send/log.jsonl", sendLine(minute));
    const feed = connect(eventStream({ paths }));
    await tick(0);

    expect(feed.frames).toHaveLength(1);
    expect(feed.frames[0].event).toBe("backlog");
    const backlog = feed.backlog();
    expect(backlog).toHaveLength(20);
    expect(backlog.map((e) => e.text)).toEqual(Array.from({ length: 20 }, (_v, i) => `Sent id${i + 5}`));
    await feed.cancel();
  });

  it("merges the send log, the scan log and the wave logs by time", async () => {
    put("send/log.jsonl", sendLine(1, "first") + sendLine(5, "fourth"));
    put("scan-runs.jsonl", scanLine(2));
    putRunMeta("2026-11-27-triage-1");
    put("runs/2026-11-27-triage-1/events.jsonl", runEventLine(3, "start"));
    const feed = connect(eventStream({ paths }));
    await tick(0);

    const backlog = feed.backlog();
    expect(backlog.map((e) => e.source)).toEqual(["send", "scan", "run", "send"]);
    expect(backlog[2]).toMatchObject({ type: "triage", runId: "2026-11-27-triage-1", text: "Triage wave started" });
    await feed.cancel();
  });

  it("sends an empty backlog on a fresh install and picks up the first files created later", async () => {
    const feed = connect(eventStream({ paths }));
    await tick(0);
    expect(feed.backlog()).toEqual([]);

    append("send/log.jsonl", sendLine(1, "late"));
    await until(() => feed.ops().length > 0);
    expect(feed.ops().map((e) => e.text)).toEqual(["Sent late"]);
    await feed.cancel();
  });

  it("sends only the new event, once, when a line is appended to the send log", async () => {
    put("send/log.jsonl", sendLine(1));
    const feed = connect(eventStream({ paths }));
    await tick(0);

    append("send/log.jsonl", sendLine(2, "new"));
    await until(() => feed.ops().length > 0);
    await tick(3000);

    expect(feed.ops().map((e) => e.text)).toEqual(["Sent new"]);
    expect(feed.frames.filter((f) => f.event === "backlog")).toHaveLength(1);
    expect(feed.ops()[0]).not.toHaveProperty("raw");
    expect(feed.backlog()[0]).not.toHaveProperty("raw");
    await feed.cancel();
  });

  it("emits the events of a poll in time order, across sources", async () => {
    const feed = connect(eventStream({ paths }));
    await tick(0);
    append("send/log.jsonl", sendLine(4, "later"));
    append("scan-runs.jsonl", scanLine(2));
    await until(() => feed.ops().length >= 2);
    expect(feed.ops().map((e) => e.source)).toEqual(["scan", "send"]);
    await feed.cancel();
  });

  it("waits for a line that is still being written and sends it once complete", async () => {
    put("send/log.jsonl", sendLine(1));
    const feed = connect(eventStream({ paths }));
    await tick(0);

    const full = sendLine(2, "half");
    append("send/log.jsonl", full.slice(0, 30));
    await tick(3000);
    expect(feed.ops()).toEqual([]);

    append("send/log.jsonl", full.slice(30));
    await until(() => feed.ops().length > 0);
    expect(feed.ops().map((e) => e.text)).toEqual(["Sent half"]);
    await feed.cancel();
  });

  it("does not put a half-written line into the backlog, and sends it after it is completed", async () => {
    const full = sendLine(2, "cut");
    put("send/log.jsonl", sendLine(1) + full.slice(0, 20));
    const feed = connect(eventStream({ paths }));
    await tick(0);
    expect(feed.backlog().map((e) => e.text)).toEqual(["Sent id1"]);

    append("send/log.jsonl", full.slice(20));
    await until(() => feed.ops().length > 0);
    expect(feed.ops().map((e) => e.text)).toEqual(["Sent cut"]);
    await feed.cancel();
  });

  it("skips a corrupt line without closing the stream", async () => {
    put("send/log.jsonl", `not json at all\n${sendLine(1)}`);
    const feed = connect(eventStream({ paths }));
    await tick(0);
    expect(feed.backlog().map((e) => e.text)).toEqual(["Sent id1"]);

    append("send/log.jsonl", `{"broken\n${sendLine(2, "after")}[1,2]\n`);
    await until(() => feed.ops().length > 0);
    await tick(2000);

    expect(feed.ops().map((e) => e.text)).toEqual(["Sent after"]);
    expect(feed.closed).toBe(false);
    await feed.cancel();
  });

  it("follows the wave folders, including one created after the connection", async () => {
    putRunMeta("2026-11-27-triage-1");
    put("runs/2026-11-27-triage-1/events.jsonl", runEventLine(1, "start"));
    const feed = connect(eventStream({ paths }));
    await tick(0);
    expect(feed.backlog().map((e) => e.text)).toEqual(["Triage wave started"]);

    append("runs/2026-11-27-triage-1/events.jsonl", runEventLine(2, "progress", { done: 5 }));
    putRunMeta("2026-11-27-validate-1", { type: "validate", total: 4 });
    put("runs/2026-11-27-validate-1/events.jsonl", runEventLine(3, "start"));
    await until(() => feed.ops().length >= 2);

    expect(feed.ops().map((e) => [e.runId, e.text])).toEqual([
      ["2026-11-27-triage-1", "Triage batch 5 of 27"],
      ["2026-11-27-validate-1", "Validate wave started"],
    ]);
    await feed.cancel();
  });

  it("holds the events of a wave until its meta.json can be read", async () => {
    const feed = connect(eventStream({ paths }));
    await tick(0);

    put("runs/2026-11-27-triage-1/events.jsonl", runEventLine(1, "start"));
    await tick(3000);
    expect(feed.ops()).toEqual([]);

    putRunMeta("2026-11-27-triage-1");
    await until(() => feed.ops().length > 0);
    expect(feed.ops().map((e) => e.text)).toEqual(["Triage wave started"]);
    await feed.cancel();
  });

  it("sends a keepalive comment every 15 seconds", async () => {
    const feed = connect(eventStream({ paths }));
    await tick(14_000);
    expect(feed.frames.filter((f) => f.comment !== null)).toEqual([]);
    await tick(1000);
    expect(feed.frames.filter((f) => f.comment === "keepalive")).toHaveLength(1);
    await tick(15_000);
    expect(feed.frames.filter((f) => f.comment === "keepalive")).toHaveLength(2);
    await feed.cancel();
  });

  it("clears its timers when the client cancels, and sends nothing afterwards", async () => {
    const feed = connect(eventStream({ paths }));
    await tick(0);
    expect(vi.getTimerCount()).toBeGreaterThan(0);

    await feed.cancel();
    expect(vi.getTimerCount()).toBe(0);
    const seen = feed.frames.length;
    append("send/log.jsonl", sendLine(1));
    await tick(20_000);
    expect(feed.frames).toHaveLength(seen);
  });

  it("closes and clears its timers when the request is aborted", async () => {
    const controller = new AbortController();
    const feed = connect(eventStream({ paths, signal: controller.signal }));
    await tick(0);
    expect(vi.getTimerCount()).toBeGreaterThan(0);

    controller.abort();
    await feed.pump;
    expect(feed.closed).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("is closed at once for a request that was aborted before it started", async () => {
    const controller = new AbortController();
    controller.abort();
    const feed = connect(eventStream({ paths, signal: controller.signal }));
    await feed.pump;
    expect(vi.getTimerCount()).toBe(0);
  });

  it("gives two connections each the backlog and each new event, without duplicates", async () => {
    put("send/log.jsonl", sendLine(1) + sendLine(2));
    const a = connect(eventStream({ paths }));
    await tick(0);
    append("send/log.jsonl", sendLine(3, "between"));
    const b = connect(eventStream({ paths })); // connects after the line was written, before the next poll
    await tick(0);

    append("send/log.jsonl", sendLine(4, "after"));
    await until(() => a.ops().length >= 2 && b.ops().length >= 1);
    await tick(2000);

    const seen = [a, b].map((feed) => [...feed.backlog(), ...feed.ops()].map((e) => e.text));
    expect(seen[0]).toEqual(["Sent id1", "Sent id2", "Sent between", "Sent after"]);
    expect(seen[1]).toEqual(["Sent id1", "Sent id2", "Sent between", "Sent after"]);
    await a.cancel();
    await b.cancel();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("the shared state service", () => {
  afterEach(() => {
    Reflect.deleteProperty(globalThis, STATE_SERVICE_KEY);
    vi.unstubAllEnvs();
  });

  it("is one instance per process even when the module is loaded twice (page bundle and route bundle)", async () => {
    vi.stubEnv("JOBS_DATA_DIR", join(tmp, "data"));
    vi.stubEnv("JOBS_CONFIG", join(tmp, "jobs.json"));
    // Dynamic import on purpose: the test is about loading the module twice, which static imports cannot do.
    const first = await import("./service");
    vi.resetModules();
    const second = await import("./service");

    expect(second).not.toBe(first);
    expect(second.sharedService()).toBe(first.sharedService());
  });
});
