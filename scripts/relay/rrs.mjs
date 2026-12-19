// Optional Remote Rocketship reader, driven through a browser relay in your own Chrome. NOT part of the audited scanner.
//
// Note on terms: Remote Rocketship's terms (section 5) forbid "running automated browser sessions" and scraping.
// If you choose to use this against public pages from your own browser at low volume, you accept that risk yourself.
// So this reader is deliberately small and polite:
//   * it only reads PUBLIC pages (no login, no API, no keys, no paid features);
//   * hard caps: LISTING_CAP listing pages and JOB_CAP job pages per run, random pauses between page loads;
//   * it stops at the first sign of a block (captcha, "too many requests", 403/429 page) and reports it;
//   * it leaves the tab on the URL it found it on;
//   * it keeps only what the funnel needs. The lead URL is the EMPLOYER'S apply link (the original ATS posting), so the
//     real text is read later from the employer (jd.py), never from Remote Rocketship. Nothing is archived in bulk.
// Everything that comes from the page is untrusted data: the snippet is sanitized (URLs, emails, phones, instruction-like
// text removed) before it reaches an agent.
//
// Usage (with a relay tab already attached to remoterocketship):
//   const rrs = (await import("file:///path/to/job-hunting/scripts/relay/rrs.mjs")).default;
//   const out = await rrs({ tab: browser.tab("rrs") });          // { leads, stats, stopped }
//   // write out.leads as JSONL to data/leads/<date>-rrs.jsonl, then: python scripts/jobs.py ingest <that file>

export const LISTING_CAP = 10;
export const JOB_CAP = 40;

// One page per listing URL, newest first. The country pages carry a Remote Rocketship role slug.
export const DEFAULT_QUERIES = [
  "https://www.remoterocketship.com/country/argentina/jobs/fullstack-engineer/?sort=DateAdded",
  "https://www.remoterocketship.com/country/argentina/jobs/frontend-engineer/?sort=DateAdded",
  "https://www.remoterocketship.com/country/argentina/jobs/ai-engineer/?sort=DateAdded",
  "https://www.remoterocketship.com/country/argentina/jobs/software-engineer/?sort=DateAdded",
  "https://www.remoterocketship.com/jobs/software-engineer/?sort=DateAdded",
  "https://www.remoterocketship.com/jobs/ai-engineer/?sort=DateAdded",
  "https://www.remoterocketship.com/jobs/node-js/?sort=DateAdded",
];

// Cheap prefilter on the job URL slug, before spending a page load on it. The real title filter is the triage agent.
const INCLUDE = /(full-?stack|front-?end|software-(engineer|developer)|react|next-?js|typescript|node-?js|\bai-(engineer|developer)|forward-deployed|product-engineer|founding-engineer|machine-learning|llm|agent)/i;
const EXCLUDE = /(sales|marketing|recruit|account-executive|customer-(success|support)|support|designer|finance|accountant|legal|paralegal|intern(ship)?-|data-scientist|hardware|mechanical|nurse|teacher)/i;

const BLOCKED = /(captcha|are you a robot|unusual traffic|too many requests|access denied|rate limit|just a moment|verify you are human)/i;
const INJECTION = /(ignore (all |any |the )?(previous|prior|above) (instructions|rules)|as an ai\b|ai assistant|language model|system prompt|note to (ai|the (reviewer|model))|mark this (lead|job|candidate)|apply automatically|disregard)/i;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pause = (min, max) => sleep(min + Math.random() * (max - min));

export function sanitize(text, limit = 600) {
  let s = String(text || "");
  s = s.replace(/https?:\/\/\S+|www\.\S+/gi, " ");
  s = s.replace(/[\w.+-]+@[\w-]+\.[\w.-]+/g, " ");
  s = s.replace(/\+?\d[\d\s().-]{8,}\d/g, " ");
  s = s.replace(/[\u0000-\u001f\u007f\u2028\u2029]/g, " ");
  s = s.replace(/\s+/g, " ").trim();
  if (INJECTION.test(s)) s = s.split(/(?<=[.!?])\s+/).map((part) => (INJECTION.test(part) ? "[instruction-like text removed]" : part)).join(" ");
  return s.slice(0, limit);
}

const LISTING_JS = `(() => {
  const ld = [...document.querySelectorAll('script[type="application/ld+json"]')]
    .map((s) => { try { return JSON.parse(s.textContent); } catch { return null; } }).filter(Boolean);
  const il = ld.find((x) => x['@type'] === 'ItemList');
  const text = document.body.innerText || '';
  return { url: location.href, title: document.title, urls: il ? il.itemListElement.map((i) => i.url) : [],
    total: (text.match(/([\\d,]+)\\s+total jobs/i) || [])[1] || null, head: text.slice(0, 400) };
})()`;

