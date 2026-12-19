import { BREAKER_MAX_FAILS, publicEvent, toEpoch } from "./events";
import type { Fetched } from "./sheet";
import type { Control, Job, Level, LocalSnapshot, OpsEvent, QueueRow, RunMeta, SendEvent, SheetTabs } from "./types";
import { windowHours } from "./window";

export interface Wave {
  run: RunMeta;
  active: boolean;
}

/**
 * The newest send the person finished in the browser (a send log line whose detail starts with `assisted:`): `sent`
 * when they said it went through, `not sent` when they said they did not send it, `unclear` for anything else (not
 * sure, no answer, or an older line that only says it was not confirmed), where the form may have gone out.
 */
export interface LastAssisted {
  ts: string;
  id: string;
  company: string;
  outcome: "sent" | "not sent" | "unclear";
  detail: string;
}

export interface DashboardState {
  generatedAt: string;
  sheet: { ok: boolean; ageSeconds: number | null; error: string | null };
  control: Control | null;
  breaker: { tripped: boolean; fails: number };
  pausedHosts: { host: string; minutesLeft: number }[];
  today: { sent: number; queued: number; ignored: number; unknown: number };
  funnel: { found: number; triaged: number; validated: number; applied: number; ignored: number };
  tiers: { top: number; high: number; mid: number; low: number };
  needsYou: QueueRow[];
  best: Job[];
  wave: Wave | null;
  status: { sentence: string; level: Level };
  recent: OpsEvent[];
  sheetUrl: string | null;
  sheetTabs: SheetTabs;
  /** The company of each offer that a send event in `recent` names, when the Sheet knows it: the log only has ids. */
  names: Record<string, string>;
  lastAssisted: LastAssisted | null;
}

const BEST_LIMIT = 25;
const RECENT_LIMIT = 20;
const MINUTE_MS = 60_000;
/** The server cuts `cap_low` and `cap_mid` to these (CAP_CEILING in Code.gs), so the page shows what is enforced. */
const CAP_CEILING = { low: 100, mid: 20 } as const;
/** Statuses of an offer that is no longer waiting for an application. */
const CLOSED_STATUSES: Record<string, true> = {
  applied: true,
  sending: true,
  replied: true,
  interview: true,
  offer: true,
  rejected: true,
  "no-reply": true,
  skipped: true,
  closed: true,
};
const TIER_ORDER: Record<string, number> = { top: 0, high: 1, mid: 2, low: 3 };
const NO_TIER = 4;
const BREAKER_SENTENCE = `Sending is paused after ${BREAKER_MAX_FAILS} failures in a row. Ask your agent to check the log and resume it.`;
const ASSISTED = /^assisted:\s*/i;
const NAME_MAX = 60;

const OUTCOME_UNKNOWN = "outcome unknown";
/**
 * The whole words that decide a case and the cases each fits (QUEUE_WORDS in apps-script/Code.gs): "unknown" only an
 * `outcome unknown` case, "other" every case but that one, "any" every case. `answer: <text>` is matched by its prefix.
 */
const DECISION_WORDS: Record<string, "any" | "unknown" | "other"> = {
  "send as is": "any",
  retry: "other",
  "went out": "unknown",
  "did not go out": "unknown",
  manual: "any",
  ignore: "any",
};

/**
 * A decision the server counts as taken, ignoring case and outer spaces: "send as is", "retry" and "answer: <text>"
 * release the case to the sender, "went out" and "did not go out" settle an `outcome unknown` row, "ignore" and
 * "manual" tell the sender to leave the offer alone. A word that does not fit the case (retry on an outcome unknown,
 * went out on anything else), a bare "answer:" and anything else, a typo included, leave the case open.
 */
function isDecided(row: QueueRow): boolean {
  const lower = row.decision.trim().toLowerCase();
  if (lower.startsWith("answer:")) return lower.slice("answer:".length).trim() !== "";
  if (!Object.hasOwn(DECISION_WORDS, lower)) return false;
  const fits = DECISION_WORDS[lower];
  const unknown = row.reason === OUTCOME_UNKNOWN;
  return fits === "any" || (fits === "unknown") === unknown;
}

