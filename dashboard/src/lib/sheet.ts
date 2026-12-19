import "server-only";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Control, Job, QueueRow, SheetTabs, Tier } from "./types";

export interface Fetched<T> {
  data: T | null;
  fetchedAt: number | null;
  error: string | null;
}

export interface SheetClient {
  jobs(): Promise<Fetched<Job[]>>;
  queue(): Promise<Fetched<QueueRow[]>>;
  control(): Promise<Fetched<Control>>;
}

type Row = Record<string, unknown>;

/** What one of the three reads asks for and how its answer becomes typed data. `convert` gives null for a wrong shape. */
interface Spec<T> {
  action: "list" | "queue_list" | "control_get";
  file: string;
  key: "jobs" | "queue" | "control";
  what: string;
  convert(value: unknown): T | null;
}

/** An error whose message is safe to show: it is built here and never carries the token or a response body. */
class SheetError extends Error {}

const DEFAULT_TTL_MS = 20_000;
const DEFAULT_TIMEOUT_MS = 20_000;
const SHEET_URL_PREFIX = "https://docs.google.com/spreadsheets/";
const APPS_SCRIPT_URL_PREFIX = "https://script.google.com/";
const MIN_TOKEN_LENGTH = 32;
const TIERS: readonly Tier[] = ["top", "high", "mid", "low", "ignore"];
const NOT_JSON = "the Sheet did not answer JSON (wrong URL, or the web app is not deployed for Anyone)";

