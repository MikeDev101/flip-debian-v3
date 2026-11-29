#!/usr/bin/env python3
"""A message that did not go says so in the conversation (stock FPMessaging "Not sent"), where its time goes:
"Failed" and "Partially sent (k/n)" do; "Delivered" and "Unconfirmed" (it may have gone) do not; a short message's
bubble widens so the line is not broken. Real ARM interface (build/gui/flip-ui, qemu-arm); state dump at exit."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "build/gui/flip-ui"
PEER = "+15550100100"
ROWS = [("1" * 32, "outgoing", "Failed", "9:01 AM", PEER, "Ok"),
        ("2" * 32, "outgoing", "Partially sent (1/2)", "9:02 AM", PEER, "Second part missing"),
        ("3" * 32, "outgoing", "Unconfirmed", "9:03 AM", PEER, "Maybe went"),
        ("4" * 32, "outgoing", "Delivered", "9:04 AM", PEER, "Went"),
        ("5" * 32, "outgoing", "Sending 1/2", "9:05 AM", PEER, "On its way")]


def screen(keys="30:400,28:1500,103:300,103:300,103:300,103:300", rows=ROWS, seconds="5", kind="message"):
    with tempfile.TemporaryDirectory(prefix="not-sent-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "mock/flip-message.thread-ui").write_text("".join("\t".join(row) + "\n" for row in rows))
        meta = f"{rows[0][0]}\tmeta\t{kind}\t0\t0\t\n"                    # as show-ui: kind, parts, downloadable
        (work / "mock/flip-message.show-ui").write_text("\t".join(rows[0]) + "\n" + meta)   # the message view: the oldest
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIPUI_JOB_LOG=str(work / "jobs"),
                   FLIP_CONTACTS=str(work / "contacts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        items = [i for i in final["items"] if i.get("kind") == "text" and not i.get("role")]
        jobs = [l for l in (work / "jobs").read_text().splitlines() if l.startswith("flip-message resend")]
        return (items, jobs) if keys != "30:400,28:1500,103:300,103:300,103:300,103:300" else items


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class NotSent(unittest.TestCase):
    def test_states(self):
        items = screen()
        texts = [i["text"] for i in items]
        self.assertIn("Not sent  9:01 AM", texts)
        self.assertIn("Not sent  9:02 AM", texts)
        self.assertIn("9:03 AM", texts); self.assertNotIn("Not sent  9:03 AM", texts)
        self.assertIn("9:04 AM", texts); self.assertNotIn("Not sent  9:04 AM", texts)
        self.assertIn("Sending...  9:05 AM", texts)                     # stock "Sending..." while its parts go
        line = items[texts.index("Not sent  9:01 AM")]
        self.assertLessEqual(line["box"][3], 16)                       # one line: the short bubble widened
        self.assertNotIn("cut", line)


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Resend(unittest.TestCase):
    """Resend (stock menu_resend) in a message's Options: only for one that certainly did not go."""
    OPTIONS = "30:400,28:1500,103:300,103:300,103:300,139:1200"         # the oldest message's Options

    def test_offered_and_sent_only_for_failed(self):
        for row, offered in ((ROWS[0], True), (ROWS[1], False), (ROWS[2], False), (ROWS[3], False), (ROWS[4], False)):
            items, _ = screen(self.OPTIONS, [row], "5")
            self.assertEqual("Resend" in [i["text"] for i in items], offered, row[2])
        _, jobs = screen(self.OPTIONS + ",28:800", [ROWS[0]], "6")         # Resend (first)
        self.assertEqual(jobs, ["flip-message resend " + ROWS[0][0]])
        items, _ = screen(self.OPTIONS, [ROWS[0]], "5", kind="mms")         # a failed picture message too
        self.assertIn("Resend", [i["text"] for i in items])


if __name__ == "__main__":
    unittest.main()
