#!/usr/bin/env python3
"""Shared jobs table CLI (stdlib only). One command line, two backends, same columns.

Backend: if env JOBS_CSV is set, that CSV (tests, scratch work). Else if ~/.job-hunting/jobs.json exists
({"url": "https://script.google.com/macros/s/.../exec", "token": "..."}, outside every repo, it holds a
secret) the Apps Script web app of apps-script/Code.gs. Else the local CSV jobs/jobs.csv. The token is never
printed. Apps Script answers the POST with a 302 that urllib follows with GET.

Commands (data to stdout, errors to stderr, exit 1 on failure):
    jobs.py ingest <leads.jsonl> [--dry-run]       add status=found rows, skip ids already present
    jobs.py list [--status S] [--min-score X] [--json]
    jobs.py get <id>
    jobs.py update <id> key=value ...              only table columns; status goes through the same gate
    jobs.py set-status <id> <status>
    jobs.py followups [--today YYYY-MM-DD] [--json]  applied rows whose follow-up is due, and the cold ones
    jobs.py mark-followup-sent <id> [--on DATE]    only when you confirm it was sent (gated)
    jobs.py export [--out jobs/jobs.csv]

GATE: moving a row to approved, applied, replied, interview, offer, rejected or no-reply, and writing
applied_on, channel, followup_due or followups_sent, only works with env JOBS_USER_CONFIRMED=1. Agents never
set it; the user runs it from their own terminal. Otherwise exit code 2.

Follow-up cadence: first at 7 days after applied_on, then every 7 days after the last one sent, at most
2; after the second one is recorded the row is cold (no more drafts, suggest closing).
"""
from __future__ import annotations

import argparse
import csv
import errno
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path.home() / ".job-hunting" / "jobs.json"
DEFAULT_CSV = ROOT / "jobs" / "jobs.csv"

COLUMNS = [
    "id", "tier", "rank", "url", "company", "title", "source", "location", "modality", "contract", "comp", "posted",
    "found_on", "status", "score", "decision", "legitimacy", "work_auth", "confidence", "evidence", "gaps", "report",
    "draft_dir", "applied_on", "channel", "followup_due", "followups_sent", "notes", "recorded_by",
]
STATUSES = ["found", "skipped", "triaged", "sending", "validated", "drafted", "approved", "applied", "replied",
            "interview", "offer", "rejected", "no-reply", "closed"]
GATED_STATUSES = {"sending", "approved", "applied", "replied", "interview", "offer", "rejected", "no-reply"}
GATED_FIELDS = {"applied_on", "channel", "followup_due", "followups_sent"}
DECISIONS = ["Apply", "Consider", "Research first", "Skip"]
MODALITIES = ["remote", "hybrid", "onsite", "unknown"]
CONTRACTS = ["contractor", "employee", "unknown"]
CONFIDENCES = ["High", "Medium", "Low"]
RECORDERS = ["pc", "agent"]
TIERS = ["top", "high", "mid", "low", "ignore"]
DATE_COLUMNS = ["posted", "found_on", "applied_on", "followup_due"]
IMMUTABLE = {"id", "url", "recorded_by"}
CELL_MAX = 300
FOLLOWUP_DAYS = 7
MAX_FOLLOWUPS = 2
BATCH = 50
CALL_TIMEOUT = 90
CALL_ATTEMPTS = 3
CALL_PAUSE = 4

_URL_RE = re.compile(r"^\s*(https?)://([^/?#\s]+)([^?#\s]*)(?:\?([^#\s]*))?", re.IGNORECASE)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SCORE_RE = re.compile(r"^\d(\.\d{1,2})?$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")


class JobsError(Exception):
    """Expected failure: printed as one line, exit code 1."""


class GateError(JobsError):
    """A change that only the human user may make: exit code 2."""


# ---------------------------------------------------------------------------------------------
# Pure helpers (also imported by scan.py and the tests)
# ---------------------------------------------------------------------------------------------

