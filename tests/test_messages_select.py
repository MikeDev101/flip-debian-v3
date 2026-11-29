"""Messages list Select mode (stock FPMessaging "Select thread", conversation_multi_select_menu: Delete) on the
shared multi-select, on the real ARM interface: ticks on the chosen conversations, Select all, Delete asks once and
runs flip-message delete-thread once per selected conversation, in turn; Back leaves the mode."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
THREADS = "".join(f"{c * 64}\t{n:032d}\t{state}\t10:2{n} AM\t+1555010010{n}\tHello {n}\n"
                  for n, (c, state) in enumerate((("a", "Read"), ("b", "Read"), ("c", "Read")), 1))
SELECT = "30:1500,139:900,108,108,108:300,28:1500"    # Messages, Options: New, Call, Mark all messages as read (the
#   fixture has unread messages; the first conversation is a contact, so no Add to contacts), Select


def run(keys, seconds="9"):
    with tempfile.TemporaryDirectory(prefix="messages-select-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        (work / "mock/flip-message.threads-ui").write_text(THREADS)
        (work / "mock/flip-message.delete-thread").write_text("DELETED\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"), FLIPUI_JOB_LOG=str(work / "jobs"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [i["text"] for i in final["items"] if i.get("text") and i["box"][1] >= 36]
        jobs = [l for l in (work / "jobs").read_text().splitlines() if "delete-thread" in l] if (work / "jobs").exists() else []
        return final.get("page", {}).get("title"), texts, jobs


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class MessagesSelect(unittest.TestCase):
    def test_select_and_tick(self):
        _, texts, _ = run(SELECT + ",28:900")
        self.assertIn("", texts); self.assertIn("Deselect", texts)

    def test_delete_two_one_question_two_jobs_in_turn(self):
        title, texts, jobs = run(SELECT + ",28,108,108,28:600,139:1200,108:300,28:1200", "11")   # 1st and 3rd; Delete
        self.assertEqual(title, "Delete conversations?"); self.assertIn("2 conversations", texts); self.assertEqual(jobs, [])
        title, texts, jobs = run(SELECT + ",28,108,108,28:600,139:1200,108:300,28:1200,139:1500", "11")   # the toast still up
        self.assertEqual([j.split()[4] for j in jobs], ["a" * 64, "c" * 64])
        self.assertIn("Conversations deleted", texts)

    def test_select_all_and_back(self):
        title, texts, _ = run(SELECT + ",139:1200,28:1200", "11")                                # Select all
        self.assertEqual(texts.count(""), 3)
        title, texts, _ = run(SELECT + ",28,158:1200", "10")                                      # Back
        self.assertNotIn("", texts); self.assertIn("Open", texts)


if __name__ == "__main__":
    unittest.main()
