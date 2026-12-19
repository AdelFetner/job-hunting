"""jobs.py: id rule, ingest dedupe, the approval gate and the follow-up cadence."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from support import lead, run, tmpdir, write_leads

import jobs as J

GATED = ["approved", "applied", "replied", "interview", "offer", "rejected", "no-reply"]
AGENT_OK = ["triaged", "validated", "drafted", "skipped", "closed"]


class IdRule(unittest.TestCase):
    def test_query_fragment_case_and_slash_do_not_change_the_id(self) -> None:
        base = J.lead_id("https://example.com/jobs/1")
        self.assertEqual(len(base), 10)
        for variant in ("https://EXAMPLE.com/jobs/1/", "https://example.com/jobs/1?utm_source=x#top",
                        "  https://example.com/jobs/1//  "):
            self.assertEqual(J.lead_id(variant), base, variant)

    def test_identity_params_keep_distinct_postings_apart(self) -> None:
        # The first real scan merged 36 Hacker News postings into one row before this rule existed.
        self.assertNotEqual(J.lead_id("https://news.ycombinator.com/item?id=1"),
                            J.lead_id("https://news.ycombinator.com/item?id=2"))
        self.assertNotEqual(J.lead_id("https://x.com/careers?gh_jid=1"), J.lead_id("https://x.com/careers?gh_jid=2"))
        self.assertEqual(J.lead_id("https://x.com/careers?gh_jid=1&utm=a"), J.lead_id("https://x.com/careers?gh_jid=1"))

    def test_non_http_urls_have_no_id(self) -> None:
        self.assertEqual(J.lead_id("ftp://example.com/a"), "")
        self.assertEqual(J.lead_id("not a url"), "")


class IngestAndGate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tmpdir()
        self.dir = Path(self._tmp.name)
        self.csv = self.dir / "jobs.csv"
        write_leads(self.dir, [lead(), lead("https://example.com/jobs/1/?utm=x"), lead("https://example.com/jobs/2")])
        res = run("jobs.py", "ingest", str(self.dir / "leads.jsonl"), csv=self.csv)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.id = J.lead_id("https://example.com/jobs/1")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def status(self) -> str:
        return json.loads(run("jobs.py", "get", self.id, csv=self.csv).stdout)["status"]

    def test_ingest_skips_duplicates_inside_the_file_and_across_runs(self) -> None:
        rows = json.loads(run("jobs.py", "list", "--json", csv=self.csv).stdout)
        self.assertEqual(len(rows), 2)  # the third lead is the same posting as the first
        again = run("jobs.py", "ingest", str(self.dir / "leads.jsonl"), csv=self.csv)
        self.assertIn("0 added", again.stdout)

    def test_agent_statuses_pass_and_gated_ones_are_refused_without_the_env_var(self) -> None:
        for s in AGENT_OK:
            self.assertEqual(run("jobs.py", "set-status", self.id, s, csv=self.csv).returncode, 0, s)
        run("jobs.py", "set-status", self.id, "drafted", csv=self.csv)
        for s in GATED:
            res = run("jobs.py", "set-status", self.id, s, csv=self.csv)
            self.assertEqual(res.returncode, 2, s)
        self.assertEqual(self.status(), "drafted")

    def test_update_cannot_smuggle_a_gated_status_or_field(self) -> None:
        for arg in ("status=applied", "applied_on=2026-11-26", "followup_due=2026-12-03", "followups_sent=2",
                    "channel=linkedin"):
            res = run("jobs.py", "update", self.id, arg, csv=self.csv)
            self.assertEqual(res.returncode, 2, arg)
        self.assertEqual(self.status(), "found")

    def test_immutable_columns_cannot_be_changed(self) -> None:
        for arg in ("id=0000000000", "url=https://evil.example", "recorded_by=agent"):
            self.assertNotEqual(run("jobs.py", "update", self.id, arg, csv=self.csv).returncode, 0, arg)

    def test_confirmed_applied_stamps_the_date_and_the_first_follow_up(self) -> None:
        res = run("jobs.py", "set-status", self.id, "applied", csv=self.csv, confirmed=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        row = json.loads(run("jobs.py", "get", self.id, csv=self.csv).stdout)
        self.assertEqual(row["status"], "applied")
        self.assertEqual(row["applied_on"], J.today().isoformat())
        self.assertEqual(row["followup_due"], (J.today() + __import__("datetime").timedelta(days=7)).isoformat())

    def test_unknown_id_and_unknown_status_are_errors(self) -> None:
        self.assertEqual(run("jobs.py", "set-status", "ffffffffff", "triaged", csv=self.csv).returncode, 1)
        self.assertNotEqual(run("jobs.py", "set-status", self.id, "hired", csv=self.csv).returncode, 0)

    def test_cells_are_formula_safe_and_cut(self) -> None:
        self.assertEqual(J.clean_cell("=SUM(A1)"), "'=SUM(A1)")
        self.assertEqual(len(J.clean_cell("x" * 500)), 300)
        self.assertEqual(J.clean_cell("a\nb   c"), "a b c")


class FollowUps(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tmpdir()
        self.dir = Path(self._tmp.name)
        self.csv = self.dir / "jobs.csv"
        write_leads(self.dir, [lead()])
        run("jobs.py", "ingest", str(self.dir / "leads.jsonl"), csv=self.csv)
        self.id = J.lead_id("https://example.com/jobs/1")
        run("jobs.py", "set-status", self.id, "applied", csv=self.csv, confirmed=True)
        self.applied = J.today()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def due(self, day: str) -> dict:
        return json.loads(run("jobs.py", "followups", "--today", day, "--json", csv=self.csv).stdout)

    def day(self, n: int) -> str:
        return (self.applied + __import__("datetime").timedelta(days=n)).isoformat()

    def test_first_follow_up_is_due_on_day_seven_not_before(self) -> None:
        self.assertEqual(self.due(self.day(6))["due"], [])
        self.assertEqual([r["id"] for r in self.due(self.day(7))["due"]], [self.id])

    def test_two_follow_ups_then_the_row_is_cold(self) -> None:
        self.assertEqual(run("jobs.py", "mark-followup-sent", self.id, "--on", self.day(7), csv=self.csv, confirmed=True).returncode, 0)
        self.assertEqual(self.due(self.day(13))["due"], [])          # next one is 7 days after the one sent
        self.assertEqual(len(self.due(self.day(14))["due"]), 1)
        self.assertEqual(run("jobs.py", "mark-followup-sent", self.id, "--on", self.day(14), csv=self.csv, confirmed=True).returncode, 0)
        late = self.due(self.day(60))
        self.assertEqual(late["due"], [])
        self.assertEqual([r["id"] for r in late["cold"]], [self.id])

    def test_recording_a_follow_up_as_sent_is_gated(self) -> None:
        res = run("jobs.py", "mark-followup-sent", self.id, "--on", self.day(7), csv=self.csv)
        self.assertEqual(res.returncode, 2)
        row = json.loads(run("jobs.py", "get", self.id, csv=self.csv).stdout)
        self.assertEqual(row["followups_sent"], "0")


class BatchUpdate(unittest.TestCase):
    """`batch-update` must be exactly as strict as `update` and `set-status`, only faster."""

    def setUp(self) -> None:
        self._tmp = tmpdir()
        self.dir = Path(self._tmp.name)
        self.csv = self.dir / "jobs.csv"
        write_leads(self.dir, [lead(f"https://example.com/jobs/{n}") for n in range(4)])
        run("jobs.py", "ingest", str(self.dir / "leads.jsonl"), csv=self.csv)
        self.ids = [J.lead_id(f"https://example.com/jobs/{n}") for n in range(4)]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def batch(self, items: list[dict], confirmed: bool = False):
        path = self.dir / "batch.jsonl"
        path.write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")
        return run("jobs.py", "batch-update", str(path), csv=self.csv, confirmed=confirmed)

    def row(self, ident: str) -> dict[str, str]:
        return json.loads(run("jobs.py", "get", ident, csv=self.csv).stdout)

    def test_valid_items_are_applied_in_one_call(self) -> None:
        res = self.batch([{"id": self.ids[0], "fields": {"status": "triaged", "notes": "n0"}},
                          {"id": self.ids[1], "fields": {"status": "skipped"}}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.row(self.ids[0])["status"], self.row(self.ids[0])["notes"]), ("triaged", "n0"))
        self.assertEqual(self.row(self.ids[1])["status"], "skipped")

    def test_gated_statuses_and_fields_are_blocked_without_the_env_var_and_do_not_stop_the_rest(self) -> None:
        res = self.batch([{"id": self.ids[0], "fields": {"status": "applied"}},
                          {"id": self.ids[1], "fields": {"applied_on": "2026-11-27"}},
                          {"id": self.ids[2], "fields": {"followup_due": "2026-12-04"}},
                          {"id": self.ids[3], "fields": {"status": "triaged"}}])
        self.assertEqual(res.returncode, 2)
        self.assertEqual([self.row(i)["status"] for i in self.ids], ["found", "found", "found", "triaged"])
        self.assertEqual(self.row(self.ids[1])["applied_on"], "")

    def test_confirmed_batch_applied_stamps_the_dates(self) -> None:
        res = self.batch([{"id": self.ids[0], "fields": {"status": "applied"}}], confirmed=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        row = self.row(self.ids[0])
        self.assertEqual((row["status"], row["applied_on"]), ("applied", J.today().isoformat()))
        self.assertNotEqual(row["followup_due"], "")

    def test_bad_values_immutable_columns_and_unknown_ids_are_skipped_not_fatal(self) -> None:
        res = self.batch([{"id": self.ids[0], "fields": {"decision": "Hire now"}},
                          {"id": self.ids[0], "fields": {"url": "https://evil.example"}},
                          {"id": "ffffffffff", "fields": {"notes": "x"}},
                          {"id": self.ids[1], "fields": {"score": "9.9"}},
                          {"id": self.ids[2], "fields": {"notes": "kept"}}])
        self.assertEqual(res.returncode, 1)
        self.assertEqual(self.row(self.ids[2])["notes"], "kept")
        self.assertEqual((self.row(self.ids[0])["decision"], self.row(self.ids[1])["score"]), ("", ""))

    def test_malformed_lines_are_refused(self) -> None:
        path = self.dir / "bad.jsonl"
        path.write_text('not json\n{"id": 5}\n{"fields": {}}\n[1, 2]\n', encoding="utf-8")
        res = run("jobs.py", "batch-update", str(path), csv=self.csv)
        self.assertEqual(res.returncode, 1)
        self.assertEqual({self.row(i)["status"] for i in self.ids}, {"found"})


class SheetRetry(unittest.TestCase):
    """The web app is slow now and then. A timeout must be retried, a refusal must not."""

    class Reply:
        def __init__(self, payload: bytes) -> None:
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

        def read(self, n: int = -1) -> bytes:
            return self.payload

    def backend(self, script: list) -> tuple[J.SheetBackend, list]:
        calls: list = []

        def opener(request, timeout=None):
            calls.append(timeout)
            step = script[min(len(calls), len(script)) - 1]
            if isinstance(step, Exception):
                raise step
            return SheetRetry.Reply(step)

        cfg = Path(self._tmp.name) / "jobs.json"
        cfg.write_text(json.dumps({"url": "https://script.google.com/macros/s/x/exec", "token": "t" * 48}), encoding="utf-8")
        return J.SheetBackend(cfg, opener=opener), calls

    def setUp(self) -> None:
        self._tmp = tmpdir()
        self._pause = J.CALL_PAUSE
        J.CALL_PAUSE = 0

    def tearDown(self) -> None:
        J.CALL_PAUSE = self._pause
        self._tmp.cleanup()

    def test_a_timeout_is_retried_and_the_second_try_wins(self) -> None:
        backend, calls = self.backend([TimeoutError("read timed out"), b'{"ok": true, "jobs": []}'])
        self.assertEqual(backend.call("list"), {"ok": True, "jobs": []})
        self.assertEqual(len(calls), 2)

    def test_a_dropped_connection_is_retried(self) -> None:
        backend, calls = self.backend([ConnectionResetError("reset"), b'{"ok": true}'])
        self.assertEqual(backend.call("list"), {"ok": True})
        self.assertEqual(len(calls), 2)

    def test_it_gives_up_after_the_attempt_limit_with_a_clear_error(self) -> None:
        backend, calls = self.backend([TimeoutError("read timed out")])
        with self.assertRaises(J.JobsError) as ctx:
            backend.call("list")
        self.assertEqual(len(calls), J.CALL_ATTEMPTS)
        self.assertIn(f"after {J.CALL_ATTEMPTS} attempts", str(ctx.exception))

    def test_a_refusal_from_the_web_app_is_not_retried(self) -> None:
        backend, calls = self.backend([b'{"ok": false, "error": "forbidden"}'])
        with self.assertRaises(J.JobsError):
            backend.call("update_many", {"updates": []})
        self.assertEqual(len(calls), 1)

    def test_every_attempt_uses_the_long_timeout(self) -> None:
        backend, calls = self.backend([TimeoutError("x"), b'{"ok": true}'])
        backend.call("list")
        self.assertEqual(set(calls), {J.CALL_TIMEOUT})

    def test_attempts_one_does_not_retry(self) -> None:
        backend, calls = self.backend([TimeoutError("x"), b'{"ok": true}'])
        with self.assertRaises(J.JobsError) as ctx:
            backend.call("list", attempts=1)
        self.assertEqual(len(calls), 1)
        self.assertIn("after 1 attempts", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
