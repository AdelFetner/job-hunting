"""send.py: the pipeline of one row and the tick, against a fake client, a fake adapter, a fake clock and a recording
sleep. Every test asserts which calls reached the server, in order. No network, no browser, no Sheet."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import math
import os
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from support import FIXTURE_CV, FIXTURE_PROFILE, SCRIPTS  # noqa: F401  (puts scripts/ on sys.path)

import jobs as J
import send as S
import sendwords as W
from applytext import choose_note, factcheck_blocks
from sendapi import QUEUE_REASONS, Claim, Control, Refused, SenderClient, SenderError
from sendforms import Field, Identity, cv_path, parse_fields
from sendlimits import Breaker, LimitsError, Limiter
from sendresolve import ResolvedIndex, resolve

FORMS = SCRIPTS / "tests" / "fixtures" / "forms"
IDENTITY = Identity("Alex", "Rivera", "Alex Rivera", "alex@example.com", "+54 9 11 5555-0100",
                    "https://www.linkedin.com/in/alexrivera", "https://github.com/alexrivera", "https://alexrivera.example",
                    "Argentina")

ASHBY_HOST = "jobs.ashbyhq.com"
GH_HOST = "job-boards.greenhouse.io"
LUMI = "https://boards.greenhouse.io/lumimeds/jobs/7099025009"
LUMI_ALIAS = "https://job-boards.greenhouse.io/lumimeds/jobs/7099025009"
LUMI_OTHER = "https://boards.greenhouse.io/lumimeds/jobs/7099025010"

GOOD_TEXT = ("We are looking for a Senior Full-Stack Engineer to join our team. You will work with TypeScript and "
             "React and build the product for our customers. We are a remote team in Latin America and we value "
             "experience with the whole stack.")
GERMAN_TEXT = ("Wir suchen einen erfahrenen Entwickler für unser Büro in Berlin. Sie arbeiten an der Plattform und "
               "entwickeln neue Funktionen mit unseren Kollegen. Wir bieten ein flexibles Arbeitsmodell.")


def load_fields(name: str) -> list[Field]:
    return parse_fields(json.loads((FORMS / f"{name}.fields.json").read_text(encoding="utf-8")))


ATOMIC = load_fields("ashby-sendable-atomic")
CANALS = load_fields("ashby-custom-canals")
LUMIMEDS = load_fields("gh-sendable-lumimeds")


def ashby_url(n: int = 1) -> str:
    return f"https://jobs.ashbyhq.com/atomic/{n:08x}-0000-4000-8000-000000000000"


def speedrun_page(url: str) -> dict:
    """The speedrun page of `.../jobs/<n>`: a link to Atomic's ashby posting n."""
    body = f'<a href="{ashby_url(int(url.rsplit("/", 1)[1]))}">Apply at Atomic</a>'.encode()
    return {"status": 200, "final_url": url, "content_type": "text/html", "body": body}


def row(rid: str = "r1", url: str | None = None, **extra: str) -> dict[str, str]:
    base = {c: "" for c in J.COLUMNS}
    base.update(id=rid, url=url or ashby_url(), tier="mid", rank="50", company="Atomic Invest",
                title="Senior Full-Stack Engineer", location="Remote LATAM", modality="remote", posted="2026-11-20",
                status="triaged")
    base.update(extra)
    return base


def fin(**kw: str) -> dict[str, str]:
    # The options of a queue case are pinned by the Options tests, not by every finish assertion.
    base = {"channel": "", "reason": "", "detail": "", "ats": "", "lang": "", "text": "", "options": mock.ANY}
    base.update(kw)
    return base


class FakeClient:
    """Same contract as SenderClient, stateful enough for a tick, recording every call in order on the shared trace."""

    def __init__(self, trace: list, rows: list[dict], enabled: bool = True) -> None:
        self.trace = trace
        self.table = {r["id"]: dict(r) for r in rows}
        self.enabled = enabled
        self.refuse: dict[str, str] = {}
        self.net_down: set[str] = set()
        self.decision: dict[str, str] = {}
        self.finish_error: dict[str, Exception] = {}
        self.queue_error: dict[str, Exception] = {}
        self.open_cases: set[str] = set()
        self.queue_rows: list[dict] = []  # what queue() answers: the queue tab, oldest first
        self.queue_down = False
        self.added_options: dict[str, str] = {}

    def control(self) -> Control:
        self.trace.append(("control",))
        return Control(self.enabled, "", "", "", {"enabled": "yes" if self.enabled else "no"})

    def rows(self) -> list[dict]:
        self.trace.append(("rows",))
        return [dict(r) for r in self.table.values()]

    def claim(self, id: str) -> Claim:
        self.trace.append(("claim", id))
        if id in self.net_down:
            raise SenderError("network error after 1 attempts: boom")
        if id in self.refuse:
            raise Refused(self.refuse[id])
        self.table[id]["status"] = "sending"
        return Claim(dict(self.table[id]), self.decision.get(id, ""))

    def finish(self, id: str, result: str, *, channel: str = "", reason: str = "", detail: str = "", ats: str = "",
               lang: str = "", text: str = "", options: str = "") -> None:
        self.trace.append(("finish", id, result, fin(channel=channel, reason=reason, detail=detail, ats=ats, lang=lang,
                                                      text=text, options=options)))
        if id in self.finish_error:
            raise self.finish_error[id]
        self.table[id]["status"] = {"sent": "sent", "failed": "queue", "ignore": "ignored"}[result]

    def queue_add(self, id: str, reason: str, detail: str, options: str = "") -> bool:
        self.trace.append(("queue_add", id, reason, detail))
        self.added_options[id] = options
        if id in self.queue_error:
            raise self.queue_error[id]
        if id in self.open_cases:
            return False
        self.table[id]["status"] = "queue"
        return True

    def queue(self) -> list[dict]:
        if self.queue_down:
            raise SenderError("network error after 3 attempts: boom")
        return [dict(r) for r in self.queue_rows]

    def answers(self) -> list[dict]:
        return []


class FakeAdapter:
    """The Task 6 adapter contract over an opaque page."""

    def __init__(self, trace: list, name: str = "ashby", *, fields: list[Field], text: str = GOOD_TEXT,
                 statuses: tuple[int, ...] = (200,), signals: dict | None = None, outcome: str = "sent",
                 captcha_after_submit: bool = False, has_note_field: bool = False, raises: str | None = None,
                 description_text: str | None = None, description_navigates: bool = False) -> None:
        self.trace = trace
        self.name = name
        self.fields = fields
        self.text = text  # what `page_text` returns: the page as it is, form labels included
        self.description_text = text if description_text is None else description_text  # the job text
        self.description_navigates = description_navigates
        self.statuses = statuses
        self.signals = {"url": ["/confirmation"], "text": []} if signals is None else signals
        self.outcome_value = outcome
        self.captcha_after_submit = captcha_after_submit
        self.has_note_field = has_note_field
        self.raises = raises
        self.opens = 0
        self.submitted = False

    def _hit(self, method: str, *info) -> None:
        self.trace.append(("adapter", method, *info))
        if self.raises == method:
            raise RuntimeError(f"{method[:4]} failed\nbody: SECRET PAGE BODY")

    def has_signals(self) -> bool:
        return any(s for key in ("url", "text") for s in self.signals.get(key, []))

    def open(self, page, posting) -> int:
        self._hit("open")
        status = self.statuses[min(self.opens, len(self.statuses) - 1)]
        self.opens += 1
        return status

    def page_text(self, page) -> str:
        self._hit("page_text")
        return self.text

    def description(self, page, posting) -> str:
        self._hit("description")
        return self.description_text

    def read(self, page) -> list[Field]:
        self._hit("read")
        return list(self.fields)

    def fill_text(self, page, field, value) -> None:
        self._hit("fill_text", field.id or field.name, value)

    def upload(self, page, field, path) -> None:
        self._hit("upload", field.id or field.name, path)

    def fill_note(self, page, note) -> bool:
        self._hit("fill_note", note)
        return self.has_note_field

    def submit(self, page) -> None:
        self._hit("submit")
        self.submitted = True

    def captcha_challenge(self, page) -> bool:
        self._hit("captcha_challenge")
        return self.captcha_after_submit and self.submitted

    def outcome(self, page) -> str:
        self._hit("outcome")
        return self.outcome_value


def no_fetch(url: str):
    raise AssertionError(f"the pipeline fetched {url}")


class Base(unittest.TestCase):
    def setUp(self):
        env_patch = mock.patch.dict(os.environ, {
            "JOBS_PROFILE": str(FIXTURE_PROFILE),
            "JOBS_CV": str(FIXTURE_CV),
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.trace: list = []
        self.sleeps: list[float] = []
        self.logs: list = []
        self.now = [1_000_000.0]
        self.limiter = Limiter(self.dir / "state.json", clock=lambda: self.now[0], rng=random.Random(1))
        self.breaker = Breaker(self.dir / "state.json")

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if math.isfinite(seconds):
            self.now[0] += seconds

    @contextlib.contextmanager
    def new_page(self):
        self.trace.append(("page", "open"))
        try:
            yield object()
        finally:
            self.trace.append(("page", "close"))

    def adapter(self, name: str = "ashby", **kw) -> FakeAdapter:
        fields = kw.pop("fields", LUMIMEDS if name == "greenhouse" else ATOMIC)
        return FakeAdapter(self.trace, name, fields=fields, **kw)

    def env(self, *adapters: FakeAdapter, rows: list[dict], enabled: bool = True, answers: list[dict] | None = None):
        self.client = FakeClient(self.trace, rows, enabled)
        return S.Env(client=self.client, adapters={a.name: a for a in adapters}, new_page=self.new_page,
                     limiter=self.limiter, breaker=self.breaker, index=ResolvedIndex(self.dir / "resolved.json"),
                     identity=IDENTITY, answers=answers or [], fetch=no_fetch, sleep=self.sleep, log=self.logs.append)

    def state(self) -> dict:
        return json.loads((self.dir / "state.json").read_text(encoding="utf-8"))

    def server_calls(self) -> list[tuple]:
        return [c for c in self.trace if c[0] in ("control", "rows", "claim", "finish", "queue_add")]

    def adapter_calls(self, *names: str) -> list[tuple]:
        return [c[1:] for c in self.trace if c[0] == "adapter" and (not names or c[1] in names)]

    def claims(self) -> list[str]:
        return [c[1] for c in self.trace if c[0] == "claim"]

    def finishes(self) -> list[tuple]:
        return [c for c in self.trace if c[0] == "finish"]

    def process(self, env: S.Env, r: dict, **kw) -> S.Result:
        return S.process_row(env, r, **kw)


class HappyPath(Base):
    def test_ashby_sends_without_a_note(self):
        a = self.adapter()
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res, S.Result("sent", "r1"))
        self.assertEqual(self.server_calls(), [
            ("claim", "r1"),
            ("finish", "r1", "sent", fin(channel="ats-form:ashby", ats="ashby", lang="en", text="(no note)")),
        ])
        self.assertEqual(self.logs, [res])
        self.assertEqual(len(self.state()["hosts"][ASHBY_HOST]["sends"]), 1)
        self.assertEqual(self.state()["breaker"]["fails"], 0)

    def test_fills_and_uploads_come_before_submit_then_the_eight_second_wait(self):
        a = self.adapter()
        env = self.env(a, rows=[row()])
        self.process(env, row())
        calls = [c[0] for c in self.adapter_calls()]
        self.assertEqual(calls[:3], ["open", "description", "read"])
        self.assertLess(max(i for i, c in enumerate(calls) if c in ("fill_text", "upload", "fill_note")), calls.index("submit"))
        self.assertEqual(calls[calls.index("submit"):], ["submit", "outcome"])
        self.assertIn(("fill_text", "_systemfield_name", "Alex Rivera"), self.adapter_calls())
        self.assertIn(("fill_text", "_systemfield_email", "alex@example.com"), self.adapter_calls())
        self.assertIn(("upload", "_systemfield_resume", cv_path("en")), self.adapter_calls())
        self.assertEqual(self.sleeps, [0, 8])
        self.assertEqual(self.trace[-1], ("page", "close"))

    def test_greenhouse_sends_the_note_when_the_form_has_a_text_entry(self):
        a = self.adapter("greenhouse", has_note_field=True)
        r = row(url=LUMI, company="LumiMeds")
        env = self.env(a, rows=[r])
        res = self.process(env, r)
        note = choose_note("en", "LumiMeds", r["title"], GOOD_TEXT, None)[1]
        self.assertEqual(res.kind, "sent")
        self.assertEqual(self.finishes()[0][3]["text"], note)
        self.assertEqual(self.finishes()[0][3]["channel"], "ats-form:greenhouse")
        self.assertEqual(self.adapter_calls("fill_note"), [("fill_note", note)])
        self.assertEqual(factcheck_blocks(note), [])

    def test_a_note_the_form_had_no_field_for_is_recorded_as_no_note(self):
        a = self.adapter("greenhouse", has_note_field=False)
        r = row(url=LUMI, company="LumiMeds")
        env = self.env(a, rows=[r])
        self.process(env, r)
        self.assertEqual(self.finishes()[0][3]["text"], "(no note)")

    def test_a_note_that_fails_factcheck_is_never_sent(self):
        a = self.adapter("greenhouse", has_note_field=True)
        r = row(url=LUMI, company="LumiMeds")
        env = self.env(a, rows=[r])
        original = S.factcheck_blocks
        S.factcheck_blocks = lambda text: ["invented claim"]
        self.addCleanup(setattr, S, "factcheck_blocks", original)
        res = self.process(env, r)
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][2:], ("failed", fin(reason="send failed", detail=W.NOTE_FACTCHECK)))
        self.assertEqual(self.adapter_calls("submit"), [])


