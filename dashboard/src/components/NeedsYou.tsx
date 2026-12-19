import type { QueueRow } from "../lib/types";
import { caseHelp } from "./caseHelp";
import { clip, count, safeUrl, sentenceCase, sheetLink } from "./format";
import { Line, Panel } from "./Panel";

/** The offer as a link to its posting when the address is a web address, else as plain text. */
function Offer({ company, title, url }: { company: string; title: string; url: string }) {
  const href = safeUrl(url);
  const label = clip(title, 120) || "Untitled offer";
  return (
    <>
      {company ? `${clip(company, 60)}, ` : ""}
      {href ? (
        <a href={href} target="_blank" rel="noreferrer noopener">
          {label}
        </a>
      ) : (
        label
      )}
    </>
  );
}

/** Where the case is decided: its `decision` cell in the queue tab when the tab's id is known, else the workbook. */
function DecideLink({ row, sheetUrl, queueGid }: { row: number; sheetUrl: string | null; queueGid: number | null }) {
  const href = sheetLink(sheetUrl, queueGid, `I${row}`);
  if (href === null) return <p className="decide">{`In the Sheet: queue tab, row ${row}.`}</p>;
  return (
    <p className="decide">
      <a href={href} target="_blank" rel="noreferrer noopener">
        {queueGid === null ? `Open the Sheet: queue tab, row ${row}` : `Decide in the queue tab, row ${row}`}
      </a>
    </p>
  );
}

/**
 * Open cases of the queue: what stopped the sender, in plain words, a warning when the form may already have gone
 * out, the words the user can write in the `decision` column and a link to that cell. The page only reads: the decision
 * is written in the Sheet. With nothing open, or when it cannot be told, the zone is one line.
 */
export function NeedsYou({
  cases,
  sheetOk,
  sheetUrl = null,
  queueGid = null,
}: {
  cases: QueueRow[];
  sheetOk: boolean;
  sheetUrl?: string | null;
  queueGid?: number | null;
}) {
  if (cases.length === 0) {
    return (
      <Line id="needs-you-title" title="Needs you" shape={sheetOk ? "ok" : "warn"} className="line-needs">
        {sheetOk ? "No open cases." : "Can't tell because the Sheet could not be read."}
      </Line>
    );
  }
  return (
    <Panel
      id="needs-you-title"
      title="Needs you"
      aside={
        <p className="count">
          <strong className="figure">{count(cases.length)}</strong> open
        </p>
      }
      className={cases.length > 1 ? "panel-needs panel-needs-many" : "panel-needs"}
    >
      <ul className="cases">
        {cases.map((row, index) => {
          const help = caseHelp(row);
          return (
            <li className={help.caution === null ? "case" : "case case-caution"} key={`${row.id}|${index}`}>
              <p className="cause">
                {sentenceCase(clip(row.reason.trim(), 80)) || "Needs a decision"}
                {help.caution === null ? null : <span className="badge">May have gone out</span>}
              </p>
              <p className="what">
                <Offer company={row.company} title={row.title} url={row.url} />
              </p>
              <p className="why">{help.why}</p>
              {row.detail ? (
                <p className="detail" title={clip(row.detail, 600)}>
                  {clip(row.detail, 240)}
                </p>
              ) : null}
              {help.caution === null ? null : <p className="caution">{help.caution}</p>}
              <div className="decision">
                <span className="write">Write in the decision column:</span>
                <ul className="choices">
                  {help.choices.map((choice) => (
                    <li key={choice.write}>
                      <code title={`${choice.write}: ${choice.effect}`}>{choice.write}</code>
                    </li>
                  ))}
                </ul>
              </div>
              {help.tip === null ? null : <p className="tip">{help.tip}</p>}
              <DecideLink row={row.row} sheetUrl={sheetUrl} queueGid={queueGid} />
              <details className="effects" open={index === 0}>
                <summary>What each word does</summary>
                <ul>
                  {help.choices.map((choice) => (
                    <li key={choice.write}>
                      <code>{choice.write}</code> {choice.effect}
                    </li>
                  ))}
                </ul>
              </details>
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
