import { describe, expect, it } from "vitest";
import { sendLogToEvents } from "./events";
import type { Fetched } from "./sheet";
import { bestOpenOffers, buildState, openCases } from "./state";
import type { Control, Job, LocalSnapshot, OpsEvent, QueueRow, RunMeta, SendEvent, SheetTabs } from "./types";

// Local time on purpose: the send log has no zone, so "today" is the local date of the machine running the test.
const NOW = new Date(2026, 10, 27, 15, 0, 0);
const MINUTE = 60_000;

const job = (over: Partial<Job> = {}): Job => ({
  id: "j1",
  tier: "mid",
  rank: "50",
  url: "https://example.com/j1",
  company: "Acme",
  title: "Engineer",
  location: "Remote",
  status: "triaged",
  score: "3.5",
  decision: "",
  posted: "",
  notes: "",
  ...over,
});

const queueRow = (over: Partial<QueueRow> = {}): QueueRow => ({
  ts: "2026-11-27T10:00:00-03:00",
  id: "q1",
  company: "Acme",
  title: "Engineer",
  url: "https://example.com/q1",
  reason: "eligibility unclear",
  detail: "",
  options: "",
  decision: "",
  row: 2,
  ...over,
});

const run = (over: Partial<RunMeta> = {}): RunMeta => ({
  id: "r1",
  type: "triage",
  started: "2026-11-27T13:00:00-03:00",
  total: 27,
  status: "running",
  done: 14,
  ok: 14,
  fail: 0,
  updated: "2026-11-27T13:20:00-03:00",
  note: "",
  ...over,
});

const control = (over: Partial<Control> = {}): Control => ({
  enabled: false,
  capLow: 25,
  capMid: 15,
  perHour: 6,
  window: "09:00 a 20:00",
  ...over,
});

const base: OpsEvent = {
  ts: "2026-11-27T09:00:00",
  source: "send",
  kind: "result",
  type: "send",
  runId: "",
  text: "Sent a1",
  level: "go",
};
/** A send log event: it carries the log's own kind, id and detail, as the local snapshot holds it. */
const ev = (over: Partial<SendEvent> = {}): SendEvent => ({ ...base, raw: "sent", sendId: "a1", detail: "", ...over });
/** A scan or wave event, which has no `raw`. */
const other = (over: Partial<OpsEvent> = {}): OpsEvent => ({ ...base, ...over });

const good = <T>(data: T): Fetched<T> => ({ data, fetchedAt: NOW.getTime(), error: null });
const failed = <T>(data: T, fetchedAt: number, error = "network error"): Fetched<T> => ({ data, fetchedAt, error });
/** A failed read with nothing cached: assignable to any `Fetched<T>`. */
const unread = (error = "network error") => ({ data: null, fetchedAt: null, error });

const local = (over: Partial<LocalSnapshot> = {}): LocalSnapshot => ({
  sendLog: [],
  sendLogSkipped: 0,
  breaker: { tripped: false, fails: 0 },
  pausedHosts: [],
  scan: [],
  runs: [],
  runEvents: [],
  skipped: 0,
  ...over,
});

function stateOf(
  over: {
    jobs?: Fetched<Job[]>;
    queue?: Fetched<QueueRow[]>;
    control?: Fetched<Control>;
    local?: LocalSnapshot;
    sheetUrl?: string | null;
    sheetTabs?: SheetTabs;
  } = {},
) {
  return buildState(
    {
      jobs: over.jobs ?? good([]),
      queue: over.queue ?? good([]),
      control: over.control ?? good(control()),
      local: over.local ?? local(),
      sheetUrl: over.sheetUrl ?? null,
      sheetTabs: over.sheetTabs ?? { queue: null, control: null },
    },
    NOW,
  );
}

