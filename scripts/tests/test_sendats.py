"""sendats.py: Greenhouse and Ashby adapters on saved HTML (`page.set_content`) and route-fulfilled fake URLs.

Every page aborts any http(s) request it makes unless a test fulfills it, so nothing here reaches the network.
Skipped when Playwright is not installed.
"""
from __future__ import annotations

import functools
import importlib.util
import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from unittest import mock

from support import SCRIPTS, tmpdir

import sendats as S
import sendforms as F
from sendresolve import Posting

HAVE_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None
FORMS = SCRIPTS / "tests" / "fixtures" / "forms"
FIXTURES = ("gh-sendable-lumimeds", "gh-custom-gitlab", "ashby-custom-canals", "ashby-sendable-atomic")
GH = S.ADAPTERS["greenhouse"]
ASHBY = S.ADAPTERS["ashby"]

# A listener in the capture phase that records which button was clicked and cancels the click's default action.
RECORD_CLICKS = """() => {
  window.clicked = [];
  document.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    window.clicked.push(b ? (b.id || b.textContent.trim()) : '?');
    e.preventDefault();
  }, true);
}"""


def html(name: str) -> str:
    return (FORMS / f"{name}.html").read_text(encoding="utf-8")


def dumped(name: str) -> list[F.Field]:
    return F.parse_fields(json.loads((FORMS / f"{name}.fields.json").read_text(encoding="utf-8")))


def posting(url: str, ats: str = "greenhouse") -> Posting:
    return Posting(ats, url, "key", "direct")


@unittest.skipUnless(HAVE_PLAYWRIGHT, "needs playwright")
class PageCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright

        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.pw.stop()

    def setUp(self) -> None:
        self.page = self.browser.new_page()
        self.page.route(re.compile(r"^https?://"), lambda route: route.abort())
        self.addCleanup(self.page.close)

    def load(self, name: str):
        self.page.set_content(html(name))
        return self.page


class ReadAndFill(PageCase):
    def test_read_lumimeds_has_the_identity_fields(self) -> None:
        got = {(f.id, f.required, f.kind) for f in GH.read(self.load("gh-sendable-lumimeds"))}
        self.assertLessEqual({("first_name", True, "text"), ("last_name", True, "text"), ("email", True, "text"),
                              ("resume", False, "file")}, got)

    def test_read_gitlab_questions_are_comboboxes(self) -> None:
        fields = GH.read(self.load("gh-custom-gitlab"))
        self.assertGreaterEqual(sum(f.kind == "combobox" for f in fields), 5)

    def test_read_canals_has_five_required_textareas(self) -> None:
        fields = ASHBY.read(self.load("ashby-custom-canals"))
        self.assertEqual(5, sum(f.kind == "textarea" and f.required for f in fields))

    def test_read_reproduces_the_committed_dump_of_each_form(self) -> None:
        for name in FIXTURES:
            with self.subTest(name):
                adapter = GH if name.startswith("gh-") else ASHBY
                self.assertEqual(dumped(name), adapter.read(self.load(name)))

    def test_read_select_lists_its_option_labels(self) -> None:
        self.page.set_content('<label for="s">Pick</label><select id="s" required><option>One</option>'
                              "<option>Two</option></select>")
        (field,) = GH.read(self.page)
        self.assertEqual(("select", "Pick", True, ("One", "Two")), (field.kind, field.label, field.required, field.options))

    def test_fill_text_sets_the_value_in_the_dom(self) -> None:
        page = self.load("gh-sendable-lumimeds")
        field = next(f for f in GH.read(page) if f.id == "first_name")
        GH.fill_text(page, field, "Alex")
        self.assertEqual("Alex", page.input_value("#first_name"))

    def test_fill_text_finds_an_ashby_field_by_its_uuid_id(self) -> None:
        page = self.load("ashby-custom-canals")
        field = next(f for f in ASHBY.read(page) if f.label == "LinkedIn URL")
        self.assertRegex(field.id, r"^[0-9a-f]{8}-")
        ASHBY.fill_text(page, field, "https://www.linkedin.com/in/x")
        self.assertEqual("https://www.linkedin.com/in/x", page.input_value(f'[id="{field.id}"]'))

    def test_fill_text_falls_back_to_the_name_without_an_id(self) -> None:
        self.page.set_content('<input name="a b"><input name="other">')
        field = F.Field("text", "Q", "", "a b", True, True)
        GH.fill_text(self.page, field, "x")
        self.assertEqual(["x", ""], self.page.eval_on_selector_all("input", "els => els.map(e => e.value)"))

    def test_fill_text_with_neither_id_nor_name_is_an_error(self) -> None:
        self.page.set_content("<input>")
        with self.assertRaises(ValueError):
            GH.fill_text(self.page, F.Field("text", "Q", "", "", True, True), "x")

    def test_upload_attaches_the_file_to_the_resume_input(self) -> None:
        page = self.load("gh-sendable-lumimeds")
        field = next(f for f in GH.read(page) if f.id == "resume")
        with tmpdir() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            GH.upload(page, field, pdf)
            self.assertEqual(["cv.pdf"], page.eval_on_selector("#resume", "e => [...e.files].map(f => f.name)"))
            self.assertEqual(0, page.eval_on_selector("#cover_letter", "e => e.files.length"))


