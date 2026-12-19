#!/usr/bin/env python3
"""Rank and tier every lead in the table. Stdlib only. No network, no agent, no tokens.

    rank.py compute [--today YYYY-MM-DD] [--dry-run] [--explain ID]    write `rank` (0-100) and `tier` to the table
    rank.py top [--limit 20] [--tier top,high]                         print the best rows, best first

WHAT IT IS: a transparent heuristic that puts the rows worth your time first. It is NOT a measured probability of
being hired. Nothing here has been calibrated against real outcomes yet (no application has been answered), so the weights
and the tier cut-offs are provisional. After enough `replied` / `interview` / `rejected` rows exist, compare them against
`rank` and adjust the constants below.

THE THREE DIMENSIONS, scored 0 to 1:
  fit         match with your profile. The validator's `score` when a row has one, else the triage score kept in `notes`.
  chance      how likely a human reads the application and moves it to a second stage, from signals in the row:
              freshness of the posting, how explicitly it is open to Argentina or LATAM, whether the level fits
              semi senior / senior, and (validator only) the posting's legitimacy.
  conditions  how good the terms are: a stated monthly figure against the 1000 USD floor. Mostly unknown before the
              validators run, and a dimension nobody could judge is DROPPED, never defaulted (same rule as the triage).

rank = 100 x (0.55 fit + 0.30 chance + 0.15 conditions) / (sum of the weights of the dimensions that could be judged).

TIERS (names chosen by Claude, see RANKING.md): top, high, mid, low, ignore.
  top   the ones to do by hand first. Needs a VALIDATOR score (a triage score read only a title and is optimistic),
        confidence not Low, legitimacy not Suspicious, fit >= 4.3 and rank >= 92.
  high  rank >= 88. A row that no validator has read can reach high at most, never top.
  mid   rank >= 74.
  low   everything else that has a fit score. Rows with no fit yet (status `found`) stay blank: they are not triaged.
  ignore  never applied to: status skipped or closed, validator decision Skip, or work_auth "No sponsorship". These rows
        have NO rank (the Panel counts them apart). A row already sent or answered keeps the tier it had.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs as J  # noqa: E402

W_FIT, W_CHANCE, W_COND = 0.55, 0.30, 0.15
TOP_RANK, HIGH_RANK, MID_RANK = 92, 88, 74
APPLIED_STATUSES = {"sending", "applied", "replied", "interview", "offer", "rejected", "no-reply"}
TOP_FIT = 4.3
COMP_FLOOR_MONTHLY = 1000

_TRIAGE_NOTE = re.compile(r"^triage (PASS|MARGINAL|FAIL) (\d(?:\.\d)?|n/a):")
_ARGENTINA = re.compile(r"argentin|buenos aires|\bcaba\b|c[oó]rdoba|rosario|mendoza|latam|latin america|south america|americas", re.I)
_WORLDWIDE = re.compile(r"worldwide|anywhere in the world|anywhere|global|work from anywhere", re.I)
_RESTRICTED = re.compile(
    r"\b(us|u\.s\.|usa|uk|eu|canada|europe)[ -]only\b|(must|need to|required to) (live|reside|be (based|located))|"
    r"citizen(ship)?\b.*\brequired|work authori[sz]ation required|(us|uk|eu) (citizen|work authori)", re.I)
_REMOTE = re.compile(r"remote|remoto|teletrabajo|work from home", re.I)
_ONSITE = re.compile(r"on-?site|presencial|in[- ]office", re.I)
_JUNIOR = re.compile(r"\b(junior|jr\.?|intern(ship)?|trainee|entry[- ]level|graduate|apprentice)\b", re.I)
_OVERLEVEL = re.compile(r"\b(principal|director|head of|vp|vice president|chief|cto|distinguished)\b", re.I)
_TARGETLEVEL = re.compile(r"\b(senior|sr\.?|ssr|semi[- ]?senior|mid[- ]?level|mid|lead|staff|ii|iii)\b", re.I)


def triage_fit(notes: str) -> float | None:
    m = _TRIAGE_NOTE.match(notes or "")
    if not m or m.group(2) == "n/a":
        return None
    return float(m.group(2))


def fit_of(row: dict[str, str]) -> tuple[float | None, str]:
    """(fit on the 1..5 scale, where it came from). The validator wins over the triage."""
    score = J.numeric_score(row)
    if score is not None:
        return score, "validator"
    t = triage_fit(row.get("notes", ""))
    return (t, "triage") if t is not None else (None, "none")


def freshness(row: dict[str, str], today: date) -> float | None:
    posted = J.parse_date(row.get("posted", ""))
    if posted is None:
        return None
    days = (today - posted).days
    if days < 0:
        days = 0
    for limit, value in ((3, 1.0), (7, 0.85), (14, 0.65), (30, 0.4)):
        if days <= limit:
            return value
    return 0.2


def openness(row: dict[str, str]) -> float | None:
    """How explicitly the posting is open to the candidate's region, and how small the pool of competing applicants is."""
    text = f"{row.get('location', '')} {row.get('title', '')}"
    if _RESTRICTED.search(text):
        return 0.1
    if _ARGENTINA.search(text):
        return 1.0
    if _WORLDWIDE.search(text):
        return 0.7
    if _REMOTE.search(text):
        return 0.55
    if _ONSITE.search(text) or row.get("modality") == "onsite":
        return 0.2
    return 0.35 if row.get("location") else None