describe("openCases", () => {
  it("keeps a case open until its latest row holds a word the Sheet recognises, ignoring case and spaces", () => {
    const rows = [
      queueRow({ id: "a", decision: "send as is" }),
      queueRow({ id: "b", decision: "  Send As Is  " }),
      queueRow({ id: "c", decision: "answer: use the remote option" }),
      queueRow({ id: "d", decision: " ANSWER: yes" }),
      queueRow({ id: "e", decision: "ignore" }),
      queueRow({ id: "f", decision: " Manual " }),
      queueRow({ id: "g", decision: "" }),
      queueRow({ id: "h", decision: "send as is please" }),
      queueRow({ id: "i", decision: "an answer: later" }),
      queueRow({ id: "j", decision: " Retry " }),
      queueRow({ id: "k", reason: "outcome unknown", decision: "WENT OUT" }),
      queueRow({ id: "l", reason: "outcome unknown", decision: "did not go out" }),
      queueRow({ id: "m", decision: "retry later" }),
      queueRow({ id: "n", decision: "went" }),
      queueRow({ id: "o", decision: "answer:" }),
      queueRow({ id: "p", decision: " answer:   " }),
    ];
    expect(openCases(rows).map((r) => r.id)).toEqual(["g", "h", "i", "m", "n", "o", "p"]);
  });

  it("keeps a case open when its word does not fit the cause, as the server does", () => {
    const rows = [
      queueRow({ id: "a", reason: "outcome unknown", decision: "retry" }),
      queueRow({ id: "b", reason: "captcha", decision: "went out" }),
      queueRow({ id: "c", reason: "send failed", decision: "did not go out" }),
      queueRow({ id: "d", reason: "outcome unknown", decision: "send as is" }),
      queueRow({ id: "e", reason: "outcome unknown", decision: "manual" }),
      queueRow({ id: "f", reason: "outcome unknown", decision: "answer: it went out" }),
      queueRow({ id: "g", reason: "captcha", decision: "retry" }),
    ];
    expect(openCases(rows).map((r) => r.id)).toEqual(["a", "b", "c"]);
  });

  it("looks only at the last row of each id and lists cases in the order their id first appeared", () => {
    const rows = [
      queueRow({ id: "a", reason: "captcha", decision: "" }),
      queueRow({ id: "b", reason: "language", decision: "" }),
      queueRow({ id: "a", reason: "captcha", detail: "second", decision: "", row: 4 }),
      queueRow({ id: "c", reason: "send failed", decision: "send as is" }),
      queueRow({ id: "c", reason: "send failed", decision: "", row: 6 }),
      queueRow({ id: "b", reason: "language", decision: "ignore" }),
    ];
    const open = openCases(rows);
    expect(open.map((r) => r.id)).toEqual(["a", "c"]);
    expect(open.map((r) => r.row)).toEqual([4, 6]);
    expect(open[0].detail).toBe("second");
  });

  it("gives no cases for no rows", () => {
    expect(openCases([])).toEqual([]);
  });
});

