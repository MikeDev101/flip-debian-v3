"""The Voicemail app on the real ARM interface (build/gui/visual_voicemail.c), with the files the voicemail service keeps
written by the test: what each state offers, what a key asks of flip-vvm, a new voicemail's notice."""
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest

from test_menu_ui import BACK, BINARY, DOWN, MENU, OK, OPTIONS, keys, run

MOCKS = {"flip-vvm": "", "flip-media.prepare.a.amr": "audio/AMR\t\t/sound/a.wav\t23000\t\t\n",
         "flip-media.prepare.b.amr": "audio/AMR\t\t/sound/b.wav\t71000\t\t\n", "flip-audio-native": "PLAYING 1\n"}
PAGE = keys(MENU, "105:400", "6:300", "28:1200")
ONE, TWO, THREE = (f"{letter * 36}\t{when}\t{heard}\t{seconds}\t{caller}\t/sound/{letter}.amr\n" for letter, when, heard, seconds, caller in
                   (("a", 1797944400, 0, 23, "+15550100101"), ("b", 1797858000, 1, 71, "+15550100177"), ("c", 1798030800, 0, 9, "")))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Voicemail(unittest.TestCase):
    def go(self, script, state=None, rows="", later=None):
        """LATER: (seconds, state, rows) written while the interface runs, as the service does: whole files, renamed."""
        with tempfile.TemporaryDirectory(prefix="voicemail-ui-") as tmp:
            def write(state, rows):
                for name, text in (("list", rows), ("state", state + "\n")):
                    (Path(tmp) / ".new").write_text(text)
                    (Path(tmp) / ".new").rename(Path(tmp) / name)
            if state:
                write(state, rows)
            os.environ["FLIP_VVM_DIR"] = tmp
            timer = threading.Timer(later[0], write, later[1:]) if later else None
            try:
                if timer:
                    timer.start()
                shown = run(script, mocks=MOCKS)
            finally:
                del os.environ["FLIP_VVM_DIR"]
                if timer:
                    timer.join()
            shown["asked"] = [line.split("flip-vvm", 1)[1].split() for line in shown["jobs"].splitlines() if "flip-vvm" in line]
            return shown

    def has(self, state, *texts):
        self.assertEqual([t for t in texts if t not in state["texts"]], [], state["texts"])

    def test_off(self):
        s = self.go(PAGE)
        self.assertEqual((s["title"], s["soft"]), ("Voicemail", ("", "Select", "Back")))
        self.has(s, "Turn on visual voicemail", "Call voicemail")
        self.assertEqual(s["asked"], [["open"]])
        s = self.go(keys(PAGE, OK))
        self.assertEqual((s["title"], s["asked"]), ("Turn on visual voicemail?", [["open"]]))      # nothing sent yet
        self.assertEqual(self.go(keys(PAGE, OK, BACK))["asked"], [["open"]])
        self.assertIn(["on"], self.go(keys(PAGE, OK, OK))["asked"])

    def test_states_without_a_mailbox(self):
        for state, text in (("waiting", "Waiting for carrier"), ("refused", "Carrier refused the login"),
                            ("unavailable", "No mailbox from carrier")):
            with self.subTest(state):
                s = self.go(keys(PAGE, OK), state)
                self.has(s, text, "Ask carrier again", "Call voicemail")
                self.assertIn(["again"], s["asked"])

    def test_list_and_options(self):
        s = self.go(PAGE, "ready", ONE + TWO)
        self.assertEqual(s["soft"], ("Options", "Play", "Back"))
        self.has(s, "Morgan Chen", "0:23", "+15550100177", "1:11")
        s = self.go(keys(PAGE, DOWN, OPTIONS), "ready", ONE + TWO)
        self.has(s, "Call", "Send message", "Add to contacts", "Delete", "Call voicemail", "Refresh", "Turn off")
        self.assertNotIn("Add to contacts", self.go(keys(PAGE, OPTIONS), "ready", ONE + TWO)["texts"])
        self.assertNotIn("Send message", self.go(keys(PAGE, OPTIONS), "ready", THREE)["texts"])      # a hidden number

    def test_playing_marks_it_heard(self):
        s = self.go(keys(PAGE, "28:2500"), "ready", ONE + TWO)
        self.assertIn("flip-media prepare /sound/a.amr", s["jobs"])
        self.assertIn(["heard", "a" * 36], s["asked"])
        self.assertEqual([a for a in self.go(keys(PAGE, DOWN, "28:2500"), "ready", ONE + TWO)["asked"] if a[0] == "heard"], [])

    def test_delete_asks_first(self):
        there = keys(PAGE, OPTIONS, DOWN, DOWN, OK)
        s = self.go(there, "ready", ONE + TWO)
        self.assertEqual((s["title"], s["soft"][0]), ("Delete voicemail?", "Delete"))
        self.assertEqual(s["asked"], [["open"]])
        self.assertIn(["delete", "a" * 36], self.go(keys(there, OPTIONS), "ready", ONE + TWO)["asked"])

    def test_turning_off_asks_first(self):
        there = keys(PAGE, OPTIONS, DOWN, DOWN, OK)
        self.assertEqual(self.go(there, "ready")["title"], "Turn off visual voicemail?")
        self.assertIn(["off"], self.go(keys(there, OPTIONS), "ready")["asked"])

    def test_no_connection_still_tells(self):
        s = self.go(PAGE, "offline new")
        self.has(s, "New voicemail. No connection", "Call voicemail")
        self.has(self.go(PAGE, "offline", ONE), "No connection", "Morgan Chen")

    def test_a_new_one_is_told_once_and_opens(self):
        s = self.go("0:7000", "ready", TWO, (4, "ready", THREE + TWO))
        self.has(s, "New voicemail", "Unknown number")
        s = self.go("0:7000", "ready", ONE)                         # one from before the interface started
        self.assertNotIn("New voicemail", s["texts"])
        s = self.go("0:7000", "ready", TWO, (4, "ready", TWO.replace("\t1\t", "\t0\t", 1)))   # marked unheard again elsewhere
        self.assertNotIn("New voicemail", s["texts"])
        s = self.go("0:7000,28:1500", "ready", TWO, (4, "ready", ONE + TWO))
        self.assertEqual(s["title"], "Voicemail")
        s = self.go("0:7000", "ready", TWO, (4, "ready busy", ONE + TWO))      # several may be coming: told at the end
        self.assertNotIn("New voicemail", s["texts"])
        s = self.go("0:7000", "ready", TWO, (4, "offline new", TWO))
        self.has(s, "New voicemail")


if __name__ == "__main__":
    unittest.main()
