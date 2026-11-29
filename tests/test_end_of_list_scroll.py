"""What lies under a page's last row that takes the focus can be reached. Settings > Network > Mobile network has
two switches and five facts; the last facts are below the page, and nothing used to scroll to them.
Down at the last switch now scrolls on a step at a time (as stock's ListView does for rows that cannot be
selected), stays at the end, and a switch scrolled out of view is not acted on. The real ARM interface."""
import json
import re
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
MOBILE = "28,7,28,28:600,108,108,108,28:900"                      # Settings, Network, its fourth row: Mobile network
DOWN, UP, OK = "108:450", "103:450", "28:900"


def run(*keys):
    """(page title, {text: how it is cut}, the focused row's title, the centre key's word)."""
    with tempfile.TemporaryDirectory(prefix="end-scroll-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="10", FLIPUI_KEYSCRIPT=",".join((MOBILE,) + keys + ("0:700",)),
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        cut = {item["text"]: item.get("cut") for item in final["items"] if item.get("kind") == "text" and item.get("role") is None
               and not re.fullmatch(r"\d{1,2}:\d{2}( [AP]M)?|.*%", item["text"])}   # not the status bar's clock and battery
        focused = next((item["text"] for item in final["items"] if item.get("focused") and len(item.get("text", "")) > 2), None)
        centre = next((item.get("text", "") for item in final["items"] if item.get("role") == "soft-middle"), None)
        return final["page"]["title"], cut, focused, centre


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class EndOfList(unittest.TestCase):
    def test_as_opened_the_last_fact_is_below_the_page(self):
        title, cut, focused, centre = run()
        self.assertEqual((title, focused, centre), ("Mobile network", "Mobile data", "Change"))
        self.assertIsNone(cut["Roaming"]); self.assertEqual(cut["MMS APN"], "all")       # what the test below relies on

    def test_down_at_the_last_switch_scrolls_on_to_the_facts_and_stays_at_the_end(self):
        title, cut, focused, centre = run(DOWN, DOWN, DOWN)        # Roaming, then two steps
        self.assertEqual((title, focused), ("Mobile network", "Roaming"))
        self.assertIsNone(cut["MMS APN"]); self.assertIsNone(cut["IMS APN"])           # the last facts are on the page
        self.assertEqual(run(DOWN, DOWN, DOWN, DOWN, DOWN, DOWN, DOWN)[1], cut)          # more presses: the same place

    def test_a_switch_scrolled_out_of_view_is_not_acted_on(self):
        title, cut, focused, centre = run(DOWN, DOWN, DOWN)
        self.assertEqual(cut["Roaming"], "all"); self.assertEqual(centre, "")           # nothing is offered for it
        title, cut, _, _ = run(DOWN, DOWN, DOWN, OK)
        self.assertEqual(title, "Mobile network")                  # not "Allow data roaming?"
        title, _, _, _ = run(DOWN, OK)                             # with Roaming on the page OK asks, as before
        self.assertEqual(title, "Allow data roaming?")

    def test_up_comes_back_to_the_switch_and_then_moves_on(self):
        title, cut, focused, centre = run(DOWN, DOWN, DOWN, UP)
        self.assertEqual((focused, centre), ("Roaming", "Change")); self.assertIsNone(cut["Roaming"])
        _, cut, focused, _ = run(DOWN, DOWN, DOWN, UP, UP)
        self.assertEqual(focused, "Mobile data"); self.assertIsNone(cut["Mobile data"])
        _, cut, focused, _ = run(UP, UP)                           # at the first row with nothing above: nothing moves
        self.assertEqual(focused, "Mobile data"); self.assertIsNone(cut["Mobile data"])


if __name__ == "__main__":
    unittest.main()