class Actions(PageCase):
    GH_PAGE = """<form onsubmit="return false">
      <input id="first_name">
      <button type="button" id="cover" data-testid="cover_letter-text"
              onclick="document.getElementById('cover_letter_text').hidden = false">Enter manually</button>
      <textarea id="cover_letter_text" hidden></textarea>
      <button type="button" id="other">Other</button>
      <button type="submit" id="go">Submit application</button></form>"""
    ASHBY_PAGE = ('<button id="up">Upload File</button><button id="cancel">Cancel</button>'
                  '<button id="go"><span>Submit Application</span></button>')

    def arm(self, markup: str) -> None:
        self.page.set_content(markup)
        self.page.evaluate(RECORD_CLICKS)

    def test_greenhouse_submit_clicks_the_submit_button(self) -> None:
        self.arm(self.GH_PAGE)
        GH.submit(self.page)
        self.assertEqual(["go"], self.page.evaluate("window.clicked"))

    def test_ashby_submit_clicks_the_button_whose_text_starts_with_submit(self) -> None:
        self.arm(self.ASHBY_PAGE)
        ASHBY.submit(self.page)
        self.assertEqual(["go"], self.page.evaluate("window.clicked"))

    def test_submit_finds_exactly_one_button_on_each_saved_form(self) -> None:
        for name, expected in zip(FIXTURES, ("Submit application", "Submit application", "Submit Application",
                                              "Submit Application")):
            with self.subTest(name):
                page = self.load(name)
                page.evaluate(RECORD_CLICKS)
                (GH if name.startswith("gh-") else ASHBY).submit(page)
                self.assertEqual([expected], page.evaluate("window.clicked"))

    def test_nothing_but_submit_clicks_submit(self) -> None:
        self.arm(self.GH_PAGE)
        field = F.Field("text", "First Name*", "first_name", "", True, True)
        GH.read(self.page)
        GH.page_text(self.page)
        GH.fill_text(self.page, field, "Alex")
        GH.fill_note(self.page, "hello")
        GH.captcha_challenge(self.page)
        GH.outcome(self.page)
        self.assertNotIn("go", self.page.evaluate("window.clicked"))

    def test_greenhouse_has_a_cover_letter_text_entry_on_the_saved_forms(self) -> None:
        for name in ("gh-sendable-lumimeds", "gh-custom-gitlab"):
            with self.subTest(name):
                self.assertEqual(1, self.load(name).locator('[data-testid="cover_letter-text"]').count())

    def test_greenhouse_fill_note_reveals_and_fills_the_text_area(self) -> None:
        self.page.set_content(self.GH_PAGE)
        self.assertTrue(GH.fill_note(self.page, "Hello there"))
        self.assertEqual("Hello there", self.page.input_value("#cover_letter_text"))

    def test_greenhouse_fill_note_is_false_without_a_cover_letter_entry(self) -> None:
        self.page.set_content('<textarea id="cover_letter_text"></textarea><textarea id="why"></textarea>')
        self.assertFalse(GH.fill_note(self.page, "Hello"))
        self.assertEqual(["", ""], self.page.eval_on_selector_all("textarea", "els => els.map(e => e.value)"))

    def test_ashby_fill_note_is_false_and_leaves_every_textarea_empty(self) -> None:
        page = self.load("ashby-custom-canals")
        self.assertFalse(ASHBY.fill_note(page, "Hello"))
        self.assertEqual([""] * 6, page.eval_on_selector_all("textarea", "els => els.map(e => e.value)"))


