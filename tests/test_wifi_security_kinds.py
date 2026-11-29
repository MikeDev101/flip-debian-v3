"""The Wi-Fi list and the kinds of security the backend's scan names (tools/platform/wifi/flip-wifi-config): Details
shows the kind in stock's words and, for the connected network, the phone's address; a network this phone cannot
join (WPA3 only, WEP, Enterprise, Enhanced Open) opens its Details with "Not supported" and no password is asked
or connection tried; the others behave as before. The real ARM interface; names and address are fictional."""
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
WIFI = "28,7,28,28,108,108,28:900"                                # as capture 03-wifi: Settings, Network, the list
DOWN, OK = "108:300", "28:1200"
ROWS = (("Joined", "psk", "saved", "connected"), ("Pass", "psk", "new", "-"), ("Both", "psk-sae", "new", "-"), ("Free", "open", "new", "-"),
        ("Three", "sae", "new", "-"), ("Old", "wep", "new", "-"), ("Work", "eap", "new", "-"), ("Owe", "owe", "new", "-"), ("Odd", "secured", "new", "-"))
WORDS = {"psk": "WPA/WPA2-Personal", "psk-sae": "WPA2/WPA3-Personal", "open": "None", "sae": "WPA3-Personal", "wep": "WEP",
         "eap": "WPA/WPA2/WPA3-Enterprise", "owe": "Enhanced Open", "secured": "Secured"}        # stock Settings wifi_security_*
ADDRESS = "192.0.2.23"                                           # a documentation address (RFC 5737)


def pick(row, address=ADDRESS, extra=""):
    """Open the list, go down to ROW, press OK: (page title, texts shown, toasts seen, Wi-Fi jobs run)."""
    with tempfile.TemporaryDirectory(prefix="wifi-kinds-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        (work / "mock/flip-wifi.scan").write_text(extra + "".join(
            "%d\t%s\t%s\t%s\t%s\t%s\n" % (-40 - 4 * n, name.encode().hex(), kind, saved, connected, name)
            for n, (name, kind, saved, connected) in enumerate(ROWS)))
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="9", FLIPUI_JOB_LOG=str(work / "jobs"),
                   FLIPUI_KEYSCRIPT=",".join([WIFI] + [DOWN] * row + [OK, "0:500"]),
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
        env.pop("FLIPUI_WIFI_ADDRESS", None)
        if address:
            env["FLIPUI_WIFI_ADDRESS"] = address
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        states = [json.loads(line) for line in (work / "dump").read_text().splitlines()]
        final = states[-1]
        shown = [item["text"] for item in final["items"] if item.get("kind") in ("text", "field") and item.get("role") is None and item.get("text")]
        toasts = sorted({item["text"] for state in states for item in state["items"] if item.get("role") == "toast"})
        jobs = [line for line in (work / "jobs").read_text().splitlines() if "flip-wifi" in line] if (work / "jobs").exists() else []
        return final["page"]["title"], shown, toasts, jobs


def tried(jobs):
    return [job for job in jobs if " connect" in job or " join" in job]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class SecurityKinds(unittest.TestCase):
    def test_the_connected_network_says_its_kind_and_the_address(self):
        title, shown, toasts, _ = pick(0)
        self.assertEqual(title, "Joined")
        self.assertIn("Security", shown); self.assertIn(WORDS["psk"], shown)
        self.assertEqual(shown[shown.index("IP address") + 1], ADDRESS)
        self.assertEqual(toasts, [])
        _, shown, _, _ = pick(0, address=None)                     # no address yet: no empty row
        self.assertNotIn("IP address", shown); self.assertIn(WORDS["psk"], shown)

    def test_a_network_that_cannot_be_joined_says_so_and_nothing_is_tried(self):
        for row, (name, kind, _, _) in enumerate(ROWS):
            if kind not in ("sae", "wep", "eap", "owe"):
                continue
            with self.subTest(kind=kind):
                title, shown, toasts, jobs = pick(row)
                self.assertEqual(title, name)                      # its Details, not a password page
                self.assertIn(WORDS[kind], shown)
                self.assertEqual(toasts, ["Not supported"])
                self.assertNotIn("IP address", shown)
                self.assertEqual(tried(jobs), [])

    def test_the_networks_that_can_be_joined_behave_as_before(self):
        for row, (name, kind, _, _) in enumerate(ROWS):
            if kind in ("psk", "psk-sae", "secured") and name != "Joined":
                with self.subTest(kind=kind):
                    title, shown, toasts, jobs = pick(row)         # the password page; nothing tried before a password
                    self.assertEqual(title, name); self.assertNotIn("Security", shown); self.assertEqual(toasts, [])
                    self.assertEqual(tried(jobs), [])
        title, _, toasts, jobs = pick([name for name, *_ in ROWS].index("Free"))        # open: connects at once
        self.assertTrue(tried(jobs), jobs); self.assertNotIn("Not supported", toasts)

    def test_a_row_with_a_kind_nobody_knows_is_left_out_and_the_rest_stay(self):
        strange = "-30\t" + b"Strange".hex() + "\twpa9\tnew\t-\tStrange\n"       # the strongest, first in the answer
        title, shown, _, _ = pick(0, extra=strange)
        self.assertEqual(title, "Joined")                          # the first row is still the first known network
        self.assertNotIn("Strange", shown)


if __name__ == "__main__":
    unittest.main()
