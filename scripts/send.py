"""The sender: one row through claim, resolve, check, plan, send and finish, and the tick that walks the rows
(spec §6 to §10, plan Task 8). Orchestration only: every decision lives in a module with its own tests. No model.

Every claimed row ends in one of three places: `sent`, `queue` or `ignore`. When the program cannot tell where (the
send was clicked but not confirmed, or the server did not answer `finish`), the row is put in the queue as
`outcome unknown` and is never retried. `claim`, `finish` and `queue_add` are not idempotent, so each is called once.
Nothing here logs a token or a page body: details are the exception type and its first line, never the page.

Command line: `tick [--max N] [--dry-run]`, `one <id> [--dry-run | --assist]`, `status`, `resume`, `unpause <host>`.
Exit 0 when it finished (queued rows are normal), 1 when the configuration or state is unusable, 2 when the breaker is
tripped. What it prints is for a person: company, title, what happened in words and what comes next.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import jd
import jobs as J
from applytext import choose_note, factcheck_blocks, language_of
import sendwords as W
from sendapi import CONFIG, Control, Refused, SenderClient, SenderError
from sendats import ADAPTERS, CHOICE_NOT_SENT, CHOICE_NOT_SURE, CHOICE_SENT, Adapter, ChoicePanel
from sendcheck import check_posting
from sendforms import Identity, load_identity, plan_form
from sendlimits import BACKOFF, MAX_FAILS, TECHNICAL, Breaker, LimitsError, Limiter
from sendresolve import SPEEDRUN_HOST, Posting, ResolvedIndex, Unresolved, classify_url, needs_fetch, resolve

RETRY_STATUSES = (429, 500, 502, 503, 504)
SUBMIT_WAIT = 8  # seconds between the Submit click and reading the page
DETAIL_MAX = 300
UNSUPPORTED_KINDS = ("combobox", "select", "radio", "checkbox")
STOP_CODES = frozenset({"per_hour", "outside_window", "disabled"})  # the server will refuse every other claim too
TIER_CAP_CODES = {"cap_low": "low", "cap_mid": "mid"}
ORPHAN_DETAIL = "found in sending at tick start: the previous run did not finish"
WAIT_REASONS = ("host paused", "hourly limit")  # the row was not claimed: this PC keeps away from its host for now
_ANSWER = re.compile(r"\s*answer\s*:\s*\S", re.I)  # a decision sendforms.plan_form will apply to a single unknown field


def _releases_eligibility(decision: str) -> bool:
    """`send as is` (compared like the server does: trimmed, any case) overrules an `eligibility unclear` queue verdict
    and nothing else: a closed posting and an explicit restriction stay `ignore`, and `answer: <text>` still checks."""
    return decision.strip().lower() == "send as is"


@dataclass
class Result:
    # "sent" | "queued" | "ignored" | "unknown" | "dry" | "refused", "waiting" (not claimed: this PC keeps away from
    # the host for now) and "warn" (only logged, never returned)
    kind: str
    id: str
    reason: str = ""
    detail: str = ""
    company: str = field(default="", compare=False)  # for the person reading the log and the command line
    title: str = field(default="", compare=False)
    host: str = field(default="", compare=False)  # the site a "waiting" row waits for


@dataclass
class Env:
    client: SenderClient
    adapters: dict[str, Adapter]
    new_page: Callable
    limiter: Limiter
    breaker: Breaker
    index: ResolvedIndex
    identity: Identity
    answers: list[dict]
    fetch: Callable
    sleep: Callable[[float], None]
    log: Callable[[Result], None]


def sort_key(row: dict) -> tuple:
    """Rank descending (blank last), then the most recent post first."""
    return (-int(row["rank"]) if row["rank"].isdigit() else 1, tuple(-ord(c) for c in row["posted"]))


def _brief(exc: Exception) -> str:
    """The exception type and its first line only: a Playwright message can run to many lines of page context."""
    lines = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {lines[0] if lines else ''}"[:DETAIL_MAX]


def _queue_unknown(env: Env, rid: str, detail: str) -> bool:
    """One `queue_add` as `outcome unknown`. A rejection (the row already left `sending`) or a network failure is
    ignored: a row still in `sending` is queued by the next tick. True when the server opened a new case."""
    detail = detail[:DETAIL_MAX]
    try:
        return env.client.queue_add(rid, "outcome unknown", detail, W.options("outcome unknown", detail))
    except SenderError:
        return False


def _about(result: Result, row: dict) -> Result:
    result.company, result.title = row.get("company", ""), row.get("title", "")
    return result


def _clock(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _host_wait(env: Env, rid: str, host: str, dry_run: bool) -> Result | None:
    """A host this PC keeps away from (paused) or that already had its sends of the hour. The row is not claimed: no
    queue case, nothing for the breaker, and the next run takes it again."""
    pause = env.limiter.pauses().get(host)
    if pause:
        until, why = pause
        reason, detail = WAIT_REASONS[0], f"{host} is paused until {_clock(until)}" + (f" ({why})" if why else "")
    elif not env.limiter.send_allowed(host):
        reason, detail = WAIT_REASONS[1], f"{host} already had {env.limiter.per_hour} sends in the last hour"
    else:
        return None
    return Result("dry" if dry_run else "waiting", rid, reason, detail, host=host)


def _resolve(env: Env, url: str) -> Posting:
    """`resolve`, with the speedrun page fetch paced like any other page load: it is a visit of that site too."""
    def fetch(page_url: str):
        env.sleep(env.limiter.visit_wait(SPEEDRUN_HOST))
        env.limiter.record_visit(SPEEDRUN_HOST)
        return env.fetch(page_url)
    return resolve(url, fetch)


def _same_company(env: Env, row: dict) -> Result:
    """The claim was refused for the 7 day company rule: a `same company, other posting` case lets the user decide (spec
    §6) instead of the row waiting unseen. A failed or refused queue_add leaves it as the plain refusal."""
    rid = row["id"]
    detail = f"another posting at {row['company']} is being sent or went out in the last 7 days"[:DETAIL_MAX]
    try:
        added = env.client.queue_add(rid, W.SAME_COMPANY, detail, W.options(W.SAME_COMPANY, detail))
    except SenderError:
        added = False
    return Result("queued", rid, W.SAME_COMPANY, detail) if added else Result("refused", rid, "company_busy")


def _open_with_backoff(env: Env, adapter: Adapter, page, posting, host: str) -> int:
    status = adapter.open(page, posting)
    for delay in BACKOFF:
        if status not in RETRY_STATUSES:
            return status
        env.sleep(delay)
        status = adapter.open(page, posting)
    if status in RETRY_STATUSES:
        env.limiter.pause(host, reason=f"it answered {status} after {len(BACKOFF)} retries")
    return status


def process_row(env: Env, row: dict, *, dry_run: bool = False, assisted: Callable[..., Result] | None = None) -> Result:
    """`assisted` replaces the send step (fill, Submit, read the outcome) with one that never clicks Submit."""
    result = _about(_process(env, row, dry_run, assisted), row)
    env.log(result)
    return result


def _process(env: Env, row: dict, dry_run: bool, assisted: Callable[..., Result] | None) -> Result:
    rid = row["id"]
    # Resolve before the claim, writing nothing to the Sheet, so a paused host or a full hour leaves the row untouched.
    # A failure here is handled after the claim, as before: the row gets its queue case.
    try:
        posting: Posting | Exception = _resolve(env, row["url"])
    except LimitsError:
        raise  # unreadable limiter state fails closed, before the claim
    except Exception as exc:
        posting = exc
    if isinstance(posting, Posting):
        waiting = _host_wait(env, rid, urlparse(posting.apply_url).netloc, dry_run)
        if waiting:
            return waiting
    decision = ""
    if not dry_run:
        try:
            decision = env.client.claim(rid).queue_decision
        except Refused as exc:
            return _same_company(env, row) if exc.code == "company_busy" else Result("refused", rid, exc.code)
        except SenderError as exc:
            # No usable answer: the server may or may not have claimed the row. Never claim again and never finish;
            # a row left in `sending` is queued by the next tick.
            env.breaker.record(False)
            return Result("unknown", rid, "outcome unknown", f"claim got no usable answer: {exc.code}"[:DETAIL_MAX])

    closed = False

    def out(kind: str, result: str, reason: str, detail: str = "", **fields: str) -> Result:
        nonlocal closed
        if dry_run:
            return Result("dry", rid, reason, detail)
        closed = True  # the server write starts here: nothing may write a second time for this row
        detail = detail[:DETAIL_MAX]
        try:
            if result == "queue_unknown":
                _queue_unknown(env, rid, detail)
            else:
                if result == "failed":
                    fields["options"] = W.options(reason, detail)
                env.client.finish(rid, result, reason=reason, detail=detail, **fields)
        except Refused as exc:
            return Result("refused", rid, exc.code)
        except SenderError as exc:
            kind, reason = "unknown", "outcome unknown"
            detail = f"finish {result} was not recorded ({exc.code}); the outcome is unknown"[:DETAIL_MAX]
            _queue_unknown(env, rid, detail)
        env.breaker.record(reason not in TECHNICAL)
        return Result(kind, rid, reason, detail)

    try:
        return _pipeline(env, row, posting, decision, dry_run, out, assisted)
    except LimitsError:
        raise  # unreadable limiter state fails closed; the row stays in `sending` for the next tick to queue
    except Exception as exc:
        if closed:
            raise
        cause = W.LINK_BROKE if exc is posting else W.BROKE_BEFORE_SUBMIT  # nothing was clicked either way
        return out("queued", "failed", "send failed", f"{cause}: {_brief(exc)}")


def _pipeline(env: Env, row: dict, posting: Posting | Exception, decision: str, dry_run: bool,
              out: Callable[..., Result], assisted: Callable[..., Result] | None) -> Result:
    rid = row["id"]
    if isinstance(posting, Unresolved):
        return out("queued", "failed", posting.reason, posting.detail)
    if isinstance(posting, Exception):
        raise posting
    other = env.index.lookup(posting.key)
    if other and other != rid:
        return out("ignored", "ignore", f"duplicate of {other}")
    if not dry_run:
        env.index.add(rid, posting.key)  # a dry run must not take the posting away from the row that really sends
    adapter = env.adapters[posting.ats]
    host = urlparse(posting.apply_url).netloc  # _process already checked it is not paused nor at its hourly cap
    env.sleep(env.limiter.visit_wait(host))
    with env.new_page() as page:
        env.limiter.record_visit(host)
        status = _open_with_backoff(env, adapter, page, posting, host)
        if status in RETRY_STATUSES:
            return out("queued", "failed", "rate limited", f"{host} answered {status} after {len(BACKOFF)} retries")
        if status in (403, 401):
            env.limiter.pause(host, reason=f"it refused the visit with {status}")
            return out("queued", "failed", "captcha", f"{host} refused the visit with {status}")
        if status in (404, 410):
            return out("ignored", "ignore", "closed", f"{host} answered {status}")
        if adapter.description_navigates:
            env.limiter.record_visit(host)  # the description is on another page: one more visit for the pacing
        text = adapter.description(page, posting)  # the job text, not the application form's labels
        verdict = check_posting(row, text)
        if verdict.action == "ignore":
            return out("ignored", "ignore", verdict.reason, verdict.detail)
        if verdict.action == "queue" and not _releases_eligibility(decision):
            return out("queued", "failed", verdict.reason, verdict.detail)
        lang = language_of(row["title"], text)
        if lang is None:
            return out("queued", "failed", "language", "posting is not in English or Spanish")
        fields = adapter.read(page)
        if not fields:
            return out("queued", "failed", "send failed", W.NO_FORM)
        plan = plan_form(fields, env.identity, env.answers, lang, decision)
        if plan.unknown_required:
            if _ANSWER.match(decision) and len(plan.unknown_required) > 1:
                return out("queued", "failed", "unknown required field",
                           f"{W.SEVERAL_ANSWERS} {len(plan.unknown_required)} fields unknown: add patterns to the answers tab")
            labels = W.LABEL_SEPARATOR.join(
                f"{W.UNSUPPORTED} {f.label or f.name or f.id}" if f.kind in UNSUPPORTED_KINDS
                else f.label or f.name or f.id for f in plan.unknown_required)
            return out("queued", "failed", "unknown required field", labels[:DETAIL_MAX])
        signals_missing = not adapter.has_signals()
        if signals_missing and assisted is None and not dry_run:  # assist finds the signals; a dry run only reports it
            return out("queued", "failed", "unknown ATS", f"{W.NO_SIGNAL} {adapter.name}")
        note = choose_note(lang, row["company"], row["title"], text, None)
        if note and factcheck_blocks(note[1]):
            return out("queued", "failed", "send failed", W.NOTE_FACTCHECK)
        if dry_run:
            summary = f"plan: {len(plan.fills)} fills, {len(plan.uploads)} uploads, note {'yes' if note else 'no'}"
            if signals_missing:
                summary += f" | real sends would queue: {W.NO_SIGNAL} {adapter.name}"
            return out("dry", "failed", "dry run", summary)
        if assisted is not None:
            return assisted(env, adapter, page, plan, lang, note, host, out)
        return _send(env, adapter, page, plan, lang, note, host, out)


def _bookkeeping(env: Env, rid: str, what: str, call: Callable[..., None], *args) -> None:
    """Local pacing state (hourly count, host pause) after the terminal outcome is already on the server. It can no
    longer change that outcome, so a failure here is logged as a `warn` result and swallowed."""
    try:
        call(*args)
    except Exception as exc:
        env.log(Result("warn", rid, "bookkeeping", f"{what}: {_brief(exc)}"))


def _fill_form(adapter: Adapter, page, plan, note: tuple[str, str] | None,
               out: Callable[..., Result]) -> tuple[str, Result | None]:
    """Fill every planned field, upload the files and write the note. Returns the text used (or `(no note)`) and no
    result, or an empty text and the queued result when the form needs a cover letter it has no entry for.
    An exception here propagates to _process: nothing was clicked, so it is `send failed`."""
    for field, value in plan.fills:
        adapter.fill_text(page, field, value)
    for field, path in plan.uploads:
        adapter.upload(page, field, path)
    wrote = adapter.fill_note(page, note[1]) if note else False
    if plan.cover_letter_required and not wrote:
        return "", out("queued", "failed", "unknown required field", W.NO_NOTE_ENTRY)
    return (note[1] if wrote else "(no note)"), None


def _send(env: Env, adapter: Adapter, page, plan, lang: str, note: tuple[str, str] | None, host: str,
          out: Callable[..., Result]) -> Result:
    used, early = _fill_form(adapter, page, plan, note, out)
    if early:
        return early
    # From the click on, any exception means the form may have gone out: `outcome unknown`, never `send failed`.
    # The outcome comes first: a confirmed page may still show a large captcha frame, and that is a send, not a captcha.
    try:
        adapter.submit(page)
        env.sleep(SUBMIT_WAIT)
        outcome = adapter.outcome(page)
        captcha = outcome != "sent" and adapter.captcha_challenge(page)
    except Exception as exc:
        return out("unknown", "queue_unknown", "outcome unknown", f"after the Submit click: {_brief(exc)}")
    if outcome == "sent":
        result = out("sent", "sent", "", channel=f"ats-form:{adapter.name}", ats=adapter.name, lang=lang, text=used)
        _bookkeeping(env, result.id, "record_send", env.limiter.record_send, host)
        return result
    if captcha:
        result = out("queued", "failed", "captcha", f"a captcha challenge is visible after Submit on {host}")
        pause = functools.partial(env.limiter.pause, reason="it showed a captcha challenge after Submit")
        _bookkeeping(env, result.id, "pause", pause, host)
        return result
    if outcome == "not_sent":
        return out("queued", "failed", "send failed", W.FORM_ERROR)
    return out("unknown", "queue_unknown", "outcome unknown", "no confirmation signal and no error on the page after Submit")


def tick(env: Env, *, max_rows: int = 3, dry_run: bool = False, control: Control | None = None) -> list[Result]:
    """Claim and process up to `max_rows` rows in rank order. A dry run reads only: it skips the control and breaker
    gates (they guard claims and sends), the orphan cleanup and every server write. `control` is the control tab when
    the caller already read it. A row that went to the queue as `same company` costs no turn. A row that waits for
    its site costs no turn either: the later rows whose link names a waiting site are skipped without a look, after
    `max_rows` waiting rows that needed a page load to find their site (a speedrun link) the other speedrun rows are
    skipped for this run while the rest are still processed, and each waiting site gets one line."""
    if not dry_run and (not (control or env.client.control()).enabled or env.breaker.tripped):
        return []
    rows = env.client.rows()
    if not dry_run:
        for orphan in rows:
            if orphan["status"] == "sending":
                if _queue_unknown(env, orphan["id"], ORPHAN_DETAIL):
                    env.log(_about(Result("unknown", orphan["id"], "outcome unknown", ORPHAN_DETAIL), orphan))
    results: list[Result] = []
    processed = fetched_waits = 0
    skipped_tiers: set[str] = set()
    waiting: dict[str, Result] = {}  # site -> the one line of this run for the rows that wait for it
    behind: Counter = Counter()  # site -> the other rows of this run that wait for it
    for row in sorted((r for r in rows if r["status"] == "triaged"), key=sort_key):
        if processed >= max_rows:
            break
        fetches = needs_fetch(row["url"])
        if fetches and fetched_waits >= max_rows:
            continue  # enough page loads spent on rows that only wait: the next run looks at these again
        if row["tier"] in skipped_tiers:
            continue
        direct = classify_url(row["url"])
        if direct and urlparse(direct.apply_url).netloc in waiting:
            behind[urlparse(direct.apply_url).netloc] += 1
            continue
        result = _about(_process(env, row, dry_run, None), row)
        if result.reason in WAIT_REASONS:  # nothing was claimed or visited: the next row may be fine
            fetched_waits += fetches
            if result.host in waiting:
                behind[result.host] += 1
            else:
                waiting[result.host] = result
                results.append(result)
            continue
        env.log(result)
        results.append(result)
        if result.kind == "refused":
            if result.reason in STOP_CODES:
                break
            if result.reason in TIER_CAP_CODES:
                skipped_tiers.add(TIER_CAP_CODES[result.reason])
            continue  # company_busy, blocked, not_claimable, not_found: the next row may be fine
        if result.reason == W.SAME_COMPANY:
            continue
        processed += 1
        if not dry_run and env.breaker.tripped:
            break
    for host, result in waiting.items():
        if behind[host]:
            more = "1 more row waits" if behind[host] == 1 else f"{behind[host]} more rows wait"
            result.detail = f"{result.detail}; {more} for this site"[:DETAIL_MAX]
        env.log(result)
    return results


ROOT = Path(__file__).resolve().parents[1]
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/141.0.0.0 Safari/537.36")
ASSIST_WAIT_S = 20 * 60  # how long the browser waits for the person's choice before the row becomes `outcome unknown`
ASSIST_NOTICE = ("assist: the form is filled in the browser window; the person checks it, presses Submit there and "
                 f"answers in the bar at the top of the page (waiting up to {ASSIST_WAIT_S // 60} minutes)")
OBSERVED_TEXT_CHARS = 2000
# What `status` calls each logged kind of today, in this order.
TODAY_WORDS = {"sent": "sent", "queued": "to the queue", "ignored": "skipped", "unknown": "outcome unknown",
               "refused": "not taken by the server", "waiting": "waiting for a paused or busy site"}
SHOWN = 10  # queue cases and sends `status` lists one by one; the rest are only counted
SENDING_ON = ("SENDING IS ON in the Sheet (control tab, enabled = yes): any tick can send on its own. "
              "Set enabled to no there when you are done.")
EXIT_CONFIG = 1
EXIT_BREAKER = 2


class ConfigError(Exception):
    """The sender cannot start: a missing or unusable config, profile or Playwright. `main` exits 1 with the message."""


def send_dir() -> Path:
    """Local sender state (git-ignored). Read at call time so a test can point it at a temp directory."""
    return Path(os.environ.get("JOBS_SEND_DIR") or ROOT / "data" / "send")


def _stamp(clock: Callable[[], float]) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(clock()))


def make_log(state: Path, clock: Callable[[], float] = time.time) -> Callable[[Result], None]:
    """One JSON line per result in `<state>/log.jsonl`: ts, id, kind, reason, detail, plus company and title when
    known. Never a token or a page body."""

    def log(result: Result) -> None:
        record = {"ts": _stamp(clock), "id": result.id, "kind": result.kind, "reason": result.reason,
                  "detail": result.detail}
        record.update((key, value) for key, value in (("company", result.company), ("title", result.title)) if value)
        state.mkdir(parents=True, exist_ok=True)
        with (state / "log.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    return log


def _sync_playwright():
    from playwright.sync_api import sync_playwright

    return sync_playwright


def make_new_page(assist: bool) -> Callable:
    """`new_page()`: a context manager yielding a page of a fresh browser and context (one per row), headless unless
    `assist`, with a standard Chrome user agent. The browser closes on any exit, an exception included."""

    @contextlib.contextmanager
    def new_page():
        with _sync_playwright()() as playwright:
            browser = playwright.chromium.launch(headless=not assist)
            try:
                yield browser.new_context(user_agent=USER_AGENT).new_page()
            finally:
                browser.close()

    return new_page


def make_client() -> SenderClient:
    try:
        J.SheetBackend(CONFIG)._load()  # SenderClient reads the file lazily; fail here, before any row is touched
    except J.JobsError as exc:
        raise ConfigError(str(exc)) from exc
    return SenderClient(CONFIG)


def build_env(assist: bool = False) -> Env:
    """Everything a run needs, checked before the first claim. Raises ConfigError with a message for the person."""
    state = send_dir()
    client = make_client()
    try:
        identity = load_identity()
    except (ValueError, OSError) as exc:
        raise ConfigError(f"profile.md is not usable: {exc}") from exc
    try:
        _sync_playwright()
    except ImportError as exc:
        raise ConfigError("Playwright is not installed: pip install playwright, then playwright install chromium") from exc
    try:
        answers = client.answers()
    except SenderError as exc:
        raise ConfigError(f"could not read the answers tab: {exc.code}") from exc
    return Env(client=client, adapters=ADAPTERS, new_page=make_new_page(assist), limiter=Limiter(state / "state.json"),
               breaker=Breaker(state / "state.json"), index=ResolvedIndex(state / "resolved.json"), identity=identity,
               answers=answers, fetch=jd.fetch, sleep=time.sleep, log=make_log(state))


def _printable(value: str) -> str:
    """The text with any character UTF-8 cannot hold (a lone surrogate from a broken page) replaced by `?`."""
    return value.encode("utf-8", errors="replace").decode("utf-8")


def _observe(adapter: Adapter, page) -> dict[str, str]:
    """The page's full URL and the first OBSERVED_TEXT_CHARS of its visible text. Nothing here may fail the row: an
    unreadable page leaves empty values and an unencodable character becomes `?`."""
    try:
        url = _printable(str(page.url))
    except Exception:
        url = ""
    try:
        text = _printable(adapter.page_text(page)[:OBSERVED_TEXT_CHARS])
    except Exception:
        text = ""
    return {"url": url, "text": text}


def _observed_path(state: Path, ats: str, now: float) -> Path:
    """`observed-<ats>-<YYYYMMDD-HHMMSS>.json`, with `-2`, `-3`... when that name is taken: a run never overwrites one."""
    stem = f"observed-{ats}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}"
    path, n = state / f"{stem}.json", 1
    while path.exists():
        n += 1
        path = state / f"{stem}-{n}.json"
    return path


def _record_observed(adapter: Adapter, state: Path, before: dict[str, str], after: dict[str, str]) -> None:
    """What the form page and the page after Submit looked like, for Task 10 to turn into SIGNALS. `before` was taken
    when the form was filled, `after` when the person answered. The form may already be sent when this runs, so
    nothing here may fail the row: a file that cannot be written only warns."""
    now = time.time()
    record = {"ats": adapter.name, "before": before, "after": after, "ts": _stamp(lambda: now)}
    try:
        path = _observed_path(state, adapter.name, now)
        J.atomic_write(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    except Exception as exc:
        print(f"could not write the observed-{adapter.name} file: {exc}", file=sys.stderr)


def _confirm_in_browser(page) -> str | None:
    """The person's answer from the bar shown in the visible browser, or None when the browser closed or the wait
    ran out. Never reads stdin: the command works when an agent launches it in the background."""
    return ChoicePanel(page).wait(ASSIST_WAIT_S)


def _assisted(env: Env, adapter: Adapter, page, plan, lang: str, note: tuple[str, str] | None, host: str,
              out: Callable[..., Result], *, confirm: Callable[..., str | None], state: Path | None) -> Result:
    used, early = _fill_form(adapter, page, plan, note, out)
    if early:
        return early
    before = _observe(adapter, page)  # the filled form, before the person presses Submit
    print(ASSIST_NOTICE, flush=True)
    try:
        choice = confirm(page)
    except Exception as exc:  # the person had the filled form in front of them: it may have gone out
        return out("unknown", "queue_unknown", "outcome unknown", f"assisted: the browser question failed: {_brief(exc)}")
    after = _observe(adapter, page)
    state = state or send_dir()
    if choice == CHOICE_SENT:
        # The person saw it go through: record it first. The local bookkeeping cannot change that outcome. The detail
        # marks the send as assisted in log.jsonl and the `sent` tab (the dashboard reads the `assisted:` prefix).
        result = out("sent", "sent", "", "assisted: the person saw it go through",
                     channel=f"ats-form:{adapter.name} (assisted)", ats=adapter.name, lang=lang, text=used)
        _bookkeeping(env, result.id, "observed", _record_observed, adapter, state, before, after)
        _bookkeeping(env, result.id, "record_send", env.limiter.record_send, host)
        return result
    if choice == CHOICE_NOT_SENT:
        return out("queued", "failed", "send failed", W.NOT_SENT_BY_PERSON)
    # Not sure, or no answer before the browser closed or the wait ran out: the form may have gone out, so the row
    # waits in the queue as `outcome unknown` and is never retried on its own.
    if choice != CHOICE_NOT_SURE:
        return out("unknown", "queue_unknown", "outcome unknown",
                   f"assisted: no answer in the browser (closed, or {ASSIST_WAIT_S // 60} minutes passed)")
    result = out("unknown", "queue_unknown", "outcome unknown", "assisted: the person was not sure it went through")
    if after["text"]:  # the page could still be read: what it showed helps find the confirmation signals
        _bookkeeping(env, result.id, "observed", _record_observed, adapter, state, before, after)
    return result


def assist(env: Env, row: dict, *, confirm: Callable[..., str | None] | None = None,
           state_dir: Path | None = None) -> Result:
    """Claim and fill one row exactly as `process_row` does, then hand the visible browser to the person: this never
    calls `adapter.submit`. The person presses Submit and answers in the bar the browser shows (`confirm`, a callable
    of the page that returns a CHOICE_* or None). `It went through` finishes the row as sent (channel
    `ats-form:<ats> (assisted)`) and saves a new `observed-<ats>-<date and time>.json` with the page before and
    after Submit; `I did not send it` finishes it as `send failed`; `Not sure`, a closed browser or no answer within
    ASSIST_WAIT_S puts it in the queue as `outcome unknown` (with the observed file when the page is readable)."""
    return process_row(env, row, assisted=functools.partial(_assisted, confirm=confirm or _confirm_in_browser,
                                                            state=state_dir))


def _time_left(seconds: float) -> str:
    hours, minutes = divmod(int(seconds) // 60, 60)
    return f"{hours}h {minutes}m left"


def _who(rid: str, company: str = "", title: str = "") -> str:
    about = ", ".join(part for part in (company, title) if part)
    return f"{rid} ({about})" if about else rid


def _log_records(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else ():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append({key: str(value) for key, value in record.items()})
    return records


def _case_state(decision: str) -> str:
    """`released` (the server gives the row back to the sender), `closed` (the user took it) or `open`: compared like
    the server does (apps-script/Code.gs, queueState_), trimmed and in any case."""
    lower = decision.strip().lower()
    if lower == "send as is" or lower.startswith("answer:"):
        return "released"
    return "closed" if lower in ("manual", "ignore") else "open"


def _latest_cases(client) -> dict[str, dict]:
    """id -> the LATEST queue row of that id, the one the server reads."""
    return {str(case.get("id", "")): {key: str(value) for key, value in case.items()} for case in client.queue()}


def _case_options(case: dict) -> str:
    """The case's own `options` cell, or the words the sender writes today for its reason and detail."""
    return case.get("options", "").strip() or W.options(case.get("reason", ""), case.get("detail", ""))