class Open(PageCase):
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(S, "INPUT_WAIT_MS", 300)
        patcher.start()
        self.addCleanup(patcher.stop)

    def route(self, status: int, body: str = "x") -> None:
        self.page.route("https://jobs.example.test/**", lambda r: r.fulfill(status=status, body=body))

    def test_open_returns_the_http_status_of_the_navigation(self) -> None:
        for status in (429, 200, 403):
            with self.subTest(status=status):
                self.route(status)
                self.assertEqual(status, GH.open(self.page, posting("https://jobs.example.test/a")))

    def test_open_returns_zero_when_there_was_no_response(self) -> None:
        self.assertEqual(0, ASHBY.open(self.page, posting("about:blank", "ashby")))

    def test_open_waits_for_a_late_input(self) -> None:
        self.route(200, "<script>setTimeout(() => document.body.append(document.createElement('input')), 150)</script>")
        with mock.patch.object(S, "INPUT_WAIT_MS", 3000):
            self.assertEqual(200, ASHBY.open(self.page, posting("https://jobs.example.test/a", "ashby")))
        self.assertEqual(1, self.page.locator("input").count())

    def test_open_does_not_fail_when_no_input_ever_appears(self) -> None:
        self.route(200, "<p>closed</p>")
        self.assertEqual(200, GH.open(self.page, posting("https://jobs.example.test/a")))


class Description(PageCase):
    """`description` is the text that describes the job: the page itself on Greenhouse, the overview page on Ashby,
    where the application page is only a header and form labels. It leaves the page on the application form."""

    BASE = "https://jobs.example.test/atomic/0000abcd-0000-4000-8000-000000000000"
    JD = ("We are looking for a Senior Full-Stack Engineer to join our remote team in Latin America. " * 8).strip()
    FORM = ('<body><h1>Application</h1><label for="n">Name</label><input id="n" name="n">'
            "<button>Submit Application</button></body>")

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(S, "INPUT_WAIT_MS", 300)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.requested: list[str] = []

    def serve(self, overview: str) -> Posting:
        def handler(route):
            url = route.request.url
            self.requested.append(url)
            route.fulfill(status=200, content_type="text/html", body=self.FORM if url.endswith("/application") else overview)

        self.page.route("https://jobs.example.test/**", handler)
        return posting(f"{self.BASE}/application", "ashby")

    def test_ashby_returns_the_overview_text_and_leaves_the_page_on_the_application_form(self) -> None:
        p = self.serve(f"<body><h1>Senior Engineer</h1><p>{self.JD}</p></body>")
        ASHBY.open(self.page, p)
        text = ASHBY.description(self.page, p)
        self.assertIn(self.JD, text)
        self.assertNotIn("Application", text)
        self.assertEqual(f"{self.BASE}/application", self.page.url)
        self.assertEqual([f"{self.BASE}/application", self.BASE, f"{self.BASE}/application"], self.requested)
        self.assertEqual(["n"], [f.id for f in ASHBY.read(self.page)])
        self.assertEqual(1, self.page.locator("input").count())

    def test_ashby_waits_for_the_overview_text_to_render(self) -> None:
        p = self.serve(f"<body><h1>Senior Engineer</h1><script>setTimeout(() => document.body.append("
                       f"'{self.JD}'), 150)</script></body>")
        ASHBY.open(self.page, p)
        with mock.patch.object(S, "INPUT_WAIT_MS", 3000):
            self.assertIn(self.JD, ASHBY.description(self.page, p))

    def test_ashby_returns_a_short_overview_as_it_is_when_the_text_never_grows(self) -> None:
        p = self.serve("<body><p>The job you requested was not found.</p></body>")
        ASHBY.open(self.page, p)
        self.assertEqual("The job you requested was not found.", ASHBY.description(self.page, p))
        self.assertEqual(f"{self.BASE}/application", self.page.url)

    def test_a_failed_overview_navigation_is_an_exception_for_the_caller(self) -> None:
        from playwright.sync_api import Error as PlaywrightError

        p = self.serve("<body></body>")
        ASHBY.open(self.page, p)
        self.page.route(self.BASE, lambda route: route.abort())
        with self.assertRaises(PlaywrightError):
            ASHBY.description(self.page, p)

    def test_greenhouse_description_is_the_page_text(self) -> None:
        page = self.load("gh-sendable-lumimeds")
        self.assertEqual(GH.page_text(page), GH.description(page, posting("https://jobs.example.test/a")))
        self.assertGreater(len(GH.description(page, posting("https://jobs.example.test/a"))), 500)

    def test_only_ashby_navigates_for_its_description(self) -> None:
        self.assertEqual((False, True), (GH.description_navigates, ASHBY.description_navigates))


