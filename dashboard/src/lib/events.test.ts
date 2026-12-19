import { describe, expect, it } from "vitest";
import { runEventsToEvents, scanRunToEvents, sendLogToEvents, toEpoch } from "./events";
import type { RunMeta } from "./types";

const sendRow = (kind: string, reason: string, over: Record<string, unknown> = {}) => ({
  ts: "2026-11-27T15:29:40",
  id: "9bf09eb68a",
  kind,
  reason,
  detail: "possible unsupported region",
  ...over,
});

describe("sendLogToEvents", () => {
  it("turns a dry run line into an info result that names the id and the reason", () => {
    const [event] = sendLogToEvents([sendRow("dry", "eligibility unclear")]);
    expect(event).toMatchObject({
      ts: "2026-11-27T15:29:40",
      source: "send",
      kind: "result",
      type: "send",
      runId: "",
      level: "info",
      raw: "dry",
    });
    expect(event.text).toContain("9bf09eb68a");
    expect(event.text).toContain("eligibility unclear");
  });

  it("marks a sent row go and keeps the original kind in raw", () => {
    const [event] = sendLogToEvents([sendRow("sent", "", { detail: "" })]);
    expect(event.level).toBe("go");
    expect(event.raw).toBe("sent");
    expect(event.text).toContain("9bf09eb68a");
  });

  it("marks queued and unknown rows with a technical reason stop", () => {
    for (const [kind, reason] of [
      ["queued", "captcha"],
      ["queued", "rate limited"],
      ["queued", "send failed"],
      ["queued", "outcome unknown"],
      ["unknown", "outcome unknown"],
    ]) {
      const [event] = sendLogToEvents([sendRow(kind, reason)]);
      expect(event.level, `${kind} ${reason}`).toBe("stop");
      expect(event.text).toContain(reason);
    }
  });

  it("marks every other queued row watch", () => {
    for (const reason of ["eligibility unclear", "unknown required field", "platform account", "language"]) {
      expect(sendLogToEvents([sendRow("queued", reason)])[0].level, reason).toBe("watch");
    }
  });

  it("keeps ignored and refused rows quiet and flags a warn row", () => {
    expect(sendLogToEvents([sendRow("ignored", "duplicate of r1")])[0].level).toBe("info");
    expect(sendLogToEvents([sendRow("refused", "company_busy")])[0].level).toBe("info");
    expect(sendLogToEvents([sendRow("warn", "bookkeeping")])[0].level).toBe("watch");
  });

  it("says a waiting row is held back for its site, quietly, with how many more rows wait", () => {
    const detail = "jobs.lever.co is paused until 2026-12-02 18:00 (captcha); 2 more rows wait for this site";
    const [event] = sendLogToEvents([sendRow("waiting", "host paused", { detail })]);
    expect(event.text).toBe(`Waiting to send 9bf09eb68a: host paused (${detail})`);
    expect(event.level).toBe("info");
  });

  it("orders by time, oldest first, and keeps the file order for equal times", () => {
    const events = sendLogToEvents([
      sendRow("sent", "", { id: "c", ts: "2026-11-27T15:31:00" }),
      sendRow("sent", "", { id: "a", ts: "2026-11-27T15:29:00" }),
      sendRow("sent", "", { id: "b1", ts: "2026-11-27T15:30:00" }),
      sendRow("sent", "", { id: "b2", ts: "2026-11-27T15:30:00" }),
    ]);
    expect(events.map((e) => e.ts)).toEqual([
      "2026-11-27T15:29:00",
      "2026-11-27T15:30:00",
      "2026-11-27T15:30:00",
      "2026-11-27T15:31:00",
    ]);
    expect(events[1].text).toContain("b1");
    expect(events[2].text).toContain("b2");
  });

  it("drops rows that are not objects or have no usable time", () => {
    const events = sendLogToEvents([null, "x", 3, [], {}, sendRow("sent", "", { ts: "yesterday" }), sendRow("sent", "", { ts: 5 }), sendRow("sent", "")]);
    expect(events).toHaveLength(1);
  });

  it("keeps offer text as plain text, collapsed to one line and clipped", () => {
    const [event] = sendLogToEvents([
      sendRow("queued", "unknown required field", { detail: `<script>alert(1)</script>\n  ${"x".repeat(1000)}` }),
    ]);
    expect(event.text).toContain("<script>alert(1)</script> xxx");
    expect(event.text).not.toContain("\n");
    expect(event.text.length).toBeLessThanOrEqual(240);
    expect(event.text.endsWith("...")).toBe(true);
  });

  it("never reads a label off the object prototype for an odd kind", () => {
    const [event] = sendLogToEvents([sendRow("constructor", "", { detail: "" })]);
    expect(event.text).toBe("Constructor 9bf09eb68a");
    expect(event.level).toBe("info");
  });
});