def _identity_query(host: str, path: str, query: str) -> str:
    """The only query parameters that survive normalization, because they ARE the posting identity.

    The contract drops every query string, but a Hacker News item is news.ycombinator.com/item?id=N (the first
    scan merged 36 distinct postings into one id) and a Greenhouse-embedded career page is ?gh_jid=N. Anything else
    (utm_*, ref, source) is still dropped. Same rule in apps-script/Code.gs (identityQuery_)."""
    keys = {"gh_jid"}
    if host == "news.ycombinator.com" and path.rstrip("/") == "/item":
        keys.add("id")
    pairs = sorted(p for p in (query or "").split("&") if p.partition("=")[0] in keys and p.partition("=")[2])
    return "?" + "&".join(pairs) if pairs else ""


def normalize_url(url: str) -> str:
    """Lowercase scheme and host, path without trailing slashes, no fragment, no query except identity params.

    The same rule is implemented in apps-script/Code.gs (normalizeUrl_); a test keeps them equal."""
    m = _URL_RE.match(url or "")
    if not m:
        return ""
    host, path = m.group(2).lower(), m.group(3).rstrip("/")
    return f"{m.group(1).lower()}://{host}{path}{_identity_query(host, path, m.group(4) or '')}"


def lead_id(url: str) -> str:
    """First 10 hex chars of the sha1 of the normalized URL; '' when the URL is not http(s)."""
    norm = normalize_url(url)
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10] if norm else ""


def clean_cell(value: object, limit: int = CELL_MAX) -> str:
    """Single line, at most `limit` chars, formula-safe (a leading = + - @ gets an apostrophe)."""
    text = "" if value is None else str(value)
    text = _CTRL_RE.sub(" ", text)
    text = re.sub(r" {2,}", " ", text).strip()
    if text and text[0] in "=+-@":
        text = "'" + text
    return text[:limit]


def today() -> date:
    return date.today()


def parse_date(text: object) -> date | None:
    if not isinstance(text, str) or not _DATE_RE.match(text.strip()):
        return None
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        return None


def to_int(text: object) -> int:
    try:
        return max(0, int(str(text).strip()))
    except (TypeError, ValueError):
        return 0


def empty_row() -> dict[str, str]:
    return {c: "" for c in COLUMNS}


def row_from_lead(lead: dict, found_on: date, recorded_by: str = "pc") -> dict[str, str] | None:
    """One lead object -> a table row with status=found, or None when it has no usable http(s) URL."""
    url = lead.get("url") if isinstance(lead.get("url"), str) else ""
    ident = lead_id(url)
    if not ident:
        return None
    row = empty_row()
    row["id"] = ident
    row["url"] = clean_cell(url.strip())
    for key in ("company", "title", "source", "location"):
        row[key] = clean_cell(lead.get(key))
    posted = str(lead.get("posted") or "").strip()[:10]
    row["posted"] = posted if _DATE_RE.match(posted) else ""
    row["modality"] = "unknown"
    row["contract"] = "unknown"
    row["found_on"] = found_on.isoformat()
    row["status"] = "found"
    row["recorded_by"] = recorded_by
    return row


def validate_fields(fields: dict[str, str]) -> None:
    """Raises JobsError naming the first column whose value is outside its allowed set."""
    for key, value in fields.items():
        if key not in COLUMNS:
            raise JobsError(f"unknown column '{key}'. Columns: {', '.join(COLUMNS)}")
        if value == "":
            continue
        allowed = {
            "status": STATUSES, "decision": DECISIONS, "modality": MODALITIES, "contract": CONTRACTS,
            "confidence": CONFIDENCES, "recorded_by": RECORDERS, "tier": TIERS,
        }.get(key)
        if allowed is not None and value not in allowed:
            raise JobsError(f"{key}='{value}' is not one of: {', '.join(allowed)}")
        if key in DATE_COLUMNS and parse_date(value) is None:
            raise JobsError(f"{key}='{value}' must be a date like 2026-11-26")
        if key == "score" and not (_SCORE_RE.match(value) and float(value) <= 5):
            raise JobsError(f"score='{value}' must be a number from 0 to 5")
        if key == "rank" and not (re.fullmatch(r"\d{1,3}", value) and int(value) <= 100):
            raise JobsError(f"rank='{value}' must be a whole number from 0 to 100")
        if key == "followups_sent" and not re.fullmatch(r"\d", value):
            raise JobsError(f"followups_sent='{value}' must be a single digit")


