"""rank.py: the ordering rules, the tier caps, and the one-time sheet migration that adds the columns."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from datetime import date
from pathlib import Path

from support import SCRIPTS, lead, run, tmpdir, write_leads

import jobs as J
import rank as R

TODAY = date(2026, 11, 27)


def row(**over: str) -> dict[str, str]:
    base = {c: "" for c in J.COLUMNS}
    base.update({"id": "aaaaaaaaaa", "company": "Acme", "title": "Senior Full-Stack Engineer", "location": "Remote",
                 "posted": "2026-11-26", "status": "triaged", "notes": "triage PASS 4.4: fits"})
    base.update(over)
    return base


def scored(**over: str) -> dict:
    result = R.score_row(row(**over), TODAY)
    assert result is not None
    return result


class Parts(unittest.TestCase):
    def test_a_row_nobody_triaged_has_no_rank(self) -> None:
        self.assertIsNone(R.score_row(row(notes="", status="found"), TODAY))

    def test_the_validator_score_wins_over_the_triage_score(self) -> None:
        self.assertEqual(R.fit_of(row(score="3.1")), (3.1, "validator"))
        self.assertEqual(R.fit_of(row()), (4.4, "triage"))
        self.assertEqual(R.fit_of(row(notes="triage PASS n/a: unknown")), (None, "none"))

    def test_freshness_falls_with_age_and_missing_dates_are_dropped(self) -> None:
        values = [R.freshness(row(posted=d), TODAY) for d in ("2026-11-27", "2026-11-22", "2026-11-15", "2026-10-30", "2026-08-01")]
        self.assertEqual(values, [1.0, 0.85, 0.65, 0.4, 0.2])
        self.assertIsNone(R.freshness(row(posted=""), TODAY))

    def test_openness_orders_explicit_argentina_over_worldwide_over_plain_remote_over_restricted(self) -> None:
        scores = [R.openness(row(location=loc)) for loc in
                  ("Argentina - Remote", "Remote (worldwide)", "Remote", "REMOTE (US only)")]
        self.assertEqual(scores, [1.0, 0.7, 0.55, 0.1])
        self.assertEqual(R.openness(row(location="San Francisco | ONSITE")), 0.2)

    def test_a_country_list_without_argentina_is_not_a_restriction(self) -> None:
        listed = R.openness(row(location="United States, Canada, United Kingdom, Germany - Remote"))
        self.assertGreater(listed, R.openness(row(location="REMOTE (US only)")))

    def test_level_fit_prefers_semi_senior_and_senior_and_punishes_junior(self) -> None:
        self.assertEqual(R.level_fit(row(title="Semi Senior Developer")), 1.0)
        self.assertEqual(R.level_fit(row(title="Software Engineer")), 0.7)
        self.assertEqual(R.level_fit(row(title="Junior Developer")), 0.2)
        self.assertEqual(R.level_fit(row(title="Director of Engineering")), 0.5)

    def test_monthly_usd_reads_the_usual_shapes_and_refuses_to_guess(self) -> None:
        self.assertEqual(R.monthly_usd("USD 2000-2500/month"), 2500)
        self.assertAlmostEqual(R.monthly_usd("$61k-$104k/year"), 104000 / 12)
        self.assertEqual(R.monthly_usd("USD 30/hour"), 4800)
        self.assertIsNone(R.monthly_usd("not stated"))
        self.assertIsNone(R.monthly_usd("EUR 4000/month"))
        self.assertIsNone(R.monthly_usd(""))


class RankAndTier(unittest.TestCase):
    def test_unknown_dimensions_are_dropped_not_defaulted(self) -> None:
        bare = scored(posted="", location="", title="Engineer", notes="triage PASS 4.0: ok")
        self.assertIsNotNone(bare["chance"])  # level_fit alone still counts
        self.assertIsNone(bare["conditions"])
        no_signals = R.score_row(row(posted="", location="", title="Engineer", notes="triage PASS 4.0: ok"), TODAY)
        self.assertGreater(no_signals["rank"], 60)

    def test_better_fit_freshness_and_openness_rank_higher(self) -> None:
        strong = scored(notes="triage PASS 4.8: x", posted="2026-11-27", location="Argentina - Remote")["rank"]
        weak = scored(notes="triage PASS 3.6: x", posted="2026-09-01", location="REMOTE (US only)")["rank"]
        self.assertGreater(strong, weak + 25)

    def test_a_stated_salary_changes_the_rank(self) -> None:
        low = scored(comp="USD 1200/month")["rank"]
        high = scored(comp="USD 4000/month")["rank"]
        self.assertGreater(high, low)

    def test_a_triage_only_row_can_be_high_but_never_top(self) -> None:
        r = scored(notes="triage PASS 5.0: perfect", posted="2026-11-27", location="Argentina - Remote")
        self.assertEqual(r["fit_source"], "triage")
        self.assertGreaterEqual(r["rank"], R.HIGH_RANK)
        self.assertEqual(r["tier"], "high")

    def test_a_validated_row_reaches_top_only_when_every_guard_passes(self) -> None:
        ok = dict(score="4.7", confidence="High", legitimacy="High Confidence", location="Argentina - Remote",
                  posted="2026-11-27", status="validated")
        self.assertEqual(scored(**ok)["tier"], "top")
        self.assertNotEqual(scored(**{**ok, "legitimacy": "Suspicious"})["tier"], "top")
        self.assertNotEqual(scored(**{**ok, "confidence": "Low"})["tier"], "top")
        self.assertNotEqual(scored(**{**ok, "score": "4.0"})["tier"], "top")

    def test_the_tier_boundaries(self) -> None:
        r = row(score="4.8", confidence="High", legitimacy="High Confidence")
        self.assertEqual(R.tier_of(r, 4.8, "validator", R.TOP_RANK), "top")
        self.assertEqual(R.tier_of(r, 4.8, "validator", R.TOP_RANK - 1), "high")
        self.assertEqual(R.tier_of(r, 4.8, "validator", R.HIGH_RANK - 1), "mid")
        self.assertEqual(R.tier_of(r, 4.8, "validator", R.MID_RANK - 1), "low")

    def test_skipped_closed_skip_and_no_sponsorship_rows_are_ignored_and_get_no_rank(self) -> None:
        for over in (dict(status="skipped", notes=""), dict(status="skipped"), dict(status="closed"),
                     dict(status="validated", score="4.5", decision="Skip"),
                     dict(status="validated", score="4.5", work_auth="No sponsorship")):
            result = R.score_row(row(**over), TODAY)
            self.assertIsNotNone(result, over)
            self.assertEqual((result["tier"], result["rank"]), ("ignore", None), over)
        self.assertNotEqual(scored(status="validated", score="4.5", decision="Consider", work_auth="Unstated")["tier"], "ignore")

    def test_a_row_already_applied_or_answered_keeps_its_tier(self) -> None:
        for status in ("applied", "replied", "interview", "offer", "rejected", "no-reply"):
            self.assertNotEqual(scored(status=status, decision="Skip")["tier"], "ignore", status)

    def test_ordered_puts_the_best_first_and_blank_ranks_last(self) -> None:
        rows = [row(id="c", rank=""), row(id="b", rank="70"), row(id="a", rank="90"), row(id="d", rank="70", score="4.5")]
        self.assertEqual([r["id"] for r in R.ordered(rows)], ["a", "d", "b", "c"])


class Cli(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tmpdir()
        self.dir = Path(self._tmp.name)
        self.csv = self.dir / "jobs.csv"
        leads = [lead("https://example.com/jobs/1", title="Senior Full-Stack Engineer", location="Argentina - Remote", posted="2026-11-26"),
                 lead("https://example.com/jobs/2", title="Junior Sales Rep", location="REMOTE (US only)", posted="2026-08-01"),
                 lead("https://example.com/jobs/3", title="Engineer", location="Remote", posted="2026-11-20")]
        write_leads(self.dir, leads)
        run("jobs.py", "ingest", str(self.dir / "leads.jsonl"), csv=self.csv)
        self.ids = [J.lead_id(f"https://example.com/jobs/{n}") for n in (1, 2, 3)]
        items = [{"id": self.ids[0], "fields": {"notes": "triage PASS 4.8: x", "status": "triaged"}},
                 {"id": self.ids[1], "fields": {"notes": "triage FAIL 1.2: x", "status": "skipped"}}]
        (self.dir / "b.jsonl").write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")
        run("jobs.py", "batch-update", str(self.dir / "b.jsonl"), csv=self.csv)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def rows(self) -> dict[str, dict[str, str]]:
        return {r["id"]: r for r in json.loads(run("jobs.py", "list", "--json", csv=self.csv).stdout)}

    def test_compute_ranks_triaged_rows_and_leaves_untriaged_ones_blank(self) -> None:
        res = run("rank.py", "compute", "--today", "2026-11-27", csv=self.csv)
        self.assertEqual(res.returncode, 0, res.stderr)
        rows = self.rows()
        self.assertTrue(rows[self.ids[0]]["rank"].isdigit() and rows[self.ids[0]]["tier"] in J.TIERS)
        self.assertEqual((rows[self.ids[2]]["rank"], rows[self.ids[2]]["tier"]), ("", ""))
        self.assertEqual((rows[self.ids[1]]["tier"], rows[self.ids[1]]["rank"]), ("ignore", ""))

    def test_compute_clears_the_rank_a_row_had_before_it_became_ignore(self) -> None:
        self.assertEqual(run("jobs.py", "update", self.ids[1], "rank=32", "tier=low", csv=self.csv).returncode, 0)
        run("rank.py", "compute", "--today", "2026-11-27", csv=self.csv)
        self.assertEqual((self.rows()[self.ids[1]]["tier"], self.rows()[self.ids[1]]["rank"]), ("ignore", ""))

    def test_dry_run_writes_nothing_and_a_second_run_changes_nothing(self) -> None:
        run("rank.py", "compute", "--today", "2026-11-27", "--dry-run", csv=self.csv)
        self.assertEqual(self.rows()[self.ids[0]]["rank"], "")
        run("rank.py", "compute", "--today", "2026-11-27", csv=self.csv)
        again = run("rank.py", "compute", "--today", "2026-11-27", csv=self.csv)
        self.assertIn("changed 0", again.stdout)

    def test_list_sorts_by_rank_and_filters_by_tier(self) -> None:
        run("rank.py", "compute", "--today", "2026-11-27", csv=self.csv)
        out = json.loads(run("jobs.py", "list", "--json", "--sort", "rank", csv=self.csv).stdout)
        ranks = [int(r["rank"]) if r["rank"] else -1 for r in out]
        self.assertEqual(ranks, sorted(ranks, reverse=True))
        only_ignore = json.loads(run("jobs.py", "list", "--json", "--tier", "ignore", csv=self.csv).stdout)
        self.assertEqual([r["id"] for r in only_ignore], [self.ids[1]])
        self.assertNotEqual(run("jobs.py", "list", "--tier", "best", csv=self.csv).returncode, 0)

    def test_rank_and_tier_values_are_validated(self) -> None:
        for pair in ("rank=101", "rank=-1", "rank=abc", "tier=best"):
            self.assertEqual(run("jobs.py", "update", self.ids[0], pair, csv=self.csv).returncode, 1, pair)
        self.assertEqual(run("jobs.py", "update", self.ids[0], "rank=88", "tier=top", csv=self.csv).returncode, 0)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SheetMigration(unittest.TestCase):
    """The live sheet has 27 columns of real data. The migration must line it up with the new 29 without moving a cell."""
    HARNESS = Path(__file__).resolve().parent / "gs_harness.js"

    def node(self, steps: list[dict]) -> list:
        res = subprocess.run(["node", str(self.HARNESS)], input=json.dumps(steps), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def old_sheet(self) -> dict:
        old_columns = [c for c in J.COLUMNS if c not in ("tier", "rank")]
        url = "https://example.com/jobs/1"
        values = {"id": J.lead_id(url), "url": url, "company": "Acme", "title": "Engineer", "source": "t", "location": "Remote",
                  "modality": "unknown", "contract": "unknown", "posted": "2026-11-20", "found_on": "2026-11-27", "status": "triaged",
                  "notes": "triage PASS 4.4: ok", "recorded_by": "pc"}
        return {"header": old_columns, "rows": [[values.get(c, "") for c in old_columns]]}, values

    def test_migration_keeps_every_cell_in_place_and_is_safe_to_run_twice(self) -> None:
        seed, values = self.old_sheet()
        out = self.node([{"seed": seed}, {"call": "migrateAddTierRank"}, {"call": "migrateAddTierRank"},
                         {"call": "__header"},
                         {"post": {"token": "p" * 48, "action": "list"}}])
        header, listed = out[3], out[4]["jobs"]
        self.assertEqual(header[:4], ["id", "tier", "rank", "url"])
        self.assertEqual(len(header), len(J.COLUMNS))
        self.assertEqual(len(listed), 1)
        for col, value in values.items():
            self.assertEqual(listed[0][col], value, col)
        self.assertEqual((listed[0]["tier"], listed[0]["rank"]), ("", ""))

    def test_after_migration_rank_is_stored_as_a_number_and_tier_is_validated(self) -> None:
        seed, values = self.old_sheet()
        ident = values["id"]
        out = self.node([{"seed": seed}, {"call": "migrateAddTierRank"},
                         {"post": {"token": "p" * 48, "action": "update_many", "updates": [
                             {"id": ident, "fields": {"tier": "high", "rank": "83"}}]}},
                         {"post": {"token": "p" * 48, "action": "update_many", "updates": [
                             {"id": ident, "fields": {"tier": "best"}}, {"id": ident, "fields": {"rank": "140"}}]}},
                         {"call": "__rows"}])
        self.assertEqual(out[2]["updated"], 1)
        self.assertEqual((out[3]["updated"], out[3]["invalid"]), (0, 2))
        stored = out[4][0]
        self.assertEqual((stored[1], stored[2]), ("high", 83))  # a real number, so the sheet sorts it numerically

    def test_an_unexpected_column_count_is_refused_not_guessed(self) -> None:
        seed, _ = self.old_sheet()
        seed["header"] = seed["header"][:-1]
        seed["rows"] = [r[:-1] for r in seed["rows"]]
        res = subprocess.run(["node", str(self.HARNESS)], input=json.dumps([{"seed": seed}, {"call": "migrateAddTierRank"}]),
                             capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Unexpected column count", res.stderr)


if __name__ == "__main__":
    unittest.main()
