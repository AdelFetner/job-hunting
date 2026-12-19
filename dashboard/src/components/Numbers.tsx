import type { DashboardState } from "../lib/state";
import { count } from "./format";
import { Dash } from "./Panel";

type Group = { label: string; cells: { label: string; value: number }[] };

/**
 * The numbers that answer "how far along is it": where the offers stand by status and by tier, as bare figures on the
 * page, in two groups. They come from the Sheet and are a grey dash until it was read once; a real zero prints as 0.
 * What was sent today is not here: the Sending panel has it.
 */
export function Numbers({
  funnel,
  tiers,
  available,
}: {
  funnel: DashboardState["funnel"];
  tiers: DashboardState["tiers"];
  available: boolean;
}) {
  const groups: Group[] = [
    {
      label: "Offers by status",
      cells: [
        { label: "Found", value: funnel.found },
        { label: "Triaged", value: funnel.triaged },
        { label: "Validated", value: funnel.validated },
        { label: "Applied", value: funnel.applied },
        { label: "Ignored", value: funnel.ignored },
      ],
    },
    {
      label: "Offers by tier",
      cells: [
        { label: "Top", value: tiers.top },
        { label: "High", value: tiers.high },
        { label: "Mid", value: tiers.mid },
        { label: "Low", value: tiers.low },
      ],
    },
  ];
  return (
    <div className="strip">
      {groups.map((group) => (
        <div className="strip-group" role="group" aria-label={group.label} key={group.label}>
          <dl>
            {group.cells.map((cell) => (
              <div className="cell" key={cell.label}>
                <dt>{cell.label}</dt>
                <dd>{available ? count(cell.value) : <Dash />}</dd>
              </div>
            ))}
          </dl>
        </div>
      ))}
    </div>
  );
}
