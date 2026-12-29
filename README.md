# 🎯 Job Hunting Pipeline

A job search funnel built to spend very few tokens: a zero-token scanner discovers openings on public job boards and ATSs, cheap agents filter them (triage), a deterministic ranking sorts them, stronger agents validate them against your `profile.md` and prepare drafts (CV, cover letter, LinkedIn, follow-ups), and optionally a read-only local dashboard plus a model-free assisted sender (`send.py`) help you run everything from a Google Sheet or a local CSV.

**Non-negotiable rule:** no model-driven agent ever sends or applies to anything. Every draft stays in `STATUS: DRAFT, NOT APPROVED` until you review and approve it. `jobs.py` refuses to move a row to `approved`, `applied`, `replied`, `interview`, `offer`, `rejected` or `no-reply` unless it runs with `JOBS_USER_CONFIRMED=1` from your own terminal. The only program that can submit forms is `scripts/send.py` (no model), only for `mid`/`low` rows with a triage PASS, and only when you turn on `enabled = yes` in the Sheet's `control` tab.

## Quick start

### 1. Requirements
- Python 3.11+
- Node.js 20+ (for the `vendor/career-ops` scanner and the Next.js dashboard)
- Optional: Playwright (`pip install playwright && playwright install chromium`), only if you are going to use `scripts/send.py`

### 2. Clone the scanner (pinned and unmodified)
`vendor/` is in `.gitignore`. Follow these exact commands (see [`VENDOR.md`](VENDOR.md) for the security details):

```bash
git clone https://github.com/career-ops-hq/career-ops.git vendor/career-ops
git -C vendor/career-ops checkout 5464a8bb75781d06f208a1e6296b62e792f787e4
cd vendor/career-ops
npm install --ignore-scripts --omit=dev --no-package-lock --no-audit --no-fund
cd ../..
```

Check the status:
```bash
python scripts/scan.py status
```

### 3. Set up your profile and criteria (kept out of git)
```bash
cp profile.example.md profile.md   # edit with your real data (gitignored)
cp voice.example.md voice.md       # optional: tone rules for drafts (gitignored)
```
- Edit [`criteria.md`](criteria.md) with your criteria (roles, salary floor, work mode, regions).
- Edit [`portals.yml`](portals.yml) with your title filters (`title_filter`) and the companies/boards you want to scan.
- If you are going to use `send.py`, put your PDFs in `cv/cv-en.pdf` and `cv/cv-es.pdf` (gitignored, see [`cv/README.md`](cv/README.md)) and edit the templates in `agents/templates/apply-en.md`, `apply-es.md` and `apply-themes.md`.

### 4. First run (scanner + ranking, 0 tokens)
```bash
# Dry-run a single company without writing anything
python scripts/scan.py run --dry-run --company Vercel

# Run the full scanner (writes data/leads/<date>-scan.jsonl)
python scripts/scan.py run

# Load openings without duplicates (into jobs/jobs.csv by default, or the Google Sheet if configured)
python scripts/jobs.py ingest data/leads/<date>-scan.jsonl

# Build a batch of up to 40 openings for triage
python scripts/batch.py triage-batch --limit 40
```

## Full flow

| Stage | Who | What it does | Cost |
|---|---|---|---|
| 0. Discover | `scripts/scan.py` (uses `vendor/career-ops/scan.mjs`) | Reads public APIs (Greenhouse, Ashby, Lever, Teamtailor, Eightfold, Get on Board, HN, Himalayas, Jobicy, a16z speedrun, Wellfound...), filters by title and age, deduplicates | 0 tokens |
| 1. Gaps | `scout` agent (`agents/scout.md`) | Optional: covers sources outside the scanner. Cap: 12 searches and 10 reads | low |
| 2. Load | `scripts/jobs.py ingest` | Inserts `found` rows without duplicates | 0 |
| 3. Triage | `triage` agent (`agents/triage.md`) | Evaluates title, company, location and snippet against `criteria.md`. Never opens URLs | low |
| 3b. Sort | `scripts/rank.py compute` | Computes `rank` (0 to 100) and `tier` (`top`, `high`, `mid`, `low`, `ignore`): fit 55%, chance 30%, conditions 15%. See [`RANKING.md`](RANKING.md) | 0 |
| 4. Validate | `validator` agent (`agents/validator.md`) | PASS only. Downloads the JD with `scripts/jd.py`, builds an A–G report and a 1–5 score in `drafts/<id>/report.md` | medium |
| 5. Review | `antagonist`, `factcheck`, `judge` | Only scores ≥ 4.0. They look for false "fits" and facts not backed by `profile.md` | medium |
| 6. Draft | `cv`, `cover`, `linkedin` | Only the ones the judge leaves as `KEEP`. They must pass `scripts/factcheck.py` | medium |
| 7. Decide | you | You review, approve and send by hand (or `send.py --assist` for `mid`/`low`) | 0 |
| 8. Follow up | `scripts/jobs.py followups` + `followup` | Follow-up drafts (7 and 14 days), never marks anything as sent | low |

