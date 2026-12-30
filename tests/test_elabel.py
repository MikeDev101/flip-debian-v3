"""The E-Label (docs/ui/regulatory.md), stock TctElabelInfoActivity: *#07# as typed opens it, so does About phone's
last entry; its rows in stock's order with stock's words for what cannot be read; the Canada IC row only where the
model has one; under the rows the two pictograms the build extracts from the phone's own firmware, drawn in the text
colour, and nothing in their place when they are not there. The real ARM interface on the preview fixtures (fictional
identities; the pictograms are the fixtures' synthetic stand-ins, never stock's)."""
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
CODE = "0:1500,522:250,523:250,11:250,8:250,523:1500"               # *#07# typed on Home's keypad
ABOUT = "28,7,28:900," + ",".join(["108:120"] * 12) + ",28:900"     # Menu, Settings, its last row: About phone
DOWN, OK = "108:300", "28:1200"
END = ",".join([DOWN] * 8)                                          # scrolled to the end: the pictograms
ROWS = [("Model number", "4058G"), ("Date of Manufacture", "20260105"), ("CU reference", "4058G-2A9CUS1"),
        ("Bluetooth Declaration ID", "D044937"), ("FCC ID", "2ACCJN059"), ("Serial number", "0123456789ABCDEF"),
        ("IMEI", "001010123456789")]                                  # build/gui/mock/flip-device-identity.label


def run(keys, label=None, marks=True, seconds="9", theme="light"):
    """(page title, its texts below the bars, its pictures 48 x 48, the main display's pixels, the final dump)."""
    with tempfile.TemporaryDirectory(prefix="elabel-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        if label is not None:
            (work / "mock/flip-device-identity.label").write_text(label)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds, FLIPUI_KEYSCRIPT=keys + ",0:600",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"),
                   FLIP_REGULATORY=str(work / ("regulatory" if marks else "absent")), FLIPUI_THEME=theme)
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        texts = [item for item in final["items"] if item.get("kind") == "text" and item.get("role") is None and len(item.get("text", "")) > 1
                 and item["box"][1] > 40]
        pictures = [item["box"] for item in final["items"] if item.get("kind") == "picture" and item["box"][2:] == [48, 48]]
        return final["page"]["title"], [item["text"] for item in texts], pictures, (work / "fb0").read_bytes(), final


def pixel(fb, x, y):
    return fb[(y * 256 + x) * 4:(y * 256 + x) * 4 + 3]                # 240 x 320 in a 256-wide 32-bit buffer


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class ELabel(unittest.TestCase):
    def test_star_hash_07_opens_it_at_once_with_stock_rows(self):
        title, texts, _, _, final = run(CODE)
        self.assertEqual(title, "E-Label")
        self.assertEqual(texts[:6], [text for row in ROWS[:3] for text in row])        # the first rows, on screen
        self.assertEqual([item["text"] for item in final["items"] if item.get("role") == "soft-middle"], ["OK"])

    def test_ok_closes_it_back_to_the_cleared_dialler(self):
        title, _, _, _, final = run(CODE + "," + OK)
        self.assertEqual(title, "Phone")
        self.assertEqual([item.get("text") for item in final["items"] if item.get("kind") == "field"], [""])

    def test_about_phone_last_entry_opens_it(self):
        title, texts, _, _, _ = run(ABOUT)
        self.assertEqual(texts[-2:], ["Legal info", "E-Label"])    # stock's last entry, after Legal info
        title, texts, _, _, _ = run(ABOUT + "," + ",".join([DOWN] * 4) + "," + OK)
        self.assertEqual(title, "E-Label")
        self.assertEqual(texts[:2], ["Model number", "4058G"])

    def test_every_row_and_both_pictograms_in_the_text_colour(self):
        for theme, darker in (("light", True), ("dark", False)):
            title, texts, pictures, fb, _ = run(CODE + "," + END, theme=theme)
            self.assertEqual(title, "E-Label")
            self.assertEqual(texts[-4:], [text for row in ROWS[-2:] for text in row])     # Canada IC: none, no row
            self.assertNotIn("Canada IC", texts)
            self.assertEqual(len(pictures), 2)
            for x, y, w, h in pictures:
                self.assertTrue(0 <= x and x + w <= 240 and 40 < y and y + h <= 290, (x, y))
                background = sum(pixel(fb, x, y))                    # a clear corner of the synthetic mark
                inked = [sum(pixel(fb, x + i, y + j)) for j in range(h) for i in range(w)]
                drawn = [value for value in inked if abs(value - background) > 200]
                self.assertGreater(len(drawn), 150, theme)              # the mark is there, in the text colour:
                self.assertTrue(all((value < background) == darker for value in drawn), theme)   # dark on light, light on dark

    def test_a_model_with_a_canada_ic_shows_its_row(self):
        label = (ROOT / "build/gui/mock/flip-device-identity.label").read_text().replace("canada_ic\t\n", "canada_ic\t9238A-0112\n")
        _, texts, _, _, _ = run(CODE + "," + END, label=label)
        self.assertEqual(texts[-2:], ["Canada IC", "9238A-0112"])

    def test_without_the_pictograms_nothing_stands_in(self):
        _, texts, pictures, _, final = run(CODE + "," + END, marks=False)
        self.assertEqual(pictures, [])
        self.assertEqual(texts[-2:], list(ROWS[-1]))
        self.assertFalse([item for item in final["items"] if item.get("kind") == "picture" and item["box"][1] > 40])

    def test_a_label_without_the_tcl_rows_and_with_the_fcc_statement(self):
        import importlib.machinery
        sys.path[:0] = [str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"), str(ROOT / "tools/telephony/voicemail-dial")]
        tool = importlib.machinery.SourceFileLoader("identity", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-device-identity")).load_module()
        rows = [("Model number", "V3"), ("FCC ID", "2ADLJ-V3"), ("Serial number", "SYNTH0000000001"), ("IMEI", "001010123456789"),
                ("Hearing aid rating", "M4/T3"), ("SAR, head", "0.69 W/kg"), ("SAR, body", "0.79 W/kg at 1.0 cm"), ("FCC part 15", tool.PART15)]
        keys = ("model", "fcc_id", "serial", "imei", "hac", "sar_head", "sar_body", "part15")
        label = "".join(f"{key}\t{value}\n" for key, (_, value) in zip(keys, rows)) + "canada_ic\t\n"
        _, texts, _, _, _ = run(CODE, label=label, marks=False)
        self.assertEqual(texts[:8], [text for row in rows[:4] for text in row])     # no date, CU reference, Bluetooth ID
        _, texts, _, _, final = run(CODE + "," + END, label=label, marks=False)
        self.assertEqual(texts[-2:], list(rows[-1]))                            # the statement, whole:
        x, y, w, h = next(item["box"] for item in final["items"] if item.get("text") == tool.PART15)
        self.assertTrue(0 <= x and x + w <= 240 and y + h <= 290 and h > 100, (x, y, w, h))      # wrapped, inside the page

    def test_what_cannot_be_read_reads_as_stock_says(self):
        values = dict(zip(*[iter(run(CODE, label="#exit 1\n")[1][:6])] * 2))     # the tool failed
        self.assertEqual(values, {"Model number": "Unavailable", "Date of Manufacture": "Unknown", "CU reference": "NA"})
        _, texts, _, _, _ = run(CODE + "," + END, label="#exit 1\n")
        self.assertEqual(texts[-4:], ["Serial number", "Unavailable", "IMEI", "Unavailable"])


if __name__ == "__main__":
    unittest.main()
