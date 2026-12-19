"""sendapi.py: the client of the web app with the sender token. A fake opener plays the server, no network."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from support import SCRIPTS, tmpdir

import jobs as J
import sendapi as S

REFUSALS = ["disabled", "outside_window", "not_claimable", "blocked", "company_busy", "cap_low", "cap_mid", "per_hour", "not_found"]


class Reply:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def read(self, n: int = -1) -> bytes:
        return self.payload


class Client(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tmpdir()
        self._pause = J.CALL_PAUSE
        J.CALL_PAUSE = 0
        self.sent: list[dict] = []
        self.answer: dict | Exception = {"ok": True}
        self.fail_first = 0
        self.opened = 0

    def tearDown(self) -> None:
        J.CALL_PAUSE = self._pause
        self._tmp.cleanup()

    def client(self) -> S.SenderClient:
        def opener(request, timeout=None):
            self.opened += 1
            if self.opened <= self.fail_first:
                raise TimeoutError("read timed out")
            self.sent.append(json.loads(request.data))
            if isinstance(self.answer, Exception):
                raise self.answer
            return Reply(json.dumps(self.answer).encode("utf-8"))

        cfg = Path(self._tmp.name) / "sender.json"
        cfg.write_text(json.dumps({"url": "https://script.google.com/macros/s/x/exec", "token": "s" * 48}), encoding="utf-8")
        return S.SenderClient(cfg, opener=opener)

    def test_control_enabled_only_for_yes(self) -> None:
        for value, expected in (("yes", True), ("no", False), ("", False), ("maybe", False)):
            self.answer = {"ok": True, "control": {"enabled": value, "window": "09:00 a 20:00", "wave": "w1", "wave_n": "3"}}
            ctl = self.client().control()
            self.assertIs(ctl.enabled, expected, value)
        self.assertEqual((ctl.window, ctl.wave, ctl.wave_n), ("09:00 a 20:00", "w1", "3"))
        self.assertEqual(ctl.raw["enabled"], "maybe")
        self.assertEqual(self.sent[-1]["action"], "control_get")

    def test_control_missing_keys_close_the_gate(self) -> None:
        self.answer = {"ok": True, "control": {}}
        ctl = self.client().control()
        self.assertEqual((ctl.enabled, ctl.window, ctl.wave, ctl.wave_n), (False, "", "", ""))

    def test_claim_sends_the_id_and_returns_the_decision(self) -> None:
        self.answer = {"ok": True, "row": {"id": "abc", "company": "Acme"}, "queue_decision": "answer: 3"}
        claim = self.client().claim("abc")
        self.assertEqual(self.sent[-1]["action"], "claim")
        self.assertEqual(self.sent[-1]["id"], "abc")
        self.assertEqual(claim.queue_decision, "answer: 3")
        self.assertEqual(claim.row["company"], "Acme")

    def test_claim_refusal_codes(self) -> None:
        for code in REFUSALS:
            self.answer = {"ok": False, "error": code}
            with self.assertRaises(S.Refused) as ctx:
                self.client().claim("abc")
            self.assertEqual(ctx.exception.code, code)
        self.answer = {"ok": False, "error": "cap_low"}
        with self.assertRaises(S.SenderError):
            self.client().claim("abc")

    def test_network_failure_is_a_sender_error_not_a_refusal(self) -> None:
        self.answer = TimeoutError("read timed out")
        with self.assertRaises(S.SenderError) as ctx:
            self.client().claim("abc")
        self.assertNotIsInstance(ctx.exception, S.Refused)
        self.assertIn("network error", ctx.exception.code)

    def test_finish_validates_before_any_network_call(self) -> None:
        client = self.client()
        with self.assertRaises(S.SenderError):
            client.finish("abc", "sent")
        with self.assertRaises(S.SenderError):
            client.finish("abc", "failed", reason="nope")
        with self.assertRaises(S.SenderError):
            client.finish("abc", "failed")
        with self.assertRaises(S.SenderError):
            client.finish("abc", "ignore")
        with self.assertRaises(S.SenderError):
            client.finish("abc", "done", channel="x")
        self.assertEqual(self.sent, [])

    def test_finish_sends_the_documented_payload(self) -> None:
        client = self.client()
        client.finish("abc", "failed", reason="captcha")
        self.assertEqual(self.sent[-1], {"token": "s" * 48, "action": "finish", "id": "abc", "result": "failed", "channel": "",
                                         "reason": "captcha", "detail": "", "ats": "", "lang": "", "text": "", "options": ""})
        client.finish("abc", "sent", channel="greenhouse", ats="greenhouse", lang="en", text="(no note)")
        last = self.sent[-1]
        self.assertEqual((last["result"], last["channel"], last["ats"], last["lang"], last["text"]),
                         ("sent", "greenhouse", "greenhouse", "en", "(no note)"))
        client.finish("abc", "ignore", reason="closed")
        self.assertEqual((self.sent[-1]["result"], self.sent[-1]["reason"]), ("ignore", "closed"))

    def test_finish_rejection_from_the_server_is_refused(self) -> None:
        self.answer = {"ok": False, "error": "not_claimable"}
        with self.assertRaises(S.Refused) as ctx:
            self.client().finish("abc", "sent", channel="greenhouse")
        self.assertEqual(ctx.exception.code, "not_claimable")

    def test_queue_add_returns_whether_a_case_was_opened(self) -> None:
        client = self.client()
        self.answer = {"ok": True, "added": True}
        self.assertIs(client.queue_add("abc", "unknown ATS", "no confirmation signal for ashby", "a | b"), True)
        self.assertEqual(self.sent[-1], {"token": "s" * 48, "action": "queue_add", "id": "abc", "reason": "unknown ATS",
                                         "detail": "no confirmation signal for ashby", "options": "a | b"})
        self.answer = {"ok": True, "added": False}
        self.assertIs(client.queue_add("abc", "unknown ATS", ""), False)

    def test_queue_add_rejects_an_unknown_reason_locally(self) -> None:
        client = self.client()
        with self.assertRaises(S.SenderError):
            client.queue_add("abc", "nope", "")
        self.assertEqual(self.sent, [])

    def test_actions_that_change_state_are_never_retried(self) -> None:
        """A lost reply to claim, finish or queue_add may hide a request the server already applied."""
        self.fail_first = 1
        for call in (lambda c: c.claim("abc"), lambda c: c.finish("abc", "sent", channel="greenhouse"),
                     lambda c: c.queue_add("abc", "unknown ATS", "x")):
            self.opened = 0
            with self.assertRaises(S.SenderError) as ctx:
                call(self.client())
            self.assertNotIsInstance(ctx.exception, S.Refused)
            self.assertEqual(self.opened, 1)

    def test_reads_keep_retrying(self) -> None:
        self.fail_first = 1
        self.answer = {"ok": True, "jobs": [{"id": "a"}]}
        self.assertEqual([r["id"] for r in self.client().rows()], ["a"])
        self.assertEqual(self.opened, 2)

    def test_rows_queue_and_answers_are_lists_of_dicts(self) -> None:
        client = self.client()
        self.answer = {"ok": True, "jobs": [{"id": "a", "rank": 3}, {"id": "b"}]}
        rows = client.rows()
        self.assertEqual([r["id"] for r in rows], ["a", "b"])
        self.assertEqual(rows[0]["rank"], "3")
        self.assertEqual(rows[1]["rank"], "")
        self.assertEqual(self.sent[-1]["action"], "list")
        self.answer = {"ok": True, "queue": [{"id": "a", "reason": "captcha", "decision": ""}]}
        self.assertEqual(client.queue()[0]["reason"], "captcha")
        self.assertEqual(self.sent[-1]["action"], "queue_list")
        self.answer = {"ok": True, "answers": [{"pattern": "pronouns", "answer": "he/him"}]}
        self.assertEqual(client.answers()[0]["answer"], "he/him")
        self.assertEqual(self.sent[-1]["action"], "answers_list")

    def test_a_malformed_answer_is_a_sender_error(self) -> None:
        client = self.client()
        self.answer = {"ok": True, "jobs": "nope"}
        with self.assertRaises(S.SenderError):
            client.rows()
        self.answer = {"ok": True, "control": []}
        with self.assertRaises(S.SenderError):
            client.control()
        self.answer = {"ok": True}
        with self.assertRaises(S.SenderError):
            client.claim("abc")


class Contract(unittest.TestCase):
    def test_queue_reasons_match_code_gs(self) -> None:
        src = (SCRIPTS.parent / "apps-script" / "Code.gs").read_text(encoding="utf-8")
        start = src.index("var QUEUE_REASONS =")
        block = src[start: src.index("];", start) + 2]
        self.assertEqual(tuple(re.findall(r"'([^']*)'", block)), S.QUEUE_REASONS)

    def test_codes_are_the_documented_refusals(self) -> None:
        self.assertEqual(S.CODES, set(REFUSALS))


if __name__ == "__main__":
    unittest.main()