def _case_line(case: dict) -> str:
    line = f"{_who(case['id'], case.get('company', ''), case.get('title', ''))}: {case.get('reason', '')}"
    line += f", {case['detail']}" if case.get("detail") else ""
    if case.get("decision", "").strip():
        line += (f" (the decision `{case['decision'].strip()}` is not one the sender reads; the options are: "
                 f"{_case_options(case)})")
    return line


def _sending_lines(client) -> list[str]:
    try:
        control = client.control()
    except SenderError as exc:
        return [f"Sending: unknown, the control tab could not be read ({exc.code})"]
    lines = [SENDING_ON if control.enabled else
             "Sending: OFF in the Sheet (control tab, enabled = no): nothing is claimed or sent; dry runs still work"]
    lines.append(f"Window: {control.window}" if control.window.strip() else
                 "Window: none set in the control tab, so the server refuses every claim")
    caps = [f"{control.raw[key]} {label}" for key, label in (("cap_low", "low a day"), ("cap_mid", "mid a day"),
                                                             ("per_hour", "an hour")) if control.raw.get(key, "").strip()]
    if caps:
        lines.append("Caps (kept by the server): " + ", ".join(caps))
    return lines


def _today_lines(records: list[dict], now: float) -> list[str]:
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    today = [record for record in records if record.get("ts", "")[:10] == day]
    counts = Counter(record.get("kind") for record in today)
    done = ", ".join(f"{counts[kind]} {words}" for kind, words in TODAY_WORDS.items() if counts[kind])
    lines = [f"Today on this PC ({day}, from the local log): {done or 'nothing yet'}"]
    sent = [record for record in today if record.get("kind") == "sent"]
    for record in sent[:SHOWN]:
        assisted = " (assisted)" if record.get("detail", "").startswith("assisted:") else ""
        lines.append(f"  sent: {_who(record.get('id', ''), record.get('company', ''), record.get('title', ''))}{assisted}")
    if len(sent) > SHOWN:
        lines.append(f"  and {len(sent) - SHOWN} more sent")
    return lines


