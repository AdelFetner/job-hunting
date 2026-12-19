"use client";

import { useEffect, useState } from "react";
import { BestOffers } from "../components/BestOffers";
import { clock, eventKey, instantOf, sheetAge } from "../components/format";
import { NeedsYou } from "../components/NeedsYou";
import { Numbers } from "../components/Numbers";
import { Recent } from "../components/Recent";
import { Sending } from "../components/Sending";
import { StatusLine, type Connection } from "../components/StatusLine";
import { Wave } from "../components/Wave";
import type { DashboardState } from "../lib/state";
import type { OpsEvent } from "../lib/types";

const RECENT_LIMIT = 20;
const STATE_POLL_MS = 15_000;
/** While the state says the Sheet could not be read, it is asked again this soon (the service spaces real failures out). */
const SHEET_RETRY_MS = 3_000;
/** A burst of events asks for one state refresh, this long after the last of them. */
const REFRESH_DELAY_MS = 600;
const FRESH_MS = 1_500;

/**
 * The newest `limit` events of both lists, newest first, each event once (same time and text). `current` is newest
 * first as the page holds it; `incoming` is oldest first as the stream sends it. When times tie the incoming event
 * comes first, and an event whose time cannot be read goes last. Neither list is changed. `zone` is the zone of the
 * computer that runs the dashboard: it places the send log's times, which carry none, so every browser sorts alike.
 */
export function mergeEvents(current: OpsEvent[], incoming: OpsEvent[], limit: number, zone: string): OpsEvent[] {
  const seen = new Set<string>();
  const merged: { event: OpsEvent; at: number }[] = [];
  for (const event of [...[...incoming].reverse(), ...current]) {
    const key = eventKey(event);
    if (seen.has(key)) continue;
    seen.add(key);
    const at = instantOf(event.ts, zone);
    merged.push({ event, at: Number.isFinite(at) ? at : Number.NEGATIVE_INFINITY });
  }
  merged.sort((a, b) => (a.at === b.at ? 0 : b.at > a.at ? 1 : -1));
  return merged.slice(0, Math.max(0, limit)).map(({ event }) => event);
}

export interface Refresher {
  /** Asks for the state now. A failed request changes nothing. */
  refresh(): Promise<void>;
  /** Cancels the pending retry and ignores any answer still on its way. */
  stop(): void;
}

/**
 * Keeps the state fresh on request. While the state in hand says the Sheet could not be read, it asks once more after
 * `retryMs` so a recovered Sheet shows within seconds instead of at the next 15 second tick. There is never more than
 * one retry pending, a retry that finds the Sheet still down arms the next one only after its own answer, and a request
 * that fails outright arms nothing (the regular poll covers it). `load` answers null when the request failed.
 */
export function createRefresher(opts: {
  initial: DashboardState;
  load: () => Promise<DashboardState | null>;
  apply: (state: DashboardState) => void;
  retryMs: number;
}): Refresher {
  let stopped = false;
  let cancelRetry = (): void => {};

  function arm(state: DashboardState): void {
    cancelRetry();
    cancelRetry = (): void => {};
    if (stopped || state.sheet.error === null) return;
    const timer = setTimeout(() => void refresh(), opts.retryMs);
    cancelRetry = () => clearTimeout(timer);
  }

  async function refresh(): Promise<void> {
    const next = await opts.load();
    if (stopped || next === null) return;
    opts.apply(next);
    arm(next);
  }

  arm(opts.initial);
  return {
    refresh,
    stop() {
      stopped = true;
      cancelRetry();
    },
  };
}

/**
 * The whole screen for one state, laid out to fit the window: the field of the status (the sentence, its level and the
 * way into the Sheet), the strip of numbers, and three columns (what needs you, sending and the wave; the best offers;
 * the log). The same inputs always give the same first markup (the offers and the log start on All); the filters are
 * the only state the zones keep.
 */
export function Board({
  state,
  recent,
  connection,
  fresh,
  zone,
}: {
  state: DashboardState;
  recent: OpsEvent[];
  connection: Connection;
  fresh: string | null;
  zone: string;
}) {
  // The counts by status and tier and the offers come from the jobs read: without it there is nothing real to count.
  const hasSheetData = state.sheet.ok || state.sheet.ageSeconds !== null;
  return (
    <main className="app">
      <StatusLine
        status={state.status}
        connection={connection}
        sheetError={state.sheet.error}
        sheetUrl={state.sheetUrl}
        updated={clock(state.generatedAt, state.generatedAt, zone, true)}
        sheetRead={sheetAge(state.sheet.ageSeconds)}
        sendingOn={state.control?.enabled === true}
      />
      <div className="board">
        <div className="column-a">
          <NeedsYou cases={state.needsYou} sheetOk={state.sheet.ok} sheetUrl={state.sheetUrl} queueGid={state.sheetTabs.queue} />
          <Sending
            control={state.control}
            today={state.today}
            breaker={state.breaker}
            pausedHosts={state.pausedHosts}
            waveActive={state.wave?.active === true}
            lastAssisted={state.lastAssisted}
            sheetUrl={state.sheetUrl}
            controlGid={state.sheetTabs.control}
            now={state.generatedAt}
            zone={zone}
          />
          <Wave wave={state.wave} now={state.generatedAt} zone={zone} />
        </div>
        <Numbers funnel={state.funnel} tiers={state.tiers} available={hasSheetData} />
        <BestOffers offers={state.best} available={hasSheetData} now={state.generatedAt} zone={zone} />
        <Recent events={recent} names={state.names} now={state.generatedAt} zone={zone} fresh={fresh} />
      </div>
    </main>
  );
}

