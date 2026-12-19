#!/usr/bin/env python3
"""Glue between the funnel agents and the jobs table. Stdlib only. Never marks anything approved or applied.

    batch.py triage-batch [--limit 40] [--out PATH]      found rows + their snippets -> a JSONL for the triage agent
    batch.py triage-apply FILE --batch BATCH.jsonl       apply the agent's `TRIAGE:` lines to the table
    batch.py validate-queue [--limit N] [--json]         triaged rows the triage rated PASS, ready for validators
    batch.py report-apply ID [--file PATH]               load a report's (or the judge's) Machine Summary into the table

Everything goes through scripts/jobs.py (same CSV or Sheet backend, same gate), so this file only ever sets the
statuses an agent may set: triaged, skipped, validated. Text that comes back from agents is untrusted: only the
ids present in the batch file and still `found` are touched, enums are checked, and cells are cut by jobs.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs as J  # noqa: E402  (same folder; the ids and enums are defined there once)

JOBS = Path(__file__).resolve().parent / "jobs.py"
LEADS_DIR = ROOT / "data" / "leads"
TRIAGE_DIR = ROOT / "data" / "triage"
DRAFTS = ROOT / "drafts"
CRITERIA = ROOT / "criteria.md"
DEFAULT_CAP = 15
LEGITIMACY = ["High Confidence", "Proceed with Caution", "Suspicious"]
WORK_AUTH = ["Sponsors", "Not needed", "Unstated", "No sponsorship"]

TRIAGE_RE = re.compile(r"^TRIAGE:\s*(PASS|MARGINAL|FAIL)\s*\|\s*([0-9a-f]{10})\s*\|\s*(\d(?:\.\d+)?|n/a)\s*\|\s*(.*?)\s*$")
YAML_RE = re.compile(r"```yaml\s*\n(.*?)\n```", re.S)
KV_RE = re.compile(r'^([a-z_]+):\s*(.*?)\s*$')


class BatchError(Exception):
    pass


def run_jobs(*args: str) -> str:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    res = subprocess.run([sys.executable, str(JOBS), *args], capture_output=True, text=True, encoding="utf-8", env=env)
    if res.returncode != 0:
        raise BatchError(f"jobs.py {' '.join(args[:2])} failed ({res.returncode}): {(res.stderr or res.stdout).strip()[:300]}")
    return res.stdout


def list_rows(status: str | None = None) -> list[dict[str, str]]:
    args = ["list", "--json"] + (["--status", status] if status else [])
    return json.loads(run_jobs(*args))


def apply_batch(items: list[dict[str, object]]) -> None:
    """One `jobs.py batch-update` call for many rows. It reads the table once and writes in batches, and it applies
    the same checks and the same approval gate as `update` and `set-status`."""
    import tempfile
    fd, name = tempfile.mkstemp(suffix=".jsonl", prefix="batch-", dir=str(ROOT / "data"))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            for item in items:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
        print(run_jobs("batch-update", name).strip())
    finally:
        try:
            os.remove(name)
        except OSError:
            pass


def snippets() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted(LEADS_DIR.glob("*.jsonl")) if LEADS_DIR.is_dir() else []:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                lead = json.loads(line)
            except ValueError:
                continue
            if isinstance(lead, dict) and isinstance(lead.get("url"), str) and lead.get("snippet"):
                found[J.lead_id(lead["url"])] = str(lead["snippet"])[:600]
    return found


def cap_from_criteria() -> int:
    try:
        text = CRITERIA.read_text(encoding="utf-8")
    except OSError:
        return DEFAULT_CAP
    m = re.search(r"^\s*-?\s*`?daily_validation_cap`?\s*[:=]\s*`?(\d+)", text, re.I | re.M)
    return int(m.group(1)) if m else DEFAULT_CAP


# ---------------------------------------------------------------------------------------------

def cmd_triage_batch(args: argparse.Namespace) -> int:
    rows = list_rows("found")[: max(args.limit, 0)]
    if not rows:
        print("triage-batch: no rows with status found")
        return 0
    snip = snippets()
    TRIAGE_DIR.mkdir(parents=True, exist_ok=True)
    if args.out:
        out = Path(args.out)
    else:
        n = 1
        while (TRIAGE_DIR / f"{date.today().isoformat()}-{n}.jsonl").exists():
            n += 1
        out = TRIAGE_DIR / f"{date.today().isoformat()}-{n}.jsonl"
    lines = []
    for r in rows:
        item = {"id": r["id"], "company": r["company"], "title": r["title"], "location": r["location"]}
        if snip.get(r["id"]):
            item["snippet"] = snip[r["id"]]
        lines.append(json.dumps(item, ensure_ascii=False))
    text = "\n".join(lines) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"triage-batch: {len(rows)} leads ({sum(1 for r in rows if r['id'] in snip)} with a snippet) -> {out}")
    return 0


def cmd_triage_apply(args: argparse.Namespace) -> int:
    batch_ids = set()
    for line in Path(args.batch).read_text(encoding="utf-8").splitlines():
        try:
            batch_ids.add(json.loads(line)["id"])
        except (ValueError, KeyError, TypeError):
            continue
    current = {r["id"]: r for r in list_rows("found")}
    counts = {"PASS": 0, "MARGINAL": 0, "FAIL": 0}
    skipped = unparsed = 0
    pending: list[dict[str, object]] = []
    for raw in Path(args.file).read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        m = TRIAGE_RE.match(raw)
        if not m:
            unparsed += 1
            print(f"triage-apply: unparsed line: {raw[:100]}", file=sys.stderr)
            continue
        verdict, ident, score, reason = m.groups()
        if ident not in batch_ids or ident not in current:
            skipped += 1
            print(f"triage-apply: {ident} is not a found row of this batch, ignored", file=sys.stderr)
            continue
        status = "skipped" if verdict == "FAIL" else "triaged"
        pending.append({"id": ident, "fields": {"notes": f"triage {verdict} {score}: {reason}", "status": status}})
        counts[verdict] += 1
    if pending:
        apply_batch(pending)
    print(f"triage-apply: PASS {counts['PASS']} | MARGINAL {counts['MARGINAL']} | FAIL {counts['FAIL']} "
          f"| ignored {skipped} | unparsed {unparsed}")
    return 1 if unparsed or skipped else 0


def cmd_validate_queue(args: argparse.Namespace) -> int:
    limit = args.limit if args.limit is not None else cap_from_criteria()
    passed = [r for r in list_rows("triaged") if r["notes"].startswith("triage PASS")]
    rows = sorted(passed, key=J.tier_order)[:limit]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(f"validate-queue: {len(rows)} PASS rows (cap {limit})")
        for r in rows:
            print(f"{r['id']} | {r['company']} | {r['title']} | {r['url']}")
    return 0


def parse_summary(text: str) -> dict[str, str]:
    blocks = YAML_RE.findall(text)
    if not blocks:
        raise BatchError("no fenced yaml Machine Summary in the file")
    out: dict[str, str] = {}
    for line in blocks[-1].splitlines():
        m = KV_RE.match(line)
        if not m:
            continue
        value = m.group(2)
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        out[m.group(1)] = value
    return out


def cmd_report_apply(args: argparse.Namespace) -> int:
    ident = args.id
    folder = DRAFTS / ident
    default = folder / "review" / "judge.md"
    path = Path(args.file) if args.file else (default if default.is_file() else folder / "report.md")
    if not path.is_file():
        raise BatchError(f"no such file: {path}")
    text = path.read_text(encoding="utf-8")
    ms = parse_summary(text)
    if ms.get("id") != ident:
        raise BatchError(f"Machine Summary id {ms.get('id')!r} does not match {ident!r}")
    checks = [("decision", J.DECISIONS), ("legitimacy", LEGITIMACY), ("work_auth", WORK_AUTH),
              ("confidence", J.CONFIDENCES), ("modality", J.MODALITIES), ("contract", J.CONTRACTS)]
    for key, allowed in checks:
        if ms.get(key) not in allowed:
            raise BatchError(f"{key}={ms.get(key)!r} is not one of {allowed}")
    if not re.fullmatch(r"\d(\.\d)?", ms.get("score", "")):
        raise BatchError(f"score={ms.get('score')!r} is not a number with one decimal")
    verdict = ""
    vm = re.search(r"^JUDGE:\s*(KEEP|DOWNGRADE|DROP)\s*$", text, re.M)
    if vm:
        verdict = vm.group(1)
    fields = [f"{k}={ms[k]}" for k in ("score", "decision", "legitimacy", "work_auth", "confidence", "modality",
                                       "contract", "comp", "evidence", "gaps") if k in ms]
    fields += [f"report=drafts/{ident}/report.md", f"draft_dir=drafts/{ident}"]
    if verdict:
        reason = re.search(r"^REASON:\s*(.*)$", text, re.M)
        fields.append(f"notes=judge {verdict}: {(reason.group(1) if reason else '').strip()}")
    run_jobs("update", ident, *fields)
    run_jobs("set-status", ident, "skipped" if verdict == "DROP" else "validated")
    print(f"report-apply: {ident} score {ms['score']} {ms['decision']}" + (f" judge {verdict}" if verdict else "")
          + f" -> {'skipped' if verdict == 'DROP' else 'validated'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("triage-batch")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--out")
    p.set_defaults(fn=cmd_triage_batch)
    p = sub.add_parser("triage-apply")
    p.add_argument("file")
    p.add_argument("--batch", required=True)
    p.set_defaults(fn=cmd_triage_apply)
    p = sub.add_parser("validate-queue")
    p.add_argument("--limit", type=int)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_validate_queue)
    p = sub.add_parser("report-apply")
    p.add_argument("id")
    p.add_argument("--file")
    p.set_defaults(fn=cmd_report_apply)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (BatchError, J.JobsError) as exc:
        print(f"batch.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
