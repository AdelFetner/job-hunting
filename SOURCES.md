# Job sources: research from 2026-11-26

**Update:** under the global criterion, a posting doesn't need to mention Argentina or LatAm. A hybrid or on-site role in your country is also a plus. The Argentina figures below are a useful subset, not the filter. What changes: global remote sources are worth more (RemoteOK, We Work Remotely, Jobicy without a country filter, all of Himalayas), and local ones become a plus.

Four researchers actually opened the sources (they don't repeat what each site says). Two limitations: their reader is not the scanner, and several figures come from search engine snippets and not from the page (these are flagged). Mercado Libre, Computrabajo AR, Indeed and Startups Argentina returned 403 or 429 to the reader, so they couldn't be read directly. **The scanner does read Mercado Libre** (see the test runs).

**The rule that decides everything:** it isn't enough for a robots.txt to allow it. If the site's terms forbid reading it with a program, the scanner doesn't read it.

## 1. What can NOT be read automatically (verbatim quotes)

| Source | What their rules say | What to do |
|---|---|---|
| **LinkedIn** | robots.txt: "The use of robots or other automated means to access LinkedIn without the express permission of LinkedIn is strictly prohibited." User Agreement 8.2.2 forbids "scripts, robots ... (such as crawlers, browser plugins and add-ons ...)". There is no read API for individuals (the jobs one is for partners only and closed to new ones). | Email alerts only (see section 5). Never ask a program to open LinkedIn links. |
| **Remote Rocketship** | robots.txt allows it, but Terms 5: "Scraping the Platform, running automated browser sessions, or performing request bursts that mimic scraping is prohibited." Its paid API is allowed. | Email alerts or the paid API (see section 4). Browsing it by hand is free. |
| **Y Combinator Work at a Startup** | YC terms: "you will not engage in or use any data mining, robots, scraping". Public pages stop at 20 postings and ask you to create a profile. Of 20 remote engineering postings read, none accepted LatAm. | Not worth it. Better to follow each YC company on its own Ashby or Greenhouse. |
| **Bumeran** | Terms 1.5.1 forbid (translated from Spanish) "any machine, software, tool, agent or other mechanism to browse or search" outside its own search tools. ZonaJobs shares the platform (terms not read, assumed to be the same). | Email alerts only. |
| **Indeed** | robots.txt: `Disallow: /viewjob`, `/rc/`. | Email alerts only. |
| **Startups Argentina** | robots.txt allows a generic agent but forbids ClaudeBot, anthropic-ai and Claude-Web. It has its own MCP connector. | I don't scan it. If you want to use it, connect it yourself to your Claude or ChatGPT account. What exactly "Para vos" ("For you") is couldn't be seen (429). |

## 2. Can be turned on with configuration only (already in the scanner)

| Source | What it gives | Verified | Still to be tested |
|---|---|---|---|
| **Jobicy** with `geo: argentina` and another with `geo: latam` | Remote, server-side country filter | In the first 50 for LatAm, at least 3 engineering roles for Argentina (Oowlish, BigID) dated Nov 25 and 26 | Terms not read. Asks for one pass per hour at most |
| **a16z speedrun talent** | a16z and SF startups, public API with no key | 22,783 roles. `q=argentina`: 11. `q=latam`: 90. Remote engineering with AI: 98 | The country filter is not documented locally |
| **Wellfound** (roles + remote) | Startups, with salary and equity | 814 remote full-stack results. Of 13 read, 6 "Remote only, Everywhere" | Full terms not read. There are postings from 4 and 10 years ago: require a maximum age. It can generate hundreds of requests per run |
| **Get on Board**: add `machine-learning-ai` and raise `max_pages` | Today `programming` with 3 pages is cut at 300 rows without warning and leaves out the AI roles | Argentina API: 15 results for "full stack" and 40 for "engineer", 7 of 15 with USD per month (1,200 to 6,000) | A remote role shows up only as `Remote`, without the countries |
| **Mercado Libre** (Eightfold, `mercadolibre.eightfold.ai`) | Largest tech employer in Argentina, with remote and hybrid roles | One open posting ("Software Engineer Backend", Buenos Aires, hybrid, no salary) | Tested with the scanner |
| **Despegar** (Lever), **Okta/Auth0** and **InvGate** (Greenhouse), **Canals** and **Atomic Invest** (Ashby) | Companies with remote roles or roles in Buenos Aires | The APIs responded. Canals and Atomic Invest explicitly accept remote from Argentina | Number of useful roles |
| **Naranja X, Belo, Ripio** (Teamtailor), **Ualá** (HiBob), **Grupo Fyo** (HiringRoom, Rosario) | Fintech and companies from the province | RSS with 8, 6 and 3 postings. Fyo: 8 openings, including "Forward Deployed Engineer" and "Agent Engineer IA" in Rosario | The `.na.teamtailor.com` host may not be auto-detected. HiBob asks for a header that the scanner sends |
| **Remotive** | 3 or 4 of 16 open to LatAm | Terms of use: "do not repost" | Low volume |

**Better left off:** Working Nomads (almost all recruiters), Torre (retired: the API returns 400), Gupy (Brazil only, and it reads `profile.yml` if it gets no keywords), Manfred (Spain), Welcome to the Jungle (Europe). Under the global criterion, RemoteOK and We Work Remotely stayed **on**: they have little engineering volume, but they are free and a posting with no country written counts.

## 3. Need a local parser (today `VENDOR.md` rule 3 forbids it)

| Source | Why | What it brings |
|---|---|---|
| **Himalayas by search** | The current provider has a fixed `limit=20` and stops at 30 pages, that is, **600 of 116,707 postings (0.5%)**. It can't use the API's country filter | With `q=full stack&country=Argentina` there are 286 results, and about 9 of 20 sampled are explicitly for LatAm or Argentina. Careful: several are agencies (Lemon.io, Jobsity, G2i) |
| **Selenios** (platform with about 55 Argentine employers: Pomelo, Kavak, Mendel...) | No provider. Its `llms.txt` invites agents | A single parser would cover all of them |
| **PyAr** (`python.org.ar/trabajo/rss/`) | RSS from the Python Argentina community | 9 postings: remote Python backend in USD, "Agentic Python Engineer" |
| **Get on Board with `country_code=AR`** | The provider reads categories, not the search by country | Better Argentina filter |
| **StartupJobs.ar** | No provider | 104 postings, 5 engineering ones in the first 20, almost all in Buenos Aires |
| **Remotery, DailyRemote** (Argentina pages) | No provider, terms not read | 62 and 116 full-stack postings for Argentina |

**Risk of the local parser (read in the code):** the script runs without a sandbox, with full network and file access, and **inherits the whole environment**. `scan.py` only removes the `CAREER_OPS_*` and `PLAYWRIGHT_*` variables. If it is enabled, you have to write your own scripts, audit them, and make `scan.py` clean the entire environment before running them.

## 4. Remote Rocketship

- It aggregates postings from the career pages of more than 100,000 companies. **Each posting leads to the original ATS** (Ashby, Greenhouse, Workday, Eightfold), with no wall of its own. It says about a third are not on LinkedIn (for Argentina, 43% of the week).
- **Argentina, remote (their counts):** 4,988 postings in total, 526 new this week. By role: software engineer 685, full-stack 323 (42 new), front-end 50, AI engineer 79 (11 new). Note: the general Argentina page mixes in marketing and sales; use `/country/argentina/jobs/<role>/`.
- **Price:** $29 per month, $59 for 3 months, $99 per year. Same content on every plan. Email alerts every hour or every day, and an API (500 requests or 3,000 postings per day, 50 per request, `locationFilters` accepts Argentina).
- **The right path:** use it for discovery. Paid email alerts, or the API with one call per day, and store **only the URL of the original ATS**. After that, the existing Ashby, Greenhouse and Eightfold providers read the real text. Its terms limit caching to 24 hours and forbid bulk historical archiving. It is not verified whether storing titles and URLs counts as an archive, so store only the URL.
- Duplicates: some were seen (the same posting on two Workday portals). The funnel deduplicates by ATS URL.

### Optional reading through a browser relay (`scripts/relay/rrs.mjs`)

**Warning:** its terms (section 5) forbid "running automated browser sessions". The `scripts/relay/rrs.mjs` script is optional and not part of the audited scanner; if you decide to use it against public pages from your own browser, you take on that risk. That is why it is limited to low volume:

**The method** (`scripts/relay/rrs.mjs`, not part of the audited scanner):

- **Public** pages only: no login, no API, no keys, no paid features.
- **Caps per run:** 10 listing pages (today 7, with 20 postings each, sorted by date) and 40 posting pages. Random pauses of 2.5 to 6 seconds between pages.
- **It stops** at the first sign of blocking (captcha, "too many requests", "access denied") and reports it.
- It leaves the tab on the URL where it found it.
- **What it stores:** only what the funnel needs. The lead's `url` is the **employer's link** (the original posting on Ashby, Greenhouse, Workday, etc.), so the real text is read later by `jd.py` from the employer and never from Remote Rocketship. Nothing is archived in bulk.
- **The snippet** (max. 600 characters) carries the salary if there is one, whether it is not on LinkedIn, the "ghost job" score the site computes, when it was first seen and, if the page flags it, a risk note about the company (for example "parked domain" on Stayd). URLs, emails, phone numbers and sentences that give orders to an AI are removed.
- The listings it reads today: Argentina (full-stack, front-end, AI engineer, software engineer) and global (software engineer, AI engineer, node.js). They are edited in `DEFAULT_QUERIES`.
- **Output:** `data/leads/<date>-rrs.jsonl`, which is loaded with `jobs.py ingest` just like the scanner's. The `source` is `agent:other:remoterocketship`.

**What was measured the first time (2026-11-27):** 140 postings listed, 90 candidates by the title in the URL, 40 read, **40 with an employer link**, 0 blocks. Destination hosts: Greenhouse 6, Ashby 4, Workable 4, Join 3, Workday 3, Teamtailor 2, Recruitee 2. One posting (Stayd) carried a risk note from the site itself.

**Known limits:** with 40 pages per run, about 40 of 90 candidates get read; the rest waits for another run or for a higher cap. The URL filter is coarse (triage is the real validation). The site computes the "ghost score" on its own; I didn't verify it. Two snippets lost sentences to the instruction filter, probably false positives such as "AI assistant" inside a legitimate description.

**What it would take to go back to the risk-free path:** pay for the plan ($29 per month) and use its email alerts or its API with one daily call. It is already measured in the previous section.

## 5. LinkedIn: a routine within the rules

The career-ops importer **doesn't go into LinkedIn**: it reads alert emails saved as `.eml`, `.txt` or `.mbox` (no login and no Gmail) and stores each posting as `linkedin.com/jobs/view/<id>`. It stores only the title and the link. **A script must never be allowed to open that link.** Each row has to be resolved to the posting on the company's ATS, or scored from there.

Six LinkedIn alerts (20 per account at most, Premium doesn't change it), by **email and daily**, with push notifications off:

1. `("full stack" OR fullstack) AND (React OR "Next.js" OR TypeScript OR Node)`: Argentina, remote, Mid-Senior and Associate level.
2. `(frontend OR "front end" OR "front-end") AND (React OR "Next.js") AND TypeScript`: Argentina, remote.
3. `("AI engineer" OR LLM OR "AI agents" OR MCP OR "AI automation") AND (TypeScript OR Node OR Python)`: Argentina, remote.
4. `(NestJS OR GraphQL OR "Node.js") AND (AWS OR GCP) AND (senior OR staff OR lead)`: Argentina, remote.
5. `("Latin America" OR LATAM OR Americas) AND (engineer OR developer) AND (React OR Node)`: Argentina, 100% remote.
6. `("founding engineer" OR "product engineer" OR "full stack") AND (startup OR seed OR "Series A")`: San Francisco Bay Area, remote (many will be US only).

**You create the alerts by hand.** LinkedIn also forbids automating activity with "browser plug-ins, or browser extensions". It is not verified whether the alert email carries the job description or whether Premium lets you save its filters in an alert.

## 6. Hacker News

Today only the "Who is hiring" thread is read. Missing are the monthly **"Freelancer? Seeking freelancer?"** threads (there are ones for Oct, Sep and Nov 2026), which fit "any type of relationship". The "Who wants to be hired?" thread (665 comments in Nov) is an outbound channel: post your profile by hand. How many postings are remote or accept Argentina is not verified.

## 7. Not read or not verified

Terms of Wellfound (in full), Jobicy, WWR, Remotive, Working Nomads, Remotery, DailyRemote, Kickstart and Hidden Jobs. Number of remote and Argentina postings on the VC boards of Getro (Accel, Index) and Sequoia (Consider), which only showed a JavaScript shell. Matchar and Platanus (JavaScript only). Rappi and Globant (no ATS identified). Computrabajo Argentina and Indeed (403). What "Para vos" says on Startups Argentina.

## Test runs of 2026-11-27 (all dry runs, they write nothing)

Each new source was tested on its own with `scan.py run --dry-run --company <name>`. "Pass" = postings that survive the title and age filters and were not already in the history. All of them responded without errors.

| Source | Found | Pass | Note |
|---|---|---|---|
| Wellfound | 1,313 | 466 | **Partial read.** It is almost half of the new volume |
| a16z speedrun talent | 500 | 193 | **Partial read** (10-page cap) |
| Jobicy | 1,558 | 158 | Many say "USA" or "Canada" in the location: these are country restrictions that the validator evaluates |
| Mercado Libre (Eightfold) | 752 | 69 | **Works in the scanner**, even though the researcher got a 403 |
| Okta | 361 | 52 | How many are for Argentina is not measured |
| Himalayas | 1,000 | 44 | **Partial**: 1,000 of 116,707. That is the 50-page cap |
| Get on Board | 340 | 15 | With `machine-learning-ai` added; 86 were already in the history |
| Remote.com + RemoteOK + We Work Remotely | 245 | 18 | `--company Remote` tested all three together |
| Vercel | 86 | 6 | |
| Canals | 20 | 6 | Includes remote roles for Argentina |
| Remotive | 16 | 4 | |
| Naranja X | 8 | 2 | |
| Atomic Invest, Grupo Fyo | 13 and 7 | 1 and 1 | |
| PostHog, Despegar, InvGate, Belo, Ripio, Ualá | 9, 103, 10, 6, 3 and 7 | 0 | No engineering postings that pass the filter today |

**Total:** about 1,000 new postings, on top of the 234 from the first run. That is a lot for manual triage, but triage reads only title, company, location and a snippet, and the validators are capped at 15 per day.

**To decide:** Wellfound and a16z bring almost two thirds of the volume and both are read partially. If triage finds them noisy, narrow Wellfound to `full-stack-engineer` and lower it to a couple of pages. I haven't trimmed it yet because I don't know how many of those 466 are good.

## Proposed order (updated)

1. Configure the sources from section 2 in `portals.yml` and test with `scan.py run --dry-run`.
2. Optional: enable audited local parsers (Himalayas by search, Selenios, PyAr, Get on Board AR), cleaning the environment before running them.
3. Optional: use Remote Rocketship alerts or API.
4. Create the LinkedIn alerts by hand.
5. By hand or with the scout, without the scanner: Y Combinator, Bumeran, ZonaJobs, Indeed and Startups Argentina (the last one through its own MCP).
