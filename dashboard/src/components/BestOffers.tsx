import { useState } from "react";
import type { Job } from "../lib/types";
import { filterOffers, showing, type TierFilter } from "./filters";
import { NO_SHEET_DATA, clip, count, postedAge, safeUrl, sentenceCase } from "./format";
import { Dash, Panel } from "./Panel";
import { Segmented } from "./Segmented";

const TIER_OPTIONS: readonly { value: TierFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "top", label: "Top" },
  { value: "high", label: "High" },
  { value: "mid", label: "Mid" },
  { value: "low", label: "Low" },
];
const KNOWN_TIERS: Record<string, true> = { top: true, high: true, mid: true, low: true };

function TierPill({ tier }: { tier: string }) {
  const known = Object.hasOwn(KNOWN_TIERS, tier);
  return <span className={`pill pill-tier-${known ? tier : "none"}`}>{tier === "" ? "No tier" : sentenceCase(clip(tier, 12))}</span>;
}

/**
 * One offer per row, in the order a reader takes it in: who, what (a link to the posting when the address is a web
 * address) with where under it, how long ago it was posted (only while the offers differ in it), its tier (only while
 * the tiers differ) and its rank.
 */
function OfferRow({ offer, showTier, age }: { offer: Job; showTier: boolean; age: string | null }) {
  const href = safeUrl(offer.url);
  const company = clip(offer.company, 60);
  const title = clip(offer.title, 120) || "Untitled offer";
  const location = clip(offer.location, 60);
  const rank = clip(offer.rank, 8);
  return (
    <tr role="row">
      <td role="cell" className="c-company" title={clip(offer.company, 200)}>
        {company}
      </td>
      <td role="cell" className="c-role">
        <span className="job-title" title={clip(offer.title, 300)}>
          {href ? (
            <a href={href} target="_blank" rel="noreferrer noopener">
              {title}
            </a>
          ) : (
            title
          )}
        </span>
        {location === "" ? null : (
          <span className="where" title={clip(offer.location, 200)}>
            {location}
          </span>
        )}
      </td>
      {age === null ? null : (
        <td role="cell" className="c-age">
          {age === "" ? <Dash /> : age}
        </td>
      )}
      {showTier ? (
        <td role="cell" className="c-tier">
          <TierPill tier={offer.tier} />
        </td>
      ) : null}
      <td role="cell" className="c-rank">
        {rank === "" ? <Dash /> : rank}
      </td>
    </tr>
  );
}

/**
 * The best open offers of one tier (or all of them) in the order the state gives them, with how many of the whole list
 * that is. Rows that all have one tier get it once, as the heading of the group; mixed tiers get a pale pill per row.
 */
export function OffersPanel({
  offers,
  available,
  tier,
  onTier,
  now,
  zone,
}: {
  offers: Job[];
  available: boolean;
  tier: TierFilter;
  onTier: (tier: TierFilter) => void;
  now: string;
  zone: string;
}) {
  if (offers.length === 0) {
    return (
      <Panel id="best-title" title="Best open offers" className="panel-offers" empty>
        <p className="empty">{available ? "No open offers." : NO_SHEET_DATA}</p>
      </Panel>
    );
  }
  const visible = filterOffers(offers, tier);
  const tiers = new Set(visible.map((offer) => offer.tier));
  const showTier = tiers.size !== 1;
  const group = visible.length > 0 && !showTier ? visible[0].tier : null;
  // How old each posting is says something only while the offers differ in it.
  const ages = visible.map((offer) => postedAge(offer.posted, now, zone));
  const showAge = new Set(ages.filter((age) => age !== "")).size > 1;
  const columns = 3 + (showAge ? 1 : 0) + (showTier ? 1 : 0);
  const held = offers.length === 1 ? "best open offer" : `${count(offers.length)} best open offers`;
  return (
    <Panel
      id="best-title"
      title="Best open offers"
      className="panel-offers"
      aside={
        <>
          <p className="count" aria-live="polite">
            {showing(visible.length, offers.length)}
          </p>
          <Segmented label="Filter by tier" options={TIER_OPTIONS} value={tier} onChange={onTier} />
        </>
      }
    >
      {visible.length === 0 ? (
        <p className="empty">{`No offers in this tier. The list holds the ${held}.`}</p>
      ) : (
        <table className={showTier ? "offers" : "offers offers-no-tier"} role="table">
          <thead role="rowgroup">
            <tr role="row">
              <th role="columnheader" scope="col" className="c-company">
                Company
              </th>
              <th role="columnheader" scope="col" className="c-role">
                Role and location
              </th>
              {showAge ? (
                <th role="columnheader" scope="col" className="c-age">
                  Posted
                </th>
              ) : null}
              {showTier ? (
                <th role="columnheader" scope="col" className="c-tier">
                  Tier
                </th>
              ) : null}
              <th role="columnheader" scope="col" className="c-rank">
                Rank
              </th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            {group === null ? null : (
              <tr role="row" className="group">
                <th role="rowheader" scope="rowgroup" colSpan={columns}>
                  {group === "" ? "No tier" : `${sentenceCase(clip(group, 12))} tier`}
                </th>
              </tr>
            )}
            {visible.map((offer, index) => (
              <OfferRow offer={offer} showTier={showTier} age={showAge ? ages[index] : null} key={`${offer.id}|${index}`} />
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}

/** The panel with its tier filter, which is the only thing about it that changes in the browser. */
export function BestOffers({ offers, available, now, zone }: { offers: Job[]; available: boolean; now: string; zone: string }) {
  const [tier, setTier] = useState<TierFilter>("all");
  return <OffersPanel offers={offers} available={available} tier={tier} onTier={setTier} now={now} zone={zone} />;
}
