"""voice.py phone_quiet: what the far end reads of the handset before it calls or texts it: the phone
must not ring for a test. Each file it reads ends with its own newline; until 2026-11-25 the two were split
on lines, so the sound read as "" whenever the ringer mode was not Silent and every call was refused."""
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location("voice", Path(__file__).resolve().parent / "voice.py")
voice = importlib.util.module_from_spec(spec); spec.loader.exec_module(voice)


def answer(mode, sound):
    """What the phone prints for `cat ringer_mode; echo '|'; cat SOUND` (both files end with a newline)."""
    return subprocess.CompletedProcess([], 0, stdout=f"{mode}\n|\n{sound}\n", stderr="")


class Quiet(unittest.TestCase):
    def quiet(self, kind, mode, sound):
        with mock.patch.object(voice.subprocess, "run", return_value=answer(mode, sound)):
            return voice.phone_quiet(kind)

    def test_silent_mode_is_quiet_whatever_the_sound(self):
        self.assertTrue(self.quiet("call", "0", "3"))

    def test_normal_mode_with_the_sound_off_is_quiet(self):
        self.assertTrue(self.quiet("call", "2", "0"))           # refused before the fix
        self.assertTrue(self.quiet("text", "2", "none"))

    def test_normal_mode_with_a_sound_is_not(self):
        self.assertFalse(self.quiet("call", "2", "3"))
        self.assertFalse(self.quiet("text", "1", "chime"))

    def test_unreadable_is_not_quiet(self):
        with mock.patch.object(voice.subprocess, "run", return_value=subprocess.CompletedProcess([], 255, stdout="", stderr="")):
            self.assertFalse(voice.phone_quiet("call"))
        with mock.patch.object(voice.subprocess, "run", side_effect=subprocess.TimeoutExpired("ssh", 30)):
            self.assertFalse(voice.phone_quiet("call"))



class HandsetOff(unittest.TestCase):
    def test_handset_off_skips_the_check_only_for_calls(self):
        # a call with --handset-off does not read the phone (it is off); without it, an unreadable phone refuses
        with mock.patch.object(voice, "phone_quiet", return_value=False) as quiet, \
             mock.patch.object(voice, "session", side_effect=SystemExit("reached the browser")):
            with mock.patch.object(voice.sys, "argv", ["voice.py", "call", "--handset-off"]):
                with self.assertRaises(SystemExit) as went:
                    voice.main()
            self.assertEqual(str(went.exception), "reached the browser")
            quiet.assert_not_called()
            with mock.patch.object(voice.sys, "argv", ["voice.py", "call"]):
                with self.assertRaises(SystemExit) as refused:
                    voice.main()
            self.assertIn("refused", str(refused.exception))
            with mock.patch.object(voice.sys, "argv", ["voice.py", "send-text", "x", "--handset-off"]):
                with self.assertRaises(SystemExit):
                    voice.main()                                   # texts have no such flag: argparse refuses


if __name__ == "__main__":
    unittest.main()
