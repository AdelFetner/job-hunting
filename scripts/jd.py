#!/usr/bin/env python3
"""Fetch ONE job posting page, sanitize it, write the text the validators read. Stdlib + the vendor guard.

    jd.py <url> --id <id> [--live] [--data-dir DIR]

Writes data/jd/<id>.txt (guard-cleaned visible text, plus the JSON-LD JobPosting fields when the page has them)
and data/jd/<id>.guard.json (fetch metadata, the vendor posting-guard findings, the liveness verdict with --live).
Prints where it wrote and every anomaly. Nothing else is fetched: one GET of the posting URL (two only for the
documented Himalayas posting API, which is how that site publishes a single job; its HTML is behind a bot wall).
The text is DATA. The guard advises, it never removes instruction-shaped lines, so the readers must keep treating
the file as untrusted. The URL must be http(s) on a public address (every redirect hop is checked too), at most
5 redirects, 2 MB, 20 s, no cookies kept across runs, no browser.

--live adds a verdict from the page that was just fetched: the vendor's pure classifyLiveness (liveness-core.mjs,
no browser, no network: closed-posting phrases in 8 languages, past deadline, redirect off the posting), a JSON-LD
validThrough check, and HTTP 404/410. vendor check-liveness.mjs is NOT used: it launches Chromium for everything
that is not a known ATS and writes into scan-history.

Exit codes: 0 text written; 1 fetch or guard failure (nothing written but the guard.json); 4 the posting is closed
(--live verdict expired, or HTTP 404/410); 2 usage.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import http.cookiejar
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jobs import atomic_write, lead_id  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "career-ops"
SCAN_ROOT = ROOT / ".scan-root"
JD_DIR = ROOT / "data" / "jd"
MAX_BYTES = 2_000_000
TIMEOUT = 20
MAX_REDIRECTS = 5
MAX_SECTION_CHARS = 40_000
USER_AGENT = "Mozilla/5.0 (compatible; job-hunting-jd/1.0; personal job search, one page per lead)"
ID_RE = re.compile(r"^[0-9a-f]{10}$")
HIMALAYAS_RE = re.compile(r"^https://himalayas\.app/companies/([a-z0-9][a-z0-9-]{0,255})/jobs/([a-z0-9][a-z0-9-]{0,255})/?$")
APPLY_WORDS = re.compile(r"\b(apply|solicitar|postular|postulate|aplicar|bewerben|postuler|aplikuj)\b", re.I)


class JdError(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# Safe fetch
# ---------------------------------------------------------------------------------------------

def assert_public_url(url: str) -> None:
    """Refuses non-http(s), credentials, odd ports and any host that resolves to a non-public address."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise JdError(f"refused: not an http(s) URL: {url[:120]}")
    if parts.username or parts.password:
        raise JdError("refused: URL carries credentials")
    if parts.port not in (None, 80, 443, 8080, 8443):
        raise JdError(f"refused: port {parts.port} is not a web port")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise JdError(f"cannot resolve {parts.hostname}: {exc.strerror}") from exc
    for info in infos:
        addr = ipaddress.ip_address(info[4][0].split("%")[0])
        if not addr.is_global:
            raise JdError(f"refused: {parts.hostname} resolves to a non-public address ({addr})")


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_public_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, accept: str = "text/html,application/xhtml+xml,application/json;q=0.8,text/plain;q=0.7,*/*;q=0.1",
          opener=None) -> dict[str, object]:
    """One GET. Returns {status, final_url, content_type, body(bytes), truncated}. HTTP errors are returned, not raised."""
    assert_public_url(url)
    if opener is None:
        opener = urllib.request.build_opener(SafeRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept, "Accept-Language": "en,es;q=0.8"})
    try:
        resp = opener.open(request, timeout=TIMEOUT)
        status = resp.status
    except urllib.error.HTTPError as exc:
        resp, status = exc, exc.code
    except urllib.error.URLError as exc:
        raise JdError(f"network error: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise JdError(f"timeout after {TIMEOUT}s") from exc
    try:
        body = resp.read(MAX_BYTES + 1)
    except (TimeoutError, socket.timeout) as exc:
        raise JdError(f"timeout after {TIMEOUT}s while reading") from exc
    finally:
        resp.close()
    truncated = len(body) > MAX_BYTES
    return {"status": status, "final_url": resp.geturl() if hasattr(resp, "geturl") else url,
            "content_type": (resp.headers.get("Content-Type") or "").lower(), "body": body[:MAX_BYTES],
            "truncated": truncated}


def decode(body: bytes, content_type: str) -> str:
    charset = None
    m = re.search(r"charset=([\w-]+)", content_type)
    if m:
        charset = m.group(1)
    else:
        m2 = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:4096], re.I)
        if m2:
            charset = m2.group(1).decode("ascii", "replace")
    for enc in (charset, "utf-8"):
        if not enc:
            continue
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", "replace")


