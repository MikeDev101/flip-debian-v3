"""About phone as stock's list (docs/ui/about-phone.md, part 1): Hardware information and Software information with
their rows from the facts tool, "Unavailable" for what the phone cannot give, and the shared information row's two
layouts (a short value beside its label, a long one under it). The real ARM interface; the facts are the preview
fixtures' (fictional addresses)."""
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
ABOUT = "28,7,28:900," + ",".join(["108:120"] * 8) + ",28:900"     # Menu, Settings, its last row: About phone
OK, DOWN = "28:1200", "108:300"


def run(keys, drop=(), identity=None, status=None):
    """(page title, [(label, value, label box, value box)] of the page's information rows, the page's other texts)."""
    with tempfile.TemporaryDirectory(prefix="about-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        facts = work / "mock/flip-settings-info"
        facts.write_text("".join(line + "\n" for line in facts.read_text().splitlines() if line.split("\t")[0] not in drop))
        if identity is not None:
            (work / "mock/flip-device-identity").write_text(identity)
        if status is not None:
            (work / "mock/flip-device-identity.status").write_text(status)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="9", FLIPUI_KEYSCRIPT=keys + ",0:600",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        texts = [item for item in final["items"] if item.get("kind") == "text" and item.get("role") is None and len(item.get("text", "")) > 1
                 and item["box"][1] > 40]                          # below the status and title bars
        return final["page"]["title"], texts


def rows(texts):
    """The page's texts as (label, value) pairs in order, with their boxes."""
    return [(a["text"], b["text"], a["box"], b["box"]) for a, b in zip(texts[0::2], texts[1::2])]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class AboutPhone(unittest.TestCase):
    def test_about_phone_is_a_list_of_pages(self):
        title, texts = run(ABOUT)
        self.assertEqual(title, "About phone")
        self.assertEqual([item["text"] for item in texts],
                         ["My phone number", "+15550100199", "Status", "Hardware information", "Software information",
                          "Legal info", "E-Label"])                       # the fixtures' fictional number

    def test_a_sim_without_a_number_reads_unknown_and_no_tool_no_number(self):
        _, texts = run(ABOUT, identity="number\t\n")
        self.assertEqual([item["text"] for item in texts][:2], ["My phone number", "Unknown"])       # stock's word
        _, texts = run(ABOUT, identity="#exit 1\n")                # the tool failed: the same, never a stale number
        self.assertEqual([item["text"] for item in texts][:2], ["My phone number", "Unknown"])

    def test_status(self):
        title, texts = run(ABOUT + "," + OK)                       # the first row that opens: Status
        self.assertEqual(title, "Status")
        self.assertEqual([(label, value) for label, value, _, _ in rows(texts)],
                         [("IMEI", "001010123456789"), ("ICCID", "8901000000000000019"), ("IMS registration state", "Registered")])
        _, texts = run(ABOUT + "," + OK, status="imei\t\niccid\t\nims\t\n")           # nothing could be read
        self.assertEqual([value for _, value, _, _ in rows(texts)], ["Unavailable"] * 3)
        _, texts = run(ABOUT + "," + OK, status="#exit 1\n")                             # the tool failed
        self.assertEqual([value for _, value, _, _ in rows(texts)], ["Unavailable"] * 3)

    def test_hardware_information(self):
        title, texts = run(ABOUT + "," + DOWN + "," + OK)
        self.assertEqual(title, "Hardware information")
        found = rows(texts)
        self.assertEqual([(label, value) for label, value, _, _ in found],
                         [("Model number", "4058G"), ("Up time", "101:02:03"), ("Wi-Fi MAC address", "02:00:00:aa:bb:cc"),
                          ("Bluetooth address", "Unavailable")])       # the fixtures' Bluetooth is off
        beside = {label: abs(a[1] - b[1]) <= 3 for label, _, a, b in found}        # label and value on one line
        self.assertTrue(beside["Model number"] and beside["Up time"])
        self.assertFalse(beside["Wi-Fi MAC address"])              # too long for one line: the value is under its label
        label, value = next((a, b) for name, _, a, b in found if name == "Wi-Fi MAC address")
        self.assertGreater(value[1], label[1]); self.assertLessEqual(abs(value[0] - label[0]), 2)
        for _, _, a, b in found:                                   # everything inside the 240-pixel screen
            self.assertLessEqual(a[0] + a[2], 240); self.assertLessEqual(b[0] + b[2], 240)

    def test_software_information(self):
        title, texts = run(ABOUT + "," + DOWN + "," + DOWN + "," + OK)
        self.assertEqual(title, "Software information")
        self.assertEqual([(label, value) for label, value, _, _ in rows(texts)],
                         [("Baseband version", "MOLY.LR12A.R3.MP.V000.P0"), ("Kernel version", "4.14.186"), ("Software version", "Debian 13.7"),
                          ("Release", "v1.2.0"), ("Stock firmware", "UPEJ")])

    def test_what_the_phone_cannot_give_reads_unavailable(self):
        _, texts = run(ABOUT + "," + DOWN + "," + OK, drop=("model", "wifi_mac"))
        self.assertEqual([(label, value) for label, value, _, _ in rows(texts)][:3:2], [("Model number", "Unavailable"), ("Wi-Fi MAC address", "Unavailable")])
        _, texts = run(ABOUT + "," + DOWN + "," + DOWN + "," + OK, drop=("firmware",))
        self.assertEqual(rows(texts)[4][:2], ("Stock firmware", "Unavailable"))
        _, texts = run(ABOUT + "," + DOWN + "," + DOWN + "," + OK, status="#exit 1\n")      # no answer from the modem: no row
        self.assertEqual(rows(texts)[0][:2], ("Kernel version", "4.14.186"))


if __name__ == "__main__":
    unittest.main()