/** Cases of `queue` still waiting for the user: the LATEST row of each id decides; output follows the id's first appearance. */
export function openCases(rows: QueueRow[]): QueueRow[] {
  const latest = new Map<string, QueueRow>();
  for (const row of rows) latest.set(row.id, row); // re-setting a key keeps its first position
  return [...latest.values()].filter((row) => !isDecided(row));
}

/** A Sheet cell as a number; empty or unreadable is null. */
function numeric(cell: string): number | null {
  const text = cell.trim();
  if (text === "") return null;
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
}

/** Larger first, blanks last. */
function byDescending(a: number | null, b: number | null): number {
  if (a === b) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return b - a;
}

/** Open offers, best first: tier (top, high, mid, low, no tier), then rank, then score. Same order as the Sheet's Panel. */
export function bestOpenOffers(jobs: Job[], limit: number = BEST_LIMIT): Job[] {
  return jobs
    .filter((job) => job.tier !== "ignore" && !Object.hasOwn(CLOSED_STATUSES, job.status))
    .map((job) => ({
      job,
      tier: Object.hasOwn(TIER_ORDER, job.tier) ? TIER_ORDER[job.tier] : NO_TIER,
      score: numeric(job.score),
      rank: numeric(job.rank),
    }))
    .sort((a, b) => a.tier - b.tier || byDescending(a.rank, b.rank) || byDescending(a.score, b.score))
    .slice(0, Math.max(0, limit))
    .map(({ job }) => job);
}

function countFunnel(jobs: Job[]): DashboardState["funnel"] {
  const funnel = { found: 0, triaged: 0, validated: 0, applied: 0, ignored: 0 };
  for (const job of jobs) {
    if (job.status === "found") funnel.found += 1;
    else if (job.status === "triaged") funnel.triaged += 1;
    else if (job.status === "validated") funnel.validated += 1;
    else if (job.status === "applied") funnel.applied += 1;
    if (job.tier === "ignore") funnel.ignored += 1;
  }
  return funnel;
}

function countTiers(jobs: Job[]): DashboardState["tiers"] {
  const tiers = { top: 0, high: 0, mid: 0, low: 0 };
  for (const job of jobs) {
    if (job.tier === "top" || job.tier === "high" || job.tier === "mid" || job.tier === "low") tiers[job.tier] += 1;
  }
  return tiers;
}

/** Send results from the machine's local day, by the log's own kind (`SendEvent.raw`). Dry runs, refusals and warnings are not outcomes. */
function countToday(sendLog: SendEvent[], now: Date): DashboardState["today"] {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1).getTime();
  const today = { sent: 0, queued: 0, ignored: 0, unknown: 0 };
  for (const event of sendLog) {
    const at = toEpoch(event.ts);
    if (!(at >= start && at < end)) continue;
    if (event.raw === "sent") today.sent += 1;
    else if (event.raw === "queued") today.queued += 1;
    else if (event.raw === "ignored") today.ignored += 1;
    else if (event.raw === "unknown") today.unknown += 1;
  }
  return today;
}

/** When a wave last moved: its `updated`, else its `started`. */
function movedAt(run: RunMeta): number {
  const updated = toEpoch(run.updated);
  if (Number.isFinite(updated)) return updated;
  const started = toEpoch(run.started);
  return Number.isFinite(started) ? started : Number.NEGATIVE_INFINITY;
}

/** The most recently moved run; on a tie the later one in the list (the list is oldest first) wins. */
function mostRecent(runs: RunMeta[]): RunMeta | null {
  let found: RunMeta | null = null;
  for (const run of runs) {
    if (found === null || movedAt(run) >= movedAt(found)) found = run;
  }
  return found;
}

function pickWave(runs: RunMeta[]): Wave | null {
  const active = mostRecent(runs.filter((run) => run.status === "running"));
  if (active) return { run: active, active: true };
  const last = mostRecent(runs.filter((run) => run.status !== "running"));
  return last ? { run: last, active: false } : null;
}

function sentenceCase(word: string): string {
  const text = word.trim() || "other";
  return text.slice(0, 1).toUpperCase() + text.slice(1);
}