class Captcha(PageCase):
    BFRAME = '<iframe src="https://www.recaptcha.net/recaptcha/enterprise/bframe" style="{}"></iframe>'

    def test_a_visible_challenge_frame_is_detected(self) -> None:
        for adapter in (GH, ASHBY):
            with self.subTest(adapter.name):
                self.page.set_content(self.BFRAME.format("width:400px;height:500px"))
                self.assertTrue(adapter.captcha_challenge(self.page))

    def test_a_hidden_challenge_frame_is_not(self) -> None:
        for style in ("visibility:hidden;width:400px;height:500px", "display:none;width:400px;height:500px",
                      "width:1px;height:1px", "width:400px;height:150px"):
            with self.subTest(style):
                self.page.set_content(self.BFRAME.format(style))
                self.assertFalse(GH.captcha_challenge(self.page))

    def test_other_frames_and_no_frames_are_not(self) -> None:
        self.page.set_content('<iframe src="https://example.test/video" style="width:400px;height:500px"></iframe>')
        self.assertFalse(GH.captcha_challenge(self.page))
        self.page.set_content("<p>No frames here</p>")
        self.assertFalse(GH.captcha_challenge(self.page))

    def test_hcaptcha_and_turnstile_frames_count(self) -> None:
        for src in ("https://newassets.hcaptcha.com/captcha/v1/x", "https://challenges.cloudflare.com/cdn-cgi/x"):
            with self.subTest(src):
                self.page.set_content(f'<iframe src="{src}" style="width:400px;height:500px"></iframe>')
                self.assertTrue(GH.captcha_challenge(self.page))


