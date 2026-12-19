import "server-only";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { byTime, publicEvent, runEventsToEvents, scanRunToEvents, sendLogToEvents } from "./events";
import { tailFromOffset } from "./jsonl";
import { readJsonObject, readLocal, toRunMeta } from "./local";
import { resolvePaths, type Paths } from "./paths";
import { createSheetClient, sheetTabsFromConfig, sheetUrlFromConfig, type Fetched } from "./sheet";
import { buildState, type DashboardState } from "./state";
import type { Control, Job, LocalSnapshot, OpsEvent, QueueRow } from "./types";

/** How long a state request waits for the Sheet before it answers with what it already knows. */
const DEADLINE_MS = 4_000;
/** After a failed read of a source it is not asked again for this long (the web app locks its script on every call). */
const BACKOFF_MS = 8_000;
const TIMED_OUT = "Sheet read timed out";
const FIXTURES_WARNING = "dashboard: serving fixtures, not live data";

const EMPTY_LOCAL: LocalSnapshot = {
  sendLog: [],
  sendLogSkipped: 0,
  breaker: { tripped: false, fails: 0 },
  pausedHosts: [],
  scan: [],
  runs: [],
  runEvents: [],
  skipped: 0,
};

export interface StateDeps {
  paths?: Paths;
  fetchImpl?: typeof fetch;
  /** The clock in epoch milliseconds, for the Sheet cache, the failure backoff and `generatedAt`. */
  now?: () => number;
  deadlineMs?: number;
  backoffMs?: number;
  /** The local files reader; a throw is treated as "nothing local". */
  readLocal?: (paths: Paths, now: Date) => LocalSnapshot;
}

export interface StateService {
  getState(): Promise<DashboardState>;
}

/** A timer that resolves `passed` once; `cancel` frees it so a fast answer leaves nothing pending. */
function startDeadline(ms: number): { passed: Promise<void>; cancel: () => void } {
  let cancel = (): void => {};
  const passed = new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms);
    cancel = () => clearTimeout(timer);
  });
  return { passed, cancel };
}

/**
 * One Sheet read as the page needs it. Last good data is kept here, so a read that is too slow or that failed still
 * has something to show. A read that outlives the deadline is not abandoned: it finishes on its own and updates the
 * data. A slow read is not a failed one: when the deadline passes and there is good data, it is answered as it is
 * (its `fetchedAt` carries the age) with no error, unless the last finished read of that source had failed, which
 * stays the error. Only a source that has never answered shows the timeout. After a failure the source is left alone
 * for `backoffMs` and answers the last good data with the error.
 */
function guardedRead<T>(
  read: () => Promise<Fetched<T>>,
  clock: () => number,
  backoffMs: number,
): (deadline: Promise<void>) => Promise<Fetched<T>> {
  let good: { data: T; fetchedAt: number | null } | null = null;
  let failure: { error: string; retryAt: number } | null = null;
  let inflight: Promise<Fetched<T>> | null = null;

  const known = (error: string | null): Fetched<T> => ({ data: good?.data ?? null, fetchedAt: good?.fetchedAt ?? null, error });

  async function load(): Promise<Fetched<T>> {
    let result: Fetched<T>;
    try {
      result = await read();
    } catch {
      result = { data: null, fetchedAt: null, error: "unexpected error while reading the Sheet" };
    }
    if (result.data !== null) good = { data: result.data, fetchedAt: result.fetchedAt };
    failure = result.error === null ? null : { error: result.error, retryAt: clock() + backoffMs };
    return known(result.error);
  }

  return (deadline) => {
    if (failure !== null) {
      const wait = failure.retryAt - clock();
      if (wait > 0 && wait <= backoffMs) return Promise.resolve(known(failure.error)); // a clock that jumped back does not stretch it
    }
    inflight ??= load().finally(() => {
      inflight = null;
    });
    const slow = (): Fetched<T> => (good === null ? known(TIMED_OUT) : known(failure?.error ?? null));
    return Promise.race([inflight, deadline.then(slow)]);
  };
}

