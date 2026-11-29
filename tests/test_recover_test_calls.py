"""The interrupted-test cleanup must refuse a partial group or an unproven target."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("recover_test_calls", ROOT / "tools/acceptance/phone-journey/journeys/recover_test_calls.py")
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)
A, B, C, D = (str(i) * 32 for i in range(1, 5))


class RecoverySelection(unittest.TestCase):
    def test_complete_prefix_keeps_older_groups(self):
        self.assertEqual(recovery.selection([[A, B], [C], [D]], [C, B, A]), 2)

    def test_refuses_unknown_partial_old_duplicate_and_empty_sets(self):
        for targets in ([A], [B, C], [A, B, D], [A, A], [], ["bad"], ["a" * 33]):
            with self.subTest(targets=targets), self.assertRaises(recovery.j.JourneyError):
                recovery.selection([[A, B], [C]], targets)

    def test_refuses_duplicate_store_identity(self):
        with self.assertRaises(recovery.j.JourneyError):
            recovery.selection([[A], [A, B]], [A, B])


if __name__ == "__main__":
    unittest.main()