class Outcome(PageCase):
    THANKS = "<body><h1>Thank you for applying</h1></body>"

    def adapter(self, cls, **signals: list[str]):
        adapter = cls()
        adapter.signals = {"url": signals.get("url", []), "text": signals.get("text", [])}
        return adapter

    def test_page_text_is_the_visible_body_text(self) -> None:
        self.page.set_content("<body><p>One</p><p>Two</p><script>var x = 1</script></body>")
        self.assertEqual("One\n\nTwo", GH.page_text(self.page))

    def test_without_signals_a_thank_you_page_is_unknown(self) -> None:
        for cls in (S.Greenhouse, S.Ashby):
            with self.subTest(cls.name):
                self.page.set_content(self.THANKS)
                self.assertEqual("unknown", self.adapter(cls).outcome(self.page))

    def test_an_empty_signal_string_never_confirms(self) -> None:
        self.page.set_content(self.THANKS)
        adapter = self.adapter(S.Greenhouse, text=[""], url=[""])
        self.assertFalse(adapter.has_signals())
        self.assertEqual("unknown", adapter.outcome(self.page))

    def test_a_text_signal_confirms(self) -> None:
        for cls in (S.Greenhouse, S.Ashby):
            with self.subTest(cls.name):
                self.page.set_content(self.THANKS)
                adapter = self.adapter(cls, text=["Thank you for applying"])
                self.assertTrue(adapter.has_signals())
                self.assertEqual("sent", adapter.outcome(self.page))

    def test_a_signal_that_is_not_on_the_page_does_not_confirm(self) -> None:
        self.page.set_content("<body>Almost there</body>")
        self.assertEqual("unknown", self.adapter(S.Greenhouse, text=["Thank you for applying"]).outcome(self.page))

    def test_a_url_signal_confirms(self) -> None:
        self.page.route("https://jobs.example.test/**", lambda r: r.fulfill(status=200, body="<p>ok</p>"))
        self.page.goto("https://jobs.example.test/x/confirmation", wait_until="domcontentloaded")
        self.assertEqual("sent", self.adapter(S.Ashby, url=["/confirmation"]).outcome(self.page))
        self.assertEqual("unknown", self.adapter(S.Ashby, url=["/thanks"]).outcome(self.page))

    # (adapter class, saved fixture, the region that holds the application form, a field inside it)
    FORMS = (
        (S.Greenhouse, "gh-sendable-lumimeds", "form", "form input[type=text]"),
        (S.Greenhouse, "gh-custom-gitlab", "form", "form input[type=text]"),
        (S.Ashby, "ashby-sendable-atomic", ".ashby-application-form-container",
         ".ashby-application-form-container input[type=text]"),
        (S.Ashby, "ashby-custom-canals", ".ashby-application-form-container",
         ".ashby-application-form-container input[type=text]"),
    )
    CLEARED = "<body><h1>Thanks</h1><footer>Your link is invalid or this is required reading</footer></body>"

    def test_error_words_with_no_form_on_the_page_are_unknown(self) -> None:
        for cls in (S.Greenhouse, S.Ashby):
            with self.subTest(cls.name):
                self.page.set_content("<body><span>This field is required</span></body>")
                self.assertEqual("unknown", self.adapter(cls, text=["Thank you for applying"]).outcome(self.page))

    def test_a_cleared_form_with_error_words_in_the_footer_and_no_signal_is_unknown(self) -> None:
        for cls, name, _region, _field in self.FORMS:
            with self.subTest(name):
                self.load(name)
                self.page.set_content(self.CLEARED)
                self.assertEqual("unknown", self.adapter(cls, text=["Thank you for applying"]).outcome(self.page))

    def test_a_signal_on_the_cleared_page_is_sent(self) -> None:
        for cls, name, _region, _field in self.FORMS:
            with self.subTest(name):
                self.load(name)
                self.page.set_content(self.CLEARED)
                self.assertEqual("sent", self.adapter(cls, text=["Thanks"]).outcome(self.page))

    def test_the_form_still_there_with_an_aria_invalid_field_is_not_sent(self) -> None:
        for cls, name, _region, field in self.FORMS:
            with self.subTest(name):
                page = self.load(name)
                page.evaluate("(sel) => document.querySelector(sel).setAttribute('aria-invalid', 'true')", field)
                self.assertEqual("not_sent", self.adapter(cls, text=["Thank you for applying"]).outcome(page))

    def test_the_form_still_there_with_error_text_inside_it_is_not_sent(self) -> None:
        for cls, name, region, _field in self.FORMS:
            with self.subTest(name):
                page = self.load(name)
                page.evaluate("(sel) => document.querySelector(sel).append('This field is required')", region)
                self.assertEqual("not_sent", self.adapter(cls, text=["Thank you for applying"]).outcome(page))

    def test_the_form_still_there_without_any_error_is_unknown(self) -> None:
        for cls, name, _region, _field in self.FORMS:
            with self.subTest(name):
                self.assertEqual("unknown", self.adapter(cls).outcome(self.load(name)))

    def test_error_words_outside_the_form_region_do_not_count(self) -> None:
        for cls, name, _region, _field in self.FORMS:
            with self.subTest(name):
                page = self.load(name)
                page.evaluate("() => document.body.append('Invalid link. A cover letter is required for other jobs.')")
                self.assertEqual("unknown", self.adapter(cls).outcome(page))

    def test_an_aria_invalid_field_without_the_submit_button_is_unknown(self) -> None:
        for cls, name, _region, field in self.FORMS:
            with self.subTest(name):
                page = self.load(name)
                page.evaluate("""(sel) => {
                    document.querySelector(sel).setAttribute('aria-invalid', 'true');
                    for (const b of document.querySelectorAll('button')) if (/^Submit/.test(b.textContent.trim())) b.remove();
                }""", field)
                self.assertEqual("unknown", self.adapter(cls).outcome(page))


