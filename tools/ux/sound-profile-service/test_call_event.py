#!/usr/bin/python3 -B
"""Host tests of the ring's single owner, flip-call-event, following the ringer mode: only Normal
rings; a missing, unreadable or unknown mode counts as Normal; speech routing and release never depend on the mode.
Runs the hook the way tests/test_call_audio_event.py does (runpy, files mapped into a private directory, the audio
client and history stubbed). SPS_CALL_EVENT=<file> tests that file instead (run_mutations.py passes mutated
copies)."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
HOOK = "build/rootfs-overlay/usr/local/sbin/flip-call-event"
LIB = ROOT / "build/rootfs-overlay/usr/local/lib/flip"
RINGING = '123\n+FLIPCALL: 4,1,1,""\n'
RING = ("ring", "/usr/share/flip/ringtones/1.wav")


def hook(work):
    return Path(os.environ.get("SPS_CALL_EVENT") or ROOT / HOOK)


class RingerMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="sps-hook-")
        cls.hook = hook(cls.build.name)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="sps-hook-run-")
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.trace = []
        self.path("/proc/123/comm").write_text("flip-rild\n")
        with patch.object(sys, "path", [str(LIB), *sys.path]):
            self.main = runpy.run_path(str(self.hook))["main"]
        self.main.__globals__.update(Path=self.path, open=lambda name, mode: self.path(name).open(mode),
                                     audio=self.audio, CallStore=self.history)

    def path(self, name):
        return self.root / str(name).lstrip("/").replace("/", "-")

    def audio(self, *args):
        self.trace.append(args)
        return subprocess.CompletedProcess(args, 0, "call=0 output=1\nOK\n")

    def history(self):
        return self

    def sync(self):
        pass

    def close(self):
        pass

    def dispatch(self, snapshot):
        self.path("/run/flip-modem.sock.calls").write_text(snapshot)
        lookup = lambda args, **kwargs: subprocess.CompletedProcess(args, 0)
        with patch.object(subprocess, "run", side_effect=lookup):
            self.main()
        return self.trace

    def rings(self, snapshot):
        """The ring requests a snapshot makes. The hook also asks for "status" first when only calls ring (speech
        left from an ended call is closed before the ring; 9ffe360), which the ringer mode does not decide."""
        return [args for args in self.dispatch(snapshot) if args[0] != "status"]

    def mode(self, value):
        target = self.path("/etc/flip/ringer_mode")
        if value is None:
            target.unlink(missing_ok=True)
        elif value == "unreadable":
            target.unlink(missing_ok=True); target.mkdir()
        else:
            target.write_text(value)

    def test_only_normal_rings(self):
        for value, rings in (("2\n", True), ("1\n", False), ("0\n", False), ("2", True), (" 1 \n", False)):
            with self.subTest(mode=value):
                self.mode(value); self.trace = []
                self.assertEqual(self.rings(RINGING), [RING] if rings else [])

    def test_missing_unreadable_or_unknown_mode_never_hides_a_call(self):
        for value in (None, "", "silent", "3", "-1", "unreadable"):
            with self.subTest(mode=value):
                self.mode(value); self.trace = []
                self.assertEqual(self.rings(RINGING), [RING])
                if value == "unreadable":
                    self.path("/etc/flip/ringer_mode").rmdir()

    def test_ringtone_off_still_wins_in_normal(self):
        self.mode("2"); self.path("/etc/flip/call_sound").write_text("0")
        self.assertEqual(self.rings(RINGING), [])

    def test_speech_and_release_do_not_depend_on_the_mode(self):
        for value in ("0", "1", "2"):
            with self.subTest(mode=value):
                self.mode(value); self.trace = []
                self.assertEqual(self.dispatch('123\n+FLIPCALL: 0,0,1,""\n')[-1], ("call", "receiver"))
                self.assertEqual(self.dispatch("123\n+FLIPCALL: idle\n")[-1], ("call-idle", "ended"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
