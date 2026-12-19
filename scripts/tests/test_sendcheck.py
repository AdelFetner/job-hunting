"""sendcheck.py: closed and eligibility checks with no model and no network. One test per row of the plan table."""
from __future__ import annotations

import unittest

from support import SCRIPTS  # noqa: F401  (puts scripts/ on sys.path)

import sendcheck as C


def row(location: str = "Remote", modality: str = "remote") -> dict[str, str]:
    return {"location": location, "modality": modality}


class ClosedAndRestricted(unittest.TestCase):
    def test_closed_english(self):
        v = C.check_posting(row(), "This position is no longer accepting applications")
        self.assertEqual((v.action, v.reason), ("ignore", "closed"))

    def test_closed_spanish(self):
        v = C.check_posting(row(), "La posición ya no está disponible")
        self.assertEqual((v.action, v.reason), ("ignore", "closed"))

    def test_restriction_in_location(self):
        for location in ("US only", "UK only", "Must be based in the US", "Candidates must reside in the United States"):
            with self.subTest(location=location):
                v = C.check_posting(row(location), "Build things")
                self.assertEqual((v.action, v.reason), ("ignore", "explicit restriction"))

    def test_restriction_in_location_wins_over_the_queue_causes(self):
        v = C.check_posting(row("US only"), "core hours overlap with EST and you must be authorized to work")
        self.assertEqual((v.action, v.reason), ("ignore", "explicit restriction"))

    def test_closed_wins_over_restriction(self):
        v = C.check_posting(row("US only"), "This position is no longer accepting applications")
        self.assertEqual(v.reason, "closed")


class EligibilityCauses(unittest.TestCase):
    def queue(self, r, text, cause):
        v = C.check_posting(r, text)
        self.assertEqual((v.action, v.reason), ("queue", "eligibility unclear"))
        self.assertTrue(v.detail.startswith(cause), v.detail)
        return v

    def test_unsupported_country(self):
        v = self.queue(row("Brazil, Mexico, Colombia"), "Join our team", "possible unsupported country")
        self.assertEqual(v.detail, "possible unsupported country")

    def test_unsupported_region_emea(self):
        v = self.queue(row("EMEA"), "Join our team", "possible unsupported region")
        self.assertEqual(v.detail, "possible unsupported region")

    def test_unsupported_region_remote_us(self):
        v = self.queue(row("Remote (US)"), "Join our team", "possible unsupported region")
        self.assertEqual(v.detail, "possible unsupported region")

    def test_timezone_overlap(self):
        v = self.queue(row(), "core hours overlap with EST", "timezone overlap required")
        self.assertEqual(v.detail, "timezone overlap required")

    def test_work_authorization(self):
        v = self.queue(row(), "must be authorized to work", "work authorization unclear")
        self.assertEqual(v.detail, "work authorization unclear")

    def test_work_authorization_dropped_when_argentina_named(self):
        v = C.check_posting(row("Argentina - Remote"), "must be authorized to work in Argentina")
        self.assertEqual(v.action, "ok")

    def test_payroll_or_entity(self):
        v = self.queue(row(), "we can only hire through our local entity", "payroll or entity country")
        self.assertEqual(v.detail, "payroll or entity country")

    def test_hybrid_outside_argentina(self):
        v = self.queue(row("Madrid", "hybrid"), "Join our team", "onsite or hybrid outside Argentina")
        self.assertEqual(v.detail, "onsite or hybrid outside Argentina")

    def test_location_not_stated(self):
        v = self.queue(row("", ""), "Join our team", "location not stated")
        self.assertEqual(v.detail, "location not stated")

    def test_empty_location_with_remote_text_is_ok(self):
        self.assertEqual(C.check_posting(row("", ""), "This is a remote role").action, "ok")

    def test_first_cause_wins_and_others_listed(self):
        v = self.queue(row("EMEA"), "core hours overlap with CET and must be authorized to work",
                       "possible unsupported region")
        self.assertEqual(v.detail,
                         "possible unsupported region; also: timezone overlap required, work authorization unclear")

    def test_causes_constant(self):
        self.assertEqual(C.CAUSES, (
            "possible unsupported country", "possible unsupported region", "timezone overlap required",
            "work authorization unclear", "payroll or entity country", "onsite or hybrid outside Argentina",
            "location not stated"))
        self.assertEqual(len(C.CAUSES), 7)


