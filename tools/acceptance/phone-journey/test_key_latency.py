#!/usr/bin/python3 -B
"""Host tests of journey key_latency: its marker steps (run here exactly as root runs them on the phone, in a temporary
folder) never act through a link or on a file they did not make, and its judgement is every press within the budget,
exactly twenty presses (the budget has no percentile exception).

    python3 -B tools/acceptance/phone-journey/test_key_latency.py
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import journey as j                                                      # noqa: E402

spec = importlib.util.spec_from_file_location("key_latency", HERE / "journeys/key_latency.py")
KL = importlib.util.module_from_spec(spec)
spec.loader.exec_module(KL)


class Marker(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="key-latency-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "gui").mkdir()
        self.path = self.root / "gui" / "key-latency"

    def step(self, mode):
        return subprocess.run([sys.executable, "-", mode, str(self.path)], input=KL.MARKER, capture_output=True,
                              text=True, timeout=30).stdout.strip()

    def test_made_once_read_and_removed(self):
        self.assertEqual(self.step("create"), "OK")
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), "0o600")
        self.assertTrue(self.step("create").startswith("REFUSED it exists already"))
        self.path.write_text("12\n30\n")
        self.assertEqual(self.step("read"), "12 30")
        self.assertEqual(self.step("remove"), "OK")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.step("remove"), "OK")

    def test_a_link_is_never_followed(self):
        target = self.root / "elsewhere"
        target.write_text("not the journey's\n")
        self.path.symlink_to(target)
        self.assertTrue(self.step("create").startswith("REFUSED"))
        self.assertTrue(self.step("read").startswith("REFUSED"))
        self.assertEqual(self.step("remove"), "OK")                     # the link goes, never its target
        self.assertEqual(target.read_text(), "not the journey's\n")

    def test_another_kind_of_file_is_not_read(self):
        os.mkfifo(self.path)
        self.assertTrue(self.step("read").startswith("REFUSED"))          # no hang on a FIFO, nothing read


class Judgement(unittest.TestCase):
    def run_with(self, values):
        phone = mock.Mock(steps=[])
        answers = {"create": "OK", "read": " ".join(map(str, values)), "remove": "OK"}
        with mock.patch.object(KL, "marker", side_effect=lambda phone, mode: answers[mode]):
            KL.run(phone)
        return phone

    def test_the_marker_is_made_only_after_settings_is_open(self):
        """found on the phone 2026-11-24: made before, the four keys that open Settings were measured too (24 values)"""
        order = []
        phone = mock.Mock(steps=[])
        phone.open_app.side_effect = lambda name: order.append("open")
        answers = {"create": "OK", "read": " ".join(["20"] * 20), "remove": "OK"}
        with mock.patch.object(KL, "marker", side_effect=lambda phone, mode: (order.append(mode), answers[mode])[1]):
            KL.run(phone)
        self.assertEqual(order[:2], ["open", "create"])

    def test_twenty_presses_within_the_budget_pass(self):
        self.assertIn("slowest 50 ms", self.run_with([20] * 19 + [50]).steps[-1])

    def test_one_press_over_the_budget_fails(self):
        with self.assertRaises(j.JourneyError) as raised:
            self.run_with([20] * 19 + [51])                              # the 95th percentile would have passed
        self.assertIn("1 of 20 presses over the 50 ms budget", str(raised.exception))

    def test_a_missing_value_fails(self):
        with self.assertRaises(j.JourneyError) as raised:
            self.run_with([20] * 19)                                     # 18 of 20 used to be enough
        self.assertIn("19 values came back for 20 presses", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
