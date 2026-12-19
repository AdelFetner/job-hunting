import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Board, createRefresher, mergeEvents } from "../app/Live";
import type { DashboardState } from "../lib/state";
import type { Job, OpsEvent, QueueRow, RunMeta } from "../lib/types";
import { BestOffers, OffersPanel } from "./BestOffers";
import { splitEvent } from "./eventParts";
import { eventGroup, filterEvents, filterOffers, showing } from "./filters";
import { ago, clip, clock, dayKey, dayLabel, postedAge, safeUrl, timeOf, usableZone } from "./format";
import { NeedsYou } from "./NeedsYou";
import { Numbers } from "./Numbers";
import { Recent, RecentPanel } from "./Recent";
import { Sending } from "./Sending";
import { StatusLine } from "./StatusLine";
import { Wave } from "./Wave";

// Everything is anchored to one zone with a fixed offset (UTC-3 all year), so no expected clock text depends on the
// machine running the tests. The state's `generatedAt` is an ISO string in UTC, as `toISOString` writes it.
const ZONE = "America/Argentina/Buenos_Aires";
const at = (hour: number, minute: number, second = 0): string =>
  `2026-11-27T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:${String(second).padStart(2, "0")}-03:00`;
const NOW = "2026-11-27T16:44:10.000Z"; // 13:44:10 in ZONE

const SCRIPT = "<script>alert(1)</script>";
const EMPTY_WAVES = "No waves yet. Ask your agent to start one and it will appear here.";
const SHEET_URL = "https://docs.google.com/spreadsheets/d/1AbC/edit";
const OFFERS_AT = { now: NOW, zone: ZONE };

const job = (over: Partial<Job> = {}): Job => ({
  id: "j1",
  tier: "mid",
  rank: "50",
  url: "https://boards.example.test/lira/1",
  company: "Lira Development",
  title: "Full-stack developer",
  location: "Remote",
  status: "triaged",
  score: "3.8",
  decision: "",
  posted: "",
  notes: "",
  ...over,
});

const queueRow = (over: Partial<QueueRow> = {}): QueueRow => ({
  ts: at(10, 15),
  id: "q1",
  company: "Halcyon",
  title: "Senior Platform Engineer",
  url: "https://boards.example.test/halcyon/1",
  reason: "eligibility unclear",
  detail: "",
  options: "",
  decision: "",
  row: 2,
  ...over,
});

const event = (over: Partial<OpsEvent> = {}): OpsEvent => ({
  ts: at(13, 42),
  source: "run",
  kind: "progress",
  type: "triage",
  runId: "2026-11-27-triage-1",
  text: "Triage batch 14 of 27",
  level: "info",
  ...over,
});

const runMeta = (over: Partial<RunMeta> = {}): RunMeta => ({
  id: "2026-11-27-triage-1",
  type: "triage",
  started: at(13, 20),
  total: 27,
  status: "running",
  done: 14,
  ok: 14,
  fail: 0,
  updated: at(13, 42, 10),
  note: "",
  ...over,
});

function makeState(over: Partial<DashboardState> = {}): DashboardState {
  return {
    generatedAt: NOW,
    sheet: { ok: true, ageSeconds: 12, error: null },
    control: { enabled: false, capLow: 25, capMid: 15, perHour: 6, window: "09:00 a 20:00" },
    breaker: { tripped: false, fails: 0 },
    pausedHosts: [],
    today: { sent: 0, queued: 0, ignored: 0, unknown: 0 },
    funnel: { found: 1, triaged: 929, validated: 15, applied: 0, ignored: 263 },
    tiers: { top: 0, high: 94, mid: 450, low: 398 },
    needsYou: [
      queueRow(),
      queueRow({ id: "q2", company: "Beta", title: "Full Stack Engineer", reason: "unknown required field", detail: "Field: Why Beta?" }),
    ],
    best: [job()],
    wave: { run: runMeta(), active: true },
    status: { sentence: "2 cases need your decision in the queue tab. Sending is off. Triage wave running, 14 of 27 batches.", level: "watch" },
    recent: [event({ text: "Triage batch 14 of 27" }), event({ ts: at(13, 41), text: "Triage batch 13 of 27" })],
    sheetUrl: SHEET_URL,
    sheetTabs: { queue: null, control: null },
    names: {},
    lastAssisted: null,
    ...over,
  };
}

const EMPTY_STATE = (): DashboardState =>
  makeState({
    funnel: { found: 0, triaged: 0, validated: 0, applied: 0, ignored: 0 },
    tiers: { top: 0, high: 0, mid: 0, low: 0 },
    needsYou: [],
    best: [],
    wave: null,
    recent: [],
    status: { sentence: "Sending is off. Nothing needs you.", level: "go" },
    sheetUrl: null,
  });

const ENTITIES: Record<string, string> = { "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#x27;": "'", "&#39;": "'" };

