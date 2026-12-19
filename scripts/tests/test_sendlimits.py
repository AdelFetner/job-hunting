"""sendlimits.py: per host pacing, hourly cap, 24h pause and the general breaker. Injected clock and rng, temp state."""
from __future__ import annotations

import math
import random
import tempfile
import unittest
from pathlib import Path

from support import SCRIPTS  # noqa: F401  (puts scripts/ on sys.path)

import sendlimits as L


class FakeClock:
    def __init__(self, now: float = 1_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "send" / "limits.json"
        self.clock = FakeClock()

    def limiter(self, **kwargs) -> L.Limiter:
        return L.Limiter(self.path, clock=self.clock, rng=random.Random(7), **kwargs)


class Pacing(Base):
    def test_gap_between_visits_to_same_host(self):
        lim = self.limiter()
        self.assertEqual(lim.visit_wait("boards.greenhouse.io"), 0)
        lim.record_visit("boards.greenhouse.io")
        wait = lim.visit_wait("boards.greenhouse.io")
        self.assertGreaterEqual(wait, 45 * 0.7)
        self.assertLessEqual(wait, 45 * 1.3)
        self.assertEqual(lim.visit_wait("jobs.ashbyhq.com"), 0)

    def test_gap_is_fixed_at_record_time_and_counts_down(self):
        lim = self.limiter()
        lim.record_visit("h")
        first = lim.visit_wait("h")
        self.assertEqual(lim.visit_wait("h"), first)
        self.clock.now += 10
        self.assertAlmostEqual(lim.visit_wait("h"), first - 10)
        self.clock.now += 100
        self.assertEqual(lim.visit_wait("h"), 0)

    def test_gap_uses_both_ends_of_the_jitter_range(self):
        class Rng:
            def __init__(self, value):
                self.value = value

            def uniform(self, a, b):
                return a if self.value == "lo" else b

        for value, expected in (("lo", 45 * 0.7), ("hi", 45 * 1.3)):
            lim = L.Limiter(self.path, clock=self.clock, rng=Rng(value))
            lim.record_visit("h")
            self.assertAlmostEqual(lim.visit_wait("h"), expected)
            self.path.unlink()


class HourlyCap(Base):
    def test_sixth_send_allowed_seventh_blocked_then_window_slides(self):
        lim = self.limiter()
        for _ in range(6):
            self.assertTrue(lim.send_allowed("h"))
            lim.record_send("h")
        self.assertFalse(lim.send_allowed("h"))
        self.assertTrue(lim.send_allowed("other"))
        self.clock.now += 3601
        self.assertTrue(lim.send_allowed("h"))

    def test_only_old_sends_leave_the_window(self):
        lim = self.limiter()
        for _ in range(3):
            lim.record_send("h")
        self.clock.now += 3000
        for _ in range(3):
            lim.record_send("h")
        self.assertFalse(lim.send_allowed("h"))
        self.clock.now += 700
        self.assertTrue(lim.send_allowed("h"))
        for _ in range(3):
            lim.record_send("h")
        self.assertFalse(lim.send_allowed("h"))

    def test_custom_cap(self):
        lim = self.limiter(per_hour=2)
        lim.record_send("h")
        lim.record_send("h")
        self.assertFalse(lim.send_allowed("h"))


class Pause(Base):
    def test_pause_blocks_for_24_hours(self):
        lim = self.limiter()
        self.assertFalse(lim.paused("h"))
        lim.pause("h")
        self.assertTrue(lim.paused("h"))
        self.assertEqual(lim.visit_wait("h"), math.inf)
        self.assertFalse(lim.paused("other"))
        self.clock.now += 24 * 3600 - 1
        self.assertTrue(lim.paused("h"))
        self.clock.now += 2
        self.assertFalse(lim.paused("h"))
        self.assertLess(lim.visit_wait("h"), math.inf)

    def test_pause_hours_argument(self):
        lim = self.limiter()
        lim.pause("h", hours=1)
        self.clock.now += 3601
        self.assertFalse(lim.paused("h"))

    def test_a_shorter_pause_never_cuts_a_longer_one_short(self):
        lim = self.limiter()
        lim.pause("h", hours=24, reason="captcha")
        lim.pause("h", hours=1, reason="429")
        self.clock.now += 2 * 3600
        self.assertTrue(lim.paused("h"))
        self.assertEqual(lim.pauses()["h"][1], "captcha")
        lim.pause("h", hours=48, reason="403")
        self.assertEqual(lim.pauses()["h"], (self.clock.now + 48 * 3600, "403"))

    def test_pauses_lists_only_running_pauses_with_their_reason(self):
        lim = self.limiter()
        lim.pause("a", hours=1, reason="429")
        lim.pause("b", hours=5)
        lim.record_send("c")
        self.clock.now += 2 * 3600
        self.assertEqual(lim.pauses(), {"b": (self.clock.now + 3 * 3600, "")})

    def test_unpause_lifts_a_running_pause_and_keeps_the_rest(self):
        lim = self.limiter(per_hour=1)
        lim.record_send("h")
        lim.pause("h")
        lim.pause("other")
        self.assertTrue(lim.unpause("h"))
        self.assertFalse(lim.paused("h"))
        self.assertTrue(lim.paused("other"))
        self.assertLess(lim.visit_wait("h"), math.inf)
        self.assertFalse(lim.send_allowed("h"))  # the hourly cap still counts the earlier send
        self.assertFalse(lim.unpause("h"))
        self.assertFalse(lim.unpause("never"))


class Persistence(Base):
    def test_new_limiter_sees_saved_state(self):
        first = self.limiter()
        first.record_visit("h")
        first.record_send("h")
        first.pause("p")
        second = self.limiter()
        self.assertGreater(second.visit_wait("h"), 0)
        self.assertTrue(second.paused("p"))
        for _ in range(5):
            second.record_send("h")
        self.assertFalse(self.limiter().send_allowed("h"))

    def test_corrupt_state_fails_closed(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(L.LimitsError):
            self.limiter().paused("h")


class BreakerTests(Base):
    def test_three_consecutive_failures_trip(self):
        b = L.Breaker(self.path)
        b.record(False)
        b.record(False)
        self.assertFalse(b.tripped)
        b.record(False)
        self.assertTrue(b.tripped)

    def test_success_between_failures_resets_the_count(self):
        b = L.Breaker(self.path)
        b.record(False)
        b.record(False)
        b.record(True)
        b.record(False)
        b.record(False)
        self.assertFalse(b.tripped)
        self.assertEqual(b.fails, 2)  # what status shows as "2 of 3 failures in a row"

    def test_success_does_not_clear_a_trip_but_reset_does(self):
        b = L.Breaker(self.path)
        for _ in range(3):
            b.record(False)
        b.record(True)
        self.assertTrue(b.tripped)
        b.reset()
        self.assertFalse(b.tripped)
        b.record(False)
        b.record(False)
        self.assertFalse(b.tripped)

    def test_state_persists_between_instances(self):
        b = L.Breaker(self.path)
        b.record(False)
        b.record(False)
        again = L.Breaker(self.path)
        self.assertFalse(again.tripped)
        again.record(False)
        self.assertTrue(L.Breaker(self.path).tripped)

    def test_shares_the_file_with_the_limiter(self):
        lim = self.limiter()
        lim.pause("h")
        b = L.Breaker(self.path)
        for _ in range(3):
            b.record(False)
        lim.record_send("h")
        self.assertTrue(self.limiter().paused("h"))
        self.assertTrue(L.Breaker(self.path).tripped)


class Constants(unittest.TestCase):
    def test_values(self):
        self.assertEqual(L.BACKOFF, (60, 120, 240))
        self.assertEqual(L.TECHNICAL, frozenset({"captcha", "rate limited", "send failed", "outcome unknown"}))


if __name__ == "__main__":
    unittest.main()
