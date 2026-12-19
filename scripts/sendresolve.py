"""From the row URL to the real posting (spec §6, plan Task 3).

Only known ATS hosts and the "Apply at" anchor of a speedrun page resolve. Platform hosts (wellfound, getonbrd,
workatastartup) need an account and any other host has no adapter. A host outside the ATS list is never fetched.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import jd
from jobs import atomic_write

_GH = re.compile(r"^https?://(?:boards|job-boards)\.greenhouse\.io/(?P<board>[A-Za-z0-9_-]+)/jobs/(?P<id>\d+)/?(?:[?#].*)?$")
_ASHBY = re.compile(r"^https?://jobs\.ashbyhq\.com/(?P<co>[A-Za-z0-9._%-]+)/(?P<id>[0-9a-fA-F-]{36})(?:/application)?/?(?:[?#].*)?$")
_APPLY_AT = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>\s*(?:<[^>]+>\s*)*Apply at\b', re.I)
PLATFORM_HOSTS = ("wellfound.com", "getonbrd.com", "workatastartup.com")
SPEEDRUN_HOST = "speedrun-talent-network.com"


@dataclass(frozen=True)
class Posting:
    ats: str  # "greenhouse" | "ashby"
    apply_url: str
    key: str
    via: str  # "direct" | "speedrun"


class Unresolved(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def classify_url(url: str) -> Posting | None:
    m = _GH.match(url.strip())
    if m:
        b, i = m["board"].lower(), m["id"]
        return Posting("greenhouse", f"https://job-boards.greenhouse.io/{b}/jobs/{i}", f"greenhouse:{b}:{i}", "direct")
    m = _ASHBY.match(url.strip())
    if m:
        c, i = m["co"].lower(), m["id"].lower()
        return Posting("ashby", f"https://jobs.ashbyhq.com/{c}/{i}/application", f"ashby:{c}:{i}", "direct")
    return None


def _host(url: str) -> str:
    try:
        host = (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def needs_fetch(url: str) -> bool:
    """True for a link `resolve` has to load a page for (a speedrun posting) to learn the real form."""
    return not classify_url(url) and _host(url) == SPEEDRUN_HOST


def _is_platform(host: str) -> bool:
    return any(host == p or host.endswith("." + p) for p in PLATFORM_HOSTS)


def _unresolved_host(url: str) -> Unresolved:
    host = _host(url) or "unparseable url"
    if _is_platform(host):
        return Unresolved("platform account", f"{host} needs an account")
    return Unresolved("unknown ATS", f"no adapter for {host}")


def resolve(url: str, fetch=jd.fetch) -> Posting:
    posting = classify_url(url)
    if posting:
        return posting
    if _host(url) != SPEEDRUN_HOST:
        raise _unresolved_host(url)
    try:
        page = fetch(url)
    except (jd.JdError, OSError) as exc:
        raise Unresolved("unknown ATS", f"speedrun page not fetched: {exc}") from exc
    status = page.get("status")
    if not isinstance(status, int) or not 200 <= status < 300:
        raise Unresolved("unknown ATS", f"speedrun page answered {status}")
    text = jd.decode(page["body"], page.get("content_type") or "")
    anchor = _APPLY_AT.search(text)
    if not anchor:
        raise Unresolved("unknown ATS", "no Apply at anchor on the speedrun page")
    target = urljoin(page.get("final_url") or url, html.unescape(anchor.group(1)))
    posting = classify_url(target)
    if not posting:
        raise _unresolved_host(target)
    return replace(posting, via="speedrun")


class ResolvedIndex:
    """posting key -> id of the row that registered it, persisted as JSON. The first row to register a key keeps it."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._keys: dict[str, str] = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"{self.path}: expected a JSON object")
            self._keys = {str(k): str(v) for k, v in data.items()}

    def lookup(self, key: str) -> str | None:
        return self._keys.get(key)

    def add(self, row_id: str, key: str) -> None:
        if key in self._keys:
            return
        self._keys[key] = row_id
        atomic_write(self.path, json.dumps(self._keys, indent=2, sort_keys=True) + "\n")
