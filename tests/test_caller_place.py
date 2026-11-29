"""The call page says where a call is from: under a contact's name the number that is calling, under a number
that is no contact its place when the table knows it (stock's dialer shows the geocoder's description). On the
real ARM interface with calls fed through the radio's event file. Numbers are fictional (555-01xx lines)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
TABLE = ROOT / "tools/ux/nanp/nanp.bin"


def ringing(number, mcc="311", table=True):
    """The texts of the call page while NUMBER rings."""
    with tempfile.TemporaryDirectory(prefix="place-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        (work / "device").mkdir(); (work / "settings").mkdir()
        if mcc:
            (work / "device/serving-mcc").write_text(mcc + "\n")
        for name in ("call_sound", "call_vibration"):
            (work / "settings" / name).write_text("0\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIP_DEVICE_DIR=str(work / "device"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="5", FLIPUI_KEYSCRIPT="0:3500",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIPUI_EVENTS=str(work / "events"),
                   FLIP_NANP_DB=str(TABLE if table else work / "no-table"), FLIP_LOCK_DIR=str(work / "lock"))
        def call():
            time.sleep(1.6)
            with (work / "events").open("a") as out:
                out.write(f'{int(time.time())} +FLIPCALLID: 1,0123456789abcdef.1\n{int(time.time())} +FLIPCALL: 4,1,1,"{number}"\n')
        feeder = threading.Thread(target=call); feeder.start()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        feeder.join()
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        return final["page"]["title"], [i["text"] for i in final["items"] if i.get("text") and i.get("role") is None]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm") and TABLE.is_file(), "needs build/gui/flip-ui, qemu-arm and the table")
class WhereFrom(unittest.TestCase):
    def test_a_number_that_is_no_contact_shows_its_place(self):
        title, texts = ringing("+12125550100")
        self.assertEqual(title, "Incoming call"); self.assertEqual(texts[-2:], ["+12125550100", "New York, NY"])
        _, texts = ringing("+19075550100")
        self.assertEqual(texts[-2:], ["+19075550100", "Alaska"])   # the area code's region when the exchange is not a real one

    def test_a_contact_shows_which_number_is_calling_and_no_place(self):
        _, texts = ringing("+15550100100")                          # Alex Rivera of the fixtures
        self.assertEqual(texts[-2:], ["Alex Rivera", "+15550100100"])   # the name, the number, nothing after

    def test_no_line_when_nothing_is_known(self):
        for number, mcc in (("+442079460000", "311"), ("+15550100199", "311"), ("2125550100", "425"), ("2125550100", "")):
            with self.subTest(number=number, mcc=mcc):
                _, texts = ringing(number, mcc=mcc)
                self.assertEqual(texts[-1], number)                 # the number, and no line under it
        _, texts = ringing("+12125550100", table=False)             # the table is missing: no line, the call still shows
        self.assertEqual(texts[-1], "+12125550100")

    def test_ten_digits_are_north_american_only_on_a_north_american_network(self):
        _, texts = ringing("2125550100", mcc="311")
        self.assertEqual(texts[-2:], ["2125550100", "New York, NY"])
        _, texts = ringing("2125550100", mcc="302")                 # Canada: the same plan
        self.assertEqual(texts[-1], "New York, NY")


def details(number, mcc="311"):
    """Call history > the first call's Options > Details, the first call being one from NUMBER."""
    with tempfile.TemporaryDirectory(prefix="place-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        (work / "device").mkdir(); (work / "device/serving-mcc").write_text(mcc + "\n")
        log = work / "mock/flip-call-log.list-ui"
        first = log.read_text().splitlines()[0].split("\t")
        first[0], first[4] = "f" * 32, number                        # the same kind of row, another caller
        log.write_text("\t".join(first) + "\n" + log.read_text())
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_DEVICE_DIR=str(work / "device"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="9", FLIPUI_STATE_DUMP=str(work / "dump"),
                   FLIPUI_KEYSCRIPT="231:1200,139:1500,139:900", FLIP_CONTACTS=str(work / "contacts"), FLIP_NANP_DB=str(TABLE),
                   FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        options = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        rows = [i["text"] for i in options["items"] if i.get("text") and i.get("role") is None and len(i["text"]) > 2]
        downs = rows[rows.index("Call") if "Call" in rows else 0:].index("Details")
        env["FLIPUI_KEYSCRIPT"] = "231:1200,139:1500,139:900" + ",108:200" * downs + ",28:900"
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        return final["page"]["title"], [i["text"] for i in final["items"] if i.get("text") and i.get("role") is None]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm") and TABLE.is_file(), "needs build/gui/flip-ui, qemu-arm and the table")
class CallDetails(unittest.TestCase):
    def test_details_of_a_call_from_a_number_that_is_no_contact_say_where_it_is_from(self):
        title, texts = details("+12125550100")
        self.assertEqual(title, "Details"); self.assertIn("Location", texts)
        self.assertEqual(texts[texts.index("Location") + 1], "New York, NY")
        self.assertNotIn("Number", texts)                              # its Name row is the number already

    def test_no_location_row_for_a_contact_or_an_unknown_place(self):
        for number in ("+15550100100", "+15550100199", "+442079460000"):
            with self.subTest(number=number):
                title, texts = details(number)
                self.assertEqual(title, "Details"); self.assertNotIn("Location", texts)


if __name__ == "__main__":
    unittest.main()