describe("bestOpenOffers", () => {
  it("leaves out ignored offers and every closed status", () => {
    const closed = ["applied", "sending", "replied", "interview", "offer", "rejected", "no-reply", "skipped", "closed"];
    const jobs = [
      job({ id: "ignored", tier: "ignore", rank: "", score: "5" }),
      ...closed.map((status) => job({ id: status, status })),
      job({ id: "found", status: "found" }),
      job({ id: "triaged", status: "triaged" }),
      job({ id: "approved", status: "approved" }),
      job({ id: "validated", status: "validated" }),
    ];
    expect(bestOpenOffers(jobs, 50).map((j) => j.id).sort()).toEqual(["approved", "found", "triaged", "validated"]);
  });

  it("orders by tier, then numeric rank, then numeric score, with blanks last", () => {
    const jobs = [
      job({ id: "low-hi", tier: "low", score: "9", rank: "99" }),
      job({ id: "no-tier", tier: "", score: "9", rank: "99" }),
      job({ id: "mid-9", tier: "mid", score: "9", rank: "10" }),
      job({ id: "mid-9-5", tier: "mid", score: "9.5", rank: "10" }),
      job({ id: "mid-rank-10-blank-score", tier: "mid", score: "", rank: "10" }),
      job({ id: "mid-10", tier: "mid", score: "10", rank: "1" }),
      job({ id: "mid-blank-rank-score-9", tier: "mid", score: "9", rank: "" }),
      job({ id: "mid-blank-rank-score-8", tier: "mid", score: "8", rank: "" }),
      job({ id: "mid-blank-score", tier: "mid", score: "", rank: "99" }),
      job({ id: "mid-rank-100", tier: "mid", score: "1", rank: "100" }),
      job({ id: "top", tier: "top", score: "1", rank: "1" }),
      job({ id: "high", tier: "high", score: "2", rank: "2" }),
    ];
    expect(bestOpenOffers(jobs, 20).map((j) => j.id)).toEqual([
      "top",
      "high",
      "mid-rank-100",
      "mid-blank-score",
      "mid-9-5",
      "mid-9",
      "mid-rank-10-blank-score",
      "mid-10",
      "mid-blank-rank-score-9",
      "mid-blank-rank-score-8",
      "low-hi",
      "no-tier",
    ]);
  });

  it("puts a validated offer of higher rank ahead of an unvalidated one with a higher title-only score", () => {
    const jobs = [
      job({ id: "title-only", tier: "high", score: "5", rank: "88" }),
      job({ id: "validated", tier: "high", score: "4.4", rank: "93" }),
    ];
    expect(bestOpenOffers(jobs).map((j) => j.id)).toEqual(["validated", "title-only"]);
  });

  it("returns 25 offers by default and as many as asked otherwise", () => {
    const jobs = Array.from({ length: 30 }, (_, i) => job({ id: `j${i}`, rank: String(i) }));
    expect(bestOpenOffers(jobs)).toHaveLength(25);
    expect(bestOpenOffers(jobs)[0].id).toBe("j29");
    expect(bestOpenOffers(jobs, 3).map((j) => j.id)).toEqual(["j29", "j28", "j27"]);
    expect(bestOpenOffers(jobs.slice(0, 4))).toHaveLength(4);
  });

  it("does not reorder the rows it was given", () => {
    const jobs = [job({ id: "low", tier: "low" }), job({ id: "top", tier: "top" })];
    bestOpenOffers(jobs);
    expect(jobs.map((j) => j.id)).toEqual(["low", "top"]);
  });
});

describe("buildState funnel and tiers", () => {
  const jobs = [
    job({ id: "1", status: "found", tier: "" }),
    job({ id: "2", status: "triaged", tier: "mid" }),
    job({ id: "3", status: "triaged", tier: "low" }),
    job({ id: "4", status: "triaged", tier: "top" }),
    job({ id: "5", status: "validated", tier: "high" }),
    job({ id: "6", status: "validated", tier: "mid" }),
    job({ id: "7", status: "applied", tier: "mid" }),
    job({ id: "8", status: "skipped", tier: "ignore" }),
    job({ id: "9", status: "skipped", tier: "ignore" }),
    job({ id: "10", status: "approved", tier: "low" }),
    job({ id: "11", status: "skipped", tier: "low" }),
    job({ id: "12", status: "triaged", tier: "ignore" }),
    job({ id: "13", status: "skipped", tier: "mid" }),
  ];

  it("counts the funnel by status and ignored by tier", () => {
    expect(stateOf({ jobs: good(jobs) }).funnel).toEqual({ found: 1, triaged: 4, validated: 2, applied: 1, ignored: 3 });
  });

  it("counts tiers without the ignored ones", () => {
    expect(stateOf({ jobs: good(jobs) }).tiers).toEqual({ top: 1, high: 1, mid: 4, low: 3 });
  });

  it("fills best and needsYou from the Sheet rows", () => {
    const state = stateOf({
      jobs: good(jobs),
      queue: good([queueRow({ id: "x", decision: "" }), queueRow({ id: "y", decision: "send as is" })]),
    });
    expect(state.best[0].id).toBe("4");
    expect(state.best.map((j) => j.id)).not.toContain("7");
    expect(state.needsYou.map((q) => q.id)).toEqual(["x"]);
  });
});