class QueuedBeforeSending(Base):
    def test_unknown_required_field_goes_to_the_queue_with_the_labels(self):
        a = self.adapter(fields=CANALS)
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.kind, "queued")
        self.assertEqual([c[0] for c in self.server_calls()], ["claim", "finish"])
        finish = self.finishes()
        self.assertEqual(len(finish), 1)
        self.assertEqual(finish[0][2], "failed")
        self.assertEqual(finish[0][3]["reason"], "unknown required field")
        self.assertIn("Describe a technically challenging project", finish[0][3]["detail"])
        self.assertLessEqual(len(finish[0][3]["detail"]), 300)
        self.assertEqual(self.adapter_calls("submit", "fill_text", "upload"), [])

    def test_unlabeled_unknown_field_falls_back_to_name_or_id(self):
        anonymous = Field("text", "", "q_77", "", True, True)
        a = self.adapter(fields=ATOMIC + [anonymous])
        env = self.env(a, rows=[row()])
        self.process(env, row())
        self.assertEqual(self.finishes()[0][3]["detail"], "q_77")

    def test_unsupported_control_is_named_as_such(self):
        combo = Field("combobox", "Will you require sponsorship?", "q_9", "", True, True)
        a = self.adapter(fields=ATOMIC + [combo])
        env = self.env(a, rows=[row()])
        self.process(env, row())
        self.assertEqual(self.finishes()[0][3]["reason"], "unknown required field")
        self.assertEqual(self.finishes()[0][3]["detail"], "unsupported control: Will you require sponsorship?")

    def test_platform_account_is_queued_without_opening_a_page(self):
        r = row(url="https://wellfound.com/jobs/123-engineer")
        env = self.env(self.adapter(), rows=[r])
        res = self.process(env, r)
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][:3], ("finish", "r1", "failed"))
        self.assertEqual(self.finishes()[0][3]["reason"], "platform account")
        self.assertNotIn(("page", "open"), self.trace)
        self.assertEqual(self.sleeps, [])

    def test_unknown_host_is_unknown_ats(self):
        r = row(url="https://example.com/jobs/1")
        env = self.env(self.adapter(), rows=[r])
        self.process(env, r)
        self.assertEqual(self.finishes()[0][3]["reason"], "unknown ATS")
        self.assertNotIn(("page", "open"), self.trace)

    def test_no_confirmation_signal_queues_as_unknown_ats(self):
        a = self.adapter(signals={"url": [], "text": []})
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][2:], ("failed", fin(reason="unknown ATS", detail="no confirmation signal for ashby")))
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_language_none_goes_to_the_queue(self):
        a = self.adapter(text=GERMAN_TEXT)
        env = self.env(a, rows=[row()])
        self.process(env, row())
        self.assertEqual(self.finishes()[0][2], "failed")
        self.assertEqual(self.finishes()[0][3]["reason"], "language")
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_no_form_fields_is_send_failed(self):
        a = self.adapter(fields=[])
        env = self.env(a, rows=[row()])
        self.process(env, row())
        self.assertEqual(self.finishes()[0][3]["reason"], "send failed")
        self.assertEqual(self.finishes()[0][3]["detail"], W.NO_FORM)

    def assert_waits_unclaimed_until(self, env: S.Env, reason: str, later: float) -> None:
        res = self.process(env, row())
        self.assertEqual((res.kind, res.reason), ("waiting", reason))
        self.assertEqual(self.server_calls(), [])  # not claimed: no queue case and nothing to undo
        self.assertEqual(self.adapter_calls(), [])
        self.assertNotIn("breaker", self.state())
        self.now[0] += later
        self.assertEqual(self.process(env, row()).kind, "sent")

    def test_paused_host_waits_unclaimed_and_a_later_run_takes_it(self):
        env = self.env(self.adapter(), rows=[row()])
        self.limiter.pause(ASHBY_HOST, reason="it refused the visit with 403")
        self.assert_waits_unclaimed_until(env, "host paused", 25 * 3600)

    def test_hourly_cap_waits_unclaimed_and_a_later_run_takes_it(self):
        env = self.env(self.adapter(), rows=[row()])
        for _ in range(6):
            self.limiter.record_send(ASHBY_HOST)
        self.assert_waits_unclaimed_until(env, "hourly limit", 3601)

    def test_cover_letter_required_without_a_text_entry_is_queued_and_never_sent(self):
        fields = [dataclasses.replace(f, required=True) if f.id == "cover_letter" else f for f in LUMIMEDS]
        a = self.adapter("greenhouse", fields=fields, has_note_field=False)
        r = row(url=LUMI, company="LumiMeds")
        env = self.env(a, rows=[r])
        res = self.process(env, r)
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][2:], ("failed", fin(
            reason="unknown required field", detail="cover letter required but the form has no text entry")))
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_cover_letter_required_is_satisfied_by_the_note(self):
        fields = [dataclasses.replace(f, required=True) if f.id == "cover_letter" else f for f in LUMIMEDS]
        a = self.adapter("greenhouse", fields=fields, has_note_field=True)
        r = row(url=LUMI, company="LumiMeds")
        env = self.env(a, rows=[r])
        res = self.process(env, r)
        self.assertEqual(res.kind, "sent")
        self.assertNotEqual(self.finishes()[0][3]["text"], "(no note)")
        self.assertEqual(len(self.adapter_calls("submit")), 1)


class Duplicates(Base):
    def test_second_row_for_the_same_greenhouse_posting_is_ignored(self):
        first, second = row("r1", LUMI, company="LumiMeds"), row("r2", LUMI_ALIAS, company="LumiMeds")
        a = self.adapter("greenhouse")
        env = self.env(a, rows=[first, second])
        self.assertEqual(self.process(env, first).kind, "sent")
        res = self.process(env, second)
        self.assertEqual(res, S.Result("ignored", "r2", "duplicate of r1"))
        self.assertEqual(self.finishes()[1], ("finish", "r2", "ignore", fin(reason="duplicate of r1")))
        self.assertEqual(len(self.adapter_calls("submit")), 1)

    def test_the_same_row_again_is_not_its_own_duplicate(self):
        r = row("r1", LUMI, company="LumiMeds")
        a = self.adapter("greenhouse", fields=CANALS)
        env = self.env(a, rows=[r])
        self.process(env, r)
        self.client.table["r1"]["status"] = "triaged"
        self.process(env, r)
        self.assertEqual([f[3]["reason"] for f in self.finishes()], ["unknown required field"] * 2)


class Eligibility(Base):
    def check(self, text: str):
        a = self.adapter(text=text)
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(self.adapter_calls("submit"), [])
        return res, self.finishes()[0]

    def test_closed_posting_is_ignored(self):
        res, finish = self.check("This job is no longer accepting applications. " + GOOD_TEXT)
        self.assertEqual(res.kind, "ignored")
        self.assertEqual(finish[2:], ("ignore", fin(reason="closed")))

    def test_a_restriction_in_the_page_text_is_queued_for_a_person_not_ignored(self):
        res, finish = self.check("Candidates must be located in the United States. " + GOOD_TEXT)
        self.assertEqual(res.kind, "queued")
        self.assertEqual(finish[2:], ("failed", fin(reason="eligibility unclear", detail="work authorization unclear")))

    def test_a_restriction_in_the_location_is_ignored(self):
        a = self.adapter(text=GOOD_TEXT)
        env = self.env(a, rows=[row(location="US only")])
        res = self.process(env, row(location="US only"))
        self.assertEqual(res.kind, "ignored")
        self.assertEqual(self.finishes()[0][2:], ("ignore", fin(reason="explicit restriction")))
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_unclear_eligibility_is_queued_with_the_cause_first(self):
        res, finish = self.check("Core hours overlap with EST is required. " + GOOD_TEXT)
        self.assertEqual(res.kind, "queued")
        self.assertEqual(finish[2], "failed")
        self.assertEqual(finish[3]["reason"], "eligibility unclear")
        self.assertTrue(finish[3]["detail"].startswith("timezone overlap required"))


class JobDescription(Base):
    """The checks and the note read `adapter.description`, never the application page's own text (Ashby: header and
    form labels only, no job text)."""

    LABELS = "Name Email Resume Linkedin profile Submit Application"

    def run_row(self, **kw):
        a = self.adapter(text=self.LABELS, **kw)
        env = self.env(a, rows=[row()])
        return a, self.process(env, row())

    def test_a_form_page_with_only_labels_sends_when_the_description_is_a_normal_posting(self):
        a, res = self.run_row(description_text=GOOD_TEXT)
        self.assertEqual(res, S.Result("sent", "r1"))
        self.assertEqual(self.adapter_calls("page_text"), [])
        self.assertEqual(len(self.adapter_calls("description")), 1)

    def test_a_description_with_no_english_or_spanish_words_is_queued_as_language(self):
        a, res = self.run_row(description_text="Apply now")
        self.assertEqual((res.kind, res.reason), ("queued", "language"))
        self.assertEqual(self.adapter_calls("read", "submit"), [])

    def test_the_same_page_text_cannot_rescue_a_description_without_language_words(self):
        a = self.adapter(text=GOOD_TEXT, description_text="Apply now")
        env = self.env(a, rows=[row()])
        self.assertEqual(self.process(env, row()).reason, "language")

    def test_a_restriction_that_only_the_description_has_is_queued(self):
        a = self.adapter(text=GOOD_TEXT, description_text=GOOD_TEXT + " Candidates must reside in the United States.")
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual((res.kind, res.reason), ("queued", "eligibility unclear"))
        self.assertEqual(self.finishes()[0][3]["detail"], "work authorization unclear")
        self.assertEqual(self.adapter_calls("read", "submit"), [])

    def test_a_closed_posting_that_only_the_description_shows_is_ignored(self):
        a = self.adapter(text=GOOD_TEXT, description_text="This job is no longer accepting applications. " + GOOD_TEXT)
        env = self.env(a, rows=[row()])
        self.assertEqual(self.process(env, row()).reason, "closed")

    def test_the_note_is_built_from_the_description(self):
        a = self.adapter("greenhouse", has_note_field=True, text="Apply for this job", description_text=GOOD_TEXT)
        r = row(url=LUMI, company="LumiMeds")
        env = self.env(a, rows=[r])
        self.assertEqual(self.process(env, r).kind, "sent")
        note = choose_note("en", "LumiMeds", r["title"], GOOD_TEXT, None)[1]
        self.assertNotEqual(note, choose_note("en", "LumiMeds", r["title"], "Apply for this job", None)[1])
        self.assertEqual(self.adapter_calls("fill_note"), [("fill_note", note)])

    def test_a_description_that_navigates_counts_one_more_visit_before_it_runs(self):
        record = self.limiter.record_visit
        self.limiter.record_visit = lambda host: (self.trace.append(("visit", host)), record(host))[1]
        a = self.adapter(description_navigates=True)
        env = self.env(a, rows=[row()])
        self.assertEqual(self.process(env, row()).kind, "sent")
        visits = [c for c in self.trace if c[0] == "visit" or c[:2] == ("adapter", "open")
                  or c[:2] == ("adapter", "description")]
        self.assertEqual(visits, [("visit", ASHBY_HOST), ("adapter", "open"), ("visit", ASHBY_HOST),
                                  ("adapter", "description")])

    def test_a_description_that_does_not_navigate_counts_no_extra_visit(self):
        record = self.limiter.record_visit
        self.limiter.record_visit = lambda host: (self.trace.append(("visit", host)), record(host))[1]
        env = self.env(self.adapter(), rows=[row()])
        self.assertEqual(self.process(env, row()).kind, "sent")
        self.assertEqual([c for c in self.trace if c[0] == "visit"], [("visit", ASHBY_HOST)])


class Backoff(Base):
    def test_three_retries_then_pause_and_rate_limited(self):
        a = self.adapter(statuses=(429,))
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(self.sleeps, [0, 60, 120, 240])
        self.assertEqual(a.opens, 4)
        self.assertTrue(self.limiter.paused(ASHBY_HOST))
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][2], "failed")
        self.assertEqual(self.finishes()[0][3]["reason"], "rate limited")
        self.assertEqual(self.adapter_calls("description", "submit"), [])

    def test_a_recovered_second_attempt_goes_on_without_a_pause(self):
        a = self.adapter(statuses=(429, 200))
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(self.sleeps, [0, 60, 8])
        self.assertFalse(self.limiter.paused(ASHBY_HOST))
        self.assertEqual(res.kind, "sent")

    def test_503_is_treated_like_429(self):
        a = self.adapter(statuses=(503,))
        env = self.env(a, rows=[row()])
        self.process(env, row())
        self.assertEqual(self.sleeps, [0, 60, 120, 240])
        self.assertTrue(self.limiter.paused(ASHBY_HOST))
        self.assertEqual(self.finishes()[0][3]["reason"], "rate limited")

    def test_404_is_a_closed_posting(self):
        a = self.adapter(statuses=(404,))
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.kind, "ignored")
        self.assertEqual(self.finishes()[0][2:], ("ignore", fin(reason="closed", detail=f"{ASHBY_HOST} answered 404")))
        self.assertEqual(self.sleeps, [0])
        self.assertFalse(self.limiter.paused(ASHBY_HOST))

    def test_401_and_403_are_a_captcha_with_a_24_hour_pause_and_no_second_attempt(self):
        for status in (401, 403):
            with self.subTest(status=status):
                self.setUp()
                a = self.adapter(statuses=(status,))
                env = self.env(a, rows=[row()])
                res = self.process(env, row())
                self.assertEqual(a.opens, 1)
                self.assertEqual(self.sleeps, [0])
                self.assertEqual(res.kind, "queued")
                self.assertEqual(self.finishes()[0][3]["reason"], "captcha")
                self.assertTrue(self.limiter.paused(ASHBY_HOST))
                until = self.state()["hosts"][ASHBY_HOST]["paused_until"]
                self.assertEqual(until - self.now[0], 24 * 3600)