function isOpsEvent(value: unknown): value is OpsEvent {
  if (typeof value !== "object" || value === null) return false;
  const { ts, text, level } = value as Record<string, unknown>;
  return typeof ts === "string" && typeof text === "string" && typeof level === "string";
}

/** The events of one stream message: a list (backlog) or a single event (ops). Anything unreadable gives none. */
function parseEvents(data: unknown): OpsEvent[] {
  if (typeof data !== "string") return [];
  try {
    const value: unknown = JSON.parse(data);
    return (Array.isArray(value) ? value : [value]).filter(isOpsEvent);
  } catch {
    return [];
  }
}

function isState(value: unknown): value is DashboardState {
  if (typeof value !== "object" || value === null) return false;
  const state = value as Partial<Record<keyof DashboardState, unknown>>;
  return (
    typeof state.generatedAt === "string" &&
    typeof state.status === "object" &&
    state.status !== null &&
    typeof state.funnel === "object" &&
    typeof state.tiers === "object" &&
    typeof state.sheet === "object" &&
    state.sheet !== null &&
    Array.isArray(state.needsYou) &&
    Array.isArray(state.best) &&
    Array.isArray(state.recent) &&
    typeof state.sheetTabs === "object" &&
    state.sheetTabs !== null &&
    typeof state.names === "object" &&
    state.names !== null
  );
}

/** `/api/state` as the page can use it, or null when the server did not answer or answered something else. */
async function loadState(): Promise<DashboardState | null> {
  try {
    const response = await fetch("/api/state", { cache: "no-store" });
    if (!response.ok) return null;
    const next: unknown = await response.json();
    return isState(next) ? next : null;
  } catch {
    return null; // the server is not answering: the connection indicator says so and the next tick tries again
  }
}

/**
 * The page in the browser. It shows the state the server rendered, asks `/api/state` again every 15 seconds (and soon
 * after an event, so the wave moves with its events, and every 3 seconds while the Sheet could not be read), and
 * follows `/api/events`: new events go to the top of Recent and the newest one is highlighted for 1.5 seconds. The
 * connection reads `live` or `offline`. `zone` is the time zone of the server, used for every time on the page.
 */
export default function Live({ initial, zone }: { initial: DashboardState; zone: string }) {
  const [state, setState] = useState(initial);
  const [recent, setRecent] = useState(() => mergeEvents(initial.recent, [], RECENT_LIMIT, zone));
  const [connection, setConnection] = useState<Connection>("connecting");
  const [fresh, setFresh] = useState<string | null>(null);

  useEffect(() => {
    let refreshTimer: number | undefined;
    let freshTimer: number | undefined;

    const refresher = createRefresher({
      initial,
      retryMs: SHEET_RETRY_MS,
      load: loadState,
      apply: (next) => {
        setState(next);
        setRecent((held) => mergeEvents(next.recent, [...held].reverse(), RECENT_LIMIT, zone));
      },
    });
    const poll = window.setInterval(() => void refresher.refresh(), STATE_POLL_MS);
    const source = new EventSource("/api/events");
    source.onopen = () => setConnection("live");
    source.onerror = () => setConnection("offline");
    source.addEventListener("backlog", (message) => {
      const events = parseEvents((message as MessageEvent).data);
      if (events.length > 0) setRecent((held) => mergeEvents(held, events, RECENT_LIMIT, zone));
    });
    source.addEventListener("ops", (message) => {
      const events = parseEvents((message as MessageEvent).data);
      if (events.length === 0) return;
      setRecent((held) => mergeEvents(held, events, RECENT_LIMIT, zone));
      setFresh(eventKey(events[events.length - 1]));
      window.clearTimeout(freshTimer);
      freshTimer = window.setTimeout(() => setFresh(null), FRESH_MS);
      window.clearTimeout(refreshTimer);
      refreshTimer = window.setTimeout(() => void refresher.refresh(), REFRESH_DELAY_MS);
    });

    return () => {
      refresher.stop();
      window.clearInterval(poll);
      window.clearTimeout(refreshTimer);
      window.clearTimeout(freshTimer);
      source.close();
    };
    // `initial` and `zone` are the server's first answer: they are read once, when the page mounts.
  }, []);

  return <Board state={state} recent={recent} connection={connection} fresh={fresh} zone={zone} />;
}
