import "server-only";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { runEventsToEvents, scanRunToEvents, sendLogToEvents, toEpoch } from "./events";
import { readJsonlFile } from "./jsonl";
import type { Paths } from "./paths";
import type { LocalSnapshot, RunMeta } from "./types";

type Row = Record<string, unknown>;

function isRow(value: unknown): value is Row {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function num(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

/** A JSON file holding one object. Missing is quiet; unreadable, corrupt or not an object counts one skipped. */
export function readJsonObject(path: string): { value: Row | null; skipped: number } {
  let raw: string;
  try {
    raw = readFileSync(path, "utf8");
  } catch (error) {
    const code = (error as NodeJS.ErrnoException | null)?.code;
    return { value: null, skipped: code === "ENOENT" || code === "ENOTDIR" ? 0 : 1 };
  }
  try {
    const parsed: unknown = JSON.parse(raw);
    return isRow(parsed) ? { value: parsed, skipped: 0 } : { value: null, skipped: 1 };
  } catch {
    return { value: null, skipped: 1 };
  }
}

function readSender(sendDir: string, now: Date) {
  const { value, skipped } = readJsonObject(join(sendDir, "state.json"));
  const breaker = isRow(value?.breaker) ? value.breaker : {};
  const nowSeconds = now.getTime() / 1000;
  const pausedHosts: LocalSnapshot["pausedHosts"] = [];
  for (const [host, entry] of Object.entries(isRow(value?.hosts) ? value.hosts : {})) {
    const until = isRow(entry) ? entry.paused_until : undefined;
    if (typeof until === "number" && until > nowSeconds) {
      pausedHosts.push({ host, minutesLeft: Math.ceil((until - nowSeconds) / 60) });
    }
  }
  pausedHosts.sort((a, b) => (a.host < b.host ? -1 : a.host > b.host ? 1 : 0));
  return { breaker: { tripped: breaker.tripped === true, fails: num(breaker.fails) }, pausedHosts, skipped };
}

/** A run's `meta.json` content as a `RunMeta`; null when its status is not a known one. `folderName` stands in for a missing id. */
export function toRunMeta(raw: Row, folderName: string): RunMeta | null {
  const status = raw.status;
  if (status !== "running" && status !== "ok" && status !== "failed" && status !== "stopped") return null;
  return {
    id: text(raw.id) || folderName,
    type: text(raw.type) || "other",
    started: text(raw.started),
    total: num(raw.total),
    status,
    done: num(raw.done),
    ok: num(raw.ok),
    fail: num(raw.fail),
    updated: text(raw.updated),
    note: text(raw.note),
  };
}

/** `<runsDir>/<id>/meta.json` and `events.jsonl`. A folder without meta.json is a run that is just starting. */
function readRuns(runsDir: string) {
  const runs: RunMeta[] = [];
  const eventsByRun: Record<string, unknown[]> = {};
  let skipped = 0;
  let folders: string[];
  try {
    folders = readdirSync(runsDir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
      .sort();
  } catch {
    return { runs, eventsByRun, skipped };
  }
  for (const folder of folders) {
    const meta = readJsonObject(join(runsDir, folder, "meta.json"));
    skipped += meta.skipped;
    if (!meta.value) continue;
    const run = toRunMeta(meta.value, folder);
    if (!run) {
      skipped += 1;
      continue;
    }
    const events = readJsonlFile(join(runsDir, folder, "events.jsonl"));
    skipped += events.skipped;
    eventsByRun[run.id] = events.rows;
    runs.push(run);
  }
  const startedAt = (run: RunMeta) => toEpoch(run.started) || 0;
  runs.sort((a, b) => startedAt(a) - startedAt(b) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return { runs, eventsByRun, skipped };
}

/**
 * What the machine itself knows: the send log and sender state, the scan log and the wave registry. Files that do
 * not exist are empty, never an error. `sendLogSkipped` counts the send log's lines that could not be used; `skipped`
 * counts the same for everything else (scan log, runs, state file). `now` is a parameter so tests fix the clock.
 */
export function readLocal(paths: Paths, now: Date = new Date()): LocalSnapshot {
  const sender = readSender(paths.sendDir, now);

  const sendRows = readJsonlFile(join(paths.sendDir, "log.jsonl"));
  const sendLog = sendLogToEvents(sendRows.rows);

  const scanRows = readJsonlFile(join(paths.dataDir, "scan-runs.jsonl"));
  const scan = scanRunToEvents(scanRows.rows);

  const { runs, eventsByRun, skipped: runsSkipped } = readRuns(paths.runsDir);
  const runEvents = runEventsToEvents(runs, eventsByRun);
  const runRowCount = Object.values(eventsByRun).reduce((sum, rows) => sum + rows.length, 0);

  return {
    sendLog,
    sendLogSkipped: sendRows.skipped + (sendRows.rows.length - sendLog.length),
    breaker: sender.breaker,
    pausedHosts: sender.pausedHosts,
    scan,
    runs,
    runEvents,
    skipped:
      sender.skipped +
      scanRows.skipped +
      (scanRows.rows.length - scan.length) +
      runsSkipped +
      (runRowCount - runEvents.length),
  };
}
