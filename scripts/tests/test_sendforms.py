"""sendforms.py: field model, identity from profile.md, form plan, answers. Fixture profile.md and saved form dumps, no network."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from support import FIXTURE_PROFILE, ROOT, SCRIPTS, tmpdir

import sendforms as S

PROFILE = FIXTURE_PROFILE
FORMS = SCRIPTS / "tests" / "fixtures" / "forms"
ID = S.load_identity(PROFILE)


def dump(name: str) -> list[S.Field]:
    return S.parse_fields(json.loads((FORMS / f"{name}.fields.json").read_text(encoding="utf-8")))


def field(kind: str = "text", label: str = "", required: bool = True, id: str = "f1", name: str = "f1",
          visible: bool = True) -> S.Field:
    return S.Field(kind, label, id, name, required, visible)


def plan(fields: list[S.Field], answers: list[dict] | None = None, lang: str = "en", decision: str = "") -> S.Plan:
    return S.plan_form(fields, ID, answers or [], lang, decision)


def filled(p: S.Plan) -> dict[str, str]:
    return {f.id: value for f, value in p.fills}


def answer(pattern: str, text: str = "Argentina") -> dict:
    return {"pattern": pattern, "answer": text, "added_on": "2026-11-27"}


class LoadIdentity(unittest.TestCase):
    def test_fixture_profile(self) -> None:
        self.assertEqual(S.load_identity(PROFILE), S.Identity(
            first_name="Alex", last_name="Rivera", full_name="Alex Rivera", email="alex@example.com",
            phone="+54 9 11 5555-0100", linkedin="https://www.linkedin.com/in/alexrivera",
            github="https://github.com/alexrivera", website="https://alexrivera.example", country="Argentina"))

    def test_missing_field_names_it(self) -> None:
        text = PROFILE.read_text(encoding="utf-8")
        cases = {
            "phone": text.replace(" · +54 9 11 5555-0100", ""),
            "email": text.replace("alex@example.com", "(no email)"),
            "name": text.replace("**Name:**", "**Alias:**"),
            "linkedin": text.replace("linkedin.com/in/alexrivera", "linkedin.example/alexrivera"),
            "github": text.replace("github.com/alexrivera", "gitlab.com/alexrivera"),
            "website": text.replace("- **Links:** alexrivera.example · ", "- **Links:** "),
            "country": text.replace("Buenos Aires, Argentina", "Buenos Aires"),
        }
        for missing, body in cases.items():
            with self.subTest(missing=missing), tmpdir() as d:
                path = Path(d) / "profile.md"
                path.write_text(body, encoding="utf-8")
                with self.assertRaises(ValueError) as ctx:
                    S.load_identity(path)
                self.assertIn(f"profile.md has no {missing}", str(ctx.exception))


class ParseFields(unittest.TestCase):
    def test_lumimeds(self) -> None:
        fields = dump("gh-sendable-lumimeds")
        self.assertEqual(len(fields), 12)
        by_id = {f.id: f for f in fields}
        self.assertEqual((by_id["first_name"].kind, by_id["first_name"].required), ("text", True))
        self.assertEqual(by_id["resume"].kind, "file")
        self.assertEqual(by_id["resume"].accept, ".pdf,.doc,.docx,.txt,.rtf")
        self.assertEqual(by_id["first_name"].maxlength, 255)
        self.assertEqual(by_id["country"].kind, "combobox")
        self.assertEqual(by_id["phone"].kind, "tel")
        captcha = by_id["g-recaptcha-response-100000"]
        self.assertEqual(captcha.kind, "textarea")
        self.assertFalse(captcha.visible)

    def test_combobox_role_beats_tag_and_type(self) -> None:
        raw = {"fields": [
            {"tag": "input", "type": "text", "name": "", "id": "q", "label": "Q", "role": "combobox", "required": True,
             "visible": True},
            {"tag": "select", "type": "select-one", "name": "s", "id": "s", "label": "S", "role": "", "required": False,
             "options": ["a", "b"], "visible": True},
            {"tag": "input", "type": "checkbox", "name": "c", "id": "c", "label": "C", "role": "", "required": False,
             "visible": True},
            {"tag": "input", "type": "radio", "name": "r", "id": "r", "label": "R", "role": "", "required": False,
             "visible": True},
            {"tag": "input", "type": "search", "name": "x", "id": "x", "label": "X", "role": "", "required": False,
             "visible": True},
            {"tag": "input", "type": "hidden", "name": "h", "id": "h", "label": "", "role": "", "required": False,
             "visible": False},
        ]}
        fields = S.parse_fields(raw)
        self.assertEqual([f.kind for f in fields], ["combobox", "select", "checkbox", "radio", "text", "other"])
        self.assertEqual(fields[1].options, ("a", "b"))
        self.assertEqual(fields[0].options, ())
        self.assertIsNone(fields[0].maxlength)

    def test_gitlab_questions_are_comboboxes(self) -> None:
        self.assertEqual(sum(f.kind == "combobox" for f in dump("gh-custom-gitlab")), 11)


class CvPath(unittest.TestCase):
    def test_per_language(self) -> None:
        self.assertEqual(S.cv_path("en"), ROOT / "cv" / "cv-en.pdf")
        self.assertEqual(S.cv_path("es"), ROOT / "cv" / "cv-es.pdf")

    def test_unknown_language_raises(self) -> None:
        with self.assertRaises(ValueError):
            S.cv_path("pt")


class PlanRealForms(unittest.TestCase):
    def test_lumimeds(self) -> None:
        fields = dump("gh-sendable-lumimeds")
        p = plan(fields)
        self.assertEqual(filled(p), {
            "first_name": "Alex", "last_name": "Rivera", "email": "alex@example.com", "phone": "+54 9 11 5555-0100",
            "question_7099026009": "https://www.linkedin.com/in/alexrivera",
            "question_7099027009": "https://alexrivera.example"})
        self.assertEqual([(f.id, path) for f, path in p.uploads], [("resume", S.cv_path("en"))])
        self.assertEqual(p.unknown_required, [])
        self.assertIsNone(p.note_field)
        self.assertFalse(p.cover_letter_required)

    def test_atomic(self) -> None:
        p = plan(dump("ashby-sendable-atomic"))
        by_name = {f.name: value for f, value in p.fills}
        self.assertEqual(by_name["_systemfield_name"], "Alex Rivera")
        self.assertEqual(by_name["_systemfield_email"], "alex@example.com")
        self.assertEqual(by_name["1ada874a-c72e-4e33-9ddc-10e28971dbcc"], "https://www.linkedin.com/in/alexrivera")
        self.assertEqual(len(p.fills), 3)
        self.assertEqual([(f.id, path) for f, path in p.uploads], [("_systemfield_resume", S.cv_path("en"))])
        self.assertEqual(p.unknown_required, [])

    def test_atomic_spanish_cv(self) -> None:
        p = plan(dump("ashby-sendable-atomic"), lang="es")
        self.assertEqual([path for _, path in p.uploads], [S.cv_path("es")])

    def test_canals_long_questions_stay_unknown(self) -> None:
        fields = dump("ashby-custom-canals")
        p = plan(fields)
        essays = [f for f in fields if f.kind == "textarea" and f.label]
        self.assertEqual(len(essays), 5)
        self.assertEqual(p.unknown_required, essays)
        self.assertFalse({f.id for f in essays} & set(filled(p)))
        self.assertEqual(sorted(filled(p).values()), sorted(
            ["Alex Rivera", "alex@example.com", "+54 9 11 5555-0100", "https://www.linkedin.com/in/alexrivera"]))

    def test_gitlab_sponsorship_and_country_comboboxes_are_never_filled(self) -> None:
        fields = dump("gh-custom-gitlab")
        p = plan(fields)
        labels = [f.label for f in p.unknown_required]
        self.assertTrue(any(l.startswith("Will you now or in the future require sponsorship") for l in labels))
        self.assertTrue(any(l.startswith("What is your current country of residence?") for l in labels))
        self.assertTrue(all(f.kind == "combobox" for f in p.unknown_required))
        self.assertEqual(len(p.unknown_required), 5)
        self.assertFalse({f.id for f in p.unknown_required} & set(filled(p)))
        self.assertEqual(filled(p)["first_name"], "Alex")

    def test_fields_without_label_name_and_id_are_ignored(self) -> None:
        fields = dump("gh-custom-gitlab")
        blank = [f for f in fields if not (f.label or f.name or f.id)]
        self.assertEqual(len(blank), 5)
        self.assertTrue(all(f.required for f in blank))
        p = plan(fields)
        self.assertFalse([f for f in p.unknown_required if not (f.label or f.name or f.id)])


class Labels(unittest.TestCase):
    def test_normalize(self) -> None:
        self.assertEqual(S.normalize("  First   Name* "), "first name")
        self.assertEqual(S.normalize("Correo electrónico"), "correo electronico")
        self.assertEqual(S.normalize("E-mail address:"), "e mail address")

    def test_recognized_labels(self) -> None:
        cases = [
            ("First Name*", "text", "en", "Alex"), ("FIRST NAME", "text", "en", "Alex"),
            ("Given name", "text", "en", "Alex"), ("Surname", "text", "en", "Rivera"),
            ("Last Name*", "text", "en", "Rivera"), ("Full name", "text", "en", "Alex Rivera"),
            ("Correo electrónico", "text", "es", "alex@example.com"),
            ("E-mail address", "email", "en", "alex@example.com"),
            ("Teléfono", "tel", "es", "+54 9 11 5555-0100"), ("Mobile number", "tel", "en", "+54 9 11 5555-0100"),
            ("LinkedIn URL", "url", "en", "https://www.linkedin.com/in/alexrivera"),
            ("LinkedIn Profile", "text", "en", "https://www.linkedin.com/in/alexrivera"),
            ("Linkedin profile", "url", "en", "https://www.linkedin.com/in/alexrivera"),
            ("Linkedin", "text", "en", "https://www.linkedin.com/in/alexrivera"),
            ("Your LinkedIn", "text", "en", "https://www.linkedin.com/in/alexrivera"),
            ("GitHub", "text", "en", "https://github.com/alexrivera"),
            ("Github Profile", "text", "en", "https://github.com/alexrivera"),
            ("Personal website", "url", "en", "https://alexrivera.example"),
            ("Country of residence", "text", "en", "Argentina"),
            ("In which country do you reside?", "text", "en", "Argentina"),
        ]
        for label, kind, lang, expected in cases:
            with self.subTest(label=label):
                p = plan([field(kind, label)], lang=lang)
                self.assertEqual([v for _, v in p.fills], [expected])
                self.assertEqual(p.unknown_required, [])

    def test_passport_country_and_nationality_are_not_identity(self) -> None:
        for label in ("Passport Country", "Nationality", "Country of citizenship", "Country"):
            with self.subTest(label=label):
                f = field("text", label)
                p = plan([f])
                self.assertEqual((p.fills, p.unknown_required), ([], [f]))

    def test_country_of_residence_needs_a_text_control(self) -> None:
        text = field("text", "Current country of residence*", id="t")
        combo = field("combobox", "Current country of residence*", id="c")
        p = plan([text, combo])
        self.assertEqual(filled(p), {"t": "Argentina"})
        self.assertEqual(p.unknown_required, [combo])

    def test_linkedin_and_github_rules_do_not_fill_unrelated_questions(self) -> None:
        for label in ("Have you ever worked at LinkedIn?", "How did you hear about us? (LinkedIn, GitHub, other)",
                      "Do you have a GitHub account? Why not?"):
            with self.subTest(label=label):
                f = field("text", label)
                p = plan([f])
                self.assertEqual((p.fills, p.unknown_required), ([], [f]))

    def test_invisible_required_field_is_unknown_and_invisible_optional_is_ignored(self) -> None:
        consent = field("checkbox", "I consent to data processing", id="consent", visible=False)
        mystery = field("text", "Mystery", required=False, id="mystery", visible=False)
        p = plan([consent, mystery])
        self.assertEqual((p.fills, p.uploads, p.unknown_required), ([], [], [consent]))

    def test_invisible_required_field_is_still_filled_when_a_rule_applies(self) -> None:
        f = field("text", "First Name", visible=False)
        self.assertEqual(plan([f]).fills, [(f, "Alex")])

    def test_invisible_required_unlabeled_field_is_dropped_but_a_visible_one_is_a_question(self) -> None:
        honeypot = field("text", "", id="hp_id", name="hp_name", visible=False)
        self.assertEqual(plan([honeypot]).unknown_required, [])
        visible = field("text", "", id="v_id", name="v_name", visible=True)
        self.assertEqual(plan([visible]).unknown_required, [visible])

    def test_captcha_token_fields_are_always_ignored(self) -> None:
        g = field("textarea", "", id="g-recaptcha-response-100000", name="g-recaptcha-response")
        h = field("textarea", "", id="h-captcha-response-1", name="h-captcha-response")
        p = plan([g, h], [answer("")])
        self.assertEqual((p.fills, p.uploads, p.unknown_required), ([], [], []))

    def test_unknown_optional_is_left_empty_and_unknown_required_keeps_order(self) -> None:
        optional = field("text", "Pronouns", required=False, id="o")
        a, b = field("select", "Pick one", id="a"), field("checkbox", "I agree", id="b")
        p = plan([a, optional, b])
        self.assertEqual((p.fills, p.unknown_required), ([], [a, b]))


class Uploads(unittest.TestCase):
    def test_resume_by_id_or_label_and_cover_letter_ignored(self) -> None:
        resume = field("file", "Attach", id="resume", name="", required=False)
        cv = field("file", "Upload your CV", id="up1", name="", required=True)
        cover = field("file", "Attach", id="cover_letter", name="", required=True)
        p = plan([cover, resume, cv])
        self.assertEqual([(f.id, path) for f, path in p.uploads], [("resume", S.cv_path("en"))])
        self.assertEqual(p.unknown_required, [cv])

    def test_other_required_file_is_unknown(self) -> None:
        transcript = field("file", "Academic transcript", id="transcript", required=True)
        self.assertEqual(plan([transcript]).unknown_required, [transcript])

    def test_hidden_resume_file_still_uploads(self) -> None:
        resume = field("file", "Attach", id="resume", name="", required=False, visible=False)
        self.assertEqual([(f, path) for f, path in plan([resume]).uploads], [(resume, S.cv_path("en"))])

    def test_required_cover_letter_file_sets_flag_and_is_neither_uploaded_nor_unknown(self) -> None:
        cover = field("file", "Attach", id="cover_letter", name="", required=True)
        p = plan([cover])
        self.assertEqual((p.cover_letter_required, p.uploads, p.unknown_required), (True, [], []))
        labelled = field("file", "Cover Letter*", id="q1", name="q1", required=True)
        self.assertTrue(plan([labelled]).cover_letter_required)

    def test_optional_cover_letter_file_is_ignored(self) -> None:
        cover = field("file", "Attach", id="cover_letter", name="", required=False)
        p = plan([cover])
        self.assertEqual((p.cover_letter_required, p.uploads, p.unknown_required), (False, [], []))


class Answers(unittest.TestCase):
    def test_full_label_pattern_fills(self) -> None:
        f = field("text", "Passport Country")
        p = plan([f], [answer("passport country")])
        self.assertEqual(p.fills, [(f, "Argentina")])
        self.assertEqual(p.unknown_required, [])

    def test_partial_word_pattern_does_not_fill(self) -> None:
        f = field("text", "Passport Country")
        p = plan([f], [answer("country")])
        self.assertEqual((p.fills, p.unknown_required), ([], [f]))

    def test_whole_word_prefix_fills(self) -> None:
        f = field("text", "Passport Country of issue?")
        self.assertEqual(plan([f], [answer("passport country")]).fills, [(f, "Argentina")])
        g = field("text", "Passport Countryside")
        self.assertEqual(plan([g], [answer("passport country")]).fills, [])

    def test_pattern_is_normalized(self) -> None:
        f = field("text", "Passport Country*")
        self.assertEqual(plan([f], [answer("  Passport   COUNTRY ")]).fills, [(f, "Argentina")])

    def test_exact_beats_prefix(self) -> None:
        f = field("text", "Preferred pronouns")
        p = plan([f], [answer("preferred", "A"), answer("preferred pronouns", "B")])
        self.assertEqual(p.fills, [(f, "B")])

    def test_textarea_with_saved_answer_is_filled(self) -> None:
        f = field("textarea", "Why do you want to work here?")
        self.assertEqual(plan([f], [answer("why do you want to work here", "Because.")]).fills, [(f, "Because.")])

    def test_unsupported_control_with_saved_answer_stays_unknown(self) -> None:
        combo = field("combobox", "Passport Country")
        p = plan([combo], [answer("passport country")])
        self.assertEqual((p.fills, p.unknown_required), ([], [combo]))

    def test_identity_beats_answers(self) -> None:
        f = field("text", "First Name")
        self.assertEqual(plan([f], [answer("first name", "Other")]).fills, [(f, "Alex")])

    def test_blank_pattern_or_answer_never_matches(self) -> None:
        f = field("text", "", id="odd", name="")
        g = field("text", "Pronouns")
        p = plan([f, g], [answer(""), answer("pronouns", "  ")])
        self.assertEqual((p.fills, p.unknown_required), ([], [f, g]))


class Decision(unittest.TestCase):
    def test_answer_fills_the_only_unknown_required(self) -> None:
        f = field("text", "Passport Country")
        p = plan([f], decision="answer: Argentina")
        self.assertEqual((p.fills, p.unknown_required), ([(f, "Argentina")], []))

    def test_two_unknowns_fill_none(self) -> None:
        a, b = field("text", "Passport Country", id="a"), field("text", "Nationality", id="b")
        p = plan([a, b], decision="answer: Argentina")
        self.assertEqual((p.fills, p.unknown_required), ([], [a, b]))

    def test_send_as_is_changes_nothing(self) -> None:
        f = field("text", "Passport Country")
        p = plan([f], decision="send as is")
        self.assertEqual((p.fills, p.unknown_required), ([], [f]))

    def test_empty_answer_changes_nothing(self) -> None:
        f = field("text", "Passport Country")
        self.assertEqual(plan([f], decision="answer:   ").unknown_required, [f])

    def test_unsupported_single_unknown_stays_unknown(self) -> None:
        combo = field("combobox", "Are you a citizen?")
        p = plan([combo], decision="answer: yes")
        self.assertEqual((p.fills, p.unknown_required), ([], [combo]))

    def test_unknown_resolved_by_answers_row_does_not_count(self) -> None:
        a, b = field("text", "Passport Country", id="a"), field("text", "Nationality", id="b")
        p = plan([a, b], [answer("passport country")], decision="answer: Argentine")
        self.assertEqual(p.fills, [(a, "Argentina"), (b, "Argentine")])
        self.assertEqual(p.unknown_required, [])


if __name__ == "__main__":
    unittest.main()
