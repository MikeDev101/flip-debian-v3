"""Add to contacts from a number (call log, Messages: stock GcsDialer and FPMessaging menu_add_to_contacts) saves the
new contact with that number. It failed with "Could not save contacts": the editor gave the pre-filled number an
origin in a contact that did not exist yet, which the store refuses (found on the phone)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
BINARY = REPO / "build/gui/flip-ui"


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class AddNumberToContacts(unittest.TestCase):
    def test_from_the_call_log(self):
        # dialer, History, the third call (+15550100199, no contact), Options, Add to contacts, a name, Save
        keys = "231:1200,139:1500,108,108:400,139:900,108,108:400,28:1200,523:300,9:150,9:150,9:1500,7:1500,28:1500"
        with tempfile.TemporaryDirectory(prefix="add-number-") as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, "-I", str(REPO / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                           stdout=subprocess.DEVNULL)
            (work / "settings").mkdir()
            env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                       FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="13",
                       FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"),
                       FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
            subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            final = json.loads((work / "dump").read_text().splitlines()[-1])
            toasts = [i.get("text") for i in final["items"] if i.get("role") == "toast"]
            self.assertIn("\tvm\t", (work / "contacts").read_text())
            self.assertIn("m:+15550100199", (work / "contacts").read_text())
            self.assertEqual(toasts, ["Contact saved"])


if __name__ == "__main__":
    unittest.main()