def level_fit(row: dict[str, str]) -> float | None:
    title = row.get("title", "")
    if _JUNIOR.search(title):
        return 0.2
    if _TARGETLEVEL.search(title):
        return 1.0
    if _OVERLEVEL.search(title):
        return 0.5
    return 0.7


def legitimacy(row: dict[str, str]) -> float | None:
    return {"High Confidence": 1.0, "Proceed with Caution": 0.6, "Suspicious": 0.1}.get(row.get("legitimacy", ""))


def monthly_usd(comp: str) -> float | None:
    """A stated figure in USD per month, or None. Handles '2000-2500/month', '$61k-$104k/year', '30 USD/hour'. A range uses its top."""
    text = (comp or "").lower().replace(",", "")
    if not text or text == "not stated":
        return None
    if not re.search(r"usd|us\$|\$", text):
        return None
    nums = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(k|m)?", text):
        n = float(m.group(1)) * (1000 if m.group(2) == "k" else 1_000_000 if m.group(2) == "m" else 1)
        nums.append(n)
    if not nums:
        return None
    top = max(nums)
    if re.search(r"hour|/h\b|hr", text):
        return top * 160
    if re.search(r"year|annual|/yr|p\.a\.|per annum", text) or top >= 20000:
        return top / 12
    if re.search(r"week", text):
        return top * 4.33
    return top


def conditions(row: dict[str, str]) -> float | None:
    monthly = monthly_usd(row.get("comp", ""))
    if monthly is None:
        return None
    if monthly >= 3000:
        return 1.0
    if monthly >= 2000:
        return 0.8
    if monthly >= COMP_FLOOR_MONTHLY:
        return 0.55
    return 0.1


def mean(values: list[float | None]) -> float | None:
    kept = [v for v in values if v is not None]
    return sum(kept) / len(kept) if kept else None


def ignore_reason(row: dict[str, str]) -> str | None:
    """Why a row is never applied to, or None. A row that is already being sent or was answered is never ignored."""
    if row.get("status") in APPLIED_STATUSES:
        return None
    if row.get("status") in ("skipped", "closed"):
        return f"status {row['status']}"
    if row.get("decision") == "Skip":
        return "validator decision Skip"
    if row.get("work_auth") == "No sponsorship":
        return "work auth: no sponsorship"
    return None


