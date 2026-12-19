"""sendresolve.py: from the row URL to the real posting. A fake fetch plays the network, no real requests."""
from __future__ import annotations

import unittest
from pathlib import Path

from support import SCRIPTS, tmpdir

import sendresolve as R

FIXTURE = (SCRIPTS / "tests" / "fixtures" / "speedrun-apply-at.html").read_bytes()
SPEEDRUN_URL = "https://speedrun-talent-network.com/jobs/protege-founding-engineer"
PROTEGE_KEY = "ashby:protege:24f1880c-d28b-402c-817b-96cb44fbad33"


def no_fetch(url, *args, **kwargs):
    raise AssertionError(f"fetch must not be called: {url}")


def page(body: bytes):
    calls: list[str] = []

    def fetch(url, *args, **kwargs):
        calls.append(url)
        return {"status": 200, "final_url": url, "content_type": "text/html", "body": body, "truncated": False}

    fetch.calls = calls
    return fetch


def anchor_page(href: str) -> bytes:
    return f'<html><body><a href="{href}">Apply at Somewhere</a></body></html>'.encode()


class ClassifyUrl(unittest.TestCase):
    def test_greenhouse_old_host_normalizes_to_job_boards(self) -> None:
        self.assertEqual(R.classify_url("https://boards.greenhouse.io/nortal/jobs/5271663007"),
                         R.Posting("greenhouse", "https://job-boards.greenhouse.io/nortal/jobs/5271663007",
                                   "greenhouse:nortal:5271663007", "direct"))

    def test_greenhouse_key_is_lowercase_and_ignores_query_and_fragment(self) -> None:
        posting = R.classify_url("https://job-boards.greenhouse.io/GitLab/jobs/8940982002/?gh_src=x#a")
        self.assertEqual(posting.key, "greenhouse:gitlab:8940982002")
        self.assertEqual(posting.apply_url, "https://job-boards.greenhouse.io/gitlab/jobs/8940982002")

    def test_both_greenhouse_hosts_share_one_key(self) -> None:
        a = R.classify_url("https://boards.greenhouse.io/acme/jobs/7")
        b = R.classify_url("https://job-boards.greenhouse.io/acme/jobs/7")
        self.assertEqual(a.key, b.key)

    def test_ashby_gets_application_suffix_and_lowercase_key(self) -> None:
        posting = R.classify_url("https://jobs.ashbyhq.com/canals/8E5EB0BB-663D-4A9C-A379-2BD9BE55370D")
        self.assertEqual(posting.ats, "ashby")
        self.assertEqual(posting.via, "direct")
        self.assertTrue(posting.apply_url.endswith("/application"))
        self.assertEqual(posting.key, "ashby:canals:8e5eb0bb-663d-4a9c-a379-2bd9be55370d")

    def test_ashby_with_application_suffix_is_the_same_posting(self) -> None:
        bare = R.classify_url("https://jobs.ashbyhq.com/canals/8E5EB0BB-663D-4A9C-A379-2BD9BE55370D")
        full = R.classify_url("https://jobs.ashbyhq.com/canals/8E5EB0BB-663D-4A9C-A379-2BD9BE55370D/application")
        self.assertEqual(bare.key, full.key)
        self.assertEqual(bare.apply_url, full.apply_url)

    def test_unsupported_greenhouse_region_host_is_none(self) -> None:
        self.assertIsNone(R.classify_url("https://job-boards.eu.greenhouse.io/x/jobs/1"))

    def test_other_hosts_are_none(self) -> None:
        self.assertIsNone(R.classify_url("https://example.com/jobs/1"))

    def test_lookalike_host_is_none(self) -> None:
        self.assertIsNone(R.classify_url("https://boards.greenhouse.io.evil.example/x/jobs/1"))
        self.assertIsNone(R.classify_url("https://evil.example/https://jobs.ashbyhq.com/canals/8E5EB0BB-663D-4A9C-A379-2BD9BE55370D"))


