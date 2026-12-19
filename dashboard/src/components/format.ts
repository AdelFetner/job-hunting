import { toEpoch } from "../lib/events";
import type { Level, OpsEvent } from "../lib/types";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MINUTE_MS = 60_000;

export const NO_SHEET_DATA = "No Sheet data yet.";

export function sentenceCase(text: string): string {
  return text.slice(0, 1).toUpperCase() + text.slice(1);
}

/** Offer text is untrusted and can be any length: keep at most `max` characters, the last one an ellipsis when cut. */
export function clip(text: string, max: number): string {
  if (text.length <= max) return text;
  let end = max - 1;
  const last = text.charCodeAt(end - 1);
  if (last >= 0xd800 && last <= 0xdbff) end -= 1; // never end on half of a surrogate pair
  return `${text.slice(0, end)}\u2026`;
}

/** The address as a link target, only when it is a web address. `javascript:`, `data:` and relative values give null. */
export function safeUrl(value: string | null | undefined): string | null {
  if (typeof value !== "string" || value === "") return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

/**
 * A link into the Sheet: one tab when its id (`gid`) is known, at the cell `range` when given ("I7"), else the
 * workbook. Null without a usable Sheet address.
 */
export function sheetLink(sheetUrl: string | null, gid: number | null, range = ""): string | null {
  const base = safeUrl(sheetUrl);
  if (base === null || gid === null) return base;
  const url = new URL(base);
  url.hash = range === "" ? `gid=${gid}` : `gid=${gid}&range=${range}`;
  return url.href;
}

export function plural(count: number, one: string, many: string): string {
  return count === 1 ? one : many;
}

/**
 * The zone the page prints times in: the host's own zone when the runtime can use it, `UTC` otherwise. A host with
 * no zone configured reports an empty name, `Etc/Unknown` or a name `Intl` rejects, and the page must still render.
 */
export function usableZone(zone: string | null | undefined): string {
  if (typeof zone !== "string" || zone === "" || zone === "Etc/Unknown") return "UTC";
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: zone });
    return zone;
  } catch {
    return "UTC";
  }
}

const NUMBER = new Intl.NumberFormat("en-US");

/** A count with thousands grouped. The locale is fixed so the server and the browser print the same text. */
export function count(value: number): string {
  return NUMBER.format(value);
}

const pad = (value: number): string => String(value).padStart(2, "0");

interface Wall {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
}

const WALL_FORMATS = new Map<string, Intl.DateTimeFormat>();

/** The calendar and clock reading of the instant `epoch` in the named zone. */
function wallIn(epoch: number, zone: string): Wall {
  let format = WALL_FORMATS.get(zone);
  if (format === undefined) {
    format = new Intl.DateTimeFormat("en-US", {
      timeZone: zone,
      hourCycle: "h23",
      year: "numeric",
      month: "numeric",
      day: "numeric",
      hour: "numeric",
      minute: "numeric",
      second: "numeric",
    });
    WALL_FORMATS.set(zone, format);
  }
  const wall: Wall = { year: 0, month: 0, day: 0, hour: 0, minute: 0, second: 0 };
  for (const part of format.formatToParts(new Date(epoch))) {
    if (part.type in wall) wall[part.type as keyof Wall] = Number(part.value);
  }
  return wall;
}

/** An ISO time as the logs write it: the zone (`Z`, `-03:00`) is the last group and is missing in the send log. */
const ISO_PARTS = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:[.,]\d+)?(Z|[+-]\d{2}:?\d{2})?$/i;

/**
 * The instant of `ts` in epoch milliseconds, or NaN when it is not a time. A time with a zone is exact. One without
 * (the send log) is read as wall time in `zone`, never in the zone of whoever runs this, so the server and every browser
 * come to the same instant.
 */
export function instantOf(ts: string, zone: string): number {
  const exact = toEpoch(ts);
  const parts = Number.isFinite(exact) ? ISO_PARTS.exec(ts) : null;
  if (parts === null) return Number.NaN;
  if (parts[7] !== undefined) return exact;
  const asUtc = Date.UTC(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3]), Number(parts[4]), Number(parts[5]), Number(parts[6] ?? 0));
  const offsetAt = (epoch: number): number => {
    const wall = wallIn(epoch, zone);
    return Date.UTC(wall.year, wall.month - 1, wall.day, wall.hour, wall.minute, wall.second) - epoch;
  };
  const first = asUtc - offsetAt(asUtc);
  return asUtc - offsetAt(first); // the second pass settles the hours around a clock change
}

/**
 * The time of `ts` on the clock of `zone` ("13:42", with seconds on request). The zone is always explicit: the page
 * shows the time of the computer that runs the dashboard, whatever the zone of the browser, and the server render and
 * the browser print the same text. Events from another day than `now` carry the day ("Nov 26 21:05"). Empty when `ts`
 * is not a time.
 */
