import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { readLocal } from "./local";
import { resolvePaths } from "./paths";

// The instant the fixtures call "now" (epoch seconds 1795804800), so paused_until values have a known distance.
const NOW = new Date(1795804800 * 1000);
const SNAPSHOT = resolve(import.meta.dirname, "__fixtures__", "snapshot");
const pathsFor = (dataDir: string) => resolvePaths({ JOBS_DATA_DIR: dataDir }, resolve("job-hunting", "dashboard"));

let tmp = "";
beforeEach(() => {
  tmp = mkdtempSync(join(tmpdir(), "dashboard-local-"));
});
afterEach(() => {
  rmSync(tmp, { recursive: true, force: true });
});

function write(rel: string, text: string): void {
  const file = join(tmp, rel);
  mkdirSync(join(file, ".."), { recursive: true });
  writeFileSync(file, text, "utf8");
}

describe("readLocal with the saved snapshot", () => {
  const local = readLocal(pathsFor(SNAPSHOT), NOW);

  it("reads the breaker", () => {
    expect(local.breaker).toEqual({ tripped: false, fails: 2 });
  });

  it("lists paused hosts with the minutes left rounded up, without the expired ones", () => {
    expect(local.pausedHosts).toEqual([
      { host: "job-boards.greenhouse.io", minutesLeft: 1 },
      { host: "jobs.ashbyhq.com", minutesLeft: 3 },
    ]);
  });

  it("turns the send log into events, oldest first", () => {
    expect(local.sendLog).toHaveLength(5);
    expect(local.sendLog.every((e) => e.source === "send" && e.raw === "dry")).toBe(true);
    expect(local.sendLog.map((e) => e.ts)).toEqual([...local.sendLog.map((e) => e.ts)].sort());
    expect(local.sendLog[1].text).toContain("9bf09eb68a");
    expect(local.sendLog[1].text).toContain("eligibility unclear");
    expect(local.sendLogSkipped).toBe(0);
  });

  it("turns the scan log into events and counts its corrupt line as skipped", () => {
    expect(local.scan).toHaveLength(1);
    expect(local.scan[0]).toMatchObject({ source: "scan", level: "go" });
    expect(local.scan[0].text).toContain("7269 found");
    expect(local.skipped).toBe(1);
  });

  it("reads the runs and their events", () => {
    expect(local.runs).toEqual([
      {
        id: "2026-11-27-triage-1",
        type: "triage",
        started: "2026-11-27T13:20:00-03:00",
        total: 27,
        status: "running",
        done: 14,
        ok: 14,
        fail: 0,
        updated: "2026-11-27T13:42:10-03:00",
        note: "batch 14 of 27",
      },
    ]);
    expect(local.runEvents.map((e) => e.text)).toEqual(["Triage wave started", "Triage batch 13 of 27", "Triage batch 14 of 27"]);
    expect(local.runEvents.every((e) => e.runId === "2026-11-27-triage-1")).toBe(true);
  });
});

describe("readLocal with nothing to read", () => {
  const empty = {
    sendLog: [],
    sendLogSkipped: 0,
    breaker: { tripped: false, fails: 0 },
    pausedHosts: [],
    scan: [],
    runs: [],
    runEvents: [],
    skipped: 0,
  };

  it("returns everything empty for an empty data folder", () => {
    expect(readLocal(pathsFor(tmp), NOW)).toEqual(empty);
  });

  it("returns everything empty for a data folder that does not exist", () => {
    expect(readLocal(pathsFor(join(tmp, "nowhere")), NOW)).toEqual(empty);
  });
});

describe("readLocal with odd files", () => {
  it("reports a tripped breaker", () => {
    write("send/state.json", JSON.stringify({ hosts: {}, breaker: { fails: 3, tripped: true } }));
    expect(readLocal(pathsFor(tmp), NOW).breaker).toEqual({ tripped: true, fails: 3 });
  });

  it("reads a state file with no breaker or hosts as a quiet sender", () => {
    write("send/state.json", "{}");
    const local = readLocal(pathsFor(tmp), NOW);
    expect(local.breaker).toEqual({ tripped: false, fails: 0 });
    expect(local.pausedHosts).toEqual([]);
    expect(local.skipped).toBe(0);
  });

  it("counts an unreadable state file as skipped and does not throw", () => {
    write("send/state.json", '{"hosts": {');
    const local = readLocal(pathsFor(tmp), NOW);
    expect(local.breaker).toEqual({ tripped: false, fails: 0 });
    expect(local.skipped).toBe(1);
  });

  it("counts corrupt and unfinished send log lines apart from the other logs", () => {
    write("send/log.jsonl", '{"ts":"2026-11-27T15:00:00","id":"a","kind":"sent","reason":"","detail":""}\nnot json\n{"ts":"2026-11-27T15:01');
    const local = readLocal(pathsFor(tmp), NOW);
    expect(local.sendLog).toHaveLength(1);
    expect(local.sendLogSkipped).toBe(2);
    expect(local.skipped).toBe(0);
  });

  it("counts rows with no usable shape as skipped", () => {
    write("scan-runs.jsonl", '[1]\n{"at":"never"}\n');
    const local = readLocal(pathsFor(tmp), NOW);
    expect(local.scan).toEqual([]);
    expect(local.skipped).toBe(2);
  });

  it("ignores a run folder that has no meta.json yet and counts a corrupt one", () => {
    write("runs/2026-11-27-triage-1/events.jsonl", "");
    write("runs/2026-11-27-triage-2/meta.json", "{");
    const local = readLocal(pathsFor(tmp), NOW);
    expect(local.runs).toEqual([]);
    expect(local.skipped).toBe(1);
  });

  it("counts corrupt lines of a run's events and keeps the good ones", () => {
    write(
      "runs/2026-11-27-send-1/meta.json",
      JSON.stringify({ id: "2026-11-27-send-1", type: "send", started: "2026-11-27T10:00:00-03:00", total: 5, status: "ok", done: 5, ok: 5, fail: 0, updated: "2026-11-27T10:30:00-03:00", note: null }),
    );
    write(
      "runs/2026-11-27-send-1/events.jsonl",
      '{"ts":"2026-11-27T10:00:00-03:00","kind":"start"}\ngarbage\n{"ts":"2026-11-27T10:30:00-03:00","kind":"end","status":"ok"}\n{"ts":"2026-11-27T10:3',
    );
    const local = readLocal(pathsFor(tmp), NOW);
    expect(local.runs[0].note).toBe("");
    expect(local.runEvents.map((e) => e.text)).toEqual(["Send wave started", "Send wave finished"]);
    expect(local.skipped).toBe(2);
  });

  it("drops a run whose status is not one the registry writes", () => {
    write("runs/2026-11-27-send-1/meta.json", JSON.stringify({ id: "2026-11-27-send-1", type: "send", status: "exploded" }));
    const local = readLocal(pathsFor(tmp), NOW);
    expect(local.runs).toEqual([]);
    expect(local.skipped).toBe(1);
  });

  it("lists runs oldest first", () => {
    const meta = (id: string, started: string) =>
      JSON.stringify({ id, type: "triage", started, total: 1, status: "ok", done: 1, ok: 1, fail: 0, updated: started, note: "" });
    write("runs/b/meta.json", meta("2026-11-27-triage-2", "2026-11-27T14:00:00-03:00"));
    write("runs/a/meta.json", meta("2026-11-27-triage-1", "2026-11-27T13:00:00-03:00"));
    expect(readLocal(pathsFor(tmp), NOW).runs.map((r) => r.id)).toEqual(["2026-11-27-triage-1", "2026-11-27-triage-2"]);
  });
});
