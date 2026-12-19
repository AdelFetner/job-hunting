"""Playwright adapters for Greenhouse and Ashby (spec §6 to §8, plan Task 6). No model, no network of its own.

An adapter wraps one ATS form: open the page, read its fields, fill and upload, submit, and judge the outcome. It takes
a Playwright sync `page` and never imports Playwright at module level, so importing this module needs no browser.
Only `submit` clicks Submit. `signals` are the URL fragments and page texts that prove a submission went through;
they stay empty until they are observed on a real submission (plan decision 6), so `outcome` never says `sent` before.

`ChoicePanel` is the assisted run's question, asked in the visible browser instead of a terminal: a bar at the top of
the page where the person says whether the form went out after pressing Submit themselves.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from sendforms import Field, parse_fields
from sendresolve import Posting

INPUT_WAIT_MS = 4000  # how long `open` waits for the first <input>, and `description` for the posting text
DESCRIPTION_MIN_CHARS = 500  # visible body text that means a posting overview has rendered, not only its header
ACTION_TIMEOUT_MS = 10_000  # per fill, upload or click; Playwright's default of 30 s hides a stuck form

_FIELDS_JS = """() => {
  const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const label = (e) => (e.labels && e.labels.length)
    ? clean(e.labels[0].textContent)
    : clean(e.getAttribute('aria-label') || e.getAttribute('placeholder'));
  const visible = (e) => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  return [...document.querySelectorAll('input, select, textarea')].map((e) => ({
    tag: e.tagName.toLowerCase(), type: e.type, name: e.name, id: e.id, label: label(e).slice(0, 120),
    role: e.getAttribute('role') || '', maxlength: e.maxLength > 0 ? e.maxLength : null,
    required: e.required || e.getAttribute('aria-required') === 'true',
    options: e.tagName === 'SELECT' ? [...e.options].map((o) => clean(o.text)) : null,
    accept: e.getAttribute('accept'), visible: visible(e)}));
}"""
_CAPTCHA_JS = """() => [...document.querySelectorAll('iframe')].some(f => {
  if (!/recaptcha|hcaptcha|turnstile|challenges\\.cloudflare/.test(f.src)) return false;
  const r = f.getBoundingClientRect(), s = getComputedStyle(f);
  return r.width > 200 && r.height > 200 && s.visibility !== 'hidden' && s.display !== 'none';
})"""
_ERRORS = re.compile(r"this field is required|please (fill|complete|enter)|is required|invalid", re.I)
_ASHBY_SUBMIT = re.compile(r"^Submit")
_ASHBY_APPLICATION = re.compile(r"/application/?$")

CHOICE_SENT, CHOICE_NOT_SENT, CHOICE_NOT_SURE = "sent", "not sent", "not sure"
CHOICES = (CHOICE_SENT, CHOICE_NOT_SENT, CHOICE_NOT_SURE)
CHOICE_POLL_MS = 250  # how often the wait looks for a closed browser; a choice is picked up within this time
_CHOICE_BINDING = "jobsAssistChoice"
_PANEL_WORLD = "jobs-assist"
# The bar runs in an isolated world of its own (a DevTools protocol feature): it shares the page's DOM but none of its
# JavaScript. The page's scripts cannot see the binding the bar answers through, cannot hook the functions the bar
# builds itself with and cannot reach its listeners, whether they ran before the bar or after it. A choice also needs
# a real click or key press (`isTrusted`): a script's click() or dispatchEvent is not the person.
# The bar lives in a closed shadow root on <html>, outside <body>: the page's CSS cannot reach it, Playwright's
# `inner_text("body")` (the observed page text) does not include it, and it sits above everything (top z-index). The
# page gets a top padding as tall as the bar, so the bar never covers the top of the page or its Submit button.
# `now` mounts the bar at once (the filled form, long hydrated); a new document (the page after Submit) gets it a
# second after `load`, so a page that hydrates its whole document (React) never sees a node it did not render. A
# timer puts it back if the page removes it. Styles go through CSSOM, which a strict style-src CSP does not block.
_PANEL_JS = """(now) => {
  if (window.top !== window.self || window.__jobsAssistPanel) return;
  window.__jobsAssistPanel = true;
  const labels = {'sent': 'It went through', 'not sent': 'I did not send it', 'not sure': 'Not sure'};
  const css = `
    .bar { box-sizing: border-box; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px;
      padding: 10px 16px; background: #111827; color: #f9fafb; border-bottom: 3px solid #f59e0b;
      box-shadow: 0 2px 10px rgba(0, 0, 0, .4); font: 14px/1.4 system-ui, "Segoe UI", sans-serif; }
    .text { flex: 1 1 380px; margin: 0; }
    .buttons { display: flex; flex-wrap: wrap; gap: 8px; }
    button { font: inherit; font-weight: 600; padding: 7px 14px; border: 0; border-radius: 6px; cursor: pointer; }
    button[data-choice="sent"] { background: #16a34a; color: #fff; }
    button[data-choice="not sent"] { background: #dc2626; color: #fff; }
    button[data-choice="not sure"] { background: #e5e7eb; color: #111827; }
    button:disabled { opacity: .5; cursor: default; }
    button:focus-visible { outline: 3px solid #f59e0b; outline-offset: 2px; }`;
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const host = document.createElement('jobs-assist-panel');
  const place = {all: 'initial', display: 'block', position: 'fixed', top: '0', left: '0', right: '0',
                 'z-index': '2147483647'};
  for (const [key, value] of Object.entries(place)) host.style.setProperty(key, value, 'important');
  const root = host.attachShadow({mode: 'closed'});
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(css);
  root.adoptedStyleSheets = [sheet];
  const bar = el('div', 'bar');
  bar.setAttribute('role', 'region');
  bar.setAttribute('aria-label', 'Job application check');
  const text = el('p', 'text');
  text.append(el('b', '', 'Check before you send: '),
    'the location, every answer and the cover letter. Then press the form\\'s Submit button yourself, and tell ' +
    'the sender what happened:');
  const box = el('div', 'buttons');
  const buttons = [];
  const pick = (event, choice) => {
    if (!event.isTrusted) return;  // a script's click() or dispatchEvent is not the person
    try {
      window.jobsAssistChoice(choice);  // this world's binding: the page has no way to it
      buttons.forEach((b) => { b.disabled = true; });
      text.textContent = `Saved: ${labels[choice]}. This window closes by itself.`;
    } catch (error) {
      text.textContent = 'The choice was not saved. Try again.';
    }
  };
  for (const [choice, label] of Object.entries(labels)) {
    const button = el('button', '', label);
    button.type = 'button';
    button.dataset.choice = choice;  // for the colors only: the choice sent is the one bound here
    button.addEventListener('click', (event) => pick(event, choice));
    buttons.push(button);
  }
  box.append(...buttons);
  bar.append(text, box);
  root.append(bar);
  new ResizeObserver(() => {
    const height = `${Math.ceil(bar.getBoundingClientRect().height)}px`;
    document.documentElement.style.setProperty('padding-top', height, 'important');
    document.documentElement.style.setProperty('scroll-padding-top', height, 'important');
  }).observe(bar);
  const mount = () => {
    if (!host.isConnected && document.documentElement) document.documentElement.appendChild(host);
  };
  let started = false;
  const start = () => {
    if (started) return;
    started = true;
    mount();
    setInterval(mount, 1000);
  };
  if (now) return start();
  const later = () => setTimeout(start, 1000);
  if (document.readyState === 'complete') later(); else window.addEventListener('load', later);
  setTimeout(start, 10000);  // a page whose load event never fires still gets the bar
}"""


def _wait_for_input(page: Any) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        page.wait_for_selector("input", state="attached", timeout=INPUT_WAIT_MS)
    except PlaywrightTimeout:
        pass  # a closed or empty posting has no input: the caller reads what is there


def _wait_for_text(page: Any) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        page.wait_for_function("(n) => document.body && document.body.innerText.trim().length >= n",
                               arg=DESCRIPTION_MIN_CHARS, timeout=INPUT_WAIT_MS)
    except PlaywrightTimeout:
        pass  # a short or closed posting never gets that long: the caller reads what is there


def _css(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _locate(page: Any, field: Field) -> Any:
    """By id (Ashby ids are UUIDs with hyphens, so an attribute selector), else by name."""
    if field.id:
        return page.locator(f'[id="{_css(field.id)}"]')
    if field.name:
        return page.locator(f'[name="{_css(field.name)}"]')
    raise ValueError(f"cannot locate field {field.label!r}: it has no id and no name")


class Adapter:
    name: str
    form_selector: str  # the region that holds the application form: where error texts and `aria-invalid` count
    description_navigates: bool  # True when `description` visits another page, which pacing must count
    signals: dict[str, list[str]]

    def open(self, page: Any, posting: Posting) -> int:
        """Navigate to the posting and return the HTTP status of the main navigation, 0 when there was no response."""
        response = page.goto(posting.apply_url, wait_until="domcontentloaded")
        _wait_for_input(page)
        return response.status if response else 0

    def page_text(self, page: Any) -> str:
        return page.inner_text("body")

    def description(self, page: Any, posting: Posting) -> str:
        """The text that describes the job, for the eligibility, language and note checks. It leaves the page where
        `read`, fill and submit can still use it: on the application form."""
        raise NotImplementedError

    def read(self, page: Any) -> list[Field]:
        return parse_fields({"fields": page.evaluate(_FIELDS_JS)})

    def fill_text(self, page: Any, field: Field, value: str) -> None:
        box = _locate(page, field)
        box.scroll_into_view_if_needed(timeout=ACTION_TIMEOUT_MS)
        box.fill(value, timeout=ACTION_TIMEOUT_MS)

    def upload(self, page: Any, field: Field, path: Path) -> None:
        _locate(page, field).set_input_files(str(path), timeout=ACTION_TIMEOUT_MS)

    def fill_note(self, page: Any, note: str) -> bool:
        raise NotImplementedError

    def submit(self, page: Any) -> None:
        raise NotImplementedError

    def captcha_challenge(self, page: Any) -> bool:
        return bool(page.evaluate(_CAPTCHA_JS))

    def has_signals(self) -> bool:
        return any(s for key in ("url", "text") for s in self.signals.get(key, []))

    def submit_present(self, page: Any) -> bool:
        raise NotImplementedError

    def form_has_error(self, page: Any) -> bool:
        """A field marked `aria-invalid="true"` or an error text inside the application form region."""
        region = page.locator(self.form_selector)
        if region.count() == 0:
            return False
        if page.locator(f'{self.form_selector} [aria-invalid="true"]').count() > 0:
            return True
        return any(_ERRORS.search(text) for text in region.all_inner_texts())

    def outcome(self, page: Any) -> str:
        """`sent` when a configured signal is on the page; `not_sent` only when the application form is still there
        (the submit control is present) and shows an error; else `unknown`.

        Error words elsewhere on the page say nothing about this submission, and calling a form that may have been
        submitted "not sent" would let a later `send as is` duplicate it.
        """
        url, text = page.url, self.page_text(page)
        if any(s and s in url for s in self.signals.get("url", [])) \
                or any(s and s in text for s in self.signals.get("text", [])):
            return "sent"
        if self.submit_present(page) and self.form_has_error(page):
            return "not_sent"
        return "unknown"


class Greenhouse(Adapter):
    name = "greenhouse"
    signals = {"url": [], "text": []}
    form_selector = "form"
    description_navigates = False

    def description(self, page: Any, posting: Posting) -> str:
        """The application page of a Greenhouse board is the posting itself."""
        return self.page_text(page)

    def fill_note(self, page: Any, note: str) -> bool:
        """Reveal the cover letter text area with the "Enter manually" button and fill it. False without that button."""
        button = page.locator('[data-testid="cover_letter-text"]')
        if button.count() == 0:
            return False
        button.click(timeout=ACTION_TIMEOUT_MS)
        page.locator("#cover_letter_text").fill(note, timeout=ACTION_TIMEOUT_MS)
        return True

    def submit_present(self, page: Any) -> bool:
        return page.locator("button[type=submit]").count() > 0

    def submit(self, page: Any) -> None:
        page.locator("button[type=submit]").click(timeout=ACTION_TIMEOUT_MS)


class Ashby(Adapter):
    name = "ashby"
    signals = {"url": [], "text": []}
    form_selector = ".ashby-application-form-container"
    description_navigates = True

    def description(self, page: Any, posting: Posting) -> str:
        """The application page is a header and form labels: the job text is on the overview page, which is the same
        URL without `/application`. Open it in the same page, read it, and go back to the application form. A
        navigation failure is an exception here, before any click: the caller records it as `send failed`."""
        page.goto(_ASHBY_APPLICATION.sub("", posting.apply_url), wait_until="domcontentloaded")
        _wait_for_text(page)
        text = self.page_text(page)
        page.goto(posting.apply_url, wait_until="domcontentloaded")
        _wait_for_input(page)
        return text

    def fill_note(self, page: Any, note: str) -> bool:
        """Ashby forms have no free text entry for a note: it is sent without one (plan decision 3)."""
        return False

    def submit_present(self, page: Any) -> bool:
        return page.get_by_role("button", name=_ASHBY_SUBMIT).count() > 0

    def submit(self, page: Any) -> None:
        page.get_by_role("button", name=_ASHBY_SUBMIT).click(timeout=ACTION_TIMEOUT_MS)


ADAPTERS: dict[str, Adapter] = {a.name: a for a in (Greenhouse(), Ashby())}


class ChoicePanel:
    """The bar that asks the person, in the browser they already see, what happened after they pressed Submit:
    `It went through`, `I did not send it` or `Not sure`. It shows on the page now, on every later document of that
    page (the page after Submit included) and on any page the context opens afterwards (a Submit that opens a new tab).
    It runs in an isolated world through the DevTools protocol, so it needs Chromium, the browser the sender launches."""

    def __init__(self, page: Any) -> None:
        self.choice: str | None = None
        self._context = page.context
        self._show(page, now=True)
        self._context.on("page", self._show_on_new_page)

    def _show(self, page: Any, now: bool) -> None:
        session = self._context.new_cdp_session(page)
        session.on("Runtime.bindingCalled", self._record)
        # Without these the binding never reaches the named world and its calls are not reported.
        session.send("Runtime.enable")
        session.send("Page.enable")
        session.send("Runtime.addBinding", {"name": _CHOICE_BINDING, "executionContextName": _PANEL_WORLD})
        session.send("Page.addScriptToEvaluateOnNewDocument",
                     {"source": f"({_PANEL_JS})(false)", "worldName": _PANEL_WORLD})
        frame = session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
        world = session.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": _PANEL_WORLD})
        shown = session.send("Runtime.evaluate", {"expression": f"({_PANEL_JS})({json.dumps(now)})",
                                                  "contextId": world["executionContextId"]})
        if "exceptionDetails" in shown:
            raise RuntimeError(f"the bar could not be shown: {shown['exceptionDetails'].get('text', '')}")

    def _show_on_new_page(self, page: Any) -> None:
        from playwright.sync_api import Error as PlaywrightError

        try:
            self._show(page, now=False)
        except (PlaywrightError, RuntimeError):
            # The new page closed before the bar got there, or it is not a web page (an image or an XML file opened
            # in a tab) and has nowhere to put the bar. Either way the bar stays on the other pages and the wait
            # goes on; an error here would escape the context's page listener and break the run.
            pass

    def _record(self, event: dict) -> None:
        """A `Runtime.bindingCalled` event. Only the bar's world has the binding; the first of the three choices
        counts and anything else is ignored."""
        if self.choice is None and event.get("name") == _CHOICE_BINDING and event.get("payload") in CHOICES:
            self.choice = event["payload"]

    def wait(self, timeout_s: float, clock: Callable[[], float] = time.monotonic) -> str | None:
        """The person's choice, or None when every page of the context closed (or the browser did) or `timeout_s`
        passed first. Playwright delivers the choice only while it waits, so this polls with `wait_for_timeout` on
        an open page; when that page closes (the person closed the form's tab), it goes on with the others."""
        from playwright.sync_api import Error as PlaywrightError

        deadline = clock() + timeout_s
        while self.choice is None:
            left = deadline - clock()
            pages = [p for p in self._context.pages if not p.is_closed()]
            if left <= 0 or not pages:
                break
            try:
                pages[0].wait_for_timeout(min(CHOICE_POLL_MS, left * 1000))
            except PlaywrightError:
                if not pages[0].is_closed():  # the page is still there, so the browser itself went away
                    break
        return self.choice
