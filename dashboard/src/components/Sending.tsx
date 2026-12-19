import type { ReactNode } from "react";
import { BREAKER_MAX_FAILS } from "../lib/events";
import type { DashboardState, LastAssisted } from "../lib/state";
import { windowHours } from "../lib/window";
import { clip, clock, count, sheetLink } from "./format";
import { Glyph, type Shape } from "./Glyph";
import { Dash, Panel } from "./Panel";

const ASSISTED_OUTCOMES: Record<LastAssisted["outcome"], string> = {
  sent: "went through",
  "not sent": "not sent",
  unclear: "unclear, it may have gone out",
};

const TODAY: [keyof DashboardState["today"], string][] = [
  ["sent", "Sent"],
  ["queued", "Queued"],
  ["ignored", "Ignored"],
  ["unknown", "Unknown"],
];

function Row({ label, wide = false, children }: { label: string; wide?: boolean; children: ReactNode }) {
  return (
    <div className={wide ? "kv kv-wide" : "kv"}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/**
 * Whether the system is allowed to send, as the biggest thing in the panel: the word (Off, On, or Unknown when the
 * control row could not be read, never a guess), its shape and the reason in one line. A tripped breaker comes first
 * and is never dressed as On: the sender does not claim rows while it is tripped, whatever the control row says (the
 * breaker does not turn `enabled` off), so the word is Paused with the shape of a stop.
 */
function State({ control, tripped }: { control: DashboardState["control"]; tripped: boolean }) {
  let word = "Unknown";
  let shape: Shape = "warn";
  let reason = "The control row could not be read";
  if (tripped) {
    word = "Paused";
    shape = "stop";
    reason = `After ${BREAKER_MAX_FAILS} failures in a row`;
  } else if (control !== null && control.enabled) {
    word = "On";
    shape = "on";
    reason = "Turned on by you in the Sheet";
  } else if (control !== null) {
    word = "Off";
    shape = "off";
    reason = "Only you turn it on, in the Sheet";
  }
  return (
    <div className={`state state-${word.toLowerCase()}`}>
      <Glyph shape={shape} className="state-glyph" />
      <p className="state-word">{word}</p>
      <p className="state-reason">{reason}</p>
    </div>
  );
}

/**
 * Sending on means on for every real send, not only the one being watched: an amber note says when they can go out and
 * where to turn it off. With no wave running it is stronger, since nothing on screen explains why it is still on.
 */
function Reminder({ hours, waveActive, controlHref }: { hours: string | null; waveActive: boolean; controlHref: string | null }) {
  let text = waveActive
    ? "Sending is on for real sends too, not only this wave."
    : "No wave is running, but sending is still on: anything that runs the sender sends for real.";
  text += hours === null ? " The window can't be read, so the Sheet refuses every send for now." : ` They can go out ${hours}.`;
  return (
    <div className={waveActive ? "reminder" : "reminder reminder-strong"} role="note">
      <p>{text}</p>
      {controlHref === null ? (
        <p>To stop it, set enabled to no in the control tab of the Sheet.</p>
      ) : (
        <a href={controlHref} target="_blank" rel="noreferrer noopener">
          To stop it, set enabled to no in the control tab
        </a>
      )}
    </div>
  );
}

/** The newest send finished in the browser: the company (or the id), what came of it and when. */
function lastAssistedText(last: LastAssisted, now: string, zone: string): string {
  const when = clock(last.ts, now, zone);
  return [clip(last.company || last.id, 60), ASSISTED_OUTCOMES[last.outcome], when].filter((part) => part !== "").join(", ");
}

/**
 * Whether the system is allowed to send and how: the state, a reminder while sending is on, today's results, the
 * limits the control row sets, the breaker, the last send finished in the browser and the hosts waiting out a pause.
 * All of it is read, none of it can be changed from here.
 */
export function Sending({
  control,
  today,
  breaker,
  pausedHosts,
  waveActive = false,
  lastAssisted = null,
  sheetUrl = null,
  controlGid = null,
  now = "",
  zone = "UTC",
}: {
  control: DashboardState["control"];
  today: DashboardState["today"];
  breaker: DashboardState["breaker"];
  pausedHosts: DashboardState["pausedHosts"];
  waveActive?: boolean;
  lastAssisted?: LastAssisted | null;
  sheetUrl?: string | null;
  controlGid?: number | null;
  now?: string;
  zone?: string;
}) {
  const hours = control === null ? "" : (windowHours(control.window) ?? clip(control.window, 40));
  return (
    <Panel id="sending-title" title="Sending" className="panel-sending">
      <div className="sending">
        <State control={control} tripped={breaker.tripped} />
        {control !== null && control.enabled && !breaker.tripped ? (
          <Reminder hours={windowHours(control.window)} waveActive={waveActive} controlHref={sheetLink(sheetUrl, controlGid)} />
        ) : null}
        <div className="today" role="group" aria-labelledby="today-title">
          <p id="today-title" className="label">
            Today
          </p>
          <dl className="today-cells">
            {TODAY.map(([key, label]) => (
              <div className="today-cell" key={key}>
                <dt>{label}</dt>
                <dd className={today[key] === 0 ? "zero" : undefined}>{count(today[key])}</dd>
              </div>
            ))}
          </dl>
        </div>
        <dl className="rows">
          <Row label="Caps" wide>
            {control === null ? <Dash /> : `${count(control.capLow)} low, ${count(control.capMid)} mid per day`}
          </Row>
          <Row label="Rate">{control === null ? <Dash /> : `${count(control.perHour)} per hour`}</Row>
          <Row label="Window">{hours === "" ? <Dash /> : hours}</Row>
          {breaker.tripped ? null : (
            <Row label="Failures">
              <span
                className={breaker.fails > 0 ? "warn-text" : undefined}
                title={`The sender pauses itself after ${BREAKER_MAX_FAILS} failures in a row.`}
              >
                {`${count(breaker.fails)} of ${BREAKER_MAX_FAILS} in a row`}
              </span>
            </Row>
          )}
          {lastAssisted === null ? null : (
            <Row label="Last assisted" wide>
              <span className={lastAssisted.outcome === "sent" ? undefined : "warn-text"} title={clip(lastAssisted.detail, 300)}>
                {lastAssistedText(lastAssisted, now, zone)}
              </span>
            </Row>
          )}
        </dl>
        {pausedHosts.length === 0 ? (
          <p className="note">No paused hosts</p>
        ) : (
          <div className="hosts">
            <p className="label">{`Paused hosts, ${count(pausedHosts.length)}`}</p>
            <ul>
              {pausedHosts.map((entry, index) => (
                <li key={`${entry.host}|${index}`}>
                  {clip(entry.host, 60)}, {count(entry.minutesLeft)} min left
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Panel>
  );
}
