"""Settings > About phone > Legal info (docs/ui/about-phone.md, part 3): stock's entry in stock's place, listing this
system's licences: a row for each directory of the documentation tree that holds a copyright file (Debian's form), the
system's own (flipian) first, 40 rows a page with Previous and More, searchable by the keypad; each row opens its text
through the shared page of text (page_text_file), which holds one window of at most PAGE_TEXT_WINDOW bytes of a file
of any size and turns to the next or the previous window past either end. The real ARM interface on the preview
fixtures (synthetic copyright texts, tools/ui-preview-fixtures.py)."""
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
DOWN, UP, OK, BACK = "108:300", "103:300", "28:1200", "158:900"
LEGAL = ABOUT + "," + ",".join([DOWN] * 3) + "," + OK               # Status, Hardware, Software, Legal info
WINDOW = 16384                                                       # PAGE_TEXT_WINDOW (build/gui/flipui.h)
FIRST_PAGE = 40


def run(keys, docs="legal", prepare=None, seconds="9"):
    """The final state dump: (page title, texts below the bars, centre softkey, depth)."""
    with tempfile.TemporaryDirectory(prefix="legal-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        if prepare:
            prepare(work)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds, FLIPUI_KEYSCRIPT=keys + ",0:600",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"),
                   FLIP_LEGAL_DOCS=str(work / docs))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        texts = [item for item in final["items"] if item.get("kind") == "text" and item.get("role") is None and item.get("text")
                 and item["box"][1] > 40 and len(item["text"]) > 1]            # below the status and title bars; no icon glyphs
        middle = [item.get("text", "") for item in final["items"] if item.get("role") == "soft-middle"]
        return final["page"]["title"], [item["text"] for item in texts], middle[0] if middle else "", final


def packages(work):
    return sorted(path.name for path in (work / "legal").iterdir() if (path / "copyright").is_file() and path.name != "flipian")


def huge(work):
    """flipian's copyright: numbered lines, far over a megabyte (Debian's largest is about 110 kB)."""
    with (work / "legal/flipian/copyright").open("w") as out:
        for number in range(60000):
            out.write(f"line {number:05d} of a long licence text, with words enough to wrap\n")


def fixture_names():
    with tempfile.TemporaryDirectory(prefix="legal-names-") as tmp:
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), tmp], check=True, stdout=subprocess.DEVNULL)
        return packages(Path(tmp))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class LegalInfo(unittest.TestCase):
    def test_about_phone_has_stock_entry_before_e_label(self):
        title, texts, _, _ = run(ABOUT)
        self.assertEqual(title, "About phone")
        self.assertEqual(texts[-2:], ["Legal info", "E-Label"])      # stock tct_about_phone.xml's order

    def test_the_list_own_entry_first_then_every_copyright_sorted(self):
        title, texts, middle, final = run(LEGAL)
        self.assertEqual(title, "Legal info")
        self.assertEqual(middle, "Open")
        names = fixture_names()
        self.assertGreater(len(names), FIRST_PAGE)                  # the fixtures need a second page
        rows = [item.get("text") for item in final["items"] if item.get("kind") == "text" and item.get("role") is None and item["box"][1] > 40]
        self.assertEqual(rows[0], "flipian")
        self.assertNotIn("README", rows)                            # a file, not a directory
        self.assertNotIn("no-copyright", rows)                      # a directory without a copyright file
        listed = [text for text in texts if text not in ("More",)]
        self.assertEqual(listed, ["flipian"] + names[:FIRST_PAGE - 1])
        self.assertEqual(texts[-1], "More")

    def test_more_and_previous_turn_the_pages(self):
        names = fixture_names()
        more = LEGAL + "," + ",".join(["108:60"] * FIRST_PAGE) + "," + OK          # down to More, opened
        _, texts, _, _ = run(more, seconds="12")
        self.assertEqual(texts[0], "Previous")
        self.assertEqual(texts[1:], names[FIRST_PAGE - 1:])          # the rest, no More after them
        _, texts, _, _ = run(more + "," + OK, seconds="13")         # Previous (focused first) back to the first page
        self.assertEqual(texts[0], "flipian")
        self.assertEqual(texts[-1], "More")

    def test_search_covers_every_page(self):
        names = fixture_names()
        _, texts, _, _ = run(LEGAL + ",10:300,6:300")                # 9, 5 (z, l): "zlib1g" is on the second page
        expected = [name for name in names if name.startswith("zlib")]
        self.assertEqual(expected, ["zlib1g"])
        self.assertEqual(texts[-1:], expected)
        _, texts, middle, _ = run(LEGAL + ",8:300,8:300,8:300,8:300")   # 7777 matches nothing
        self.assertIn("No matches", texts)
        self.assertEqual(middle, "")

    def test_a_row_opens_its_text(self):
        title, texts, _, _ = run(LEGAL + "," + OK)
        self.assertEqual(title, "flipian")
        self.assertTrue(texts[0].startswith("Flipian (Debian for Flip Phones) on the Vortex V3\n"))
        title, texts, _, _ = run(LEGAL + "," + DOWN + "," + OK)
        self.assertEqual(title, "adduser")
        self.assertIn("Upstream-Name: adduser", texts[0])
        title, _, _, _ = run(LEGAL + "," + DOWN + "," + OK + "," + BACK)
        self.assertEqual(title, "Legal info")

    def test_unreadable_or_empty_file_says_so(self):
        title, texts, middle, _ = run(LEGAL + "," + OK, docs="legal-unreadable",
                                      prepare=lambda work: (work / "legal-unreadable/flipian/copyright").chmod(0))
        if os.geteuid() != 0:                                       # root reads a file of mode 0
            self.assertEqual((title, texts, middle), ("flipian", ["Text unavailable"], ""))
        title, texts, _, _ = run(LEGAL + "," + OK, prepare=lambda work: (work / "legal/flipian/copyright").write_text(""))
        self.assertEqual((title, texts), ("flipian", ["No text"]))
        title, texts, middle, _ = run(LEGAL, docs="absent")
        self.assertEqual((title, texts, middle), ("Legal info", ["Licences unavailable"], ""))

    def test_a_huge_file_is_read_a_window_at_a_time(self):
        def text(keys, seconds="12"):
            title, _, _, final = run(LEGAL + "," + OK + ("," + keys if keys else ""), prepare=huge, seconds=seconds)
            self.assertEqual(title, "flipian")
            shown = [item["text"] for item in final["items"] if item.get("kind") == "text" and item.get("text", "").startswith("line ")]
            self.assertEqual(len(shown), 1)                          # scrolled: its box starts above the screen
            return shown[0]
        first = text("")
        self.assertLessEqual(len(first.encode()), WINDOW)
        self.assertTrue(first.startswith("line 00000 "))
        self.assertTrue(first.endswith("wrap\n"))                    # cut at a line's end
        last_shown = int(first.rstrip("\n").split("\n")[-1].split()[1])
        down = ",".join(["108:30"] * 230)            # past the first window's end: 16 kB is about 9700 pixels, 48 a step
        second = text(down, seconds="26")
        self.assertLessEqual(len(second.encode()), WINDOW)
        number = int(second.split()[1])
        self.assertEqual(number, last_shown + 1)                     # the next window starts where the first ended
        back = text(down + "," + ",".join(["103:30"] * 60), seconds="32")
        self.assertEqual(back, first)                                # and Up past its top returns to the first


if __name__ == "__main__":
    unittest.main()