class Panel(PageCase):
    """The assisted bar on a real page: it does not cover the form, it comes back on the page after Submit, a real
    click on it is the choice `wait` returns, and nothing the page's own scripts do counts as a choice."""

    FORM = """<form action="/thanks" method="get"><button type="submit">Submit application</button>
      <input name="name"></form>"""
    # A page script that tries to answer for the person once the bar is there. It runs before the bar is built (on
    # the form page too: the bar comes after the page has run its scripts) and hooks the DOM to grab the bar's shadow
    # root, nodes and listeners; then it calls the binding with no token and a guessed one, calls it from a frame,
    # clicks the bar's buttons from script and replays every listener it saw with a fake trusted event.
    ATTACK = """<script>
      const roots = [], made = [], listeners = [];
      const attach = Element.prototype.attachShadow, create = Document.prototype.createElement;
      const listen = EventTarget.prototype.addEventListener;
      Element.prototype.attachShadow = function (init) {
        const r = attach.call(this, Object.assign({}, init, {mode: 'open'})); roots.push(r); return r; };
      Document.prototype.createElement = function (...args) { const e = create.apply(this, args); made.push(e); return e; };
      EventTarget.prototype.addEventListener = function (type, fn, opts) {
        listeners.push([this, fn]); return listen.call(this, type, fn, opts); };
      const attack = async () => {
        const host = document.querySelector('jobs-assist-panel');
        if (!host) return setTimeout(attack, 50);
        for (const args of [['sent'], ['guess', 'sent'], [undefined, 'sent']]) {
          try { await window.jobsAssistChoice(...args); } catch (e) {}
        }
        const frame = document.createElement('iframe');
        frame.srcdoc = "<script>window.jobsAssistChoice('sent'); window.jobsAssistChoice('x', 'sent')</scr" + "ipt>";
        document.body.append(frame);
        const buttons = [...roots, host.shadowRoot].filter(Boolean).flatMap((r) => [...r.querySelectorAll('button')]);
        buttons.push(...made.filter((e) => e.tagName === 'BUTTON'));
        buttons.forEach((b) => b.click());
        for (const [target, fn] of listeners) {
          try { await fn.call(target, {isTrusted: true, target: buttons[0], type: 'click'}); } catch (e) {}
        }
        setTimeout(() => { window.attacked = true; }, 300);
      };
      attack();
    </script>"""

    def setUp(self) -> None:
        super().setUp()
        self.pages = {"/apply": self.FORM, "/thanks": "<h1>Thanks for applying</h1>"}
        self.page.route("https://jobs.example.test/**", lambda r: r.fulfill(
            status=200, content_type="text/html", body=self.pages.get(urlsplit(r.request.url).path, "?")))
        self.page.goto("https://jobs.example.test/apply")

    def spot(self, label: str, page=None) -> tuple[float, float]:
        """The middle of the bar's button `label`, found through the DevTools protocol: the bar's shadow root is
        closed, so no locator reaches it. Waits up to 5 s for the bar (the page after Submit gets it a second late)."""
        def walk(node):
            yield node
            for child in node.get("children", []) + node.get("shadowRoots", []):
                yield from walk(child)

        page = page or self.page
        cdp = page.context.new_cdp_session(page)
        try:
            for _ in range(50):
                root = cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
                found = [n for n in walk(root) if n.get("nodeName") == "BUTTON"
                         and "".join(c.get("nodeValue", "") for c in n.get("children", [])) == label]
                if found:
                    quad = cdp.send("DOM.getBoxModel", {"nodeId": found[0]["nodeId"]})["model"]["border"]
                    return sum(quad[0::2]) / 4, sum(quad[1::2]) / 4
                page.wait_for_timeout(100)
        finally:
            cdp.detach()
        self.fail(f"no bar button {label!r}")

    def press(self, label: str, page=None) -> None:
        """A real mouse click on the bar's button, as the person would do it."""
        (page or self.page).mouse.click(*self.spot(label, page))

    def test_the_bar_leaves_the_submit_button_clickable_and_survives_the_page_after_submit(self) -> None:
        panel = S.ChoicePanel(self.page)
        on_top = "([x, y]) => document.elementFromPoint(x, y).tagName"
        self.assertEqual("JOBS-ASSIST-PANEL", self.page.evaluate(on_top, list(self.spot("Not sure"))))
        # A Submit button at the very top of the page: a bar that covered it would make this click time out.
        self.page.get_by_role("button", name="Submit application").click(timeout=3000)
        self.page.wait_for_url("**/thanks*")
        self.press("It went through")
        self.assertEqual(S.CHOICE_SENT, panel.wait(5))
        self.assertEqual("Thanks for applying", self.page.inner_text("body"))  # the observed text has no bar in it

    def test_the_page_after_submit_cannot_answer_for_the_person(self) -> None:
        self.pages["/thanks"] = "<h1>Thanks</h1>" + self.ATTACK
        panel = S.ChoicePanel(self.page)
        self.page.get_by_role("button", name="Submit application").click(timeout=3000)
        self.page.wait_for_function("window.attacked === true", timeout=10_000)
        self.assertIsNone(panel.wait(0.5))
        self.press("I did not send it")  # the bar still takes the person's own click
        self.assertEqual(S.CHOICE_NOT_SENT, panel.wait(5))

    def test_the_form_page_cannot_answer_for_the_person(self) -> None:
        self.pages["/apply"] = self.FORM + self.ATTACK
        self.page.goto("https://jobs.example.test/apply")
        panel = S.ChoicePanel(self.page)
        self.page.wait_for_function("window.attacked === true", timeout=10_000)
        self.assertIsNone(panel.wait(0.5))
        self.press("Not sure")
        self.assertEqual(S.CHOICE_NOT_SURE, panel.wait(5))

    def test_a_submit_that_opens_a_new_tab_shows_the_bar_there(self) -> None:
        self.pages["/apply"] = self.FORM.replace('method="get"', 'method="get" target="_blank"')
        self.page.context.route("https://jobs.example.test/**", lambda r: r.fulfill(
            status=200, content_type="text/html", body=self.pages.get(urlsplit(r.request.url).path, "?")))
        self.page.goto("https://jobs.example.test/apply")
        panel = S.ChoicePanel(self.page)
        with self.page.context.expect_page() as opened:
            self.page.get_by_role("button", name="Submit application").click(timeout=3000)
        tab = opened.value
        tab.wait_for_url("**/thanks*")
        self.press("It went through", tab)
        self.assertEqual(S.CHOICE_SENT, panel.wait(5))

    def test_a_tab_that_is_not_a_web_page_does_not_break_the_bar(self) -> None:
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>'
        self.page.context.route("https://jobs.example.test/logo.svg", lambda r: r.fulfill(
            status=200, content_type="image/svg+xml", body=svg))
        panel = S.ChoicePanel(self.page)
        with self.page.context.expect_page(timeout=5000) as opened:
            self.page.evaluate("window.open('/logo.svg')")
        opened.value.wait_for_load_state()
        self.press("It went through")
        self.assertEqual(S.CHOICE_SENT, panel.wait(5))

    def test_closing_the_page_without_a_choice_is_no_answer(self) -> None:
        panel = S.ChoicePanel(self.page)
        self.page.close()
        self.assertIsNone(panel.wait(5))


