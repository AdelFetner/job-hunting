"""factcheck.py blocks what must never reach a draft; clip.py copies only the paste-ready text."""
from __future__ import annotations

import unittest
from pathlib import Path

from support import run, tmpdir

import clip

EM = "\u2014"
EN = "\u2013"
HEAD = "STATUS: DRAFT, NOT APPROVED\n\n"


class FactCheck(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tmpdir()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def check(self, text: str, name: str = "cover.md"):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return run("factcheck.py", str(path))

    def test_a_metric_from_the_profile_passes(self) -> None:
        res = self.check(HEAD + "I drive a 3x reduction in request errors with AI automations.\n")
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_an_invented_metric_is_blocked(self) -> None:
        res = self.check(HEAD + "I cut infrastructure costs by 73% across the platform.\n")
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("BLOCK", res.stdout)

    def test_an_invented_multiplier_is_blocked(self) -> None:
        self.assertEqual(self.check(HEAD + "That made the team 50x faster.\n").returncode, 1)

    def test_years_of_experience_are_blocked(self) -> None:
        self.assertEqual(self.check(HEAD + "I have 5 years of experience with React.\n").returncode, 1)

    def test_em_and_en_dashes_are_blocked(self) -> None:
        self.assertEqual(self.check(HEAD + f"Next.js {EM} React and TypeScript.\n").returncode, 1)
        self.assertEqual(self.check(HEAD + f"Next.js {EN} React and TypeScript.\n").returncode, 1)

    def test_banned_filler_is_blocked(self) -> None:
        self.assertEqual(self.check(HEAD + "I am writing to express my interest in this role.\n").returncode, 1)

    def test_a_phone_number_in_a_cover_letter_is_blocked(self) -> None:
        self.assertEqual(self.check(HEAD + "Call me on +54 9 11 5555 0100 any time.\n").returncode, 1)

    def test_a_long_connection_note_is_blocked_without_premium(self) -> None:
        note = HEAD + "## Connection note\n\n" + ("Hi, I build full-stack products with React and Node. " * 6) + "\n"
        self.assertEqual(self.check(note, "linkedin.md").returncode, 1)

    def test_the_notes_section_for_review_is_not_checked(self) -> None:
        text = HEAD + "I build full-stack products.\n\n## NEEDS REVIEW\n- Confirm 99% uptime and 12 years of experience.\n"
        self.assertEqual(self.check(text).returncode, 0)

    def test_a_missing_file_is_a_usage_error_not_a_pass(self) -> None:
        self.assertEqual(run("factcheck.py", str(self.dir / "nope.md")).returncode, 2)


class Clip(unittest.TestCase):
    TEXT = (HEAD + "## Connection note\n\nHola, soy Alex. Constru\u00ed automatizaciones.\n\n## DM\n\nTexto del DM.\n\n"
            "## NEEDS REVIEW\n- Who to address.\n")

    def test_the_status_line_and_the_notes_for_review_are_dropped(self) -> None:
        out = clip.paste_ready(self.TEXT)
        self.assertNotIn("STATUS", out)
        self.assertNotIn("NEEDS REVIEW", out)
        self.assertNotIn("Who to address", out)
        self.assertIn("Texto del DM.", out)

    def test_a_section_is_cut_at_the_next_heading_of_the_same_level(self) -> None:
        out = clip.section(clip.paste_ready(self.TEXT), "connection note")
        self.assertEqual(out, "Hola, soy Alex. Constru\u00ed automatizaciones.")

    def test_a_missing_section_is_none(self) -> None:
        self.assertIsNone(clip.section(clip.paste_ready(self.TEXT), "InMail subject"))

    def test_a_tex_status_comment_is_dropped_too(self) -> None:
        self.assertEqual(clip.paste_ready("% STATUS: DRAFT, NOT APPROVED\n\\documentclass{article}\n"), "\\documentclass{article}")


if __name__ == "__main__":
    unittest.main()