def _queue_lines(client) -> list[str]:
    try:
        cases = [case for case in _latest_cases(client).values() if _case_state(case.get("decision", "")) == "open"]
    except SenderError as exc:
        return [f"Waiting for you in the queue tab: unknown, it could not be read ({exc.code})"]
    if not cases:
        return ["Waiting for you in the queue tab: nothing"]
    reasons = Counter(case.get("reason", "") for case in cases)
    lines = [f"Waiting for you in the queue tab: {len(cases)} ("
             + ", ".join(f"{n} {reason}" for reason, n in reasons.most_common()) + ")"]
    lines += [f"  {_case_line(case)}" for case in cases[:SHOWN]]
    if len(cases) > SHOWN:
        lines.append(f"  and {len(cases) - SHOWN} more")
    return lines


def _technical(records: list[dict], n: int) -> list[str]:
    """The last `n` technical failures in the log (the ones the breaker counts), oldest first."""
    failures = [record for record in records if record.get("kind") in ("queued", "unknown")
                and record.get("reason") in TECHNICAL and record.get("detail") != ORPHAN_DETAIL]
    return [f"  {_who(record.get('id', ''), record.get('company', ''), record.get('title', ''))}: "
            f"{record.get('reason', '')}, {record.get('detail', '')}" for record in failures[-n:]] if n > 0 else []