@unittest.skipUnless(HAVE_PLAYWRIGHT, "needs playwright")
class PanelWait(unittest.TestCase):
    """`ChoicePanel.wait` with fake pages: how long it waits, what ends the wait and which calls count as a choice."""

    @staticmethod
    def fake_page():
        page = mock.Mock()
        page.is_closed.return_value = False
        return page

    def panel(self, on_wait, pages=None):
        """A panel over fake pages (one by default) whose `wait_for_timeout` calls `on_wait(answer, page, ms)`.
        `answer(choice)` is the bar's own call, as the DevTools protocol reports it."""
        pages = pages or [self.fake_page()]
        first = pages[0]
        first.context.pages = pages
        session = first.context.new_cdp_session.return_value = mock.MagicMock()
        panel = S.ChoicePanel(first)
        record = session.on.call_args.args[1]
        binding = next(c.args[1]["name"] for c in session.send.call_args_list if c.args[0] == "Runtime.addBinding")

        def answer(choice, name=binding):
            record({"name": name, "payload": choice, "executionContextId": 7})

        for page in pages:
            page.wait_for_timeout.side_effect = functools.partial(lambda p, ms: on_wait(answer, p, ms), page)
        return panel, first

    def test_a_choice_made_while_waiting_ends_the_wait(self) -> None:
        def on_wait(answer, page, ms):
            if page.wait_for_timeout.call_count == 3:
                answer(S.CHOICE_NOT_SURE)

        panel, page = self.panel(on_wait)
        self.assertEqual(S.CHOICE_NOT_SURE, panel.wait(60))
        self.assertEqual(3, page.wait_for_timeout.call_count)

    def test_the_first_choice_is_the_answer(self) -> None:
        def on_wait(answer, page, ms):
            answer(S.CHOICE_NOT_SENT)
            answer(S.CHOICE_SENT)

        panel, _page = self.panel(on_wait)
        self.assertEqual(S.CHOICE_NOT_SENT, panel.wait(60))

    def test_only_one_of_the_three_choices_through_the_bars_binding_answers(self) -> None:
        def on_wait(answer, page, ms):
            if page.wait_for_timeout.call_count == 1:
                answer(S.CHOICE_SENT, name="__playwright__binding__")  # another binding on the page
                answer("maybe")  # not one of the three choices
            else:
                answer(S.CHOICE_NOT_SURE)

        panel, page = self.panel(on_wait)
        self.assertEqual(S.CHOICE_NOT_SURE, panel.wait(60))
        self.assertEqual(2, page.wait_for_timeout.call_count)

    def test_no_choice_before_the_deadline_is_no_answer(self) -> None:
        now = [0.0]

        def on_wait(answer, page, ms):
            now[0] += ms / 1000

        panel, page = self.panel(on_wait)
        self.assertIsNone(panel.wait(1, clock=lambda: now[0]))
        self.assertAlmostEqual(1.0, now[0])

    def test_a_closed_tab_is_not_the_end_while_another_page_is_open(self) -> None:
        from playwright.sync_api import Error as PlaywrightError

        def on_wait(answer, page, ms):
            if page is first:  # the person closes the form's tab; the page after Submit opened in a new one
                page.is_closed.return_value = True
                raise PlaywrightError("Target page, context or browser has been closed")
            if other.wait_for_timeout.call_count == 2:
                answer(S.CHOICE_SENT)

        first, other = self.fake_page(), self.fake_page()
        panel, _page = self.panel(on_wait, [first, other])
        self.assertEqual(S.CHOICE_SENT, panel.wait(60))

    def test_every_page_closed_or_the_browser_gone_is_no_answer(self) -> None:
        from playwright.sync_api import Error as PlaywrightError

        panel, page = self.panel(lambda answer, page, ms: page.is_closed.configure_mock(return_value=True))
        self.assertIsNone(panel.wait(60))
        self.assertEqual(1, page.wait_for_timeout.call_count)

        def gone(answer, page, ms):  # the browser disconnected: the page never says it is closed
            raise PlaywrightError("Target page, context or browser has been closed")

        panel, page = self.panel(gone)
        self.assertIsNone(panel.wait(60))
        self.assertEqual(1, page.wait_for_timeout.call_count)


class Registry(unittest.TestCase):
    def test_one_adapter_per_supported_ats_named_after_its_key(self) -> None:
        self.assertEqual({"greenhouse", "ashby"}, set(S.ADAPTERS))
        for key, adapter in S.ADAPTERS.items():
            self.assertEqual(key, adapter.name)


if __name__ == "__main__":
    unittest.main()
