#!/usr/bin/python3 -B
"""harness.judge: an End run is right when it shows the Home of any pass. A clock minute can pass between the
first pass and the re-run of suspect End checks; a run that passed against the first pass's Home must not fail
against the fresh one."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402


class Judge(unittest.TestCase):
    RESULTS = {("", "home", "baseline", "k"): ("ok", "home-12:01"),
               ("Earlier", "home", "end", "k"): ("ok", "home-12:00"),
               ("Fresh", "home", "end", "k"): ("ok", "home-12:01"),
               ("Wrong", "home", "end", "k"): ("ok", "contacts")}

    def test_end_matching_an_earlier_home_passes(self):
        failures = harness.judge(self.RESULTS, earlier_homes=("home-12:00",))
        self.assertEqual([f[0] for f in failures], ["Wrong"])

    def test_without_earlier_homes_only_the_current_home_counts(self):
        failures = harness.judge(self.RESULTS)
        self.assertEqual(sorted(f[0] for f in failures), ["Earlier", "Wrong"])

    def test_a_crash_still_fails(self):
        results = dict(self.RESULTS)
        results[("Crash", "home", "end", "k")] = ("crash (status 11)", None)
        self.assertIn("Crash", [f[0] for f in harness.judge(results, earlier_homes=("home-12:00",))])


if __name__ == "__main__":
    unittest.main(verbosity=1)