class AfterTheClick(Base):
    def test_a_captcha_after_submit_pauses_the_host_and_counts(self):
        a = self.adapter(outcome="unknown", captcha_after_submit=True)
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][2], "failed")
        self.assertEqual(self.finishes()[0][3]["reason"], "captcha")
        self.assertTrue(self.limiter.paused(ASHBY_HOST))
        self.assertEqual(self.state()["breaker"]["fails"], 1)
        self.assertEqual(self.state()["hosts"][ASHBY_HOST]["sends"], [])
        self.assertEqual([c[0] for c in self.adapter_calls()][-3:], ["submit", "outcome", "captcha_challenge"])

    def test_a_confirmed_send_is_recorded_even_when_a_captcha_frame_is_visible(self):
        a = self.adapter(outcome="sent", captcha_after_submit=True)
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res, S.Result("sent", "r1"))
        self.assertEqual(self.server_calls(), [
            ("claim", "r1"),
            ("finish", "r1", "sent", fin(channel="ats-form:ashby", ats="ashby", lang="en", text="(no note)")),
        ])
        self.assertEqual(self.adapter_calls("captcha_challenge"), [])
        self.assertFalse(self.limiter.paused(ASHBY_HOST))
        self.assertEqual(len(self.state()["hosts"][ASHBY_HOST]["sends"]), 1)
        self.assertEqual(self.state()["breaker"]["fails"], 0)

    def test_not_sent_with_a_captcha_frame_is_still_the_captcha(self):
        a = self.adapter(outcome="not_sent", captcha_after_submit=True)
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual((res.kind, res.reason), ("queued", "captcha"))
        self.assertTrue(self.limiter.paused(ASHBY_HOST))

    def test_unknown_outcome_goes_to_the_queue_and_leaves_the_row_sending(self):
        a = self.adapter(outcome="unknown")
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.kind, "unknown")
        self.assertEqual(res.reason, "outcome unknown")
        self.assertEqual([c[:3] for c in self.server_calls()], [("claim", "r1"), ("queue_add", "r1", "outcome unknown")])
        self.assertEqual(self.finishes(), [])
        self.assertEqual(self.client.table["r1"]["status"], "queue")
        self.assertEqual(self.state()["breaker"]["fails"], 1)

    def test_not_sent_is_send_failed(self):
        a = self.adapter(outcome="not_sent")
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][2:], ("failed", fin(reason="send failed", detail=W.FORM_ERROR)))
        self.assertFalse(self.limiter.paused(ASHBY_HOST))

    def test_an_outcome_the_adapter_does_not_define_is_unknown(self):
        a = self.adapter(outcome="maybe")
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.kind, "unknown")
        self.assertEqual(self.finishes(), [])

    def test_exception_from_submit_is_outcome_unknown(self):
        for method in ("submit", "captcha_challenge", "outcome"):
            with self.subTest(method=method):
                self.setUp()
                a = self.adapter(raises=method, outcome="unknown")
                env = self.env(a, rows=[row()])
                res = self.process(env, row())
                self.assertEqual(res.kind, "unknown")
                self.assertEqual([c[:3] for c in self.server_calls()],
                                 [("claim", "r1"), ("queue_add", "r1", "outcome unknown")])
                self.assertEqual(self.state()["hosts"][ASHBY_HOST]["sends"], [])

    def test_exception_before_the_click_is_send_failed_and_never_submits(self):
        for method in ("fill_text", "upload", "fill_note", "open", "description", "read"):
            with self.subTest(method=method):
                self.setUp()
                a = self.adapter(raises=method)
                env = self.env(a, rows=[row()])
                res = self.process(env, row())
                self.assertEqual(res.kind, "queued")
                self.assertEqual(self.finishes()[0][2], "failed")
                self.assertEqual(self.finishes()[0][3]["reason"], "send failed")
                self.assertEqual(len(self.finishes()), 1)
                self.assertEqual(self.adapter_calls("submit"), [])
                self.assertLess(self.trace.index(("page", "close")), self.trace.index(self.finishes()[0]))

    def test_the_exception_detail_is_one_line_and_never_carries_the_page_body(self):
        a = self.adapter(raises="fill_text")
        env = self.env(a, rows=[row()])
        res = self.process(env, row())
        self.assertEqual(res.detail, f"{W.BROKE_BEFORE_SUBMIT}: RuntimeError: fill failed")
        self.assertNotIn("SECRET", json.dumps(self.finishes()))
        self.assertNotIn("SECRET", repr(self.logs))

    def test_unreadable_limiter_state_stops_before_the_claim(self):
        env = self.env(self.adapter(), rows=[row()])
        (self.dir / "state.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(LimitsError):
            self.process(env, row())
        self.assertEqual(self.server_calls(), [])

    def test_a_local_failure_after_the_finish_started_never_writes_a_second_time(self):
        env = self.env(self.adapter(), rows=[row()])

        def boom(ok: bool) -> None:
            raise OSError("disk full")

        env.breaker.record = boom
        with self.assertRaises(OSError):
            self.process(env, row())
        self.assertEqual([c[0] for c in self.server_calls()], ["claim", "finish"])

    def test_a_failing_record_send_never_turns_a_confirmed_send_into_send_failed(self):
        env = self.env(self.adapter(), rows=[row()])

        def boom(*args, **kwargs) -> None:
            raise OSError("disk full")

        self.limiter.record_send = boom
        res = self.process(env, row())
        self.assertEqual(res.kind, "sent")
        self.assertEqual(self.server_calls(), [
            ("claim", "r1"),
            ("finish", "r1", "sent", fin(channel="ats-form:ashby", ats="ashby", lang="en", text="(no note)")),
        ])
        self.assertEqual(len(self.adapter_calls("submit")), 1)
        self.assertEqual(self.logs, [S.Result("warn", "r1", "bookkeeping", "record_send: OSError: disk full"), res])
        self.assertEqual(self.state()["breaker"]["fails"], 0)

    def test_a_failing_pause_never_changes_the_recorded_captcha(self):
        env = self.env(self.adapter(outcome="unknown", captcha_after_submit=True), rows=[row()])

        def boom(*args, **kwargs) -> None:
            raise OSError("disk full")

        self.limiter.pause = boom
        res = self.process(env, row())
        self.assertEqual((res.kind, res.reason), ("queued", "captcha"))
        self.assertEqual([c[:3] for c in self.server_calls()], [("claim", "r1"), ("finish", "r1", "failed")])
        self.assertEqual(self.finishes()[0][3]["reason"], "captcha")
        self.assertEqual(self.logs, [S.Result("warn", "r1", "bookkeeping", "pause: OSError: disk full"), res])
        self.assertEqual(self.state()["breaker"]["fails"], 1)


class ServerTrouble(Base):
    def test_claim_network_failure_is_unknown_without_finish_or_second_claim(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.net_down.add("r1")
        res = self.process(env, row())
        self.assertEqual(res.kind, "unknown")
        self.assertEqual(res.id, "r1")
        self.assertEqual(self.server_calls(), [("claim", "r1")])
        self.assertNotIn(("page", "open"), self.trace)
        self.assertEqual(self.state()["breaker"]["fails"], 1)

    def test_refused_claim_is_a_normal_result(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.refuse["r1"] = "cap_mid"
        res = self.process(env, row())
        self.assertEqual(res, S.Result("refused", "r1", "cap_mid"))
        self.assertEqual(self.server_calls(), [("claim", "r1")])
        self.assertEqual(self.logs, [res])

    def test_the_7_day_company_rule_opens_a_same_company_case_for_review(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.refuse["r1"] = "company_busy"
        res = self.process(env, row())
        self.assertEqual((res.kind, res.reason), ("queued", "same company, other posting"))
        self.assertEqual([c[:3] for c in self.server_calls()],
                         [("claim", "r1"), ("queue_add", "r1", "same company, other posting")])
        self.assertIn("Atomic Invest", self.server_calls()[1][3])
        self.assertTrue(self.client.added_options["r1"].startswith("send as is"))
        self.assertEqual(self.adapter_calls(), [])
        self.assertEqual(self.breaker.fails, 0)

    def test_the_company_rule_stays_a_plain_refusal_when_the_case_cannot_be_opened(self):
        for blocker in ("open case", "network"):
            with self.subTest(blocker=blocker):
                self.setUp()
                env = self.env(self.adapter(), rows=[row()])
                self.client.refuse["r1"] = "company_busy"
                if blocker == "open case":
                    self.client.open_cases.add("r1")
                else:
                    self.client.queue_error["r1"] = SenderError("network error after 3 attempts: boom")
                res = self.process(env, row())
                self.assertEqual(res, S.Result("refused", "r1", "company_busy"))

    def test_finish_network_failure_resolves_with_queue_add_and_never_repeats(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.finish_error["r1"] = SenderError("network error after 1 attempts: boom")
        res = self.process(env, row())
        self.assertEqual(res.kind, "unknown")
        self.assertEqual(res.reason, "outcome unknown")
        self.assertEqual([c[:3] for c in self.server_calls()],
                         [("claim", "r1"), ("finish", "r1", "sent"), ("queue_add", "r1", "outcome unknown")])
        self.assertIn("finish", self.server_calls()[2][3])
        self.assertEqual(self.state()["breaker"]["fails"], 1)

    def test_a_rejected_queue_add_after_a_failed_finish_is_ignored(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.finish_error["r1"] = SenderError("network error after 1 attempts: boom")
        self.client.queue_error["r1"] = Refused("not_claimable")
        res = self.process(env, row())
        self.assertEqual(res.kind, "unknown")
        self.assertEqual(len([c for c in self.server_calls() if c[0] == "queue_add"]), 1)

    def test_queue_add_failing_too_leaves_the_row_for_the_next_tick(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.finish_error["r1"] = SenderError("network error after 1 attempts: boom")
        self.client.queue_error["r1"] = SenderError("network error after 1 attempts: boom")
        res = self.process(env, row())
        self.assertEqual(res.kind, "unknown")
        self.assertEqual(len(self.server_calls()), 3)

    def test_a_refused_finish_is_a_refused_result(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.finish_error["r1"] = Refused("not_claimable")
        res = self.process(env, row())
        self.assertEqual((res.kind, res.id, res.reason), ("refused", "r1", "not_claimable"))
        self.assertEqual([c[0] for c in self.server_calls()], ["claim", "finish"])

    def test_a_failed_queue_add_for_outcome_unknown_does_not_raise_or_retry(self):
        env = self.env(self.adapter(outcome="unknown"), rows=[row()])
        self.client.queue_error["r1"] = Refused("not_claimable")
        res = self.process(env, row())
        self.assertEqual(res.kind, "unknown")
        self.assertEqual([c[0] for c in self.server_calls()], ["claim", "queue_add"])


class Decisions(Base):
    def unknowns(self, n: int) -> list[Field]:
        return ATOMIC + [Field("text", f"Favorite color {i}", f"q_{i}", "", True, True) for i in range(n)]

    def test_answer_with_a_single_unknown_field_fills_it_and_sends(self):
        a = self.adapter(fields=self.unknowns(1))
        env = self.env(a, rows=[row()])
        self.client.decision["r1"] = "answer: Argentina"
        res = self.process(env, row())
        self.assertEqual(res.kind, "sent")
        self.assertIn(("fill_text", "q_0", "Argentina"), self.adapter_calls())

    def test_answer_with_two_unknown_fields_goes_back_to_the_queue(self):
        a = self.adapter(fields=self.unknowns(2))
        env = self.env(a, rows=[row()])
        self.client.decision["r1"] = "answer: Argentina"
        res = self.process(env, row())
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][2:], ("failed", fin(
            reason="unknown required field",
            detail="answer given but 2 fields unknown: add patterns to the answers tab")))
        self.assertEqual(self.adapter_calls("submit", "fill_text"), [])

    def test_send_as_is_changes_nothing(self):
        a = self.adapter(fields=self.unknowns(1))
        env = self.env(a, rows=[row()])
        self.client.decision["r1"] = "send as is"
        res = self.process(env, row())
        self.assertEqual(res.kind, "queued")
        self.assertEqual(self.finishes()[0][3]["detail"], "Favorite color 0")

    def eligibility_case(self, decision: str, text: str = GOOD_TEXT, location: str = "Canada"):
        a = self.adapter(text=text)
        r = row(location=location)
        env = self.env(a, rows=[r])
        if decision:
            self.client.decision["r1"] = decision
        return a, self.process(env, r)

    def test_send_as_is_releases_an_eligibility_unclear_case_to_the_form(self):
        a, res = self.eligibility_case("send as is")
        self.assertEqual(res.kind, "sent")
        self.assertEqual(len(self.adapter_calls("submit")), 1)
        self.assertEqual([c[:3] for c in self.server_calls()], [("claim", "r1"), ("finish", "r1", "sent")])

    def test_send_as_is_is_matched_like_the_server_does_ignoring_case_and_padding(self):
        a, res = self.eligibility_case("  Send As Is ")
        self.assertEqual(res.kind, "sent")

    def test_send_as_is_releases_a_timezone_cause_found_in_the_text(self):
        a, res = self.eligibility_case("send as is", "Core hours overlap with EST is required. " + GOOD_TEXT,
                                       location="Remote LATAM")
        self.assertEqual(res.kind, "sent")

    def test_send_as_is_keeps_a_closed_posting_ignored(self):
        a, res = self.eligibility_case("send as is", "This job is no longer accepting applications. " + GOOD_TEXT)
        self.assertEqual(res.kind, "ignored")
        self.assertEqual(self.finishes()[0][2:], ("ignore", fin(reason="closed")))
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_send_as_is_releases_a_restriction_found_in_the_text(self):
        a, res = self.eligibility_case("send as is", "Candidates must reside in the United States. " + GOOD_TEXT,
                                       location="Remote LATAM")
        self.assertEqual(res.kind, "sent")
        self.assertEqual(len(self.adapter_calls("submit")), 1)

    def test_send_as_is_keeps_a_restriction_in_the_location_ignored(self):
        a, res = self.eligibility_case("send as is", location="US only")
        self.assertEqual(res.kind, "ignored")
        self.assertEqual(self.finishes()[0][2:], ("ignore", fin(reason="explicit restriction")))
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_an_answer_decision_does_not_skip_the_eligibility_check(self):
        a, res = self.eligibility_case("answer: Argentina")
        self.assertEqual((res.kind, res.reason), ("queued", "eligibility unclear"))
        self.assertEqual(self.finishes()[0][3]["detail"], "possible unsupported country")
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_no_decision_queues_an_eligibility_unclear_case(self):
        a, res = self.eligibility_case("")
        self.assertEqual((res.kind, res.reason), ("queued", "eligibility unclear"))
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_answers_rows_fill_known_questions(self):
        a = self.adapter(fields=self.unknowns(1))
        env = self.env(a, rows=[row()], answers=[{"pattern": "Favorite color", "answer": "green"}])
        res = self.process(env, row())
        self.assertEqual(res.kind, "sent")
        self.assertIn(("fill_text", "q_0", "green"), self.adapter_calls())


class DryRun(Base):
    def test_dry_run_reads_the_form_and_touches_nothing(self):
        a = self.adapter()
        env = self.env(a, rows=[row()])
        res = self.process(env, row(), dry_run=True)
        self.assertEqual((res.kind, res.id, res.reason), ("dry", "r1", "dry run"))
        self.assertEqual(res.detail, "plan: 3 fills, 1 uploads, note yes")
        self.assertEqual(self.server_calls(), [])
        self.assertEqual(self.adapter_calls("fill_text", "upload", "fill_note", "submit", "captcha_challenge", "outcome"), [])
        self.assertEqual(self.sleeps, [0])
        self.assertEqual(self.state()["hosts"][ASHBY_HOST]["last"], self.now[0])
        self.assertNotIn("breaker", self.state())

    def test_dry_run_reports_what_would_have_been_queued_and_still_never_calls_the_server(self):
        a = self.adapter(fields=CANALS)
        env = self.env(a, rows=[row()])
        res = self.process(env, row(), dry_run=True)
        self.assertEqual((res.kind, res.reason), ("dry", "unknown required field"))
        self.assertIn("Describe a technically challenging project", res.detail)
        self.assertEqual(self.server_calls(), [])

    def test_dry_run_does_not_register_the_posting_as_taken(self):
        first, second = row("r1", LUMI, company="LumiMeds"), row("r2", LUMI_ALIAS, company="LumiMeds")
        a = self.adapter("greenhouse")
        env = self.env(a, rows=[first, second])
        self.process(env, second, dry_run=True)
        self.assertEqual(self.process(env, first).kind, "sent")
        self.assertEqual(self.finishes()[0][:3], ("finish", "r1", "sent"))

    def test_dry_run_without_signals_shows_the_plan_and_says_a_real_send_would_queue(self):
        a = self.adapter(signals={"url": [], "text": []})
        env = self.env(a, rows=[row()])
        res = self.process(env, row(), dry_run=True)
        self.assertEqual((res.kind, res.id, res.reason), ("dry", "r1", "dry run"))
        self.assertEqual(res.detail, "plan: 3 fills, 1 uploads, note yes"
                                     " | real sends would queue: no confirmation signal for ashby")
        self.assertEqual(self.server_calls(), [])
        self.assertEqual(self.adapter_calls("fill_text", "upload", "fill_note", "submit", "captcha_challenge", "outcome"), [])
        self.assertNotIn("breaker", self.state())

    def test_a_real_run_with_the_same_adapter_still_queues_unknown_ats_and_never_submits(self):
        a = self.adapter(signals={"url": [], "text": []})
        env = self.env(a, rows=[row()])
        self.process(env, row(), dry_run=True)
        res = self.process(env, row())
        self.assertEqual(res.kind, "queued")
        self.assertEqual([c[:3] for c in self.server_calls()], [("claim", "r1"), ("finish", "r1", "failed")])
        self.assertEqual(self.finishes()[0][3], fin(reason="unknown ATS", detail="no confirmation signal for ashby"))
        self.assertEqual(self.adapter_calls("submit", "fill_text", "upload", "fill_note"), [])


class QueueOptions(Base):
    """The `options` cell of each queue case: only decisions the server reads, the right ones for the case, and short
    enough for the server's 300 character cell."""

    DETAILS = {
        "send failed": [W.NO_FORM, W.NOTE_FACTCHECK, W.FORM_ERROR, f"{W.LINK_BROKE}: ValueError: x",
                        f"{W.BROKE_BEFORE_SUBMIT}: RuntimeError: x", W.NOT_SENT_BY_PERSON],
        "unknown ATS": ["no adapter for jobs.example.com", f"{W.NO_SIGNAL} jobs.example.com"],
        "unknown required field": ["Favorite color", f"Favorite color{W.LABEL_SEPARATOR}Shoe size",
                                   f"{W.SEVERAL_ANSWERS} 2 questions are unknown", W.NO_NOTE_ENTRY,
                                   f"Birthday ({W.UNSUPPORTED} date)"],
    }

    def every_case(self):
        for reason in QUEUE_REASONS:
            for detail in self.DETAILS.get(reason, ["something"]):
                yield reason, detail, W.options(reason, detail)

    def test_every_case_can_be_closed_and_fits_the_server_cell(self):
        for reason, detail, options in self.every_case():
            with self.subTest(reason=reason, detail=detail):
                self.assertLessEqual(len(options), W.OPTIONS_MAX)
                self.assertIn("manual", options)
                self.assertIn("ignore", options)

    def test_outcome_unknown_warns_that_send_as_is_does_not_release_it(self):
        # the server gives a `sending` row back with `send as is` and the next run queues it again: a loop
        choices = W.options("outcome unknown", "no confirmation after Submit").split(" | ")
        self.assertEqual([c for c in choices if c.startswith("send as is:")], [])
        self.assertTrue(all("does not release" in c for c in choices if "send as is" in c))
        self.assertTrue(any("mail" in c for c in choices))

    def test_answer_is_offered_only_for_one_question_the_sender_can_fill(self):
        offers = {detail: W.options("unknown required field", detail).startswith("answer:")
                  for detail in self.DETAILS["unknown required field"]}
        self.assertEqual(offers, {"Favorite color": True, f"Favorite color{W.LABEL_SEPARATOR}Shoe size": False,
                                  f"{W.SEVERAL_ANSWERS} 2 questions are unknown": False, W.NO_NOTE_ENTRY: False,
                                  f"Birthday ({W.UNSUPPORTED} date)": False})

    def test_every_send_as_is_says_it_also_skips_the_company_rule_and_an_eligibility_check(self):
        # the server skips the 7 day rule and send.py `_releases_eligibility` passes an `eligibility unclear` verdict
        # for any latest `send as is`, whatever the case was about
        for reason, detail, options in self.every_case():
            for choice in options.split(" | "):
                if "send as is" in choice and "does not release" not in choice:
                    with self.subTest(reason=reason, detail=detail, choice=choice):
                        self.assertIn("7 day", choice)
                        if reason != "eligibility unclear":  # that case is the check itself
                            self.assertIn("eligibility unclear", choice)

    def test_the_failed_finish_carries_the_options_of_its_cause(self):
        env = self.env(self.adapter(outcome="not_sent"), rows=[row()])
        self.process(env, row())
        self.assertEqual(self.finishes()[0][3]["options"], W.options("send failed", W.FORM_ERROR))

    def test_queue_adds_carry_options_too(self):
        rows = [row("a", ashby_url(1), rank="90"), row("orphan", ashby_url(9), status="sending")]
        env = self.env(self.adapter(outcome="unknown"), rows=rows)
        S.tick(env, max_rows=10)
        for rid in ("a", "orphan"):
            self.assertEqual(self.client.added_options[rid], W.options("outcome unknown", ""))


class LinkFailure(Base):
    def test_a_link_that_cannot_be_read_is_send_failed_with_its_own_cause_and_nothing_opens(self):
        env = self.env(self.adapter(), rows=[row()])
        with mock.patch.object(S, "resolve", side_effect=ValueError("bad url")):
            res = self.process(env, row())
        self.assertEqual((res.kind, res.reason), ("queued", "send failed"))
        self.assertEqual(res.detail, f"{W.LINK_BROKE}: ValueError: bad url")
        self.assertEqual([c[0] for c in self.server_calls()], ["claim", "finish"])
        self.assertNotIn(("page", "open"), self.trace)


class Tick(Base):
    def ranked(self, *spec: tuple[str, str]) -> list[dict]:
        """(id, rank) pairs, each on its own Ashby posting."""
        return [row(rid, ashby_url(i + 1), rank=rank) for i, (rid, rank) in enumerate(spec)]

    def test_disabled_does_nothing(self):
        env = self.env(self.adapter(), rows=self.ranked(("a", "50")), enabled=False)
        self.assertEqual(S.tick(env), [])
        self.assertEqual(self.server_calls(), [("control",)])

    def test_tripped_breaker_does_nothing(self):
        env = self.env(self.adapter(), rows=self.ranked(("a", "50")))
        for _ in range(3):
            self.breaker.record(False)
        self.assertEqual(S.tick(env), [])
        self.assertEqual(self.claims(), [])

    def test_rows_are_processed_by_rank_then_most_recent_post_and_empty_rank_last(self):
        rows = [row("lo", ashby_url(1), rank="10"), row("none", ashby_url(2), rank=""),
                row("old", ashby_url(3), rank="50", posted="2026-11-01"),
                row("new", ashby_url(4), rank="50", posted="2026-11-20"), row("top", ashby_url(5), rank="90")]
        env = self.env(self.adapter(), rows=rows)
        results = S.tick(env, max_rows=10)
        self.assertEqual(self.claims(), ["top", "new", "old", "lo", "none"])
        self.assertEqual([r.kind for r in results], ["sent"] * 5)

    def test_only_triaged_rows_are_claimed(self):
        rows = [row("a", ashby_url(1), status="queue"), row("b", ashby_url(2), status="applied"),
                row("c", ashby_url(3))]
        env = self.env(self.adapter(), rows=rows)
        S.tick(env, max_rows=10)
        self.assertEqual(self.claims(), ["c"])

    def test_cap_low_skips_the_other_low_rows_and_goes_on_with_mid(self):
        rows = [row("low1", ashby_url(1), rank="90", tier="low"), row("low2", ashby_url(2), rank="80", tier="low"),
                row("mid1", ashby_url(3), rank="70", tier="mid")]
        env = self.env(self.adapter(), rows=rows)
        env.client.refuse["low1"] = "cap_low"
        results = S.tick(env, max_rows=10)
        self.assertEqual(self.claims(), ["low1", "mid1"])
        self.assertEqual([(r.kind, r.id) for r in results], [("refused", "low1"), ("sent", "mid1")])

    def test_cap_mid_skips_the_other_mid_rows_and_goes_on_with_low(self):
        rows = [row("mid1", ashby_url(1), rank="90", tier="mid"), row("mid2", ashby_url(2), rank="80", tier="mid"),
                row("low1", ashby_url(3), rank="70", tier="low")]
        env = self.env(self.adapter(), rows=rows)
        env.client.refuse["mid1"] = "cap_mid"
        S.tick(env, max_rows=10)
        self.assertEqual(self.claims(), ["mid1", "low1"])

    def test_per_hour_outside_window_and_disabled_cut_the_tick(self):
        for code in ("per_hour", "outside_window", "disabled"):
            with self.subTest(code=code):
                self.setUp()
                env = self.env(self.adapter(), rows=self.ranked(("a", "90"), ("b", "80")))
                env.client.refuse["a"] = code
                results = S.tick(env, max_rows=10)
                self.assertEqual(self.claims(), ["a"])
                self.assertEqual([r.reason for r in results], [code])

    def test_company_busy_and_blocked_move_on_to_the_next_row(self):
        for code in ("company_busy", "blocked", "not_claimable", "not_found"):
            with self.subTest(code=code):
                self.setUp()
                env = self.env(self.adapter(), rows=self.ranked(("a", "90"), ("b", "80")))
                env.client.refuse["a"] = code
                S.tick(env, max_rows=10)
                self.assertEqual(self.claims(), ["a", "b"])

    def test_never_processes_more_than_max_rows(self):
        env = self.env(self.adapter(), rows=self.ranked(("a", "90"), ("b", "80"), ("c", "70"), ("d", "60")))
        self.assertEqual(len(S.tick(env, max_rows=2)), 2)
        self.assertEqual(self.claims(), ["a", "b"])
        self.setUp()
        env = self.env(self.adapter(), rows=self.ranked(("a", "90"), ("b", "80"), ("c", "70"), ("d", "60")))
        self.assertEqual(len(S.tick(env)), 3)

    def test_refused_claims_do_not_use_up_max_rows(self):
        env = self.env(self.adapter(), rows=self.ranked(("a", "90"), ("b", "80"), ("c", "70"), ("d", "60")))
        env.client.refuse.update(a="company_busy", b="blocked")
        results = S.tick(env, max_rows=2)
        self.assertEqual(self.claims(), ["a", "b", "c", "d"])
        self.assertEqual([r.kind for r in results], ["queued", "refused", "sent", "sent"])
        self.assertEqual(results[0].reason, "same company, other posting")

    def test_a_waiting_site_gets_one_line_per_run_and_does_not_use_up_max_rows(self):
        rows = self.ranked(("a", "90"), ("b", "80"), ("b2", "75")) + [row("c", LUMI, rank="70", company="LumiMeds")]
        env = self.env(self.adapter(), self.adapter("greenhouse"), rows=rows)
        self.limiter.pause(ASHBY_HOST, reason="it answered 429 after 2 retries")
        results = S.tick(env, max_rows=1)
        self.assertEqual([(r.id, r.kind) for r in results], [("a", "waiting"), ("c", "sent")])
        self.assertEqual(self.claims(), ["c"])
        self.assertEqual(sorted(r.id for r in self.logs), ["a", "c"])
        self.assertIn("2 more rows", results[0].detail)  # b and b2 wait behind it

    def test_rows_behind_speedrun_links_spend_at_most_max_rows_page_loads_on_waits_with_paced_fetches(self):
        fetched: list[str] = []

        def fetch(url: str) -> dict:
            fetched.append(url)
            return speedrun_page(url)

        rows = [row(f"s{n}", f"https://speedrun-talent-network.com/jobs/{n}", rank=str(90 - n)) for n in range(1, 7)]
        env = self.env(self.adapter(), rows=rows)
        env.fetch = fetch
        self.limiter.pause(ASHBY_HOST, reason="it showed a captcha challenge after Submit")
        results = S.tick(env, max_rows=2)
        self.assertEqual(len(fetched), 2)  # not one page load per waiting row
        self.assertEqual(self.claims(), [])
        self.assertEqual([(r.id, r.kind) for r in results], [("s1", "waiting")])
        self.assertEqual([r.id for r in self.logs], ["s1"])
        self.assertIn("1 more row", results[0].detail)
        self.assertEqual(self.sleeps[0], 0)
        self.assertGreater(self.sleeps[1], 0)  # the second speedrun page waits its gap like any visit

    def test_speedrun_rows_that_wait_never_stall_rows_on_other_sites(self):
        fetched: list[str] = []

        def fetch(url: str) -> dict:
            fetched.append(url)
            return speedrun_page(url)

        rows = [row(f"s{n}", f"https://speedrun-talent-network.com/jobs/{n}", rank=str(90 - n)) for n in range(1, 4)]
        rows += [row("u", "https://jobs.lever.co/atomic/1", rank="75"), row("c", LUMI, rank="70", company="LumiMeds")]
        env = self.env(self.adapter(), self.adapter("greenhouse"), rows=rows)
        env.fetch = fetch
        self.limiter.pause(ASHBY_HOST, reason="it showed a captcha challenge after Submit")
        for _ in range(2):  # every tick, not only the first one
            self.trace.clear()
            results = S.tick(env, max_rows=2)
            self.assertEqual([(r.id, r.kind) for r in results], [("s1", "waiting"), ("u", "queued"), ("c", "sent")])
            self.assertEqual(self.claims(), ["u", "c"])
            for rid in ("u", "c"):
                self.client.table[rid]["status"] = "triaged"  # both rows are ready again for the next tick
        self.assertEqual(len(fetched), 4)  # two page loads per tick, s3 is left for a later run

    def test_an_unknown_outcome_is_not_retried_in_the_same_run(self):
        env = self.env(self.adapter(outcome="unknown"), rows=self.ranked(("a", "90")))
        results = S.tick(env, max_rows=10)
        self.assertEqual([r.kind for r in results], ["unknown"])
        self.assertEqual(self.claims(), ["a"])
        self.assertEqual([c[:3] for c in self.server_calls() if c[0] == "queue_add"], [("queue_add", "a", "outcome unknown")])
        self.assertEqual(self.finishes(), [])

    def test_orphan_sending_rows_go_to_the_queue_first_and_are_not_processed(self):
        rows = self.ranked(("a", "90")) + [row("orphan", ashby_url(9), status="sending")]
        env = self.env(self.adapter(), rows=rows)
        S.tick(env, max_rows=10)
        calls = self.server_calls()
        self.assertEqual(calls[:3], [("control",), ("rows",), ("queue_add", "orphan", "outcome unknown",
                                     "found in sending at tick start: the previous run did not finish")])
        self.assertEqual(self.claims(), ["a"])
        self.assertEqual([c[0] for c in calls].index("claim"), 3)

    def test_an_orphan_with_an_open_case_is_not_added_again_and_does_not_stop_the_tick(self):
        rows = self.ranked(("a", "90")) + [row("orphan", ashby_url(9), status="sending")]
        env = self.env(self.adapter(), rows=rows)
        self.client.open_cases.add("orphan")
        results = S.tick(env, max_rows=10)
        self.assertEqual([r.kind for r in results], ["sent"])
        self.assertEqual(self.claims(), ["a"])

    def test_orphan_cleanup_survives_a_rejected_or_failed_queue_add(self):
        rows = [row("o1", ashby_url(8), status="sending"), row("o2", ashby_url(9), status="sending")] + self.ranked(("a", "90"))
        env = self.env(self.adapter(), rows=rows)
        self.client.queue_error["o1"] = Refused("not_claimable")
        self.client.queue_error["o2"] = SenderError("network error after 1 attempts: boom")
        results = S.tick(env, max_rows=10)
        self.assertEqual([r.kind for r in results], ["sent"])
        self.assertEqual([c[1] for c in self.server_calls() if c[0] == "queue_add"], ["o1", "o2"])

    def test_dry_run_tick_previews_without_the_gates_and_without_any_write(self):
        rows = self.ranked(("a", "90"), ("b", "80")) + [row("orphan", ashby_url(9), status="sending")]
        env = self.env(self.adapter(), rows=rows, enabled=False)
        for _ in range(3):
            self.breaker.record(False)
        results = S.tick(env, max_rows=10, dry_run=True)
        self.assertEqual([r.kind for r in results], ["dry", "dry"])
        self.assertEqual([c[0] for c in self.server_calls()], ["rows"])
        self.assertEqual(self.adapter_calls("submit"), [])

    def test_three_technical_results_in_a_row_trip_the_breaker_and_the_fourth_tick_claims_nothing(self):
        rows = [row("r1", ashby_url(1), rank="90"), row("r2", LUMI, rank="80", company="LumiMeds"),
                row("r3", LUMI_OTHER, rank="70", company="LumiMeds"), row("r4", ashby_url(4), rank="60")]
        ashby = self.adapter(outcome="unknown", captcha_after_submit=True)
        greenhouse = self.adapter("greenhouse", raises="fill_text")
        env = self.env(ashby, greenhouse, rows=rows)
        reasons = []
        for _ in range(3):
            reasons += [r.reason for r in S.tick(env, max_rows=1)]
        self.assertEqual(reasons, ["captcha", "send failed", "send failed"])
        self.assertTrue(self.breaker.tripped)
        self.assertEqual(S.tick(env, max_rows=1), [])
        self.assertEqual(self.claims(), ["r1", "r2", "r3"])

    def test_a_tripped_breaker_stops_the_tick_in_the_middle(self):
        rows = [row("r1", ashby_url(1), rank="90"), row("r2", LUMI, rank="80", company="LumiMeds"),
                row("r3", LUMI_OTHER, rank="70", company="LumiMeds"), row("r4", ashby_url(4), rank="60")]
        env = self.env(self.adapter(outcome="unknown", captcha_after_submit=True),
                       self.adapter("greenhouse", raises="fill_text"), rows=rows)
        results = S.tick(env, max_rows=10)
        self.assertEqual([r.reason for r in results], ["captcha", "send failed", "send failed"])
        self.assertEqual(self.claims(), ["r1", "r2", "r3"])

    def test_a_normal_result_resets_the_count(self):
        rows = [row("r1", ashby_url(1), rank="90"), row("r2", LUMI, rank="80", company="LumiMeds"),
                row("r3", ashby_url(3), rank="70", location="Remote LATAM")]
        env = self.env(self.adapter(statuses=(404, 200, 200)), self.adapter("greenhouse", raises="fill_text"), rows=rows)
        S.tick(env, max_rows=10)
        self.assertFalse(self.breaker.tripped)


class BreakerAccounting(Base):
    """What the pipeline tells the breaker: technical failures count, every other outcome resets. Driven through
    process_row with the real Breaker on a temp state file, one adapter behaviour per row."""

    TECHNICAL = {"send failed": dict(outcome="not_sent"), "outcome unknown": dict(outcome="unknown")}

    def run_rows(self, kinds: list[str]) -> list[tuple[str, int, bool]]:
        """Each entry is a technical reason or `normal` (a closed posting), on its own row with its own adapter.
        Returns (reason, fails, tripped) after each row, the last two read from the breaker's state file."""
        env = self.env(self.adapter(), rows=[row(f"r{n}", ashby_url(n)) for n in range(1, len(kinds) + 1)])
        seen = []
        for n, kind in enumerate(kinds, 1):
            env.adapters["ashby"] = self.adapter(**self.TECHNICAL.get(kind, dict(statuses=(404,))))
            res = self.process(env, row(f"r{n}", ashby_url(n)))
            breaker = self.state()["breaker"]
            seen.append((res.reason, breaker["fails"], breaker["tripped"]))
        return seen

    def test_a_normal_result_between_technical_failures_keeps_the_breaker_closed(self):
        seen = self.run_rows(["send failed", "outcome unknown", "normal", "send failed", "send failed", "normal",
                              "outcome unknown"])
        self.assertEqual(seen, [("send failed", 1, False), ("outcome unknown", 2, False), ("closed", 0, False),
                                ("send failed", 1, False), ("send failed", 2, False), ("closed", 0, False),
                                ("outcome unknown", 1, False)])
        self.assertFalse(self.breaker.tripped)

    def test_three_technical_results_in_a_row_trip_on_the_third(self):
        seen = self.run_rows(["send failed", "outcome unknown", "send failed"])
        self.assertEqual(seen, [("send failed", 1, False), ("outcome unknown", 2, False), ("send failed", 3, True)])
        self.assertTrue(self.breaker.tripped)

    def test_each_normal_outcome_resets_the_count_and_never_adds_to_it(self):
        cases = [
            ("closed", dict(statuses=(404,)), {}, "closed"),
            ("eligibility unclear", dict(text="Core hours overlap with EST is required. " + GOOD_TEXT), {},
             "eligibility unclear"),
            ("language", dict(text=GERMAN_TEXT), {}, "language"),
            ("unknown ATS", dict(signals={"url": [], "text": []}), {}, "unknown ATS"),
            ("unknown required field", dict(fields=CANALS), {}, "unknown required field"),
            ("platform account", {}, dict(url="https://wellfound.com/jobs/123-engineer"), "platform account"),
            ("duplicate", {}, {}, "duplicate of r0"),
        ]
        for label, adapter_kw, row_kw, reason in cases:
            with self.subTest(label):
                self.setUp()
                env = self.env(self.adapter(**adapter_kw), rows=[row(**row_kw)])
                if label == "duplicate":
                    env.index.add("r0", resolve(row()["url"], no_fetch).key)
                self.breaker.record(False)
                self.breaker.record(False)
                res = self.process(env, row(**row_kw))
                self.assertEqual(res.reason, reason)
                self.assertEqual(self.state()["breaker"], {"fails": 0, "tripped": False})


class SortKey(unittest.TestCase):
    def test_orders_rank_descending_then_newest_first_and_blank_rank_last(self):
        rows = [row("a", rank="", posted="2026-11-25"), row("b", rank="40", posted="2026-11-01"),
                row("c", rank="40", posted="2026-11-20"), row("d", rank="100"), row("e", rank="0")]
        self.assertEqual([r["id"] for r in sorted(rows, key=S.sort_key)], ["d", "c", "b", "e", "a"])


TOKEN = "T" * 48
SERVER_URL = "https://script.google.com/macros/s/AKfake/exec"


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.raw = json.dumps(payload).encode("utf-8")

    def read(self, limit: int = -1) -> bytes:
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


class FakePage:
    url = "https://jobs.ashbyhq.com/atomic/confirmation"


class Cli(Base):
    """main() with the state directory in a temp dir, the environment injected and stdout captured."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"JOBS_SEND_DIR": str(self.dir)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.builds: list[bool] = []

    def config(self) -> Path:
        path = self.dir / "sender.json"
        path.write_text(json.dumps({"url": SERVER_URL, "token": TOKEN}), encoding="utf-8")
        return path

    def server(self, **answers: dict):
        """A SenderClient factory over a fake web app: returns (factory, the actions called, the raw request bodies)."""
        actions: list[str] = []
        bodies: list[bytes] = []

        def opener(request, timeout=None):
            bodies.append(request.data)
            action = json.loads(request.data)["action"]
            actions.append(action)
            return FakeResponse({"ok": True, **answers[action]})

        return (lambda config: SenderClient(config, opener)), actions, bodies

    def main(self, *argv: str, env: S.Env | None = None) -> tuple[int, str, str]:
        def build(assist: bool = False) -> S.Env:
            self.builds.append(assist)
            assert env is not None, "build_env was called"
            return env

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(S, "build_env", build), mock.patch.object(S, "make_client", lambda: env.client), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = S.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def line(out: str, rid: str) -> str:
        """The one output line about row `rid`."""
        found = [ln for ln in out.splitlines() if ln.startswith(rid + " ") or ln.startswith(rid + ":")]
        assert len(found) == 1, f"one line about {rid} expected in:\n{out}"
        return found[0]

    def trip(self) -> None:
        for _ in range(3):
            self.breaker.record(False)
        self.assertTrue(self.breaker.tripped)


class CliTick(Cli):
    def test_tick_prints_one_line_per_row_and_exits_0_even_when_a_row_was_queued(self):
        rows = [row("r1", ashby_url(1), rank="90"), row("r2", ashby_url(2), rank="80")]
        env = self.env(self.adapter(statuses=(200,), outcome="sent"), rows=rows)
        env.adapters["ashby"].outcome_value = "not_sent"
        code, out, _ = self.main("tick", env=env)
        self.assertEqual(code, 0)
        for rid in ("r1", "r2"):
            self.assertIn("queue tab", self.line(out, rid))
            self.assertIn("send failed", self.line(out, rid))
            self.assertIn(W.FORM_ERROR, self.line(out, rid))

    def test_tick_max_limits_the_rows_claimed(self):
        rows = [row("r1", ashby_url(1), rank="90"), row("r2", ashby_url(2), rank="80")]
        env = self.env(self.adapter(), rows=rows)
        code, out, _ = self.main("tick", "--max", "1", env=env)
        self.assertEqual((code, self.claims()), (0, ["r1"]))
        self.assertIn("Atomic Invest", self.line(out, "r1"))
        self.assertTrue(self.line(out, "r1").endswith(": sent"))
        self.assertEqual(self.builds, [False])

    def test_tick_dry_run_claims_and_writes_nothing(self):
        env = self.env(self.adapter(), rows=[row()])
        code, out, _ = self.main("tick", "--dry-run", env=env)
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN: nothing sent", out)
        self.assertEqual(self.server_calls(), [("rows",)])
        self.assertNotIn(("adapter", "submit"), self.trace)

    def test_a_real_tick_with_sending_on_reminds_to_turn_it_off_and_a_dry_run_does_not(self):
        for argv, reminded in ((("tick",), True), (("tick", "--dry-run"), False), (("one", "r1"), True),
                               (("one", "r1", "--dry-run"), False)):
            with self.subTest(argv=argv):
                self.setUp()
                env = self.env(self.adapter(), rows=[row()])
                code, out, _ = self.main(*argv, env=env)
                self.assertEqual(code, 0)
                self.assertEqual(S.SENDING_ON in out, reminded)

    def test_tick_says_why_nothing_was_processed(self):
        for enabled, rows, why in ((False, [row()], "enabled = no"), (True, [], "no triaged row")):
            with self.subTest(enabled=enabled):
                self.setUp()
                env = self.env(self.adapter(), rows=rows, enabled=enabled)
                code, out, _ = self.main("tick", env=env)
                self.assertEqual((code, self.claims()), (0, []))
                self.assertIn(why, out)

    def test_a_tripped_breaker_exits_2_before_building_the_environment_or_calling_the_server(self):
        self.trip()
        for argv in (("tick",), ("one", "r1")):
            code, out, err = self.main(*argv, env=None)
            self.assertEqual(code, 2)
            self.assertIn("resume", out + err)
        self.assertEqual(self.builds, [])
        self.assertEqual(self.trace, [])

    def test_a_dry_run_goes_ahead_with_the_breaker_tripped(self):
        self.trip()
        env = self.env(self.adapter(), rows=[row()])
        code, out, _ = self.main("one", "r1", "--dry-run", env=env)
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN: nothing sent", out)

    def test_an_unreadable_state_file_exits_1_and_names_the_file(self):
        (self.dir / "state.json").write_text("{not json", encoding="utf-8")
        code, out, err = self.main("tick", env=None)
        self.assertEqual(code, 1)
        self.assertIn(str(self.dir / "state.json"), out + err)
        self.assertEqual(self.builds, [])

    def test_unreadable_state_found_during_the_tick_exits_1_not_with_a_traceback(self):
        env = self.env(self.adapter(), rows=[row()])
        original = self.limiter.visit_wait

        def corrupt(host):
            (self.dir / "state.json").write_text("{not json", encoding="utf-8")
            return original(host)

        self.limiter.visit_wait = corrupt
        code, out, err = self.main("tick", env=env)
        self.assertEqual(code, 1)
        self.assertIn(str(self.dir / "state.json"), out + err)


class CliOne(Cli):
    def test_one_dry_run_prints_the_notice_and_never_claims(self):
        env = self.env(self.adapter(), rows=[row()])
        code, out, _ = self.main("one", "r1", "--dry-run", env=env)
        self.assertEqual(code, 0)
        self.assertIn("DRY RUN: nothing sent", out)
        self.assertEqual(self.claims(), [])
        self.assertEqual(self.finishes(), [])
        self.assertEqual(self.builds, [False])

    def test_one_sends_through_the_normal_pipeline(self):
        env = self.env(self.adapter(), rows=[row()])
        code, out, _ = self.main("one", "r1", env=env)
        self.assertEqual(code, 0)
        self.assertTrue(self.line(out, "r1").endswith(": sent"))
        self.assertEqual(self.claims(), ["r1"])
        self.assertIn(("adapter", "submit"), self.trace)

    def test_one_with_an_unknown_id_exits_1_and_claims_nothing(self):
        env = self.env(self.adapter(), rows=[row()])
        code, out, err = self.main("one", "nope", env=env)
        self.assertEqual(code, 1)
        self.assertIn("nope", out + err)
        self.assertEqual(self.claims(), [])

    def queue_case(self, decision: str = "", **kw: str) -> dict:
        case = {"ts": "2026-11-27T10:00:00Z", "id": "r9", "company": "Acme", "title": "Backend Engineer",
                "url": ashby_url(9), "reason": "send failed", "detail": W.FORM_ERROR, "options": "", "decision": decision}
        case.update(kw)
        return case

    def test_one_on_a_row_hidden_by_an_open_queue_case_says_so_and_gives_the_options(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.queue_rows = [self.queue_case("send as is", ts="2026-11-20T10:00:00Z"), self.queue_case()]
        code, out, err = self.main("one", "r9", env=env)
        self.assertEqual((code, self.claims()), (1, []))
        self.assertIn("open case", err)
        self.assertIn("Acme", err)
        self.assertIn(W.FORM_ERROR, err)
        self.assertIn(W.options("send failed", W.FORM_ERROR), err)

    def test_one_on_a_row_closed_in_the_queue_names_the_decision(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.queue_rows = [self.queue_case(" Ignore ")]
        code, out, err = self.main("one", "r9", env=env)
        self.assertEqual((code, self.claims()), (1, []))
        self.assertIn("Ignore", err)
        self.assertNotIn("open case", err)

    def test_one_on_a_row_released_in_the_queue_or_without_a_case_lists_the_other_causes(self):
        for cases in ([], [self.queue_case("answer: 2 years")]):
            with self.subTest(cases=cases):
                self.setUp()
                env = self.env(self.adapter(), rows=[row()])
                self.client.queue_rows = cases
                code, out, err = self.main("one", "r9", env=env)
                self.assertEqual(code, 1)
                self.assertIn("no row with this id", err)
                self.assertIn("triage PASS", err)
                self.assertNotIn("open case", err)

    def test_one_with_the_queue_unreadable_lists_the_open_case_among_the_causes(self):
        env = self.env(self.adapter(), rows=[row()])
        self.client.queue_down = True
        code, out, err = self.main("one", "r9", env=env)
        self.assertEqual((code, self.claims()), (1, []))
        self.assertIn("no row with this id", err)
        self.assertIn("open case", err)

    def test_one_assist_builds_a_visible_browser_and_never_reads_stdin(self):
        env = self.env(self.adapter(signals={"url": [], "text": []}), rows=[row()])
        with mock.patch.object(S, "_confirm_in_browser", lambda page: S.CHOICE_SENT), \
                mock.patch("builtins.input", side_effect=EOFError), mock.patch("sys.stdin", io.StringIO()):
            code, out, _ = self.main("one", "r1", "--assist", env=env)
        self.assertEqual((code, self.builds), (0, [True]))
        self.assertEqual(self.claims(), ["r1"])
        self.assertTrue(self.line(out, "r1").startswith("r1 (Atomic Invest"))
        self.assertIn("sent (assisted", self.line(out, "r1"))

    def test_dry_run_and_assist_together_are_a_usage_error_with_exit_1(self):
        env = self.env(self.adapter(), rows=[row()])
        code, _, err = self.main("one", "r1", "--dry-run", "--assist", env=env)
        self.assertEqual(code, 1)
        self.assertIn("--assist", err)
        self.assertEqual(self.trace, [])


class Assist(Cli):
    @contextlib.contextmanager
    def new_page(self):
        self.trace.append(("page", "open"))
        self.page = FakePage()
        try:
            yield self.page
        finally:
            self.trace.append(("page", "close"))

    def run_assist(self, choice: str | None | Exception, **adapter_kw):
        a = self.adapter(signals={"url": [], "text": []}, **adapter_kw)  # no signals: assist is how they are found
        env = self.env(a, rows=[row()])

        def confirm(page) -> str | None:
            if isinstance(choice, Exception):
                raise choice
            return choice

        with contextlib.redirect_stdout(io.StringIO()):
            return S.assist(env, row(), confirm=confirm, state_dir=self.dir)

    def observed_files(self) -> list[Path]:
        return sorted(self.dir.glob("observed-*.json"))

    def observed(self) -> dict:
        (path,) = self.observed_files()
        return json.loads(path.read_text(encoding="utf-8"))

    def test_it_went_through_finishes_sent_as_assisted_and_records_what_the_page_showed(self):
        self.assert_finished_sent(self.run_assist(S.CHOICE_SENT))
        observed = self.observed()
        self.assertEqual(set(observed), {"ats", "before", "after", "ts"})
        self.assertEqual(observed["ats"], "ashby")
        self.assertEqual(observed["before"], {"url": FakePage.url, "text": GOOD_TEXT})
        self.assertEqual(observed["after"], {"url": FakePage.url, "text": GOOD_TEXT})
        self.assertRegex(self.observed_files()[0].name, r"^observed-ashby-\d{8}-\d{6}\.json$")
        self.assertEqual(self.state()["hosts"][ASHBY_HOST]["sends"], [self.now[0]])

    def test_the_before_state_is_taken_when_the_form_is_filled_and_the_after_state_when_the_person_answers(self):
        a = self.adapter(signals={"url": [], "text": []})
        env = self.env(a, rows=[row()])
        confirmation = "https://jobs.ashbyhq.com/atomic/0000abcd/confirmation?x=1&y=" + "z" * 300

        def confirm(page) -> str:
            self.page.url = confirmation  # the person pressed Submit and the page moved on
            a.text = "Thanks for applying, we will be in touch"
            return S.CHOICE_SENT

        with contextlib.redirect_stdout(io.StringIO()):
            res = S.assist(env, row(), confirm=confirm, state_dir=self.dir)
        self.assertEqual(res.kind, "sent")
        observed = self.observed()
        self.assertEqual(observed["before"], {"url": FakePage.url, "text": GOOD_TEXT})
        self.assertEqual(observed["after"], {"url": confirmation, "text": "Thanks for applying, we will be in touch"})

    def test_the_observed_text_is_cut_at_2000_characters_in_both_states(self):
        long_text = "word " * 1000
        self.run_assist(S.CHOICE_SENT, text=long_text, description_text=GOOD_TEXT)
        observed = self.observed()
        self.assertEqual(S.OBSERVED_TEXT_CHARS, 2000)
        self.assertEqual(observed["before"]["text"], long_text[:2000])
        self.assertEqual(observed["after"]["text"], long_text[:2000])

    def test_every_run_writes_its_own_file_and_never_overwrites_one_even_in_the_same_second(self):
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(1_800_000_000.0))
        with mock.patch.object(S.time, "time", return_value=1_800_000_000.0):
            self.run_assist(S.CHOICE_SENT, text=GOOD_TEXT)
            self.run_assist(S.CHOICE_SENT, text=GOOD_TEXT + " second run")
        names = [p.name for p in self.observed_files()]
        self.assertEqual(names, [f"observed-ashby-{stamp}-2.json", f"observed-ashby-{stamp}.json"])
        texts = {p.name: json.loads(p.read_text(encoding="utf-8"))["before"]["text"] for p in self.observed_files()}
        self.assertEqual(texts[f"observed-ashby-{stamp}.json"], GOOD_TEXT)
        self.assertEqual(texts[f"observed-ashby-{stamp}-2.json"], GOOD_TEXT + " second run")

    def test_it_fills_the_form_but_never_submits(self):
        self.run_assist(S.CHOICE_SENT)
        self.assertNotIn("submit", [c[0] for c in self.adapter_calls()])
        self.assertIn("fill_text", [c[0] for c in self.adapter_calls()])
        self.assertEqual([(r.kind, r.reason) for r in self.logs], [("sent", "")])

    def test_i_did_not_send_it_finishes_send_failed_and_writes_no_observation(self):
        res = self.run_assist(S.CHOICE_NOT_SENT)
        self.assertEqual((res.kind, res.reason), ("queued", "send failed"))
        (finish,) = self.finishes()
        self.assertEqual(finish[2:4], ("failed", fin(reason="send failed", detail=finish[3]["detail"])))
        self.assertEqual(self.observed_files(), [])
        self.assertEqual(self.state()["hosts"][ASHBY_HOST]["sends"], [])

    def assert_queued_unknown(self, res: S.Result) -> None:
        """The form may have gone out: one `outcome unknown` case in the queue, no finish, no send counted."""
        self.assertEqual((res.kind, res.reason), ("unknown", "outcome unknown"))
        self.assertEqual([c[:3] for c in self.server_calls()], [("claim", "r1"), ("queue_add", "r1", "outcome unknown")])
        self.assertEqual(self.state()["hosts"][ASHBY_HOST]["sends"], [])

    def test_not_sure_queues_outcome_unknown_and_keeps_what_the_page_showed(self):
        self.assert_queued_unknown(self.run_assist(S.CHOICE_NOT_SURE))
        self.assertEqual(self.observed()["after"], {"url": FakePage.url, "text": GOOD_TEXT})

    def test_not_sure_on_a_page_that_cannot_be_read_writes_no_observation(self):
        a = self.adapter(signals={"url": [], "text": []})
        env = self.env(a, rows=[row()])

        def confirm(page) -> str:
            a.page_text = mock.Mock(side_effect=RuntimeError("page closed"))
            return S.CHOICE_NOT_SURE

        with contextlib.redirect_stdout(io.StringIO()):
            self.assert_queued_unknown(S.assist(env, row(), confirm=confirm, state_dir=self.dir))
        self.assertEqual(self.observed_files(), [])

    def test_no_answer_because_the_browser_closed_or_the_wait_ran_out_queues_outcome_unknown(self):
        self.assert_queued_unknown(self.run_assist(None))
        self.assertEqual(self.observed_files(), [])

    def test_a_browser_question_that_fails_is_outcome_unknown_never_send_failed(self):
        self.assert_queued_unknown(self.run_assist(RuntimeError("Target page, context or browser has been closed")))
        self.assertEqual(self.observed_files(), [])

    def assert_finished_sent(self, res: S.Result) -> None:
        """Sent with the assisted channel and a detail that starts with `assisted:`, which the dashboard reads."""
        self.assertEqual((res.kind, res.id, res.reason), ("sent", "r1", ""))
        self.assertTrue(res.detail.startswith("assisted:"), res.detail)
        self.assertEqual(self.server_calls(), [
            ("claim", "r1"),
            ("finish", "r1", "sent", fin(channel="ats-form:ashby (assisted)", detail=res.detail, ats="ashby", lang="en",
                                         text="(no note)")),
        ])

    def test_a_failing_record_send_cannot_change_a_confirmed_send(self):
        for error in (OSError("disk full"), LimitsError("state.json is not valid JSON")):
            with self.subTest(error=type(error).__name__):
                self.trace.clear()
                for earlier in self.observed_files():  # a run never overwrites a file, so the first subtest's stays
                    earlier.unlink()
                self.logs.clear()
                with mock.patch.object(self.limiter, "record_send", side_effect=error):
                    res = self.run_assist(S.CHOICE_SENT)
                self.assert_finished_sent(res)
                self.assertEqual(len(self.observed_files()), 1)
                self.assertEqual([(r.kind, r.reason) for r in self.logs], [("warn", "bookkeeping"), ("sent", "")])

    def test_the_outcome_is_written_before_the_local_bookkeeping(self):
        seen: list[list] = []
        with mock.patch.object(self.limiter, "record_send", side_effect=lambda host: seen.append(list(self.finishes()))):
            res = self.run_assist(S.CHOICE_SENT)
        self.assertEqual(res.kind, "sent")
        self.assertEqual([[f[2] for f in finishes] for finishes in seen], [["sent"]])  # finish was already called

    def test_an_unencodable_page_text_still_saves_the_url_and_finishes_sent(self):
        res = self.run_assist(S.CHOICE_SENT, text="\ud83d" + GOOD_TEXT)
        self.assert_finished_sent(res)
        self.assertEqual(len(self.finishes()), 1)
        self.assertEqual(self.finishes()[0][2], "sent")
        observed = self.observed()
        for state in ("before", "after"):
            self.assertEqual(observed[state]["url"], FakePage.url)
            self.assertEqual(observed[state]["text"][1:20], GOOD_TEXT[:19])

    def test_a_failing_observation_write_cannot_change_a_confirmed_send(self):
        with mock.patch.object(S.J, "atomic_write", side_effect=ValueError("bad value")):
            res = self.run_assist(S.CHOICE_SENT)
        self.assert_finished_sent(res)
        self.assertEqual(self.state()["hosts"][ASHBY_HOST]["sends"], [self.now[0]])

    def test_claim_still_goes_through_the_server_and_a_refusal_stops_before_the_browser(self):
        a = self.adapter()
        env = self.env(a, rows=[row()])
        self.client.refuse["r1"] = "cap_mid"
        res = S.assist(env, row(), confirm=lambda page: S.CHOICE_SENT, state_dir=self.dir)
        self.assertEqual((res.kind, res.reason), ("refused", "cap_mid"))
        self.assertEqual(self.trace, [("claim", "r1")])

    def test_a_form_that_needs_an_unknown_field_is_still_queued_without_asking(self):
        a = self.adapter(fields=CANALS, signals={"url": [], "text": []})
        env = self.env(a, rows=[row()])
        asked: list = []
        res = S.assist(env, row(), confirm=lambda page: asked.append(page) or S.CHOICE_SENT, state_dir=self.dir)
        self.assertEqual((res.kind, res.reason), ("queued", "unknown required field"))
        self.assertEqual(asked, [])

    def test_the_default_question_is_the_browser_panel_and_the_default_dir_is_the_state_dir(self):
        env = self.env(self.adapter(signals={"url": [], "text": []}), rows=[row()])
        with mock.patch.object(S, "_confirm_in_browser", lambda page: S.CHOICE_SENT), \
                contextlib.redirect_stdout(io.StringIO()):
            res = S.assist(env, row())
        self.assertEqual(res.kind, "sent")
        self.assertEqual(len(self.observed_files()), 1)

    def test_the_confirmation_is_recorded_even_when_the_page_cannot_be_read_after_the_click(self):
        a = self.adapter(signals={"url": [], "text": []})
        env = self.env(a, rows=[row()])

        def unreadable(page):  # the pipeline reads `description`, so every `page_text` call is the observation
            raise RuntimeError("page closed")

        a.page_text = unreadable
        with contextlib.redirect_stdout(io.StringIO()):
            res = S.assist(env, row(), confirm=lambda page: S.CHOICE_SENT, state_dir=self.dir)
        self.assertEqual(res.kind, "sent")
        self.assertEqual(self.observed()["before"], {"url": FakePage.url, "text": ""})
        self.assertEqual(self.observed()["after"], {"url": FakePage.url, "text": ""})


class StatusAndResume(Cli):
    NOW = time.mktime((2026, 11, 27, 12, 0, 0, 0, 0, -1))

    def write_log(self, *records: dict) -> None:
        base = {"ts": "", "id": "", "kind": "", "reason": "", "detail": ""}
        (self.dir / "log.jsonl").write_text("".join(json.dumps({**base, **r}) + "\n" for r in records), encoding="utf-8")

    def section(self, report: str, head: str) -> list[str]:
        """The report lines from the one starting with `head` up to the next unindented line."""
        lines = report.splitlines()
        start = next(i for i, ln in enumerate(lines) if ln.startswith(head))
        end = next((i for i in range(start + 1, len(lines)) if not lines[i].startswith(" ")), len(lines))
        return lines[start:end]

    def test_status_answers_sending_today_queue_breaker_and_paused_sites(self):
        self.trip()
        self.now[0] = self.NOW
        self.limiter.pause("jobs.ashbyhq.com", hours=5, reason="it answered 403")
        self.now[0] = self.NOW - 3 * 3600
        self.limiter.pause("boards.greenhouse.io", hours=1, reason="old")  # ended 2h ago
        self.write_log(
            {"ts": "2026-11-26T23:59:59", "id": "y1", "kind": "sent", "company": "Yesterday Co"},
            {"ts": "2026-11-27T09:00:00", "id": "s1", "kind": "sent", "company": "Acme", "title": "Backend Engineer"},
            {"ts": "2026-11-27T09:05:00", "id": "s2", "kind": "sent", "company": "Initech",
             "detail": "assisted: the person saw it go through"},
            {"ts": "2026-11-27T09:30:00", "id": "f0", "kind": "queued", "reason": "send failed", "detail": "older"},
            {"ts": "2026-11-27T10:00:00", "id": "f1", "kind": "queued", "reason": "captcha", "detail": "a"},
            {"ts": "2026-11-27T10:10:00", "id": "q1", "kind": "queued", "reason": "language", "detail": "es"},
            {"ts": "2026-11-27T10:30:00", "id": "f2", "kind": "unknown", "reason": "outcome unknown", "detail": "b"},
            {"ts": "2026-11-27T10:40:00", "id": "f3", "kind": "queued", "reason": "send failed", "detail": W.NO_FORM},
            {"ts": "2026-11-27T11:00:00", "id": "d1", "kind": "dry"},
            {"ts": "2026-11-27T11:10:00", "id": "w1", "kind": "waiting", "reason": "host paused"},
            {"ts": "2026-11-27T11:30:00", "id": "x1", "kind": "refused", "reason": "cap_mid"})
        client = FakeClient(self.trace, [], enabled=False)
        client.control = lambda: Control(False, "09:00 a 20:00", "", "", {"enabled": "no", "cap_mid": "15"})
        case = {"company": "Acme", "title": "Backend Engineer", "reason": "send failed", "detail": "x", "decision": ""}
        client.queue_rows = [{**case, "id": "o1"}, {**case, "id": "o2", "reason": "outcome unknown"},
                             {**case, "id": "o3", "decision": "send as is"}, {**case, "id": "o4", "decision": "ignore"},
                             {**case, "id": "o5", "decision": ""}, {**case, "id": "o5", "decision": "manual"}]
        report = S.status_report(client, self.dir, self.NOW)

        self.assertNotIn(S.SENDING_ON, report)
        self.assertIn("enabled = no", report.splitlines()[0])
        self.assertIn("09:00 a 20:00", report)
        self.assertIn("15 mid a day", report)

        today = self.section(report, "Today")
        self.assertIn("2026-11-27", today[0])
        self.assertIn("2 sent", today[0])
        self.assertIn("4 to the queue", today[0])
        self.assertIn("1 outcome unknown", today[0])
        self.assertIn("1 not taken", today[0])
        self.assertIn("1 waiting", today[0])
        self.assertNotIn("dry", today[0])
        self.assertEqual([ln.split(":", 1)[1].strip() for ln in today[1:]],
                         ["s1 (Acme, Backend Engineer)", "s2 (Initech) (assisted)"])

        waiting = self.section(report, "Waiting for you")
        self.assertIn("2 (1 send failed, 1 outcome unknown)", waiting[0])
        self.assertEqual([ln.split()[0] for ln in waiting[1:]], ["o1", "o2"])

        breaker = self.section(report, "Breaker")
        self.assertIn("TRIPPED", breaker[0])
        self.assertIn("3 of 3", breaker[0])
        self.assertIn("python scripts/send.py resume", breaker[0])
        self.assertEqual([ln.split(":")[0].strip() for ln in breaker[1:]], ["f1", "f2", "f3"])

        paused = self.section(report, "Paused")
        self.assertEqual(len([ln for ln in paused if "boards.greenhouse.io" in ln]), 0)
        ashby = [ln for ln in paused if "jobs.ashbyhq.com" in ln]
        self.assertEqual(len(ashby), 1)
        self.assertIn("5h 0m left", ashby[0])
        self.assertIn("it answered 403", ashby[0])
        self.assertIn("unpause", paused[-1])

    def test_status_with_no_state_no_log_and_an_empty_queue_is_all_quiet(self):
        client = FakeClient(self.trace, [])
        client.control = lambda: Control(True, "", "", "", {"enabled": "yes"})
        report = S.status_report(client, self.dir, self.NOW)
        self.assertEqual(report.splitlines()[0], S.SENDING_ON)
        self.assertIn("refuses every claim", self.section(report, "Window")[0])  # no window: the server claims nothing
        self.assertIn("nothing yet", self.section(report, "Today")[0])
        self.assertEqual(self.section(report, "Waiting for you"), ["Waiting for you in the queue tab: nothing"])
        self.assertEqual(len(self.section(report, "Breaker")), 1)
        self.assertIn("0 of 3", self.section(report, "Breaker")[0])
        self.assertEqual(self.section(report, "Paused"), ["Paused sites: none"])

    def test_an_unread_decision_points_to_the_options_of_that_case(self):
        client = FakeClient(self.trace, [])
        client.control = lambda: Control(False, "09:00 a 20:00", "", "", {"enabled": "no"})
        client.queue_rows = [
            {"id": "u1", "company": "Acme", "reason": "outcome unknown", "detail": "no confirmation", "options": "",
             "decision": "retry"},
            {"id": "f1", "company": "Initech", "reason": "send failed", "detail": W.FORM_ERROR,
             "options": "the words of this case", "decision": "again"}]
        waiting = self.section(S.status_report(client, self.dir, self.NOW), "Waiting for you")
        u1, f1 = (next(ln for ln in waiting if rid in ln) for rid in ("u1", "f1"))
        self.assertIn(W.options("outcome unknown", "no confirmation"), u1)  # an older case with a blank options cell
        self.assertNotIn("answer:", u1)  # never a decision that releases an outcome unknown row into a loop
        self.assertIn("the words of this case", f1)

    def test_status_keeps_going_and_says_so_when_the_server_does_not_answer(self):
        client = FakeClient(self.trace, [])
        client.control = mock.Mock(side_effect=SenderError("network error after 3 attempts: boom"))
        client.queue_down = True
        report = S.status_report(client, self.dir, self.NOW)
        self.assertIn("unknown", self.section(report, "Sending")[0])
        self.assertIn("network error after 3 attempts: boom", self.section(report, "Sending")[0])
        self.assertIn("unknown", self.section(report, "Waiting for you")[0])
        self.assertIn("ok", self.section(report, "Breaker")[0])

    def test_status_never_prints_the_token(self):
        config = self.config()
        factory, actions, bodies = self.server(control_get={"control": {"enabled": "yes", "window": "09:00-18:00"}},
                                               queue_list={"queue": []})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(S, "CONFIG", config), mock.patch.object(S, "SenderClient", factory), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = S.main(["status"])
        self.assertEqual(code, 0)
        self.assertEqual(actions, ["control_get", "queue_list"])
        self.assertIn(TOKEN.encode(), bodies[0])  # the token did go to the server...
        shown = out.getvalue() + err.getvalue()
        self.assertIn(S.SENDING_ON, shown)
        self.assertIn("09:00-18:00", shown)
        self.assertIn("Breaker", shown)
        self.assertNotIn(TOKEN, shown)  # ...and not to the screen
        self.assertNotIn("TTTT", shown)

    def test_status_without_a_sender_json_exits_1_and_names_the_file(self):
        missing = self.dir / "nope" / "sender.json"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(S, "CONFIG", missing), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = S.main(["status"])
        self.assertEqual(code, 1)
        self.assertIn(str(missing), out.getvalue() + err.getvalue())

    def test_resume_clears_the_breaker_and_keeps_the_paused_hosts(self):
        self.limiter.pause(ASHBY_HOST)
        self.trip()
        code, out, _ = self.main("resume", env=None)
        self.assertEqual(code, 0)
        self.assertFalse(self.breaker.tripped)
        self.assertEqual(self.state()["breaker"], {"fails": 0, "tripped": False})
        self.assertIn("paused_until", self.state()["hosts"][ASHBY_HOST])
        self.assertEqual(self.builds, [])
        self.assertIn("breaker", out)

    def test_after_resume_a_tick_runs_again(self):
        self.trip()
        env = self.env(self.adapter(), rows=[row()])
        self.assertEqual(self.main("tick", env=env)[0], 2)
        self.main("resume", env=env)
        code, out, _ = self.main("tick", env=env)
        self.assertEqual(code, 0)
        self.assertTrue(self.line(out, "r1").endswith(": sent"))

    def test_unpause_lifts_only_that_site_and_a_later_run_visits_it(self):
        self.now[0] = time.time()  # `unpause` runs on the real clock
        self.limiter.pause(ASHBY_HOST, reason="it answered 403")
        self.limiter.pause(GH_HOST)
        code, out, _ = self.main("unpause", ASHBY_HOST, env=None)
        self.assertEqual(code, 0)
        self.assertFalse(self.limiter.paused(ASHBY_HOST))
        self.assertTrue(self.limiter.paused(GH_HOST))
        self.assertEqual(self.main("unpause", ASHBY_HOST, env=None)[0], 0)  # twice is harmless
        env = self.env(self.adapter(), rows=[row()])
        self.assertEqual(S.process_row(env, row()).kind, "sent")

    def test_the_tripped_breaker_message_names_the_last_failures(self):
        self.trip()
        self.write_log({"ts": "2026-11-27T10:00:00", "id": "f1", "kind": "queued", "reason": "captcha"},
                       {"ts": "2026-11-27T10:05:00", "id": "q1", "kind": "queued", "reason": "language"},
                       {"ts": "2026-11-27T10:10:00", "id": "f2", "kind": "queued", "reason": "send failed",
                        "detail": W.FORM_ERROR})
        code, out, err = self.main("tick", env=None)
        self.assertEqual(code, 2)
        self.assertIn("f1", err)
        self.assertIn(W.FORM_ERROR, err)
        self.assertNotIn("q1", err)

    def test_resume_on_a_corrupt_state_file_exits_1_names_it_and_keeps_it(self):
        path = self.dir / "state.json"
        path.write_text("{not json", encoding="utf-8")
        code, out, err = self.main("resume", env=None)
        self.assertEqual(code, 1)
        self.assertIn(str(path), out + err)
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")


class BuildEnv(Cli):
    def build(self, *, config: Path | None = None, identity=lambda: IDENTITY, answers=({"pattern": "x"},), assist=False):
        config = config or self.config()
        factory, _, _ = self.server(answers_list={"answers": list(answers)})
        with mock.patch.object(S, "CONFIG", config), mock.patch.object(S, "SenderClient", factory), \
                mock.patch.object(S, "load_identity", identity):
            return S.build_env(assist)

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(S, "_sync_playwright", lambda: None)  # no Playwright needed to build the environment
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_missing_playwright_is_a_config_error_with_the_install_command(self):
        def not_installed():
            raise ImportError("No module named 'playwright'")

        with mock.patch.object(S, "_sync_playwright", not_installed), self.assertRaises(S.ConfigError) as ctx:
            self.build()
        self.assertIn("playwright install chromium", str(ctx.exception))

    def test_wires_every_part_to_the_state_directory(self):
        env = self.build()
        self.assertEqual(env.limiter.path, self.dir / "state.json")
        self.assertEqual(env.breaker.path, self.dir / "state.json")
        self.assertEqual(env.index.path, self.dir / "resolved.json")
        self.assertEqual(env.identity, IDENTITY)
        self.assertEqual(env.answers, [{"pattern": "x"}])
        self.assertEqual(set(env.adapters), {"greenhouse", "ashby"})

    def test_a_missing_sender_json_is_a_config_error_naming_the_file(self):
        missing = self.dir / "nope" / "sender.json"
        with self.assertRaises(S.ConfigError) as ctx:
            self.build(config=missing)
        self.assertIn(str(missing), str(ctx.exception))

    def test_a_profile_without_a_required_value_is_a_config_error(self):
        def broken():
            raise ValueError("profile.md has no email")

        with self.assertRaises(S.ConfigError) as ctx:
            self.build(identity=broken)
        self.assertIn("profile.md has no email", str(ctx.exception))

    def test_a_missing_profile_file_is_a_config_error(self):
        def broken():
            raise FileNotFoundError("profile.md")

        with self.assertRaises(S.ConfigError):
            self.build(identity=broken)

    def test_an_unreadable_answers_tab_is_a_config_error(self):
        config = self.config()
        with mock.patch.object(S, "CONFIG", config), \
                mock.patch.object(S, "SenderClient", lambda c: SenderClient(c, mock.Mock(side_effect=ConnectionError("down")))), \
                mock.patch.object(S, "load_identity", lambda: IDENTITY), \
                mock.patch.object(J, "CALL_PAUSE", 0):
            with self.assertRaises(S.ConfigError) as ctx:
                S.build_env()
        self.assertIn("answers", str(ctx.exception))

    def test_main_turns_a_config_error_into_exit_1_with_a_clear_message(self):
        out, err = io.StringIO(), io.StringIO()
        missing = self.dir / "nope" / "sender.json"
        with mock.patch.object(S, "CONFIG", missing), mock.patch.object(S, "load_identity", lambda: IDENTITY), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = S.main(["tick"])
        self.assertEqual(code, 1)
        self.assertIn(str(missing), out.getvalue() + err.getvalue())

    def test_main_turns_a_broken_profile_into_exit_1(self):
        config = self.config()
        factory, actions, _ = self.server(answers_list={"answers": []})

        def broken():
            raise ValueError("profile.md has no phone")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(S, "CONFIG", config), mock.patch.object(S, "SenderClient", factory), \
                mock.patch.object(S, "load_identity", broken), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = S.main(["tick"])
        self.assertEqual(code, 1)
        self.assertIn("profile.md has no phone", out.getvalue() + err.getvalue())
        self.assertEqual(actions, [])  # it failed before any call to the server


class Log(Cli):
    def test_one_json_line_per_result_with_only_the_five_fields(self):
        log = S.make_log(self.dir, clock=lambda: StatusAndResume.NOW)
        log(S.Result("sent", "r1"))
        log(S.Result("queued", "r2", "captcha", "a captcha is visible"))
        lines = (self.dir / "log.jsonl").read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines]
        self.assertEqual([set(r) for r in records], [{"ts", "id", "kind", "reason", "detail"}] * 2)
        self.assertEqual(records[1], {"ts": "2026-11-27T12:00:00", "id": "r2", "kind": "queued", "reason": "captcha",
                                      "detail": "a captcha is visible"})

    def test_a_logged_send_is_named_in_todays_status(self):
        S.make_log(self.dir, clock=lambda: StatusAndResume.NOW)(
            S.Result("sent", "r1", company="Acme", title="Backend Engineer"))
        report = S.status_report(FakeClient(self.trace, []), self.dir, StatusAndResume.NOW)
        self.assertIn("r1 (Acme, Backend Engineer)", report)

    def test_it_appends_to_what_an_earlier_run_wrote_and_creates_the_directory(self):
        nested = self.dir / "send"
        S.make_log(nested)(S.Result("sent", "r1"))
        S.make_log(nested)(S.Result("sent", "r2"))
        self.assertEqual(len((nested / "log.jsonl").read_text(encoding="utf-8").splitlines()), 2)


class FakeBrowser:
    def __init__(self, headless: bool) -> None:
        self.headless = headless
        self.contexts: list[dict] = []
        self.closed = False

    def new_context(self, **kw):
        self.contexts.append(kw)
        return mock.Mock(new_page=lambda: f"page{len(self.contexts)}")

    def close(self) -> None:
        self.closed = True


class NewPage(unittest.TestCase):
    def setUp(self):
        self.browsers: list[FakeBrowser] = []
        self.exited: list[bool] = []

        @contextlib.contextmanager
        def sync_playwright():
            def launch(headless):
                self.browsers.append(FakeBrowser(headless))
                return self.browsers[-1]

            try:
                yield mock.Mock(chromium=mock.Mock(launch=launch))
            finally:
                self.exited.append(True)

        patcher = mock.patch.object(S, "_sync_playwright", lambda: sync_playwright)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_headless_by_default_and_visible_for_assist(self):
        with S.make_new_page(False)():
            pass
        with S.make_new_page(True)():
            pass
        self.assertEqual([b.headless for b in self.browsers], [True, False])

    def test_one_fresh_browser_and_context_per_row_with_a_standard_chrome_user_agent(self):
        new_page = S.make_new_page(False)
        with new_page() as first:
            pass
        with new_page() as second:
            pass
        self.assertEqual(len(self.browsers), 2)
        self.assertEqual((first, second), ("page1", "page1"))
        agent = self.browsers[0].contexts[0]["user_agent"]
        self.assertIn("Chrome/", agent)
        self.assertNotIn("Headless", agent)

    def test_the_browser_and_playwright_close_when_the_body_raises(self):
        with self.assertRaises(RuntimeError):
            with S.make_new_page(False)():
                raise RuntimeError("boom")
        self.assertTrue(self.browsers[0].closed)
        self.assertEqual(self.exited, [True])

    def test_the_browser_closes_when_the_context_cannot_be_created(self):
        def launch_then_fail(headless):
            browser = FakeBrowser(headless)
            browser.new_context = mock.Mock(side_effect=RuntimeError("no context"))
            self.browsers.append(browser)
            return browser

        @contextlib.contextmanager
        def sync_playwright():
            yield mock.Mock(chromium=mock.Mock(launch=launch_then_fail))

        with mock.patch.object(S, "_sync_playwright", lambda: sync_playwright):
            with self.assertRaises(RuntimeError):
                with S.make_new_page(False)():
                    pass
        self.assertTrue(self.browsers[0].closed)


if __name__ == "__main__":
    unittest.main()
