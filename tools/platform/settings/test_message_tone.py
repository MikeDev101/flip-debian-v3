#!/usr/bin/env python3
"""A new message plays the chosen message tone (stock: the default notification sound, Success), through the audio
service's `notify`: the real ARM interface (build/gui/flip-ui, qemu-arm) on the preview fixtures, one
"+FLIPSMS: received" record, and the jobs it ran. Off plays nothing; a stored name that is not a plain name, or a
tone whose file is gone, plays stock's default; vibration is the separate Message vibration switch."""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "build/gui/flip-ui"


def played(stored=None, remove=None):
    with tempfile.TemporaryDirectory(prefix="message-tone-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        tones = work / "tones/notifications"
        if remove:
            (tones / (remove + ".wav")).unlink()
        shutil.copy(tones / "Arcade.wav", tones.parent / "outside.wav")     # what "../outside" would reach
        settings = work / "settings"; settings.mkdir()
        if stored is not None:
            (settings / "message_tone").write_text(stored + "\n")
        events = work / "events"; events.write_text("")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(settings),
                   FLIP_MESSAGE_TONES=str(tones), FLIPUI_EVENTS=str(events), FLIPUI_JOB_LOG=str(work / "jobs"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="4",
                   FLIPUI_KEYSCRIPT="", FLIP_CONTACTS=str(work / "contacts"))
        def arrive():
            time.sleep(1.5)
            with open(events, "a") as f:
                f.write("%d +FLIPSMS: received\n" % time.time())
        writer = threading.Thread(target=arrive); writer.start()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        writer.join()
        jobs = (work / "jobs").read_text().splitlines() if (work / "jobs").exists() else []
        return [line.split(" notify ", 1)[1].rsplit("/", 1)[1] for line in jobs
                if line.startswith("flip-audio-native notify ")]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class MessageTone(unittest.TestCase):
    def test_default_is_stocks(self):
        self.assertEqual(played(), ["Success.wav"])

    def test_chosen_off_and_fallbacks(self):
        self.assertEqual(played("Bells"), ["Bells.wav"])
        self.assertEqual(played("none"), [])
        self.assertEqual(played("../outside"), ["Success.wav"])          # never a path, even to a real file
        self.assertEqual(played("Bells", remove="Bells"), ["Success.wav"])


if __name__ == "__main__":
    unittest.main()