The full detail of commands and agent waves is in [`agents/README.md`](agents/README.md).

## Local table vs. shared Google Sheet

By default, `scripts/jobs.py` stores everything locally in `jobs/jobs.csv` (ignored by git; see the columns in [`jobs/jobs.example.csv`](jobs/jobs.example.csv)).

If you want to use Google Sheets as a shared backend (also required for the sender and the dashboard):
1. Create a new Google Sheet, open **Extensions → Apps Script** and paste [`apps-script/Code.gs`](apps-script/Code.gs).
2. Run `setup()` once (it creates the `jobs` tab and logs the tokens a single time). Optional: paste `Format.gs` and `FormatStyle.gs` and run `restyle()` to apply formatting and create the `Panel` tab.
3. Deploy it as a **Web app** (*Execute as: Me*, *Who has access: Anyone*) and copy the `/exec` URL.
4. Save `~/.job-hunting/jobs.json` (outside the repo):
   ```json
   {
     "url": "https://script.google.com/macros/s/.../exec",
     "token": "<TOKEN_PC>",
     "sheetUrl": "https://docs.google.com/spreadsheets/d/.../edit"
   }
   ```
5. If you want to use `scripts/send.py`, run `setupSender()` in Apps Script and save `~/.job-hunting/sender.json` with `url` and `TOKEN_SENDER`. Sending starts turned off (`enabled = no` in the `control` tab).

## Assisted sending (`scripts/send.py`, optional)

`send.py` uses no models: it fills in Greenhouse and Ashby forms using only the data in your `profile.md`, the answers saved in `answers` and your templates in `agents/templates/apply-*.md`.
- `python scripts/send.py status`: shows whether sending is on, the time window, cases in `queue`, the breaker and paused hosts.
- `python scripts/send.py tick --dry-run` / `one <id> --dry-run`: opens the posting and shows the plan without claiming or sending.
- `python scripts/send.py one <id> --assist`: opens Chromium with the form filled in and an isolated top bar; you review it, press Submit yourself and confirm in the bar whether it went out.

## Local operations dashboard (`dashboard/`)

A read-only Next.js app at `http://127.0.0.1:4310` to see the sending status, cases in `queue`, wave progress (`scripts/events.py`), the funnel and the best openings:

```bash
cd dashboard
npm install
npm run build
npm start
```

More details in [`dashboard/README.md`](dashboard/README.md).

## Repository structure

| Path | What it contains |
|---|---|
| [`criteria.md`](criteria.md) | Your search criteria (`unset` = no constraint) |
| [`portals.yml`](portals.yml) | Public sources and title filters for the scanner |
| [`RANKING.md`](RANKING.md) | The `rank` formula and tier definitions |
| [`SOURCES.md`](SOURCES.md) | Research and terms-of-use rules for each source |
| [`VENDOR.md`](VENDOR.md) | Pin and security rules for `vendor/career-ops` |
| [`profile.example.md`](profile.example.md) | Profile template (copy to `profile.md`) |
| [`voice.example.md`](voice.example.md) | Writing tone template (copy to `voice.md`) |
| `agents/` | Prompts for each agent, `_rules.md`, `APPROVAL.md` and templates |
| `scripts/` | `scan.py`, `jobs.py`, `batch.py`, `rank.py`, `jd.py`, `factcheck.py`, `clip.py`, `events.py`, `send*.py` and `tests/` |
| `apps-script/` | `Code.gs`, `Format.gs`, `FormatStyle.gs` for Google Sheets |
| `dashboard/` | Read-only local Next.js dashboard |

## Tests

```bash
# Python suite (no network)
python -m unittest discover -s scripts/tests -p "test_*.py"

# Dashboard suite
cd dashboard && npm test && npm run typecheck
```
