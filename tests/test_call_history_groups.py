"""Call history groups consecutive calls of one number into one row, as stock's GcsDialer (CallLogGroupBuilder;
docs/ui/call-history-groups.md): the kinds and days of the calls do not matter, another number in between does,
an unknown number never groups, and a number written with or without its country prefix is the same. Details of a
group lists each call; Delete and Select-delete take every call of the group. The real ARM interface over a
synthetic call log (fictional numbers); the delete job (one flip-call-log run for the whole selection) is read from the job log."""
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
HISTORY = "231:1200,139:1500"                                     # Call opens Phone; its left key, History
DOWN, OK, LEFT = "108:300", "28:1200", "139:1200"
A, B = "+15550100100", "+15550100101"
LOG = [("a1", "incoming", "Missed", "10:18 AM", A, ""),           # A three times: missed, received, outgoing
       ("a2", "incoming", "Received", "9:40 AM", A, "65"),
       ("a3", "outgoing", "Outgoing", "Yesterday", "5550100100", "12"),   # without the country prefix, a day earlier
       ("b1", "incoming", "Received", "Nov 18", B, "30"),          # another number between
       ("a4", "incoming", "Missed", "Nov 17", A, ""),              # A again: a group of its own
       ("c1", "incoming", "Missed", "Nov 16", "", ""),             # unknown numbers never group (ids are hex, as the store's)
       ("c2", "incoming", "Missed", "Nov 16", "", "")]


def ident(name):
    return name.ljust(32, "0")


def run(keys):
    """(title, the rows' texts, the page's other texts, the call-log jobs run)."""
    with tempfile.TemporaryDirectory(prefix="call-groups-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        (work / "mock/flip-call-log.list-ui").write_text("".join("\t".join((ident(r[0]),) + r[1:]) + "\n" for r in LOG))
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="24", FLIPUI_KEYSCRIPT=HISTORY + "," + keys + ",0:700",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIPUI_JOB_LOG=str(work / "jobs"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        texts = [i["text"] for i in final["items"] if i.get("kind") == "text" and i.get("role") is None and len(i.get("text", "")) > 1
                 and i["box"][1] > 40]
        jobs = (work / "jobs").read_text().splitlines() if (work / "jobs").exists() else []
        runs = [line.split()[2:] for line in jobs if "flip-call-log delete " in line]
        assert len(runs) <= 1, runs                                         # one run for the whole selection
        deleted = [word[:2] for run in runs for word in run]
        return final["page"]["title"], texts, deleted


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Groups(unittest.TestCase):
    def test_the_rows(self):
        title, texts, _ = run("0:300")
        self.assertEqual(title, "Call history")
        self.assertEqual(texts, ["Alex Rivera", "(3)  10:18 AM", "Morgan Chen", "Nov 18", "Alex Rivera", "Nov 17",
                                 "Unknown number", "Nov 16", "Unknown number", "Nov 16"])     # the count beside the time

    def test_details_of_a_group_list_each_call(self):
        title, texts, _ = run(f"{LEFT},{DOWN},{DOWN},{OK}")              # Options: Call, Send message, Details
        self.assertEqual(title, "Details")
        for kind, when in (("Missed", "10:18 AM"), ("Incoming", "9:40 AM · 1:05"), ("Outgoing", "Yesterday · 0:12")):
            self.assertIn(kind, texts); self.assertIn(when, texts)

    def test_delete_on_a_group_takes_every_call_of_it(self):
        title, texts, _ = run(f"{LEFT},{DOWN},{DOWN},{DOWN},{DOWN},{DOWN},{OK}")   # ... Details, Select, Block number, Delete
        self.assertEqual(title, "Delete calls?"); self.assertIn("3 calls", texts)
        _, _, deleted = run(f"{LEFT},{DOWN},{DOWN},{DOWN},{DOWN},{DOWN},{OK},139:2500")
        self.assertEqual(sorted(deleted), ["a1", "a2", "a3"])

    def test_a_long_group_is_deleted_whole(self):
        """Forty calls of one number: the row counts 40 and Delete takes all 40 (a cap of 30 cut it, found on the
        phone with a group of 35)."""
        global LOG
        kept = LOG
        try:
            LOG = [(f"{n:02x}", "incoming", "Missed", "Nov 10", A, "") for n in range(1, 41)]
            title, texts, _ = run(f"{LEFT},{DOWN},{DOWN},{DOWN},{DOWN},{DOWN},{OK}")
            self.assertEqual(title, "Delete calls?"); self.assertIn("40 calls", texts)
            _, _, deleted = run(f"{LEFT},{DOWN},{DOWN},{DOWN},{DOWN},{DOWN},{OK},139:6000")
            self.assertEqual(len(deleted), 40)
        finally:
            LOG = kept

    def test_a_single_call_is_deleted_alone(self):
        _, _, deleted = run(f"{DOWN},{LEFT},{DOWN},{DOWN},{DOWN},{DOWN},{DOWN},{OK},139:2500")    # Morgan Chen's row
        self.assertEqual(deleted, ["b1"])

    def test_select_delete_counts_calls(self):
        select = f"{LEFT},{DOWN},{DOWN},{DOWN},{OK}"                        # Options ... Select
        keys = select + f",{OK},{DOWN},{OK},{LEFT},{DOWN},{OK}"             # tick the group and Morgan; Options: Select all, Delete
        title, texts, _ = run(keys)
        self.assertEqual(title, "Delete calls?"); self.assertIn("4 calls", texts)
        _, _, deleted = run(keys + ",139:3000")
        self.assertEqual(sorted(deleted), ["a1", "a2", "a3", "b1"])


if __name__ == "__main__":
    unittest.main()