const scanRow = (receipt: Record<string, unknown>, over: Record<string, unknown> = {}) => ({
  at: "2026-11-27T00:11:01-03:00",
  dry_run: false,
  company: "",
  node_exit: 0,
  note: "",
  receipt,
  new_leads: 1000,
  ...over,
});

describe("scanRunToEvents", () => {
  it("turns a scan summary into a go event with the receipt numbers", () => {
    const [event] = scanRunToEvents([scanRow({ scanned: 29, found: 7269, added: 1000, errors: [] })]);
    expect(event).toMatchObject({
      ts: "2026-11-27T00:11:01-03:00",
      source: "scan",
      kind: "result",
      type: "scan",
      runId: "",
      level: "go",
    });
    expect(event.text).toContain("7269 found");
    expect(event.text).toContain("1000 added");
  });

  it("is watch when the receipt lists failed sources, and says how many", () => {
    const [event] = scanRunToEvents([scanRow({ found: 10, added: 2, errors: ["Acme", "Beta"] })]);
    expect(event.level).toBe("watch");
    expect(event.text).toContain("10 found");
    expect(event.text).toContain("2 added");
    expect(event.text).toContain("2 sources failed");
  });

  it("names the company and the dry run", () => {
    const [event] = scanRunToEvents([scanRow({ found: 100, added: 11, errors: [] }, { company: "We Work Remotely", dry_run: true })]);
    expect(event.text).toContain("We Work Remotely");
    expect(event.text.toLowerCase()).toContain("dry");
  });

  it("does not invent numbers when the scanner returned no receipt", () => {
    const [event] = scanRunToEvents([scanRow({ errors: [] }, { node_exit: 1, note: "timeout after 900s" })]);
    expect(event.level).toBe("watch");
    expect(event.text).toContain("timeout after 900s");
    expect(event.text).not.toMatch(/undefined|NaN|\d+ found/);
  });

  it("orders by time and drops rows without a usable time", () => {
    const events = scanRunToEvents([
      scanRow({ found: 2, added: 2, errors: [] }, { at: "2026-11-27T10:00:00-03:00" }),
      scanRow({ found: 1, added: 1, errors: [] }, { at: "2026-11-26T10:00:00-03:00" }),
      scanRow({ found: 3, added: 3, errors: [] }, { at: "" }),
      "junk",
    ]);
    expect(events.map((e) => e.ts)).toEqual(["2026-11-26T10:00:00-03:00", "2026-11-27T10:00:00-03:00"]);
  });
});

const meta = (over: Partial<RunMeta> = {}): RunMeta => ({
  id: "2026-11-27-triage-1",
  type: "triage",
  started: "2026-11-27T13:20:00-03:00",
  total: 27,
  status: "running",
  done: 14,
  ok: 14,
  fail: 0,
  updated: "2026-11-27T13:42:00-03:00",
  note: "",
  ...over,
});

const runRow = (kind: string, over: Record<string, unknown> = {}) => ({
  ts: "2026-11-27T13:42:00-03:00",
  kind,
  done: null,
  ok: null,
  fail: null,
  status: null,
  note: null,
  ...over,
});