describe("buildState today", () => {
  it("counts this local day's send results by the log's own kind", () => {
    const sendLog = [
      ev({ raw: "sent", ts: "2026-11-27T00:00:00" }),
      ev({ raw: "sent", ts: "2026-11-27T09:10:00" }),
      ev({ raw: "sent", ts: "2026-11-27T23:59:59" }),
      ev({ raw: "queued", ts: "2026-11-27T10:00:00" }),
      ev({ raw: "queued", ts: "2026-11-27T10:05:00" }),
      ev({ raw: "ignored", ts: "2026-11-27T11:00:00" }),
      ev({ raw: "unknown", ts: "2026-11-27T12:00:00" }),
      ev({ raw: "dry", ts: "2026-11-27T12:30:00" }),
      ev({ raw: "refused", ts: "2026-11-27T12:40:00" }),
      ev({ raw: "warn", ts: "2026-11-27T12:50:00" }),
      ev({ raw: "", ts: "2026-11-27T12:55:00" }),
    ];
    expect(stateOf({ local: local({ sendLog }) }).today).toEqual({ sent: 3, queued: 2, ignored: 1, unknown: 1 });
  });

  it("leaves out other days and events with an unreadable time", () => {
    const sendLog = [
      ev({ raw: "sent", ts: "2026-11-26T23:59:59" }),
      ev({ raw: "sent", ts: "2026-11-28T00:00:00" }),
      ev({ raw: "sent", ts: "not a time" }),
      ev({ raw: "sent", ts: "2026-11-27T08:00:00" }),
    ];
    expect(stateOf({ local: local({ sendLog }) }).today.sent).toBe(1);
  });

  it("does not count scan or wave events, which carry no send kind", () => {
    const scan = [other({ source: "scan", type: "scan", ts: "2026-11-27T09:00:00-03:00" })];
    const runEvents = [other({ source: "run", type: "triage", ts: "2026-11-27T09:00:00-03:00" })];
    expect(stateOf({ local: local({ scan, runEvents }) }).today).toEqual({ sent: 0, queued: 0, ignored: 0, unknown: 0 });
  });

  it("reads the real send log adapter output", () => {
    const sendLog = sendLogToEvents([
      { ts: "2026-11-27T09:00:00", id: "a1", kind: "sent", reason: "", detail: "" },
      { ts: "2026-11-27T09:30:00", id: "a2", kind: "queued", reason: "captcha", detail: "" },
      { ts: "2026-11-27T09:40:00", id: "a3", kind: "dry", reason: "dry run", detail: "" },
      { ts: "2026-11-26T09:40:00", id: "a4", kind: "sent", reason: "", detail: "" },
    ]);
    expect(stateOf({ local: local({ sendLog }) }).today).toEqual({ sent: 1, queued: 1, ignored: 0, unknown: 0 });
  });
});

describe("buildState wave", () => {
  it("is null when no wave was ever registered", () => {
    expect(stateOf().wave).toBeNull();
  });

  it("is the running wave updated most recently", () => {
    const runs = [
      run({ id: "old", updated: "2026-11-27T11:00:00-03:00" }),
      run({ id: "new", updated: "2026-11-27T13:30:00-03:00" }),
      run({ id: "mid", updated: "2026-11-27T12:00:00-03:00" }),
      run({ id: "done-later", status: "ok", updated: "2026-11-27T14:00:00-03:00" }),
    ];
    const wave = stateOf({ local: local({ runs }) }).wave;
    expect(wave?.run.id).toBe("new");
    expect(wave?.active).toBe(true);
  });

  it("falls back to the last finished wave, whatever way it ended", () => {
    const runs = [
      run({ id: "a", status: "ok", updated: "2026-11-27T10:00:00-03:00" }),
      run({ id: "c", status: "stopped", updated: "2026-11-27T12:00:00-03:00" }),
      run({ id: "b", status: "failed", updated: "2026-11-27T11:00:00-03:00" }),
    ];
    const wave = stateOf({ local: local({ runs }) }).wave;
    expect(wave?.run.id).toBe("c");
    expect(wave?.active).toBe(false);
  });
});