def score_row(row: dict[str, str], today: date) -> dict[str, object] | None:
    """The rank, the tier and the parts that made them. None when the row has no fit score (not triaged yet).
    An ignored row has tier `ignore` and rank None, with or without a fit score."""
    if ignore_reason(row):
        return {"rank": None, "tier": "ignore", "fit": None, "fit_source": "none", "chance": None, "conditions": None}
    fit, fit_source = fit_of(row)
    if fit is None:
        return None
    chance = mean([freshness(row, today), openness(row), level_fit(row), legitimacy(row)])
    cond = conditions(row)
    parts = [(W_FIT, min(fit, 5.0) / 5.0), (W_CHANCE, chance), (W_COND, cond)]
    kept = [(w, v) for w, v in parts if v is not None]
    total_w = sum(w for w, _ in kept)
    rank = round(100 * sum(w * v for w, v in kept) / total_w)
    return {"rank": rank, "tier": tier_of(row, fit, fit_source, rank), "fit": fit, "fit_source": fit_source,
            "chance": chance, "conditions": cond}


def tier_of(row: dict[str, str], fit: float, fit_source: str, rank: int) -> str:
    validated = fit_source == "validator"
    if (validated and rank >= TOP_RANK and fit >= TOP_FIT and row.get("confidence") != "Low"
            and row.get("legitimacy") != "Suspicious"):
        return "top"
    if rank >= HIGH_RANK:
        return "high"
    if rank >= MID_RANK:
        return "mid"
    return "low"


def ordered(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Best first: rank, then validator score, then the freshest posting."""
    def key(r: dict[str, str]):
        rank = int(r["rank"]) if str(r.get("rank", "")).isdigit() else -1
        return (-rank, -(J.numeric_score(r) or 0), r.get("posted", "") == "", r.get("posted", ""))
    return sorted(rows, key=key)


def cmd_compute(args: argparse.Namespace) -> int:
    on = J.parse_date(args.today) if args.today else date.today()
    if on is None:
        raise J.JobsError("--today must be a date like 2026-11-27")
    backend = J.pick_backend()
    rows = backend.list()
    if args.explain:
        row = next((r for r in rows if r["id"] == args.explain), None)
        if row is None:
            raise J.JobsError(f"no row with id {args.explain}")
        print(row["company"], "|", row["title"], "|", row["location"])
        print(score_row(row, on) or "no fit score yet (status found)")
        return 0
    changes: list[tuple[str, dict[str, str]]] = []
    tiers = {"top": 0, "high": 0, "mid": 0, "low": 0, "ignore": 0}
    unchanged = unscored = 0
    for row in rows:
        result = score_row(row, on)
        if result is None:
            unscored += 1
            continue
        new = {"rank": "" if result["rank"] is None else str(result["rank"]), "tier": str(result["tier"])}
        tiers[new["tier"]] += 1
        if row.get("rank") == new["rank"] and row.get("tier") == new["tier"]:
            unchanged += 1
            continue
        changes.append((row["id"], new))
    if not args.dry_run and changes:
        result = backend.update_many(changes)
        print(f"wrote {result['updated']} rows ({result['not_found']} not found, {result['invalid']} invalid) [{backend.label}]")
    print(f"rank: {len(rows)} rows | scored {len(rows) - unscored} (changed {len(changes)}, unchanged {unchanged}) | "
          f"not triaged yet {unscored} | tiers {tiers}{' (dry run, nothing written)' if args.dry_run else ''}")
    return 0


def cmd_top(args: argparse.Namespace) -> int:
    rows = [r for r in J.pick_backend().list() if str(r.get("rank", "")).isdigit()]
    if args.tier:
        wanted = set(args.tier.split(","))
        rows = [r for r in rows if r.get("tier") in wanted]
    for r in ordered(rows)[: args.limit]:
        print(f"{r['tier']:5} {r['rank']:>3}  fit {J.numeric_score(r) or triage_fit(r.get('notes', '')) or '-':>4}  "
              f"{r['status']:9} {r['company'][:24]:24} {r['title'][:50]:50} {r['location'][:30]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("compute")
    p.add_argument("--today")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--explain", metavar="ID")
    p.set_defaults(fn=cmd_compute)
    p = sub.add_parser("top")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--tier")
    p.set_defaults(fn=cmd_top)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except J.JobsError as exc:
        print(f"rank.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