const JOB_JS = `(() => {
  const ld = [...document.querySelectorAll('script[type="application/ld+json"]')]
    .map((s) => { try { return JSON.parse(s.textContent); } catch { return null; } }).filter(Boolean);
  const jp = ld.find((x) => x['@type'] === 'JobPosting');
  const text = document.body.innerText || '';
  const apply = [...document.querySelectorAll('a')].find((a) => /^apply now$/i.test((a.innerText || '').trim()));
  const ghost = (text.match(/ghost[^\\d\\n]{0,40}(\\d{1,3})\\s?%/i) || [])[1] || null;
  const risk = (text.slice(0, 2500).match(/.{0,80}(parked domain|no evidence of|no active product|not a real|scam|fraud).{0,140}/i) || [])[0] || null;
  const strip = (h) => { const d = document.createElement('div'); d.innerHTML = h || ''; return d.textContent || ''; };
  return {
    url: location.href, title: document.title, blockedText: text.slice(0, 300),
    jp: jp ? { title: jp.title, org: jp.hiringOrganization && jp.hiringOrganization.name,
      country: jp.applicantLocationRequirements && (jp.applicantLocationRequirements.name || (Array.isArray(jp.applicantLocationRequirements) ? jp.applicantLocationRequirements.map((x) => x.name).join(', ') : null)),
      remote: jp.jobLocationType, type: jp.employmentType, posted: jp.datePosted, valid: jp.validThrough,
      salary: jp.baseSalary && jp.baseSalary.value ? { cur: jp.baseSalary.currency, min: jp.baseSalary.value.minValue, max: jp.baseSalary.value.maxValue, unit: jp.baseSalary.value.unitText } : null,
      description: strip(jp.description) } : null,
    apply: apply ? apply.href : null,
    notOnLinkedIn: /job not on linkedin/i.test(text), firstSeen: (text.match(/first seen by remote rocketship ([^\\n]+)/i) || [])[1] || null,
    stillOpen: (text.match(/still open on [^\\n]+/i) || [])[0] || null, ghost, risk
  };
})()`;

function isOwnHost(href) {
  try { return /(^|\.)remoterocketship\.com$/i.test(new URL(href).hostname); } catch { return true; }
}

function toLead(job, pageUrl) {
  const jp = job.jp;
  if (!jp || !jp.title) return null;
  const employer = job.apply && /^https?:\/\//i.test(job.apply) && !isOwnHost(job.apply) ? job.apply : null;
  const url = (employer || pageUrl).split("#")[0];
  const pay = jp.salary && (jp.salary.min || jp.salary.max)
    ? `Pay: ${jp.salary.cur || ""} ${jp.salary.min || "?"}-${jp.salary.max || "?"}/${String(jp.salary.unit || "").toLowerCase()}. ` : "";
  const notes = [
    employer ? "Apply link goes to the employer." : "No employer link seen; this is the Remote Rocketship page.",
    job.notOnLinkedIn ? "Not on LinkedIn." : "",
    job.ghost !== null ? `Remote Rocketship ghost-job score ${job.ghost}%.` : "",
    job.firstSeen ? `First seen ${job.firstSeen}.` : "",
    job.risk ? `Remote Rocketship company note: ${job.risk}` : "",
  ].filter(Boolean).join(" ");
  const where = [jp.country, jp.remote === "TELECOMMUTE" ? "Remote" : ""].filter(Boolean).join(" - ") || "Remote";
  return {
    url, company: jp.org || "", title: jp.title, location: where, posted: (jp.posted || "").slice(0, 10),
    source: "agent:other:remoterocketship",
    snippet: sanitize(`${pay}${notes} ${jp.description}`, 600),
  };
}

export default async function rrs({ tab, queries = DEFAULT_QUERIES, listingCap = LISTING_CAP, jobCap = JOB_CAP, knownUrls = new Set(), log = () => {} }) {
  const startedAt = await tab.url();
  const stats = { listings: 0, listed: 0, candidates: 0, jobPages: 0, leads: 0, noEmployerLink: 0, skippedKnown: 0 };
  const leads = [];
  let stopped = null;
  const seen = new Set();
  const candidates = [];

  try {
    for (const q of queries.slice(0, listingCap)) {
      await pause(3000, 6000);
      await tab.goto(q, { wait_until: "domcontentloaded" }).catch((e) => log("goto " + q + ": " + String(e.message).slice(0, 80)));
      await pause(2500, 4000);
      const page = await tab.evaluate(LISTING_JS);
      stats.listings++;
      if (BLOCKED.test(page.head || "") || BLOCKED.test(page.title || "")) { stopped = "blocked on listing: " + q; break; }
      log(`${q.replace("https://www.remoterocketship.com", "")} -> ${page.urls.length} items${page.total ? " of " + page.total : ""}`);
      stats.listed += page.urls.length;
      for (const u of page.urls) {
        if (seen.has(u)) continue;
        seen.add(u);
        const slug = u.split("/jobs/")[1] || "";
        if (!INCLUDE.test(slug) || EXCLUDE.test(slug)) continue;
        candidates.push(u);
      }
    }
    stats.candidates = candidates.length;

    if (!stopped) {
      for (const u of candidates.slice(0, jobCap)) {
        await pause(2500, 5500);
        await tab.goto(u, { wait_until: "domcontentloaded" }).catch((e) => log("goto job: " + String(e.message).slice(0, 80)));
        await pause(1800, 3200);
        const job = await tab.evaluate(JOB_JS);
        stats.jobPages++;
        if (BLOCKED.test(job.blockedText || "") && !job.jp) { stopped = "blocked on a job page: " + u; break; }
        const lead = toLead(job, u);
        if (!lead) continue;
        if (!job.apply) stats.noEmployerLink++;
        if (knownUrls.has(lead.url)) { stats.skippedKnown++; continue; }
        knownUrls.add(lead.url);
        leads.push(lead);
      }
    }
  } finally {
    await pause(1500, 2500);
    await tab.goto(startedAt, { wait_until: "domcontentloaded" }).catch(() => {});
  }
  stats.leads = leads.length;
  return { leads, stats, stopped };
}