class PageTextEligibility(unittest.TestCase):
    """What the page text says about nationality, authorization, visas, clearance or residency is never a verdict:
    it queues with `work authorization unclear` for a person to decide, and it never passes as ok either."""

    QUEUED = {
        "citizenship": (
            "Must be a US citizen", "U.S. citizenship is required", "US citizens only", "US residents only",
            "US persons only", "Candidates must hold British citizenship", "Must be a citizen of the United States",
            "Citizenship is required", "Preference will be given to us citizens.", "Applicants must be American.",
            "Indian nationals only", "Must be a national of the United States.", "Must be a U.S. or Mexican citizen",
        ),
        "only": ("United States only", "US only, no exceptions", "Remote, us only", "Canada only", "EU only"),
        "work authorization": (
            "Applicants must be authorized to work in the United States", "Work authorization is required",
            "You need the right to work in the UK", "Must hold a valid work permit",
            "Must be legally allowed to work", "Must be eligible to work in the EU",
            "Must be legally eligible for employment in the US.", "Must be able to work legally in the US.",
        ),
        "visa and sponsorship": (
            "Visa sponsorship is not available", "We cannot offer sponsorship", "No H-1B transfers",
            "Employment visa required", "Green card holders only", "Permanent residents or citizens",
            "Must hold a valid visa.", "No visa needed", "Please note we do not sponsor.", "Sponsor: none",
            "EAD or OPT holders are welcome to apply.", "Must hold a valid US passport.", "Visa: not provided",
        ),
        "clearance": (
            "Security clearance required", "Active TS/SCI clearance", "An active Secret clearance",
            "Subject to export controls", "ITAR restrictions apply", "Must be able to obtain a Public Trust.",
            "Clearance: Secret or above", "Polygraph required",
        ),
        "residency": (
            "Candidates must reside in the United States", "Must be located in Canada", "You must live in Mexico",
            "Candidates based in the US", "US-based candidates", "Must be US-based", "Must be based in Europe",
            "Residency requirements apply",
            "Open to Argentina, but candidates must reside in the US.",
            "We are looking for US-based developers.", "This is a US-based job.", "US-based roles only",
        ),
        "hiring statements": (
            "Remote within the United States.", "Remote (United States)", "Location: Remote (US)",
            "Candidates outside the US will not be considered.", "We only hire in the United States.",
            "We are hiring in the US.", "Must be in the US.", "Residency in the United States is required.",
            "Must have a US address.", "Hiring in: United States, Canada", "Candidates must be UK-based.",
            "We are only hiring in Canada.", "We can only consider candidates from the European Union.",
            "Relocation to the US is required.", "This position is restricted to candidates in the United States.",
        ),
        "able, allowed or permitted to work": (
            "Must be able to work in the US.", "Must be able to work in the United States.",
            "Applicants must be able to work in the U.S.", "Ability to work in the U.S. is required.",
            "Candidates must be able to work in the United States.", "Able to work in the US without restrictions",
            "Must be able to legally work in the US", "Must be able to lawfully work in the U.S.",
            "Must be allowed to work in the US", "Must be legally permitted to be employed in the US",
            "You must be lawfully permitted to be employed in the US.",
            "EEO: race, color, national origin, citizenship status, veteran status. All applicants must be able to work in the U.S.",
        ),
        "remote anywhere or across the US": (
            "Remote anywhere in the US", "Remote (anywhere in the U.S.)", "Remote, anywhere in the United States",
            "Remote across the United States", "Remote throughout the US",
            "Remote (within the continental United States)", "100% Remote within the contiguous U.S.",
            "Fully remote, based anywhere in the USA", "Open to candidates in the 48 contiguous states.",
            "Open to candidates in the lower 48 states.",
        ),
        "US applicants, non-US, residency required, USC": (
            "US applicants only", "US candidates only", "U.S. applicants only", "US employees only", "US talent only",
            "US workers only", "Non-US candidates will not be considered.", "Non-US applicants will not be considered",
            "non-U.S. candidates are not eligible", "US residency required", "U.S. residency is required",
            "US residence required", "GC or USC only", "USC only", "USC/GC",
        ),
        "spacing, wrapping and entities": (
            "Must be a U.S.\u00a0citizen", "Must be a U.S.  citizen", "Must be a U.S.\tcitizen", "U.S.\npersons only",
            "Must be a US\ncitizen", "We do not sponsor\nvisas", "United\nStates only", "Must be a U.S.&nbsp;citizen",
            "Candidates must be physically located in the United\nStates.", "Visa\u200b sponsorship is not available",
            "Must be a \uff35.\uff33. citizen",
            # real Wellfound text: no separator between the label and its value
            "Hires remotely inUnited States\n\nVisa SponsorshipNot Available\n\nRelocationAllowed",
        ),
        "capitals and lowercase": (
            "MUST BE A US CITIZEN", "VISA SPONSORSHIP IS NOT AVAILABLE", "must be authorized to work in the us",
            "us persons only",
        ),
        "Spanish": (
            "Debe residir en EE.UU.", "Ciudadania estadounidense requerida", "No ofrecemos patrocinio de visa",
            "Debe contar con autorizacion para trabajar en Estados Unidos", "Solo residentes en Mexico",
            "Es indispensable contar con permiso de trabajo vigente", "Solo para ciudadanos estadounidenses",
            "No patrocinamos visas", "Debes estar ubicado en Estados Unidos", "Se requiere residencia en Espa\u00f1a.",
        ),
    }
    QUEUE = ("queue", "eligibility unclear", "work authorization unclear")

    def verdict(self, text, location="Remote"):
        v = C.check_posting(row(location), text)
        return v.action, v.reason, v.detail

    def test_every_trigger_queues_and_never_ignores(self):
        for family, texts in self.QUEUED.items():
            for text in texts:
                with self.subTest(family=family, text=text):
                    self.assertEqual(self.verdict(text), self.QUEUE)

    def test_negation_does_not_clear_a_mention(self):
        # "not required" and "we do not provide" read alike to a regex and mean opposite things
        for text in ("Visa sponsorship is not required", "No US citizenship required",
                     "US citizenship isn't required for this role.", "We do not provide visa assistance",
                     "You are not required to live in the US", "You don't need to live in the US"):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text), self.QUEUE)

    def test_a_place_the_posting_opens_to_in_the_same_sentence_clears_a_requirement_without_destination(self):
        for text in ("Candidates must reside in Argentina", "You must be authorized to work in Latin America",
                     "Must be located in LATAM", "Candidates must be located in Argentina or Brazil"):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text)[0], "ok")

    def test_authorized_to_work_in_your_country_of_residence_is_ok_when_the_location_names_latam(self):
        self.assertEqual(self.verdict("You must be authorized to work in your country of residence", "LATAM")[0], "ok")

    def test_an_open_place_elsewhere_does_not_clear_a_requirement(self):
        for text in ("Open to Argentina. Must reside in the US.",
                     "Candidates in LATAM must hold a US work permit.",
                     "Must be authorized to work in the US to serve our global customers.",
                     "Must reside in the U.S. We are open to Latin America.",
                     "US citizens only, hiring across Latin America",
                     "Open to LATAM candidates, but you must be a US citizen",
                     "Must be authorized to work in the US, even if you live in Argentina",
                     "Must reside in the US, we cannot hire from Latin America",
                     "Must live in the US and speak Spanish to support our Latin America customers.",
                     "Relocation to the US is required; remote candidates in Argentina will not be considered."):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text), self.QUEUE)

    def test_form_questions_are_left_to_the_form_planner(self):
        for text in ("Are you a US citizen?", "Are you a U.S. citizen?*", "Are you a US citizen or permanent resident?",
                     "Do you now or in the future require visa sponsorship?",
                     "Do you require sponsorship to work in the U.S.?",
                     "Will you require sponsorship for employment visa status (e.g. H-1B visa status)?",
                     "Do you have an active security clearance?\nSelect...", "Do you need to live in the US?*",
                     "Are you legally authorized to work in the United States?*", "Are you eligible to work in the US?",
                     "Back to jobs\nApply\n\nFirst Name*\nAre you a US citizen?*\nResume/CV*"):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text)[0], "ok")

    def test_a_question_does_not_hide_a_statement_next_to_it(self):
        for text in ("Are you a US citizen?*\nCandidates must reside in the United States.",
                     "Are you a US citizen? Candidates must be US citizens.",
                     "Are you a US citizen? We are hiring.",
                     "Are you a US citizen with an active TS/SCI clearance? Join our team!",
                     "Looking for a role where you must be a US citizen? Apply now.",
                     "Have you ever wanted to work for the government? Must be a US citizen?",
                     "Looking for US-based engineers? Visa sponsorship is not available?"):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text), self.QUEUE)

    def test_the_pronoun_us_is_not_the_country(self):
        for text in ("Contact us only through the portal", "Email us only at the address below",
                     "Tell us about yourself. Join us in Argentina.", "Why us? We build with TypeScript and React.",
                     "CONTACT US ONLY THROUGH THE FORM", "Give us only your best work."):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text)[0], "ok")

    def test_text_that_states_no_requirement_is_ok(self):
        for text in ("We do not discriminate on the basis of race, national origin, citizenship status or veteran status.",
                     "Join Visa, the global payments leader. American Express is a client. We sponsor open source.",
                     "Headquartered in the United States, we hire across the Americas.",
                     "Decisions must be based on data. Features should be based on user research.",
                     "You must live and breathe testing.", "Our US customers expect fast response times.",
                     "Debes residir en Argentina.", "Solo residentes en Argentina.",
                     "Empresa con sede en Estados Unidos y equipo remoto en Latinoam\u00e9rica.",
                     "We serve customers across the United States.", "We have offices across the US and Europe.",
                     "Our GC is great at contracts.", "Our engineers work in teams across Latin America."):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text)[0], "ok")

    def test_a_company_that_describes_itself_as_us_based_is_ok(self):
        # a US company hiring in LATAM says this; a restriction on the candidate has its own words (see QUEUED)
        for text in ("LumiMeds is a fast-growing U.S.-based telehealth startup focused on weight management.",
                     "We are a US-based company with a distributed team.",
                     "We're based in the US and hire across Latin America."):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(text)[0], "ok")

    def test_a_clean_remote_latam_posting_is_ok(self):
        text = ("We are looking for a Senior Full-Stack Engineer to join our team. You will work with TypeScript and "
                "React and build the product for our customers. We are a remote team in Latin America.")
        for location in ("Remote LATAM", "Argentina - Remote", "Remote"):
            with self.subTest(location=location):
                self.assertEqual(self.verdict(text, location), ("ok", "", ""))

    def test_a_mention_is_listed_after_the_location_cause(self):
        v = C.check_posting(row("EMEA"), "Candidates must reside in the United States")
        self.assertEqual((v.action, v.reason, v.detail),
                         ("queue", "eligibility unclear", "possible unsupported region; also: work authorization unclear"))