function isRow(value: unknown): value is Row {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Sheet cells arrive as text, but a number or a boolean is read as its text too (like the Python client). */
function text(value: unknown): string {
  if (typeof value === "string") return value;
  if ((typeof value === "number" && Number.isFinite(value)) || typeof value === "boolean") return String(value);
  return "";
}

/** The Sheet only holds known tiers; anything else is "no tier" so the type stays honest. */
function toTier(value: unknown): Tier {
  const tier = text(value).trim().toLowerCase();
  return TIERS.find((known) => known === tier) ?? "";
}

function toJob(row: Row): Job {
  return {
    id: text(row.id),
    tier: toTier(row.tier),
    rank: text(row.rank),
    url: text(row.url),
    company: text(row.company),
    title: text(row.title),
    location: text(row.location),
    status: text(row.status),
    score: text(row.score),
    decision: text(row.decision),
    posted: text(row.posted),
    notes: text(row.notes),
  };
}

/** `row` is the row number in the tab: the web app's `readTab_` lists rows 2 to the last one in order, none left out. */
function toQueueRow(row: Row, rowNumber: number): QueueRow {
  return {
    ts: text(row.ts),
    id: text(row.id),
    company: text(row.company),
    title: text(row.title),
    url: text(row.url),
    reason: text(row.reason),
    detail: text(row.detail),
    options: text(row.options),
    decision: text(row.decision),
    row: rowNumber,
  };
}

/** Digits only and at most `maxDigits` of them, like the server's `controlOf_`; anything else is 0, which closes the gate. */
function count(value: string, maxDigits: number): number {
  return value.length <= maxDigits && /^\d+$/.test(value) ? Number(value) : 0;
}

function toControl(map: Row): Control {
  const cells: Record<string, string> = Object.fromEntries(Object.entries(map).map(([key, value]) => [key, text(value)]));
  const field = (name: string): string => (cells[name] ?? "").trim();
  return {
    enabled: field("enabled").toLowerCase() === "yes",
    capLow: count(field("cap_low"), 4),
    capMid: count(field("cap_mid"), 4),
    perHour: count(field("per_hour"), 6),
    window: field("window"),
  };
}

const JOBS: Spec<Job[]> = {
  action: "list",
  file: "jobs.json",
  key: "jobs",
  what: "jobs list",
  convert: (value) => (Array.isArray(value) ? value.filter(isRow).map(toJob) : null),
};
const QUEUE: Spec<QueueRow[]> = {
  action: "queue_list",
  file: "queue.json",
  key: "queue",
  what: "queue list",
  convert: (value) =>
    Array.isArray(value)
      ? value.flatMap((entry, index) => (isRow(entry) ? [toQueueRow(entry, index + 2)] : []))
      : null,
};
const CONTROL: Spec<Control> = {
  action: "control_get",
  file: "control.json",
  key: "control",
  what: "control map",
  convert: (value) => (isRow(value) ? toControl(value) : null),
};

/** The config file as an object, or null when it is missing, unreadable, not JSON or not an object. Never throws. */
function readConfigFile(configPath: string): Row | null {
  try {
    const parsed: unknown = JSON.parse(readFileSync(configPath, "utf8"));
    return isRow(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** Same rule as `SheetBackend._load` in scripts/jobs.py: the token only goes to a script.google.com web app, and a real one is long. */
function readCredentials(configPath: string): { url: string; token: string } {
  const config = readConfigFile(configPath);
  if (!config || !Object.hasOwn(config, "url") || !Object.hasOwn(config, "token")) {
    throw new SheetError(`Sheet config ${configPath} is missing or invalid (it needs a url and a token)`);
  }
  const { url, token } = config;
  if (typeof url !== "string" || !url.startsWith(APPS_SCRIPT_URL_PREFIX) || typeof token !== "string" || token.length < MIN_TOKEN_LENGTH) {
    throw new SheetError(
      `Sheet config ${configPath}: url must be a script.google.com web app and the token at least ${MIN_TOKEN_LENGTH} chars`,
    );
  }
  return { url, token };
}

/** The optional `sheetUrl` of the config (not a secret): only a Google spreadsheet link counts. Never throws. */
export function sheetUrlFromConfig(configPath: string): string | null {
  const url = readConfigFile(configPath)?.sheetUrl;
  return typeof url === "string" && url.startsWith(SHEET_URL_PREFIX) ? url : null;
}

/** A tab id (`gid`) as the config may hold it: a whole number, or digits in a string. */
function tabGid(value: unknown): number | null {
  if (typeof value === "number" && Number.isSafeInteger(value) && value >= 0) return value;
  if (typeof value === "string" && /^\d{1,12}$/.test(value.trim())) return Number(value.trim());
  return null;
}

/**
 * The optional `sheetTabs` of the config (not a secret): the ids of the `queue` and `control` tabs, the number after
 * `#gid=` in the address of each tab, so the page can link straight to them. A missing or odd id is null. Never throws.
 */
export function sheetTabsFromConfig(configPath: string): SheetTabs {
  const tabs = readConfigFile(configPath)?.sheetTabs;
  if (!isRow(tabs)) return { queue: null, control: null };
  return { queue: tabGid(tabs.queue), control: tabGid(tabs.control) };
}

/** A short, plain error code from a thrown value (ENOTFOUND, ECONNRESET), or null. Never the message, which may echo a request. */
function codeOf(error: unknown): string | null {
  if (!isRow(error)) return null;
  const { code } = error;
  if (typeof code === "string" && /^[A-Z][A-Z0-9_]{2,30}$/.test(code)) return code;
  return codeOf(error.cause);
}

/** The error code a server answered, cut down to plain characters with the token removed. */
function serverCode(value: unknown, token: string): string {
  const raw = token === "" ? text(value) : text(value).split(token).join("");
  return raw.replace(/[^\w .:-]/g, "").trim().slice(0, 40) || "unknown";
}

function parseJson(body: string, notJson: string): unknown {
  try {
    return JSON.parse(body);
  } catch {
    throw new SheetError(notJson);
  }
}

function unwrap<T>(payload: unknown, spec: Spec<T>, token: string): T {
  if (!isRow(payload) || typeof payload.ok !== "boolean") throw new SheetError("unexpected answer from the Sheet");
  if (!payload.ok) throw new SheetError(`the Sheet refused the request: ${serverCode(payload.error, token)}`);
  const data = spec.convert(payload[spec.key]);
  if (data === null) throw new SheetError(`unexpected answer from the Sheet (no ${spec.what})`);
  return data;
}

function readFixture(file: string): string {
  try {
    return readFileSync(file, "utf8");
  } catch {
    throw new SheetError(`fixture ${file} is missing or unreadable`);
  }
}

/**
 * Read-only access to the Sheet's `list`, `queue_list` and `control_get`, cached per action for `ttlMs` (measured with
 * `now`). Each read is one request even when called at the same time. When a read fails, the last good data comes back
 * with its old `fetchedAt` and an `error`; before any good data, `data` is null. The error text never holds the token
 * or a response body. With `fixturesDir`, the same answers are read from `jobs.json`, `queue.json` and `control.json`
 * there and nothing touches the network or the config.
 */
export function createSheetClient(opts: {
  configPath: string;
  fixturesDir?: string | null;
  fetchImpl?: typeof fetch;
  now?: () => number;
  ttlMs?: number;
  timeoutMs?: number;
}): SheetClient {
  const now = opts.now ?? Date.now;
  const ttlMs = opts.ttlMs ?? DEFAULT_TTL_MS;
  const timeoutMs = opts.timeoutMs ?? DEFAULT_TIMEOUT_MS;

  /** One POST. The timeout covers the headers and the body, and wins even over a fetch that ignores its abort signal. */
  async function post(url: string, token: string, action: string): Promise<string> {
    const controller = new AbortController();
    let stopTimer = (): void => {};
    const timedOut = new Promise<never>((_resolve, reject) => {
      const timer = setTimeout(() => {
        reject(new SheetError(`the Sheet request timed out after ${timeoutMs} ms`));
        controller.abort();
      }, timeoutMs);
      stopTimer = () => clearTimeout(timer);
    });
    const exchange = async (): Promise<string> => {
      let response: Response;
      let body: string;
      try {
        response = await (opts.fetchImpl ?? fetch)(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token, action }),
          redirect: "follow",
          signal: controller.signal,
        });
        body = await response.text();
      } catch (error) {
        const code = codeOf(error);
        throw new SheetError(code ? `network error (${code})` : "network error");
      }
      if (!response.ok) throw new SheetError(`the Sheet answered HTTP ${response.status}`);
      return body;
    };
    try {
      return await Promise.race([exchange(), timedOut]);
    } finally {
      stopTimer();
    }
  }

  async function load<T>(spec: Spec<T>): Promise<T> {
    if (opts.fixturesDir) {
      const file = join(opts.fixturesDir, spec.file);
      return unwrap(parseJson(readFixture(file), `fixture ${file} is not JSON`), spec, "");
    }
    const { url, token } = readCredentials(opts.configPath);
    return unwrap(parseJson(await post(url, token, spec.action), NOT_JSON), spec, token);
  }

  function reader<T>(spec: Spec<T>): () => Promise<Fetched<T>> {
    const slot: { data: T | null; fetchedAt: number | null; inflight: Promise<Fetched<T>> | null } = { data: null, fetchedAt: null, inflight: null };

    async function refresh(): Promise<Fetched<T>> {
      try {
        slot.data = await load(spec);
        slot.fetchedAt = now();
        return { data: slot.data, fetchedAt: slot.fetchedAt, error: null };
      } catch (error) {
        const message = error instanceof SheetError ? error.message : "unexpected error while reading the Sheet";
        return { data: slot.data, fetchedAt: slot.fetchedAt, error: message };
      }
    }

    return () => {
      if (slot.data !== null && slot.fetchedAt !== null) {
        const age = now() - slot.fetchedAt;
        if (age >= 0 && age < ttlMs) return Promise.resolve({ data: slot.data, fetchedAt: slot.fetchedAt, error: null });
      }
      slot.inflight ??= refresh().finally(() => {
        slot.inflight = null;
      });
      return slot.inflight;
    };
  }

  return { jobs: reader(JOBS), queue: reader(QUEUE), control: reader(CONTROL) };
}
