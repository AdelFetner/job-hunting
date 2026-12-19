"""Smoke test of the dashboard: serves the built app on fixtures, drives it in a real browser, takes screenshots.

Run `npm run build` first, then from `job-hunting/dashboard/`:

    python scripts/smoke.py                 # port 4310, or SMOKE_PORT
    python scripts/smoke.py --port 4311

It builds a temporary data folder (Sheet fixtures, send log, scan log, one running wave, a config with a fake
token), starts `next start` on 127.0.0.1 with DASHBOARD_FIXTURES, JOBS_DATA_DIR and JOBS_CONFIG pointing at it,
and checks, in this order:

  1. the layout at 1440x900, 1280x720 and 1024x640 (no page scroll, no text running out of its box, a scroll
     inside the panels with long content, a header that stays while the offers scroll, AA contrast of every text,
     the type scale and the font really loaded with a plain zero, the roles of the offers not cut), at 768x1024
     (two columns) and at 390x844 and 360x740 (one column, no sideways scroll, the order of the zones);
  2. the zones with the fixture data, the hostile offer text, the filters (mouse and keyboard) and the focus ring;
  3. events appended while the page is open show up without a reload;
  4. the field of the status in its levels (watch, go with sending off, go with sending on, stop, and the breaker
     tripped with sending on) in both themes: its color, its shape, the Sending state beside it and the AA contrast of every text on it;
  5. the states: a wave of unknown size, the breaker with paused hosts, the Sheet down (the last data and the note)
     and a fresh install (everything empty);
  6. the gate of `src/proxy.ts`, over raw HTTP on the same server: a foreign Host gets 421 on the page and both routes,
     every route answers 405 with Allow to POST, PUT, PATCH and DELETE, OPTIONS gets 204 without CORS headers, the four
     security headers are on every response (the stream included), the stream still delivers a new event live, and the
     names in DASHBOARD_ALLOWED_HOSTS (set to a smoke-only name) are accepted.

Screenshots go to `smoke-out/` (git-ignored). The script stops the server it started and never touches the real
Sheet, the real data folder or ~/.job-hunting. Exit code 0 only when every check passes.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

DASHBOARD = Path(__file__).resolve().parent.parent
OUT = DASHBOARD / "smoke-out"
NEXT_BIN = DASHBOARD / "node_modules" / "next" / "dist" / "bin" / "next"
FAKE_TOKEN = "SMOKE-TOKEN-" + "q7Zk" * 12
SHEET_URL = "https://docs.google.com/spreadsheets/d/SMOKE1234/edit"
QUEUE_GID, CONTROL_GID = 111, 222  # the tabs' gids in the config, so the links land on the tab and the row
XSS_COMPANY = '<img src=x onerror="window.__xss=1">Brightwell'
XSS_TITLE = "<script>window.__xss=1</script>Platform Engineer"
LONG_WORD = "Supercalifragilistic" * 8
WARNING = "serving fixtures, not live data"
BEST_ROWS = 25  # the state keeps this many open offers
SHEET_TTL_SECONDS = 20  # how long the service keeps a Sheet read before it asks again

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok or not detail else ': ' + detail}")
    if not ok:
        failures.append(name)


def iso_local(moment: datetime) -> str:
    """Time with zone, as events.py and the scan log write it."""
    return moment.astimezone().replace(microsecond=0).isoformat()


def naive_local(moment: datetime) -> str:
    """Time without zone, as the send log writes it."""
    return moment.astimezone().replace(microsecond=0, tzinfo=None).isoformat()


def job(
    company: str,
    title: str,
    tier: str,
    score: str,
    status: str = "triaged",
    url: str | None = None,
    rank: str = "",
    location: str = "Remote, LATAM",
    ident: str | None = None,
) -> dict:
    ident = ident or hashlib.sha1(f"{company}{title}".encode()).hexdigest()[:10]
    days_ago = int(hashlib.sha1(ident.encode()).hexdigest(), 16) % 26 + 1  # real postings are a day to a few weeks old
    return {
        "id": ident,
        "tier": tier,
        "rank": rank or str(round(float(score or 0) * 20)),
        "url": f"https://boards.example.test/{ident}" if url is None else url,
        "company": company,
        "title": title,
        "location": location,
        "status": status,
        "score": score,
        "decision": "",
        "posted": (datetime.now().astimezone().date() - timedelta(days=days_ago)).isoformat(),
        "notes": "",
    }


# What real postings look like: titles of 15 to 45 characters, locations that list countries and a way of working.
TITLES = [
    "Backend Engineer",
    "Senior Backend Engineer",
    "Staff Software Engineer",
    "Full-Stack Developer",
    "Senior Full-Stack TypeScript Engineer",
    "Platform Engineer",
    "Site Reliability Engineer",
    "Frontend Engineer (React)",
    "Senior Frontend Developer",
    "Software Engineer, Payments",
    "Data Platform Engineer",
    "Senior Staff Engineer, Developer Productivity",
    "Engineering Manager",
    "Machine Learning Engineer",
    "Mobile Engineer (React Native)",
    "Solutions Engineer",
    "Developer Advocate",
    "Node.js Backend Developer",
    "Cloud Infrastructure Engineer",
    "QA Automation Engineer",
    "Tech Lead, Growth Engineering",
    "Senior Software Engineer",
]
LOCATIONS = [
    "Remote, LATAM",
    "Brazil, Argentina - Remote",
    "Latin America, Remote (USA)",
    "Buenos Aires, Argentina (Hybrid)",
    "Remote (Worldwide)",
    "Mexico, Colombia, Remote",
    "Uruguay - Remote",
    "Spain, Portugal, Remote EU",
]
COMPANIES = [
    "Northwind Labs",
    "Brightwell",
    "Tidewater Systems",
    "Quillbase",
    "Ferrovia",
    "Lumen Works",
    "Corvid Analytics",
    "Halcyon Pay",
    "Mapleleaf Cloud",
    "Orbital Freight",
    "Cedar and Pine",
    "Redwood Robotics",
    "Paloma Health",
    "Sable Security",
    "Kestrel Data",
    "Marigold Mobility",
    "Basalt Games",
    "Fernhill Energy",
    "Juniper Ledger",
    "Alder Logistics",
]


def build_jobs() -> list[dict]:
    picked = [
        job(XSS_COMPANY, XSS_TITLE, "top", "4.9", location="Brazil, Argentina - Remote"),
        job("Globex", "Backend Engineer", "top", "4.6", location="Latin America, Remote (USA)"),
        job("Initech", "Staff Software Engineer, Billing Platform", "top", "4.4"),
        job("Hooli", "Senior Platform Engineer", "high", "4.3", location="Buenos Aires, Argentina (Hybrid)"),
        job("Umbrella Labs", "Principal Engineer " + LONG_WORD, "high", "4.2", location="Remote (Worldwide)"),
        job("Soylent", "Developer Experience Engineer", "high", "4.1", url="javascript:window.__xss=1", location="Brazil, Argentina - Remote"),
        job("Wayne Enterprises", "Senior Backend Engineer", "high", "4.0", location="Mexico, Colombia, Remote"),
        job("Stark Industries", "Platform Engineer", "high", "3.9"),
        job("Cyberdyne", "Site Reliability Engineer", "high", "3.7", location="Latin America, Remote (USA)"),
        job("Lira Development", "Full-stack developer", "mid", "3.8", location="Uruguay - Remote"),  # the best mid offer
        job("Tyrell Corporation", "Staff Engineer", "mid", "3.3", location="Spain, Portugal, Remote EU"),
        job("Pied Piper", "Founding Engineer", "top", "5.0", status="applied", ident="c3d49a77e2"),  # closed: never listed; sent today, so Recent names it
        job("Aperture Science", "Test Engineer", "ignore", "5.0"),  # ignored: never listed
        job("Found Co", "Unscored Engineer", "low", "", status="found"),  # a low offer the 25 rows never reach
    ]
    rng = random.Random(7)
    tiers = ["mid"] * 450 + ["low"] * 398 + ["ignore"] * 260
    rng.shuffle(tiers)
    filler = []
    for index, tier in enumerate(tiers):
        status = "validated" if index % 61 == 0 and tier in ("high", "mid") else "triaged"
        filler.append(
            job(
                rng.choice(COMPANIES),
                rng.choice(TITLES),
                tier,
                str(round(1.0 + (index % 15) / 10, 1)),
                status=status,
                location=rng.choice(LOCATIONS),
                ident=f"fill{index:04d}",
            )
        )
    return picked + filler


def write_control(sheet: Path, enabled: str = "no") -> None:
    control = {"enabled": enabled, "cap_low": "25", "cap_mid": "15", "per_hour": "6", "window": "09:00 a 20:00", "wave": "", "wave_n": ""}
    (sheet / "control.json").write_text(json.dumps({"ok": True, "control": control}), encoding="utf-8")


def build_fixtures(root: Path) -> dict:
    """Writes every file the app reads under `root`; returns what the page is expected to show."""
    now = datetime.now().astimezone()
    sheet, data, runs, send = root / "sheet", root / "data", root / "data" / "runs", root / "data" / "send"
    for folder in (sheet, runs, send):
        folder.mkdir(parents=True, exist_ok=True)

    jobs = build_jobs()
    queue = [
        {
            "ts": iso_local(now - timedelta(hours=4)),
            "id": "9c8b7a6f5e",
            "company": "Left Alone Co",
            "title": "Left Alone Role",
            "url": "https://boards.example.test/left/1",
            "reason": "eligibility unclear",
            "detail": "",
            "options": "",
            "decision": " Ignore ",  # a recognised word, written loosely: the case is closed
        },
        {
            "ts": iso_local(now - timedelta(hours=3)),
            "id": "a1b2c3d4e5",
            "company": "Brightwell",
            "title": "Senior Platform Engineer",
            "url": "https://boards.example.test/brightwell/1",
            "reason": "unknown required field",
            "detail": "Field: Why do you want to work at Brightwell? <b>not bold</b>",
            "options": "",
            "decision": "",
        },
        {
            "ts": iso_local(now - timedelta(hours=2)),
            "id": "f6a7b8c9d0",
            "company": "Beta Systems",
            "title": "Full Stack Engineer",
            "url": "https://boards.example.test/beta/7",
            "reason": "eligibility unclear",
            "detail": "Posting asks for work authorization in the US. " + LONG_WORD,
            "options": "",
            "decision": "",
        },
        {
            "ts": iso_local(now - timedelta(hours=1)),
            "id": "0e1f2a3b4c",
            "company": "Released Inc",
            "title": "Released Role",
            "url": "https://boards.example.test/released/1",
            "reason": "captcha",
            "detail": "",
            "options": "",
            "decision": "retry",
        },
        {
            "ts": iso_local(now - timedelta(minutes=22)),
            "id": "a77e1c0b19",
            "company": "Kestrel Data",
            "title": "Backend Engineer",
            "url": "https://boards.example.test/kestrel/1",
            "reason": "outcome unknown",
            "detail": "assisted: the person was not sure it went through",
            "options": "",
            "decision": "",
        },
    ]
    (sheet / "jobs.json").write_text(json.dumps({"ok": True, "jobs": jobs}), encoding="utf-8")
    (sheet / "queue.json").write_text(json.dumps({"ok": True, "queue": queue}), encoding="utf-8")
    write_control(sheet)
    (root / "jobs.json").write_text(
        json.dumps({"url": "https://script.google.com/macros/s/SMOKE/exec", "token": FAKE_TOKEN, "sheetUrl": SHEET_URL, "sheetTabs": {"queue": QUEUE_GID, "control": CONTROL_GID}}),
        encoding="utf-8",
    )

    # Four of them are long, as real send results are (a reason and a detail of a sentence): the log must show them whole.
    send_rows = [
        (58, "c428a028b1", "queued", "platform account", "wellfound requires an account to apply; sign in once on the sending computer and release the case from the queue"),
        (56, "d5e6f70812", "ignored", "closed", "the posting was removed from the board before the form could be opened, nothing was sent and the row is closed"),
        (54, "e1a2b3c4d5", "dry", "eligibility unclear", "the posting says candidates must be authorized to work in the United States and the profile does not say so"),
        (53, "0aa1bb2cc3", "dry", "dry run", "plan: 9 fills, 2 uploads (resume.pdf, letter.pdf), note yes, one open question about salary expectations"),
        (50, "8269487d0d", "dry", "dry run", "plan: 6 fills, 1 uploads, note yes"),
        (44, "9bf09eb68a", "dry", "eligibility unclear", "possible unsupported region"),
        (31, "f464cd02e1", "queued", "captcha", "challenge on submit"),
        (22, "a77e1c0b19", "unknown", "outcome unknown", "assisted: the person was not sure it went through"),
        (12, "c3d49a77e2", "sent", "", ""),
    ]
    (send / "log.jsonl").write_text(
        "".join(
            json.dumps({"ts": naive_local(now - timedelta(minutes=minutes)), "id": ident, "kind": kind, "reason": reason, "detail": detail}) + "\n"
            for minutes, ident, kind, reason, detail in send_rows
        ),
        encoding="utf-8",
    )
    write_send_state(send / "state.json", [("jobs.lever.co", 600)], tripped=False)
    scan = {
        "at": iso_local(now - timedelta(hours=20)),
        "dry_run": False,
        "company": "",
        "node_exit": 0,
        "note": "",
        "receipt": {"found": 7269, "added": 1000, "errors": []},
    }
    (data / "scan-runs.jsonl").write_text(json.dumps(scan) + "\n", encoding="utf-8")

    run_id = now.strftime("%Y-%m-%d") + "-triage-1"
    run = runs / run_id
    run.mkdir(parents=True, exist_ok=True)
    write_run(run, now, done=14, updated=now - timedelta(minutes=2), started=now - timedelta(minutes=80))
    lines = [{"ts": iso_local(now - timedelta(minutes=80)), "kind": "start", "done": None, "ok": None, "fail": None, "status": None, "note": "triage the top tier"}]
    for done in range(6, 15):  # one event per batch, so the log holds twenty events with the nine sends, the start and the scan
        lines.append({"ts": iso_local(now - timedelta(minutes=2 + (14 - done) * 2)), "kind": "progress", "done": done, "ok": done, "fail": 0, "status": None, "note": None})
    (run / "events.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")

    funnel = {"found": 0, "triaged": 0, "validated": 0, "applied": 0}
    tiers = {"top": 0, "high": 0, "mid": 0, "low": 0}
    for row in jobs:
        if row["status"] in funnel:
            funnel[row["status"]] += 1
        if row["tier"] in tiers:
            tiers[row["tier"]] += 1
    funnel["ignored"] = sum(1 for row in jobs if row["tier"] == "ignore")
    return {"funnel": funnel, "tiers": tiers, "run": run, "run_id": run_id, "send_log": send / "log.jsonl", "root": root}


def write_send_state(path: Path, hosts: list[tuple[str, int]], tripped: bool) -> None:
    """state.json of the sender: hosts paused for so many more seconds, and the breaker."""
    now = time.time()
    path.write_text(
        json.dumps(
            {
                "hosts": {host: {"last": now, "paused_until": now + seconds} for host, seconds in hosts},
                "breaker": {"fails": 5 if tripped else 2, "tripped": tripped},
            }
        ),
        encoding="utf-8",
    )


def write_run(run: Path, now: datetime, done: int, updated: datetime, started: datetime | None = None, total: int = 27) -> None:
    """meta.json the way events.py replaces it: whole file, then rename."""
    meta_path = run / "meta.json"
    previous = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta = {
        "id": run.name,
        "type": "triage",
        "started": previous.get("started") or iso_local(started or now),
        "total": total,
        "status": "running",
        "done": done,
        "ok": done,
        "fail": 0,
        "updated": iso_local(updated),
        "note": f"batch {done} of {total}",
    }
    scratch = run / "meta.json.tmp"
    scratch.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(scratch, meta_path)


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def fetch(url: str, timeout: float = 10) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def api_state(base: str) -> dict:
    return json.loads(fetch(base + "/api/state")[1])


SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "content-security-policy": "frame-ancestors 'none'",
}
ALLOW = "GET, HEAD, OPTIONS"
EXTRA_HOST = "phone.smoke.example"  # DASHBOARD_ALLOWED_HOSTS of the smoke server (unverified phone access, only a name here)
PATHS = ("/", "/api/state", "/api/events")


def raw(port: int, method: str, path: str, host: str | None = None) -> tuple[int, dict[str, str], str]:
    """One request with the Host header of our choosing (urllib cannot send a foreign one). Headers come back lower-cased.
    Never use it on the stream: it reads the body to the end."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, headers={} if host is None else {"Host": host})
        response = conn.getresponse()
        headers = {name.lower(): value for name, value in response.getheaders()}
        body = response.read().decode("utf-8", "replace") if method != "HEAD" else ""
        return response.status, headers, body
    finally:
        conn.close()


