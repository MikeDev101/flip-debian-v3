"""The Messages key of the Vortex V3 (build/gui/apps.c, inbox): text messages or voicemail, with what is new of each; and the
count of notifications at Home's bell."""
import os
import shutil
import tempfile
import unittest

from test_menu_ui import BACK, BINARY, DOWN, MENU, OK, keys, run

KEY = "155:900"
BELL = "\uf0f3"


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Inbox(unittest.TestCase):
    def go(self, script, unread=0, voicemails=0):
        with tempfile.NamedTemporaryFile("w", suffix="-voicemail") as state:
            state.write(f"{voicemails}\n"); state.flush()
            os.environ["FLIP_VOICEMAIL_STATE"] = state.name
            try:
                return run(script, mocks={"flip-message.unread-count": f"{unread}\n", "flip-vvm": ""})
            finally:
                del os.environ["FLIP_VOICEMAIL_STATE"]

    def test_what_is_new(self):
        for unread, voicemails, told in ((0, 0, ["Nothing new", "Nothing new"]), (3, 0, ["3 new", "Nothing new"]),
                                         (0, 2, ["Nothing new", "2 new"]), (1, -1, ["1 new", "New"])):
            with self.subTest(unread=unread, voicemails=voicemails):
                s = self.go(KEY, unread, voicemails)
                self.assertEqual((s["title"], s["soft"]), ("Messages", ("", "Open", "Back")))
                self.assertEqual([t for t in s["texts"] if t in ("Text messages", "Voicemail")], ["Text messages", "Voicemail"])
                self.assertEqual([t for t in s["texts"] if t.endswith("new") or t == "New"], told)

    def test_where_it_goes(self):
        self.assertIn("Options", self.go(keys(KEY, OK))["soft"])                                # the conversations
        self.assertEqual(self.go(keys(KEY, DOWN, OK))["title"], "Voicemail")
        for script in (keys(KEY, DOWN, OK, BACK), keys(KEY, KEY), keys(MENU, KEY), keys("231:900", "3", KEY), keys(KEY, OK, KEY)):
            self.assertIn("Text messages", self.go(script)["texts"], script)
        self.assertEqual(self.go(keys(KEY, BACK))["soft"], ("", "Menu", ""))

    def count(self, script, voicemails=0):
        """What is written on the bell, or None."""
        texts = self.go(script, 0, voicemails)["texts"]
        after = "".join(texts).rpartition(BELL)[2] if BELL in texts else ""          # Home's bell is drawn last; Clock has one too
        return after if after[:1].isdigit() and len(after) < 4 else None

    def test_the_count_at_the_bell(self):
        others = int(self.count("0:900"))                                       # the fixtures' own notifications
        self.assertEqual([self.count("0:900", n) for n in (2, -1, 120)], [str(others + 2), str(others + 1), "99+"])
        self.assertIsNone(self.count("28:900", 2))                              # not on another page's bar
        self.assertEqual(self.count("139:900,139:900,158:900", 5), str(others))    # Notifications, Clear all, Home: the voicemails are gone (the fixture's messages come back)


if __name__ == "__main__":
    unittest.main()