def _breaker_lines(state: Path, records: list[dict]) -> list[str]:
    breaker = Breaker(state / "state.json")
    try:
        tripped, fails = breaker.tripped, breaker.fails
    except LimitsError as exc:
        return [f"Breaker: unknown, {exc}"]
    if tripped:
        head = (f"Breaker: TRIPPED, {fails} of {MAX_FAILS} failures in a row: nothing is claimed until you check the "
                "causes and run: python scripts/send.py resume")
    else:
        head = f"Breaker: ok, {fails} of {MAX_FAILS} failures in a row (at {MAX_FAILS} it stops every send)"
    return [head] + _technical(records, fails)


def _paused_lines(state: Path, now: float) -> list[str]:
    try:
        pauses = Limiter(state / "state.json", clock=lambda: now).pauses()
    except LimitsError as exc:
        return [f"Paused sites: unknown, {exc}"]
    if not pauses:
        return ["Paused sites: none"]
    lines = ["Paused sites (this PC does not visit them until then):"]
    for host, (until, why) in sorted(pauses.items()):
        lines.append(f"  {host}: until {_clock(until)} ({_time_left(until - now)})" + (f", because {why}" if why else ""))
    lines.append("  to lift one early: python scripts/send.py unpause <host>")
    return lines


def status_report(client, state: Path, now: float) -> str:
    """In plain words: whether sending is on and when, what this PC did today, what waits for you in the queue tab,
    the breaker and the paused sites. Reads the control and queue tabs and the local state; never a token."""
    records = _log_records(state / "log.jsonl")
    return "\n".join(_sending_lines(client) + _today_lines(records, now) + _queue_lines(client)
                     + _breaker_lines(state, records) + _paused_lines(state, now))