class LocationScope(unittest.TestCase):
    def test_americas_location_is_unsupported_region(self):
        for location in ("Americas", "americas", "Remote Americas", "Remote (Americas)"):
            with self.subTest(location=location):
                v = C.check_posting(row(location), "Join our team")
                self.assertEqual((v.action, v.reason), ("queue", "eligibility unclear"))
                self.assertTrue(v.detail.startswith("possible unsupported region"), v.detail)

    def test_open_regions_unchanged(self):
        for location in ("Argentina", "LATAM", "Latin America", "South America", "Worldwide"):
            with self.subTest(location=location):
                self.assertEqual(C.check_posting(row(location), "Join our team").action, "ok")


class ClosedPostings(unittest.TestCase):
    """ignore is final: a sentence that merely contains closed words must not end a row."""

    NOT_CLOSED = (
        "We are no longer accepting applications from recruiters or agencies",
        "We are no longer accepting unsolicited resumes from agencies",
        "We are no longer accepting applications via agencies",
    )
    CLOSED = (
        "This position is no longer accepting applications",
        "This job is no longer accepting new applications",
        "We are no longer accepting candidates",
        "This role is no longer open",
        "The position has been filled",
    )

    def test_a_sentence_about_agencies_is_not_a_closed_posting(self):
        for text in self.NOT_CLOSED:
            with self.subTest(text=text):
                self.assertEqual(C.check_posting(row("Remote"), text).action, "ok")

    def test_closed_postings_are_ignored(self):
        for text in self.CLOSED:
            with self.subTest(text=text):
                v = C.check_posting(row("Remote"), text)
                self.assertEqual((v.action, v.reason), ("ignore", "closed"))

    def test_closed_wins_over_a_page_text_mention(self):
        v = C.check_posting(row("Remote"), "US citizens only. This position is no longer accepting applications")
        self.assertEqual((v.action, v.reason), ("ignore", "closed"))

    def test_a_visa_or_region_sentence_with_no_longer_is_not_a_closing(self):
        # a page text mention is for a person to resolve: it never ends the row
        for text in ("Visa sponsorship is no longer available.", "H-1B sponsorship is no longer available.",
                     "We are no longer accepting applications outside of the US.",
                     "Remote work is no longer available outside the United States."):
            with self.subTest(text=text):
                v = C.check_posting(row("Remote"), text)
                self.assertEqual((v.action, v.reason), ("queue", "eligibility unclear"))


class Ok(unittest.TestCase):
    def ok(self, r, text="Join our team"):
        v = C.check_posting(r, text)
        self.assertEqual(v.action, "ok", v)

    def test_argentina_remote(self):
        self.ok(row("Argentina - Remote"))

    def test_latam(self):
        self.ok(row("LATAM"))

    def test_remote_alone(self):
        self.ok(row("Remote"))

    def test_worldwide(self):
        self.ok(row("Worldwide"))

    def test_hybrid_buenos_aires(self):
        self.ok(row("Buenos Aires", "hybrid"))


if __name__ == "__main__":
    unittest.main()
