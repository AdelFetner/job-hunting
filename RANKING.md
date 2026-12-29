# Ranking and tiers

How the openings in the Sheet are sorted, from the most worthwhile to the least. It is computed by `scripts/rank.py` (no network, no tokens), which writes two columns: `tier` and `rank`.

**What it is and what it isn't.** It is a transparent heuristic to put first what deserves your time. **It is not a measured probability of getting hired.** No application has an answer yet, so the weights and cutoffs are provisional (see "Calibrating" below).

## The three criteria you asked for

Each row gets three scores from 0 to 1. If something can't be judged from what is in the row, that dimension **is dropped** and the weights are rescaled, same as in triage. It is never filled in with an average value.

| Dimension | Weight | Where it comes from |
|---|---|---|
| **Fit** (match with your profile) | 0.55 | The validator's score if the posting has already been read. Otherwise the triage score (which only saw title, location and sometimes a snippet) |
| **Chance** (that a human reads it and it moves to a second stage) | 0.30 | Average of four signals: freshness, openness to Argentina or LatAm, title level and, only with a validator, legitimacy |
| **Conditions** (better than the rest) | 0.15 | A stated monthly salary against the 1000 USD floor. Almost always unknown until a validator runs |

`rank = 100 x (0.55 fit + 0.30 chance + 0.15 conditions) / (sum of the weights of what could be judged)`

The **chance** signals:

| Signal | Values |
|---|---|
| Freshness (`posted`) | up to 3 days 1.0 · 7 days 0.85 · 14 days 0.65 · 30 days 0.4 · older 0.2. Fresh postings have an edge: the first applications get read |
| Openness | Argentina or LatAm named 1.0 (fewer competitors and explicitly for you) · worldwide 0.7 · remote with no country 0.55 · on-site elsewhere 0.2 · written restriction ("US only", "you must reside in...") 0.1. **A list of countries without Argentina does not count as a restriction** (your decision of 2026-11-27) |
| Title level | senior, semi senior, ssr, lead, staff, mid 1.0 · no level 0.7 · principal, director, head 0.5 (above) · junior, intern 0.2 |
| Legitimacy (validator only) | High Confidence 1.0 · Proceed with Caution 0.6 · Suspicious 0.1 |

**Conditions:** figures in USD per month (or converted from year, hour or week). 3000 or more 1.0 · 2000 to 2999 0.8 · 1000 to 1999 0.55 · under 1000 0.1. A missing salary **never** penalizes (rule from `criteria.md`).

## The tier names

| Tier | What to do | Conditions to get in |
|---|---|---|
| **top** | Apply by hand, first. These are the best ones | Only with a **validator** that read the posting. `rank` 92 or more, fit 4.3 or more, confidence not Low, legitimacy not Suspicious |
| **high** | Review them soon, in `rank` order | `rank` 88 or more. A posting no validator has read can reach `high`, never `top` |
| **mid** | Apply if there is time left, or with help | `rank` 74 or more |
| **low** | Applied to automatically (automatic sending, see the auto-apply design) or last in line | Everything else with a fit score |
| **ignore** | Never applied to | `status` `skipped` or `closed`, validator decision `Skip`, or `work_auth` `No sponsorship`. **They have no `rank`**: the Panel counts them separately. A row already sent or answered keeps the tier it had |

Rows without triage (`found`) have no tier or rank: nobody has looked at them yet.

**Why `top` requires a validator:** triage reads only the title and gives 5.0 very easily. In the first run, 8 of 70 PASS got 5.0 without anyone reading the body of the posting. A `top` has to have been read in full.

**How the cutoffs were chosen (2026-11-27).** With the first cutoffs (72 and 58), 77% of the PASS rows landed in `high`, and a tier with almost everything in it is useless for prioritizing. With 88 and 74, 70 PASS rows split into 20 `high`, 29 `mid` and 21 `low`. That split was eyeballed on those 70, it is not a measurement.

## How to use it

```
python scripts/rank.py compute            # writes rank and tier to the table (the Sheet or the CSV)
python scripts/rank.py compute --dry-run  # only counts, doesn't write
python scripts/rank.py compute --explain <id>   # the components of one row
python scripts/rank.py top --limit 20     # the best ones, on screen
python scripts/jobs.py list --sort rank --tier top,high --limit 20
```

`rank.py compute` has to be run again after every triage and every validation: a row's `rank` changes when a validator reads it. In the Sheet, the **Panel** tab shows the best 25 (top and high tiers), always sorted, without touching anything, and the `jobs` tab ends up sorted by `rank` when `restyle()` or `sortByRank()` is run from the editor.

## Known limits

- **There is no calibration.** To know whether `rank` predicts anything, it has to be compared against real outcomes (`replied`, `interview`, `rejected`). With 0 replies that isn't possible. Once there are a few dozen, compare them and adjust the constants in `rank.py`.
- **"Chance" is made of indirect signals.** Freshness and openness are read from the row. I don't know how many applicants each posting has, or whether the posting is a ghost job. The "ghost job" score computed by Remote Rocketship is not stored in the table, and I haven't verified that it is correct.
- **Level comes from words in the title.** A title with no level is worth 0.7 without knowing what they ask for. It doesn't use years of experience (they aren't in your profile and they are not made up).
- **Agencies and marketplaces** (Lemon.io, Jobsity, Wizdaa, Proxify) are intermediaries, not the employer. Today they neither add nor subtract. It is a candidate for a future signal.
- **Conditions barely weigh in yet**, because the salary is only known once the validator runs, and many postings don't publish it.

## First measurement (2026-11-27)

Before there are real replies, the only thing that can be compared is triage against the validator. Of the first 15 validated postings (sorted by `rank`), the validator scored between 2.8 and 4.4. Four went above 4.0 with the validator and the judge lowered them all below 4.0 (3.7 to 3.9). Two findings:

- An empty `top` is the correct result under these rules, not a bug: it requires a validator, a judge and a high fit score, and today no case has all three.
- Triage gives 5.0 easily (8 of the first 70 PASS without reading the body). Since fit weighs 55%, rows with a doubtful location stay in `high`. If validation confirms that those rows almost always drop, the way out is to lower their `chance` (today 0.35 for a location that doesn't name Argentina or LATAM), not the weight of fit.

## Calibrating

1. Once there are at least 20 rows with an outcome (`replied`, `interview`, `offer`, `rejected`), export the table and check whether the rows with a higher `rank` got more replies.
2. If not, check freshness and openness first, since they are the easiest signals to get wrong.
3. Move the tier cutoffs so that `top` and `high` have a size you can handle (today, about 15 validations per day).