def _line(result: Result) -> str:
    """One result for a person: who, what happened and what comes next."""
    detail = f": {result.detail}" if result.detail else ""
    kind, reason = result.kind, result.reason
    if kind == "sent":
        what = "sent" + (f" ({result.detail})" if result.detail else "")
    elif kind == "queued":
        what = f"waits for you in the queue tab, {reason}{detail}"
    elif kind == "ignored":
        what = f"skipped, {reason}{detail}"
    elif kind == "unknown":
        what = f"outcome unknown{detail}. Check your mail or the company page before you decide in the queue tab"
    elif kind == "refused":
        what = f"not taken, {W.refusal(reason)}"
    elif kind == "waiting":
        what = f"not taken now, {result.detail}; a later run tries again"
    elif reason == "dry run":
        what = f"dry run, ready to send ({result.detail})"
    elif reason in WAIT_REASONS:
        what = f"dry run, a real run would wait: {result.detail}"
    else:
        what = f"dry run, a real run would stop here: {reason}{detail}"
    return f"{_who(result.id, result.company, result.title)}: {what}"


def _not_listed(client, rid: str) -> str:
    """Why `one <id>` finds no row in the sender's list. The server hides a row with an open queue case, so the queue
    tab tells that case apart; the other reasons cannot be told apart from here and are listed together."""
    others = (f"{rid} is not in the sender's list: the Sheet has no row with this id, or the row is not ready for the "
              "sender (it must be mid or low, triaged with a `triage PASS` note, and not sent yet)")
    try:
        case = _latest_cases(client).get(rid)
    except SenderError as exc:
        return others + f", or it has an open case in the queue tab (the queue could not be read: {exc.code})"
    if case is None:
        return others
    who = _who(rid, case.get("company", ""), case.get("title", ""))
    state = _case_state(case.get("decision", ""))
    if state == "open":
        reason, detail = case.get("reason", ""), case.get("detail", "")
        options = _case_options(case)
        return (f"{who} has an open case in the queue tab ({reason}: {detail}): write your decision there first. "
                f"Options: {options}")
    if state == "closed":
        return f"{who} was closed in the queue tab with `{case['decision'].strip()}`: the sender leaves it alone"
    return others


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_usage(sys.stderr)
        print(f"send.py: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_CONFIG)  # exit 2 means "the breaker is tripped" here, so a usage error is a 1


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="send.py", description="Deterministic sender: claims triaged rows and fills the real form.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    tick_parser = sub.add_parser("tick", help="claim and process up to --max rows in rank order")
    tick_parser.add_argument("--max", type=int, default=3, metavar="N", help="rows to process (default 3)")
    tick_parser.add_argument("--dry-run", action="store_true", help="open the real pages and show the plan; send nothing")
    one = sub.add_parser("one", help="process one row by id")
    one.add_argument("id")
    mode = one.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="open the real page and show the plan; send nothing")
    mode.add_argument("--assist", action="store_true",
                      help="fill the form in a visible browser; you press Submit and answer in the browser")
    sub.add_parser("status", help="sending on or off, today's results, the queue, the breaker and the paused sites")
    sub.add_parser("resume", help="reset the breaker after checking why it tripped")
    unpause = sub.add_parser("unpause", help="lift the pause of one site early")
    unpause.add_argument("host", help="the site as status shows it, e.g. jobs.ashbyhq.com")
    return parser


