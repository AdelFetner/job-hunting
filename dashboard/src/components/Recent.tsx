import { useState } from "react";
import type { OpsEvent } from "../lib/types";
import { plainDryRun, splitEvent } from "./eventParts";
import { filterEvents, isDryRun, type SourceFilter } from "./filters";
import { clip, dayKey, dayLabel, eventKey, timeOf } from "./format";
import { Panel } from "./Panel";
import { Segmented } from "./Segmented";

const EMPTY = "No events yet. Scans, waves and send results will show up here as they happen.";
const EMPTY_GROUP: Record<Exclude<SourceFilter, "all">, string> = {
  send: "No real sends among the latest events. Dry runs have their own filter.",
  dry: "No dry runs among the latest events.",
  scan: "No events from this source yet.",
  waves: "No events from this source yet.",
};
const SOURCE_OPTIONS: readonly { value: SourceFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "send", label: "Send" },
  { value: "dry", label: "Dry runs" },
  { value: "scan", label: "Scan" },
  { value: "waves", label: "Waves" },
];

/** Two lines with the same time and text read as one event (and could not be told apart as list items). */
function distinct(events: OpsEvent[]): OpsEvent[] {
  const seen = new Set<string>();
  return events.filter((event) => {
    const key = eventKey(event);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

interface Day {
  key: string;
  label: string;
  events: OpsEvent[];
}

/** The events newest first, cut into runs of one calendar day. Events with a time that cannot be read share one run, without a heading. */
function byDay(events: OpsEvent[], now: string, zone: string): Day[] {
  const days: Day[] = [];
  for (const event of events) {
    const key = dayKey(event.ts, zone);
    const last = days[days.length - 1];
    if (last !== undefined && last.key === key) last.events.push(event);
    else days.push({ key, label: dayLabel(event.ts, now, zone), events: [event] });
  }
  return days;
}

/**
 * The keys of the batch lines of a wave that have a newer batch line of a wave right above them. A wave writes one line
 * per batch, and fourteen of them in a row, all in weight, push what matters (a send, a failure) out of sight: only the
 * newest line of such a run keeps its weight and the older ones read as plain text. Nothing is dropped or reworded.
 */
function olderProgress(events: OpsEvent[]): Set<string> {
  const older = new Set<string>();
  const isBatch = (event: OpsEvent): boolean => event.source === "run" && event.kind === "progress";
  for (let index = 1; index < events.length; index += 1) {
    if (isBatch(events[index]) && isBatch(events[index - 1])) older.add(eventKey(events[index]));
  }
  return older;
}

/**
 * The small shape in front of an event that needs eyes: a triangle for a warning, a square for a stop. Each has its own
 * outline, so the two are told apart without the color (amber, red). The text stays in ink.
 */
function Mark({ level }: { level: OpsEvent["level"] }) {
  if (level === "stop") return <span className="mark mark-stop" role="img" aria-label="Stopped" />;
  if (level === "watch") return <span className="mark mark-watch" role="img" aria-label="Warning" />;
  return <span className="mark" aria-hidden="true" />;
}

/** One line of the log: an event, or a run of dry runs in a row folded into one quiet line. */
type Line = { event: OpsEvent; dryRuns?: undefined } | { event?: undefined; dryRuns: OpsEvent[] };

/**
 * Two or more dry runs in a row read as one line: they sent nothing, and twenty of them would push the real results
 * out of sight. A lone dry run stays, in grey. Used only in the All view; the Dry runs filter lists each one.
 */
function foldDryRuns(events: OpsEvent[]): Line[] {
  const lines: Line[] = [];
  for (const event of events) {
    const last = lines[lines.length - 1];
    if (!isDryRun(event)) lines.push({ event });
    else if (last?.dryRuns !== undefined) last.dryRuns.push(event);
    else if (last?.event !== undefined && isDryRun(last.event)) lines[lines.length - 1] = { dryRuns: [last.event, event] };
    else lines.push({ event });
  }
  return lines;
}

/**
 * The latest events of one source (or all), a heading for each day and, in each line, the time, what happened (in
 * weight), to what (in grey) and the result (in weight). A send names the company when the Sheet knows the id
 * (`names`); the line's tooltip keeps the id. Dry runs read in grey and in words, and in the All view a run of them is
 * one line that opens the Dry runs filter. `fresh` is the key of the one that just arrived: it gets the highlight that
 * fades.
 */
export function RecentPanel({
  events,
  names = {},
  now,
  zone,
  fresh,
  group,
  onGroup,
}: {
  events: OpsEvent[];
  names?: Record<string, string>;
  now: string;
  zone: string;
  fresh: string | null;
  group: SourceFilter;
  onGroup: (group: SourceFilter) => void;
}) {
  if (events.length === 0) {
    return (
      <Panel id="recent-title" title="Recent" className="panel-recent" empty>
        <p className="empty">{EMPTY}</p>
      </Panel>
    );
  }
  const visible = distinct(filterEvents(events, group));
  const older = olderProgress(visible);
  const renderEvent = (event: OpsEvent) => {
    const key = eventKey(event);
    const dry = isDryRun(event);
    const text = clip(event.text, 240);
    const quiet = older.has(key) || (dry && group === "all");
    const classes = [key === fresh ? "fresh" : "", dry ? "dry" : ""].filter((name) => name !== "").join(" ");
    return (
      <li key={key} className={classes || undefined}>
        <Mark level={event.level} />
        <time dateTime={event.ts}>{timeOf(event.ts, zone)}</time>
        <span className="text" title={text}>
          {splitEvent(event, dry ? plainDryRun(text) : text).map((part, position) => {
            const role = quiet && (part.role === "verb" || part.role === "result") ? "quiet" : part.role;
            const company = event.source === "send" && part.role === "subject" && Object.hasOwn(names, part.text) ? names[part.text] : "";
            return (
              <span className={`part-${role}`} key={position}>
                {company ? clip(company, 60) : part.text}
              </span>
            );
          })}
        </span>
      </li>
    );
  };
  return (
    <Panel
      id="recent-title"
      title="Recent"
      className="panel-recent"
      aside={<Segmented label="Filter by source" options={SOURCE_OPTIONS} value={group} onChange={onGroup} />}
    >
      {visible.length === 0 ? (
        <p className="empty">{group === "all" ? EMPTY : EMPTY_GROUP[group]}</p>
      ) : (
        <div className="log">
          {byDay(visible, now, zone).map((day, index) => (
            <div className="day-group" key={`${day.key}|${index}`}>
              {day.label === "" ? null : <h3 className="day">{day.label}</h3>}
              <ul className="recent">
                {(group === "all" ? foldDryRuns(day.events) : day.events.map((event): Line => ({ event }))).map((line) =>
                  line.event !== undefined ? (
                    renderEvent(line.event)
                  ) : (
                    <li key={`dry|${eventKey(line.dryRuns[0])}`} className="dry dry-fold">
                      <Mark level="info" />
                      <time dateTime={line.dryRuns[0].ts}>{timeOf(line.dryRuns[0].ts, zone)}</time>
                      <span className="text">
                        <span className="part-quiet">{line.dryRuns.length} dry runs, nothing was sent. </span>
                        <button type="button" className="link-button" onClick={() => onGroup("dry")}>
                          Show them
                        </button>
                      </span>
                    </li>
                  ),
                )}
              </ul>
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}

/** The log with its source filter, which is the only thing about it that changes in the browser. */
export function Recent({
  events,
  names,
  now,
  zone,
  fresh,
}: {
  events: OpsEvent[];
  names?: Record<string, string>;
  now: string;
  zone: string;
  fresh: string | null;
}) {
  const [group, setGroup] = useState<SourceFilter>("all");
  return <RecentPanel events={events} names={names} now={now} zone={zone} fresh={fresh} group={group} onGroup={setGroup} />;
}
