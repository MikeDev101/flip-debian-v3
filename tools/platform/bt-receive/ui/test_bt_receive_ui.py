#!/usr/bin/env python3
"""The interface's side of receiving a file over Bluetooth: the real ARM interface (build/gui/flip-ui, qemu-arm) on the
preview fixtures, asked by sender.py in place of flip-bt-receive; the state dump at exit says what is on the screen."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[4]
BINARY = ROOT / "build/gui/flip-ui"
ASK = "ask|2202009|Test phone|photo.jpg"
OPEN, YES, NO, BACK = "0:2200,28:400", "28:400", "48:400", "158:400"


def run(keys, *messages, seconds=6):
    with tempfile.TemporaryDirectory(prefix="bt-receive-ui-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        for name in ("device", "settings"):
            (work / name).mkdir(exist_ok=True)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_DEVICE_DIR=str(work / "device"),
                   FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"),
                   FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_STATE_DUMP=str(work / "dump"), FLIPUI_KEYSCRIPT=keys,
                   FLIP_CONTACTS=str(work / "contacts"), FLIPUI_BT_RECEIVE_SOCK=str(work / "bt"),
                   FLIPUI_DEVICE_LOG=str(work / "log"))
        sender = subprocess.Popen([sys.executable, "-I", str(Path(__file__).with_name("sender.py")), str(work / "bt"), *messages],
                                  stdout=subprocess.PIPE, text=True)
        try:
            subprocess.run(["qemu-arm", str(BINARY)], env=env, check=True, timeout=60, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE)
            answers = sender.communicate(timeout=10)[0].split()
        finally:
            sender.kill()
        log = work / "log"
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        return answers, final, [i["text"] for i in final["items"] if i.get("text")], log.read_text() if log.exists() else ""


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class BluetoothReceive(unittest.TestCase):
    def test_a_notice_first_and_no_answer_by_itself(self):
        answers, final, texts, log = run("0:2200", ASK, seconds=5)
        self.assertTrue(final["notice"])
        self.assertIn("Receive file?", texts)
        self.assertIn("photo.jpg", texts)
        self.assertEqual(answers, ["closed"])               # only because the interface ended
        self.assertIn("vibrate", log)

    def test_the_question_names_the_file_its_size_and_the_sender(self):
        _, _, texts, _ = run(OPEN, ASK, seconds=5)
        self.assertIn("photo.jpg\n2.1 MB\nTest phone", texts)

    def test_accepted_and_saved(self):
        answers, final, texts, _ = run(f"{OPEN},{YES}", ASK, "got|1000000", "saved|/nowhere/photo.jpg")
        self.assertEqual(answers[0], "yes")
        self.assertTrue(final["notice"])
        self.assertIn("File received", texts)

    def test_accepted_and_failed_or_the_sender_leaves(self):
        for end in ("failed", "leave"):
            with self.subTest(end):
                answers, _, texts, _ = run(f"{OPEN},{YES}", ASK, "got|1000", end)
                self.assertEqual(answers[0], "yes")
                self.assertIn("File not received", texts)

    def test_declined(self):
        for key in (NO, BACK):
            with self.subTest(key):
                answers, final, texts, _ = run(f"{OPEN},{key}", ASK, seconds=5)
                self.assertEqual(answers, ["closed"])
                self.assertFalse(final["notice"])
                self.assertNotIn("Receive file?", texts)

    def test_the_question_goes_when_the_sender_leaves(self):
        _, final, texts, _ = run(OPEN, ASK, "leave", seconds=7)
        self.assertFalse(final["notice"])
        self.assertNotIn("Receive file?", texts)

    def test_sent_from_the_phone(self):
        for ends, said, name in ((("sent|1",), "File sent", "Lake.jpg"), (("send|9|Tree.jpg", "got|9", "sent|2"), "File sent", "2 files"),
                                 (("failed",), "File not sent", "Lake.jpg"), (("leave",), "File not sent", "Lake.jpg")):
            with self.subTest(ends):
                answers, final, texts, log = run("0:2200", "send|2202009|Lake.jpg", "got|925000", *ends, seconds=4)
                self.assertTrue(final["notice"])
                self.assertIn(said, texts)
                self.assertIn(name, texts)
                self.assertNotIn("vibrate", log)

    def test_sending_is_stopped_in_notifications(self):
        keys = "0:2200,139:600,28:400"
        _, _, texts, _ = run(keys, "send|2202009|Lake.jpg", "got|1101004", seconds=5)
        self.assertIn("Stop sending?", texts)
        answers, _, texts, _ = run(keys + ",139:400", "send|2202009|Lake.jpg", "got|1101004", seconds=6)
        self.assertEqual(answers, ["sending", "closed"])
        self.assertNotIn("File not sent", texts)

    def test_malformed_questions_are_not_shown(self):
        for message in ("ask|1|Phone", "ask", "saved|/etc/passwd", "ask|1||a", "ask|1|" + "x" * 200 + "|a", "nonsense", "sent|1", "send|1"):
            with self.subTest(message):
                _, final, texts, _ = run("0:2200", message, "leave", seconds=4)
                self.assertFalse(final["notice"])
                self.assertNotIn("File received", texts)


if __name__ == "__main__":
    unittest.main()