# ---------------------------------------------------------------------------------------------
# HTML helpers (structured data only; the visible text is produced by the vendor guard)
# ---------------------------------------------------------------------------------------------

JSONLD_RE = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S)


def find_job_postings(raw_html: str) -> list[dict]:
    """Every JSON-LD object of @type JobPosting in the page (handles @graph and arrays)."""
    found: list[dict] = []

    def walk(node: object) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if "JobPosting" in kinds:
                found.append(node)
            walk(node.get("@graph"))

    for block in JSONLD_RE.findall(raw_html):
        try:
            walk(json.loads(html.unescape(block.strip())))
        except ValueError:
            continue
    return found


def as_text(value: object, limit: int = 300) -> str:
    if isinstance(value, str):
        return re.sub(r"\s+", " ", html.unescape(value)).strip()[:limit]
    if isinstance(value, dict):
        for key in ("name", "value", "addressLocality", "text"):
            if key in value:
                return as_text(value[key], limit)
    if isinstance(value, list):
        return ", ".join(t for t in (as_text(v, limit) for v in value) if t)[:limit]
    return "" if value is None else str(value)[:limit]


def location_text(posting: dict) -> str:
    places = posting.get("jobLocation")
    places = places if isinstance(places, list) else [places] if places else []
    out = []
    for place in places:
        addr = place.get("address") if isinstance(place, dict) else None
        if isinstance(addr, dict):
            out.append(", ".join(t for t in (as_text(addr.get(k), 80) for k in ("addressLocality", "addressRegion", "addressCountry")) if t))
        elif addr:
            out.append(as_text(addr, 120))
    remote = as_text(posting.get("jobLocationType"), 40)
    if remote:
        out.append(remote)
    reqs = as_text(posting.get("applicantLocationRequirements"), 200)
    if reqs:
        out.append(f"applicants from: {reqs}")
    return " | ".join(o for o in out if o)[:400]


def salary_text(posting: dict) -> str:
    """The posted figure verbatim from baseSalary, never converted or completed."""
    base = posting.get("baseSalary")
    if not isinstance(base, dict):
        return ""
    value = base.get("value") if isinstance(base.get("value"), dict) else base
    parts = [as_text(value.get(k), 40) for k in ("minValue", "maxValue", "value") if value.get(k) not in (None, "")]
    unit = as_text(value.get("unitText"), 20)
    cur = as_text(base.get("currency"), 10)
    return " ".join(p for p in (" - ".join(parts), cur, f"per {unit}" if unit else "") if p)


def jsonld_facts(posting: dict) -> dict[str, str]:
    org = posting.get("hiringOrganization")
    facts = {
        "title": as_text(posting.get("title"), 200),
        "company": as_text(org.get("name") if isinstance(org, dict) else org, 120),
        "location": location_text(posting),
        "employment_type": as_text(posting.get("employmentType"), 80),
        "date_posted": as_text(posting.get("datePosted"), 40),
        "valid_through": as_text(posting.get("validThrough"), 40),
        "salary_posted": salary_text(posting),
    }
    return {k: v for k, v in facts.items() if v}


def apply_controls(raw_html: str) -> list[str]:
    """Visible texts of links and buttons that look like an apply control (what the browser rung would read)."""
    out = []
    for m in re.finditer(r"<(a|button)\b[^>]*>(.*?)</\1>", raw_html, re.I | re.S):
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip()
        if text and len(text) <= 80 and APPLY_WORDS.search(text):
            out.append(text)
        if len(out) >= 20:
            break
    return out