describe("buildState sheet", () => {
  it("is ok only when none of the three reads failed", () => {
    expect(stateOf().sheet).toEqual({ ok: true, ageSeconds: 0, error: null });
    expect(stateOf({ jobs: failed([], NOW.getTime(), "x") }).sheet.ok).toBe(false);
    expect(stateOf({ queue: failed([], NOW.getTime(), "x") }).sheet.ok).toBe(false);
    expect(stateOf({ control: unread("x") }).sheet.ok).toBe(false);
  });

  it("takes its age from the oldest of the three reads, in whole seconds, and has none without jobs data", () => {
    const jobs: Fetched<Job[]> = { data: [], fetchedAt: NOW.getTime() - 95_500, error: null };
    expect(stateOf({ jobs }).sheet.ageSeconds).toBe(95);
    const queue: Fetched<QueueRow[]> = failed([], NOW.getTime() - 16 * 60 * MINUTE);
    expect(stateOf({ jobs, queue }).sheet.ageSeconds).toBe(16 * 3600);
    expect(stateOf({ jobs: { data: null, fetchedAt: null, error: null } }).sheet.ageSeconds).toBeNull();
  });

  it("never reports a negative age when the clock moved back", () => {
    const jobs: Fetched<Job[]> = { data: [], fetchedAt: NOW.getTime() + 5_000, error: null };
    expect(stateOf({ jobs }).sheet.ageSeconds).toBe(0);
  });

  it("reports the failing read's message, jobs first", () => {
    const sheet = stateOf({
      jobs: failed([], NOW.getTime(), "the Sheet answered HTTP 500"),
      queue: failed([], NOW.getTime(), "network error"),
    }).sheet;
    expect(sheet.error).toBe("the Sheet answered HTTP 500");
    expect(stateOf({ control: unread("the Sheet request timed out after 20000 ms") }).sheet.error).toBe(
      "the Sheet request timed out after 20000 ms",
    );
  });
});

describe("buildState control", () => {
  it("passes the control through, with the caps cut to the server's ceilings of 100 and 20", () => {
    const over = control({ enabled: true, capLow: 5000, capMid: 9999 });
    const shown = stateOf({ control: good(over) }).control;
    expect(shown).toMatchObject({ enabled: true, capLow: 100, capMid: 20, perHour: 6, window: "09:00 a 20:00" });
    expect(shown).not.toHaveProperty("raw");
    expect(over.capLow).toBe(5000);
  });

  it("keeps caps that are within the ceilings, including 0", () => {
    expect(stateOf({ control: good(control({ capLow: 100, capMid: 0 })) }).control).toMatchObject({ capLow: 100, capMid: 0 });
    expect(stateOf({ control: good(control({ capLow: 25, capMid: 15 })) }).control).toMatchObject({ capLow: 25, capMid: 15 });
  });

  it("is null when the control was never read", () => {
    expect(stateOf({ control: unread() }).control).toBeNull();
  });
});

