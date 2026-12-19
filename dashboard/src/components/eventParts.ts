import type { OpsEvent } from "../lib/types";
import { plural } from "./format";

/**
 * What a piece of an event line is for, so the log can give it its own weight: the `verb` says what happened, the
 * `subject` (an id or a name) says to what, the `result` holds the numbers or the outcome, `quiet` is the connecting
 * word and `plain` the rest (a reason, a detail).
 */
export type PartRole = "verb" | "subject" | "result" | "quiet" | "plain";

export interface EventPart {
  text: string;
  role: PartRole;
}

/**
 * The words the sender's log adapter puts first (`SEND_LABELS` in lib/events.ts), then any other kind it capitalizes.
 * After the id comes the reason (": captcha") or, for a dry run without one, the detail in brackets.
 */
const SEND = /^(Dry run of|Unknown outcome for|Warning on|Waiting to send|Sent|Queued|Ignored|Refused|Log entry|[A-Z][^\s:]*)(?: ([^\s:]+))?((?:: | \().*)?$/s;
/** The sender's summary of a dry run (scripts/send.py): "plan: 5 fills, 1 uploads, note yes". */
const DRY_PLAN = /plan: (\d+) fills, (\d+) uploads, note (yes|no)/;
/** What it adds when a real send could not be confirmed: " | real sends would queue: no confirmation signal for ashby". */
const DRY_QUEUE = / \| real sends would queue: (?:no confirmation signal for (\S+?)(?=\)|$)|(.*?)(?=\)|$))/s;
/** "Scan of Globex finished: 12 found, 0 added, 1 source failed" (the company and the failures are optional). */
const SCAN_DONE = /^(Dry scan|Scan)(?: of (.+?))?( finished: )(\d+ found, \d+ added(?:, \d+ sources? failed)?)$/s;
/** "Scan of Globex ended without a receipt: the note" */
const SCAN_OPEN = /^(Dry scan|Scan)(?: of (.+?))?( ended without a receipt.*)$/s;
const RUN_BATCH = /^(.+ batch)( )(\d+ of \d+)$/s;
const RUN_COUNT = /^(.+?)( )(\d+ batch(?:es)? done)$/s;
const RUN_STATE = /^(.+ wave)( )(started|progress|finished|failed|stopped|ended)$/s;

function parts(...pieces: [string | undefined, PartRole][]): EventPart[] {
  const out: EventPart[] = [];
  for (const [text, role] of pieces) if (text !== undefined && text !== "") out.push({ text, role });
  return out;
}

/**
 * A dry run line in words: what the sender would have done on the form and, when it says so, that a real send would
 * have stopped in the queue and why. Anything else in the line stays as the log wrote it.
 */
export function plainDryRun(text: string): string {
  return text
    .replace(DRY_PLAN, (_whole, fills: string, uploads: string, note: string) => {
      const steps = [`fill ${fills} ${plural(Number(fills), "field", "fields")}`];
      if (uploads !== "0") steps.push(`attach ${uploads} ${plural(Number(uploads), "file", "files")}`);
      if (note === "yes") steps.push("write a note");
      const last = steps.pop();
      return `would ${steps.length === 0 ? last : `${steps.join(", ")} and ${last}`}`;
    })
    .replace(DRY_QUEUE, (_whole, ats: string | undefined, other: string | undefined) =>
      ats === undefined ? `; a real send would wait in the queue: ${other ?? ""}` : `; a real send would wait in the queue, since the sender can't yet confirm a send on ${ats}`,
    );
}

/**
 * The line of an event cut into pieces, by the words the three adapters write (lib/events.ts). The pieces always add up
 * to `text` exactly, so nothing is added, dropped or reworded; a line that none of the shapes fits is one `plain` piece.
 */
export function splitEvent(event: Pick<OpsEvent, "source">, text: string): EventPart[] {
  const whole = parts([text, "plain"]);
  if (event.source === "send") {
    const match = SEND.exec(text);
    if (match === null) return whole;
    const [, verb, subject, rest] = match;
    return parts([verb, "verb"], [subject === undefined ? undefined : " ", "plain"], [subject, "subject"], [rest, "plain"]);
  }
  if (event.source === "scan") {
    const done = SCAN_DONE.exec(text);
    if (done !== null) return parts([done[1], "verb"], [done[2] === undefined ? undefined : " of ", "quiet"], [done[2], "subject"], [done[3], "quiet"], [done[4], "result"]);
    const open = SCAN_OPEN.exec(text);
    if (open !== null) return parts([open[1], "verb"], [open[2] === undefined ? undefined : " of ", "quiet"], [open[2], "subject"], [open[3], "quiet"]);
    return whole;
  }
  const batch = RUN_BATCH.exec(text) ?? RUN_COUNT.exec(text) ?? RUN_STATE.exec(text);
  if (batch === null) return whole;
  return parts([batch[1], "verb"], [batch[2], "plain"], [batch[3], "result"]);
}
