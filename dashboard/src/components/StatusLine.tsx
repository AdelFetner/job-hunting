import type { DashboardState } from "../lib/state";
import { Glyph, type Shape } from "./Glyph";
import { clip, safeUrl, sentenceCase } from "./format";

export type Connection = "live" | "offline" | "connecting";

const SHEET_HINT = "Check ~/.job-hunting/jobs.json.";

/** The level of the sentence as a field: its class (the color) and its shape (what says it without the color). */
const FIELDS: Record<string, { className: string; shape: Shape }> = {
  go: { className: "field-go", shape: "ok" },
  watch: { className: "field-watch", shape: "warn" },
  stop: { className: "field-stop", shape: "stop" },
};
const NEUTRAL_FIELD = { className: "field-info", shape: "off" } as const;

/** What went wrong with the Sheet and where to fix it. The hint is added only when the sentence does not already say it. */
function sheetNote(sentence: string, error: string | null): string | null {
  if (!error) return null;
  const reason = clip(sentenceCase(error.trim()), 200);
  const closed = /[.!?]$/.test(reason) ? reason : `${reason}.`;
  return sentence.includes(SHEET_HINT) ? closed : `${closed} ${SHEET_HINT}`;
}

/** The product's mark: a lowercase j, dot and all, inside a ring. Drawn with strokes in the ink of the text, so it follows the theme. */
function Mark() {
  return (
    <svg className="mark-logo" viewBox="0 0 28 28" width="24" height="24" aria-hidden="true" focusable="false">
      <circle cx="14" cy="14" r="12.6" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <path d="M16.4 9.4v7.6a3.4 3.4 0 0 1-3.4 3.4h-1.4" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="16.4" cy="5.9" r="1.5" fill="currentColor" />
    </svg>
  );
}

/**
 * The state of the system as a field of flat color across the top: the level of the sentence paints it (go, watch,
 * stop), a shape of its own says the same without the color, the sentence is the biggest thing on the screen, and the
 * one action there is, the way into the Sheet, sits in the same block. `go` only says that no case waits and nothing
 * failed, not that the system is sending, so its tick is drawn only while sending is on; with sending off (or not
 * known) it carries the ring of Off, the same shape the Sending panel uses, in the same green. The product, the live
 * connection and when the data was read are small, at the top of the field. A failed Sheet read is explained under the
 * sentence.
 */
export function StatusLine({
  status,
  connection,
  sheetError,
  sheetUrl = null,
  updated = "",
  sheetRead = "",
  sendingOn = false,
}: {
  status: DashboardState["status"];
  connection: Connection;
  sheetError: string | null;
  sheetUrl?: string | null;
  /** The clock time the state was read, already printed in the zone of the computer. */
  updated?: string;
  /** How long ago the oldest Sheet read is ("16 hours ago"), set only when it is old enough to matter. */
  sheetRead?: string;
  /** Whether the control row says sending is on. */
  sendingOn?: boolean;
}) {
  const note = sheetNote(status.sentence, sheetError);
  const sheetHref = safeUrl(sheetUrl);
  const field = Object.hasOwn(FIELDS, status.level) ? FIELDS[status.level] : NEUTRAL_FIELD;
  const shape: Shape = status.level === "go" && !sendingOn ? "off" : field.shape;
  return (
    <header className={`field ${field.className}`}>
      <div className="field-top">
        <div className="brand">
          <Mark />
          <p className="brand-name">Job hunt ops</p>
          <p className="brand-scope">Sheet: Job hunting</p>
        </div>
        <div className="field-meta">
          <p className={`connection connection-${connection}`} role="status">
            {connection}
          </p>
          {updated ? <p className="updated">Updated {updated}</p> : null}
          {sheetRead ? <p className="updated updated-stale">Sheet read {sheetRead}</p> : null}
        </div>
      </div>
      <div className="field-main">
        <Glyph shape={shape} className="field-glyph" />
        <div className="status">
          <h1 className="sentence">{status.sentence}</h1>
          {note ? (
            <p className="status-note" title={note}>
              {note}
            </p>
          ) : null}
        </div>
        {sheetHref ? (
          <a className="sheet-link" href={sheetHref} target="_blank" rel="noreferrer noopener">
            Open in Sheet
          </a>
        ) : null}
      </div>
    </header>
  );
}