describe("buildState status sentence", () => {
  const tripped = local({ breaker: { tripped: true, fails: 3 } });

  it("says sending is paused, at stop level, when the breaker tripped, ahead of everything else", () => {
    const state = stateOf({
      local: tripped,
      jobs: unread(),
      queue: good([queueRow()]),
      control: good(control({ enabled: true })),
    });
    expect(state.status.level).toBe("stop");
    expect(state.status.sentence).toMatch(/^Sending is paused after 3 failures in a row\./);
    expect(state.breaker).toEqual({ tripped: true, fails: 3 });
  });

  it("still names the open cases after the breaker when the Sheet could be read", () => {
    const state = stateOf({ local: tripped, queue: good([queueRow({ company: "Phantom" })]) });
    expect(state.status.level).toBe("stop");
    expect(state.status.sentence).toMatch(/^Sending is paused after 3 failures in a row\..* Phantom needs your decision in the queue tab\.$/);
  });

  it("says how old the data is when the jobs read failed but an older read exists", () => {
    const state = stateOf({
      jobs: failed([job()], NOW.getTime() - 4 * MINUTE - 5_000),
      queue: good([queueRow()]),
      control: good(control({ enabled: true })),
    });
    expect(state.status).toEqual({ sentence: "Couldn't read the Sheet. Showing data from 4 minutes ago.", level: "watch" });
    expect(state.sheet.ok).toBe(false);
    expect(state.funnel.triaged).toBe(1);
  });

  it("counts whole minutes, at least one", () => {
    const sentence = (ms: number) => stateOf({ jobs: failed([job()], NOW.getTime() - ms) }).status.sentence;
    expect(sentence(10_000)).toBe("Couldn't read the Sheet. Showing data from 1 minute ago.");
    expect(sentence(0)).toBe("Couldn't read the Sheet. Showing data from 1 minute ago.");
    expect(sentence(119_999)).toBe("Couldn't read the Sheet. Showing data from 1 minute ago.");
    expect(sentence(120_000)).toBe("Couldn't read the Sheet. Showing data from 2 minutes ago.");
    expect(sentence(61 * MINUTE)).toBe("Couldn't read the Sheet. Showing data from 61 minutes ago.");
  });

  it("points at the config when the jobs read failed and there is no older data", () => {
    const state = stateOf({ jobs: unread() });
    expect(state.status).toEqual({ sentence: "Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.", level: "watch" });
    expect(state.funnel).toEqual({ found: 0, triaged: 0, validated: 0, applied: 0, ignored: 0 });
    expect(state.best).toEqual([]);
  });

  it("turns amber when only the queue read failed, so open cases are not hidden behind a green line", () => {
    expect(stateOf({ queue: unread() }).status).toEqual({
      sentence: "Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.",
      level: "watch",
    });
    expect(stateOf({ queue: failed([queueRow()], NOW.getTime() - 3 * MINUTE) }).status).toEqual({
      sentence: "Couldn't read the Sheet. Showing data from 3 minutes ago.",
      level: "watch",
    });
  });

  it("turns amber when only the control read failed", () => {
    expect(stateOf({ control: unread() }).status).toEqual({
      sentence: "Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.",
      level: "watch",
    });
    expect(stateOf({ control: failed(control({ enabled: true }), NOW.getTime() - MINUTE) }).status).toEqual({
      sentence: "Couldn't read the Sheet. Showing data from 1 minute ago.",
      level: "watch",
    });
  });

  it("dates the oldest of the failing reads, and points at the config if any failing read has nothing cached", () => {
    const both = stateOf({
      jobs: failed([job()], NOW.getTime() - 2 * MINUTE),
      queue: failed([queueRow()], NOW.getTime() - 7 * MINUTE),
      control: good(control()),
    });
    expect(both.status.sentence).toBe("Couldn't read the Sheet. Showing data from 7 minutes ago.");
    const mixed = stateOf({ jobs: failed([job()], NOW.getTime() - 2 * MINUTE), control: unread() });
    expect(mixed.status.sentence).toBe("Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.");
  });

  it("builds sending, wave and cases parts for a healthy Sheet", () => {
    const off = stateOf();
    expect(off.status).toEqual({ sentence: "Sending is off. Nothing needs you.", level: "go" });
    const onInWave = stateOf({ control: good(control({ enabled: true })), local: local({ runs: [run()] }) });
    expect(onInWave.status).toEqual({ sentence: "Sending is on. Triage wave running, 14 of 27 batches.", level: "go" });
  });

  it("turns amber when sending is left on with no wave running, and says when real sends can go out", () => {
    const on = stateOf({ control: good(control({ enabled: true })) });
    expect(on.status).toEqual({ sentence: "Sending is still on, so real sends can go out 09:00 to 20:00. Nothing needs you.", level: "watch" });
    const ended = stateOf({ control: good(control({ enabled: true })), local: local({ runs: [run({ status: "ok", done: 27 })] }) });
    expect(ended.status.level).toBe("watch");
    const broken = stateOf({ control: good(control({ enabled: true, window: "all day" })) });
    expect(broken.status).toEqual({ sentence: "Sending is still on. Nothing needs you.", level: "watch" });
  });

  it("describes the active wave with its type in sentence case and its progress", () => {
    const sentence = (r: Partial<RunMeta>) => stateOf({ local: local({ runs: [run(r)] }) }).status.sentence;
    expect(sentence({})).toBe("Sending is off. Triage wave running, 14 of 27 batches.");
    expect(sentence({ type: "validate", done: 0, total: 5 })).toBe("Sending is off. Validate wave running, 0 of 5 batches.");
    expect(sentence({ type: "review" })).toContain("Review wave running");
    expect(sentence({ type: "scan" })).toContain("Scan wave running");
    expect(sentence({ type: "send" })).toContain("Send wave running");
    expect(sentence({ type: "other" })).toContain("Other wave running");
    expect(sentence({ type: "triage", done: 0, total: 1 })).toBe("Sending is off. Triage wave running, 0 of 1 batch.");
    expect(sentence({ type: "triage", done: 3, total: 0 })).toBe("Sending is off. Triage wave running, 3 batches done.");
    expect(sentence({ type: "triage", done: 1, total: 0 })).toBe("Sending is off. Triage wave running, 1 batch done.");
    expect(sentence({ type: "triage", done: 0, total: 0 })).toBe("Sending is off. Triage wave running, 0 batches done.");
  });

  it("says nothing about a wave when the latest wave already ended", () => {
    const runs = [run({ status: "ok", done: 27 })];
    expect(stateOf({ local: local({ runs }) }).status.sentence).toBe("Sending is off. Nothing needs you.");
  });

  it("puts the open cases first, naming the company of a single case, and turns the level to watch", () => {
    const one = stateOf({ queue: good([queueRow({ id: "a", company: "Phantom" }), queueRow({ id: "b", decision: "send as is" })]) });
    expect(one.status).toEqual({ sentence: "Phantom needs your decision in the queue tab. Sending is off.", level: "watch" });
    const three = stateOf({
      control: good(control({ enabled: true })),
      queue: good([queueRow({ id: "a" }), queueRow({ id: "b" }), queueRow({ id: "c" }), queueRow({ id: "d", decision: "manual" })]),
      local: local({ runs: [run()] }),
    });
    expect(three.status).toEqual({
      sentence: "3 cases need your decision in the queue tab. Sending is on. Triage wave running, 14 of 27 batches.",
      level: "watch",
    });
  });

  it("puts the Sheet failure ahead of the open cases and the wave", () => {
    const state = stateOf({
      jobs: failed([job()], NOW.getTime() - 3 * MINUTE),
      queue: good([queueRow()]),
      local: local({ runs: [run()] }),
    });
    expect(state.status.sentence).toBe("Couldn't read the Sheet. Showing data from 3 minutes ago.");
  });
});

