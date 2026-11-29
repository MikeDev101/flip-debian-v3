"""tools/verify-phone.sh writes its report on this computer only: no commit, no push (the report holds the network's
answers: operator and cell), and the speaker-to-microphone self-test, which plays sound, runs only when asked."""
from pathlib import Path
import re
import unittest

SCRIPT = (Path(__file__).resolve().parents[1] / "tools/verify-phone.sh").read_text()


class VerifyPhone(unittest.TestCase):
    def test_commits_and_pushes_nothing(self):
        code = "\n".join(line for line in SCRIPT.splitlines() if not line.lstrip().startswith("#"))
        self.assertIsNone(re.search(r"\bgit\b", code))

    def test_the_audible_self_test_runs_only_when_asked(self):
        lines = SCRIPT.splitlines()
        at = next(i for i, line in enumerate(lines) if "audio-selftest" in line)
        self.assertIn('FLIP_VERIFY_AUDIBLE:-}" = 1', lines[at - 1])


if __name__ == "__main__":
    unittest.main()
