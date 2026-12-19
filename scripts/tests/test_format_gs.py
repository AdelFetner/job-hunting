"""apps-script/Format.gs (the look of the sheet), executed for real in Node against an in-memory spreadsheet.

Nobody can deploy-test this file from here, and it runs against the live sheet that the server and the sender read by
position. Three things must hold: restyle() changes only looks (no data value, no position, no formula where code reads),
it is safe to run twice, and the only lists it adds are on cells the user edits by hand and that open no approval gate.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from functools import lru_cache
from pathlib import Path

from support import SCRIPTS

import jobs as J
import sendapi as S

HARNESS = Path(__file__).resolve().parent / "format_harness.js"
CODE = (SCRIPTS.parent / "apps-script" / "Code.gs").read_text(encoding="utf-8")

QUEUE = ["ts", "id", "company", "title", "url", "reason", "detail", "options", "decision"]
SENT = ["ts", "id", "tier", "company", "title", "url", "ats", "lang", "text", "result", "detail"]
ANSWERS = ["pattern", "answer", "added_on"]
DATA_TABS = ("jobs", "queue", "answers", "sent")
WRITE_OPS = {"setValue", "setValues", "setFormula", "setRichTextValue", "setRichTextValues"}
# Columns that must never get a dropdown, checkbox or any validation: the approval gate (jobs.py) and what the sender or
# the pipeline writes.
FORBIDDEN = sorted(set(J.GATED_FIELDS) | {"status", "tier", "rank", "score", "recorded_by", "id", "url"})


def letter(n: int) -> str:
    s = ""
    while n > 0:
        n, m = divmod(n - 1, 26)
        s = chr(65 + m) + s
    return s


def number(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


def parse(text: str) -> tuple[str, int, int, int, int]:
    """'jobs!P2:P1400' -> (sheet, first row, first col, last row, last col)."""
    sheet, rng = text.split("!")
    m = re.fullmatch(r"([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?", rng)
    assert m, text
    c1, r1 = number(m[1]), int(m[2])
    c2, r2 = (number(m[3]), int(m[4])) if m[3] else (c1, r1)
    return sheet, r1, c1, r2, c2


def jobs_rows(n: int = 40) -> list[list]:
    rows = []
    for i in range(n):
        rec = {c: "" for c in J.COLUMNS}
        rec.update(
            id=f"{i:010x}", url=f"https://example.com/jobs/{i}", company=f"Company {i % 7}", title=f"Engineer {i}",
            tier=J.TIERS[i % len(J.TIERS)], rank=(100 - i) if i % 5 else "", status=J.STATUSES[i % len(J.STATUSES)],
            score=["", "4.6", "4.1", "3.2", "2.4"][i % 5], decision=["", *J.DECISIONS][i % 5], modality=J.MODALITIES[i % 4],
            contract=J.CONTRACTS[i % 3], posted="2026-11-20", found_on="2026-11-27", location="Remote",
            evidence="x" * 250, notes="triage PASS 3.9", recorded_by="pc",
        )
        rows.append([rec[c] for c in J.COLUMNS])
    return rows


def default_tabs() -> dict:
    return {
        "jobs": jobs_rows(),
        "control": [["enabled", "no"], ["cap_low", "25"], ["cap_mid", "15"], ["per_hour", "6"], ["window", "09:00 a 20:00"],
                    ["wave", ""], ["wave_n", ""]],
        "queue": [["2026-11-27T15:00:00.000Z", "aaaaaaaaaa", "Acme", "Eng", "https://x.example/1", "captcha", "hCaptcha on submit", "", ""],
                  ["2026-11-27T16:00:00.000Z", "bbbbbbbbbb", "Beta", "Eng", "https://x.example/2", "eligibility unclear", "Remote (US)", "send as is | ignore | manual", "send as is"],
                  ["2026-11-27T17:00:00.000Z", "cccccccccc", "Gamma", "Eng", "https://x.example/3", "unknown required field", "Why us?", "", "answer: because"]],
        "answers": [["why us", "Because I like the product.", "2026-11-27"]],
        "sent": [["2026-11-27T15:00:00.000Z", "aaaaaaaaaa", "mid", "Acme", "Eng", "https://x.example/1", "ashby", "en", "Hello " * 20, "claimed", ""],
                 ["2026-11-27T15:01:00.000Z", "aaaaaaaaaa", "mid", "Acme", "Eng", "https://x.example/1", "ashby", "en", "Hello", "sent", ""]],
    }


def node_run(tabs: dict, runs: int = 2, tz: int = -3) -> dict:
    res = subprocess.run(["node", str(HARNESS)], input=json.dumps({"tabs": tabs, "runs": runs, "tz": tz}), capture_output=True,
                         text=True, encoding="utf-8")
    if res.returncode != 0:
        raise AssertionError(res.stderr)
    return json.loads(res.stdout)


@lru_cache(maxsize=1)
def default_run() -> dict:
    return node_run(default_tabs())


def data_values(state: dict, name: str, first_row: int = 2) -> dict:
    out = {}
    for ref, v in state[name]["values"].items():
        m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
        if int(m[2]) >= first_row:
            out[ref] = v
    return out


def header_names(sheet: str, state: dict | None = None) -> list[str]:
    return {"jobs": J.COLUMNS, "queue": QUEUE, "sent": SENT, "answers": ANSWERS, "control": ["key", "value"]}[sheet]


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class FormatGs(unittest.TestCase):
    def test_runs_and_is_idempotent(self) -> None:
        out = default_run()
        self.assertIsNone(out["error"])
        first, second = out["runs"]
        for name in first:
            self.assertEqual(first[name], second[name], f"restyle() twice changed {name}")

    def test_the_only_lists_are_the_three_hand_edited_cells(self) -> None:
        state = default_run()["runs"][0]
        found = set()
        for sheet, st in state.items():
            if sheet == "__order":
                continue
            for v in st["validations"]:
                self.assertEqual(v["criteria"], "VALUE_IN_LIST", f"{sheet}: {v}")
                s, r1, c1, r2, c2 = parse(f"{sheet}!{v['range']}")
                self.assertEqual(c1, c2, f"a validation across columns on {sheet}")
                if sheet == "control":
                    key = default_tabs()["control"][r1 - 2][0]
                    self.assertEqual(r1, r2, "the control switch is one cell")
                    self.assertEqual(c1, 2)
                    found.add(("control", key))
                else:
                    found.add((sheet, header_names(sheet)[c1 - 1]))
        self.assertEqual(found, {("jobs", "decision"), ("queue", "decision"), ("control", "enabled")})

    def test_each_list_has_the_right_values_and_strictness(self) -> None:
        state = default_run()["runs"][0]
        by = {}
        for sheet in ("jobs", "queue", "control"):
            for v in state[sheet]["validations"]:
                by[sheet] = v
        self.assertEqual(by["jobs"]["values"], J.DECISIONS)
        self.assertFalse(by["jobs"]["allowInvalid"])
        # `answer: <text>` is a legitimate value, so the queue list only warns.
        self.assertEqual(by["queue"]["values"], ["send as is", "ignore", "manual"])
        self.assertTrue(by["queue"]["allowInvalid"])
        self.assertEqual(by["control"]["values"], ["yes", "no"])
        self.assertFalse(by["control"]["allowInvalid"])
        for v in by.values():
            self.assertTrue(v["help"], "every list carries help text")

    def test_gate_and_sender_columns_never_get_a_validation(self) -> None:
        state = default_run()["runs"][0]
        covered = set()
        for v in state["jobs"]["validations"]:
            _, r1, c1, r2, c2 = parse("jobs!" + v["range"])
            covered |= set(range(c1, c2 + 1))
        for name in FORBIDDEN:
            self.assertNotIn(J.COLUMNS.index(name) + 1, covered, f"jobs.{name} must have no validation")
        self.assertEqual({v["criteria"] for s in state.values() if isinstance(s, dict) for v in s["validations"]}, {"VALUE_IN_LIST"})
        self.assertEqual(state["sent"]["validations"], [])
        self.assertEqual(state["answers"]["validations"], [])
        self.assertEqual([parse("queue!" + v["range"])[2] for v in state["queue"]["validations"]], [QUEUE.index("decision") + 1])

    def test_no_data_value_is_written(self) -> None:
        out = default_run()
        for w in out["writes"]:
            sheet, op, r, c = w["sheet"], w["op"], w["r"], w["c"]
            if sheet in DATA_TABS:
                if op in WRITE_OPS:
                    self.assertEqual(r, 1, f"{sheet}: {op} at row {r} would write below the header")
                self.assertNotIn(op, ("clear", "clearContent"), f"{sheet}: {op}")
            if sheet == "control":
                self.assertNotIn(op, ("clear", "clearContent"))
                if op in WRITE_OPS and r >= 2:
                    self.assertGreaterEqual(c, 3, "control A:B hold the keys and values the code reads")

    def test_values_survive(self) -> None:
        out = default_run()
        before, after = out["before"], out["runs"][1]
        for name in ("queue", "answers", "sent"):
            self.assertEqual(data_values(before, name), data_values(after, name), name)
        ctl_before = {k: v for k, v in data_values(before, "control").items() if k[0] in "AB"}
        ctl_after = {k: v for k, v in data_values(after, "control").items() if k[0] in "AB"}
        self.assertEqual(ctl_before, ctl_after)
        rows = lambda st: sorted(
            tuple(st["jobs"]["values"].get(letter(c) + str(r), "") for c in range(1, len(J.COLUMNS) + 1))
            for r in range(2, st["jobs"]["lastRow"] + 1))
        self.assertEqual(rows(before), rows(after))

    def test_the_last_row_with_content_never_moves(self) -> None:
        # Code.gs appends at getLastRow()+1 and reads control, queue and sent up to getLastRow().
        out = default_run()
        for name in ("jobs", "control", "queue", "answers", "sent"):
            self.assertEqual(out["before"][name]["lastRow"], out["runs"][1][name]["lastRow"], name)
        self.assertEqual(out["runs"][1]["control"]["lastRow"], 8)

    def test_no_formula_where_the_server_reads(self) -> None:
        state = default_run()["runs"][1]
        for name in DATA_TABS:
            self.assertEqual(state[name]["formulas"], {}, name)
        for ref in state["control"]["formulas"]:
            m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
            self.assertGreaterEqual(number(m[1]), 3, ref)
            self.assertLessEqual(int(m[2]), 8, ref)

    def test_dates_stay_plain_text(self) -> None:
        # A date number format turns a text cell into a real date (tested live): never on a data tab.
        state = default_run()["runs"][1]
        for name in ("posted", "found_on", "applied_on", "followup_due"):
            col = letter(J.COLUMNS.index(name) + 1)
            self.assertEqual(state["jobs"]["numberFormats"][col], ["B:@", "H:@"], name)
        for sheet in DATA_TABS:
            for col, formats in state[sheet]["numberFormats"].items():
                for f in formats:
                    self.assertNotRegex(f.split(":", 1)[1], r"(?i)y|d{2}|m{3}", f"{sheet}!{col} {f}")

    def test_control_keys_are_shown_with_a_label_but_stay_the_stored_text(self) -> None:
        out = default_run()
        state = out["runs"][1]["control"]
        for i, (key, value) in enumerate(default_tabs()["control"]):
            self.assertEqual(state["values"].get(f"A{i + 2}", ""), key)
            self.assertEqual(state["values"].get(f"B{i + 2}", ""), value)
            self.assertIn("(\"@\")", " ".join(state["numberFormats"].get("A", [])))
        # Units are text number formats: they change how the cell looks, never its stored text (reporte, Phase A row 7).
        self.assertLessEqual(set(state["numberFormats"]["B"]), {"B:@", "H:@", 'B:@" per day"', 'B:@" per hour"'})
        self.assertIn("Unreadable", state["formulas"]["C3"])

    def test_the_enabled_display_fails_closed_and_trims_like_the_server(self) -> None:
        # Only a trimmed `yes` may read as ON. The server trims with JavaScript trim(), which strips more than the sheet's TRIM.
        out = default_run()["runs"][1]
        ws = r"\[\\s\\x\{000b\}\\x\{00a0\}[^\]]*\]"
        t = r'REGEXREPLACE\(\$B2&"","\^' + ws + r"\+\|" + ws + r'\+\$",""\)'
        self.assertRegex(out["control"]["formulas"]["C2"],
                         rf'^=IF\(LOWER\({t}\)="yes","SENDING IS ON",IF\(LOWER\({t}\)="no","SENDING IS OFF","Unreadable, so sending is off"\)\)$')
        panel = out["Panel"]["formulas"]["J1"]
        self.assertRegex(panel, r'^=IFERROR\(IF\(LOWER\(REGEXREPLACE\(INDEX\(control!\$B\$2:\$B,MATCH\("enabled",control!\$A\$2:\$A,0\)\)&"",')
        self.assertRegex(panel, r'\)="yes","SENDING IS ON","SENDING IS OFF"\),"SENDING IS OFF"\)$')
        for text in (out["control"]["formulas"]["C2"], panel):
            self.assertEqual(text.count("SENDING IS ON"), 1)
        for sheet in ("control", "Panel"):
            for ref, f in out[sheet]["formulas"].items():
                self.assertIsNone(re.search(r"(?<![A-Z])TRIM\(", f), f"{sheet}!{ref} trims with TRIM, not like the server")
        for rule in out["control"]["rules"]:
            self.assertIsNone(re.search(r"(?<![A-Z])TRIM\(", rule["value"]), rule["value"])

    def test_the_window_display_uses_the_same_bounds_as_controlof(self) -> None:
        f = default_run()["runs"][1]["control"]["formulas"]["C6"]
        for bound in ("ha<=24", "hb<=24", "ma<60", "mb<60", "f<u"):
            self.assertIn(bound, f)
        self.assertEqual(f.count('"Unreadable, so sending is off"'), 2, "a bad window and a failed parse both read as unreadable")
        self.assertRegex(f, r'IF\(AND\(ha<=24,hb<=24,ma<60,mb<60,f<u\),IF\(AND\(n>=f,n<u\),"Open now","Closed now"\)')

    def test_let_names_never_look_like_cell_references(self) -> None:
        # Found live: a LET name such as h1 is the cell H1, the whole formula errors and the IFERROR shows "Unreadable" for a
        # perfectly good window. The fake sheet does not evaluate formulas, so pin the names.
        for ref, f in default_run()["runs"][1]["control"]["formulas"].items():
            for name in re.findall(r"(?:LET\(|,)([A-Za-z]{1,3}\d+),(?=[A-Za-z(])", f):
                self.fail(f"control!{ref}: LET name {name} reads as a cell reference")

    def test_a_mistyped_queue_decision_stays_open(self) -> None:
        # queueState_ releases a case only for `send as is` or an `answer:` text, and the sender leaves `ignore` and `manual`
        # alone on purpose. Any other text is not a decision, so the row must stay highlighted and counted.
        out = default_run()["runs"][1]
        words = ['"send as is"', '"ignore"', '"manual"', '"answer:"']
        queue_rules = [r["value"] for r in out["queue"]["rules"] if r["kind"] == "formula"]
        open_rules = [f for f in queue_rules if "NOT(OR(" in f]
        closed_rules = [f for f in queue_rules if "NOT(" not in f and 'LOWER(' in f and "AND($B2" in f]
        self.assertEqual(len(open_rules), 2, "the decision cell and the row are both marked open")
        self.assertEqual(len(closed_rules), 1)
        for f in open_rules + closed_rules:
            for w in words:
                self.assertIn(w, f)
        waiting = out["control"]["formulas"]["H6"]
        for w in words:
            self.assertIn(w, waiting)
        self.assertIn(")=0)", waiting)
        self.assertEqual(out["Panel"]["formulas"]["A5"].count("SUMPRODUCT"), 1)

    def test_the_counters_do_not_claim_to_be_the_servers_limit(self) -> None:
        out = default_run()["runs"][1]
        for ref in ("C3", "C4", "C5"):
            self.assertNotIn(" of ", out["control"]["formulas"][ref].replace("Cannot read", ""), ref)
            self.assertIn("Limit: ", out["control"]["formulas"][ref])
        self.assertIn("still in progress", out["control"]["notes"]["C1"])

    def test_every_data_column_stays_plain_text_except_rank_and_the_link_mask(self) -> None:
        state = default_run()["runs"][1]
        for sheet, names in (("jobs", J.COLUMNS), ("queue", QUEUE), ("answers", ANSWERS), ("sent", SENT)):
            for i, name in enumerate(names):
                body = {f.split(":", 1)[1] for f in state[sheet]["numberFormats"][letter(i + 1)] if f.startswith("B:")}
                want = "0" if (sheet, name) == ("jobs", "rank") else (';;;"open"' if name == "url" else "@")
                self.assertEqual(body, {want}, f"{sheet}.{name} would be reinterpreted by the sheet")

    def test_only_jobs_is_ever_sorted(self) -> None:
        self.assertEqual({w["sheet"] for w in default_run()["writes"] if w["op"] == "sort"}, {"jobs"})

    def test_headers_are_never_empty(self) -> None:
        # setup() and setupSender() rewrite the header only when A1 is empty.
        state = default_run()["runs"][1]
        for name in ("jobs", "control", "queue", "answers", "sent"):
            self.assertNotEqual(state[name]["values"].get("A1", ""), "", name)

    def test_jobs_come_out_sorted_best_rank_first(self) -> None:
        state = default_run()["runs"][1]["jobs"]
        rc = letter(J.COLUMNS.index("rank") + 1)
        ranks = [state["values"].get(f"{rc}{r}", "") for r in range(2, state["lastRow"] + 1)]
        numeric = [x for x in ranks if x != ""]
        self.assertEqual(numeric, sorted(numeric, reverse=True))
        self.assertTrue(all(x != "" for x in ranks[: len(numeric)]), "blank ranks go last")

    def test_a_missing_tab_is_skipped_not_an_error(self) -> None:
        tabs = default_tabs()
        for name in ("queue", "sent", "control", "answers"):
            tabs.pop(name)
        out = node_run(tabs, runs=1)
        self.assertIsNone(out["error"])
        self.assertIn("Panel", out["runs"][0])
        self.assertTrue(any("Skipped queue" in line for line in out["logs"]))

    def test_the_panel_formulas_take_their_letters_from_the_columns(self) -> None:
        state = default_run()["runs"][1]["Panel"]
        status = letter(J.COLUMNS.index("status") + 1)
        tier = letter(J.COLUMNS.index("tier") + 1)
        text = " ".join(state["formulas"].values())
        self.assertIn(f"jobs!${status}$2:${status}", text)
        self.assertIn(f"jobs!${tier}$2:${tier}", text)
        self.assertIn(f"jobs!$A$2:${letter(len(J.COLUMNS))}", text)

    def test_long_sent_text_gets_a_note_and_short_text_does_not(self) -> None:
        notes = default_run()["runs"][1]["sent"]["notes"]
        text_col = letter(SENT.index("text") + 1)
        self.assertEqual(notes[f"{text_col}2"], "Hello " * 20)
        self.assertNotIn(f"{text_col}3", notes)

    def test_every_value_the_code_can_write_has_its_color(self) -> None:
        style = default_run()["style"]
        self.assertEqual(set(style["FUNNEL"]), set(J.STATUSES), "the Panel funnel shows every status")
        self.assertLessEqual(set(style["STATUS"]), set(J.STATUSES))
        self.assertLessEqual(set(style["TIER"]), set(J.TIERS))
        self.assertEqual(set(style["DECISION"]), set(J.DECISIONS))
        self.assertLessEqual(set(style["MODALITY"]), set(J.MODALITIES))
        self.assertLessEqual(set(style["CONTRACT"]), set(J.CONTRACTS))
        self.assertLessEqual(set(style["CONFIDENCE"]), set(J.CONFIDENCES))
        self.assertEqual(set(style["REASON"]), set(S.QUEUE_REASONS), "every queue reason is colored")
        self.assertEqual(set(style["RESULT"]), {"claimed", *S.RESULTS})
        self.assertEqual(style["JOBS_DECISIONS"], J.DECISIONS)
        self.assertEqual(set(style["JOBS_KEYS"]), set(J.COLUMNS), "every jobs column has a label and a width")
        self.assertLessEqual({n for g in style["JOBS_GROUPS"] for n in g}, set(J.COLUMNS))
        defaults = re.search(r"var CONTROL_DEFAULTS = (\[\[.*?\]\]);", CODE, re.S)
        keys = re.findall(r"\['(\w+)',", defaults[1])
        self.assertEqual(set(style["CONTROL_KEYS"]), set(keys), "every control key is explained")
        used = set(style["STATUS"].values()) | set(style["TIER"].values()) | set(style["REASON"].values()) | set(style["RESULT"].values())
        self.assertLessEqual(used, set(default_run()["classes"]))

    def test_every_state_color_keeps_its_text_readable(self) -> None:
        for name, (fill, text) in default_run()["classes"].items():
            self.assertGreaterEqual(contrast(text, fill or "#ffffff"), 4.5, f"{name}: {text} on {fill}")

    def test_no_global_name_is_defined_in_two_files(self) -> None:
        # Every .gs file of the project shares one global scope: a second definition silently replaces the first, so a
        # helper added to Format.gs must never reuse a name that Code.gs already owns (tab_, text_, sheet_, ...).
        seen: dict[str, str] = {}
        for name in ("Code.gs", "FormatStyle.gs", "Format.gs"):
            text = (SCRIPTS.parent / "apps-script" / name).read_text(encoding="utf-8")
            for ident in re.findall(r"^(?:function|var)\s+(\w+)", text, re.M):
                self.assertNotIn(ident, seen, f"{ident} is defined in {seen.get(ident)} and in {name}")
                seen[ident] = name

    def test_the_server_reads_the_same_things_after_restyle(self) -> None:
        probe = ["controlRaw_()", "controlOf_()", "readTab_(QUEUE_SHEET, QUEUE_COLUMNS)", "readTab_(ANSWERS_SHEET, ANSWERS_COLUMNS)",
                 "readTab_(SENT_SHEET, SENT_COLUMNS)", "readAll_()", "queueState_()"]
        base = default_tabs()["control"]
        variants = {
            "default": base,
            "on": [["enabled", "yes"], *base[1:]],
            "garbage": [["enabled", "maybe"], ["cap_low", "abc"], ["cap_mid", ""], ["per_hour", "-1"], ["window", "9am to 8pm"], ["wave", "x"], ["wave_n", ""]],
            "overnight": [*base[:4], ["window", "20:00 a 09:00"], *base[5:]],
        }
        for name, control in variants.items():
            tabs = default_tabs()
            tabs["control"] = control
            raw = json.dumps({"tabs": tabs, "runs": 2, "tz": -3, "probe": probe})
            res = subprocess.run(["node", str(HARNESS)], input=raw, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertIsNone(out["error"])
            # restyle() sorts jobs by rank, so readAll_() (index 5) is compared as a set of rows, and everything else exactly.
            by_id = lambda rows: sorted(rows, key=lambda r: r["id"])
            same = lambda probes: [by_id(p) if i == 5 else p for i, p in enumerate(probes)]
            self.assertEqual(same(out["probesBefore"]), same(out["probesAfter"]), f"the server reads something else after restyle with control {name}")
            self.assertTrue(all("error" not in p for p in out["probesAfter"] if isinstance(p, dict)), out["probesAfter"])
            gate = out["probesAfter"][1]
            if name == "garbage":
                self.assertEqual((gate["enabled"], gate["cap_low"], gate["cap_mid"], gate["per_hour"], gate["window"]), (False, 0, 0, 0, None))
            if name == "overnight":
                self.assertIsNone(gate["window"], "an overnight window is unreadable to the server")
            if name == "on":
                self.assertTrue(gate["enabled"])

    def test_a_control_tab_without_keys_gets_no_today_block(self) -> None:
        tabs = default_tabs()
        tabs["control"] = []
        out = node_run(tabs, runs=2)
        self.assertIsNone(out["error"])
        self.assertEqual(out["runs"][1]["control"]["lastRow"], 1, "setupSender() reseeds control only while its last row is below 2")

    def test_columns_that_are_empty_on_nearly_every_row_fold_and_the_working_ones_never_do(self) -> None:
        rows = jobs_rows()
        for row in rows:
            for name in ("modality", "contract"):
                row[J.COLUMNS.index(name)] = "unknown"
            for name in ("score", "legitimacy", "work_auth", "confidence"):
                row[J.COLUMNS.index(name)] = ""
        tabs = default_tabs()
        tabs["jobs"] = rows
        state = node_run(tabs, runs=2)["runs"][1]["jobs"]
        folded = {J.COLUMNS[int(c) - 1] for c, d in state["depth"].items() if d}
        for name in ("modality", "contract", "score", "legitimacy", "work_auth", "confidence", "id", "source", "comp", "found_on",
                     "report", "draft_dir", "recorded_by"):
            self.assertIn(name, folded)
        for name in ("tier", "rank", "url", "company", "title", "location", "posted", "status", "decision", "evidence", "gaps",
                     "applied_on", "followup_due", "notes"):
            self.assertNotIn(name, folded, f"{name} is a working column")
        self.assertTrue(state["collapsed"], "folded groups start closed")
        # With varied data the same columns stay open: only the technical ones fold.
        varied = {J.COLUMNS[int(c) - 1] for c, d in default_run()["runs"][1]["jobs"]["depth"].items() if d}
        self.assertNotIn("modality", varied)
        self.assertNotIn("score", varied)
        self.assertIn("id", varied)

    def test_tab_colors_are_distinct_and_outside_the_state_palette(self) -> None:
        out = default_run()
        colors = list(out["tabColors"].values())
        self.assertEqual(len(set(colors)), len(colors))
        self.assertFalse(set(colors) & {fill for fill, _ in out["classes"].values() if fill}, "a tab color must not read as a state")
        state = out["runs"][1]
        for name in ("jobs", "control", "queue", "answers", "sent", "Panel"):
            self.assertIn(state[name]["tabColor"], colors)

    def test_the_reason_header_explains_every_reason(self) -> None:
        note = default_run()["runs"][1]["queue"]["notes"][letter(QUEUE.index("reason") + 1) + "1"]
        for reason in S.QUEUE_REASONS:
            self.assertIn(reason, note)
        self.assertIn("may have gone out", note)

    def test_visible_text_is_plain_english(self) -> None:
        # No code paths, commands, env vars, or dashes in anything the user can read or hover.
        state = default_run()["runs"][1]
        banned = ("scripts/", ".py", "JOBS_USER_CONFIRMED", "restyle", "RANKING", "\u2014", "\u2013")
        seen = []
        for sheet, st in state.items():
            if sheet == "__order":
                continue
            seen += list(st["notes"].values()) + [str(v) for v in st["values"].values()] + [v.get("help", "") for v in st["validations"]]
        for text in seen:
            for word in banned:
                self.assertNotIn(word, text, f"visible text mentions {word!r}: {text[:80]}")


if __name__ == "__main__":
    unittest.main()
