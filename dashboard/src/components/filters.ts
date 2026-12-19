import type { Job, OpsEvent } from "../lib/types";
import { count } from "./format";

export type TierFilter = "all" | "top" | "high" | "mid" | "low";
export type SourceFilter = "all" | "send" | "dry" | "scan" | "waves";

/** The offers of one tier in the order they came in; `all` keeps every offer, also those without a tier. */
export function filterOffers(offers: Job[], tier: TierFilter): Job[] {
  return tier === "all" ? offers : offers.filter((offer) => offer.tier === tier);
}

/** A rehearsal of the sender: it filled nothing and sent nothing (`SEND_LABELS.dry` in lib/events.ts). */
export function isDryRun(event: Pick<OpsEvent, "source" | "text">): boolean {
  return event.source === "send" && event.text.startsWith("Dry run of");
}

/**
 * The filter group of an event: the log files call a wave `run`, the page calls it `waves`, and the sender's dry runs
 * have their own group so `send` holds only what really happened to an application.
 */
export function eventGroup(event: Pick<OpsEvent, "source" | "text">): Exclude<SourceFilter, "all"> {
  if (event.source === "run") return "waves";
  return isDryRun(event) ? "dry" : event.source;
}

/** The events of one group in the order they came in; `all` keeps every event. */
export function filterEvents(events: OpsEvent[], group: SourceFilter): OpsEvent[] {
  return group === "all" ? events : events.filter((event) => eventGroup(event) === group);
}

/** How much of the list a view shows, so a filter never looks like missing data. */
export function showing(shown: number, total: number): string {
  return `Showing ${count(shown)} of ${count(total)}`;
}