def missing_security(headers: dict[str, str]) -> list[str]:
    return [name for name, value in SECURITY_HEADERS.items() if headers.get(name) != value]


def start_server(port: int, root: Path, log: Path) -> subprocess.Popen:
    node = shutil.which("node")
    if node is None:
        sys.exit("node is not on PATH")
    env = dict(
        os.environ,
        DASHBOARD_FIXTURES=str(root / "sheet"),
        JOBS_DATA_DIR=str(root / "data"),
        JOBS_CONFIG=str(root / "jobs.json"),
        DASHBOARD_ALLOWED_HOSTS=EXTRA_HOST,
        NEXT_TELEMETRY_DISABLED="1",
    )
    out = open(log, "wb")
    server = subprocess.Popen(
        [node, str(NEXT_BIN), "start", "-H", "127.0.0.1", "-p", str(port)], cwd=DASHBOARD, env=env, stdout=out, stderr=subprocess.STDOUT
    )
    deadline = time.time() + 60
    while time.time() < deadline:
        if server.poll() is not None:
            sys.exit(f"next start exited early (code {server.returncode}); build first with `npm run build`:\n{log.read_text(errors='replace')[-1500:]}")
        try:
            if fetch(f"http://127.0.0.1:{port}/api/state", timeout=5)[0] == 200:
                return server
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.5)
    stop_server(server)
    sys.exit("the server did not answer in 60 seconds")


def stop_server(server: subprocess.Popen) -> None:
    """Stops only the server this script started (and its children)."""
    if server.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(server.pid), "/T", "/F"], capture_output=True)
    else:
        server.terminate()
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()


def text_of(page: Page, selector: str) -> str:
    return " ".join(page.locator(selector).inner_text().split())


def wait_live(page: Page) -> None:
    page.wait_for_function("document.querySelector('.connection')?.textContent === 'live'", timeout=15000)


def open_page(browser, url: str, width: int, height: int, scheme: str, reduced_motion: bool = False, timezone_id: str | None = None):
    context = browser.new_context(
        viewport={"width": width, "height": height},
        color_scheme=scheme,
        reduced_motion="reduce" if reduced_motion else "no-preference",
        timezone_id=timezone_id,
    )
    page = context.new_page()
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(f"pageerror: {error}"))
    page.on("console", lambda message: problems.append(f"console {message.type}: {message.text}") if message.type in ("error", "warning") else None)
    page.goto(url, wait_until="networkidle")
    wait_live(page)
    return context, page, problems


# ---- measurements made in the page ----

# Page scroll: the whole screen must fit the window.
FIT_JS = "({ sh: document.documentElement.scrollHeight, ih: window.innerHeight, sw: document.documentElement.scrollWidth, iw: window.innerWidth })"

# Text that runs out of its box: an element whose content is wider than it is, unless it scrolls on purpose or ends in an ellipsis.
OVERFLOW_JS = """() => {
  const bad = [];
  for (const el of document.querySelectorAll('.app *')) {
    const style = getComputedStyle(el);
    if (style.display === 'inline' || style.display === 'contents' || style.display === 'none') continue;
    const box = el.getBoundingClientRect();
    const head = el.closest('thead');
    if (box.width <= 2 || box.height <= 2 || (head && head.getBoundingClientRect().width <= 2)) continue; // visually hidden (the header row of the phone list)
    if (el.scrollWidth > el.clientWidth + 1 && !['auto', 'scroll'].includes(style.overflowX) && style.textOverflow !== 'ellipsis') {
      bad.push(`${el.tagName.toLowerCase()}.${el.className} scrollWidth ${el.scrollWidth} > ${el.clientWidth}: ${(el.textContent || '').trim().slice(0, 40)}`);
    }
    if (box.right > window.innerWidth + 1) bad.push(`${el.tagName.toLowerCase()}.${el.className} right edge ${Math.round(box.right)} > ${window.innerWidth}`);
  }
  return bad.slice(0, 8);
}"""

# Panels: what does not fit must scroll inside the panel's body, never be cut off by the panel.
PANELS_JS = """() => {
  const out = { clipped: [], bodies: {} };
  for (const panel of document.querySelectorAll('.panel')) {
    if (panel.scrollHeight > panel.clientHeight + 1) out.clipped.push(panel.className + ' ' + panel.scrollHeight + ' > ' + panel.clientHeight);
    const body = panel.querySelector('.panel-body');
    if (body) {
      const style = getComputedStyle(body);
      const zone = ['panel-needs', 'panel-sending', 'panel-wave', 'panel-offers', 'panel-recent'].find((name) => panel.classList.contains(name));
      out.bodies[zone] = { scrolls: body.scrollHeight > body.clientHeight + 1, overflowY: style.overflowY, minHeight: style.minHeight, height: Math.round(body.clientHeight) };
    }
  }
  const column = document.querySelector('.column-a');
  out.columnScrolls = column ? column.scrollHeight > column.clientHeight + 1 : false;
  const needs = document.querySelector('.panel-needs');
  out.needsHeight = needs ? Math.round(needs.getBoundingClientRect().height) : 0;
  return out;
}"""