def _remind_sending_on(client, control: Control | None = None) -> None:
    """After a run that could send: say so when sending is still on, so it is not left on by mistake."""
    try:
        if (control or client.control()).enabled:
            print(SENDING_ON)
    except SenderError:
        pass


def _tick_command(args: argparse.Namespace) -> int:
    env = build_env(False)
    control = None
    if args.dry_run:
        print("DRY RUN: nothing sent")
    else:
        control = env.client.control()
    results = tick(env, max_rows=args.max, dry_run=args.dry_run, control=control)
    for result in results:
        print(_line(result))
    if not results:
        if control is not None and not control.enabled:
            print("nothing processed: sending is off in the Sheet (control tab, enabled = no)")
        else:
            print("nothing processed: no triaged row is waiting for the sender")
    if not args.dry_run and env.breaker.tripped:
        print("breaker tripped: check the causes with: python scripts/send.py status, then run: "
              "python scripts/send.py resume")
    if control is not None:
        _remind_sending_on(env.client, control)
    return 0


def _one_command(args: argparse.Namespace) -> int:
    env = build_env(args.assist)
    found = next((r for r in env.client.rows() if r["id"] == args.id), None)
    if found is None:
        print(f"send.py: {_not_listed(env.client, args.id)}", file=sys.stderr)
        return EXIT_CONFIG
    if args.dry_run:
        print("DRY RUN: nothing sent")
    result = assist(env, found) if args.assist else process_row(env, found, dry_run=args.dry_run)
    print(_line(result))
    if not args.dry_run:
        _remind_sending_on(env.client)
    return 0