/** What a reader sees: tags become spaces, entities decode, runs of spaces collapse. */
function plain(html: string): string {
  return html
    .replace(/<[^>]*>/g, " ")
    .replace(/&(amp|lt|gt|quot|#x27|#39);/g, (entity) => ENTITIES[entity] ?? entity)
    .replace(/\s+/g, " ")
    .trim();
}

const render = (element: React.ReactElement): string => renderToStaticMarkup(element);
const board = (
  state: DashboardState,
  extra: { connection?: "live" | "offline" | "connecting"; fresh?: string | null; recent?: OpsEvent[]; zone?: string } = {},
): string =>
  render(<Board state={state} recent={extra.recent ?? state.recent} connection={extra.connection ?? "live"} fresh={extra.fresh ?? null} zone={extra.zone ?? ZONE} />);

describe("StatusLine", () => {
  it("shows the sentence as written, in a field of the color of its level, and the connection", () => {
    const sentence = "Sending is off. Nothing is running. 3 cases need you.";
    const html = render(<StatusLine status={{ sentence, level: "watch" }} connection="live" sheetError={null} />);
    expect(plain(html)).toContain(sentence);
    expect(html).toMatch(/<header class="field field-watch">/);
    expect(html).toContain(`<h1 class="sentence">${sentence}</h1>`);
    expect(plain(html)).toContain("live");
    expect(plain(render(<StatusLine status={{ sentence, level: "go" }} connection="offline" sheetError={null} />))).toContain("offline");
  });

  it("gives each level its own field and its own shape, so the level can be told without the color", () => {
    // a tick in a circle (sending on), a bar in a triangle, a cross in an octagon
    const shapes = { go: "M7.4 12.4l3.2", watch: "M12 3L22 20.5H2", stop: "M8.2 2.4h7.6" };
    const glyphs: string[] = [];
    for (const level of ["go", "watch", "stop"] as const) {
      const html = render(<StatusLine status={{ sentence: "Ok.", level }} connection="live" sheetError={null} sendingOn />);
      expect(html).toContain(`class="field field-${level}"`);
      expect(html).toContain(shapes[level]);
      glyphs.push(html.match(/<svg class="glyph field-glyph".*?<\/svg>/s)?.[0] ?? "");
    }
    expect(new Set(glyphs).size).toBe(3);
    // a level the page does not know gets a neutral field, never one of the three signals
    expect(render(<StatusLine status={{ sentence: "Ok.", level: "info" }} connection="live" sheetError={null} />)).toContain('class="field field-info"');
  });

  it("draws the tick of go only while sending is on: with sending off or unknown the same green field carries the ring of Off", () => {
    const tick = "M7.4 12.4l3.2";
    const status = { sentence: "Sending is off. Nothing is running.", level: "go" } as const;
    const on = render(<StatusLine status={status} connection="live" sheetError={null} sendingOn />);
    const off = render(<StatusLine status={status} connection="live" sheetError={null} sendingOn={false} />);
    const unknown = render(<StatusLine status={status} connection="live" sheetError={null} />);
    expect(on).toContain(tick);
    for (const html of [off, unknown]) {
      expect(html).not.toContain(tick);
      expect(html).toMatch(/<svg class="glyph field-glyph"[^>]*><circle cx="12" cy="12" r="9"[^>]*><\/circle><\/svg>/); // the ring of the Sending panel
      expect(html).toContain('class="field field-go"'); // the color is the level's, untouched
    }
    // the other levels keep their shape whatever the control row says
    for (const [level, shape] of [["watch", "M12 3L22 20.5H2"], ["stop", "M8.2 2.4h7.6"]] as const) {
      expect(render(<StatusLine status={{ sentence: "Ok.", level }} connection="live" sheetError={null} sendingOn={false} />)).toContain(shape);
    }
  });

  it("explains a failed Sheet read and where to fix it, once", () => {
    const stale = render(
      <StatusLine status={{ sentence: "Couldn't read the Sheet. Showing data from 4 minutes ago.", level: "watch" }} connection="live" sheetError="network error (ENOTFOUND)" />,
    );
    expect(plain(stale)).toContain("Couldn't read the Sheet. Showing data from 4 minutes ago.");
    expect(plain(stale)).toContain("Network error (ENOTFOUND). Check ~/.job-hunting/jobs.json.");

    const none = render(
      <StatusLine status={{ sentence: "Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.", level: "watch" }} connection="live" sheetError="Sheet read timed out" />,
    );
    expect(plain(none).split("Check ~/.job-hunting/jobs.json.")).toHaveLength(2);
    expect(plain(none)).toContain("Sheet read timed out.");
  });

  it("is one block: the product, when the data was read, the sentence and the one way into the Sheet", () => {
    const html = render(<StatusLine status={{ sentence: "Sending is off. Nothing is running.", level: "go" }} connection="live" sheetError={null} sheetUrl={SHEET_URL} updated="13:44:10" />);
    const text = plain(html);
    expect(text).toContain("Job hunt ops");
    expect(text).toContain("Sheet: Job hunting");
    expect(text).toContain("Updated 13:44:10");
    expect(html).toContain(`<a class="sheet-link" href="${SHEET_URL}" target="_blank" rel="noreferrer noopener">Open in Sheet</a>`);
    expect(html.match(/<a /g)).toHaveLength(1);
    expect(html).toMatch(/^<header class="field field-go">/);
    expect(html).toContain('class="mark-logo"'); // a drawn mark, not a letter in a box
    expect(html).not.toMatch(/<svg[^>]*>[^<]*<text/);
  });

  it("leaves out the Sheet link when the address is not a web address, and the time when there is none", () => {
    const html = render(<StatusLine status={{ sentence: "Ok.", level: "go" }} connection="connecting" sheetError={null} sheetUrl="javascript:alert(1)" />);
    expect(html).not.toContain("Open in Sheet");
    expect(html).not.toContain("javascript:");
    expect(html).not.toContain("Updated");
    expect(plain(html)).toContain("connecting");
  });
});

describe("Wave", () => {
  it("draws the bar and always says the numbers in words", () => {
    const html = render(<Wave wave={{ run: runMeta(), active: true }} now={NOW} zone={ZONE} />);
    expect(html).toContain('role="progressbar"');
    expect(html).toContain('aria-valuenow="14"');
    expect(html).toContain('aria-valuemax="27"');
    expect(html).toMatch(/style="width:51\.8\d*%"/);
    const text = plain(html);
    expect(text).toContain("Triage wave");
    expect(text).toContain("14 of 27 batches");
    expect(text).toContain("started 13:20, last batch 2 min ago");
  });

  it("says how many batches failed and handles a wave with no batch done yet", () => {
    const text = plain(render(<Wave wave={{ run: runMeta({ done: 0, ok: 0, fail: 0, updated: at(13, 20) }), active: true }} now={NOW} zone={ZONE} />));
    expect(text).toContain("0 of 27 batches");
    expect(text).toContain("no batch finished yet");
    expect(plain(render(<Wave wave={{ run: runMeta({ fail: 2, ok: 12 }), active: true }} now={NOW} zone={ZONE} />))).toContain("2 failed");
  });

  it("shows the last finished wave without a bar, with its result and when it ended", () => {
    const html = render(<Wave wave={{ run: runMeta({ status: "ok", done: 27, ok: 27, updated: at(11, 40) }), active: false }} now={NOW} zone={ZONE} />);
    expect(html).not.toContain("progressbar");
    const text = plain(html);
    expect(text).toContain("Triage wave");
    expect(text).toContain("finished, 27 of 27 batches");
    expect(text).toContain("ended 11:40 (2 hours ago)");
    expect(plain(render(<Wave wave={{ run: runMeta({ status: "failed" }), active: false }} now={NOW} zone={ZONE} />))).toContain("failed, 14 of 27 batches");
    expect(plain(render(<Wave wave={{ run: runMeta({ status: "stopped" }), active: false }} now={NOW} zone={ZONE} />))).toContain("stopped, 14 of 27 batches");
  });

  it("tells what to do when there are no waves, in one line without a frame", () => {
    const html = render(<Wave wave={null} now={NOW} zone={ZONE} />);
    expect(plain(html)).toContain(EMPTY_WAVES);
    expect(html).toContain('class="line panel-wave"');
    expect(html).toContain('aria-labelledby="wave-title"');
    expect(html).not.toContain("panel-body");
    expect(html).not.toContain('class="panel');
  });

  it("puts the figure that answers the panel in its own element, with its unit after it", () => {
    expect(render(<Wave wave={{ run: runMeta(), active: true }} now={NOW} zone={ZONE} />)).toContain('<strong class="figure">14 of 27</strong> batches');
    const ended = render(<Wave wave={{ run: runMeta({ status: "failed" }), active: false }} now={NOW} zone={ZONE} />);
    expect(ended).toContain('<span class="lead">failed, </span><strong class="figure">14 of 27</strong> batches');
    expect(ended).toContain("level-stop");
  });

  it("names a wave of an unusual type in sentence case and handles a total of one", () => {
    const text = plain(render(<Wave wave={{ run: runMeta({ type: "review", total: 1, done: 0 }), active: true }} now={NOW} zone={ZONE} />));
    expect(text).toContain("Review wave");
    expect(text).toContain("0 of 1 batch");
    expect(text).not.toContain("0 of 1 batches");
  });
});

describe("NeedsYou", () => {
  it("lists each case with its cause and the offer, and the count as the biggest figure of the panel", () => {
    const html = render(<NeedsYou cases={makeState().needsYou} sheetOk />);
    const text = plain(html);
    expect(text).toContain("Needs you");
    expect(text).toContain("2 open");
    expect(html).toContain('<strong class="figure">2</strong> open');
    expect(text).toContain("Eligibility unclear");
    expect(text).toContain("Halcyon, Senior Platform Engineer");
    expect(text).toContain("Unknown required field");
    expect(text).toContain("Beta, Full Stack Engineer");
    expect(text).toContain("Field: Why Beta?");
    expect(html).toContain('href="https://boards.example.test/halcyon/1"');
  });

  it("has no button of its own and sends each case to its row of the queue tab, the exact cell when the tab id is known", () => {
    const one = [queueRow({ row: 7 })];
    const exact = render(<NeedsYou cases={one} sheetOk sheetUrl={SHEET_URL} queueGid={123} />);
    expect(exact).toContain(`<a href="${SHEET_URL}#gid=123&amp;range=I7" target="_blank" rel="noreferrer noopener">Decide in the queue tab, row 7</a>`);
    const workbook = render(<NeedsYou cases={one} sheetOk sheetUrl={SHEET_URL} />);
    expect(workbook).toContain(`<a href="${SHEET_URL}" target="_blank" rel="noreferrer noopener">Open the Sheet: queue tab, row 7</a>`);
    const noUrl = render(<NeedsYou cases={one} sheetOk />);
    expect(plain(noUrl)).toContain("In the Sheet: queue tab, row 7.");
    expect(noUrl.match(/<a /g)).toHaveLength(1); // only the offer
    for (const html of [exact, workbook, noUrl]) expect(html).not.toContain("<button");
  });

  it("keeps the whole detail in its title while the page cuts it to two lines", () => {
    const detail = "Field: Why do you want to work at Halcyon? Answer in two or three sentences, and say what you would build first.";
    const html = render(<NeedsYou cases={[queueRow({ detail })]} sheetOk />);
    expect(html).toContain(`<p class="detail" title="${detail}">${detail}</p>`);
  });

  it("says plainly when nothing is open, and when it cannot tell, in one line without a frame", () => {
    const none = render(<NeedsYou cases={[]} sheetOk />);
    expect(plain(none)).toContain("Needs you No open cases.");
    expect(none).toContain('class="line line-needs"');
    expect(none).toContain('aria-labelledby="needs-you-title"');
    expect(none).not.toContain("panel-body");
    expect(none).not.toContain('class="panel');
    const unknown = render(<NeedsYou cases={[]} sheetOk={false} />);
    expect(plain(unknown)).toContain("Can't tell because the Sheet could not be read.");
    expect(unknown).not.toContain("panel-body");
  });

  it("falls back to a plain cause when the reason is empty", () => {
    expect(plain(render(<NeedsYou cases={[queueRow({ reason: "" })]} sheetOk />))).toContain("Needs a decision");
  });

  it("says what to write in the decision column for the cause, and what each word does", () => {
    const eligibility = plain(render(<NeedsYou cases={[queueRow({ reason: "eligibility unclear" })]} sheetOk />));
    expect(eligibility).toContain("Write in the decision column:");
    for (const word of ["retry", "send as is", "manual", "ignore"]) expect(eligibility).toContain(word);
    expect(eligibility).not.toContain("answer:");
    expect(eligibility).not.toContain("went out");
    const field = plain(render(<NeedsYou cases={[queueRow({ reason: "unknown required field", detail: "Field: Why Beta?" })]} sheetOk />));
    expect(field).toContain("answer: <your text>");
    expect(field).not.toContain("send as is");
  });

  it("offers retry before send as is, keeping the checks that send as is skips", () => {
    for (const reason of ["send failed", "captcha", "rate limited", "same company, other posting", "eligibility unclear"]) {
      const html = render(<NeedsYou cases={[queueRow({ reason })]} sheetOk />);
      const retry = html.search(/<code[^>]*>retry<\/code>/);
      expect(retry, reason).toBeGreaterThan(-1);
      expect(retry, reason).toBeLessThan(html.search(/<code[^>]*>send as is<\/code>/));
    }
    const sendFailed = plain(render(<NeedsYou cases={[queueRow({ reason: "send failed" })]} sheetOk />));
    expect(sendFailed).toContain("keeps the 7 day company rule and every check");
    expect(sendFailed).toContain("skips the 7 day company rule");
    const eligibility = plain(render(<NeedsYou cases={[queueRow({ reason: "eligibility unclear" })]} sheetOk />));
    expect(eligibility).toContain("the case comes back here");
  });

  it("warns that an assisted send or an unknown outcome may have gone out, and not when the person said it did not", () => {
    const caution = (reason: string, detail: string): string => render(<NeedsYou cases={[queueRow({ reason, detail })]} sheetOk />);
    for (const html of [
      caution("outcome unknown", "assisted: no answer in the browser (closed, or 20 minutes passed)"),
      caution("outcome unknown", "assisted: the person was not sure it went through"),
      caution("outcome unknown", "no confirmation after submit"),
      caution("send failed", "assisted: the send was not confirmed by the person"),
    ]) {
      expect(html).toContain('class="case case-caution"');
      expect(plain(html)).toContain("May have gone out");
    }
    const notSent = caution("send failed", "assisted: the person did not send it");
    expect(notSent).toContain('class="case"');
    expect(plain(notSent)).not.toContain("May have gone out");
    expect(notSent).toMatch(/<code[^>]*>send as is<\/code>/);
  });

  it("settles an unknown outcome with went out or did not go out, never send as is or retry", () => {
    for (const detail of ["assisted: the person was not sure it went through", "assisted: no answer in the browser (closed, or 20 minutes passed)", "no confirmation after submit"]) {
      const html = render(<NeedsYou cases={[queueRow({ reason: "outcome unknown", detail })]} sheetOk />);
      expect(html).not.toMatch(/<code[^>]*>send as is<\/code>/);
      expect(html).not.toMatch(/<code[^>]*>retry<\/code>/);
      for (const word of ["went out", "did not go out", "manual", "ignore"]) expect(html).toMatch(new RegExp(`<code[^>]*>${word}</code>`));
      expect(plain(html)).not.toContain("comes back here");
    }
    const failed = render(<NeedsYou cases={[queueRow({ reason: "send failed", detail: "assisted: the send was not confirmed by the person" })]} sheetOk />);
    expect(failed).toMatch(/<code[^>]*>retry<\/code>/);
    expect(failed).not.toMatch(/<code[^>]*>went out<\/code>/);
  });

  it("opens what each word does for the first case only, and keeps each effect in the title of its word", () => {
    const html = render(<NeedsYou cases={[queueRow({ id: "a1", reason: "captcha" }), queueRow({ id: "b2", reason: "captcha" })]} sheetOk />);
    expect(html.match(/<details class="effects" open="">/g)).toHaveLength(1);
    expect(html.match(/<details class="effects">/g)).toHaveLength(1);
    expect(html.indexOf('<details class="effects" open="">')).toBeLessThan(html.indexOf('<details class="effects">'));
    expect(html).toMatch(/<code title="ignore: [^"]+">ignore<\/code>/);
  });
});

describe("Numbers", () => {
  const strip = (over: Partial<Parameters<typeof Numbers>[0]> = {}): string => {
    const state = makeState();
    return render(<Numbers funnel={state.funnel} tiers={state.tiers} available {...over} />);
  };

  it("shows the counts by status and by tier, in that order, and not what was sent today (Sending has it)", () => {
    const text = plain(strip());
    expect(text).toBe("Found 1 Triaged 929 Validated 15 Applied 0 Ignored 263 Top 0 High 94 Mid 450 Low 398");
    expect(text).not.toContain("today");
  });

  it("groups thousands so long columns stay readable", () => {
    expect(plain(strip({ funnel: { found: 1206, triaged: 0, validated: 0, applied: 0, ignored: 0 } }))).toContain("Found 1,206");
  });

  it("prints a real zero as 0 and a count the Sheet never gave as a grey dash", () => {
    const html = strip({ available: false });
    expect(html.match(/class="dash"/g)).toHaveLength(9);
    expect(plain(html)).not.toMatch(/\d/);
    expect(plain(strip({ funnel: { found: 0, triaged: 0, validated: 0, applied: 0, ignored: 0 } }))).toContain("Found 0 Triaged 0");
  });
});

describe("BestOffers", () => {
  it("shows company, role, location, tier and rank, and links the role", () => {
    const html = render(
      <BestOffers
        offers={[job(), job({ id: "j2", company: "Globex", title: "Backend Engineer", tier: "high", rank: "", location: "Austin", url: "https://boards.example.test/globex/7" })]}
        available
        {...OFFERS_AT}
      />,
    );
    expect(html).toContain('href="https://boards.example.test/lira/1"');
    expect(html).toContain('href="https://boards.example.test/globex/7"');
    const text = plain(html);
    expect(text).toContain("Best open offers");
    expect(text).toContain("Company Role and location Tier Rank");
    expect(text).toContain("Lira Development Full-stack developer Remote Mid 50");
    expect(text).toContain("Globex Backend Engineer Austin High");
    expect(html).toContain('class="dash"'); // the rank this offer does not have
  });

  it("prints the rank as the figure of the Sheet in its own last cell, and a grey dash when there is none", () => {
    const html = render(<BestOffers offers={[job({ rank: "98" }), job({ id: "j2", rank: "" }), job({ id: "j3", rank: "n/a" })]} available {...OFFERS_AT} />);
    expect(html).toContain('<td role="cell" class="c-rank">98</td>');
    expect(html).toContain('<td role="cell" class="c-rank"><span class="dash"');
    expect(html).toContain('<td role="cell" class="c-rank">n/a</td>');
    expect(html).not.toContain("rank-bar"); // a bar under each of 25 figures that sit between 70 and 100 says less than the figure
  });

  it("puts the location under the role, whole in a title, and leaves it out for an offer without one", () => {
    const location = "Remote, Latin America and Spain, hybrid in Madrid twice a month";
    const html = render(<BestOffers offers={[job({ location }), job({ id: "j2", location: "" })]} available {...OFFERS_AT} />);
    expect(html).toContain(`<span class="where" title="${location}">${location.slice(0, 59)}\u2026</span>`); // the page clips the text, the title keeps it whole
    expect(html.match(/class="where"/g)).toHaveLength(1);
    expect(html.indexOf("Full-stack developer")).toBeLessThan(html.indexOf(location)); // role first, then where
  });

  it("never turns an unsafe address into a link", () => {
    const html = render(
      <BestOffers offers={[job({ url: "javascript:alert(1)" }), job({ id: "j2", url: "data:text/html,x" }), job({ id: "j3", url: "" })]} available {...OFFERS_AT} />,
    );
    expect(html).not.toContain("<a ");
    expect(html).not.toContain("javascript:");
    expect(plain(html)).toContain("Full-stack developer");
  });

  it("says when there is nothing open and when the Sheet was never read", () => {
    expect(plain(render(<BestOffers offers={[]} available {...OFFERS_AT} />))).toContain("No open offers.");
    expect(plain(render(<BestOffers offers={[]} available={false} {...OFFERS_AT} />))).toContain("No Sheet data yet.");
  });

  describe("how old a posting is", () => {
    // NOW is Nov 27 in the zone of the tests
    const aged = (posted: string[]): string => render(<BestOffers offers={posted.map((date, index) => job({ id: `a${index}`, posted: date }))} available {...OFFERS_AT} />);

    it("adds a Posted column, as short as it can be, only while the offers differ in age", () => {
      const html = aged(["2026-11-24", "2026-11-20", "2026-11-26"]);
      expect(plain(html)).toContain("Company Role and location Posted Rank");
      for (const age of ["3d", "7d", "1d"]) expect(html).toContain(`<td role="cell" class="c-age">${age}</td>`);
    });

    it("leaves it out when every posting has the same age or none has a date it can read", () => {
      for (const html of [aged(["2026-11-20", "2026-11-20"]), aged(["", ""]), aged(["not a date", "2026-13-45"])]) {
        expect(plain(html)).not.toContain("Posted");
        expect(html).not.toContain("c-age");
      }
    });

    it("shows a grey dash for an offer without a date while the others have one", () => {
      expect(aged(["2026-11-24", "", "2026-11-20"])).toMatch(/<td role="cell" class="c-age"><span class="dash"/);
    });
  });

  describe("the tier filter", () => {
    const offers = [job({ id: "t1", company: "Aaa", tier: "top" }), job({ id: "h1", company: "Bbb", tier: "high" }), job({ id: "h2", company: "Ccc", tier: "high" }), job({ id: "m1", company: "Ddd", tier: "mid" })];
    const panel = (tier: "all" | "top" | "high" | "mid" | "low"): string => render(<OffersPanel offers={offers} available tier={tier} onTier={() => {}} {...OFFERS_AT} />);

    it("starts on All and says how many of the offers it shows", () => {
      const html = render(<BestOffers offers={offers} available {...OFFERS_AT} />);
      expect(plain(html)).toContain("Showing 4 of 4");
      expect(html).toMatch(/<button type="button" aria-pressed="true">All<\/button>/);
      expect(html.match(/aria-pressed="true"/g)).toHaveLength(1);
    });

    it("shows only the offers of the chosen tier and counts them against the whole list", () => {
      const html = panel("high");
      expect(plain(html)).toContain("Showing 2 of 4");
      expect(plain(html)).toContain("Bbb");
      expect(plain(html)).toContain("Ccc");
      expect(plain(html)).not.toContain("Aaa");
      expect(plain(html)).not.toContain("Ddd");
      expect(html).toMatch(/<button type="button" aria-pressed="true">High<\/button>/);
      expect(plain(panel("top"))).toContain("Showing 1 of 4");
    });

    it("keeps the panel and says so, with the scope of the list, when a tier has no offers", () => {
      const html = panel("low");
      expect(plain(html)).toContain("Showing 0 of 4");
      expect(plain(html)).toContain("No offers in this tier. The list holds the 4 best open offers.");
      expect(html).not.toContain("<table");
      expect(html).toContain('aria-labelledby="best-title"');
      expect(plain(render(<OffersPanel offers={[offers[0]]} available tier="low" onTier={() => {}} {...OFFERS_AT} />))).toContain("The list holds the best open offer.");
    });

    it("gives a pale pill to each row while the tiers differ, and names the tier once, as the heading of the group, when every row has the same", () => {
      const mixed = panel("all");
      expect(plain(mixed)).toContain("Company Role and location Tier Rank");
      expect(mixed).toContain('class="pill pill-tier-top"');
      expect(mixed).not.toContain('class="group"');
      expect(plain(mixed)).toContain("Showing 4 of 4");

      const high = panel("high");
      expect(plain(high)).toContain("Company Role and location Rank");
      expect(plain(high)).not.toContain("Tier");
      expect(high).not.toContain('class="pill');
      expect(high).not.toContain('class="c-tier"');
      expect(high).toContain('class="offers offers-no-tier"');
      expect(high).toContain('<tr role="row" class="group"><th role="rowheader" scope="rowgroup" colSpan="3">High tier</th></tr>');
      expect(plain(high)).toContain("Showing 2 of 4");
      expect(plain(high)).not.toContain("all High");

      expect(render(<OffersPanel offers={[offers[0]]} available tier="all" onTier={() => {}} {...OFFERS_AT} />)).toContain('colSpan="3">Top tier</th>');
    });

    it("names a list without tiers as such, and keeps the column when only some rows have one", () => {
      const untiered = [job({ id: "n1", tier: "" }), job({ id: "n2", tier: "" })];
      const none = render(<OffersPanel offers={untiered} available tier="all" onTier={() => {}} {...OFFERS_AT} />);
      expect(none).toContain('colSpan="3">No tier</th>');
      expect(none).not.toContain("c-tier");
      const some = render(<OffersPanel offers={[...untiered, job({ id: "t", tier: "top" })]} available tier="all" onTier={() => {}} {...OFFERS_AT} />);
      expect(plain(some)).toContain("No tier");
      expect(some).toContain("c-tier");
      expect(some).not.toContain('class="group"');
    });

    it("offers every tier as a button a keyboard can reach", () => {
      const html = panel("all");
      expect(html.match(/<button type="button" aria-pressed="(?:true|false)">(?:All|Top|High|Mid|Low)<\/button>/g)).toHaveLength(5);
      expect(html).toContain('role="group" aria-label="Filter by tier"');
    });
  });
});

describe("Recent", () => {
  it("lists the events with their time, newest first as given", () => {
    const text = plain(render(<Recent events={makeState().recent} now={NOW} zone={ZONE} fresh={null} />));
    expect(text).toContain("Recent");
    expect(text.indexOf("13:42 Triage batch 14 of 27")).toBeGreaterThan(-1);
    expect(text.indexOf("13:41 Triage batch 13 of 27")).toBeGreaterThan(text.indexOf("13:42 Triage batch 14 of 27"));
  });

  it("puts a heading on each day and prints only the time in the lines", () => {
    const events = [
      event({ ts: at(13, 42), text: "Triage batch 14 of 27" }),
      event({ ts: at(13, 41), text: "Triage batch 13 of 27" }),
      event({ ts: "2026-11-26T21:05:00", source: "send", text: "Sent old001" }),
      event({ ts: "2026-11-20T09:00:00-03:00", source: "scan", text: "Scan finished: 7 found, 1 added" }),
    ];
    const html = render(<Recent events={events} now={NOW} zone={ZONE} fresh={null} />);
    expect(html.match(/<h3 class="day">[^<]*<\/h3>/g)).toEqual(['<h3 class="day">Today</h3>', '<h3 class="day">Yesterday</h3>', '<h3 class="day">Nov 20</h3>']);
    const text = plain(html);
    expect(text).toContain("Today 13:42 Triage batch 14 of 27");
    expect(text.indexOf("13:41 Triage batch 13 of 27")).toBeGreaterThan(text.indexOf("13:42 Triage"));
    expect(text).toContain("Yesterday 21:05 Sent old001");
    expect(text).toContain("Nov 20 09:00 Scan finished: 7 found, 1 added");
    expect(text).not.toContain("Nov 26");
  });

  it("keeps events whose time it cannot read in a last group without a heading", () => {
    const html = render(<Recent events={[event({ ts: at(13, 42) }), event({ ts: "yesterday", text: "broken" })]} now={NOW} zone={ZONE} fresh={null} />);
    expect(html.match(/<h3 class="day">/g)).toHaveLength(1);
    expect(plain(html)).toContain("broken");
  });

  it("gives the verb and the result their weight and the subject its grey, without changing a word", () => {
    const html = render(
      <Recent events={[event({ source: "send", text: "Queued f464cd02e1: captcha (challenge on submit)" }), event({ ts: at(13, 41), text: "Triage batch 14 of 27" })]} now={NOW} zone={ZONE} fresh={null} />,
    );
    expect(html).toContain('<span class="part-verb">Queued</span><span class="part-plain"> </span><span class="part-subject">f464cd02e1</span><span class="part-plain">: captcha (challenge on submit)</span>');
    expect(html).toContain('<span class="part-verb">Triage batch</span><span class="part-plain"> </span><span class="part-result">14 of 27</span>');
    expect(plain(html)).toContain("Queued f464cd02e1 : captcha (challenge on submit)");
  });

  it("keeps the weight only on the newest batch line of a run of wave progress, and on every line of anything else", () => {
    const batch = (minute: number, done: number): OpsEvent => event({ ts: at(13, minute), text: `Triage batch ${done} of 27` });
    const sent = event({ ts: at(13, 38), source: "send", kind: "result", text: "Sent a1b2c3" });
    const html = render(
      <Recent
        events={[batch(44, 14), batch(43, 13), batch(42, 12), sent, batch(36, 11), batch(35, 10), event({ ts: at(13, 30), kind: "end", text: "Triage wave finished" })]}
        now={NOW}
        zone={ZONE}
        fresh={null}
      />,
    );
    const line = (text: string): string => html.match(new RegExp(`<li[^>]*>(?:(?!</li>).)*${text}(?:(?!</li>).)*</li>`, "s"))?.[0] ?? "";
    // the newest of a run keeps its weight, the older ones read as plain text with the same words
    expect(line("14 of 27")).toContain('class="part-verb"');
    for (const done of ["13 of 27", "12 of 27"]) {
      expect(line(done)).not.toContain("part-verb");
      expect(line(done)).not.toContain("part-result");
      expect(line(done)).toContain('class="part-quiet"');
    }
    // a send breaks the run: the next batch line is the newest of its own run
    expect(line("Sent a1b2c3")).toContain('class="part-verb"');
    expect(line("11 of 27")).toContain('class="part-verb"');
    expect(line("10 of 27")).not.toContain("part-verb");
    // the end of a wave is not a batch line
    expect(line("Triage wave finished")).toContain('class="part-verb"');
    // nothing is dropped or reworded
    expect(plain(html)).toContain("Triage batch 13 of 27");
    expect(html.match(/<li/g)).toHaveLength(7);
  });

  it("marks only the fresh event", () => {
    const events = makeState().recent;
    const html = render(<Recent events={events} now={NOW} zone={ZONE} fresh={`${events[0].ts}|${events[0].text}`} />);
    expect(html.match(/class="[^"]*\bfresh\b/g)).toHaveLength(1);
    expect(html.indexOf("fresh")).toBeLessThan(html.indexOf("Triage batch 13 of 27"));
  });

  it("invites the first wave when there are no events", () => {
    expect(plain(render(<Recent events={[]} now={NOW} zone={ZONE} fresh={null} />))).toContain("No events yet.");
  });

  it("puts one small mark, red or amber, in front of an event that stopped or warned, and leaves its text in ink", () => {
    const html = render(
      <Recent
        events={[event({ level: "stop", text: "Run failed" }), event({ ts: at(13, 41), level: "watch", source: "send", text: "Refused a1" }), event({ ts: at(13, 40), level: "info", text: "Batch ok" }), event({ ts: at(13, 39), level: "go", text: "Done" })]}
        now={NOW}
        zone={ZONE}
        fresh={null}
      />,
    );
    expect(html.match(/class="mark mark-stop"/g)).toHaveLength(1);
    expect(html.match(/class="mark mark-watch"/g)).toHaveLength(1);
    expect(html.match(/<li/g)).toHaveLength(4);
    expect(html).not.toContain("level-stop");
    expect(html).not.toContain("level-watch");
  });

  describe("the source filter", () => {
    const events = [
      event({ ts: at(13, 42), source: "send", text: "Sent a1" }),
      event({ ts: at(13, 41), source: "scan", text: "Scan finished" }),
      event({ ts: at(13, 40), source: "run", text: "Triage batch 13 of 27" }),
      event({ ts: at(13, 39), source: "send", text: "Sent b2" }),
    ];
    const log = (group: "all" | "send" | "scan" | "waves"): string => plain(render(<RecentPanel events={events} now={NOW} zone={ZONE} fresh={null} group={group} onGroup={() => {}} />));

    it("shows everything on All, in order", () => {
      const text = log("all");
      for (const part of ["Sent a1", "Scan finished", "Triage batch 13 of 27", "Sent b2"]) expect(text).toContain(part);
    });

    it("shows only what one source wrote", () => {
      expect(log("send")).toContain("Sent a1");
      expect(log("send")).toContain("Sent b2");
      expect(log("send")).not.toContain("Scan finished");
      expect(log("scan")).toContain("Scan finished");
      expect(log("scan")).not.toContain("Sent");
      expect(log("waves")).toContain("Triage batch 13 of 27");
      expect(log("waves")).not.toContain("Scan finished");
    });

    it("keeps the panel and says so when a source has no events", () => {
      const html = render(<RecentPanel events={[events[0]]} now={NOW} zone={ZONE} fresh={null} group="scan" onGroup={() => {}} />);
      expect(plain(html)).toContain("No events from this source yet.");
      expect(html).toContain('aria-labelledby="recent-title"');
    });

    it("names the filters All, Send, Dry runs, Scan and Waves", () => {
      const html = render(<Recent events={events} now={NOW} zone={ZONE} fresh={null} />);
      expect(plain(html)).toContain("All Send Dry runs Scan Waves");
      expect(html).toContain('role="group" aria-label="Filter by source"');
    });

    describe("dry runs", () => {
      const dry = (minute: number, id: string): OpsEvent =>
        event({ ts: at(13, minute), source: "send", text: `Dry run of ${id} (plan: 5 fills, 1 uploads, note yes | real sends would queue: no confirmation signal for ashby)` });
      const mixed = [event({ ts: at(13, 44), source: "send", text: "Sent a1" }), dry(43, "d1"), dry(42, "d2"), dry(41, "d3"), event({ ts: at(13, 40), source: "scan", text: "Scan finished" }), dry(39, "d4")];
      const view = (group: "all" | "send" | "dry", onGroup: (group: string) => void = () => {}): string =>
        render(<RecentPanel events={mixed} now={NOW} zone={ZONE} fresh={null} group={group} onGroup={onGroup} />);

      it("folds a run of dry runs into one quiet line on All, keeps a lone one, and nothing is lost", () => {
        const html = view("all");
        expect(plain(html)).toContain("3 dry runs, nothing was sent. Show them");
        expect(plain(html)).not.toContain("d1");
        expect(plain(html)).toContain("d4");
        expect(html.match(/<li/g)).toHaveLength(4);
        expect(html).toContain('<button type="button" class="link-button">Show them</button>');
      });

      it("keeps dry runs out of Send and lists them, in plain words, under Dry runs", () => {
        const send = plain(view("send"));
        expect(send).toContain("Sent a1");
        expect(send).not.toContain("Dry run of");
        expect(send).not.toContain("d1");
        const dryRuns = plain(view("dry"));
        for (const id of ["d1", "d2", "d3", "d4"]) expect(dryRuns).toContain(id);
        expect(dryRuns).toContain("would fill 5 fields, attach 1 file and write a note");
        expect(dryRuns).toContain("the sender can't yet confirm a send on ashby");
        expect(dryRuns).not.toContain("Sent a1");
      });
    });

    it("names the company of a send when the state knows it, and keeps the whole line in the title", () => {
      const html = render(<Recent events={[event({ source: "send", text: "Queued a1: captcha (challenge on submit)" })]} names={{ a1: "Phantom" }} now={NOW} zone={ZONE} fresh={null} />);
      expect(plain(html)).toContain("Queued Phantom : captcha (challenge on submit)");
      expect(html).toContain('title="Queued a1: captcha (challenge on submit)"');
      expect(plain(render(<Recent events={[event({ source: "send", text: "Sent zz9" })]} names={{ a1: "Phantom" }} now={NOW} zone={ZONE} fresh={null} />))).toContain("Sent zz9");
    });
  });
});

describe("filters", () => {
  const offers = [
    job({ id: "t1", tier: "top" }),
    job({ id: "h1", tier: "high" }),
    job({ id: "h2", tier: "high" }),
    job({ id: "m1", tier: "mid" }),
    job({ id: "n1", tier: "" }),
  ];

  it("keeps the offers of one tier, in their order, and all of them for All", () => {
    expect(filterOffers(offers, "all").map((o) => o.id)).toEqual(["t1", "h1", "h2", "m1", "n1"]);
    expect(filterOffers(offers, "high").map((o) => o.id)).toEqual(["h1", "h2"]);
    expect(filterOffers(offers, "top").map((o) => o.id)).toEqual(["t1"]);
    expect(filterOffers(offers, "low")).toEqual([]);
  });

  it("never changes the list it was given", () => {
    const copy = [...offers];
    filterOffers(offers, "mid");
    expect(offers).toEqual(copy);
  });

  it("groups the events by what wrote them: real sends, dry runs, scan and waves (run)", () => {
    const events = [
      event({ source: "send", text: "Sent a" }),
      event({ source: "scan", text: "Scan b" }),
      event({ source: "run", text: "Wave c" }),
      event({ source: "send", text: "Dry run of e (plan: 1 fills, 0 uploads, note no)" }),
      event({ source: "send", text: "Sent d" }),
    ];
    expect(filterEvents(events, "all")).toHaveLength(5);
    expect(filterEvents(events, "send").map((e) => e.text)).toEqual(["Sent a", "Sent d"]);
    expect(filterEvents(events, "dry").map((e) => e.text)).toEqual(["Dry run of e (plan: 1 fills, 0 uploads, note no)"]);
    expect(filterEvents(events, "scan").map((e) => e.text)).toEqual(["Scan b"]);
    expect(filterEvents(events, "waves").map((e) => e.text)).toEqual(["Wave c"]);
    expect(eventGroup(event({ source: "run" }))).toBe("waves");
  });

  it("says how many of the offers a view shows", () => {
    expect(showing(2, 5)).toBe("Showing 2 of 5");
    expect(showing(0, 5)).toBe("Showing 0 of 5");
    expect(showing(1206, 1206)).toBe("Showing 1,206 of 1,206");
  });
});

describe("Sending", () => {
  const sending = (over: Partial<DashboardState> = {}): string => {
    const state = makeState(over);
    return render(<Sending control={state.control} today={state.today} breaker={state.breaker} pausedHosts={state.pausedHosts} />);
  };

  it("says whether sending is off or on, from the control row, as the biggest thing in the panel", () => {
    const off = sending();
    expect(plain(off)).toContain("Sending Off Only you turn it on, in the Sheet");
    expect(off).toContain('<div class="state state-off">');
    expect(off).toContain('<p class="state-word">Off</p>');
    const on = sending({ control: { enabled: true, capLow: 25, capMid: 15, perHour: 6, window: "09:00 a 20:00" } });
    expect(plain(on)).toContain("Sending On Turned on by you in the Sheet");
    expect(on).toContain('<div class="state state-on">');
    expect(on).toContain('<p class="state-word">On</p>');
    expect(plain(on)).not.toContain("Off");
  });

  it("shows the caps, the rate and the window from the control row, and a window it can't read as written", () => {
    const text = plain(sending());
    expect(text).toContain("Caps 25 low, 15 mid per day");
    expect(text).toContain("Rate 6 per hour");
    expect(text).toContain("Window 09:00 to 20:00");
    expect(plain(sending({ control: { enabled: false, capLow: 1, capMid: 1, perHour: 1, window: "mornings" } }))).toContain("Window mornings");
  });

  it("shows today's results, zeros included", () => {
    expect(plain(sending())).toContain("Today Sent 0 Queued 0 Ignored 0 Unknown 0");
    expect(plain(sending({ today: { sent: 3, queued: 1, ignored: 2, unknown: 1200 } }))).toContain("Today Sent 3 Queued 1 Ignored 2 Unknown 1,200");
  });

  it("dims a zero in today's results and leaves the other counts at full weight", () => {
    const html = sending({ today: { sent: 3, queued: 0, ignored: 2, unknown: 0 } });
    expect(html).toContain("<dd>3</dd>");
    expect(html).toContain('<dd class="zero">0</dd>');
    expect(html.match(/<dd class="zero">/g)).toHaveLength(2);
  });

  it("does not invent a state when the control row could not be read: unknown and grey dashes", () => {
    const html = sending({ control: null });
    const text = plain(html);
    expect(text).toContain("Sending Unknown The control row could not be read");
    expect(html).toContain('<div class="state state-unknown">');
    expect(text).not.toContain("Off");
    expect(text).not.toContain("On");
    expect(text).not.toContain("Caps 25");
    expect(html).toContain('class="dash"');
  });

  it("counts the failures in a row against the limit, or, once it has tripped, says Paused with the shape of a stop whatever the control row says", () => {
    expect(plain(sending())).toContain("Failures 0 of 3 in a row");
    const two = sending({ breaker: { tripped: false, fails: 2 } });
    expect(plain(two)).toContain("Failures 2 of 3 in a row");
    expect(two).toMatch(/<span class="warn-text"[^>]*>2 of 3 in a row<\/span>/);
    const STOP_SHAPE = "M8.2 2.4h7.6"; // the octagon; the disc of On and the ring of Off are circles
    const control = { capLow: 1, capMid: 1, perHour: 1, window: "09:00 a 20:00" };
    for (const enabled of [false, true]) {
      const html = sending({ breaker: { tripped: true, fails: 3 }, control: { enabled, ...control } });
      const text = plain(html);
      expect(text).toContain("Sending Paused After 3 failures in a row");
      expect(text).not.toMatch(/\bOn\b/); // never reads as sending, even when the Sheet says enabled
      expect(text).not.toContain("Off");
      expect(text).not.toContain("Turned on by you");
      expect(text).not.toContain("Only you turn it on");
      expect(text).not.toContain("Breaker");
      expect(text).not.toContain("still on");
      expect(html.match(/<svg class="glyph state-glyph".*?<\/svg>/s)?.[0]).toContain(STOP_SHAPE);
    }
    // an unreadable control row does not hide a tripped breaker either
    expect(plain(sending({ breaker: { tripped: true, fails: 3 }, control: null }))).toContain("Sending Paused After 3 failures in a row");
  });

  describe("while sending is on", () => {
    const ON = { enabled: true, capLow: 25, capMid: 15, perHour: 6, window: "09:00 a 20:00" };
    const on = (props: { waveActive?: boolean; controlGid?: number | null; sheetUrl?: string | null } = {}): string =>
      render(<Sending control={ON} today={makeState().today} breaker={{ tripped: false, fails: 0 }} pausedHosts={[]} {...props} />);

    it("reminds, louder with no wave running, that real sends can go out in the window", () => {
      const idle = on();
      expect(idle).toContain('class="reminder reminder-strong"');
      expect(plain(idle)).toContain("No wave is running, but sending is still on");
      expect(plain(idle)).toContain("They can go out 09:00 to 20:00.");
      const wave = on({ waveActive: true });
      expect(wave).toContain('class="reminder"');
      expect(plain(wave)).toContain("Sending is on for real sends too, not only this wave.");
      expect(plain(sending())).not.toContain("real sends");
    });

    it("links the way to stop it to the control tab when the tab id is known, else to the workbook", () => {
      expect(on({ sheetUrl: SHEET_URL, controlGid: 55 })).toContain(`href="${SHEET_URL}#gid=55"`);
      expect(on({ sheetUrl: SHEET_URL })).toContain(`href="${SHEET_URL}"`);
      expect(plain(on())).toContain("To stop it, set enabled to no in the control tab");
    });
  });

  it("shows the last assisted send: the company, what the person answered and when", () => {
    const last = (outcome: "sent" | "not sent" | "unclear"): string =>
      render(
        <Sending
          control={makeState().control}
          today={makeState().today}
          breaker={{ tripped: false, fails: 0 }}
          pausedHosts={[]}
          lastAssisted={{ ts: at(13, 30), id: "a1", company: "Phantom", outcome, detail: "the person saw it go through" }}
          now={NOW}
          zone={ZONE}
        />,
      );
    expect(plain(last("sent"))).toContain("Last assisted Phantom, went through, 13:30");
    expect(plain(last("not sent"))).toContain("Last assisted Phantom, not sent, 13:30");
    expect(plain(last("unclear"))).toContain("Last assisted Phantom, unclear, it may have gone out, 13:30");
    expect(plain(sending())).not.toContain("Last assisted");
  });

  it("lists the paused hosts with the minutes left under a label that counts them, or says there are none", () => {
    expect(plain(sending())).toContain("No paused hosts");
    const text = plain(sending({ pausedHosts: [{ host: "jobs.lever.co", minutesLeft: 10 }, { host: "boards.greenhouse.io", minutesLeft: 1 }] }));
    expect(text).toContain("Paused hosts, 2 jobs.lever.co, 10 min left boards.greenhouse.io, 1 min left");
    expect(text).not.toContain("No paused hosts");
  });

  it("escapes and clips the text it prints", () => {
    const html = sending({
      control: { enabled: true, capLow: 1, capMid: 1, perHour: 1, window: SCRIPT },
      pausedHosts: [{ host: SCRIPT + "h".repeat(500), minutesLeft: 3 }],
    });
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain("<script>");
    expect(html.length).toBeLessThan(4000);
  });
});

describe("Board", () => {
  it("shows every zone with the data of the state", () => {
    const text = plain(board(makeState()));
    for (const part of [
      "Job hunt ops",
      "Sheet: Job hunting",
      "2 cases need your decision in the queue tab. Sending is off. Triage wave running, 14 of 27 batches.",
      "Found 1 Triaged 929 Validated 15 Applied 0 Ignored 263",
      "Top 0 High 94 Mid 450 Low 398",
      "Today Sent 0 Queued 0 Ignored 0 Unknown 0",
      "Needs you",
      "Eligibility unclear",
      "Sending Off",
      "Caps 25 low, 15 mid per day",
      "Triage wave",
      "14 of 27 batches",
      "Best open offers",
      "Lira Development",
      "Recent",
      "Triage batch 14 of 27",
    ]) {
      expect(text).toContain(part);
    }
  });

  it("reads in the order of the zones: status, Needs you, Sending, Wave, Best open offers, Recent", () => {
    const text = plain(board(makeState()));
    const order = ["2 cases need your decision", "Needs you", "Sending Off", "Triage wave 14 of 27", "Best open offers", "Recent"].map((part) => text.indexOf(part));
    expect(order.every((index) => index >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
  });

  it("has one heading level one, the status sentence, and one main region", () => {
    const html = board(makeState());
    expect(html.match(/<h1[ >]/g)).toHaveLength(1);
    expect(html.match(/<main[ >]/g)).toHaveLength(1);
    expect(html).toMatch(/<h1 class="sentence">2 cases need your decision in the queue tab\./);
  });

  it("renders a fresh install without failing: every panel keeps its frame and says one thing", () => {
    const html = board(EMPTY_STATE());
    const text = plain(html);
    expect(text).toContain(EMPTY_WAVES);
    expect(text).toContain("Sending is off. Nothing needs you.");
    expect(text).toContain("No open cases.");
    expect(text).toContain("No open offers.");
    expect(text).toContain("No events yet.");
    expect(text).toContain("Found 0 Triaged 0 Validated 0 Applied 0 Ignored 0");
    expect(text).toContain("Top 0 High 0 Mid 0 Low 0");
    for (const title of ["needs-you-title", "sending-title", "wave-title", "best-title", "recent-title"]) {
      expect(html).toContain(`aria-labelledby="${title}"`);
    }
  });

  it("says the Sheet could not be read and does not invent numbers", () => {
    const state = EMPTY_STATE();
    state.sheet = { ok: false, ageSeconds: null, error: "network error (ENOTFOUND)" };
    state.status = { sentence: "Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.", level: "watch" };
    const html = board(state);
    const text = plain(html);
    expect(text).toContain("Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.");
    expect(text).toContain("Network error (ENOTFOUND).");
    expect(text).toContain("No Sheet data yet.");
    expect(text).toContain("Can't tell because the Sheet could not be read.");
    expect(text).not.toMatch(/Triaged \d/);
    expect(text).not.toMatch(/(Top|High|Mid|Low) \d/);
    expect(html.match(/class="dash"/g)?.length).toBeGreaterThanOrEqual(9); // the nine counts the Sheet gives
  });

  it("keeps the note in the block of the sentence, not in a banner of its own", () => {
    const state = makeState();
    state.sheet = { ok: false, ageSeconds: 240, error: "network error (ECONNRESET)" };
    state.status = { sentence: "Couldn't read the Sheet. Showing data from 4 minutes ago.", level: "watch" };
    const html = board(state);
    const block = html.slice(html.indexOf('<div class="status">'), html.indexOf("</div>", html.indexOf('<div class="status">')));
    expect(plain(block)).toContain("Couldn't read the Sheet. Showing data from 4 minutes ago.");
    expect(plain(block)).toContain("Network error (ECONNRESET). Check ~/.job-hunting/jobs.json.");
  });

  it("shows the age of the data when the last read failed but there is something to show", () => {
    const state = makeState();
    state.sheet = { ok: false, ageSeconds: 240, error: "network error (ECONNRESET)" };
    state.status = { sentence: "Couldn't read the Sheet. Showing data from 4 minutes ago.", level: "watch" };
    const text = plain(board(state));
    expect(text).toContain("Showing data from 4 minutes ago.");
    expect(text).toContain("Triaged 929");
    expect(text).toContain("Lira Development");
  });

  it("shows when it was last updated and a way into the Sheet", () => {
    const html = board(makeState());
    expect(plain(html)).toContain("Updated 13:44:10");
    expect(html).toMatch(new RegExp(`<a class="sheet-link" href="${SHEET_URL}"[^>]*>Open in Sheet</a>`));
    expect(html.match(/Open in Sheet/g)).toHaveLength(1); // the one action of the screen, not one per case
    expect(board(makeState({ sheetUrl: null }))).not.toContain("Open in Sheet");
  });

  it("says how old the Sheet data is next to Updated once it is more than a minute old", () => {
    expect(plain(board(makeState({ sheet: { ok: true, ageSeconds: 16 * 3600, error: null } })))).toContain("Updated 13:44:10 Sheet read 16 hours ago");
    expect(plain(board(makeState({ sheet: { ok: true, ageSeconds: 60, error: null } })))).not.toContain("Sheet read");
  });

  it("shows the breaker, the paused hosts and the sending numbers when sending has stopped", () => {
    const text = plain(
      board(
        makeState({
          breaker: { tripped: true, fails: 3 },
          pausedHosts: [{ host: "jobs.lever.co", minutesLeft: 10 }],
          today: { sent: 4, queued: 1, ignored: 0, unknown: 0 },
          status: { sentence: "Sending is paused after 3 failures in a row. Ask your agent to check the log and resume it.", level: "stop" },
        }),
      ),
    );
    expect(text).toContain("Sending is paused after 3 failures in a row. Ask your agent to check the log and resume it.");
    expect(text).toContain("Sending Paused After 3 failures in a row");
    expect(text).toContain("jobs.lever.co, 10 min left");
    expect(text).toContain("Today Sent 4 Queued 1 Ignored 0 Unknown 0");
  });
});

describe("untrusted offer text", () => {
  const hostile = (): DashboardState =>
    makeState({
      needsYou: [queueRow({ company: SCRIPT, title: SCRIPT, reason: SCRIPT, detail: SCRIPT })],
      best: [job({ company: SCRIPT, title: SCRIPT, location: SCRIPT, rank: SCRIPT, posted: SCRIPT, tier: `"><img src=x onerror=alert(1)>` as Job["tier"] })],
      recent: [event({ text: SCRIPT }), event({ ts: at(13, 41), source: "send", text: `Sent ${SCRIPT}: ${SCRIPT}` }), event({ ts: at(13, 40), source: "scan", text: `Scan of ${SCRIPT} finished: 1 found, 0 added` })],
      pausedHosts: [{ host: SCRIPT, minutesLeft: 3 }],
      status: { sentence: SCRIPT, level: "info" },
    });

  it("escapes it everywhere and never emits a script element or an injected tag", () => {
    const html = board(hostile());
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain("<script>alert");
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img");
    expect(plain(html)).toContain(SCRIPT);
  });

  it("escapes it in each component on its own", () => {
    const state = hostile();
    for (const html of [
      render(<NeedsYou cases={state.needsYou} sheetOk />),
      render(<BestOffers offers={state.best} available {...OFFERS_AT} />),
      render(<Recent events={state.recent} now={NOW} zone={ZONE} fresh={null} />),
      render(<StatusLine status={state.status} connection="live" sheetError={SCRIPT} />),
      render(<Wave wave={{ run: runMeta({ type: SCRIPT }), active: true }} now={NOW} zone={ZONE} />),
      render(<Sending control={state.control} today={state.today} breaker={state.breaker} pausedHosts={state.pausedHosts} />),
    ]) {
      expect(html).toContain("&lt;script&gt;");
      expect(html).not.toContain("<script>alert");
    }
  });

  it("never lets an offer's text choose a class", () => {
    const html = render(<BestOffers offers={[job({ tier: `x" onmouseover="alert(1)` as Job["tier"] }), job({ id: "j2", tier: "top" })]} available {...OFFERS_AT} />);
    expect(html).not.toContain("onmouseover=");
    expect(html).toContain("pill-tier-none");
  });

  it("clips a very long string instead of letting it through whole", () => {
    const long = "x".repeat(5000);
    const html = render(<NeedsYou cases={[queueRow({ detail: long, title: long, company: long })]} sheetOk />);
    expect(html.length).toBeLessThan(3000);
    expect(plain(html)).toContain("xxx\u2026");
    const table = render(<BestOffers offers={[job({ company: long, title: long, location: long, rank: long })]} available {...OFFERS_AT} />);
    expect(table.length).toBeLessThan(3500);
  });
});

describe("safeUrl", () => {
  it("lets only http and https addresses through", () => {
    expect(safeUrl("https://boards.example.test/a?b=1")).toBe("https://boards.example.test/a?b=1");
    expect(safeUrl("http://localhost:4310/x")).toBe("http://localhost:4310/x");
    for (const bad of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "//evil.test/x", "/relative", "", "not a url"]) {
      expect(safeUrl(bad)).toBeNull();
    }
    expect(safeUrl(null)).toBeNull();
  });
});

describe("clip", () => {
  it("keeps short text and cuts long text with an ellipsis within the limit", () => {
    expect(clip("short", 10)).toBe("short");
    expect(clip("a".repeat(11), 10)).toBe(`${"a".repeat(9)}\u2026`);
    expect(clip("a".repeat(10), 10)).toBe("a".repeat(10));
  });
});

describe("usableZone", () => {
  it("keeps a zone the runtime knows and falls back to UTC for an empty, unknown or invalid one", () => {
    expect(usableZone("America/Argentina/Buenos_Aires")).toBe("America/Argentina/Buenos_Aires");
    expect(usableZone("UTC")).toBe("UTC");
    expect(usableZone("")).toBe("UTC");
    expect(usableZone("Etc/Unknown")).toBe("UTC");
    expect(usableZone("Foo/Bar")).toBe("UTC");
    expect(usableZone(undefined)).toBe("UTC");
  });
});

describe("mergeEvents", () => {
  it("puts the newest first and drops events already there (same time and text)", () => {
    const a = event({ ts: at(13, 40), text: "A" });
    const b = event({ ts: at(13, 41), text: "B" });
    const c = event({ ts: at(13, 42), text: "C" });
    const merged = mergeEvents([b, a], [b, c], 20, ZONE);
    expect(merged.map((e) => e.text)).toEqual(["C", "B", "A"]);
  });

  it("keeps two events with the same time but different text", () => {
    const first = event({ ts: at(13, 40), text: "first" });
    const second = event({ ts: at(13, 40), text: "second" });
    expect(mergeEvents([first], [second], 20, ZONE).map((e) => e.text)).toEqual(["second", "first"]);
  });

  it("keeps at most the limit, the newest ones", () => {
    const many = Array.from({ length: 30 }, (_, i) => event({ ts: at(12, i), text: `event ${i}` }));
    const merged = mergeEvents([], many, 20, ZONE);
    expect(merged).toHaveLength(20);
    expect(merged[0].text).toBe("event 29");
    expect(merged[19].text).toBe("event 10");
  });

  it("merges a reconnect backlog into the current list without duplicates or losses", () => {
    const current = Array.from({ length: 20 }, (_, i) => event({ ts: at(12, 59 - i), text: `event ${59 - i}` }));
    const backlog = [...current].reverse(); // the stream sends the last 20 oldest first
    const merged = mergeEvents(current, [...backlog, event({ ts: at(13, 0), text: "new" })], 20, ZONE);
    expect(merged).toHaveLength(20);
    expect(merged[0].text).toBe("new");
    expect(new Set(merged.map((e) => `${e.ts}|${e.text}`)).size).toBe(20);
  });

  it("does not change its inputs", () => {
    const current = [event({ ts: at(13, 41), text: "B" })];
    const incoming = [event({ ts: at(13, 40), text: "A" }), event({ ts: at(13, 42), text: "C" })];
    mergeEvents(current, incoming, 20, ZONE);
    expect(current.map((e) => e.text)).toEqual(["B"]);
    expect(incoming.map((e) => e.text)).toEqual(["A", "C"]);
  });

  it("puts events with an unreadable time last instead of failing", () => {
    const broken = event({ ts: "yesterday", text: "broken" });
    const fine = event({ ts: at(13, 42), text: "fine" });
    expect(mergeEvents([broken], [fine], 20, ZONE).map((e) => e.text)).toEqual(["fine", "broken"]);
  });
});

describe("Wave without a known size", () => {
  const wave = (run: Partial<RunMeta>, active: boolean) => render(<Wave wave={{ run: runMeta({ total: 0, ...run }), active }} now={NOW} zone={ZONE} />);

  it("says how many batches a finished wave did, never 'of 0'", () => {
    const text = plain(wave({ status: "ok", done: 5, ok: 5, updated: at(11, 40) }, false));
    expect(text).toContain("finished, 5 batches done");
    expect(text).toContain("ended 11:40 (2 hours ago)");
    expect(text).not.toContain("of 0");
    expect(plain(wave({ status: "failed", done: 1, ok: 0, fail: 1 }, false))).toContain("failed, 1 batch done");
    expect(plain(wave({ status: "stopped", done: 0, ok: 0 }, false))).toContain("stopped, 0 batches done");
  });

  it("says the same for a running wave, and draws no bar it cannot fill", () => {
    const html = wave({ done: 5, ok: 5 }, true);
    expect(plain(html)).toContain("5 batches done");
    expect(plain(html)).not.toContain("of 0");
    expect(html).not.toContain("progressbar");
  });
});

describe("times in an explicit zone", () => {
  it("prints a time with a zone on the clock of the given zone", () => {
    expect(clock("2026-11-27T13:42:10-03:00", NOW, "America/Argentina/Buenos_Aires")).toBe("13:42");
    expect(clock("2026-11-27T13:42:10-03:00", NOW, "Asia/Tokyo")).toBe("01:42"); // now is 01:44 on Nov 28 there
    expect(clock("2026-11-27T22:30:00Z", NOW, ZONE, true)).toBe("19:30:00");
  });

  it("carries the day when it is not the day of now in that zone", () => {
    expect(clock("2026-11-27T13:42:10-03:00", "2026-11-28T16:44:10.000Z", "Asia/Tokyo")).toBe("Nov 28 01:42");
    expect(clock("2026-11-26T21:05:00-03:00", NOW, ZONE)).toBe("Nov 26 21:05");
  });

  it("reads a time without a zone (the send log) as wall time in the given zone, not in the zone of the machine", () => {
    expect(clock("2026-11-27T15:29:32", NOW, ZONE)).toBe("15:29");
    expect(clock("2026-11-27T15:29:32", NOW, "Asia/Tokyo")).toBe("Nov 27 15:29");
    // New York is on summer time in July: noon there is 16:00 UTC.
    expect(ago("2026-07-01T12:00:00", "2026-07-01T16:30:00.000Z", "America/New_York")).toBe("30 min ago");
    expect(ago("2026-07-01T12:00:00", "2026-07-01T16:30:00.000Z", "Asia/Tokyo")).toBe("13 hours ago");
  });

  it("never prints hour 24 at midnight", () => {
    expect(clock("2026-11-27T15:00:05Z", "2026-11-27T15:10:00Z", "Asia/Tokyo", true)).toBe("00:00:05");
  });

  it("gives nothing for text that is not a time", () => {
    expect(clock("yesterday", NOW, ZONE)).toBe("");
    expect(clock("", NOW, ZONE)).toBe("");
    expect(ago("soon", NOW, ZONE)).toBe("");
  });
});

describe("days and ages", () => {
  it("prints the time of day without the day", () => {
    expect(timeOf("2026-11-26T21:05:00-03:00", ZONE)).toBe("21:05");
    expect(timeOf("2026-11-27T15:29:32", "Asia/Tokyo")).toBe("15:29"); // a time without a zone is wall time in the zone given
    expect(timeOf("soon", ZONE)).toBe("");
  });

  it("names the calendar day of an event in the zone of the computer, not in UTC", () => {
    expect(dayKey("2026-11-27T01:30:00Z", ZONE)).toBe("2026-11-26"); // 22:30 the day before in Buenos Aires
    expect(dayKey("2026-11-27T01:30:00Z", "UTC")).toBe("2026-11-27");
    expect(dayKey("", ZONE)).toBe("");
  });

  it("labels a day Today, Yesterday or by its date, with the year only when it is not this one", () => {
    expect(dayLabel("2026-11-27T09:00:00-03:00", NOW, ZONE)).toBe("Today");
    expect(dayLabel("2026-11-27T00:01:00-03:00", NOW, ZONE)).toBe("Today");
    expect(dayLabel("2026-11-26T23:59:00-03:00", NOW, ZONE)).toBe("Yesterday");
    expect(dayLabel("2026-11-25T10:00:00-03:00", NOW, ZONE)).toBe("Nov 25");
    expect(dayLabel("2025-12-31T10:00:00-03:00", NOW, ZONE)).toBe("Dec 31 2025");
    expect(dayLabel("soon", NOW, ZONE)).toBe("");
    expect(dayLabel("2026-11-27T09:00:00-03:00", "not a time", ZONE)).toBe("");
  });

  it("counts the days on the calendar of the zone given", () => {
    // 01:42 on Nov 28 in Tokyo: the day of NOW there, and the day before the later "now"
    expect(dayLabel("2026-11-27T13:42:10-03:00", NOW, "Asia/Tokyo")).toBe("Today");
    expect(dayLabel("2026-11-27T13:42:10-03:00", "2026-11-28T16:44:10.000Z", "Asia/Tokyo")).toBe("Yesterday");
  });

  it("says how old a posting is in the shortest honest unit", () => {
    // NOW is Nov 27 in Buenos Aires
    expect(postedAge("2026-11-27", NOW, ZONE)).toBe("today");
    expect(postedAge("2026-11-30", NOW, ZONE)).toBe("today"); // dated ahead: never a negative age
    expect(postedAge("2026-11-26", NOW, ZONE)).toBe("1d");
    expect(postedAge("2026-11-14", NOW, ZONE)).toBe("13d");
    expect(postedAge("2026-11-13", NOW, ZONE)).toBe("2w"); // 14 days
    expect(postedAge("2026-10-01", NOW, ZONE)).toBe("8w"); // 57 days
    expect(postedAge("2026-09-28", NOW, ZONE)).toBe("2mo"); // 60 days
    expect(postedAge("2026-02-28", NOW, ZONE)).toBe("9mo"); // 272 days
  });

  it("gives nothing for a posting date that is not a real date", () => {
    for (const bad of ["", "soon", "2026-13-01", "2026-02-30", "27/11/2026", "2026-11-2"]) expect(postedAge(bad, NOW, ZONE)).toBe("");
    expect(postedAge("2026-11-20", "not a time", ZONE)).toBe("");
  });
});

describe("splitEvent", () => {
  const pieces = (source: OpsEvent["source"], text: string): string[] => splitEvent({ source }, text).map((part) => `${part.role}:${part.text}`);

  it("cuts a send result into what happened, to what and the reason", () => {
    expect(pieces("send", "Queued f464cd02e1: captcha (challenge on submit)")).toEqual(["verb:Queued", "plain: ", "subject:f464cd02e1", "plain:: captcha (challenge on submit)"]);
    expect(pieces("send", "Sent c3d49a77e2")).toEqual(["verb:Sent", "plain: ", "subject:c3d49a77e2"]);
    expect(pieces("send", "Dry run of 9bf09eb68a: eligibility unclear (possible region)")).toEqual(["verb:Dry run of", "plain: ", "subject:9bf09eb68a", "plain:: eligibility unclear (possible region)"]);
    expect(pieces("send", "Refused: no account")).toEqual(["verb:Refused", "plain:: no account"]);
    expect(pieces("send", "Unknown outcome for a1")).toEqual(["verb:Unknown outcome for", "plain: ", "subject:a1"]);
    expect(pieces("send", "Waiting to send a1: host paused (x.example is paused; 2 more rows wait for this site)")).toEqual([
      "verb:Waiting to send",
      "plain: ",
      "subject:a1",
      "plain:: host paused (x.example is paused; 2 more rows wait for this site)",
    ]);
  });

  it("cuts a scan into its verb, the company in grey and the numbers in weight", () => {
    expect(pieces("scan", "Scan of Globex Labs finished: 12 found, 0 added")).toEqual(["verb:Scan", "quiet: of ", "subject:Globex Labs", "quiet: finished: ", "result:12 found, 0 added"]);
    expect(pieces("scan", "Scan finished: 7269 found, 1000 added, 2 sources failed")).toEqual(["verb:Scan", "quiet: finished: ", "result:7269 found, 1000 added, 2 sources failed"]);
    expect(pieces("scan", "Dry scan of Globex ended without a receipt: timed out")).toEqual(["verb:Dry scan", "quiet: of ", "subject:Globex", "quiet: ended without a receipt: timed out"]);
  });

  it("cuts a wave event into the wave and its numbers", () => {
    expect(pieces("run", "Triage batch 14 of 27")).toEqual(["verb:Triage batch", "plain: ", "result:14 of 27"]);
    expect(pieces("run", "Triage 5 batches done")).toEqual(["verb:Triage", "plain: ", "result:5 batches done"]);
    expect(pieces("run", "Triage wave finished")).toEqual(["verb:Triage wave", "plain: ", "result:finished"]);
  });

  it("never adds, drops or rewords a character, and keeps a line it does not know as one piece", () => {
    const samples: [OpsEvent["source"], string][] = [
      ["send", "Sent"],
      ["send", "Log entry: odd"],
      ["send", "Sentinel x: y (z)"],
      ["send", SCRIPT],
      ["send", `Sent ${SCRIPT}: ${SCRIPT}`],
      ["scan", `Scan of ${SCRIPT} finished: 1 found, 0 added`],
      ["scan", "Scan of  finished: 1 found, 0 added"],
      ["scan", "something else"],
      ["run", "Triage wave progress"],
      ["run", "3 batch 4 of 5"],
      ["run", ""],
    ];
    for (const [source, text] of samples) {
      expect(splitEvent({ source }, text).map((part) => part.text).join(""), text).toBe(text);
    }
    expect(pieces("scan", "something else")).toEqual(["plain:something else"]);
    expect(pieces("send", SCRIPT)).toEqual([`plain:${SCRIPT}`]);
  });
});

describe("hydration safety", () => {
  const machineZone = process.env.TZ;
  afterEach(() => {
    if (machineZone === undefined) delete process.env.TZ;
    else process.env.TZ = machineZone;
  });

  /** Whether this runtime follows a change of `process.env.TZ` (Node does on Windows, macOS and Linux). */
  const followsZoneChanges = (): boolean => {
    process.env.TZ = "Asia/Tokyo";
    return new Date(NOW).getHours() === 1;
  };

  // The server renders in the zone of the computer, the browser may be anywhere: both must print the same text.
  const markupIn = (zoneOfMachine: string): string => {
    process.env.TZ = zoneOfMachine;
    const state = makeState({
      wave: { run: runMeta({ status: "ok", done: 27, updated: at(11, 40) }), active: false },
      recent: [
        event({ ts: "2026-11-27T13:43:00", source: "send", text: "Sent abc123" }), // the send log has no zone
        event({ ts: at(13, 42), text: "Triage batch 14 of 27" }),
        event({ ts: "2026-11-26T21:05:00", source: "send", text: "Sent old001" }),
      ],
    });
    return board(state, { recent: mergeEvents(state.recent, [], 20, ZONE) });
  };

  it.skipIf(!followsZoneChanges())("renders the same markup whatever the zone of the machine", () => {
    const server = markupIn("America/Argentina/Buenos_Aires");
    for (const browser of ["Asia/Tokyo", "America/New_York", "Pacific/Auckland", "UTC"]) {
      expect(markupIn(browser), browser).toBe(server);
    }
    const text = plain(server);
    expect(text).toContain("started 13:20");
    expect(text).toContain("ended 11:40");
    expect(text).toContain("Updated 13:44:10");
    expect(text.indexOf("13:43 Sent abc123")).toBeGreaterThan(-1);
    expect(text.indexOf("13:42 Triage batch 14 of 27")).toBeGreaterThan(text.indexOf("13:43 Sent abc123"));
    expect(text.indexOf("Yesterday 21:05 Sent old001")).toBeGreaterThan(text.indexOf("13:42 Triage batch 14 of 27"));
  });
});

describe("createRefresher", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  const sheet = (error: string | null): DashboardState => makeState({ sheet: { ok: error === null, ageSeconds: 5, error } });
  const DOWN = "Sheet read timed out";

  it("asks again after 3 seconds while the Sheet could not be read, and stops once it can", async () => {
    vi.useFakeTimers();
    const load = vi.fn(async () => sheet(null));
    const applied: DashboardState[] = [];
    createRefresher({ initial: sheet(DOWN), load, apply: (state) => applied.push(state), retryMs: 3_000 });

    await vi.advanceTimersByTimeAsync(2_999);
    expect(load).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(load).toHaveBeenCalledTimes(1);
    expect(applied).toHaveLength(1);

    await vi.advanceTimersByTimeAsync(120_000);
    expect(load).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps one retry pending while the Sheet stays down, spaced by the delay (no tight loop)", async () => {
    vi.useFakeTimers();
    const load = vi.fn(async () => sheet(DOWN));
    const refresher = createRefresher({ initial: sheet(DOWN), load, apply: () => {}, retryMs: 3_000 });

    for (let round = 1; round <= 5; round += 1) {
      await vi.advanceTimersByTimeAsync(3_000);
      expect(load).toHaveBeenCalledTimes(round);
      expect(vi.getTimerCount()).toBe(1);
    }
    await vi.advanceTimersByTimeAsync(2_999);
    expect(load).toHaveBeenCalledTimes(5);

    // Asking by hand, even twice at once, never leaves two retries behind.
    await Promise.all([refresher.refresh(), refresher.refresh()]);
    expect(vi.getTimerCount()).toBe(1);
  });

  it("arms nothing for a healthy state", async () => {
    vi.useFakeTimers();
    const load = vi.fn(async () => sheet(null));
    const refresher = createRefresher({ initial: sheet(null), load, apply: () => {}, retryMs: 3_000 });
    expect(vi.getTimerCount()).toBe(0);
    await refresher.refresh();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("arms a retry when a manual refresh brings a Sheet error, and not for a request that failed outright", async () => {
    vi.useFakeTimers();
    let answer: DashboardState | null = sheet(DOWN);
    const load = vi.fn(async () => answer);
    const applied: DashboardState[] = [];
    const refresher = createRefresher({ initial: sheet(null), load, apply: (state) => applied.push(state), retryMs: 3_000 });

    await refresher.refresh();
    expect(applied).toHaveLength(1);
    expect(vi.getTimerCount()).toBe(1);

    answer = null; // the retry's request fails outright: nothing is applied and the regular poll takes over
    await vi.advanceTimersByTimeAsync(3_000);
    expect(load).toHaveBeenCalledTimes(2);
    expect(applied).toHaveLength(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("cancels the pending retry when stopped and drops an answer still on its way", async () => {
    vi.useFakeTimers();
    const stopped = createRefresher({ initial: sheet(DOWN), load: vi.fn(async () => sheet(null)), apply: () => {}, retryMs: 3_000 });
    stopped.stop();
    expect(vi.getTimerCount()).toBe(0);

    let release: (state: DashboardState) => void = () => {};
    const slow = new Promise<DashboardState>((resolve) => {
      release = resolve;
    });
    const applied: DashboardState[] = [];
    const refresher = createRefresher({ initial: sheet(null), load: () => slow, apply: (state) => applied.push(state), retryMs: 3_000 });
    const pending = refresher.refresh();
    refresher.stop();
    release(sheet(DOWN));
    await pending;
    expect(applied).toEqual([]);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("interface text rules", () => {
  const FORBIDDEN = /[\u00b7\u2192\u2014\u2013]/;
  // Uppercase labels: a text node that has letters and no lowercase ones (numbers and "~/.job-hunting" are not flagged).
  const allCaps = (html: string): string[] =>
    html
      .split(/<[^>]*>/)
      .map((node) => plain(node))
      .filter((node) => /[A-Za-z]{3,}/.test(node) && node === node.toUpperCase());

  const states = (): DashboardState[] => {
    const failed = EMPTY_STATE();
    failed.sheet = { ok: false, ageSeconds: null, error: "network error (ENOTFOUND)" };
    failed.status = { sentence: "Couldn't read the Sheet. Check ~/.job-hunting/jobs.json.", level: "watch" };
    const stale = makeState({ wave: { run: runMeta({ status: "ok", done: 27 }), active: false } });
    stale.sheet = { ok: false, ageSeconds: 240, error: "the Sheet answered HTTP 500" };
    const paused = makeState({
      breaker: { tripped: true, fails: 5 },
      pausedHosts: [{ host: "jobs.lever.co", minutesLeft: 10 }],
      today: { sent: 3, queued: 1, ignored: 2, unknown: 1 },
      best: [job({ tier: "top" }), job({ id: "j2", tier: "low", rank: "", location: "" }), job({ id: "j3", tier: "" })],
      recent: [event({ level: "stop", text: "Run failed" }), event({ ts: at(13, 41), level: "watch", source: "send", text: "Refused" })],
      status: { sentence: "Sending is paused after repeated failures. Check the log, then run send.py resume.", level: "stop" },
    });
    return [makeState(), EMPTY_STATE(), failed, stale, paused, makeState({ control: null })];
  };

  it("emits no uppercase labels, middle dots, arrows or dashes in any state", () => {
    for (const state of states()) {
      for (const connection of ["live", "offline", "connecting"] as const) {
        const html = board(state, { connection });
        expect(plain(html)).not.toMatch(FORBIDDEN);
        expect(html).not.toMatch(FORBIDDEN); // attributes too: titles, labels, hrefs
        expect(allCaps(html)).toEqual([]);
        expect(html).not.toContain("<ol");
      }
    }
  });

  it("does not use raw HTML injection, arrows, middle dots, dashes or uppercase transforms in the sources", () => {
    const root = join(import.meta.dirname, "..");
    const sources = readdirSync(root, { recursive: true, withFileTypes: true })
      .filter((entry) => entry.isFile() && /\.(tsx?|css)$/.test(entry.name) && !/\.test\./.test(entry.name))
      .map((entry) => join(entry.parentPath, entry.name))
      .filter((file) => /^(components|app)[\\/]/.test(relative(root, file)));
    expect(sources.some((file) => file.endsWith("Live.tsx"))).toBe(true);
    for (const file of sources) {
      const source = readFileSync(file, "utf8");
      expect(source, file).not.toContain("dangerously".concat("SetInnerHTML"));
      expect(source, file).not.toMatch(FORBIDDEN);
      expect(source, file).not.toMatch(/text-transform\s*:\s*uppercase/);
    }
  });
});
