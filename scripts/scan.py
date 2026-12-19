#!/usr/bin/env python3
"""Zero-token scan: runs the pinned vendor scanner in a sandbox and turns what it added into leads. Stdlib only.

    scan.py run [--dry-run] [--company NAME] [--timeout SECONDS]
    scan.py status

`run` refuses unless vendor/career-ops is at the pinned commit (see VENDOR.md) with no modified tracked files.
It copies portals.yml into .scan-root/, runs `node scan.mjs --json` from the vendor dir with CAREER_OPS_ROOT set
to the absolute path of .scan-root and every other CAREER_OPS_* (and PLAYWRIGHT_*) variable removed, compares
.scan-root/data/pipeline.md before and after, and parses ONLY the Pending lines added by this run into leads:
data/leads/<date>-scan.jsonl, one {"url","company","title","location","posted","source","snippet"} per line (merged by
id with what the file already holds, so a second run the same day never loses the first one's leads).
Exit 0 ok, 1 the scan failed (every source failed, no receipt, timeout), 3 pin check refused.
The scanner has no network flags beyond its own providers; nothing here opens a browser.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jobs import atomic_write, clean_cell, lead_id  # noqa: E402

PINNED_COMMIT = "5464a8bb75781d06f208a1e6296b62e792f787e4"
ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "career-ops"
SCAN_ROOT = ROOT / ".scan-root"
PORTALS = ROOT / "portals.yml"
DATA = ROOT / "data"
LEADS_DIR = DATA / "leads"
RUNS_LOG = DATA / "scan-runs.jsonl"
DEFAULT_TIMEOUT = 900

PENDING_PREFIX = "- [ ] "
LABELED = re.compile(r"^(posted|trust|yrs|note):\s*(.*)$", re.IGNORECASE)
NEW_OFFER = re.compile(r"^\s+\+ (.+)$")


class ScanError(Exception):
    pass


class PinError(ScanError):
    pass


# ---------------------------------------------------------------------------------------------
# Pin check
# ---------------------------------------------------------------------------------------------

def git(*args: str) -> str:
    git_bin = shutil.which("git")
    if not git_bin:
        raise PinError("git not found on PATH, cannot verify the vendor pin")
    proc = subprocess.run([git_bin, "-C", str(VENDOR), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)
    if proc.returncode != 0:
        raise PinError(f"git {' '.join(args)} failed in {VENDOR}: {proc.stderr.strip()[:200]}")
    return proc.stdout.strip()


def check_pin() -> dict[str, object]:
    """Raises PinError unless the vendor checkout is its own repo at the pinned commit with a clean tracked tree."""
    if not VENDOR.is_dir():
        raise PinError(f"{VENDOR} does not exist. See VENDOR.md to restore it.")
    top = git("rev-parse", "--show-toplevel")
    if Path(top).resolve() != VENDOR.resolve():
        raise PinError(f"{VENDOR} is not its own git checkout (toplevel is {top}). See VENDOR.md.")
    head = git("rev-parse", "HEAD")
    if head != PINNED_COMMIT:
        raise PinError(f"vendor HEAD is {head}, the pin is {PINNED_COMMIT}. Refusing to run unreviewed scanner code. "
                       "See VENDOR.md for how to bump the pin on purpose.")
    dirty = git("status", "--porcelain", "--untracked-files=no")
    if dirty:
        raise PinError("vendor has modified tracked files, refusing to run:\n" + "\n".join(dirty.splitlines()[:5]))
    return {"head": head, "clean": True}


def node_bin() -> str:
    node = shutil.which("node")
    if not node:
        raise ScanError("node not found on PATH")
    return node


def scan_env(root: Path) -> dict[str, str]:
    """Current environment minus every CAREER_OPS_* and PLAYWRIGHT_* variable, plus the absolute sandbox root."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CAREER_OPS_", "PLAYWRIGHT_"))}
    env["CAREER_OPS_ROOT"] = str(root.resolve())
    return env


# ---------------------------------------------------------------------------------------------
# Parsing what the scanner wrote
# ---------------------------------------------------------------------------------------------

def pending_lines(text: str) -> list[str]:
    """Unchecked `- [ ] ` lines under the `## Pending` heading of pipeline.md."""
    out: list[str] = []
    inside = False
    for line in text.splitlines():
        if re.match(r"^#{1,6}\s", line):
            inside = bool(re.match(r"^##\s+Pending\b", line, re.IGNORECASE))
            continue
        if inside and line.startswith(PENDING_PREFIX):
            out.append(line.rstrip())
    return out