describe("buildState recent", () => {
  it("merges send, scan and wave events, newest first", () => {
    // Zone-less send times are local, so the other events are days apart to keep the order true in any time zone.
    const state = stateOf({
      local: local({
        sendLog: [ev({ text: "send old", ts: "2026-11-24T12:00:00" }), ev({ text: "send new", ts: "2026-11-26T12:00:00" })],
        scan: [other({ text: "scan", source: "scan", ts: "2026-11-27T12:00:00Z" })],
        runEvents: [other({ text: "wave", source: "run", ts: "2026-11-28T12:00:00Z" })],
      }),
    });
    expect(state.recent.map((e) => e.text)).toEqual(["wave", "scan", "send new", "send old"]);
  });

  it("sends none of the send log's own fields: kind, id and detail stay on the server", () => {
    const recent = stateOf({ local: local({ sendLog: [ev({ raw: "sent", detail: "assisted: x", ts: "2026-11-27T10:00:00" })] }) }).recent;
    expect(recent).toHaveLength(1);
    expect(recent[0]).not.toHaveProperty("raw");
    expect(recent[0]).not.toHaveProperty("sendId");
    expect(recent[0]).not.toHaveProperty("detail");
  });

  it("names the company of each send in the list when the Sheet knows the id, and only those", () => {
    const state = stateOf({
      jobs: good([job({ id: "a1", company: "Phantom" }), job({ id: "zz", company: "Elsewhere" })]),
      queue: good([queueRow({ id: "b2", company: "Halcyon" })]),
      local: local({ sendLog: [ev({ sendId: "a1" }), ev({ sendId: "b2", text: "Queued b2", ts: "2026-11-27T09:01:00" }), ev({ sendId: "c3", text: "Sent c3", ts: "2026-11-27T09:02:00" })] }),
    });
    expect(state.names).toEqual({ a1: "Phantom", b2: "Halcyon" });
  });

  it("keeps the 20 newest of many", () => {
    const sendLog = Array.from({ length: 30 }, (_, i) =>
      ev({ text: `e${i}`, ts: `2026-11-27T10:${String(i).padStart(2, "0")}:00` }),
    );
    const recent = stateOf({ local: local({ sendLog }) }).recent;
    expect(recent).toHaveLength(20);
    expect(recent[0].text).toBe("e29");
    expect(recent[19].text).toBe("e10");
  });

  it("puts the later line of the same second first, as the log is appended in time order", () => {
    const sendLog = [ev({ text: "first", ts: "2026-11-27T10:00:00" }), ev({ text: "second", ts: "2026-11-27T10:00:00" })];
    expect(stateOf({ local: local({ sendLog }) }).recent.map((e) => e.text)).toEqual(["second", "first"]);
  });

  it("drops an event whose time cannot be read instead of misplacing it", () => {
    const sendLog = [ev({ text: "bad", ts: "yesterday" }), ev({ text: "ok", ts: "2026-11-27T10:00:00" })];
    expect(stateOf({ local: local({ sendLog }) }).recent.map((e) => e.text)).toEqual(["ok"]);
  });

  it("does not reorder or change the snapshot it was given", () => {
    const sendLog = [ev({ text: "a", ts: "2026-11-27T10:00:00" }), ev({ text: "b", ts: "2026-11-27T11:00:00" })];
    const snapshot = local({ sendLog });
    stateOf({ local: snapshot });
    expect(snapshot.sendLog.map((e) => e.text)).toEqual(["a", "b"]);
  });
});