/** A state service with its own Sheet client and its own memory of the last good reads. */
export function createStateService(deps: StateDeps = {}): StateService {
  const paths = deps.paths ?? resolvePaths();
  const clock = deps.now ?? Date.now;
  const deadlineMs = deps.deadlineMs ?? DEADLINE_MS;
  const backoffMs = deps.backoffMs ?? BACKOFF_MS;
  const readLocalFiles = deps.readLocal ?? readLocal;

  if (paths.fixturesDir) console.warn(FIXTURES_WARNING);
  const sheet = createSheetClient({ configPath: paths.configPath, fixturesDir: paths.fixturesDir, fetchImpl: deps.fetchImpl, now: clock });
  const sheetUrl = sheetUrlFromConfig(paths.configPath);
  const sheetTabs = sheetTabsFromConfig(paths.configPath);
  const jobs = guardedRead(() => sheet.jobs(), clock, backoffMs);
  const queue = guardedRead(() => sheet.queue(), clock, backoffMs);
  const control = guardedRead(() => sheet.control(), clock, backoffMs);

  async function readSheet(): Promise<{ jobs: Fetched<Job[]>; queue: Fetched<QueueRow[]>; control: Fetched<Control> }> {
    const deadline = startDeadline(deadlineMs);
    try {
      const [jobsRead, queueRead, controlRead] = await Promise.all([jobs(deadline.passed), queue(deadline.passed), control(deadline.passed)]);
      return { jobs: jobsRead, queue: queueRead, control: controlRead };
    } finally {
      deadline.cancel();
    }
  }

  return {
    async getState() {
      const reads = await readSheet();
      const now = new Date(clock());
      let local: LocalSnapshot;
      try {
        local = readLocalFiles(paths, now);
      } catch {
        local = EMPTY_LOCAL;
      }
      return buildState({ ...reads, local, sheetUrl, sheetTabs }, now);
    },
  };
}

/**
 * The page bundle and the `/api/state` route bundle each load this module on their own, so a module variable would
 * give every bundle its own service (its own Sheet cache and its own fixtures warning). The one service lives on
 * `globalThis` under a namespaced key, which every bundle of the process shares.
 */
export const STATE_SERVICE_KEY = Symbol.for("job-hunting.dashboard.state-service");

/**
 * The dashboard state. Without `deps` it uses the one service of this process (one Sheet client, one cache). With
 * `deps` it builds a service for that call, which is what tests need; tests that follow several calls keep a
 * `createStateService` instead. Never throws: a Sheet or disk failure shows up inside the state.
 */
export function getState(deps?: StateDeps): Promise<DashboardState> {
  if (deps) return createStateService(deps).getState();
  return sharedService().getState();
}

/** The service of this process, built on first use. */
export function sharedService(): StateService {
  const store = globalThis as unknown as Record<symbol, StateService | undefined>;
  return (store[STATE_SERVICE_KEY] ??= createStateService());
}

// ---- the live event stream ----

/** The browser gets this many of the latest events when it connects. */
const BACKLOG_SIZE = 20;
const POLL_MS = 1_000;
const KEEPALIVE_MS = 15_000;

/** Each line as JSON; a line that is not JSON is skipped (a corrupt line never stops the stream). */
function parseLines(lines: string[]): unknown[] {
  const rows: unknown[] = [];
  for (const line of lines) {
    try {
      rows.push(JSON.parse(line));
    } catch {
      // skipped
    }
  }
  return rows;
}

/** New events of one file followed by byte offset. Complete lines only: a line still being written waits. */
function tailEvents(path: string, offsets: Map<string, number>, toEvents: (rows: unknown[]) => OpsEvent[]): OpsEvent[] {
  const { lines, offset } = tailFromOffset(path, offsets.get(path) ?? 0);
  offsets.set(path, offset);
  return toEvents(parseLines(lines));
}