/** Same wording as the Wave card: a wave started with `--total 0` has no known size, so never "3 of 0 batches". */
function waveProgress(run: RunMeta): string {
  if (run.total > 0) return `${run.done} of ${run.total} ${run.total === 1 ? "batch" : "batches"}`;
  return `${run.done} ${run.done === 1 ? "batch" : "batches"} done`;
}

/** Any failed Sheet read (jobs, queue or control) makes the sentence amber: what is hidden may be a case that needs attention. */
function sheetFailure(reads: Fetched<unknown>[], now: Date): DashboardState["status"] | null {
  const failing = reads.filter((read) => read.error !== null);
  if (failing.length === 0) return null;
  const times = failing.map((read) => (read.data !== null ? read.fetchedAt : null));
  if (times.some((time) => time === null)) {
    return { sentence: "Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.", level: "watch" };
  }
  const oldest = Math.min(...(times as number[]));
  const minutes = Math.max(1, Math.floor((now.getTime() - oldest) / MINUTE_MS));
  const unit = minutes === 1 ? "minute" : "minutes";
  return { sentence: `Couldn't read the Sheet. Showing data from ${minutes} ${unit} ago.`, level: "watch" };
}

/** An offer's company as one short line of the sentence, or "" when the row has none. */
function shortName(company: string): string {
  const flat = company.replace(/\s+/g, " ").trim();
  return flat.length <= NAME_MAX ? flat : `${flat.slice(0, NAME_MAX - 3)}...`;
}

/** The open cases in words, for the front of the sentence: the one company when there is one case. */
function casesSentence(cases: QueueRow[]): string | null {
  if (cases.length === 0) return null;
  if (cases.length > 1) return `${cases.length} cases need your decision in the queue tab.`;
  const name = shortName(cases[0].company);
  return name === "" ? "1 case needs your decision in the queue tab." : `${name} needs your decision in the queue tab.`;
}

/**
 * The sentence across the top, the most urgent thing first: a tripped breaker, an unreadable Sheet, then the cases
 * that wait for a decision, whether real sends can go out and the wave running. Sending left on with no wave running is
 * amber: anything that runs the sender then sends for real.
 */
function statusOf(input: {
  breaker: { tripped: boolean };
  reads: Fetched<unknown>[];
  control: Control | null;
  wave: Wave | null;
  cases: QueueRow[];
  now: Date;
}): DashboardState["status"] {
  const { breaker, reads, control, wave, cases, now } = input;
  const unreadable = sheetFailure(reads, now);
  const needs = casesSentence(cases);
  if (breaker.tripped) {
    return { sentence: unreadable === null && needs !== null ? `${BREAKER_SENTENCE} ${needs}` : BREAKER_SENTENCE, level: "stop" };
  }
  if (unreadable !== null) return unreadable;

  const waveActive = wave?.active === true;
  const leftOn = control !== null && control.enabled && !waveActive;
  let sending = "Sending status is unknown.";
  if (control !== null && !control.enabled) sending = "Sending is off.";
  else if (control !== null && waveActive) sending = "Sending is on.";
  else if (leftOn) {
    const hours = windowHours(control.window);
    sending = hours === null ? "Sending is still on." : `Sending is still on, so real sends can go out ${hours}.`;
  }
  const running = wave?.active ? `${sentenceCase(wave.run.type)} wave running, ${waveProgress(wave.run)}.` : null;
  const parts = [needs, sending, running, needs === null && running === null ? "Nothing needs you." : null];
  return {
    sentence: parts.filter((part) => part !== null).join(" "),
    level: needs !== null || leftOn ? "watch" : "go",
  };
}

/**
 * The `limit` newest events of all sources, newest first, and the offer id of each send event among them. Events with
 * an unreadable time cannot be placed and are left out.
 */
function newestEvents(local: LocalSnapshot, limit: number): { events: OpsEvent[]; sendIds: string[] } {
  const tagged = [
    ...local.sendLog.map((event) => ({ event: publicEvent(event), sendId: event.sendId })),
    ...[...local.scan, ...local.runEvents].map((event) => ({ event, sendId: "" })),
  ];
  const timed = tagged
    .map((entry) => ({ ...entry, at: toEpoch(entry.event.ts) }))
    .filter(({ at }) => Number.isFinite(at))
    .reverse(); // the sort is stable, so of two events at the same time the one appended later comes first
  timed.sort((a, b) => b.at - a.at);
  const newest = timed.slice(0, limit);
  return { events: newest.map(({ event }) => event), sendIds: newest.map(({ sendId }) => sendId).filter((id) => id !== "") };
}