describe("buildState passthrough and empty state", () => {
  it("carries the breaker, paused hosts, Sheet link and the time it was built", () => {
    const pausedHosts = [{ host: "jobs.ashbyhq.com", minutesLeft: 12 }];
    const state = stateOf({
      local: local({ breaker: { tripped: false, fails: 2 }, pausedHosts }),
      sheetUrl: "https://docs.google.com/spreadsheets/d/abc/edit",
    });
    expect(state.breaker).toEqual({ tripped: false, fails: 2 });
    expect(state.pausedHosts).toEqual(pausedHosts);
    expect(state.sheetUrl).toBe("https://docs.google.com/spreadsheets/d/abc/edit");
    expect(state.generatedAt).toBe(NOW.toISOString());
    expect(stateOf().sheetUrl).toBeNull();
  });

  it("builds a calm empty state on a fresh install without throwing", () => {
    const state = stateOf();
    expect(state).toMatchObject({
      today: { sent: 0, queued: 0, ignored: 0, unknown: 0 },
      funnel: { found: 0, triaged: 0, validated: 0, applied: 0, ignored: 0 },
      tiers: { top: 0, high: 0, mid: 0, low: 0 },
      needsYou: [],
      best: [],
      wave: null,
      recent: [],
      pausedHosts: [],
      breaker: { tripped: false, fails: 0 },
      status: { sentence: "Sending is off. Nothing needs you.", level: "go" },
      lastAssisted: null,
    });
  });

  it("tells the last assisted send apart by what the person answered in the browser", () => {
    const assisted = (raw: string, detail: string, ts: string) => ev({ raw, detail, ts, sendId: "a1", text: `${raw} a1` });
    const last = (...sendLog: SendEvent[]) => stateOf({ jobs: good([job({ id: "a1", company: "Phantom" })]), local: local({ sendLog }) }).lastAssisted;
    expect(last(assisted("sent", "assisted: the person saw it go through", "2026-11-27T10:00:00"))).toMatchObject({ id: "a1", company: "Phantom", outcome: "sent" });
    expect(last(assisted("queued", "assisted: the person did not send it", "2026-11-27T10:00:00"))?.outcome).toBe("not sent");
    expect(last(assisted("unknown", "assisted: no answer in the browser (closed, or 20 minutes passed)", "2026-11-27T10:00:00"))?.outcome).toBe("unclear");
    expect(last(assisted("queued", "assisted: the send was not confirmed by the person", "2026-11-27T10:00:00"))?.outcome).toBe("unclear");
    const newest = last(
      assisted("unknown", "assisted: the person was not sure it went through", "2026-11-27T10:00:00"),
      assisted("sent", "assisted: the person saw it go through", "2026-11-27T11:00:00"),
      ev({ raw: "sent", detail: "", ts: "2026-11-27T12:00:00" }),
    ); // the log is appended in time order
    expect(newest).toMatchObject({ outcome: "sent", ts: "2026-11-27T11:00:00" });
    expect(last(ev({ raw: "sent", detail: "" }))).toBeNull();
  });

  it("builds a full state that survives JSON, as the API sends it", () => {
    const state = stateOf({
      jobs: good([job(), job({ id: "j2", tier: "ignore", status: "skipped" })]),
      queue: good([queueRow()]),
      local: local({ sendLog: [ev()], runs: [run()], breaker: { tripped: false, fails: 1 } }),
      sheetUrl: "https://docs.google.com/spreadsheets/d/abc/edit",
    });
    expect(JSON.parse(JSON.stringify(state))).toEqual(state);
  });
});