/**
 * New events of every `runs/<id>/events.jsonl`, found again on each call so folders created later are followed.
 * Lines of a wave whose `meta.json` cannot be read yet stay unread (offset kept) and come out on a later call.
 */
function tailRuns(runsDir: string, offsets: Map<string, number>): OpsEvent[] {
  let folders: string[];
  try {
    folders = readdirSync(runsDir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
      .sort();
  } catch {
    return [];
  }
  const events: OpsEvent[] = [];
  for (const folder of folders) {
    const path = join(runsDir, folder, "events.jsonl");
    const { lines, offset } = tailFromOffset(path, offsets.get(path) ?? 0);
    if (lines.length === 0) {
      offsets.set(path, offset);
      continue;
    }
    const meta = readJsonObject(join(runsDir, folder, "meta.json")).value;
    const run = meta === null ? null : toRunMeta(meta, folder);
    if (run === null) continue;
    offsets.set(path, offset);
    events.push(...runEventsToEvents([run], { [run.id]: parseLines(lines) }));
  }
  return events;
}

/** Everything new since `offsets` across the send log, the scan log and the wave logs, oldest first. */
function newEvents(paths: Paths, offsets: Map<string, number>): OpsEvent[] {
  return byTime([
    ...tailEvents(join(paths.sendDir, "log.jsonl"), offsets, (rows) => sendLogToEvents(rows).map(publicEvent)),
    ...tailEvents(join(paths.dataDir, "scan-runs.jsonl"), offsets, scanRunToEvents),
    ...tailRuns(paths.runsDir, offsets),
  ]);
}

const encoder = new TextEncoder();

function frame(event: string, data: unknown): Uint8Array {
  return encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
}

export interface StreamDeps {
  paths?: Paths;
  /** The request's signal: when it aborts the stream closes and its timers are cleared. */
  signal?: AbortSignal;
}

/**
 * Server-Sent Events of what the files record. First an `event: backlog` with the last 20 events (oldest first),
 * then one `event: ops` for each new event, found by reading the files once a second from the last byte known.
 * A `: keepalive` comment goes out every 15 s. The timers are cleared when the client cancels or `signal` aborts.
 */
export function eventStream(deps: StreamDeps = {}): ReadableStream<Uint8Array> {
  const paths = deps.paths ?? resolvePaths();
  const { signal } = deps;
  const offsets = new Map<string, number>();
  let stop = (_close: boolean): void => {};

  return new ReadableStream<Uint8Array>({
    start(controller) {
      if (signal?.aborted) {
        controller.close();
        return;
      }
      let open = true;
      const timers: (() => void)[] = [];
      const onAbort = () => stop(true);
      stop = (close) => {
        if (!open) return;
        open = false;
        for (const clear of timers) clear();
        signal?.removeEventListener("abort", onAbort);
        if (close) {
          try {
            controller.close();
          } catch {
            // already closed by the consumer
          }
        }
      };
      signal?.addEventListener("abort", onAbort, { once: true });

      controller.enqueue(frame("backlog", newEvents(paths, offsets).slice(-BACKLOG_SIZE)));

      const poll = setInterval(() => {
        if (!open) return;
        try {
          for (const event of newEvents(paths, offsets)) controller.enqueue(frame("ops", event));
        } catch {
          // An exception inside a timer would take the server down: end this connection, the browser reconnects.
          console.error("dashboard: event stream closed after an internal error");
          stop(true);
        }
      }, POLL_MS);
      const keepalive = setInterval(() => {
        if (open) controller.enqueue(encoder.encode(": keepalive\n\n"));
      }, KEEPALIVE_MS);
      timers.push(
        () => clearInterval(poll),
        () => clearInterval(keepalive),
      );
    },
    cancel() {
      stop(false);
    },
  });
}