def require_confirmation(what: str) -> None:
    if os.environ.get("JOBS_USER_CONFIRMED") != "1":
        raise GateError(
            f"refused: {what} is for the human user only. An agent must never do this. "
            "Run it from your own terminal with JOBS_USER_CONFIRMED=1 after deciding."
        )


def status_changes(new_status: str, row: dict[str, str], on: date) -> dict[str, str]:
    """Columns to write for a status change (applied also stamps applied_on and the first follow-up due)."""
    if new_status not in STATUSES:
        raise JobsError(f"status '{new_status}' is not one of: {', '.join(STATUSES)}")
    if new_status in GATED_STATUSES:
        require_confirmation(f"setting status '{new_status}'")
    changes = {"status": new_status}
    if new_status == "applied":
        changes["applied_on"] = on.isoformat()
        changes["followup_due"] = (on + timedelta(days=FOLLOWUP_DAYS)).isoformat()
        if not row.get("followups_sent"):
            changes["followups_sent"] = "0"
    return changes


def followup_state(row: dict[str, str], on: date) -> dict[str, object] | None:
    """Cadence state of an applied row: waiting | due | overdue | cold | unknown (None for other statuses)."""
    if row.get("status") != "applied":
        return None
    sent = to_int(row.get("followups_sent"))
    base = {"id": row.get("id", ""), "company": row.get("company", ""), "title": row.get("title", ""),
            "applied_on": row.get("applied_on", ""), "followups_sent": sent}
    if sent >= MAX_FOLLOWUPS:
        return {**base, "state": "cold", "due": "", "days_overdue": 0}
    due = parse_date(row.get("followup_due"))
    if due is None:
        applied = parse_date(row.get("applied_on"))
        if applied is None:
            return {**base, "state": "unknown", "due": "", "days_overdue": 0}
        due = applied + timedelta(days=FOLLOWUP_DAYS * (sent + 1))
    late = (on - due).days
    state = "overdue" if late > 0 else "due" if late == 0 else "waiting"
    return {**base, "state": state, "due": due.isoformat(), "days_overdue": max(late, 0)}


def sent_changes(row: dict[str, str], on: date) -> dict[str, str]:
    """Columns to write when the user confirms a follow-up was sent on `on`."""
    if row.get("status") != "applied":
        raise JobsError(f"row {row.get('id')} is '{row.get('status')}', follow-ups only apply to 'applied' rows")
    sent = to_int(row.get("followups_sent"))
    if sent >= MAX_FOLLOWUPS:
        raise JobsError(f"row {row.get('id')} already has {sent} follow-ups sent: it is cold, nothing more to send")
    sent += 1
    due = "" if sent >= MAX_FOLLOWUPS else (on + timedelta(days=FOLLOWUP_DAYS)).isoformat()
    return {"followups_sent": str(sent), "followup_due": due}