class Resolve(unittest.TestCase):
    def test_direct_url_needs_no_fetch(self) -> None:
        posting = R.resolve("https://boards.greenhouse.io/nortal/jobs/5271663007", fetch=no_fetch)
        self.assertEqual(posting.key, "greenhouse:nortal:5271663007")
        self.assertEqual(posting.via, "direct")

    def test_speedrun_page_resolves_through_its_apply_anchor(self) -> None:
        fetch = page(FIXTURE)
        posting = R.resolve(SPEEDRUN_URL, fetch=fetch)
        self.assertEqual(posting.via, "speedrun")
        self.assertEqual(posting.ats, "ashby")
        self.assertEqual(posting.key, PROTEGE_KEY)
        self.assertEqual(posting.apply_url,
                         "https://jobs.ashbyhq.com/protege/24f1880c-d28b-402c-817b-96cb44fbad33/application")
        self.assertEqual(fetch.calls, [SPEEDRUN_URL])

    def test_speedrun_anchor_with_html_entities_and_relative_url(self) -> None:
        body = anchor_page("https://boards.greenhouse.io/acme/jobs/42?gh_src=a&amp;x=1")
        self.assertEqual(R.resolve(SPEEDRUN_URL, fetch=page(body)).key, "greenhouse:acme:42")

    def test_speedrun_anchor_to_unknown_host_is_unknown_ats_without_second_fetch(self) -> None:
        fetch = page(anchor_page("https://evil.example/x"))
        with self.assertRaises(R.Unresolved) as ctx:
            R.resolve(SPEEDRUN_URL, fetch=fetch)
        self.assertEqual(ctx.exception.reason, "unknown ATS")
        self.assertEqual(fetch.calls, [SPEEDRUN_URL])

    def test_speedrun_anchor_to_platform_host_is_platform_account(self) -> None:
        fetch = page(anchor_page("https://www.workatastartup.com/jobs/123"))
        with self.assertRaises(R.Unresolved) as ctx:
            R.resolve(SPEEDRUN_URL, fetch=fetch)
        self.assertEqual(ctx.exception.reason, "platform account")
        self.assertEqual(fetch.calls, [SPEEDRUN_URL])

    def test_speedrun_page_without_anchor_is_unknown_ats(self) -> None:
        with self.assertRaises(R.Unresolved) as ctx:
            R.resolve(SPEEDRUN_URL, fetch=page(b"<html><body>closed</body></html>"))
        self.assertEqual(ctx.exception.reason, "unknown ATS")
        self.assertTrue(ctx.exception.detail)

    def test_speedrun_http_error_is_unknown_ats(self) -> None:
        def fetch(url, *args, **kwargs):
            return {"status": 404, "final_url": url, "content_type": "text/html", "body": FIXTURE, "truncated": False}
        with self.assertRaises(R.Unresolved) as ctx:
            R.resolve(SPEEDRUN_URL, fetch=fetch)
        self.assertEqual(ctx.exception.reason, "unknown ATS")

    def test_speedrun_fetch_failure_is_unknown_ats(self) -> None:
        def fetch(url, *args, **kwargs):
            raise OSError("network down")
        with self.assertRaises(R.Unresolved) as ctx:
            R.resolve(SPEEDRUN_URL, fetch=fetch)
        self.assertEqual(ctx.exception.reason, "unknown ATS")
        self.assertIn("network down", ctx.exception.detail)

    def test_platform_hosts_are_platform_account_without_fetch(self) -> None:
        for url in ("https://wellfound.com/jobs/1-x", "https://www.wellfound.com/jobs/1-x",
                    "https://getonbrd.com/jobs/programming/x-1", "https://www.getonbrd.com/jobs/x",
                    "https://www.workatastartup.com/jobs/1"):
            with self.subTest(url=url), self.assertRaises(R.Unresolved) as ctx:
                R.resolve(url, fetch=no_fetch)
            self.assertEqual(ctx.exception.reason, "platform account")

    def test_other_hosts_are_unknown_ats_without_fetch(self) -> None:
        for url in ("https://jobicy.com/jobs/1-x", "https://himalayas.app/companies/a/jobs/b",
                    "https://weworkremotely.com/remote-jobs/x", "https://remotive.com/remote-jobs/x",
                    "https://news.ycombinator.com/item?id=1", "https://example.com/jobs/1",
                    "https://job-boards.eu.greenhouse.io/x/jobs/1"):
            with self.subTest(url=url), self.assertRaises(R.Unresolved) as ctx:
                R.resolve(url, fetch=no_fetch)
            self.assertEqual(ctx.exception.reason, "unknown ATS")
            self.assertIn("no adapter for", ctx.exception.detail)

    def test_lookalike_platform_host_is_unknown_ats(self) -> None:
        with self.assertRaises(R.Unresolved) as ctx:
            R.resolve("https://wellfound.com.evil.example/jobs/1", fetch=no_fetch)
        self.assertEqual(ctx.exception.reason, "unknown ATS")


class ResolvedIndex(unittest.TestCase):
    def test_add_persists_and_reloads_from_disk(self) -> None:
        with tmpdir() as tmp:
            path = Path(tmp) / "send" / "resolved.json"
            index = R.ResolvedIndex(path)
            self.assertIsNone(index.lookup("greenhouse:nortal:1"))
            index.add("job-1", "greenhouse:nortal:1")
            self.assertEqual(index.lookup("greenhouse:nortal:1"), "job-1")
            again = R.ResolvedIndex(path)
            self.assertEqual(again.lookup("greenhouse:nortal:1"), "job-1")
            self.assertIsNone(again.lookup("greenhouse:nortal:2"))

    def test_first_registered_row_keeps_the_key(self) -> None:
        with tmpdir() as tmp:
            index = R.ResolvedIndex(Path(tmp) / "resolved.json")
            index.add("job-1", "ashby:a:1")
            index.add("job-2", "ashby:a:1")
            self.assertEqual(R.ResolvedIndex(Path(tmp) / "resolved.json").lookup("ashby:a:1"), "job-1")

    def test_corrupt_file_raises_instead_of_forgetting_sends(self) -> None:
        with tmpdir() as tmp:
            path = Path(tmp) / "resolved.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                R.ResolvedIndex(path)


if __name__ == "__main__":
    unittest.main()