describe("runEventsToEvents", () => {
  it("writes the wave type and the batch counts into the text of a progress event", () => {
    const events = runEventsToEvents([meta()], { "2026-11-27-triage-1": [runRow("progress", { done: 14, ok: 14, fail: 0 })] });
    expect(events).toEqual([
      {
        ts: "2026-11-27T13:42:00-03:00",
        source: "run",
        kind: "progress",
        type: "triage",
        runId: "2026-11-27-triage-1",
        text: "Triage batch 14 of 27",
        level: "info",
      },
    ]);
  });

  it("says how many batches are done, never 'of 0', for a wave started without a size", () => {
    const unsized = meta({ total: 0, type: "scan", id: "2026-11-27-scan-1" });
    const text = (done: number) =>
      runEventsToEvents([unsized], { "2026-11-27-scan-1": [runRow("progress", { done })] })[0].text;
    expect(text(1)).toBe("Scan 1 batch done");
    expect(text(2)).toBe("Scan 2 batches done");
    expect(text(0)).toBe("Scan 0 batches done");
  });

  it("describes start and end events and colors the end by its status", () => {
    const rows = [
      runRow("start", { ts: "2026-11-27T13:20:00-03:00" }),
      runRow("end", { ts: "2026-11-27T14:00:00-03:00", status: "ok" }),
    ];
    const [start, end] = runEventsToEvents([meta({ status: "ok" })], { "2026-11-27-triage-1": rows });
    expect([start.kind, start.text, start.level]).toEqual(["start", "Triage wave started", "info"]);
    expect([end.kind, end.text, end.level]).toEqual(["end", "Triage wave finished", "go"]);

    const failed = runEventsToEvents([meta({ status: "failed" })], { "2026-11-27-triage-1": [runRow("end", { status: "failed" })] });
    expect([failed[0].text, failed[0].level]).toEqual(["Triage wave failed", "stop"]);
    const stopped = runEventsToEvents([meta({ status: "stopped" })], { "2026-11-27-triage-1": [runRow("end", { status: "stopped" })] });
    expect([stopped[0].text, stopped[0].level]).toEqual(["Triage wave stopped", "watch"]);
  });

  it("falls back to the run status when an end line carries none", () => {
    const [event] = runEventsToEvents([meta({ status: "failed" })], { "2026-11-27-triage-1": [runRow("end")] });
    expect(event.level).toBe("stop");
  });

  it("merges several runs in time order and uses each run's own type", () => {
    const events = runEventsToEvents(
      [meta(), meta({ id: "2026-11-27-send-1", type: "send", total: 5 })],
      {
        "2026-11-27-triage-1": [runRow("progress", { ts: "2026-11-27T13:42:00-03:00", done: 3 })],
        "2026-11-27-send-1": [runRow("progress", { ts: "2026-11-27T13:30:00-03:00", done: 1 })],
      },
    );
    expect(events.map((e) => e.text)).toEqual(["Send batch 1 of 5", "Triage batch 3 of 27"]);
    expect(events.map((e) => e.runId)).toEqual(["2026-11-27-send-1", "2026-11-27-triage-1"]);
  });

  it("returns nothing for a run with no events and ignores events of unknown runs", () => {
    expect(runEventsToEvents([meta()], {})).toEqual([]);
    expect(runEventsToEvents([], { "2026-11-27-triage-1": [runRow("start")] })).toEqual([]);
  });

  it("drops rows with an unknown kind or no usable time", () => {
    const rows = [runRow("explode"), runRow("start", { ts: "soon" }), null, "x", runRow("start")];
    expect(runEventsToEvents([meta()], { "2026-11-27-triage-1": rows })).toHaveLength(1);
  });
});

describe("toEpoch", () => {
  it("reads an ISO time with a zone", () => {
    expect(toEpoch("2026-11-27T00:11:01-03:00")).toBe(Date.UTC(2026, 10, 27, 3, 11, 1));
    expect(toEpoch("2026-11-27T03:11:01Z")).toBe(Date.UTC(2026, 10, 27, 3, 11, 1));
  });

  it("reads a time without a zone as local time of this computer", () => {
    expect(toEpoch("2026-11-27T15:29:32")).toBe(new Date(2026, 10, 27, 15, 29, 32).getTime());
  });

  it("reads fractions of a second and is NaN for text that is not a time", () => {
    expect(toEpoch("2026-11-27T00:11:01.123456-03:00")).toBe(Date.UTC(2026, 10, 27, 3, 11, 1, 123));
    expect(toEpoch("")).toBeNaN();
    expect(toEpoch("soon")).toBeNaN();
  });

  it("accepts the offset without a colon and a space between date and time, and rejects a bare date or number", () => {
    expect(toEpoch("2026-11-27T00:11:01-0300")).toBe(Date.UTC(2026, 10, 27, 3, 11, 1));
    expect(toEpoch("2026-11-27 15:29:32")).toBe(new Date(2026, 10, 27, 15, 29, 32).getTime());
    expect(toEpoch("2026-11-27")).toBeNaN();
    expect(toEpoch("5")).toBeNaN();
  });
});
