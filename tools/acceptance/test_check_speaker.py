"""Run the remote probe against a fake audio command and private fixture files."""
import base64
from pathlib import Path
import runpy
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().with_name("check-speaker.py")
REMOTE = runpy.run_path(str(SCRIPT))["REMOTE"]


class SpeakerQuietMode(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.marker = self.root / "flip-quiet-test"
        (self.root / "flip-modem.sock.calls").write_text("1\n+FLIPCALL: idle\n")
        self.actions = []
        self.quiet_on = None

    def path(self, name):
        path = Path(name)
        if path.parent == Path("/run"):
            return self.root / path.name
        return path

    def run_command(self, args, **options):
        if args == ["pgrep", "-x", "flip-audiod"]:
            if self.quiet_on == "owner-check":
                self.marker.touch()
            return CompletedProcess(args, 1)
        self.assertEqual(args, ["/usr/local/sbin/android-shim", "--log-exec", "/vendor/bin/wmt_loader"])
        action = options["env"]["FLIP_AUDIO_ACTION"]
        self.actions.append(action)
        Path(options["env"]["FLIP_AUDIO_SAMPLE"]).write_bytes(bytes(24000))
        if self.quiet_on == action:
            self.marker.touch()
        return CompletedProcess(args, 0)

    def run_probe(self):
        measure = b"def measure(path, hz):\n return (0, 0) if 'capture-room' in path else (0.2, 0.001)\n"
        args = {"probe": "", "analyser": base64.b64encode(measure)}
        with patch("pathlib.Path", side_effect=self.path), patch("subprocess.run", side_effect=self.run_command), \
             patch("tempfile.TemporaryDirectory", side_effect=lambda prefix, dir: TemporaryDirectory(prefix=prefix, dir=self.root)), \
             patch("builtins.print"), self.assertRaises(SystemExit) as exited:
            exec(REMOTE, args)
        return exited.exception.code

    def test_existing_marker_prevents_stock_audio_start(self):
        (self.root / "flip-modem.sock.calls").unlink()
        self.marker.touch()
        self.assertIn("quiet mode is active", self.run_probe())
        self.assertEqual(self.actions, [])

    def test_quiet_after_idle_check_prevents_room_capture(self):
        self.quiet_on = "owner-check"
        self.assertIn("quiet mode is active", self.run_probe())
        self.assertEqual(self.actions, [])

    def test_quiet_after_room_capture_prevents_tone(self):
        self.quiet_on = "capture-room"
        self.assertIn("quiet mode is active", self.run_probe())
        self.assertEqual(self.actions, ["capture-room"])

    def test_both_stages_run_when_quiet_is_off(self):
        self.assertEqual(self.run_probe(), 0)
        self.assertEqual(self.actions, ["capture-room", "capture"])


if __name__ == "__main__":
    unittest.main()