class _TextOnly(HTMLParser):
    """Used only to turn the JSON-LD description (HTML inside a JSON string) into text before the guard sees it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def handle_data(self, data: str) -> None:
        self.out.append(data)

    def handle_starttag(self, tag, attrs) -> None:
        if tag in ("br", "p", "li", "div", "h1", "h2", "h3", "h4", "tr"):
            self.out.append("\n")


def html_to_text(fragment: str) -> str:
    parser = _TextOnly()
    parser.feed(fragment)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", "".join(parser.out))).strip()


# ---------------------------------------------------------------------------------------------
# Vendor helpers (node)
# ---------------------------------------------------------------------------------------------

def node_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CAREER_OPS_", "PLAYWRIGHT_"))}
    env["CAREER_OPS_ROOT"] = str(SCAN_ROOT.resolve())
    return env


def node_bin() -> str:
    node = shutil.which("node")
    if not node:
        raise JdError("node not found on PATH (the vendor guard needs it)")
    return node


def run_guard(content: str, mode: str | None) -> tuple[str, dict]:
    """vendor posting-guard.mjs on `content`. mode: 'html', 'text' or None (its own detection). Returns (clean, findings)."""
    guard = VENDOR / "posting-guard.mjs"
    if not guard.is_file():
        raise JdError(f"vendor guard missing: {guard}")
    with tempfile.TemporaryDirectory(prefix="jd-guard-") as tmp:
        src, dst = Path(tmp) / "in.txt", Path(tmp) / "out.txt"
        src.write_text(content, encoding="utf-8")
        cmd = [node_bin(), str(guard), "--in", str(src), "--json", "--out", str(dst)]
        if mode:
            cmd.append(f"--{mode}")
        proc = subprocess.run(cmd, cwd=str(VENDOR), env=node_env(), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
        if proc.returncode != 0:
            raise JdError(f"vendor posting-guard failed (exit {proc.returncode}): {proc.stderr.strip()[:200]}")
        try:
            findings = json.loads(proc.stdout)
            clean = dst.read_text(encoding="utf-8")
        except (ValueError, OSError) as exc:
            raise JdError("vendor posting-guard gave no usable output") from exc
    return clean, findings


def vendor_classify(payload: dict) -> dict:
    """Pure vendor classifyLiveness (no browser, no network)."""
    script = ("import {classifyLiveness} from './liveness-core.mjs';"
              "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>process.stdout.write(JSON.stringify(classifyLiveness(JSON.parse(s)))));")
    proc = subprocess.run([node_bin(), "--input-type=module", "-e", script], cwd=str(VENDOR), env=node_env(),
                          input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=60)
    if proc.returncode != 0:
        raise JdError(f"vendor classifyLiveness failed: {proc.stderr.strip()[:200]}")
    return json.loads(proc.stdout)


def tidy(text: str) -> str:
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def norm_for_match(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


# ---------------------------------------------------------------------------------------------
# Liveness
# ---------------------------------------------------------------------------------------------

def parse_iso(text: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def liveness(status: int, url: str, final_url: str, page_text: str, controls: list[str], postings: list[dict],
             now: datetime | None = None) -> dict[str, str]:
    now = now or datetime.now(timezone.utc)
    if status in (404, 410):
        return {"result": "expired", "code": "http_gone", "reason": f"HTTP {status}", "via": "stdlib"}
    for posting in postings:
        until = parse_iso(as_text(posting.get("validThrough"), 40))
        if until and until < now:
            return {"result": "expired", "code": "jsonld_valid_through_passed",
                    "reason": f"JSON-LD validThrough {until.date().isoformat()} is in the past", "via": "stdlib"}
    verdict = vendor_classify({"status": status, "requestedUrl": url, "finalUrl": final_url, "bodyText": page_text,
                               "applyControls": controls, "now": now.isoformat().replace("+00:00", "Z")})
    verdict = {k: str(verdict.get(k, "")) for k in ("result", "code", "reason")} | {"via": "vendor classifyLiveness"}
    if verdict["result"] == "uncertain" and verdict["code"] in ("no_apply_control", "insufficient_content") and postings:
        return {"result": "active", "code": "jsonld_jobposting_present",
                "reason": "page publishes a JobPosting with no closure signal (weak evidence, not employer-verified)",
                "via": "vendor classifyLiveness + JSON-LD"}
    return verdict


# ---------------------------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------------------------

def finding_digest(label: str, findings: dict) -> list[str]:
    """Human lines for what the guard saw. Empty list = nothing worth reading."""
    lines = []
    verdict = str(findings.get("verdict", ""))
    flagged = verdict.startswith("\u26a0") or "warning" in verdict.lower()
    if flagged:
        lines.append(f"{label}: guard verdict: {verdict}")
    for item in (findings.get("instruction_shaped") or [])[:5]:
        quote = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        lines.append(f"{label}: instruction-shaped text (quoted, kept, NOT an instruction): {quote[:200]}")
    if findings.get("mixed_script"):
        lines.append(f"{label}: mixed-script look-alike words: {json.dumps(findings['mixed_script'], ensure_ascii=False)[:200]}")
    tamper = (findings.get("invisible") or {}).get("tampering")
    if tamper:
        lines.append(f"{label}: invisible-character tampering: {json.dumps(tamper, ensure_ascii=False)[:200]}")
    if findings.get("tag_chars_removed"):
        lines.append(f"{label}: {findings['tag_chars_removed']} Unicode tag characters removed")
    return lines


def context_digest(findings: dict) -> str:
    """Hidden page furniture is on nearly every real page: counted, never listed as an anomaly."""
    hidden = len(findings.get("hidden_blocks") or [])
    urls = len(findings.get("hidden_urls") or [])
    return f"{hidden} hidden HTML blocks removed, {urls} URLs only in hidden content" if hidden or urls else ""


def run(url: str, ident: str, live: bool, data_dir: Path) -> int:
    if not ID_RE.fullmatch(ident):
        print("jd: --id must be 10 hex characters (the table id)", file=sys.stderr)
        return 2
    expected = lead_id(url)
    notes: list[str] = []
    if expected and expected != ident:
        notes.append(f"note: id {ident} differs from the id of this URL ({expected}); using the id you gave")

    himalayas = HIMALAYAS_RE.match(url.split("?")[0].split("#")[0])
    source = "page"
    fetch_url = url
    if himalayas:
        fetch_url = f"https://himalayas.app/jobs/api/companies/{himalayas.group(1)}/jobs/{himalayas.group(2)}"
        source = "himalayas-api"
    got = fetch(fetch_url, accept="application/json" if himalayas else "text/html,application/xhtml+xml,*/*;q=0.5")

    meta: dict[str, object] = {"id": ident, "url": url, "fetched_url": fetch_url, "final_url": got["final_url"],
                               "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "http_status": got["status"], "content_type": got["content_type"], "bytes": len(got["body"]),
                               "truncated": got["truncated"], "source": source, "notes": notes}
    out_txt, out_json = data_dir / f"{ident}.txt", data_dir / f"{ident}.guard.json"
    status = int(got["status"])
    exit_code = 0

    if status >= 400:
        meta["error"] = f"HTTP {status}"
        if live:
            if himalayas and status == 404:  # the API's 404 means "no record at this path", not a confirmed closure
                meta["liveness"] = {"result": "uncertain", "code": "himalayas_not_found", "via": "Himalayas posting API",
                                    "reason": "API has no record at this path"}
            else:
                meta["liveness"] = liveness(status, url, str(got["final_url"]), "", [], [])
        atomic_write(out_json, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
        print(f"jd: HTTP {status} for {fetch_url}, no text written (details in {out_json.relative_to(ROOT)})", file=sys.stderr)
        if live and meta["liveness"]["result"] == "expired":  # type: ignore[index]
            print(f"jd: liveness: expired ({meta['liveness']['reason']})")  # type: ignore[index]
            return 4
        if status in (403, 429):
            print("jd: the site refuses automated requests; open the posting in a browser if it still looks worth it", file=sys.stderr)
        return 1

    ctype = str(got["content_type"])
    if any(t in ctype for t in ("pdf", "image/", "octet-stream", "zip")):
        raise JdError(f"not a text page (content-type {ctype})")
    text_raw = decode(got["body"], ctype)

    sections: list[tuple[str, str]] = []
    guard_report: dict[str, object] = {}
    postings: list[dict] = []
    controls: list[str] = []
    page_text = ""

    if himalayas:
        try:
            doc = json.loads(text_raw)
            job = doc["job"]
        except (ValueError, KeyError, TypeError):
            raise JdError("the Himalayas posting API answered something that is not a job") from None
        facts = {"title": as_text(job.get("title"), 200), "company": as_text(job.get("companyName"), 120),
                 "location": as_text(job.get("locationRestrictions"), 300),
                 "timezones": as_text(job.get("timezoneRestrictions"), 100),
                 "employment_type": as_text(job.get("employmentType"), 60), "salary_posted":
                 " ".join(as_text(job.get(k), 30) for k in ("minSalary", "maxSalary", "currency") if job.get(k))}
        header = "\n".join(f"{k}: {v}" for k, v in facts.items() if v.strip())
        clean, findings = run_guard(str(job.get("description") or ""), "html")
        guard_report["description"] = findings
        sections.append(("posting facts (Himalayas API)", header))
        sections.append(("description", tidy(clean)))
        page_text = tidy(clean)
    else:
        mode = "text" if ("text/plain" in ctype or "json" in ctype) else None
        clean, findings = run_guard(text_raw, mode)
        guard_report["page"] = findings
        page_text = tidy(clean)
        postings = find_job_postings(text_raw) if mode is None else []
        controls = apply_controls(text_raw) if mode is None else []
        for posting in postings[:1]:
            facts = jsonld_facts(posting)
            header = "\n".join(f"{k}: {v}" for k, v in facts.items())
            desc = str(posting.get("description") or "")
            desc_clean = ""
            if desc.strip():
                prepared = html_to_text(html.unescape(desc)) if "<" in html.unescape(desc) else html.unescape(desc)
                desc_clean, dfind = run_guard(prepared, "text")
                guard_report["jsonld_description"] = dfind
                desc_clean = tidy(desc_clean)
                if norm_for_match(desc_clean)[:150] and norm_for_match(desc_clean)[:150] in norm_for_match(page_text):
                    desc_clean = ""  # the visible page already carries it
            sections.append(("JobPosting JSON-LD facts", header))
            if desc_clean:
                sections.append(("JobPosting JSON-LD description", desc_clean))
        sections.append(("page text", page_text))

    body_parts = []
    for label, content in sections:
        if not content.strip():
            continue
        clipped = content[:MAX_SECTION_CHARS]
        if len(content) > MAX_SECTION_CHARS:
            clipped += f"\n[truncated at {MAX_SECTION_CHARS} chars]"
        body_parts.append(f"=== {label} ===\n{clipped}")
    final_text = "\n\n".join(body_parts).strip() + "\n"
    if len(page_text) < 200 and not any(l.startswith("JobPosting JSON-LD description") for l, _ in sections):
        notes.append("the page text is almost empty: probably a script-rendered page, the JD may be missing")

    meta["guard"] = guard_report
    meta["jsonld_jobposting"] = bool(postings)
    meta["text_chars"] = len(final_text)
    meta["sha1"] = hashlib.sha1(final_text.encode("utf-8")).hexdigest()
    if live:
        if himalayas:
            meta["liveness"] = {"result": "active", "code": "himalayas_api_200", "via": "Himalayas posting API",
                                "reason": "the documented posting API still lists this job (publisher evidence only)"}
        else:
            meta["liveness"] = liveness(status, url, str(got["final_url"]), page_text, controls, postings)
        if meta["liveness"]["result"] == "expired":  # type: ignore[index]
            exit_code = 4

    atomic_write(out_txt, final_text)
    atomic_write(out_json, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

    print(f"jd: HTTP {status} {source}, {len(got['body'])} bytes{' (cut at 2 MB)' if got['truncated'] else ''}, "
          f"{len(final_text)} chars of text")
    print(f"jd: wrote {out_txt.relative_to(ROOT)}")
    print(f"jd: wrote {out_json.relative_to(ROOT)}")
    anomalies = [line for label, f in guard_report.items() for line in finding_digest(label, f)] + notes
    verdicts = {label: str(f.get("verdict", "")) for label, f in guard_report.items()}
    print("jd: guard: " + "; ".join(f"{k}: {v}" for k, v in verdicts.items()))
    if postings:
        print("jd: JSON-LD JobPosting found: " + ", ".join(f"{k}={v[:60]}" for k, v in jsonld_facts(postings[0]).items()))
    print("jd: anomalies: none" if not anomalies else f"jd: anomalies: {len(anomalies)}")
    for line in anomalies:
        print(f"  - {line}")
    context = [f"{label}: {c}" for label, f in guard_report.items() for c in [context_digest(f)] if c]
    if context:
        print("jd: guard context (not anomalies): " + "; ".join(context))
    if live:
        v = meta["liveness"]  # type: ignore[assignment]
        print(f"jd: liveness: {v['result']} ({v['code']}) via {v['via']}: {v['reason']}")  # type: ignore[index]
    return exit_code


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("--id", required=True, help="table id of the lead (10 hex)")
    ap.add_argument("--live", action="store_true", help="also print a liveness verdict from the fetched page")
    ap.add_argument("--data-dir", default=str(JD_DIR), help="output directory (default data/jd)")
    args = ap.parse_args(argv)
    try:
        return run(args.url, args.id, args.live, Path(args.data_dir))
    except JdError as exc:
        print(f"jd: {exc}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired:
        print("jd: a vendor helper timed out", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