export function clock(ts: string, now: string, zone: string, seconds = false): string {
  const at = instantOf(ts, zone);
  if (!Number.isFinite(at)) return "";
  const wall = wallIn(at, zone);
  const time = `${pad(wall.hour)}:${pad(wall.minute)}${seconds ? `:${pad(wall.second)}` : ""}`;
  const reference = instantOf(now, zone);
  if (!Number.isFinite(reference)) return time;
  const today = wallIn(reference, zone);
  const sameDay = wall.year === today.year && wall.month === today.month && wall.day === today.day;
  return sameDay ? time : `${MONTHS[wall.month - 1]} ${wall.day} ${time}`;
}

/** How long before `now` the time `ts` was, in words ("2 min ago"). Empty when either is not a time. */
export function ago(ts: string, now: string, zone: string): string {
  const at = instantOf(ts, zone);
  const reference = instantOf(now, zone);
  if (!Number.isFinite(at) || !Number.isFinite(reference)) return "";
  return agoWords(reference - at);
}

function agoWords(elapsedMs: number): string {
  const minutes = Math.floor(Math.max(0, elapsedMs) / MINUTE_MS);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} ${plural(hours, "hour", "hours")} ago`;
  const days = Math.floor(hours / 24);
  return `${days} ${plural(days, "day", "days")} ago`;
}

/** A Sheet read older than this is worth a word next to Updated: a fresh read is a few seconds old. */
const STALE_SHEET_SECONDS = 60;

/** How old the oldest Sheet read is ("16 hours ago"), or empty while it is fresh or there is none. */
export function sheetAge(ageSeconds: number | null): string {
  return ageSeconds === null || ageSeconds <= STALE_SHEET_SECONDS ? "" : agoWords(ageSeconds * 1000);
}

/** The time of `ts` on the clock of `zone` without its day ("13:42"). Empty when `ts` is not a time. */
export function timeOf(ts: string, zone: string): string {
  const at = instantOf(ts, zone);
  if (!Number.isFinite(at)) return "";
  const wall = wallIn(at, zone);
  return `${pad(wall.hour)}:${pad(wall.minute)}`;
}

/** The calendar day of `ts` in `zone` ("2026-11-27"): what the events of one day share. Empty when `ts` is not a time. */
export function dayKey(ts: string, zone: string): string {
  const at = instantOf(ts, zone);
  if (!Number.isFinite(at)) return "";
  const wall = wallIn(at, zone);
  return `${wall.year}-${pad(wall.month)}-${pad(wall.day)}`;
}

const DAY_MS = 86_400_000;

/**
 * The heading of a group of events: "Today", "Yesterday" or the date ("Nov 25", with the year when it is not the year of
 * `now`). Days are the calendar days of `zone`, so they are right across a clock change. Empty when either time is unreadable.
 */
export function dayLabel(ts: string, now: string, zone: string): string {
  const at = instantOf(ts, zone);
  const reference = instantOf(now, zone);
  if (!Number.isFinite(at) || !Number.isFinite(reference)) return "";
  const wall = wallIn(at, zone);
  const today = wallIn(reference, zone);
  const days = Math.round((Date.UTC(today.year, today.month - 1, today.day) - Date.UTC(wall.year, wall.month - 1, wall.day)) / DAY_MS);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  const date = `${MONTHS[wall.month - 1]} ${wall.day}`;
  return wall.year === today.year ? date : `${date} ${wall.year}`;
}

/**
 * How long ago an offer was posted, in the shortest honest unit: "3d" up to two weeks, "6w" up to two months, then "4mo".
 * `posted` is the Sheet's date ("2026-11-20"); empty when it is not a real date. A date of today (or later) is "today".
 */
export function postedAge(posted: string, now: string, zone: string): string {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(posted.trim());
  const reference = instantOf(now, zone);
  if (parts === null || !Number.isFinite(reference)) return "";
  const [year, month, day] = [Number(parts[1]), Number(parts[2]), Number(parts[3])];
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return "";
  const today = wallIn(reference, zone);
  const days = Math.round((Date.UTC(today.year, today.month - 1, today.day) - date.getTime()) / DAY_MS);
  if (days <= 0) return "today";
  if (days < 14) return `${days}d`;
  if (days < 60) return `${Math.floor(days / 7)}w`;
  return `${Math.floor(days / 30)}mo`;
}

const LEVEL_CLASS: Record<Level, string> = { go: "level-go", watch: "level-watch", stop: "level-stop", info: "level-info" };

/** The class of a level; anything that is not a known level reads as plain `info`. */
export function levelClass(level: string): string {
  return Object.hasOwn(LEVEL_CLASS, level) ? LEVEL_CLASS[level as Level] : LEVEL_CLASS.info;
}

/** What makes two events the same one: their time and their text. */
export function eventKey(event: Pick<OpsEvent, "ts" | "text">): string {
  return `${event.ts}|${event.text}`;
}