def main(argv: list[str] | None = None) -> int:
    """0 when it finished (queued rows are normal), 1 when the configuration or state is unusable, 2 when the breaker
    is tripped and a `tick` or `one` without --dry-run was asked for."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # --help is 0, a usage error is 1
        return exc.code if isinstance(exc.code, int) else 0
    state = send_dir()
    try:
        if args.command == "resume":
            try:
                Breaker(state / "state.json").reset()
            except LimitsError as exc:  # a corrupt file is never deleted for the person
                print(f"send.py: could not reset the breaker: {exc}", file=sys.stderr)
                return EXIT_CONFIG
            print("breaker reset: the sender can claim again")
            return 0
        if args.command == "unpause":
            lifted = Limiter(state / "state.json").unpause(args.host)
            print(f"{args.host}: pause lifted, the next run may visit it" if lifted else
                  f"{args.host} was not paused (status lists the paused sites)")
            return 0
        if args.command == "status":
            print(status_report(make_client(), state, time.time()))
            return 0
        if not args.dry_run and Breaker(state / "state.json").tripped:
            causes = _technical(_log_records(state / "log.jsonl"), MAX_FAILS)
            print("\n".join([f"send.py: the breaker is tripped ({MAX_FAILS} technical failures in a row). "
                             "Check the causes, then run: python scripts/send.py resume"] + causes), file=sys.stderr)
            return EXIT_BREAKER
        return _tick_command(args) if args.command == "tick" else _one_command(args)
    except (ConfigError, LimitsError) as exc:
        print(f"send.py: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except SenderError as exc:
        print(f"send.py: the Sheet web app gave no usable answer: {exc.code}", file=sys.stderr)
        return EXIT_CONFIG


if __name__ == "__main__":
    sys.exit(main())
