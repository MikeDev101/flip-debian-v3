"""Call history Select mode (stock GcsDialer: Select / Deselect, Select all) on the shared multi-select, on the real
ARM interface: ticks on the chosen calls, Select all, Delete asks once and runs flip-call-log delete once per call,
in turn; Back leaves the mode and the calls' own icons come back."""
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
# the dialer, History; the first call (Alex Rivera, a contact): Options Call, Send message, Details, Select
SELECT = "231:1200,139:1500,139:900,108,108,108:300,28:1500"


def run(keys, seconds="9"):
    with tempfile.TemporaryDirectory(prefix="history-select-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        (work / "mock/flip-call-log.delete").write_text("")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"), FLIPUI_JOB_LOG=str(work / "jobs"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [i["text"] for i in final["items"] if i.get("text") and i["box"][1] >= 36]
        jobs = [l for l in (work / "jobs").read_text().splitlines() if l.startswith("flip-call-log delete")] \
            if (work / "jobs").exists() else []
        return final.get("page", {}).get("title"), texts, jobs


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class CallHistorySelect(unittest.TestCase):
    def test_select_and_tick(self):
        title, texts, _ = run(SELECT + ",28:900")
        self.assertEqual(title, "Call history"); self.assertIn("Deselect", texts)

    def test_delete_two_one_question_one_run(self):
        keys = SELECT + ",28,108,108,28:600,139:1200,108:300,28:1200"            # the 1st and 3rd; Options, Delete
        title, texts, jobs = run(keys, "11")
        self.assertEqual(title, "Delete calls?"); self.assertIn("2 calls", texts); self.assertEqual(jobs, [])
        title, texts, jobs = run(keys + ",139:1500", "12")
        self.assertEqual(len(jobs), 1)                                          # both calls in one run, one commit
        ids = jobs[0].split()[2:]
        self.assertEqual(len(ids), 2); self.assertNotEqual(ids[0], ids[1])
        self.assertIn("Calls deleted", texts)

    def test_select_all_and_back(self):
        title, texts, _ = run(SELECT + ",139:1200,28:1200", "11")               # Select all: Deselect on the focused
        self.assertIn("Deselect", texts)
        title, texts, _ = run(SELECT + ",28,158:1500", "10")                     # Back: the calls as they were
        self.assertNotIn("Deselect", texts); self.assertNotIn("Select", texts)


if __name__ == "__main__":
    unittest.main()
