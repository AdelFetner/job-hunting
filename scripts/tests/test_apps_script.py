"""apps-script/Code.gs, executed for real in Node against an in-memory sheet.

Two things must hold because nobody can deploy-test this file from here: it computes ids and cells exactly like
scripts/jobs.py, and the agent token can never change a row.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from support import SCRIPTS

import jobs as J

HARNESS = Path(__file__).resolve().parent / "gs_harness.js"
PC = "p" * 48
AGENT = "a" * 48

URLS = [
    "https://Example.COM/Jobs/1/?utm_source=x#frag",
    "https://example.com",
    "https://example.com/?",
    "https://news.ycombinator.com/item?id=42&p=2",
    "https://news.ycombinator.com/item?id=",
    "https://boards.greenhouse.io/x?utm=1&gh_jid=123",
    "http://a.b/c//",
    "  https://example.com/jobs/1  ",
    "ftp://example.com/a",
    "not a url",
]
CELLS = ["=SUM(A1)", "  a   b  ", "a\nb\tc", "x" * 400, "+1", "@x", "-5", "plain text", "\u00e1\u00e9\u00ed \u00f1", ""]


def node_run(steps: list[dict]) -> list:
    res = subprocess.run(["node", str(HARNESS)], input=json.dumps(steps), capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        raise AssertionError(res.stderr)
    return json.loads(res.stdout)


def post(**body: object) -> dict:
    return {"post": body}


def row(url: str, **extra: str) -> dict[str, str]:
    base = {"url": url, "company": "Acme", "title": "Engineer", "source": "test", "location": "Remote", "posted": "2026-11-20"}
    base.update(extra)
    return base


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class AppsScript(unittest.TestCase):
    def test_ids_and_cells_match_jobs_py(self) -> None:
        steps = [{"call": "normalizeUrl_", "args": [u]} for u in URLS] + [{"call": "cell_", "args": [c]} for c in CELLS]
        got = node_run(steps)
        for url, norm in zip(URLS, got[: len(URLS)]):
            self.assertEqual(norm, J.normalize_url(url), url)
        ids = node_run([{"call": "sha1_", "args": [J.normalize_url(u)]} for u in URLS if J.normalize_url(u)])
        for url, sha in zip([u for u in URLS if J.normalize_url(u)], ids):
            self.assertEqual(sha[:10], J.lead_id(url), url)
        for cell, out in zip(CELLS, got[len(URLS):]):
            self.assertEqual(out, J.clean_cell(cell), repr(cell))

    def test_columns_and_enums_match_jobs_py(self) -> None:
        src = (SCRIPTS.parent / "apps-script" / "Code.gs").read_text(encoding="utf-8")
        for name, expected in (("COLUMNS", J.COLUMNS), ("STATUSES", J.STATUSES), ("TIERS", J.TIERS), ("DECISIONS", J.DECISIONS),
                               ("MODALITIES", J.MODALITIES), ("CONTRACTS", J.CONTRACTS), ("CONFIDENCES", J.CONFIDENCES)):
            line = next(ln for ln in src.splitlines() if ln.startswith(f"var {name} ="))
            start = src.index(line)
            block = src[start: src.index("];", start) + 2]
            listed = [s for s in __import__("re").findall(r"'([^']*)'", block)]
            self.assertEqual(listed, expected, name)

    def test_add_list_dedupe_and_export_for_the_pc_token(self) -> None:
        a, b = row("https://example.com/jobs/1"), row("https://example.com/jobs/1/?utm=x")
        out = node_run([post(token=PC, action="add", rows=[a, b, row("https://example.com/jobs/2")]),
                        post(token=PC, action="list"), post(token=PC, action="export")])
        self.assertEqual((out[0]["added"], out[0]["duplicates"]), (2, 1))
        self.assertEqual({j["id"] for j in out[1]["jobs"]}, {J.lead_id("https://example.com/jobs/1"), J.lead_id("https://example.com/jobs/2")})
        self.assertTrue(out[2]["csv"].startswith(",".join(J.COLUMNS) + "\n"))

    def test_a_forged_id_is_rejected(self) -> None:
        out = node_run([post(token=PC, action="add", rows=[row("https://example.com/jobs/1", id="0123456789")])])
        self.assertEqual((out[0]["added"], out[0]["invalid"]), (0, 1))

    def test_the_agent_can_add_only_found_rows_with_discovery_columns(self) -> None:
        sneaky = row("https://example.com/jobs/7", status="applied", score="5.0", decision="Apply", applied_on="2026-11-26",
                     report="drafts/x/report.md", recorded_by="pc", notes="seen on HN")
        out = node_run([post(token=AGENT, action="add", rows=[sneaky]), {"call": "__rows"}])
        self.assertEqual(out[0]["added"], 1)
        cols = J.COLUMNS
        stored = dict(zip(cols, out[1][0]))
        self.assertEqual((stored["status"], stored["recorded_by"], stored["score"], stored["decision"], stored["applied_on"], stored["report"]),
                         ("found", "agent", "", "", "", ""))
        self.assertEqual(stored["notes"], "seen on HN")

    def test_the_agent_can_never_update_or_export(self) -> None:
        ident = J.lead_id("https://example.com/jobs/1")
        out = node_run([post(token=PC, action="add", rows=[row("https://example.com/jobs/1")]),
                        post(token=AGENT, action="update", id=ident, fields={"status": "applied"}),
                        post(token=AGENT, action="export"),
                        post(token=PC, action="list")])
        self.assertEqual((out[1]["ok"], out[1]["error"]), (False, "forbidden"))
        self.assertEqual((out[2]["ok"], out[2]["error"]), (False, "forbidden"))
        self.assertEqual(out[3]["jobs"][0]["status"], "found")

    def test_bad_tokens_and_bodies_are_refused(self) -> None:
        out = node_run([post(token="nope", action="list"), post(token="p" * 47, action="list"), post(action="list"),
                        {"post": "not json"}, post(token=PC, action="drop_table")])
        self.assertEqual([o["error"] for o in out], ["auth", "auth", "auth", "bad_request", "bad_request"])

    def test_pc_update_validates_values_and_protects_identity_columns(self) -> None:
        ident = J.lead_id("https://example.com/jobs/1")
        out = node_run([post(token=PC, action="add", rows=[row("https://example.com/jobs/1")]),
                        post(token=PC, action="update", id=ident, fields={"decision": "Apply", "score": "4.2"}),
                        post(token=PC, action="update", id=ident, fields={"decision": "Hire now"}),
                        post(token=PC, action="update", id=ident, fields={"url": "https://evil.example"}),
                        post(token=PC, action="update", id=ident, fields={"id": "0000000000"}),
                        post(token=PC, action="update", id=ident, fields={"applied_on": "2026-02-31"}),
                        post(token=PC, action="update", id="ffffffffff", fields={"notes": "x"}),
                        post(token=PC, action="list")])
        self.assertTrue(out[1]["ok"])
        self.assertEqual([o["error"] for o in out[2:7]], ["invalid:decision", "invalid:url", "invalid:id", "invalid:applied_on", "not_found"])
        self.assertEqual((out[7]["jobs"][0]["decision"], out[7]["jobs"][0]["score"]), ("Apply", "4.2"))

    def test_update_many_is_pc_only_validates_each_item_and_never_loses_the_rest(self) -> None:
        a, b, c = (J.lead_id(f"https://example.com/jobs/{n}") for n in (1, 2, 3))
        out = node_run([post(token=PC, action="add", rows=[row(f"https://example.com/jobs/{n}") for n in (1, 2, 3)]),
                        post(token=PC, action="update_many", updates=[
                            {"id": a, "fields": {"status": "triaged", "notes": "n1"}},
                            {"id": b, "fields": {"decision": "Hire now"}},
                            {"id": b, "fields": {"url": "https://evil.example"}},
                            {"id": "ffffffffff", "fields": {"notes": "x"}},
                            {"id": c, "fields": {"score": "4.5", "decision": "Apply"}}]),
                        post(token=AGENT, action="update_many", updates=[{"id": a, "fields": {"status": "applied"}}]),
                        post(token=PC, action="update_many", updates=[]),
                        post(token=PC, action="list")])
        self.assertEqual((out[1]["updated"], out[1]["invalid"], out[1]["not_found"]), (2, 2, 1))
        self.assertEqual((out[2]["ok"], out[2]["error"]), (False, "forbidden"))
        self.assertEqual((out[3]["ok"], out[3]["error"]), (False, "bad_request"))
        by_id = {j["id"]: j for j in out[4]["jobs"]}
        self.assertEqual((by_id[a]["status"], by_id[a]["notes"]), ("triaged", "n1"))
        self.assertEqual((by_id[b]["decision"], by_id[b]["url"]), ("", "https://example.com/jobs/2"))
        self.assertEqual((by_id[c]["score"], by_id[c]["decision"]), ("4.5", "Apply"))

    def test_formulas_are_neutralised_on_write(self) -> None:
        out = node_run([post(token=PC, action="add", rows=[row("https://example.com/jobs/1", title="=HYPERLINK(\"http://x\")")]),
                        post(token=PC, action="list")])
        self.assertTrue(out[1]["jobs"][0]["title"].startswith("'="))


SENDER = "s" * 48
NOON = "2026-11-27T15:00:00Z"


def uid(n: int) -> str:
    return J.lead_id(f"https://example.com/jobs/{n}")


def tri(n: int, tier: str = "mid", **extra: str) -> dict[str, str]:
    """A triaged row of its own company, so the company rule never fires unless a test wants it."""
    fields = {"company": f"Co{n}", "status": "triaged", "tier": tier, "notes": "triage PASS 4.5: fits", **extra}
    return row(f"https://example.com/jobs/{n}", **fields)


def queue_row(n: int, decision: str = "", reason: str = "captcha") -> list[str]:
    return ["2026-11-27T14:00:00.000Z", uid(n), f"Co{n}", "Engineer", f"https://example.com/jobs/{n}", reason, "", "", decision]


class Run:
    """Steps against a fresh sheet with the sender tabs, `control` open (yes, caps 25/15, 6 an hour, 09:00 a 20:00)."""

    def __init__(self, *rows: dict[str, str], **control: str) -> None:
        values = {"enabled": "yes", "cap_low": "25", "cap_mid": "15", "per_hour": "6", "window": "09:00 a 20:00", "wave": "", "wave_n": ""}
        values.update(control)
        self.steps: list[dict] = [{"call": "setupSender"}, {"sheet": "control", "rows": [[k, v] for k, v in values.items()]}]
        if rows:
            self.steps.append(post(token=PC, action="add", rows=list(rows)))
        self.out: list = []

    def do(self, step: dict) -> int:
        self.steps.append(step)
        return len(self.steps) - 1

    def claim(self, n: int) -> int:
        return self.do(post(token=SENDER, action="claim", id=uid(n)))

    def finish(self, n: int, result: str, **extra: str) -> int:
        return self.do(post(token=SENDER, action="finish", id=uid(n), result=result, **extra))

    def go(self) -> list:
        self.out = node_run(self.steps)
        return self.out

    def error(self, i: int) -> str:
        return "" if self.out[i]["ok"] else self.out[i]["error"]

    def jobs(self, i: int) -> dict[str, dict]:
        return {j["id"]: j for j in self.out[i]["jobs"]}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SenderServer(unittest.TestCase):
    def test_sender_cannot_edit_and_nobody_else_can_claim(self) -> None:
        r = Run(tri(1))
        forbidden = [
            r.do(post(token=SENDER, action="update", id=uid(1), fields={"tier": "top"})),
            r.do(post(token=SENDER, action="update_many", updates=[{"id": uid(1), "fields": {"tier": "top"}}])),
            r.do(post(token=SENDER, action="export")),
            r.do(post(token=AGENT, action="queue_list")),
            r.do(post(token=AGENT, action="answers_list")),
            r.do(post(token=AGENT, action="control_get")),
            r.do(post(token=AGENT, action="claim", id=uid(1))),
            r.do(post(token=AGENT, action="finish", id=uid(1), result="ignore", reason="x")),
            r.do(post(token=PC, action="claim", id=uid(1))),
            r.do(post(token=PC, action="queue_add", id=uid(1), reason="captcha")),
        ]
        readable = [r.do(post(token=PC, action="queue_list")), r.do(post(token=SENDER, action="answers_list")), r.do(post(token=SENDER, action="control_get"))]
        listing = r.do(post(token=PC, action="list"))
        r.go()
        for i in forbidden:
            self.assertEqual(r.error(i), "forbidden", r.steps[i])
        for i in readable:
            self.assertTrue(r.out[i]["ok"], r.steps[i])
        self.assertEqual(r.out[readable[2]]["control"]["cap_mid"], "15")
        self.assertEqual(r.jobs(listing)[uid(1)]["tier"], "mid")

    def test_control_tab_garbage_closes_the_gate_and_limits_are_clamped(self) -> None:
        def read(**control: str) -> dict:
            r = Run(**control)
            i = r.do({"call": "controlOf_"})
            return r.go()[i]

        self.assertEqual(read(), {"enabled": True, "cap_low": 25, "cap_mid": 15, "per_hour": 6, "window": {"from": 540, "to": 1200}})
        bad = read(enabled="", cap_low="abc", cap_mid="5000", per_hour="-1", window="nonsense")
        self.assertEqual(bad, {"enabled": False, "cap_low": 0, "cap_mid": 20, "per_hour": 0, "window": None})
        self.assertEqual(read(enabled=" YES ", cap_low="5000")["cap_low"], 100)
        self.assertEqual(read(enabled="si")["enabled"], False)
        for window in ("22:00 a 06:00", "09:00 a 09:00", "09:60 a 20:00", "25:00 a 26:00"):
            self.assertIsNone(read(window=window)["window"], window)

    def test_sender_list_is_only_triaged_or_sending_mid_and_low_without_an_open_queue_case(self) -> None:
        r = Run(tri(1), tri(2, "low"), tri(3, "high"), tri(4, "top"), tri(5, status="found"), tri(6, status="applied", applied_on="2026-11-01"),
                tri(7, status="sending"), tri(8), tri(9), tri(10), tri(11, "ignore"))
        r.do({"sheet": "queue", "rows": [queue_row(8), queue_row(9, "answer: yes"), queue_row(10, "manual")]})
        i = r.do(post(token=SENDER, action="list"))
        r.go()
        self.assertEqual(sorted(j["id"] for j in r.out[i]["jobs"]), sorted(uid(n) for n in (1, 2, 7, 9)))

    def test_only_triage_pass_rows_are_listed_and_claimable(self) -> None:
        """Sender rule: the unattended sender takes triage PASS rows only, never MARGINAL ones."""
        r = Run(tri(1), tri(2, notes="triage MARGINAL 3.2: unclear"), tri(3, notes=""), tri(4, "low", notes="triage PASSED? no"))
        listing = r.do(post(token=SENDER, action="list"))
        ok = r.claim(1)
        marginal = r.claim(2)
        blank = r.claim(3)
        r.go()
        self.assertEqual(sorted(j["id"] for j in r.out[listing]["jobs"]), sorted([uid(1), uid(4)]))
        self.assertTrue(r.out[ok]["ok"])
        self.assertEqual([r.out[marginal]["error"], r.out[blank]["error"]], ["not_claimable", "not_claimable"])

    def test_claim_moves_the_row_to_sending_and_logs_it(self) -> None:
        r = Run(tri(1))
        c = r.claim(1)
        listing = r.do(post(token=PC, action="list"))
        ledger = r.do({"call": "__sheet", "args": ["sent"]})
        r.go()
        self.assertEqual((r.out[c]["ok"], r.out[c]["row"]["status"], r.out[c]["queue_decision"]), (True, "sending", ""))
        self.assertEqual(r.jobs(listing)[uid(1)]["status"], "sending")
        self.assertEqual([(x[1], x[2], x[9]) for x in r.out[ledger]], [(uid(1), "mid", "claimed")])
        self.assertEqual(r.out[ledger][0][0], "2026-11-27T15:00:00.000Z")

    def test_claim_refusals(self) -> None:
        def one(*rows: dict[str, str], n: int = 1, clock: str = NOON, tz: int = 0, **control: str) -> str:
            r = Run(*rows, **control)
            r.do({"clock": clock})
            r.do({"tz": tz})
            i = r.claim(n)
            return r.go() and r.error(i)

        self.assertEqual(one(tri(1)), "")
        self.assertEqual(one(tri(1), enabled="no"), "disabled")
        self.assertEqual(one(tri(1), n=99), "not_found")
        self.assertEqual(one(tri(1, "high")), "not_claimable")
        self.assertEqual(one(tri(1, "ignore")), "not_claimable")
        self.assertEqual(one(tri(1, status="found")), "not_claimable")
        self.assertEqual(one(tri(1), window="garbage"), "outside_window")
        # 09:00 to 20:00 Argentina (UTC-3) is 12:00Z to 23:00Z; the end is exclusive.
        self.assertEqual(one(tri(1), clock="2026-11-27T11:59:00Z", tz=-3), "outside_window")
        self.assertEqual(one(tri(1), clock="2026-11-27T12:00:00Z", tz=-3), "")
        self.assertEqual(one(tri(1), clock="2026-11-27T22:59:00Z", tz=-3), "")
        self.assertEqual(one(tri(1), clock="2026-11-27T23:00:00Z", tz=-3), "outside_window")
        r = Run(tri(1))
        r.do({"call": "setupSender"})
        bad = r.do(post(token=SENDER, action="claim", id="nope"))
        again = [r.claim(1), r.claim(1)]
        r.go()
        self.assertEqual(r.error(bad), "invalid:id")
        self.assertEqual((r.error(again[0]), r.error(again[1])), ("", "not_claimable"))

    def test_caps_count_claimed_and_sent_but_not_failed_or_ignored(self) -> None:
        def third(release: str | None, **control: str) -> list[str]:
            r = Run(tri(1, "low"), tri(2, "low"), tri(3, "low"), **control)
            first = [r.claim(1), r.claim(2)]
            if release == "failed":
                r.finish(1, "failed", reason="captcha")
            elif release == "ignore":
                r.finish(1, "ignore", reason="restriction")
            elif release == "sent":
                r.finish(1, "sent", channel="greenhouse")
            last = r.claim(3)
            r.go()
            return [r.error(i) for i in first + [last]]

        self.assertEqual(third(None, cap_low="2"), ["", "", "cap_low"])
        self.assertEqual(third("sent", cap_low="2"), ["", "", "cap_low"])
        self.assertEqual(third("failed", cap_low="2"), ["", "", ""])
        self.assertEqual(third("ignore", cap_low="2"), ["", "", ""])
        self.assertEqual(third(None, cap_low="0"), ["cap_low"] * 3)
        self.assertEqual(third(None, per_hour="2"), ["", "", "per_hour"])
        r = Run(tri(1), tri(2), cap_mid="1")
        both = [r.claim(1), r.claim(2)]
        r.go()
        self.assertEqual([r.error(i) for i in both], ["", "cap_mid"])

    def test_caps_reopen_with_the_hour_and_the_day(self) -> None:
        r = Run(tri(1, "low"), tri(2, "low"), tri(3, "low"), tri(4, "low"), cap_low="2", per_hour="1")
        first = r.claim(1)
        same_hour = r.claim(2)
        r.do({"clock": "2026-11-27T15:59:00Z"})
        still = r.claim(2)
        r.do({"clock": "2026-11-27T16:01:00Z"})
        next_hour = r.claim(2)
        r.do({"clock": "2026-11-27T17:30:00Z"})
        day_full = r.claim(3)
        r.do({"clock": "2026-11-28T15:00:00Z"})
        next_day = r.claim(3)
        r.go()
        self.assertEqual([r.error(i) for i in (first, same_hour, still, next_hour, day_full, next_day)],
                         ["", "per_hour", "per_hour", "", "cap_low", ""])

    def test_a_released_retry_counts_once(self) -> None:
        r = Run(tri(1, "low"), tri(2, "low"), tri(3, "low"), cap_low="2")
        first = r.claim(1)
        r.finish(1, "failed", reason="send failed", detail="timeout")
        r.do({"sheet": "queue", "rows": [queue_row(1, "send as is", "send failed")]})
        again = r.claim(1)
        other = r.claim(2)
        full = r.claim(3)
        r.go()
        self.assertEqual([r.error(i) for i in (first, again, other, full)], ["", "", "", "cap_low"])

    def test_company_rule_covers_recent_applications_and_sendings_across_spellings(self) -> None:
        def one(other: dict[str, str], **control: str) -> str:
            r = Run(tri(1, company="ACME"), other, **control)
            i = r.claim(1)
            return r.go() and r.error(i)

        def prior(**extra: str) -> dict[str, str]:
            return row("https://example.com/jobs/50", **{"company": "Acme (Remote)", "tier": "mid", "status": "applied", "applied_on": "2026-11-21", **extra})

        self.assertEqual(one(prior()), "company_busy")                       # 6 days ago
        self.assertEqual(one(prior(applied_on="2026-11-19")), "")            # 8 days ago
        self.assertEqual(one(prior(company="Acme | Platform")), "company_busy")
        self.assertEqual(one(prior(company="Acme Inc")), "")
        self.assertEqual(one(prior(status="sending", applied_on="")), "company_busy")
        self.assertEqual(one(prior(status="rejected")), "company_busy")
        self.assertEqual(one(prior(status="triaged", applied_on="")), "")

    def test_send_as_is_skips_the_company_rule_but_never_the_caps(self) -> None:
        def one(**control: str) -> tuple[str, str]:
            recent = row("https://example.com/jobs/50", company="Co1", status="applied", applied_on="2026-11-26", tier="mid")
            r = Run(tri(1), recent, **control)
            plain = r.claim(1)
            r.do({"sheet": "queue", "rows": [queue_row(1, "send as is", "same company, other posting")]})
            released = r.claim(1)
            r.go()
            return r.error(plain), r.error(released)

        self.assertEqual(one(), ("company_busy", ""))
        self.assertEqual(one(cap_mid="0"), ("company_busy", "cap_mid"))

    def test_queue_cases_block_until_the_latest_row_is_released(self) -> None:
        def one(*decisions: str) -> tuple[str, str]:
            r = Run(tri(1))
            r.do({"sheet": "queue", "rows": [queue_row(1, d) for d in decisions]})
            i = r.claim(1)
            r.go()
            return r.error(i), r.out[i].get("queue_decision", "")

        self.assertEqual(one(), ("", ""))
        self.assertEqual(one(""), ("blocked", ""))
        self.assertEqual(one("manual"), ("blocked", ""))
        self.assertEqual(one("ignore"), ("blocked", ""))
        self.assertEqual(one("answer: 3 years"), ("", "answer: 3 years"))
        self.assertEqual(one("send as is"), ("", "send as is"))
        self.assertEqual(one("send as is", ""), ("blocked", ""))
        self.assertEqual(one("", "send as is"), ("", "send as is"))

    def test_finish_sent_stamps_the_application_like_jobs_py(self) -> None:
        text = "=Hola\nsegunda linea " + "x" * 2100
        r = Run(tri(1, rank="40"))
        r.claim(1)
        f = r.finish(1, "sent", channel="greenhouse", ats="greenhouse", lang="es", text=text, detail="ok")
        listing = r.do(post(token=PC, action="list"))
        ledger = r.do({"call": "__sheet", "args": ["sent"]})
        r.go()
        self.assertTrue(r.out[f]["ok"])
        got = r.jobs(listing)[uid(1)]
        self.assertEqual((got["status"], got["applied_on"], got["channel"], got["followup_due"], got["followups_sent"]),
                         ("applied", "2026-11-27", "greenhouse", "2026-12-04", "0"))
        done = r.out[ledger][-1]
        self.assertEqual((done[2], done[6], done[7], done[9], done[10]), ("mid", "greenhouse", "es", "sent", "ok"))
        self.assertTrue(done[8].startswith("'=Hola\nsegunda linea"))
        self.assertEqual(len(done[8]), 2000)

    def test_finish_validates_state_and_input(self) -> None:
        r = Run(tri(1), tri(2))
        unclaimed = r.finish(1, "ignore", reason="x")
        r.claim(1)
        bad_result = r.finish(1, "done")
        no_channel = r.finish(1, "sent", channel="  ")
        bad_reason = r.finish(1, "failed", reason="bogus")
        no_reason = r.finish(1, "failed")
        no_ignore_reason = r.finish(1, "ignore", reason=" ")
        missing = r.do(post(token=SENDER, action="finish", id=uid(99), result="ignore", reason="x"))
        listing = r.do(post(token=PC, action="list"))
        r.go()
        self.assertEqual(r.error(unclaimed), "not_sending")
        self.assertEqual(r.error(bad_result), "invalid:result")
        self.assertEqual(r.error(no_channel), "invalid:channel")
        self.assertEqual((r.error(bad_reason), r.error(no_reason), r.error(no_ignore_reason)), ("invalid:reason",) * 3)
        self.assertEqual(r.error(missing), "not_found")
        self.assertEqual(r.jobs(listing)[uid(1)]["status"], "sending")

    def test_finish_failed_goes_back_to_triaged_with_an_open_queue_case(self) -> None:
        r = Run(tri(1))
        r.claim(1)
        f = r.finish(1, "failed", reason="captcha", detail="Greenhouse asks for a captcha", options="a|b")
        retry = r.claim(1)
        listed = r.do(post(token=SENDER, action="list"))
        listing = r.do(post(token=PC, action="list"))
        queue = r.do(post(token=PC, action="queue_list"))
        r.go()
        self.assertTrue(r.out[f]["ok"])
        self.assertEqual(r.error(retry), "blocked")
        self.assertEqual(r.out[listed]["jobs"], [])
        self.assertEqual(r.jobs(listing)[uid(1)]["status"], "triaged")
        q = r.out[queue]["queue"]
        self.assertEqual([(x["id"], x["reason"], x["detail"], x["options"], x["decision"]) for x in q],
                         [(uid(1), "captcha", "Greenhouse asks for a captcha", "a|b", "")])

    def test_finish_ignore_is_a_fixed_transition_that_keeps_the_tier_in_the_ledger(self) -> None:
        r = Run(tri(1, rank="50", notes="triage PASS 4.5: keep me"))
        r.claim(1)
        r.finish(1, "ignore", reason="restriction", detail="no visa")
        listing = r.do(post(token=PC, action="list"))
        ledger = r.do({"call": "__sheet", "args": ["sent"]})
        r.go()
        got = r.jobs(listing)[uid(1)]
        self.assertEqual((got["status"], got["tier"], got["rank"], got["notes"]), ("skipped", "ignore", "", "triage PASS 4.5: keep me"))
        self.assertEqual([(x[2], x[9], x[10]) for x in r.out[ledger]], [("mid", "claimed", ""), ("mid", "ignore", "restriction: no visa")])

    def test_queue_add_rules(self) -> None:
        r = Run(tri(1), tri(2))
        unknown_on_triaged = r.do(post(token=SENDER, action="queue_add", id=uid(1), reason="outcome unknown"))
        r.claim(1)
        bogus = r.do(post(token=SENDER, action="queue_add", id=uid(1), reason="bogus"))
        captcha_on_sending = r.do(post(token=SENDER, action="queue_add", id=uid(1), reason="captcha"))
        unknown = r.do(post(token=SENDER, action="queue_add", id=uid(1), reason="outcome unknown", detail="timeout after submit"))
        unknown_again = r.do(post(token=SENDER, action="queue_add", id=uid(1), reason="outcome unknown"))
        platform = r.do(post(token=SENDER, action="queue_add", id=uid(2), reason="platform account"))
        platform_again = r.do(post(token=SENDER, action="queue_add", id=uid(2), reason="language"))
        missing = r.do(post(token=SENDER, action="queue_add", id=uid(99), reason="captcha"))
        listing = r.do(post(token=PC, action="list"))
        queue = r.do(post(token=PC, action="queue_list"))
        r.go()
        self.assertEqual(r.error(unknown_on_triaged), "not_sending")
        self.assertEqual(r.error(bogus), "invalid:reason")
        self.assertEqual(r.error(captcha_on_sending), "not_triaged")
        self.assertEqual((r.out[unknown]["added"], r.out[unknown_again]["added"]), (True, False))
        self.assertEqual((r.out[platform]["added"], r.out[platform_again]["added"]), (True, False))
        self.assertEqual(r.error(missing), "not_found")
        self.assertEqual(r.jobs(listing)[uid(1)]["status"], "sending")
        self.assertEqual([(x["id"], x["reason"]) for x in r.out[queue]["queue"]], [(uid(1), "outcome unknown"), (uid(2), "platform account")])

    def test_sender_can_only_add_discovery_rows(self) -> None:
        r = Run()
        added = r.do(post(token=SENDER, action="add", rows=[row("https://example.com/jobs/7", status="applied", tier="top", score="4.5", notes="n")]))
        listing = r.do(post(token=PC, action="list"))
        r.go()
        self.assertEqual(r.out[added]["added"], 1)
        got = r.jobs(listing)[uid(7)]
        self.assertEqual((got["status"], got["tier"], got["score"], got["notes"], got["recorded_by"]), ("found", "", "", "n", "agent"))


if __name__ == "__main__":
    unittest.main()