def added_lines(before: list[str], after: list[str]) -> list[str]:
    """Lines in `after` beyond the multiset `before`, in file order."""
    budget = Counter(before)
    fresh: list[str] = []
    for line in after:
        if budget[line] > 0:
            budget[line] -= 1
        else:
            fresh.append(line)
    return fresh


def unescape_md(text: str) -> str:
    return re.sub(r"\\([\\\[\]])", r"\1", text)


def parse_pending_line(line: str) -> dict[str, str] | None:
    """`- [ ] url | company | title | location | comp | posted: D | trust: .. | yrs: .. | note: ..` -> lead dict."""
    if not line.startswith(PENDING_PREFIX):
        return None
    parts = [unescape_md(p.strip()) for p in line[len(PENDING_PREFIX):].split(" | ")]
    url = parts[0] if parts else ""
    if not lead_id(url):
        return None
    labeled: dict[str, str] = {}
    plain: list[str] = []
    for part in parts[3:]:
        m = LABELED.match(part)
        if m:
            labeled[m.group(1).lower()] = m.group(2).strip()
        else:
            plain.append(part)
    lead = {
        "url": url,
        "company": clean_cell(parts[1] if len(parts) > 1 else "", 120),
        "title": clean_cell(parts[2] if len(parts) > 2 else "", 200),
        "location": clean_cell(plain[0] if plain else "", 200),
        "posted": labeled.get("posted", ""),
        "source": "",
    }
    if len(plain) > 1 and plain[1]:
        lead["snippet"] = build_snippet(plain[1], "")
    return lead


def build_snippet(comp: str, employment_type: str) -> str:
    """Facts the source feed gave besides the title (the scanner never keeps the JD text), flagged as source data."""
    facts = []
    if comp:
        facts.append(f"Listed compensation (source feed): {comp}")
    if employment_type:
        facts.append(f"Employment type (source feed): {employment_type}")
    return clean_cell("; ".join(facts), 600)


def unescape_tsv(value: str) -> str:
    """scan-history escapes a leading = + - @ with an apostrophe; undo it."""
    return value[1:] if len(value) > 1 and value[0] == "'" and value[1] in "=+-@\t\r" else value


def history_rows(before_text: str, after_text: str) -> dict[str, dict[str, str]]:
    """lead id -> raw fields of the scan-history rows this run added (the TSV keeps titles with their `|`)."""
    fresh = added_lines(before_text.splitlines(), after_text.splitlines())
    out: dict[str, dict[str, str]] = {}
    for line in fresh:
        cols = line.split("\t") + [""] * 17
        if cols[5] != "added":
            continue
        ident = lead_id(cols[0])
        if ident:
            out[ident] = {"source": cols[2], "title": unescape_tsv(cols[3]), "company": unescape_tsv(cols[4]),
                          "location": unescape_tsv(cols[6]), "posted": cols[8], "employment_type": cols[16]}
    return out


def enrich_lead(lead: dict[str, str], row: dict[str, str] | None) -> None:
    """Fill source, and prefer the TSV's raw company/title/location/posted over the markdown-escaped pipeline cells."""
    if not row:
        return
    lead["source"] = clean_cell(row["source"], 60)
    for key, limit in (("company", 120), ("title", 200), ("location", 200)):
        if row[key]:
            lead[key] = clean_cell(row[key], limit)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["posted"]):
        lead["posted"] = row["posted"]
    comp = ""
    m = re.match(r"Listed compensation \(source feed\): (.*)$", lead.get("snippet", ""))
    if m:
        comp = m.group(1)
    snippet = build_snippet(comp, clean_cell(row["employment_type"], 40))
    if snippet:
        lead["snippet"] = snippet


def human_new_offers(stderr: str) -> list[str]:
    """The `+ company | title | location` lines of the scanner's own report (the only place titles exist in a dry run)."""
    lines: list[str] = []
    inside = False
    for raw in stderr.splitlines():
        if raw.strip() == "New offers:":
            inside = True
            continue
        if inside:
            m = NEW_OFFER.match(raw)
            if m:
                lines.append(m.group(1))
            elif raw.strip():
                break
    return lines


def parse_receipt(stdout: str) -> dict[str, object] | None:
    candidates = [stdout.strip()] + [ln for ln in reversed(stdout.splitlines()) if ln.strip().startswith("{")]
    for text in candidates:
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if isinstance(data, dict) and str(data.get("version", "")).startswith("careerops.scan.receipt@"):
            return data
    return None


