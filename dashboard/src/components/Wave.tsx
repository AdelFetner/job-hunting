import type { Wave as WaveState } from "../lib/state";
import { ago, clip, clock, levelClass, plural, sentenceCase } from "./format";
import { Line, Panel } from "./Panel";

const EMPTY = "No waves yet. Ask your agent to start one and it will appear here.";
const ENDED: Record<string, { word: string; level: string }> = {
  ok: { word: "finished", level: "info" },
  failed: { word: "failed", level: "stop" },
  stopped: { word: "stopped", level: "watch" },
};

/** The running wave with its bar and numbers, or the last finished one and when it ended, or what to do first. */
export function Wave({ wave, now, zone }: { wave: WaveState | null; now: string; zone: string }) {
  if (wave === null) {
    return (
      <Line id="wave-title" title="Waves" className="panel-wave">
        {EMPTY}
      </Line>
    );
  }

  const { run, active } = wave;
  const title = `${sentenceCase(clip(run.type.trim() || "other", 40))} wave`;
  const hasTotal = run.total > 0;
  const started = clock(run.started, now, zone);
  const parts: string[] = started ? [`started ${started}`] : [];

  // A wave started with `--total 0` has no known size: say how many batches are done, never "5 of 0".
  const figure = hasTotal ? `${run.done} of ${run.total}` : `${run.done}`;
  const unit = hasTotal ? plural(run.total, "batch", "batches") : `${plural(run.done, "batch", "batches")} done`;
  let lead = "";
  let figuresLevel = "info";
  if (active) {
    const moved = ago(run.updated, now, zone);
    if (run.done === 0) parts.push("no batch finished yet");
    else if (moved) parts.push(`last batch ${moved}`);
    if (run.fail > 0) parts.push(`${run.fail} failed`);
  } else {
    const ended = Object.hasOwn(ENDED, run.status) ? ENDED[run.status] : { word: "ended", level: "info" };
    lead = `${ended.word}, `;
    figuresLevel = ended.level;
    const when = clock(run.updated, now, zone);
    const since = ago(run.updated, now, zone);
    if (when) parts.push(since ? `ended ${when} (${since})` : `ended ${when}`);
    if (run.fail > 0) parts.push(`${run.fail} failed`);
  }

  const share = hasTotal ? Math.round(Math.min(100, Math.max(0, (run.done / run.total) * 100)) * 100) / 100 : 0;
  return (
    <Panel
      id="wave-title"
      title={title}
      className="panel-wave"
      aside={
        <p className={`figures ${levelClass(figuresLevel)}`}>
          {lead ? <span className="lead">{lead}</span> : null}
          <strong className="figure">{figure}</strong> {unit}
        </p>
      }
    >
      {active && hasTotal ? (
        <div
          className="bar-track"
          role="progressbar"
          aria-label={`${title} progress`}
          aria-valuemin={0}
          aria-valuemax={run.total}
          aria-valuenow={Math.min(run.done, run.total)}
        >
          <span className={`fill ${run.fail > 0 ? "fill-watch" : "fill-accent"}`} style={{ width: `${share}%` }} />
        </div>
      ) : null}
      {parts.length > 0 ? <p className="note">{parts.join(", ")}</p> : null}
    </Panel>
  );
}
