"""applytext.py: language detection, role/company cleanup, template rendering, note choice, factcheck gate."""
from __future__ import annotations

import os
import unittest
from unittest import mock

import support  # noqa: F401  (puts scripts/ on sys.path)

import applytext as A

DASHES = ("\u2014", "\u2013")


class LanguageTests(unittest.TestCase):
    def test_english(self):
        self.assertEqual(A.language_of("Senior Engineer", "We are looking for you to join the team and work with the product"), "en")

    def test_spanish(self):
        body = "Buscamos una persona para trabajar en el equipo con experiencia en React y Node"
        self.assertEqual(A.language_of("Desarrollador Full Stack", body), "es")

    def test_other_language_and_empty_are_unknown(self):
        self.assertIsNone(A.language_of("", "Wir suchen einen Entwickler f\u00fcr unser Team in Berlin mit Erfahrung"))
        self.assertIsNone(A.language_of("", ""))


class CleanTests(unittest.TestCase):
    def test_clean_role(self):
        self.assertEqual(A.clean_role("Senior Full Stack Engineer (Backend-oriented), Argentina (Remote); Latam"),
                         "Senior Full Stack Engineer")

    def test_clean_company(self):
        self.assertEqual(A.clean_company("Combine | Global Recruitment"), "Combine")


class RenderTests(unittest.TestCase):
    def test_every_language_and_kind_is_filled_and_dash_free(self):
        for lang in ("en", "es"):
            for kind in ("standard", "short"):
                text = A.render(lang, kind, "Acme", "Senior Engineer")
                with self.subTest(lang=lang, kind=kind):
                    self.assertNotIn("{", text)
                    self.assertNotIn("}", text)
                    self.assertIn("Acme", text)
                    for dash in DASHES:
                        self.assertNotIn(dash, text)


class ChooseNoteTests(unittest.TestCase):
    def setUp(self):
        self.standard = A.render("en", "standard", "Acme", "Senior Engineer", "")

    def test_no_limit_gives_standard(self):
        self.assertEqual(A.choose_note("en", "Acme", "Senior Engineer", "", None)[0], "standard")

    def test_standard_that_fits_exactly_is_kept(self):
        kind, text = A.choose_note("en", "Acme", "Senior Engineer", "", len(self.standard))
        self.assertEqual((kind, text), ("standard", self.standard))

    def test_one_char_short_falls_back_to_short(self):
        kind, text = A.choose_note("en", "Acme", "Senior Engineer", "", len(self.standard) - 1)
        self.assertEqual(kind, "short")
        self.assertEqual(text, A.render("en", "short", "Acme", "Senior Engineer", ""))

    def test_nothing_fits(self):
        self.assertIsNone(A.choose_note("en", "Acme", "Senior Engineer", "", 10))


class FactcheckTests(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {
            "JOBS_PROFILE": str(support.FIXTURE_PROFILE),
            "JOBS_CV": str(support.FIXTURE_CV),
        })
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def test_approved_text_passes(self):
        self.assertEqual(A.factcheck_blocks(A.render("en", "standard", "Acme", "Senior Engineer")), [])

    def test_blocked_text_returns_evidence(self):
        self.assertTrue(A.factcheck_blocks("I have 7 years of experience. I cut costs by 73%."))


if __name__ == "__main__":
    unittest.main()