def every_source_failed(receipt: dict[str, object]) -> bool:
    scanned = receipt.get("scanned")
    errors = receipt.get("errors")
    return isinstance(scanned, int) and scanned > 0 and isinstance(errors, list) and len(errors) >= scanned


# ---------------------------------------------------------------------------------------------
# Leads file
# ---------------------------------------------------------------------------------------------

def merge_leads(existing_text: str, leads: list[dict[str, str]]) -> tuple[str, int]:
    """New jsonl text: existing lines kept, leads whose id is not in them appended. Returns (text, appended)."""
    lines = [ln for ln in existing_text.splitlines() if ln.strip()]
    known: set[str] = set()
    for ln in lines:
        try:
            known.add(lead_id(str(json.loads(ln).get("url", ""))))
        except (ValueError, AttributeError):
            continue
    appended = 0
    for lead in leads:
        ident = lead_id(lead["url"])
        if ident in known:
            continue
        known.add(ident)
        lines.append(json.dumps(lead, ensure_ascii=False))
        appended += 1
    return ("\n".join(lines) + "\n" if lines else ""), appended


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def log_run(entry: dict[str, object]) -> None:
    text = read_text(RUNS_LOG) + json.dumps(entry, ensure_ascii=False) + "\n"
    atomic_write(RUNS_LOG, text)


# ---------------------------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------------------------

