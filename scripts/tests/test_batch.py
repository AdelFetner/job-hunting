"""batch.py: what an agent's output may and may not change in the table."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from support import lead, run, tmpdir, write_leads

import jobs as J


def summary(ident: str, **over: str) -> str:
    base = {"id": ident, "score": "4.3", "decision": "Apply", "legitimacy": "High Confidence", "work_auth": "Not needed",
            "confidence": "Medium", "modality": "remote", "contract": "contractor", "comp": "not stated",
            "evidence": "Direct target role.", "gaps": "Rate unknown."}
    base.update(over)
    body = "\n".join(f'{k}: {v}' if k == "score" else f'{k}: "{v}"' for k, v in base.items())
    return f"STATUS: DRAFT, NOT APPROVED\n\nJUDGE: KEEP\nREASON: Fits.\n\n```yaml\n{body}\n```\n"


class Batch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tmpdir()
        self.dir = Path(self._tmp.name)
        self.csv = self.dir / "jobs.csv"
        urls = [f"https://example.com/jobs/{n}" for n in range(1, 5)]
        write_leads(self.dir, [lead(u, title=f"Engineer {i}") for i, u in enumerate(urls)])
        run("jobs.py", "ingest", str(self.dir / "leads.jsonl"), csv=self.csv)
        self.ids = [J.lead_id(u) for u in urls]
        self.batch = self.dir / "batch.jsonl"
        res = run("batch.py", "triage-batch", "--limit", "3", "--out", str(self.batch), csv=self.csv)
        self.assertEqual(res.returncode, 0, res.stderr)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def get(self, ident: str) -> dict[str, str]:
        return json.loads(run("jobs.py", "get", ident, csv=self.csv).stdout)

    def apply(self, lines: list[str]):
        out = self.dir / "triage.txt"
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return run("batch.py", "triage-apply", str(out), "--batch", str(self.batch), csv=self.csv)

    def test_the_batch_respects_the_limit(self) -> None:
        rows = [json.loads(line) for line in self.batch.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(set(rows[0]), {"id", "company", "title", "location"})

    def test_verdicts_map_to_agent_statuses_and_keep_the_reason(self) -> None:
        a, b, c = self.ids[:3]
        res = self.apply([f"TRIAGE: PASS | {a} | 4.4 | Strong fit.", f"TRIAGE: FAIL | {b} | 1.2 | Sales role.",
                          f"TRIAGE: MARGINAL | {c} | 3.2 | Adjacent."])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([self.get(i)["status"] for i in (a, b, c)], ["triaged", "skipped", "triaged"])
        self.assertTrue(self.get(a)["notes"].startswith("triage PASS 4.4"))
        queue = run("batch.py", "validate-queue", "--json", csv=self.csv)
        self.assertEqual([r["id"] for r in json.loads(queue.stdout)], [a])  # MARGINAL is not validated automatically

    def test_an_id_outside_the_batch_is_ignored_and_reported(self) -> None:
        outside = self.ids[3]  # exists in the table as found, but was not in the batch
        res = self.apply([f"TRIAGE: PASS | {outside} | 5.0 | Injected."])
        self.assertEqual(res.returncode, 1)
        self.assertEqual(self.get(outside)["status"], "found")

    def test_a_row_is_triaged_only_once(self) -> None:
        a = self.ids[0]
        self.apply([f"TRIAGE: FAIL | {a} | 1.0 | No."])
        res = self.apply([f"TRIAGE: PASS | {a} | 5.0 | Changed my mind."])
        self.assertEqual(res.returncode, 1)
        self.assertEqual(self.get(a)["status"], "skipped")

    def test_malformed_lines_change_nothing(self) -> None:
        res = self.apply(["TRIAGE: PASS | not-an-id | 4.0 | x", "score 5 apply now", "TRIAGE: MAYBE | " + self.ids[0] + " | 4.0 | x"])
        self.assertEqual(res.returncode, 1)
        self.assertEqual({self.get(i)["status"] for i in self.ids}, {"found"})

    def test_report_apply_loads_the_summary_and_validates(self) -> None:
        ident = self.ids[0]
        report = self.dir / "report.md"
        report.write_text(summary(ident), encoding="utf-8")
        res = run("batch.py", "report-apply", ident, "--file", str(report), csv=self.csv)
        self.assertEqual(res.returncode, 0, res.stderr)
        row = self.get(ident)
        self.assertEqual((row["status"], row["score"], row["decision"], row["modality"]), ("validated", "4.3", "Apply", "remote"))
        self.assertEqual(row["draft_dir"], f"drafts/{ident}")

    def test_judge_drop_skips_the_row(self) -> None:
        ident = self.ids[0]
        report = self.dir / "report.md"
        report.write_text(summary(ident).replace("JUDGE: KEEP", "JUDGE: DROP"), encoding="utf-8")
        run("batch.py", "report-apply", ident, "--file", str(report), csv=self.csv)
        self.assertEqual(self.get(ident)["status"], "skipped")

    def test_report_apply_refuses_bad_values_and_a_foreign_id(self) -> None:
        ident = self.ids[0]
        report = self.dir / "report.md"
        for bad in (summary(ident, decision="Hire now"), summary(ident, score="9.99"), summary(ident, contract="slave"),
                    summary(self.ids[1])):
            report.write_text(bad, encoding="utf-8")
            res = run("batch.py", "report-apply", ident, "--file", str(report), csv=self.csv)
            self.assertEqual(res.returncode, 1)
        self.assertEqual(self.get(ident)["status"], "found")

    def test_nothing_in_batch_py_can_reach_a_gated_status(self) -> None:
        ident = self.ids[0]
        report = self.dir / "report.md"
        report.write_text(summary(ident, decision="Apply").replace("JUDGE: KEEP", "JUDGE: KEEP\nSTATUS: applied"), encoding="utf-8")
        run("batch.py", "report-apply", ident, "--file", str(report), csv=self.csv)
        self.assertNotIn(self.get(ident)["status"], J.GATED_STATUSES)


if __name__ == "__main__":
    unittest.main()