/** The company of each offer id the Sheet knows: the jobs list's name wins over the queue's. */
function companiesById(jobs: Job[], queue: QueueRow[]): Map<string, string> {
  const companies = new Map<string, string>();
  for (const row of [...queue, ...jobs]) {
    const name = shortName(row.company);
    if (row.id !== "" && name !== "") companies.set(row.id, name); // the jobs list comes last, so it wins
  }
  return companies;
}

function pickLastAssisted(sendLog: SendEvent[], companies: Map<string, string>): LastAssisted | null {
  for (let index = sendLog.length - 1; index >= 0; index -= 1) {
    const event = sendLog[index]; // the log is oldest first
    if (!ASSISTED.test(event.detail) || !["sent", "queued", "unknown"].includes(event.raw)) continue;
    const detail = event.detail.replace(ASSISTED, "");
    let outcome: LastAssisted["outcome"] = "unclear";
    if (event.raw === "sent") outcome = "sent";
    else if (event.raw === "queued" && /did not send/i.test(detail)) outcome = "not sent";
    return { ts: event.ts, id: event.sendId, company: companies.get(event.sendId) ?? "", outcome, detail };
  }
  return null;
}

/** The oldest of the Sheet reads that hold data, in whole seconds before `now`; null while the jobs list has none. */
function sheetAge(reads: Fetched<unknown>[], jobs: Fetched<unknown>, now: Date): number | null {
  if (jobs.fetchedAt === null) return null;
  const times = reads.map((read) => read.fetchedAt).filter((time): time is number => time !== null);
  return Math.max(0, Math.floor((now.getTime() - Math.min(...times)) / 1000));
}

/** What the page shows. Pure: the Sheet reads, the local snapshot and the clock all come in as arguments. */
export function buildState(
  input: {
    jobs: Fetched<Job[]>;
    queue: Fetched<QueueRow[]>;
    control: Fetched<Control>;
    local: LocalSnapshot;
    sheetUrl: string | null;
    sheetTabs: SheetTabs;
  },
  now: Date,
): DashboardState {
  const { jobs, queue, local } = input;
  const jobRows = jobs.data ?? [];
  const cases = openCases(queue.data ?? []);
  const wave = pickWave(local.runs);
  const control = input.control.data
    ? {
        ...input.control.data,
        capLow: Math.min(input.control.data.capLow, CAP_CEILING.low),
        capMid: Math.min(input.control.data.capMid, CAP_CEILING.mid),
      }
    : null;
  const errors = [jobs.error, queue.error, input.control.error];
  const reads = [jobs, queue, input.control];
  const companies = companiesById(jobRows, queue.data ?? []);
  const recent = newestEvents(local, RECENT_LIMIT);

  return {
    generatedAt: now.toISOString(),
    sheet: {
      ok: errors.every((error) => error === null),
      ageSeconds: sheetAge(reads, jobs, now),
      error: errors.find((error) => error !== null) ?? null,
    },
    control,
    breaker: { ...local.breaker },
    pausedHosts: local.pausedHosts.map((entry) => ({ ...entry })),
    today: countToday(local.sendLog, now),
    funnel: countFunnel(jobRows),
    tiers: countTiers(jobRows),
    needsYou: cases,
    best: bestOpenOffers(jobRows),
    wave,
    status: statusOf({ breaker: local.breaker, reads, control, wave, cases, now }),
    recent: recent.events,
    sheetUrl: input.sheetUrl,
    sheetTabs: { ...input.sheetTabs },
    names: Object.fromEntries(
      recent.sendIds.flatMap((id) => {
        const name = companies.get(id);
        return name === undefined ? [] : [[id, name]];
      }),
    ),
    lastAssisted: pickLastAssisted(local.sendLog, companies),
  };
}
