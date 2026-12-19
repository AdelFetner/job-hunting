import type { Level, OpsEvent, RunMeta, SendEvent } from "./types";

/** Reasons that count against the sender's breaker (TECHNICAL in scripts/sendlimits.py). */
const TECHNICAL_REASONS: Record<string, true> = {
  captcha: true,
  "rate limited": true,
  "send failed": true,
  "outcome unknown": true,
};
/**
 * Failures in a row that trip the sender's breaker. The sender's state file holds only the running count, so this is
 * a copy of `_MAX_FAILS` in scripts/sendlimits.py: change both together.
 */
export const BREAKER_MAX_FAILS = 3;
const TEXT_MAX = 240;
const ISO_TIME = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}([.,]\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/i;

type Row = Record<string, unknown>;

/**
 * Epoch in milliseconds. A time with a zone ("2026-11-27T00:11:01-03:00", the scan log and the run files) is exact;
 * one without ("2026-11-27T15:29:32", the send log) is local time of this computer. NaN when it is not an ISO time.
 */
export function toEpoch(ts: string): number {
  return typeof ts === "string" && ISO_TIME.test(ts) ? Date.parse(ts.replace(",", ".")) : Number.NaN;
}

function isRow(value: unknown): value is Row {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** Offer text is untrusted: one line, clipped. It stays plain text; the page escapes it. */
function oneLine(text: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  if (flat.length <= TEXT_MAX) return flat;
  let cut = flat.slice(0, TEXT_MAX - 3);
  if (/[\ud800-\udbff]$/.test(cut)) cut = cut.slice(0, -1);
  return `${cut}...`;
}

function sentenceCase(text: string): string {
  const word = text.trim() || "other";
  return word[0].toUpperCase() + word.slice(1);
}

/** Oldest first; events with the same time keep their input order. */
export function byTime<T extends OpsEvent>(events: T[]): T[] {
  return events
    .map((event) => ({ event, at: toEpoch(event.ts) }))
    .sort((a, b) => a.at - b.at)
    .map(({ event }) => event);
}

const SEND_LABELS: Record<string, string> = {
  dry: "Dry run of",
  sent: "Sent",
  queued: "Queued",
  ignored: "Ignored",
  unknown: "Unknown outcome for",
  refused: "Refused",
  waiting: "Waiting to send",
  warn: "Warning on",
};

function sendLevel(kind: string, reason: string): Level {
  if (kind === "sent") return "go";
  if (kind === "queued" || kind === "unknown") {
    return Object.hasOwn(TECHNICAL_REASONS, reason.trim().toLowerCase()) ? "stop" : "watch";
  }
  if (kind === "warn") return "watch";
  return "info";
}

/**
 * Rows of `send/log.jsonl`: `{ts, id, kind, reason, detail}`, local time without a zone. `raw` keeps the log's `kind`,
 * `sendId` its `id` and `detail` its `detail`, for the server only.
 */
export function sendLogToEvents(rows: unknown[]): SendEvent[] {
  const events: SendEvent[] = [];
  for (const row of rows) {
    if (!isRow(row) || !Number.isFinite(toEpoch(str(row.ts)))) continue;
    const kind = str(row.kind);
    const id = str(row.id);
    const reason = str(row.reason);
    const detail = str(row.detail);
    const label = Object.hasOwn(SEND_LABELS, kind) ? SEND_LABELS[kind] : kind ? sentenceCase(kind) : "Log entry";
    let text = id ? `${label} ${id}` : label;
    if (reason && !(kind === "dry" && reason.toLowerCase() === "dry run")) text += `: ${reason}`;
    if (detail) text += reason ? ` (${detail})` : `: ${detail}`;
    events.push({
      ts: str(row.ts),
      source: "send",
      kind: "result",
      type: "send",
      runId: "",
      text: oneLine(text),
      level: sendLevel(kind, reason),
      raw: kind,
      sendId: id,
      detail,
    });
  }
  return byTime(events);
}

/** The event as `/api/state` and the stream send it: without the log's own fields, which no component reads. */
export function publicEvent({ raw: _raw, sendId: _sendId, detail: _detail, ...event }: SendEvent): OpsEvent {
  return event;
}

/** Rows of `scan-runs.jsonl`: `{at, dry_run, company, note, receipt: {found, added, errors, ...}}`, time with a zone. */
export function scanRunToEvents(rows: unknown[]): OpsEvent[] {
  const events: OpsEvent[] = [];
  for (const row of rows) {
    if (!isRow(row) || !Number.isFinite(toEpoch(str(row.at)))) continue;
    const receipt = isRow(row.receipt) ? row.receipt : {};
    const found = count(receipt.found);
    const added = count(receipt.added);
    const failed = Array.isArray(receipt.errors) ? receipt.errors.length : 0;
    const company = str(row.company);
    const head = `${row.dry_run === true ? "Dry scan" : "Scan"}${company ? ` of ${company}` : ""}`;
    let text: string;
    let level: Level;
    if (found === null || added === null) {
      const note = str(row.note);
      text = `${head} ended without a receipt${note ? `: ${note}` : ""}`;
      level = "watch";
    } else {
      text = `${head} finished: ${found} found, ${added} added`;
      if (failed > 0) text += `, ${failed} ${failed === 1 ? "source" : "sources"} failed`;
      level = failed > 0 ? "watch" : "go";
    }
    events.push({ ts: str(row.at), source: "scan", kind: "result", type: "scan", runId: "", text: oneLine(text), level });
  }
  return byTime(events);
}

const END_WORDS: Record<string, { word: string; level: Level }> = {
  ok: { word: "finished", level: "go" },
  failed: { word: "failed", level: "stop" },
  stopped: { word: "stopped", level: "watch" },
};

/** Lines of `runs/<id>/events.jsonl` (`{ts, kind: start | progress | end, done, status, ...}`), keyed by run id. */
export function runEventsToEvents(runs: RunMeta[], eventsByRun: Record<string, unknown[]>): OpsEvent[] {
  const events: OpsEvent[] = [];
  for (const run of runs) {
    const rows = Object.hasOwn(eventsByRun, run.id) ? eventsByRun[run.id] : [];
    const type = sentenceCase(run.type);
    for (const row of rows) {
      if (!isRow(row) || !Number.isFinite(toEpoch(str(row.ts)))) continue;
      const kind = str(row.kind);
      let text: string;
      let level: Level = "info";
      if (kind === "start") {
        text = `${type} wave started`;
      } else if (kind === "progress") {
        const done = count(row.done);
        if (done === null) text = `${type} wave progress`;
        else if (run.total > 0) text = `${type} batch ${done} of ${run.total}`;
        else text = `${type} ${done} ${done === 1 ? "batch" : "batches"} done`;
      } else if (kind === "end") {
        const reported = str(row.status);
        const end = END_WORDS[Object.hasOwn(END_WORDS, reported) ? reported : run.status];
        text = `${type} wave ${end?.word ?? "ended"}`;
        level = end?.level ?? "info";
      } else {
        continue;
      }
      events.push({ ts: str(row.ts), source: "run", kind: kind as OpsEvent["kind"], type: run.type, runId: run.id, text, level });
    }
  }
  return byTime(events);
}