def cmd_run(args) -> int:
    try:
        check_pin()
    except PinError as exc:
        print(f"scan: refused: {exc}", file=sys.stderr)
        return 3
    node = node_bin()
    if not PORTALS.is_file():
        print(f"scan: {PORTALS} is missing", file=sys.stderr)
        return 1
    (SCAN_ROOT / "config").mkdir(parents=True, exist_ok=True)
    (SCAN_ROOT / "data").mkdir(parents=True, exist_ok=True)
    portals_text = PORTALS.read_text(encoding="utf-8")
    atomic_write(SCAN_ROOT / "portals.yml", portals_text)

    pipeline = SCAN_ROOT / "data" / "pipeline.md"
    history = SCAN_ROOT / "data" / "scan-history.tsv"
    pipeline_before, history_before = read_text(pipeline), read_text(history)
    atomic_write(SCAN_ROOT / "pipeline.before.md", pipeline_before)

    cmd = [node, "scan.mjs", "--json"]
    if args.dry_run:
        cmd.append("--dry-run")
    if args.company:
        cmd += ["--company", args.company]
    note = None
    try:
        proc = subprocess.run(cmd, cwd=str(VENDOR), env=scan_env(SCAN_ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=args.timeout)
        stdout, stderr, code = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = (exc.stderr or b"").decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        code, note = -1, f"timed out after {args.timeout}s"

    receipt = parse_receipt(stdout)
    pipeline_after, history_after = read_text(pipeline), read_text(history)
    atomic_write(SCAN_ROOT / "pipeline.after.md", pipeline_after)

    hist = history_rows(history_before, history_after)
    fresh = added_lines(pending_lines(pipeline_before), pending_lines(pipeline_after))
    leads: list[dict[str, str]] = []
    for line in fresh:
        lead = parse_pending_line(line)
        if lead:
            enrich_lead(lead, hist.get(lead_id(lead["url"])))
            leads.append(lead)

    stamp = datetime.now().astimezone()
    leads_file = LEADS_DIR / f"{stamp.date().isoformat()}-scan.jsonl"
    appended = 0
    if leads and not args.dry_run:
        text, appended = merge_leads(read_text(leads_file), leads)
        atomic_write(leads_file, text)

    summary = {k: v for k, v in (receipt or {}).items() if k != "added_urls"}
    summary["errors"] = [e.get("company", "?") if isinstance(e, dict) else str(e) for e in (receipt or {}).get("errors", [])]
    log_run({"at": stamp.isoformat(timespec="seconds"), "dry_run": args.dry_run, "company": args.company or "",
             "node_exit": code, "note": note or "", "receipt": summary, "new_leads": len(leads),
             "leads_file": str(leads_file.relative_to(ROOT)) if appended else "", "pin": PINNED_COMMIT})

    # ---- report ----
    print(f"scan: pin ok ({PINNED_COMMIT[:8]}), {'DRY RUN, ' if args.dry_run else ''}"
          f"{'company ' + args.company if args.company else 'all enabled sources'}")
    if receipt is None:
        print(f"scan: FAILED, no receipt from the scanner ({note or 'node exit ' + str(code)})", file=sys.stderr)
        print(stderr.strip()[-800:], file=sys.stderr)
        return 1
    print(f"scan: sources scanned {receipt.get('scanned')}, found {receipt.get('found')}, filtered "
          f"{receipt.get('filtered')}, duplicates {receipt.get('duplicates')}, added {receipt.get('added')} "
          f"(receipt counts)")
    if receipt.get("errors"):
        for err in receipt["errors"]:
            print(f"scan: source error: {err.get('company') if isinstance(err, dict) else err}: "
                  f"{str(err.get('error') if isinstance(err, dict) else '')[:160]}", file=sys.stderr)
    if receipt.get("partial"):
        print(f"scan: partial reads: {[p.get('company') for p in receipt['partial'] if isinstance(p, dict)]}")
    if args.dry_run:
        offers = human_new_offers(stderr)
        print(f"scan: dry run, {receipt.get('added')} would be added, nothing written. First ones:")
        for line in offers[:15]:
            print(f"  + {line}")
        if int(receipt.get("scanned") or 0) == 0:
            print("scan: warning: no source matched" + (f" --company {args.company}" if args.company else ""))
    else:
        added = int(receipt.get("added") or 0)
        print(f"scan: new leads {len(leads)} parsed from pipeline.md ({appended} appended to "
              f"{leads_file.relative_to(ROOT)})")
        if len(leads) != added:
            print(f"scan: warning: receipt says {added} added but {len(leads)} Pending lines were parsed", file=sys.stderr)
    if note:
        print(f"scan: {note}", file=sys.stderr)
        return 1
    if every_source_failed(receipt):
        print("scan: FAILED, every source failed", file=sys.stderr)
        return 1
    if code not in (0, 2):
        print(f"scan: FAILED, node exited {code}", file=sys.stderr)
        print(stderr.strip()[-800:], file=sys.stderr)
        return 1
    return 0


def cmd_status(_args) -> int:
    code = 0
    try:
        info = check_pin()
        print(f"pin: OK, vendor/career-ops at {str(info['head'])[:12]} (clean tracked tree)")
    except PinError as exc:
        print(f"pin: REFUSED, {exc}")
        code = 3
    node = shutil.which("node")
    print(f"node: {node or 'NOT FOUND'}")
    sandbox = SCAN_ROOT / "portals.yml"
    if not sandbox.exists():
        print("sandbox: .scan-root/portals.yml missing (created on the next run)")
    elif read_text(sandbox) == read_text(PORTALS):
        print("sandbox: .scan-root/portals.yml matches portals.yml")
    else:
        print("sandbox: .scan-root/portals.yml differs from portals.yml (copied again on the next run)")
    runs = [json.loads(ln) for ln in read_text(RUNS_LOG).splitlines() if ln.strip()]
    if not runs:
        print("last run: none yet")
    else:
        for label, run in (("last run", runs[-1]), ("last real run", next((r for r in reversed(runs) if not r["dry_run"]), None))):
            if run is None:
                print(f"{label}: none yet")
                continue
            rc = run.get("receipt", {})
            print(f"{label}: {run['at']}{' (dry run)' if run['dry_run'] else ''}, scanned {rc.get('scanned')}, found "
                  f"{rc.get('found')}, filtered {rc.get('filtered')}, added {rc.get('added')}, new leads "
                  f"{run.get('new_leads')}, errors {len(rc.get('errors', []))}, file {run.get('leads_file') or '-'}")
    files = sorted(LEADS_DIR.glob("*-scan.jsonl")) if LEADS_DIR.is_dir() else []
    if files:
        newest = files[-1]
        count = sum(1 for ln in read_text(newest).splitlines() if ln.strip())
        print(f"leads: {len(files)} scan files, newest {newest.name} with {count} leads")
    return code


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="run the scanner in the sandbox")
    p.add_argument("--dry-run", action="store_true", help="write nothing (no pipeline, history or leads file)")
    p.add_argument("--company", help="scan only the source whose name matches")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help=f"seconds before the scanner is killed ({DEFAULT_TIMEOUT})")
    sub.add_parser("status", help="pin check and last run")
    args = ap.parse_args(argv)
    try:
        return cmd_run(args) if args.cmd == "run" else cmd_status(args)
    except ScanError as exc:
        print(f"scan: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