def csv_text(rows: list[dict[str, str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow([row.get(c, "") for c in COLUMNS])
    return buf.getvalue()


def parse_csv(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return []
    unknown = [c for c in reader.fieldnames if c not in COLUMNS]
    if unknown:
        raise JobsError(f"CSV has unknown columns {unknown}; refusing to rewrite it and lose them")
    return [{c: (r.get(c) or "") for c in COLUMNS} for r in reader]


def atomic_write(path: Path, text: str) -> None:
    """The whole text exists in memory first; it replaces the file only after a complete temp write."""
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------------------------

class CsvBackend:
    def __init__(self, path: Path):
        self.path = path
        self.label = f"csv:{path}"

    def _read(self) -> list[dict[str, str]]:
        if not self.path.exists():
            return []
        return parse_csv(self.path.read_text(encoding="utf-8-sig"))

    def list(self) -> list[dict[str, str]]:
        return self._read()

    def add(self, rows: list[dict[str, str]]) -> dict[str, int]:
        existing = self._read()
        known = {r["id"] for r in existing}
        added = dups = 0
        for row in rows:
            if row["id"] in known:
                dups += 1
                continue
            known.add(row["id"])
            existing.append({c: clean_cell(row.get(c)) for c in COLUMNS})
            added += 1
        if added:
            atomic_write(self.path, csv_text(existing))
        return {"added": added, "duplicates": dups, "invalid": 0}

    def update(self, ident: str, fields: dict[str, str]) -> dict[str, str]:
        rows = self._read()
        for row in rows:
            if row["id"] == ident:
                for key, value in fields.items():
                    row[key] = clean_cell(value)
                atomic_write(self.path, csv_text(rows))
                return row
        raise JobsError(f"no row with id {ident}")

    def export(self) -> str:
        return csv_text(self._read())

    def update_many(self, items: list[tuple[str, dict[str, str]]]) -> dict[str, int]:
        rows = self._read()
        index = {r["id"]: r for r in rows}
        updated = not_found = 0
        for ident, fields in items:
            row = index.get(ident)
            if row is None:
                not_found += 1
                continue
            for key, value in fields.items():
                row[key] = clean_cell(value)
            updated += 1
        if updated:
            atomic_write(self.path, csv_text(rows))
        return {"updated": updated, "not_found": not_found, "invalid": 0}


class SheetBackend:
    def __init__(self, config: Path = CONFIG, opener=None):
        self.config = config
        self.opener = opener
        self.label = "sheet"

    def _load(self) -> tuple[str, str]:
        try:
            cfg = json.loads(self.config.read_text(encoding="utf-8"))
            url, token = cfg["url"], cfg["token"]
        except (OSError, ValueError, KeyError) as exc:
            raise JobsError(f"missing or invalid config {self.config} (needs url and token)") from exc
        if not (isinstance(url, str) and url.startswith("https://script.google.com/")
                and isinstance(token, str) and len(token) >= 32):
            raise JobsError(f"config {self.config}: url must be a script.google.com web app and the token at least 32 chars")
        return url, token

    def call(self, action: str, payload: dict[str, object] | None = None, attempts: int | None = None) -> dict[str, object]:
        """One request to the web app. Reads (list, export, queue_list, answers_list, control_get) and add, update and
        update_many are idempotent (add skips ids it already has, update and update_many rewrite the same values), so
        a timeout or a dropped connection is retried, with a pause that grows. The sender actions claim, finish and
        queue_add are NOT idempotent (the server may have applied one whose reply was lost, and the retry would be
        refused), so they are called with attempts=1: no retry. The web app answers in 3 to 12 seconds and now and then
        much slower, and the first real run lost a batch to a single 60 second timeout."""
        total = CALL_ATTEMPTS if attempts is None else attempts
        url, token = self._load()
        body = json.dumps({"token": token, "action": action, **(payload or {})}).encode("utf-8")
        last: Exception | None = None
        for attempt in range(total):
            request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with (self.opener or urllib.request.urlopen)(request, timeout=CALL_TIMEOUT) as resp:
                    raw = resp.read(8_000_000)
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last = exc
                if attempt + 1 < total:
                    time.sleep(CALL_PAUSE * (attempt + 1))
        else:
            reason = getattr(last, "reason", last)
            raise JobsError(f"network error after {total} attempts: {reason}") from last
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise JobsError("the web app did not answer JSON (wrong URL, or the deployment is not set to Anyone)") from exc
        if not isinstance(data, dict) or "ok" not in data:
            raise JobsError("unexpected answer from the web app")
        if not data["ok"]:
            raise JobsError(f"web app refused: {data.get('error')}")
        return data

    def list(self) -> list[dict[str, str]]:
        data = self.call("list")
        jobs = data.get("jobs")
        if not isinstance(jobs, list):
            raise JobsError("unexpected answer from the web app (no jobs list)")
        return [{c: str(j.get(c, "")) for c in COLUMNS} for j in jobs if isinstance(j, dict)]

    def add(self, rows: list[dict[str, str]]) -> dict[str, int]:
        total = {"added": 0, "duplicates": 0, "invalid": 0}
        for start in range(0, len(rows), BATCH):
            chunk = [{c: clean_cell(r.get(c)) for c in COLUMNS} for r in rows[start:start + BATCH]]
            data = self.call("add", {"rows": chunk})
            for key in total:
                total[key] += int(data.get(key, 0) or 0)
        return total

    def update(self, ident: str, fields: dict[str, str]) -> dict[str, str]:
        self.call("update", {"id": ident, "fields": {k: clean_cell(v) for k, v in fields.items()}})
        for row in self.list():
            if row["id"] == ident:
                return row
        raise JobsError(f"no row with id {ident}")

    def update_many(self, items: list[tuple[str, dict[str, str]]]) -> dict[str, int]:
        total = {"updated": 0, "not_found": 0, "invalid": 0}
        for start in range(0, len(items), BATCH):
            chunk = [{"id": ident, "fields": {k: clean_cell(v) for k, v in fields.items()}} for ident, fields in items[start:start + BATCH]]
            data = self.call("update_many", {"updates": chunk})
            for key in total:
                total[key] += int(data.get(key, 0) or 0)
        return total

    def export(self) -> str:
        data = self.call("export")
        csv_out = data.get("csv")
        if not isinstance(csv_out, str):
            raise JobsError("unexpected answer from the web app (no csv)")
        return csv_out


def pick_backend() -> CsvBackend | SheetBackend:
    env_csv = os.environ.get("JOBS_CSV")
    if env_csv:
        return CsvBackend(Path(env_csv))
    config = Path(os.environ.get("JOBS_CONFIG") or CONFIG)
    if config.exists():
        return SheetBackend(config)
    return CsvBackend(DEFAULT_CSV)


# ---------------------------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------------------------

def find_row(backend, ident: str) -> dict[str, str]:
    for row in backend.list():
        if row["id"] == ident:
            return row
    raise JobsError(f"no row with id {ident}")


def read_leads(path: Path) -> tuple[list[dict[str, str]], int]:
    rows: list[dict[str, str]] = []
    invalid = 0
    seen: set[str] = set()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise JobsError(f"cannot read {path}: {exc.strerror}") from exc
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            lead = json.loads(line)
        except ValueError:
            invalid += 1
            continue
        row = row_from_lead(lead, today()) if isinstance(lead, dict) else None
        if row is None:
            invalid += 1
        elif row["id"] not in seen:
            seen.add(row["id"])
            rows.append(row)
    return rows, invalid


def cmd_ingest(args, backend) -> int:
    rows, invalid = read_leads(Path(args.leads))
    if args.dry_run:
        known = {r["id"] for r in backend.list()}
        fresh = [r for r in rows if r["id"] not in known]
        print(f"ingest (dry run): {len(rows)} valid leads, {len(fresh)} would be added, "
              f"{len(rows) - len(fresh)} already present, {invalid} invalid [{backend.label}]")
        return 0
    result = backend.add(rows)
    print(f"ingest: {len(rows)} valid leads, {result['added']} added, {result['duplicates']} already present, "
          f"{invalid + result['invalid']} invalid [{backend.label}]")
    return 0


def numeric_score(row: dict[str, str]) -> float | None:
    try:
        return float(row.get("score", ""))
    except ValueError:
        return None


def tier_order(row: dict[str, str]) -> tuple:
    """Best first: rank (blank last), then the validator score, then the freshest posting."""
    rank = int(row["rank"]) if str(row.get("rank", "")).isdigit() else -1
    return (-rank, -(numeric_score(row) or 0.0), row.get("posted", "") == "", row.get("posted", ""))


def cmd_list(args, backend) -> int:
    rows = backend.list()
    if args.status:
        rows = [r for r in rows if r["status"] == args.status]
    if args.tier:
        wanted = set(args.tier.split(","))
        bad = wanted - set(TIERS)
        if bad:
            raise JobsError(f"--tier values must be among {', '.join(TIERS)}")
        rows = [r for r in rows if r.get("tier") in wanted]
    if args.min_score is not None:
        rows = [r for r in rows if (numeric_score(r) is not None and numeric_score(r) >= args.min_score)]
    if args.sort == "rank":
        rows = sorted(rows, key=tier_order)
    if args.limit:
        rows = rows[: args.limit]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(f"{len(rows)} rows [{backend.label}]")
    for r in rows:
        print(f"{r['id']}  {r.get('tier') or '-':<5} {r.get('rank') or '-':>3}  {r['status']:<9} {r['score'] or '-':>4} "
              f"{r['decision'] or '-':<14} {r['company'][:24]:<24} {r['title'][:60]}")
    return 0


def cmd_get(args, backend) -> int:
    print(json.dumps(find_row(backend, args.id), ensure_ascii=False, indent=2))
    return 0


def parse_pairs(pairs: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise JobsError(f"'{pair}' is not key=value")
        if key in IMMUTABLE:
            raise JobsError(f"column '{key}' cannot be updated")
        fields[key] = value
    if not fields:
        raise JobsError("nothing to update")
    return fields


def cmd_update(args, backend) -> int:
    fields = parse_pairs(args.pairs)
    validate_fields(fields)
    row = find_row(backend, args.id)
    gated = sorted(set(fields) & GATED_FIELDS)
    if gated:
        require_confirmation(f"writing {', '.join(gated)}")
    if "status" in fields and fields["status"] != "":
        extra = status_changes(fields["status"], row, today())
        for key, value in extra.items():
            fields.setdefault(key, value)
    elif "status" in fields:
        raise JobsError("status cannot be empty")
    updated = backend.update(args.id, fields)
    print(f"updated {args.id}: " + ", ".join(f"{k}={clean_cell(v)}" for k, v in fields.items()))
    print(f"status now: {updated['status']}")
    return 0


def cmd_set_status(args, backend) -> int:
    row = find_row(backend, args.id)
    changes = status_changes(args.status, row, today())
    validate_fields(changes)
    backend.update(args.id, changes)
    print(f"{args.id}: {row['status']} -> {args.status}" + (f" (applied_on {changes['applied_on']}, "
          f"followup_due {changes['followup_due']})" if args.status == "applied" else ""))
    return 0


def cmd_batch_update(args, backend) -> int:
    """Apply many updates read from a JSONL file: {"id": "...", "fields": {"column": "value", ...}} per line.

    The sheet is read ONCE. Every item goes through the same checks as `update` and `set-status` (known columns, allowed
    values, immutable columns, the approval gate for gated statuses and gated fields, applied stamping). An item that
    fails is reported and skipped; the rest are written in batches. Exit 1 when any item was refused, 2 on a gate refusal."""
    items: list[tuple[str, dict[str, str]]] = []
    refused = gated = 0
    rows = {r["id"]: r for r in backend.list()}
    for lineno, raw in enumerate(Path(args.file).read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw)
            ident, fields = item["id"], {str(k): "" if v is None else str(v) for k, v in item["fields"].items()}
            if ident not in rows:
                raise JobsError(f"no row with id {ident}")
            for key in fields:
                if key in IMMUTABLE:
                    raise JobsError(f"column '{key}' cannot be updated")
            validate_fields(fields)
            blocked = sorted(set(fields) & GATED_FIELDS)
            if blocked:
                require_confirmation(f"writing {', '.join(blocked)}")
            if "status" in fields:
                if fields["status"] == "":
                    raise JobsError("status cannot be empty")
                for key, value in status_changes(fields["status"], rows[ident], today()).items():
                    fields.setdefault(key, value)
            items.append((ident, fields))
        except GateError as exc:
            gated += 1
            print(f"line {lineno}: {exc}", file=sys.stderr)
        except (JobsError, KeyError, TypeError, ValueError, AttributeError) as exc:
            refused += 1
            print(f"line {lineno}: skipped: {exc}", file=sys.stderr)
    result = backend.update_many(items) if items else {"updated": 0, "not_found": 0, "invalid": 0}
    print(f"batch-update: {result['updated']} updated, {result['not_found']} not found, {result['invalid']} invalid "
          f"on the server, {refused} refused here, {gated} blocked by the approval gate [{backend.label}]")
    return 2 if gated else (1 if refused or result["invalid"] or result["not_found"] else 0)


def cmd_followups(args, backend) -> int:
    on = parse_date(args.today) if args.today else today()
    if on is None:
        raise JobsError("--today must be a date like 2026-11-26")
    states = [s for s in (followup_state(r, on) for r in backend.list()) if s]
    due = [s for s in states if s["state"] in ("due", "overdue")]
    cold = [s for s in states if s["state"] == "cold"]
    if args.json:
        print(json.dumps({"today": on.isoformat(), "due": due, "cold": cold}, ensure_ascii=False, indent=2))
        return 0
    print(f"{len(due)} follow-ups due on {on.isoformat()}, {len(cold)} cold")
    for s in due:
        print(f"  {s['id']}  {s['state']:<8} due {s['due']} ({s['days_overdue']}d late)  sent {s['followups_sent']}/"
              f"{MAX_FOLLOWUPS}  {str(s['company'])[:24]} | {str(s['title'])[:50]}")
    for s in cold:
        print(f"  {s['id']}  cold     {str(s['company'])[:24]} | {str(s['title'])[:50]}  (suggest closing, no more drafts)")
    return 0


def cmd_mark_followup_sent(args, backend) -> int:
    require_confirmation("recording a follow-up as sent")
    on = parse_date(args.on) if args.on else today()
    if on is None:
        raise JobsError("--on must be a date like 2026-11-26")
    row = find_row(backend, args.id)
    changes = sent_changes(row, on)
    backend.update(args.id, changes)
    cold = " (cold now)" if changes["followup_due"] == "" else f", next due {changes['followup_due']}"
    print(f"{args.id}: followups_sent={changes['followups_sent']}{cold}")
    return 0


def cmd_export(args, backend) -> int:
    text = backend.export()
    out = Path(args.out) if args.out else DEFAULT_CSV
    atomic_write(out, text)
    count = max(text.count("\n") - 1, 0)
    print(f"exported {count} rows from {backend.label} to {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest", help="add leads as status=found")
    p.add_argument("leads")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("list")
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--min-score", type=float)
    p.add_argument("--tier", help="comma separated: top,high,mid,low,ignore")
    p.add_argument("--sort", choices=["rank"], help="best first")
    p.add_argument("--limit", type=int)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("get")
    p.add_argument("id")
    p = sub.add_parser("update")
    p.add_argument("id")
    p.add_argument("pairs", nargs="+", metavar="key=value")
    p = sub.add_parser("batch-update", help="many updates from a JSONL file, one read of the table")
    p.add_argument("file")
    p = sub.add_parser("set-status")
    p.add_argument("id")
    p.add_argument("status")
    p = sub.add_parser("followups")
    p.add_argument("--today")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("mark-followup-sent")
    p.add_argument("id")
    p.add_argument("--on")
    p = sub.add_parser("export")
    p.add_argument("--out")
    return ap


COMMANDS = {
    "ingest": cmd_ingest, "list": cmd_list, "get": cmd_get, "update": cmd_update, "set-status": cmd_set_status,
    "batch-update": cmd_batch_update, "followups": cmd_followups, "mark-followup-sent": cmd_mark_followup_sent,
    "export": cmd_export,
}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.cmd](args, pick_backend())
    except GateError as exc:
        print(f"jobs.py: {exc}", file=sys.stderr)
        return 2
    except JobsError as exc:
        print(f"jobs.py: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        if exc.errno in (errno.EPIPE, errno.EINVAL):  # `jobs.py list | head`: the reader went away
            return 0
        raise


if __name__ == "__main__":
    sys.exit(main())