# The text of every element against the background it sits on (the nearest opaque one), WCAG ratio.
CONTRAST_JS = """() => {
  const parse = (value) => {
    let m = value.match(/rgba?\\(([^)]+)\\)/);
    if (m) { const p = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; }
    m = value.match(/color\\(srgb ([^)]+)\\)/);
    if (m) { const p = m[1].split(/[ \\/]+/).map(Number); return { r: p[0] * 255, g: p[1] * 255, b: p[2] * 255, a: p.length > 3 ? p[3] : 1 }; }
    return null;
  };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const backgroundOf = (el) => { for (let n = el; n; n = n.parentElement) { const c = parse(getComputedStyle(n).backgroundColor); if (c && c.a > 0.99) return c; } return parse(getComputedStyle(document.body).backgroundColor); };
  const hex = (c) => '#' + [c.r, c.g, c.b].map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
  const pairs = {};
  const low = [];
  for (const el of document.querySelectorAll('.app *')) {
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim() !== '');
    if (!own) continue;
    const box = el.getBoundingClientRect();
    if (box.width <= 2 || box.height <= 2) continue;
    const style = getComputedStyle(el);
    const fg = parse(style.color), bg = backgroundOf(el);
    if (!fg || !bg) continue;
    const size = parseFloat(style.fontSize), bold = parseInt(style.fontWeight, 10) >= 700;
    const need = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const r = ratio(fg, bg);
    const key = hex(fg) + ' on ' + hex(bg);
    if (!pairs[key] || pairs[key].ratio > r) pairs[key] = { ratio: Math.round(r * 100) / 100, need, sample: (el.textContent || '').trim().slice(0, 28) };
    if (r < need) low.push(`${key} ${r.toFixed(2)} < ${need}: ${(el.textContent || '').trim().slice(0, 30)}`);
  }
  return { pairs, low: low.slice(0, 8) };
}"""

# Keyboard: every link, button and disclosure in the order the page reads, each with a visible ring.
FOCUS_JS = """() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const style = getComputedStyle(el);
  const all = [...document.querySelectorAll('a[href], button, summary')];
  return { index: all.indexOf(el), total: all.length, ring: style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) >= 2, label: (el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 30) };
}"""

# The offers: how many roles are cut (by an ellipsis of the data or by the cell) and how many lines each one takes.
ROLES_JS = """() => {
  const rows = [...document.querySelectorAll('.offers tbody tr:not(.group)')];
  let cut = 0, overTwo = 0;
  let longest = 0;
  for (const row of rows) {
    const title = row.querySelector('.job-title');
    const where = row.querySelector('.where');
    const clipped = title.textContent.trim().endsWith('\u2026');
    const overflow = title.scrollWidth > title.clientWidth + 1 || (where !== null && where.scrollWidth > where.clientWidth + 1);
    const lines = Math.round(title.getBoundingClientRect().height / parseFloat(getComputedStyle(title).lineHeight));
    longest = Math.max(longest, lines);
    if (clipped || overflow) cut += 1;
    if (lines > 2) overTwo += 1;
  }
  const limit = document.querySelector('.panel-offers .panel-body').getBoundingClientRect().bottom;
  const sorted = rows.map((row) => Math.round(row.getBoundingClientRect().height)).sort((a, b) => a - b);
  return {
    rows: rows.length, cut, overTwo, longest,
    visible: rows.filter((row) => row.getBoundingClientRect().bottom <= limit + 0.5).length,
    median: sorted[Math.floor(sorted.length / 2)],
  };
}"""

# The type scale: the size and weight of the roles, and every size the text of the screen uses.
TYPE_JS = """() => {
  const sizes = {};
  for (const el of document.querySelectorAll('.app *')) {
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim() !== '')) continue;
    const box = el.getBoundingClientRect();
    if (box.width <= 2 || box.height <= 2) continue;
    const size = getComputedStyle(el).fontSize;
    sizes[size] = (sizes[size] || 0) + 1;
  }
  const role = (selector) => { const style = getComputedStyle(document.querySelector(selector)); return [parseFloat(style.fontSize), parseInt(style.fontWeight, 10)]; };
  const biggestIn = (selector) => Math.max(...[...document.querySelector(selector).querySelectorAll('*')].filter((e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim() !== '')).map((e) => parseFloat(getComputedStyle(e).fontSize)));
  return {
    sizes,
    sentence: role('h1.sentence'), title: role('.panel-offers h2'), figure: role('.cell dd'), company: role('.offers td.c-company'),
    role: role('.offers .job-title'), meta: role('.cell dt'), stateWord: role('.state-word'), needsFigure: role('.panel-needs .figure'), waveFigure: role('.panel-wave .figure'),
    biggestSending: biggestIn('.panel-sending'), biggestNeeds: biggestIn('.panel-needs'),
  };
}"""

# The font: Chivo really loaded (not the fallback), with a plain zero (nothing in the middle of a drawn 0) and ten digits of one width.
FONT_JS = """async () => {
  await Promise.all([400, 600, 700].map((weight) => document.fonts.load(weight + ' 16px Chivo')));
  const loaded = [...document.fonts].filter((face) => face.family.replace(/"/g, '') === 'Chivo' && face.status === 'loaded').map((face) => face.weight);
  const context = document.createElement('canvas').getContext('2d');
  const sample = 'Sending is off. Triage wave running 0123456789';
  context.font = '700 36px Chivo, monospace';
  const withChivo = context.measureText(sample).width;
  context.font = '700 36px monospace';
  const fallback = context.measureText(sample).width;
  const canvas = document.createElement('canvas');
  canvas.width = 200;
  canvas.height = 200;
  const draw = canvas.getContext('2d');
  draw.font = '700 150px Chivo';
  draw.textAlign = 'center';
  draw.textBaseline = 'middle';
  draw.fillText('0', 100, 100);
  const pixels = draw.getImageData(92, 92, 16, 16).data;
  let centerInk = 0;
  for (let i = 3; i < pixels.length; i += 4) centerInk += pixels[i];
  context.font = '400 30px Chivo';
  const widths = [...new Set([...'0123456789'].map((digit) => Math.round(context.measureText(digit).width * 100) / 100))];
  return { loaded, used: getComputedStyle(document.body).fontFamily, differsFromFallback: Math.abs(withChivo - fallback) > 1, centerInk, digitWidths: widths };
}"""


def fits(page: Page, label: str, vertical: bool = True) -> None:
    m = page.evaluate(FIT_JS)
    if vertical:
        check(f"{label}: no page scroll", m["sh"] <= m["ih"], f"scrollHeight {m['sh']} > innerHeight {m['ih']}")
    check(f"{label}: no sideways scroll", m["sw"] <= m["iw"], f"scrollWidth {m['sw']} > innerWidth {m['iw']}")
    spill = page.evaluate(OVERFLOW_JS)
    check(f"{label}: no text runs out of its box", not spill, "; ".join(spill))


def panels(page: Page, label: str) -> dict:
    result = page.evaluate(PANELS_JS)
    check(f"{label}: no panel cuts off what it holds", not result["clipped"], "; ".join(result["clipped"]))
    check(f"{label}: panel bodies scroll on their own", all(b["overflowY"] == "auto" for b in result["bodies"].values()), json.dumps(result["bodies"]))
    return result


def contrast(page: Page, label: str, report: dict) -> None:
    result = page.evaluate(CONTRAST_JS)
    check(f"{label}: every text reaches AA contrast (4.5, or 3 for large text)", not result["low"], "; ".join(result["low"]))
    report.update(result["pairs"])


def scale_floor(page: Page, label: str) -> None:
    """The floors of the brief above a phone: the sentence 32 px or more, the figures of the strip and the word of Sending 28 px or more."""
    if page.evaluate("window.innerWidth") < 700:
        return
    sizes = page.evaluate(
        """() => ({ sentence: parseFloat(getComputedStyle(document.querySelector('h1.sentence')).fontSize), figure: parseFloat(getComputedStyle(document.querySelector('.cell dd')).fontSize), state: parseFloat(getComputedStyle(document.querySelector('.state-word')).fontSize) })"""
    )
    check(f"{label}: the scale keeps the floors of the brief (sentence 32, strip figures and the state of Sending 28)", sizes["sentence"] >= 32 and sizes["figure"] >= 28 and sizes["state"] >= 28, str(sizes))


def screenshot(page: Page, name: str, full: bool = False) -> None:
    page.screenshot(path=str(OUT / name), full_page=full)


# ---- the checks ----


def run_checks(port: int, root: Path, expected: dict, log: Path) -> None:
    base = f"http://127.0.0.1:{port}"
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.png"):
        old.unlink()  # the folder only holds this run

    # The page and the API both ran. The service warns once when it is created, so the count says how many instances exist.
    status, html = fetch(base + "/")
    state_status, state_body = fetch(base + "/api/state")
    check("page and /api/state answer 200", status == 200 and state_status == 200, f"{status}, {state_status}")
    check("no token in the HTML or in /api/state", FAKE_TOKEN not in html and FAKE_TOKEN not in state_body)
    check("offer text is escaped in the served HTML", "&lt;script&gt;window.__xss=1" in html and "<script>window.__xss" not in html)
    check("no long or medium dash in the served HTML", "\u2014" not in html and "\u2013" not in html)
    warnings = log.read_text(errors="replace").count(WARNING)
    print(f"note fixtures warning printed {warnings} time(s) after the page and /api/state ran (1 = one shared service, 2 = one per route)")
    state = json.loads(state_body)
    check("the state holds 25 best offers", len(state["best"]) == BEST_ROWS, str(len(state["best"])))

    pairs_light: dict = {}
    pairs_dark: dict = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            layouts(browser, base, pairs_light, pairs_dark)
            main_page(browser, base, state, expected)
            filters(browser, base, state)
            keyboard(browser, base)
            zones_elsewhere(browser, base)
            live_updates(browser, base, root, expected)
            levels(browser, base, root, pairs_light, pairs_dark)
            states(browser, base, root, expected)
        finally:
            browser.close()
    print("\ncontrast pairs measured in the browser (light, then dark): foreground on background, lowest ratio found")
    for name, pairs in (("light", pairs_light), ("dark", pairs_dark)):
        for key, value in sorted(pairs.items(), key=lambda item: item[1]["ratio"]):
            print(f"  {name:5s} {key}  {value['ratio']:5.2f}  (needs {value['need']})  e.g. {value['sample']!r}")


def layouts(browser, base: str, pairs_light: dict, pairs_dark: dict) -> None:
    """The window is the page: no scroll of the page, text inside its box, scroll inside the panels."""
    for width, height, scheme in (
        (1440, 900, "light"),
        (1440, 900, "dark"),
        (1280, 720, "light"),
        (1280, 720, "dark"),
        (1024, 640, "light"),
        (1024, 640, "dark"),
        (1100, 640, "light"),  # the narrowest window with three columns, at the lowest height
        (1366, 768, "light"),
        (1920, 1080, "light"),
    ):
        label = f"{width}x{height} {scheme}"
        context, page, problems = open_page(browser, base + "/", width, height, scheme)
        scheme_ok = page.evaluate(f"matchMedia('(prefers-color-scheme: {scheme})').matches")
        check(f"{label}: color scheme applied", scheme_ok)
        fits(page, label)
        result = panels(page, label)
        check(f"{label}: Sending and Wave show every row", not result["bodies"]["panel-sending"]["scrolls"] and not result["bodies"]["panel-wave"]["scrolls"], json.dumps(result))
        needs_floor = min(380, height // 2)
        check(
            f"{label}: the left column scrolls on its own only once Needs you is down to its floor of {needs_floor} px",
            not result["columnScrolls"] or result["needsHeight"] <= needs_floor + 2,
            json.dumps(result),
        )
        # Each case carries its help (the words to write, the row link, what each word does), so three cases are taller
        # than the floor; the panel scrolls its own list. The first case shows whole at the top; in the lowest windows
        # (640 px) at least its cause, its words and its row link do.
        first_case = page.evaluate(
            """() => { const body = document.querySelector('.panel-needs .panel-body') || document.querySelector('.panel-needs');
                       const item = document.querySelector('.panel-needs li.case');
                       if (!body || !item || !item.querySelector('.choices') || !item.querySelector('.decide')) return null;
                       const b = body.getBoundingClientRect();
                       const shown = (el) => { const r = el.getBoundingClientRect(); return r.top >= b.top - 1 && r.bottom <= b.bottom + 1 && r.bottom <= innerHeight; };
                       return { whole: shown(item), core: ['.cause', '.choices', '.decide'].every((s) => shown(item.querySelector(s))),
                                item: Math.round(item.getBoundingClientRect().height), body: Math.round(b.height) }; }"""
        )
        shown = bool(first_case) and (first_case["whole"] if height >= 700 else first_case["core"])
        check(
            f"{label}: Needs you keeps at least {needs_floor} px (it is the answer of the screen) and shows the first case {'whole' if height >= 700 else 'with its cause, words and row link'} without scrolling",
            result["needsHeight"] >= needs_floor - 1 and shown,
            json.dumps({"needsHeight": result["needsHeight"], "firstCase": first_case}),
        )
        contrast(page, label, pairs_light if scheme == "light" else pairs_dark)
        scale_floor(page, label)
        if scheme == "light":
            offers_now = page.evaluate(ROLES_JS)
            print(f"note {label}: {offers_now['visible']} offer rows fully visible, median row {offers_now['median']} px")
        check(f"{label}: no console errors or hydration warnings", not problems, "; ".join(problems))
        if (width, height) in ((1280, 720), (1024, 640)):
            # Rows that never shrink must show all their rows; the offers and the log scroll inside their panels.
            check(f"{label}: the offers and the log scroll inside their panels", result["bodies"]["panel-offers"]["scrolls"] and result["bodies"]["panel-recent"]["scrolls"], json.dumps(result["bodies"]))
        # The log is the one place where the whole sentence is the content: a long event wraps, none is cut with an ellipsis.
        cut_events = page.evaluate("[...document.querySelectorAll('.recent .text')].filter((el) => el.scrollWidth > el.clientWidth + 1).length")
        wrapped = page.evaluate("[...document.querySelectorAll('.recent li')].filter((li) => li.getBoundingClientRect().height > 34).length")
        need_wrap = 1100 <= width <= 1440  # the long events of the fixture must actually wrap here, or the check proves nothing
        check(f"{label}: no event of the log is cut ({cut_events} cut, {wrapped} wrapped onto more lines)", cut_events == 0 and (wrapped >= 3 or not need_wrap), f"{cut_events} cut, {wrapped} wrapped")
        if (width, height) == (1440, 900):
            check(f"{label}: the offers (25 rows) scroll inside their panel", result["bodies"]["panel-offers"]["scrolls"], json.dumps(result["bodies"]))
            check(f"{label}: three columns", page.evaluate("getComputedStyle(document.querySelector('.board')).gridTemplateColumns.split(' ').length") == 3)
        if (width, height) == (1024, 640):
            check(f"{label}: two columns", page.evaluate("getComputedStyle(document.querySelector('.board')).gridTemplateColumns.split(' ').length") == 2)
        if (width, height, scheme) == (1440, 900, "light"):
            scale = page.evaluate(TYPE_JS)
            print(f"note type scale at {label}: sizes in use {json.dumps(scale['sizes'])}")
            check(f"{label}: the status sentence is 36 px at 700", scale["sentence"] == [36, 700], str(scale["sentence"]))
            check(f"{label}: panel titles are 18 px at 700", scale["title"] == [18, 700], str(scale["title"]))
            check(f"{label}: the figures of the strip are 30 px at 700", scale["figure"] == [30, 700], str(scale["figure"]))
            check(f"{label}: rows are 15 px (company at 600, role at 400) and meta 13 px", scale["role"] == [15, 400] and scale["company"] == [15, 600] and scale["meta"] == [13, 400], str(scale))
            check(f"{label}: nothing under 13 px and at most five sizes do the work", min(float(size[:-2]) for size in scale["sizes"]) >= 13 and len(scale["sizes"]) <= 5, json.dumps(scale["sizes"]))
            check(f"{label}: the figure that answers a panel is the biggest text of that panel (Sending the state, Needs you the count)", scale["stateWord"][0] >= scale["biggestSending"] and scale["needsFigure"][0] >= scale["biggestNeeds"], json.dumps(scale))
            font = page.evaluate(FONT_JS)
            check(f"{label}: Chivo loaded for real in 400, 600 and 700 (not the fallback)", sorted(font["loaded"]) == ["400", "600", "700"] and font["differsFromFallback"] and font["used"].startswith("Chivo"), json.dumps(font))
            check(f"{label}: the zero is plain (nothing in the middle of a drawn 0) and the ten digits are one width", font["centerInk"] == 0 and len(font["digitWidths"]) == 1, json.dumps(font))
            roles = page.evaluate(ROLES_JS)
            check(
                f"{label}: the role is whole in at least 90% of the rows ({roles['cut']} cut of {roles['rows']}) and takes two lines or fewer in at least 90%",
                roles["rows"] == BEST_ROWS and roles["cut"] <= BEST_ROWS * 0.1 and roles["overTwo"] <= BEST_ROWS * 0.1,
                json.dumps(roles),
            )
            check(f"{label}: a row of the offers is 40 to 52 px (median {roles['median']}) and at least 8 are fully visible ({roles['visible']})", 40 <= roles["median"] <= 52 and roles["visible"] >= 8, json.dumps(roles))
        screenshot(page, f"{width}x{height}-{scheme}.png")
        context.close()

    # The offers scroll under a header that stays.
    context, page, _ = open_page(browser, base + "/", 1280, 720, "light")
    body = page.locator(".panel-offers .panel-body")
    body.evaluate("el => { el.scrollTop = 300; }")
    moved = body.evaluate("el => el.scrollTop")
    head_gap = page.evaluate("document.querySelector('.offers th').getBoundingClientRect().top - document.querySelector('.panel-offers .panel-body').getBoundingClientRect().top")
    check("offers: the table scrolls inside its panel and the page does not", moved > 100 and page.evaluate("window.scrollY") == 0, f"scrollTop {moved}")
    check("offers: the header row stays at the top of the panel while the rows scroll", abs(head_gap) <= 1, f"{head_gap}px from the top")
    context.close()

    # A tablet: two columns and still no page scroll.
    context, page, _ = open_page(browser, base + "/", 768, 1024, "light")
    fits(page, "768x1024 light")
    panels(page, "768x1024 light")
    scale_floor(page, "768x1024 light")
    screenshot(page, "768x1024-light.png")
    context.close()

    # A phone: one column, the page scrolls, never sideways; the zones in their order.
    for width, height, scheme in ((390, 844, "light"), (390, 844, "dark"), (360, 740, "light")):
        label = f"{width}x{height} {scheme}"
        context, page, problems = open_page(browser, base + "/", width, height, scheme)
        fits(page, label, vertical=False)
        contrast(page, label, pairs_light if scheme == "light" else pairs_dark)
        tops = page.evaluate(
            """() => ['.field', '.panel-needs', '.panel-sending', '.panel-wave', '.strip', '.panel-offers', '.panel-recent'].map((s) => document.querySelector(s).getBoundingClientRect().top + window.scrollY)"""
        )
        check(f"{label}: one column in the order status, Needs you, Sending, Wave, numbers, Offers, Recent", tops == sorted(tops) and len(set(tops)) == len(tops), str(tops))
        check(f"{label}: the offers are rows of three lines, not a table that scrolls sideways", page.evaluate("getComputedStyle(document.querySelector('.offers tbody tr')).display") == "grid")
        check(f"{label}: no console errors or hydration warnings", not problems, "; ".join(problems))
        if width == 390:
            screenshot(page, f"{width}x{height}-{scheme}.png", full=True)
            page.locator(".panel-offers .filters button", has_text="High").click()
            fits(page, f"{label} (High view, no Tier column)", vertical=False)
            check(f"{label} (High view): each offer is two lines with no empty Tier slot", page.evaluate("getComputedStyle(document.querySelector('.offers tbody tr:not(.group)')).gridTemplateColumns.split(' ').length") == 3)
        context.close()


def zones(page: Page, state: dict) -> None:
    sentence = text_of(page, "h1.sentence")
    check("status sentence: the cases first, then sending and the wave", sentence == "3 cases need your decision in the queue tab. Sending is off. Triage wave running, 14 of 27 batches.", sentence)
    check(
        "the level of the sentence paints the field (watch) and the sentence has no color class of its own",
        "field-watch" in (page.locator(".field").get_attribute("class") or "") and page.locator("h1.sentence").get_attribute("class") == "sentence",
    )
    check("the sentence is the biggest text on the screen", page.evaluate(
        """() => { const sizes = [...document.querySelectorAll('.app *')].filter((e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())).map((e) => parseFloat(getComputedStyle(e).fontSize)); return parseFloat(getComputedStyle(document.querySelector('h1.sentence')).fontSize) >= Math.max(...sizes); }"""
    ))
    check("connection reads live", text_of(page, ".connection") == "live")
    field = text_of(page, ".field")
    check(
        "status field: product, scope, Updated and the way into the Sheet",
        "Job hunt ops" in field and "Sheet: Job hunting" in field and "Updated" in field and page.locator(".field a.sheet-link").get_attribute("href") == SHEET_URL and "Open in Sheet" in field,
        field,
    )
    check("the one action of the screen: a single Open in Sheet on the whole page, and no button that does anything", text_of(page, ".app").count("Open in Sheet") == 1 and page.locator("form, input, [type=submit]").count() == 0)

    numbers = text_of(page, ".strip")
    funnel, tiers, today = state["funnel"], state["tiers"], state["today"]
    wanted = [f"{label} {funnel[key]:,}" for key, label in (("found", "Found"), ("triaged", "Triaged"), ("validated", "Validated"), ("applied", "Applied"), ("ignored", "Ignored"))]
    wanted += [f"{label} {tiers[key]:,}" for key, label in (("top", "Top"), ("high", "High"), ("mid", "Mid"), ("low", "Low"))]
    check("the strip of numbers matches the fixtures (nine figures; what was sent today is in Sending)", all(part in numbers for part in wanted) and "today" not in numbers, f"{numbers} vs {wanted}")
    check(
        "the strip is bare figures on the page: no box, no fill, 44 to 80 px tall",
        page.evaluate("(() => { const s = getComputedStyle(document.querySelector('.strip')); return s.borderTopWidth === '0px' && s.backgroundColor === 'rgba(0, 0, 0, 0)'; })()") and 44 <= page.locator(".strip").bounding_box()["height"] <= 80,
        str(page.locator(".strip").bounding_box()),
    )

    cases = page.locator("section[aria-labelledby=needs-you-title] li.case")
    needs = text_of(page, "section[aria-labelledby=needs-you-title]")
    check("needs you: three open cases, the released one and the one left alone hidden", cases.count() == 3 and "Released" not in needs and "Left Alone" not in needs, needs)
    check("needs you: causes", "Unknown required field" in needs and "Eligibility unclear" in needs and "Outcome unknown" in needs)
    check("needs you: the count is a figure of its own, the biggest of the panel", "3 open" in needs and page.evaluate("parseFloat(getComputedStyle(document.querySelector('.panel-needs .figure')).fontSize)") == 30, needs)
    check("needs you: no button of its own (the one Open in Sheet is in the field)", page.locator("section[aria-labelledby=needs-you-title] a:has-text('Open in Sheet')").count() == 0 and page.locator("section[aria-labelledby=needs-you-title] button").count() == 0)
    check("needs you: the offer of a case is linked", (cases.first.locator(".what a").get_attribute("href") or "").startswith("https://boards.example.test/"))
    check("needs you: HTML in a detail shows as text", "<b>not bold</b>" in needs and page.locator("section[aria-labelledby=needs-you-title] b").count() == 0)
    clamp = page.evaluate("getComputedStyle(document.querySelector('.case .detail')).webkitLineClamp")
    check("needs you: a detail is cut to one line and keeps its full text in a title", clamp == "1" and "not bold" in (page.locator(".case .detail").first.get_attribute("title") or ""), str(clamp))
    first = text_of(page, "section[aria-labelledby=needs-you-title] li.case >> nth=0")
    check("needs you: a case says why it stopped and what to write in the decision column", "Write in the decision column:" in first and "answer: <your text>" in first and "manual" in first and "ignore" in first, first)
    decide = cases.first.locator(".decide a")
    check(
        "needs you: a case links to its row of the queue tab (gid from the config, the row counted as the tab does)",
        decide.get_attribute("href") == f"{SHEET_URL}#gid={QUEUE_GID}&range=I3" and text_of(page, "section[aria-labelledby=needs-you-title] li.case >> nth=0 >> .decide") == "Decide in the queue tab, row 3",
        str(decide.get_attribute("href")),
    )
    assisted = cases.nth(2)
    assisted_text = " ".join(assisted.inner_text().split())
    check(
        "needs you: an assisted send of unknown outcome warns that it may have gone out and offers went out or did not go out, never send as is or retry",
        "case-caution" in (assisted.get_attribute("class") or "")
        and "May have gone out" in assisted_text
        and "Check your email or the company's page" in assisted_text
        and assisted.locator(".choices code").all_inner_texts() == ["went out", "did not go out", "manual", "ignore"],
        assisted_text,
    )
    gap = page.locator(".panel-needs").bounding_box()["y"] - page.locator(".field").bounding_box()["height"]
    check("needs you is the first thing under the field", 0 <= gap <= 24, str(gap))

    sending = text_of(page, "section[aria-labelledby=sending-title]")
    check("sending: the state (Off) and its reason first, then today, caps, rate, window and failures in a row", all(part in sending for part in ("Off Only you turn it on, in the Sheet", "Caps 25 low, 15 mid per day", "Rate 6 per hour", "Window 09:00 to 20:00", "Failures 2 of 3 in a row")), sending)
    check("sending: no reminder while sending is off", page.locator(".panel-sending .reminder").count() == 0)
    check("sending: the last assisted send, its company and what came of it", "Last assisted Kestrel Data, unclear, it may have gone out" in sending, sending)
    check("sending: today's results from the send log, a zero dimmed", f"Sent {today['sent']} Queued {today['queued']} Ignored {today['ignored']} Unknown {today['unknown']}" in sending and page.locator(".today-cell dd.zero").count() == sum(1 for value in today.values() if value == 0), sending)
    check("sending: the paused host with its minutes", any(f"jobs.lever.co, {n} min left" in sending for n in (9, 10)), sending)

    wave = text_of(page, "section[aria-labelledby=wave-title]")
    check("wave: title and numbers in words", "Triage wave" in wave and "14 of 27 batches" in wave, wave)
    check("wave: started and last batch", "started" in wave and "last batch 2 min ago" in wave, wave)
    bar = page.locator("[role=progressbar]")
    check("wave: progress bar", bar.count() == 1 and bar.get_attribute("aria-valuenow") == "14" and bar.get_attribute("aria-valuemax") == "27")
    check("wave: the panel is compact (60 to 130 px)", 60 <= page.locator(".panel-wave").bounding_box()["height"] <= 130, str(page.locator(".panel-wave").bounding_box()))

    offers = page.locator(".offers tbody tr")
    best = text_of(page, "section[aria-labelledby=best-title]")
    check("best offers: 25 rows", offers.count() == BEST_ROWS, str(offers.count()))
    check("best offers: order and exclusions", best.index("Globex") < best.index("Lira Development") < best.index("Tyrell") and "Pied Piper" not in best and "Aperture" not in best)
    check("best offers: columns Company, Role and location, Posted, Tier, Rank", "Company Role and location Posted Tier Rank" in best, best[:90])
    check("best offers: hostile text is shown as text", XSS_TITLE in best and XSS_COMPANY in best)
    check("best offers: linked to the offer, unsafe address not linked", offers.nth(1).locator("a").get_attribute("href", timeout=2000).startswith("https://boards.example.test/") and offers.nth(5).locator("a").count() == 0)
    lira = " ".join(offers.filter(has_text="Lira Development").first.inner_text().split())
    check("best offers: the row reads company, role, where, age, tier, rank", re.fullmatch(r"Lira Development Full-stack developer Uruguay - Remote \d+(d|w|mo) Mid 76", lira) is not None, lira)
    check("best offers: showing 25 of 25", "Showing 25 of 25" in best, best[:120])
    check("best offers: the Tier column shows while the rows have different tiers", page.locator(".offers th.c-tier").count() == 1 and page.locator(".offers tbody td.c-tier").count() == BEST_ROWS and page.locator(".offers .group").count() == 0)
    check("best offers: the Age column shows while the postings differ in age", page.locator(".offers th.c-age").count() == 1 and page.locator(".offers tbody td.c-age").count() == BEST_ROWS)
    pill_rows = page.evaluate("[...document.querySelectorAll('.offers .pill')].map((p) => { const s = getComputedStyle(p); return [s.borderTopWidth, s.borderRadius]; })")
    check("best offers: a pill per row with an edge of its own, so it holds on white", all(width == "1px" for width, _ in pill_rows) and len(pill_rows) == BEST_ROWS, str(pill_rows[:2]))
    quiet = page.evaluate("getComputedStyle(document.querySelector('.offers tbody a')).textDecorationColor")
    offers.nth(1).hover()
    shown_on_hover = page.evaluate("getComputedStyle(document.querySelectorAll('.offers tbody a')[1]).textDecorationColor")
    check("best offers: the role link is a quiet line at rest and in the ink under the pointer", quiet != shown_on_hover and shown_on_hover == page.evaluate("getComputedStyle(document.querySelectorAll('.offers tbody a')[1]).color"), f"{quiet} then {shown_on_hover}")
    figures = page.evaluate(
        """() => ({ aligned: ['.cell dd', '.today-cell dd', '.kv dd', '.offers td.c-rank', '.recent time', '.updated', '.panel-wave .figure'].map((s) => getComputedStyle(document.querySelector(s)).fontVariantNumeric) })"""
    )
    check("figures: tabular where numbers line up", all("tabular-nums" in value for value in figures["aligned"]), str(figures))
    rank_align = page.evaluate("getComputedStyle(document.querySelector('.offers td.c-rank')).textAlign")
    check("best offers: the rank is a figure on the right edge at weight 700", rank_align == "right" and page.evaluate("getComputedStyle(document.querySelector('.offers td.c-rank')).fontWeight") == "700", rank_align)

    recent = text_of(page, "section[aria-labelledby=recent-title]")
    check(
        "recent: wave, scan and send events with times, a send named by its company when the Sheet knows the id",
        "Triage batch 14 of 27" in recent and "Scan finished: 7269 found, 1000 added" in recent and "Sent Pied Piper" in recent and "Unknown outcome for Kestrel Data" in recent and "Queued f464cd02e1" in recent,
        recent,
    )
    check("recent: the four dry runs in a row fold into one quiet line", "4 dry runs, nothing was sent. Show them" in recent and page.locator(".recent li.dry-fold").count() == 1 and "Dry run of" not in recent, recent)
    check("recent: twenty events in seventeen lines", page.locator(".recent li").count() == 17, str(page.locator(".recent li").count()))
    days = page.locator(".log .day").all_inner_texts()
    times = page.locator(".recent li time").all_inner_texts()
    check(
        "recent: a heading per day (Today, Yesterday or a date) and only the time in each line",
        len(days) >= 1 and all(day in ("Today", "Yesterday") or re.fullmatch(r"[A-Z][a-z]{2} \d{1,2}", day) for day in days) and len(times) == 17 and all(re.fullmatch(r"\d{2}:\d{2}", t) for t in times),
        f"{days} {times[:3]}",
    )
    check("recent: a one line event is 32 px", round(page.locator(".recent li").nth(1).bounding_box()["height"]) == 32)
    check("recent: the verb is in weight 600 and the id in grey", page.evaluate("getComputedStyle(document.querySelector('.recent .part-verb')).fontWeight") == "600" and page.locator(".recent .part-subject").count() >= 1)
    check("recent: at most one small mark per event", page.evaluate("[...document.querySelectorAll('.recent li')].every((li) => li.querySelectorAll('.mark-stop, .mark-watch').length <= 1)"))
    marks = page.evaluate("[...document.querySelectorAll('.recent .mark-stop, .recent .mark-watch')].map((m) => [m.className, getComputedStyle(m).clipPath])")
    check("recent: a stop is a square and a warning a triangle, so the level shows without the color", len(marks) >= 1 and all((cls.endswith("mark-stop") and clip == "none") or (cls.endswith("mark-watch") and clip.startswith("polygon")) for cls, clip in marks), str(marks))


def main_page(browser, base: str, state: dict, expected: dict) -> None:
    context, page, problems = open_page(browser, base + "/", 1440, 900, "light")
    zones(page, state)
    check("no script ran from offer text", page.evaluate("window.__xss === undefined") and page.locator("img[src='x']").count() == 0)
    check("1440x900 light: no console errors or hydration warnings (zones)", not problems, "; ".join(problems))
    context.close()


def filters(browser, base: str, state: dict) -> None:
    """The tier filter and the source filter, with the mouse; the state of the screen follows the counts."""
    context, page, _ = open_page(browser, base + "/", 1440, 900, "light")
    best = state["best"]
    by_tier = {tier: sum(1 for offer in best if offer["tier"] == tier) for tier in ("top", "high", "mid", "low")}

    def shown() -> str:
        return text_of(page, ".panel-offers .count")

    check("tier filter: starts on All, showing 25 of 25", shown() == f"Showing {len(best)} of {len(best)}" and page.locator(".panel-offers button[aria-pressed=true]").inner_text() == "All", shown())
    for tier, label in (("high", "High"), ("top", "Top"), ("mid", "Mid")):
        page.locator(".panel-offers .filters button", has_text=label).click()
        rows = page.locator(".offers tbody tr:not(.group)").count()
        wanted = f"Showing {by_tier[tier]} of {len(best)}"
        check(f"tier filter: {label} shows {by_tier[tier]} rows and says '{wanted}'", rows == by_tier[tier] and shown() == wanted, f"{rows} rows, {shown()}")
        check(
            f"tier filter: with only {label} rows the Tier column is gone and {label} is the heading of the group",
            page.locator(".offers th.c-tier").count() == 0 and page.locator(".offers .pill").count() == 0 and text_of(page, ".offers .group th") == f"{label} tier",
        )
        roles = page.evaluate(ROLES_JS)
        print(f"note {label} view: {roles['cut']} of {roles['rows']} roles cut, the longest takes {roles['longest']} lines")
        if tier == "high":
            screenshot(page, "filter-high.png")
    page.locator(".panel-offers .filters button", has_text="Low").click()
    empty = text_of(page, "section[aria-labelledby=best-title]")
    check(
        "tier filter: a tier with no offers says so, and how much the list holds, inside the panel",
        f"No offers in this tier. The list holds the {len(best)} best open offers." in empty and "Showing 0 of 25" in empty and page.locator(".offers").count() == 0,
        empty,
    )
    check("tier filter: the panel keeps its frame and its filter", page.locator(".panel-offers .filters").is_visible() and page.locator("section[aria-labelledby=best-title]").is_visible())
    screenshot(page, "filter-empty.png")
    page.locator(".panel-offers .filters button", has_text="All").click()
    check("tier filter: All brings every offer back", page.locator(".offers tbody tr").count() == len(best))

    sources = {"Send": (5, ("Sent", "Queued", "Ignored", "Unknown outcome for")), "Dry runs": (4, ("Dry run of",)), "Scan": (1, ("Scan finished",)), "Waves": (10, ("Triage",))}
    for label, (wanted, starts) in sources.items():
        page.locator(".panel-recent .filters button", has_text=label).click()
        texts = page.locator(".recent li .text").all_inner_texts()
        check(f"source filter: {label} shows only its {wanted} events ({len(texts)})", len(texts) == wanted and all(t.startswith(starts) for t in texts), str(texts[:4]))
        if label == "Dry runs":
            check("source filter: the dry runs read in words, not in the sender's shorthand", any("would fill 6 fields, attach 1 file and write a note" in t for t in texts), str(texts))
    page.locator(".panel-recent .filters button", has_text="All").click()
    check("source filter: All brings the 20 events back, the dry runs folded", page.locator(".recent li").count() == 17)
    page.locator(".recent .link-button", has_text="Show them").click()
    check("source filter: Show them on the folded line opens the Dry runs filter", page.locator(".panel-recent button[aria-pressed=true]").inner_text() == "Dry runs" and page.locator(".recent li").count() == 4)
    page.locator(".panel-recent .filters button", has_text="All").click()
    context.close()


def keyboard(browser, base: str) -> None:
    """Every link and button reachable with Tab in reading order, each with a visible ring; the filters work with the keys."""
    context, page, _ = open_page(browser, base + "/", 1440, 900, "light")
    reached = []
    for _ in range(120):
        page.keyboard.press("Tab")
        focus = page.evaluate(FOCUS_JS)
        if focus is None:
            break
        if reached and focus["index"] <= reached[-1]["index"]:
            break  # wrapped around to the browser's own controls
        reached.append(focus)
    total = reached[0]["total"] if reached else 0
    check("keyboard: Tab reaches every link and button, in the order of the page", [f["index"] for f in reached] == list(range(total)) and total >= 10, str([f["label"] for f in reached]))
    check("keyboard: every focused control shows a ring", all(f["ring"] for f in reached), str([f["label"] for f in reached if not f["ring"]]))
    first_groups = [f["label"] for f in reached[:3]]
    check("keyboard: the first stops are the one Open in Sheet and the offer of the first case (reading order)", first_groups[0] == "Open in Sheet" and first_groups[1] == "Senior Platform Engineer", str(first_groups))

    page.locator(".panel-offers .filters button", has_text="High").focus()
    page.keyboard.press("Enter")
    check("keyboard: Enter on a filter button applies it", page.locator(".panel-offers button[aria-pressed=true]").inner_text() == "High" and "Showing 6 of" in text_of(page, ".panel-offers .count"))
    page.locator(".panel-recent .filters button", has_text="Scan").focus()
    page.keyboard.press("Space")
    check("keyboard: Space on a filter button applies it", page.locator(".panel-recent button[aria-pressed=true]").inner_text() == "Scan" and page.locator(".recent li").count() == 1)
    page.screenshot(path=str(OUT / "focus.png"))
    context.close()

    # With the list scrolled to its end and Shift+Tab walking up, a focused role link is never under the sticky header.
    context, page, _ = open_page(browser, base + "/", 1280, 720, "light")
    page.locator(".panel-offers .panel-body").evaluate("el => { el.scrollTop = el.scrollHeight; }")
    page.locator(".offers tbody tr a").last.focus()
    clear = []
    for _ in range(14):
        page.keyboard.press("Shift+Tab")
        clear.append(
            page.evaluate(
                """() => { const a = document.activeElement; const th = document.querySelector('.offers th'); if (!a || !th || !a.closest('.offers')) return null; return Math.round(a.getBoundingClientRect().top - th.getBoundingClientRect().bottom); }"""
            )
        )
    seen = [value for value in clear if value is not None]
    check(f"keyboard: walking up the scrolled list, a focused link stays clear of the sticky header (least {min(seen) if seen else 'none'} px)", len(seen) >= 10 and min(seen) >= 0, str(clear))
    context.close()


def zones_elsewhere(browser, base: str) -> None:
    """The server prints times on its own clock. A browser in another zone must print the same text, and React
    must not report a hydration mismatch (error 418 in a production build)."""
    context, page, problems = open_page(browser, base + "/", 1280, 900, "light")
    times_here = page.locator(".recent li time").all_inner_texts()
    started_here = text_of(page, "section[aria-labelledby=wave-title] .note").split(",")[0]
    updated_here = text_of(page, ".updated")
    context.close()
    context, page, problems = open_page(browser, base + "/", 1280, 900, "light", timezone_id="Asia/Tokyo")
    check("browser in Asia/Tokyo: no console errors or hydration errors", not problems, "; ".join(problems))
    check("browser in Asia/Tokyo: event times as on the server", page.locator(".recent li time").all_inner_texts() == times_here, f"{page.locator('.recent li time').all_inner_texts()} vs {times_here}")
    check("browser in Asia/Tokyo: wave start as on the server", text_of(page, "section[aria-labelledby=wave-title] .note").split(",")[0] == started_here)
    context.close()


def live_updates(browser, base: str, root: Path, expected: dict) -> None:
    """Two tabs open at once; events appended to the files must show in both, once, without a reload."""
    normal_ctx, normal, _ = open_page(browser, base + "/", 1440, 900, "light")
    calm_ctx, calm, _ = open_page(browser, base + "/", 1440, 900, "light", reduced_motion=True)
    for page in (normal, calm):
        page.evaluate("window.__marker = 'same page'")
    before = normal.locator(".recent li").count()

    now = datetime.now().astimezone()
    write_run(expected["run"], now, done=15, updated=now)
    with open(expected["run"] / "events.jsonl", "a", encoding="utf-8") as events:
        events.write(json.dumps({"ts": iso_local(now), "kind": "progress", "done": 15, "ok": 15, "fail": 0, "status": None, "note": None}) + "\n")
    with open(expected["send_log"], "a", encoding="utf-8") as sends:
        sends.write(json.dumps({"ts": naive_local(now), "id": "smokelive01", "kind": "sent", "reason": "", "detail": ""}) + "\n")

    # The marker lives 1.5 seconds, so it is read the moment it appears.
    normal.wait_for_selector(".recent li.fresh", timeout=10000)
    animation = normal.evaluate("getComputedStyle(document.querySelector('.recent li.fresh')).animationName")
    check("highlight: the new event is marked and animated", animation == "fresh", str(animation))
    calm.wait_for_selector(".recent li.fresh", timeout=3000)
    still = calm.evaluate("getComputedStyle(document.querySelector('.recent li.fresh')).animationName")
    check("highlight: off with prefers-reduced-motion", still == "none", str(still))
    try:
        normal.wait_for_function("document.querySelector('.recent li.fresh') === null", timeout=5000)
        gone = True
    except Exception:
        gone = False
    check("highlight: gone after its 1.5 seconds", gone)

    for name, page in (("normal", normal), ("reduced motion", calm)):
        page.wait_for_selector("section[aria-labelledby=recent-title] li:has-text('Sent smokelive01')", timeout=10000)
        page.wait_for_selector("section[aria-labelledby=recent-title] li:has-text('Triage batch 15 of 27')", timeout=10000)
        check(f"live ({name}): new events appear without a reload", page.evaluate("window.__marker") == "same page")
        check(
            f"live ({name}): each new event once",
            page.locator(".recent li:has-text('Sent smokelive01')").count() == 1 and page.locator(".recent li:has-text('Triage batch 15 of 27')").count() == 1,
        )
        newest = page.locator(".recent li").first.inner_text()
        check(f"live ({name}): a new event is on top", "Sent smokelive01" in newest or "Triage batch 15 of 27" in newest, newest)
        page.wait_for_function("document.querySelector('section[aria-labelledby=wave-title] .figures')?.textContent.includes('15 of 27')", timeout=10000)
        check(f"live ({name}): the wave moved to 15 of 27", page.locator("[role=progressbar]").get_attribute("aria-valuenow") == "15")
        total = page.locator(".recent li").count()
        check(f"live ({name}): the list keeps its 20 events in {before} lines (two new on top, the two oldest out)", total == before, str(total))
    check("live: a filter stays where it was when a new event arrives, and All shows the event", filter_survives_updates(normal, expected))
    normal_ctx.close()
    calm_ctx.close()


def filter_survives_updates(page: Page, expected: dict) -> bool:
    """With the log filtered to waves, a send event that arrives stays out of the view and the filter stays on; All shows it."""
    page.locator(".panel-recent .filters button", has_text="Waves").click()
    with open(expected["send_log"], "a", encoding="utf-8") as sends:
        sends.write(json.dumps({"ts": naive_local(datetime.now().astimezone()), "id": "smokelive02", "kind": "sent", "reason": "", "detail": ""}) + "\n")
    page.wait_for_timeout(2500)  # the stream delivers within about a second
    kept = page.locator(".panel-recent button[aria-pressed=true]").inner_text() == "Waves" and page.locator(".recent li:has-text('smokelive02')").count() == 0
    page.locator(".panel-recent .filters button", has_text="All").click()
    return kept and page.locator(".recent li:has-text('Sent smokelive02')").count() == 1


def wait_for_state(base: str, accept, timeout: float = 90) -> dict:
    """Polls /api/state until `accept` likes it (the Sheet reads are cached for 20 seconds)."""
    deadline = time.time() + timeout
    state: dict = {}
    while time.time() < deadline:
        state = api_state(base)
        if accept(state):
            return state
        time.sleep(1.5)
    return state


def write_cases(path: Path, now: datetime, count: int) -> None:
    """A queue with `count` open cases, each with a cause and a detail of two lines."""
    reasons = ["unknown required field", "eligibility unclear", "captcha on submit", "salary expectation asked", "relocation question", "cover letter requested"]
    rows = [
        {
            "ts": iso_local(now - timedelta(minutes=10 * (count - index))),
            "id": f"case{index:04d}",
            "company": COMPANIES[index],
            "title": TITLES[index],
            "url": f"https://boards.example.test/case/{index}",
            "reason": reasons[index % len(reasons)],
            "detail": f"The posting asks: {reasons[index % len(reasons)]}. Answer it in your own words and check the length limit before the form is sent.",
            "options": "",
            "decision": "",
        }
        for index in range(count)
    ]
    path.write_text(json.dumps({"ok": True, "queue": rows}), encoding="utf-8")


def luminance(color: str) -> float:
    """Relative luminance of an `rgb(r, g, b)` color as the browser reports it."""
    channels = [int(float(part)) / 255 for part in re.findall(r"[\d.]+", color)[:3]]
    linear = [value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def levels(browser, base: str, root: Path, pairs_light: dict, pairs_dark: dict) -> None:
    """The field of the status in its levels, light and dark: the color, a shape of its own, a lightness that tells go
    from stop without the hue, the AA contrast of every text on it and a transition that reduced motion turns off. A go
    with sending off draws the ring of Off, not the tick. A tripped breaker is Paused, in the stop color, whether the
    control row says sending is on or off (the breaker does not turn `enabled` off, so it is the real case)."""
    sheet, data = root / "sheet", root / "data"
    queue_path = sheet / "queue.json"
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    released = json.loads(json.dumps(queue))
    for row in released["queue"]:
        row["decision"] = "went out" if row["reason"] == "outcome unknown" else "retry"
    tick, triangle, octagon, ring = "M7.4 12.4l3.2", "M12 3L22 20.5H2", "M8.2 2.4h7.6", 'r="9"'
    # name, level, the queue, whether the control row says sending is on, whether the breaker tripped, the shape of the field
    scenarios = [
        ("watch", "watch", queue, False, False, triangle),
        ("go-off", "go", released, False, False, ring),
        ("go-on", "go", released, True, False, tick),
        ("stop", "stop", queue, False, True, octagon),
        ("breaker-on", "stop", queue, True, True, octagon),
    ]
    backgrounds: dict[tuple[str, str], str] = {}
    glyphs: dict[str, dict[str, str]] = {"light": {}, "dark": {}}
    field_pairs: dict[tuple[str, str], dict] = {}
    try:
        for name, level, rows, sending_on, tripped, shape in scenarios:
            queue_path.write_text(json.dumps(rows), encoding="utf-8")
            write_control(sheet, "yes" if sending_on else "no")
            write_send_state(data / "send" / "state.json", [("jobs.lever.co", 600)], tripped=tripped)
            wait_for_state(base, lambda s: s["status"]["level"] == level and bool(s["control"] and s["control"]["enabled"]) == sending_on and s["breaker"]["tripped"] == tripped)
            for scheme in ("light", "dark"):
                label = f"level {name} {scheme}"
                context, page, problems = open_page(browser, base + "/", 1440, 900, scheme)
                check(f"{label}: the field takes the level", f"field-{level}" in (page.locator(".field").get_attribute("class") or ""))
                glyph = page.locator(".field-glyph").inner_html()
                check(f"{label}: the shape of the field ({'a triangle with a bar' if shape == triangle else 'a cross in an octagon' if shape == octagon else 'the ring of Off' if shape == ring else 'a tick in a circle'})", shape in glyph and (name != "go-off" or tick not in glyph), glyph[:90])
                glyphs[scheme][name] = glyph
                backgrounds[(level, scheme)] = page.evaluate("getComputedStyle(document.querySelector('.field')).backgroundColor")
                check(f"{label}: the field changes color with a transition of 400 ms", page.evaluate("getComputedStyle(document.querySelector('.field')).transitionDuration").startswith("0.4s"))
                state_text = text_of(page, ".state")
                if tripped:
                    check(f"{label}: Sending says Paused After 3 failures in a row, never On or Off", state_text == "Paused After 3 failures in a row", state_text)
                    colors = page.evaluate(
                        """() => {
                          const resolve = (name, property) => { const probe = document.createElement('span'); probe.style[property] = 'var(' + name + ')'; document.body.appendChild(probe); const value = getComputedStyle(probe)[property]; probe.remove(); return value; };
                          const style = (selector, property) => getComputedStyle(document.querySelector(selector))[property];
                          return { stop: resolve('--stop-text', 'color'), word: style('.state-word', 'color'), reason: style('.state-reason', 'color'), glyph: style('.state-glyph', 'color'), background: style('.state', 'backgroundColor'), goSoft: resolve('--go-soft', 'backgroundColor'), border: style('.state', 'borderTopColor') };
                        }"""
                    )
                    check(
                        f"{label}: the word, the reason and the shape of Sending are the stop color and the block is not the green of On",
                        colors["word"] == colors["stop"] and colors["reason"] == colors["stop"] and colors["glyph"] == colors["stop"] and colors["border"] == colors["stop"] and colors["background"] != colors["goSoft"],
                        json.dumps(colors),
                    )
                    check(f"{label}: the shape of Sending is the octagon", octagon in page.locator(".state-glyph").inner_html())
                else:
                    check(f"{label}: Sending says {'On' if sending_on else 'Off'}", state_text.startswith("On " if sending_on else "Off "), state_text)
                fits(page, label)
                collected: dict = {}
                contrast(page, label, collected)
                field_hex = page.evaluate("(() => { const c = getComputedStyle(document.querySelector('.field')).backgroundColor.match(/[0-9.]+/g).map(Number); return '#' + c.slice(0, 3).map((v) => Math.round(v).toString(16).padStart(2, '0')).join(''); })()")
                field_pairs[(name, scheme)] = {key: value for key, value in collected.items() if key.endswith(" on " + field_hex)}
                (pairs_light if scheme == "light" else pairs_dark).update(collected)
                check(f"{label}: no console errors or hydration warnings", not problems, "; ".join(problems))
                screenshot(page, f"level-{name}-{scheme}.png")
                context.close()
        for scheme in ("light", "dark"):
            three = {glyphs[scheme][name] for name in ("watch", "go-on", "stop")}
            check(f"{scheme}: the three shapes of the field (triangle, tick, octagon) differ from one another", len(three) == 3)
            check(f"{scheme}: the ring of go with sending off differs from the tick", glyphs[scheme]["go-off"] != glyphs[scheme]["go-on"])
            check(f"{scheme}: the three fields are three colors", len({backgrounds[(level, scheme)] for level in ("go", "watch", "stop")}) == 3, str({level: backgrounds[(level, scheme)] for level in ("go", "watch", "stop")}))
            go, stop, watch = (luminance(backgrounds[(level, scheme)]) for level in ("go", "stop", "watch"))
            ratio = (max(go, stop) + 0.05) / (min(go, stop) + 0.05)
            print(f"note {scheme}: luminance ratio go to stop {ratio:.2f}, watch to stop {(max(watch, stop) + 0.05) / (min(watch, stop) + 0.05):.2f}, watch to go {(max(watch, go) + 0.05) / (min(watch, go) + 0.05):.2f}")
            check(f"{scheme}: go and stop differ in lightness as well as in hue (at least 2:1, for color blind readers)", ratio >= 2.0, f"{ratio:.2f}")
        for (name, scheme), pairs in field_pairs.items():
            for key, value in sorted(pairs.items(), key=lambda item: item[1]["ratio"]):
                print(f"note field {name} {scheme}: {key} {value['ratio']:.2f} (needs {value['need']}) e.g. {value['sample']!r}")
        context, page, _ = open_page(browser, base + "/", 1440, 900, "light", reduced_motion=True)
        check("level: reduced motion turns the transition of the field off", page.evaluate("getComputedStyle(document.querySelector('.field')).transitionDuration") == "0s")
        context.close()
    finally:
        queue_path.write_text(json.dumps(queue), encoding="utf-8")
        write_control(sheet, "no")
        write_send_state(data / "send" / "state.json", [("jobs.lever.co", 600)], tripped=False)
        wait_for_state(base, lambda s: s["status"]["level"] == "watch" and not s["control"]["enabled"] and not s["breaker"]["tripped"])


def states(browser, base: str, root: Path, expected: dict) -> None:
    """The screen in the states that are not the everyday one. Each one rewrites the fixtures and looks at the page."""
    sheet, data = root / "sheet", root / "data"
    now = datetime.now().astimezone()

    # A wave started with --total 0 has no known size: batches done, never "of 0", no bar it cannot fill.
    write_run(expected["run"], now, done=3, updated=now, total=0)
    context, page, problems = open_page(browser, base + "/", 1440, 900, "light")
    wave = text_of(page, "section[aria-labelledby=wave-title]")
    check("wave of unknown size: batches done, never 'of 0', no bar", "3 batches done" in wave and "of 0" not in wave and page.locator("[role=progressbar]").count() == 0, wave)
    check("wave of unknown size: the page still fits", page.evaluate("document.documentElement.scrollHeight <= window.innerHeight"))
    context.close()
    write_run(expected["run"], now, done=14, updated=now - timedelta(minutes=2))

    # The breaker tripped and hosts paused: the stop sentence and the rows that explain it.
    write_send_state(data / "send" / "state.json", [("jobs.lever.co", 900), ("boards.greenhouse.io", 2700)], tripped=True)
    context, page, problems = open_page(browser, base + "/", 1440, 900, "light")
    sentence = text_of(page, "h1.sentence")
    sending = text_of(page, "section[aria-labelledby=sending-title]")
    check("breaker: the stop sentence first, then the cases", sentence == "Sending is paused after 3 failures in a row. Ask your agent to check the log and resume it. 3 cases need your decision in the queue tab.", sentence)
    check("breaker: the field is stop and says it with an octagon, and the Sending state says Paused too", "field-stop" in (page.locator(".field").get_attribute("class") or "") and "M8.2 2.4h7.6" in page.locator(".field-glyph").inner_html() and "Paused After 3 failures in a row" in sending, sending)
    check("breaker: both paused hosts with their minutes", all(any(f"{host}, {n} min left" in sending for n in range(m - 1, m + 1)) for host, m in (("jobs.lever.co", 15), ("boards.greenhouse.io", 45))), sending)
    fits(page, "breaker 1440x900")
    panels(page, "breaker 1440x900")
    screenshot(page, "breaker-hosts.png")
    context.close()
    write_send_state(data / "send" / "state.json", [("jobs.lever.co", 600)], tripped=False)

    # Sending left on after the wave ended: anything that runs the sender sends for real, so the sentence is amber and
    # Sending says so louder, with the way to the control tab.
    meta_path = expected["run"] / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta_path.write_text(json.dumps({**meta, "status": "done"}, indent=2), encoding="utf-8")
    write_control(sheet, "yes")
    wait_for_state(base, lambda s: s["control"] is not None and s["control"]["enabled"] and s["wave"] is not None and not s["wave"]["active"])
    context, page, problems = open_page(browser, base + "/", 1440, 900, "light")
    sentence = text_of(page, "h1.sentence")
    check("left on: the cases first, then the amber reminder in the sentence", sentence == "3 cases need your decision in the queue tab. Sending is still on, so real sends can go out 09:00 to 20:00.", sentence)
    reminder = page.locator(".panel-sending .reminder")
    check(
        "left on: Sending says it louder and links to the control tab",
        reminder.count() == 1 and "reminder-strong" in (reminder.get_attribute("class") or "") and "sends for real" in text_of(page, ".panel-sending .reminder") and reminder.locator("a").get_attribute("href") == f"{SHEET_URL}#gid={CONTROL_GID}",
        text_of(page, ".panel-sending"),
    )
    fits(page, "left on 1440x900")
    panels(page, "left on 1440x900")
    check("left on 1440x900: no console errors or hydration warnings", not problems, "; ".join(problems))
    screenshot(page, "left-on.png")
    context.close()
    write_control(sheet, "no")
    write_run(expected["run"], now, done=14, updated=now - timedelta(minutes=2))
    wait_for_state(base, lambda s: s["control"] is not None and not s["control"]["enabled"] and s["wave"] is not None and s["wave"]["active"])

    # The Sheet down after it was read once: amber sentence, the last data, the note in the same block.
    stash = root / "stash"
    stash.mkdir(exist_ok=True)
    shutil.move(str(sheet / "jobs.json"), str(stash / "jobs.json"))
    shutil.move(str(sheet / "queue.json"), str(stash / "queue.json"))
    down = wait_for_state(base, lambda s: s["sheet"]["error"] is not None)
    check("sheet down: the state says so and keeps the last offers", down["sheet"]["error"] is not None and len(down["best"]) == BEST_ROWS, str(down["sheet"]))
    context, page, problems = open_page(browser, base + "/", 1440, 900, "light")
    block = text_of(page, ".field .status")
    check("sheet down: amber sentence with the age of the data", "Couldn't read the Sheet. Showing data from" in block and "ago." in block and "field-watch" in (page.locator(".field").get_attribute("class") or ""), block)
    check("sheet down: the note sits under the sentence in one line", "Check ~/.job-hunting/jobs.json." in block and page.evaluate("(() => { const n = document.querySelector('.status-note'); return n.getBoundingClientRect().height <= 24 && n.getBoundingClientRect().top >= document.querySelector('h1.sentence').getBoundingClientRect().bottom - 2; })()"), block)
    check("sheet down: the panels keep the last data", page.locator(".offers tbody tr").count() == BEST_ROWS and "Triaged" in text_of(page, ".strip") and "Needs you" in text_of(page, ".panel-needs"))
    fits(page, "sheet down 1440x900")
    screenshot(page, "sheet-down.png")
    context.close()

    # The worst case together: six open cases, the breaker tripped with four hosts paused and the Sheet down. The page
    # never scrolls, Needs you keeps its 200 px at every size, and only the left column scrolls on its own, if it must.
    shutil.move(str(stash / "jobs.json"), str(sheet / "jobs.json"))
    shutil.move(str(stash / "queue.json"), str(sheet / "queue.json"))
    write_cases(sheet / "queue.json", now, 6)
    wait_for_state(base, lambda s: s["sheet"]["error"] is None and len(s["needsYou"]) == 6)
    write_send_state(data / "send" / "state.json", [("jobs.lever.co", 600), ("boards.greenhouse.io", 1800), ("jobs.ashbyhq.com", 2700), ("apply.workable.com", 3300)], tripped=True)
    shutil.move(str(sheet / "jobs.json"), str(stash / "jobs.json"))
    worst = wait_for_state(base, lambda s: s["sheet"]["error"] is not None)
    check("worst case: six open cases, the breaker tripped, four hosts and the Sheet down", len(worst["needsYou"]) == 6 and worst["breaker"]["tripped"] and len(worst["pausedHosts"]) == 4 and worst["sheet"]["error"] is not None, str(worst["sheet"]))
    for width, height in ((1440, 900), (1280, 720), (1100, 640), (1024, 640)):
        label = f"worst case {width}x{height}"
        context, page, problems = open_page(browser, base + "/", width, height, "light")
        fits(page, label)
        result = panels(page, label)
        needs_floor = min(380, height // 2)
        check(f"{label}: Needs you keeps at least {needs_floor} px", result["needsHeight"] >= needs_floor - 1, str(result["needsHeight"]))
        check(f"{label}: Sending and Wave keep every row", not result["bodies"]["panel-sending"]["scrolls"] and not result["bodies"]["panel-wave"]["scrolls"], json.dumps(result["bodies"]))
        check(f"{label}: Needs you holds its six cases in its own scroll", result["bodies"]["panel-needs"]["scrolls"], json.dumps(result["bodies"]["panel-needs"]))
        check(f"{label}: the status sentence, its note and the six cases are all there", "Sending is paused" in text_of(page, "h1.sentence") and page.locator(".panel-needs .case").count() == 6)
        print(f"note {label}: Needs you {result['needsHeight']} px, the left column scrolls: {result['columnScrolls']}")
        if width == 1440:
            contrast(page, label, {})
        screenshot(page, f"worst-{width}x{height}.png")
        context.close()

    # A fresh install: nothing in the Sheet, no waves, no log. Every panel keeps its frame and says one thing.
    shutil.move(str(stash / "jobs.json"), str(sheet / "jobs.json"))
    (sheet / "jobs.json").write_text(json.dumps({"ok": True, "jobs": []}), encoding="utf-8")
    (sheet / "queue.json").write_text(json.dumps({"ok": True, "queue": []}), encoding="utf-8")
    shutil.rmtree(data / "runs", ignore_errors=True)
    for leftover in (data / "send" / "log.jsonl", data / "send" / "state.json", data / "scan-runs.jsonl"):
        leftover.unlink(missing_ok=True)
    fresh = wait_for_state(base, lambda s: s["sheet"]["error"] is None and s["best"] == [] and s["needsYou"] == [] and s["wave"] is None)
    check("fresh install: the state is empty", fresh["best"] == [] and fresh["needsYou"] == [] and fresh["wave"] is None and fresh["recent"] == [], str(fresh["sheet"]))
    context, page, problems = open_page(browser, base + "/", 1440, 900, "light")
    text = text_of(page, ".app")
    for part in ("Sending is off. Nothing needs you.", "No open cases.", "No open offers.", "No waves yet. Ask your agent to start one and it will appear here.", "No events yet.", "Found 0 Triaged 0 Validated 0 Applied 0 Ignored 0", "Top 0 High 0 Mid 0 Low 0", "Today Sent 0 Queued 0 Ignored 0 Unknown 0", "No paused hosts", "Failures 0 of 3 in a row"):
        check(f"fresh install: {part!r}", part in text, text[:200])
    check("fresh install: every zone keeps its heading", all(page.locator(f"section[aria-labelledby={name}]").is_visible() for name in ("needs-you-title", "sending-title", "wave-title", "best-title", "recent-title")))
    check(
        "fresh install: Needs you and Waves are one line each, without a frame",
        page.locator(".line-needs").bounding_box()["height"] <= 48 and page.locator(".panel-wave.line").bounding_box()["height"] <= 48 and page.locator(".panel-needs, .panel-wave.panel").count() == 0 and page.evaluate("getComputedStyle(document.querySelector('.line-needs')).borderTopWidth") == "0px",
        f"{page.locator('.line-needs').bounding_box()} {page.locator('.panel-wave').bounding_box()}",
    )
    fits(page, "fresh install 1440x900")
    contrast(page, "fresh install 1440x900", {})
    screenshot(page, "fresh.png")
    context.close()


def gate(port: int, expected: dict) -> None:
    """src/proxy.ts on the production build, over raw HTTP: Host allowlist, methods, security headers, the stream."""
    foreign = ["evil.example", f"evil.example:{port}", f"localhost.evil.example:{port}", f"127.0.0.1.evil.example:{port}", f"127.0.0.1:{port}@evil.example", f"evil.example@127.0.0.1:{port}", "other.smoke.example", ""]
    bad: list[str] = []
    for host in foreign:
        for path in PATHS:
            for method in ("GET", "POST"):
                status, headers, body = raw(port, method, path, host)
                if status != 421 or body != "Misdirected Request" or missing_security(headers) or "sheeturl" in body.lower():
                    bad.append(f"{method} {path} Host={host!r}: {status} {body[:40]!r} {missing_security(headers)}")
    check("gate: a foreign Host gets 421 and a plain body on /, /api/state and /api/events (GET and POST), with the security headers", not bad, "; ".join(bad[:3]))

    bad = []
    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"LOCALHOST:{port}", f"localhost.:{port}", f"[::1]:{port}", "127.0.0.1", f"{EXTRA_HOST}:{port}", EXTRA_HOST.upper()):
        for path in ("/", "/api/state"):
            status, headers, _ = raw(port, "GET", path, host)
            if status != 200 or missing_security(headers):
                bad.append(f"{path} Host={host}: {status}")
    check("gate: 127.0.0.1, localhost, [::1] with any port (any case) and the DASHBOARD_ALLOWED_HOSTS name are served", not bad, "; ".join(bad[:3]))

    bad = []
    for path in PATHS:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            status, headers, body = raw(port, method, path)
            if status != 405 or headers.get("allow") != ALLOW or missing_security(headers):
                bad.append(f"{method} {path}: {status} allow={headers.get('allow')!r}")
        status, headers, body = raw(port, "OPTIONS", path)
        cors = [name for name in headers if name.startswith("access-control-")]
        if status != 204 or body != "" or cors or missing_security(headers):
            bad.append(f"OPTIONS {path}: {status} cors={cors}")
        status, headers, _ = raw(port, "HEAD", path)
        if status != 200 or missing_security(headers):
            bad.append(f"HEAD {path}: {status}")
    check("gate: POST, PUT, PATCH, DELETE answer 405 with Allow on every route (the page too), OPTIONS 204 without CORS, HEAD 200", not bad, "; ".join(bad[:3]))

    status, headers, body = raw(port, "GET", "/")
    check("gate: the page keeps its HTML and carries the four headers and no X-Powered-By", status == 200 and "text/html" in headers.get("content-type", "") and "<html" in body and not missing_security(headers) and "x-powered-by" not in headers, f"{status} {headers}")
    status, headers, _ = raw(port, "GET", "/api/state")
    check("gate: /api/state keeps its no-store and carries the four headers", status == 200 and "no-store" in headers.get("cache-control", "") and not missing_security(headers), str(headers))
    status, headers, _ = raw(port, "GET", "/not-a-page")
    check("gate: a 404 carries the four headers too", status == 404 and not missing_security(headers), f"{status} {headers}")

    # The stream through the gate: the headers, then a new event arriving live (not held back until the stream ends).
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=25)
    try:
        conn.request("GET", "/api/events")
        response = conn.getresponse()
        headers = {name.lower(): value for name, value in response.getheaders()}
        check(
            "gate: /api/events streams (event-stream, no-store, no-transform) with the four headers",
            response.status == 200 and "text/event-stream" in headers.get("content-type", "") and "no-store" in headers.get("cache-control", "") and "no-transform" in headers.get("cache-control", "") and not missing_security(headers),
            f"{response.status} {headers}",
        )
        first = response.readline().decode("utf-8", "replace")
        expected["send_log"].parent.mkdir(parents=True, exist_ok=True)
        with open(expected["send_log"], "a", encoding="utf-8") as sends:
            sends.write(json.dumps({"ts": naive_local(datetime.now().astimezone()), "id": "smokegate01", "kind": "sent", "reason": "", "detail": ""}) + "\n")
        seen = first
        deadline = time.time() + 20
        while "smokegate01" not in seen and time.time() < deadline:
            line = response.readline().decode("utf-8", "replace")
            if line == "":
                break
            seen += line
        check("gate: the stream delivers a new event live through the gate", "event: backlog" in first and "smokegate01" in seen, seen[-200:])
    except (OSError, http.client.HTTPException) as error:
        check("gate: the stream delivers a new event live through the gate", False, repr(error))
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=int(os.environ.get("SMOKE_PORT", "4310")))
    port = parser.parse_args().port
    if not NEXT_BIN.exists() or not (DASHBOARD / ".next").exists():
        sys.exit("build first: npm run build")
    if not port_is_free(port):
        sys.exit(f"port {port} is in use; pass --port or set SMOKE_PORT")

    root = Path(tempfile.mkdtemp(prefix="dashboard-smoke-"))
    log = root / "server.log"
    server = None
    try:
        expected = build_fixtures(root)
        server = start_server(port, root, log)
        run_checks(port, root, expected, log)
        gate(port, expected)
    finally:
        if server is not None:
            stop_server(server)
        still_up = server is not None and not port_is_free(port)
        shutil.rmtree(root, ignore_errors=True)
        check("server stopped", not still_up)
    print(f"\n{'PASS' if not failures else 'FAIL: ' + ', '.join(failures)}; screenshots in {OUT}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
