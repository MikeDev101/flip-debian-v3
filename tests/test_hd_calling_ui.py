"""HD Calling on the Mobile network page (settings.c, tools/platform/calling/flip_calling.h) and the status bar beside
it: what a phone with the older setting opens with, what each key stores, the greyed Connection Preference, the row's
status, and the marks that follow mobile data, roaming and the Wi-Fi signal. The real ARM interface."""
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
ROW = "28,7,28,28,108,108,108,28:900,108,108:300"        # Menu, Settings, Network, Mobile network, its HD Calling row
PAGE = ROW + ",28:600"
DOWN, OK = ",108:300", ",28:500"


def run(keys, etc, device=None, modem="1 1 7 99 3", report=None, **more):
    """(the last state's text items, {setting: value} stored)"""
    with tempfile.TemporaryDirectory(prefix="hd-calling-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        for name, files in (("etc", etc), ("device", {"volte": 1} if device is None else device)):
            (work / name).mkdir()
            for file, value in files.items():
                (work / name / file).write_text("%s\n" % value)
        shutil.copy(shutil.which("sleep"), work / "flip-rild")              # the status counts only while its writer runs
        radio = subprocess.Popen([work / "flip-rild", "60"])
        (work / "modem").write_text("%d %s\n" % (radio.pid, modem))
        (work / "report").write_text((report or "") + "\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "etc"), FLIP_DEVICE_DIR=str(work / "device"),
                   FLIPUI_MODEM_STATUS=str(work / "modem"), FLIP_MOBILE_REPORT=str(work / "report"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="9",
                   FLIPUI_KEYSCRIPT=(keys + "," if keys else "") + "0:600", FLIPUI_STATE_DUMP=str(work / "dump"), **more)
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        radio.kill(); radio.wait()
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        stored = {file.name: file.read_text().strip() for file in (work / "etc").iterdir()}
        return final, stored


def texts(final, bar=False):
    return [item["text"] for item in final["items"] if item.get("text") and item.get("cut") != "all" and (item["box"][1] < 18) == bar]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class HdCalling(unittest.TestCase):
    def test_the_older_settings_open_as_what_they_meant(self):
        for old, roaming, connection in ((0, "WiFi while Roaming", "Cellular Only"), (1, "Cellular while Roaming", "Cellular Only"),
                                         (2, "WiFi while Roaming", "Cellular Only"), (3, "WiFi while Roaming", "WiFi Only")):
            final, stored = run(PAGE, {"calling_preference": old})
            self.assertEqual(final["page"]["title"], "HD Calling")
            shown = texts(final)
            self.assertIn(roaming, shown, old); self.assertIn(connection, shown, old)
            self.assertNotIn("calling_automatic", stored)                   # nothing is written by looking

    def test_each_option_stores_its_own_choice(self):
        old = {"calling_preference": 0}
        self.assertEqual(run(PAGE + OK, old)[1].get("volte"), "0")
        stored = run(PAGE + DOWN + OK + DOWN + OK, old)[1]
        self.assertEqual((stored.get("calling_roaming"), stored["calling_preference"]), ("1", "0"))  # the old file stays
        stored = run(PAGE + DOWN + DOWN + OK, old)[1]
        self.assertEqual((stored.get("calling_automatic"), "calling_connection" in stored), ("0", False))
        stored = run(PAGE + DOWN + DOWN + OK + DOWN + OK + ",103:300" + OK, old)[1]                  # off: the preference is reached
        self.assertEqual((stored.get("calling_automatic"), stored.get("calling_connection")), ("0", "0"))

    def test_connection_preference_is_passed_over_while_automatic(self):
        stored = run(PAGE + DOWN + DOWN + DOWN + OK + ",103:300" + OK, {"calling_preference": 0})[1]
        self.assertNotIn("calling_connection", stored)

    def test_status(self):
        far = 999999999
        auto = {"volte": 1, "calling_automatic": 1}
        for etc, device, status in ((auto, {"volte": 1}, "On"), (auto, {"volte": 1, "vowifi": 1}, "On"), ({**auto, "volte": 0}, {"volte": 0}, "Off"),
                                    (auto, {"volte": 0, "volte-activating": far}, "Connecting"), (auto, {"volte": 1, "calling-handover": far}, "Switching"),
                                    (auto, {"volte": 0, "volte-problem": 1}, "Problem"), (auto, {"volte": 0}, "Problem")):
            self.assertIn(status, texts(run(ROW, etc, device)[0]), (etc, device))
        self.assertNotIn("HD Calling", texts(run(ROW, auto, {})[0]))        # a phone whose radio side runs no IMS

    def test_status_bar_texts(self):
        def bar(**facts):
            return " ".join(texts(run("", facts.pop("etc", {}), **facts)[0], bar=True))
        self.assertIn("LTE", bar())
        self.assertNotIn("LTE", bar(etc={"mobile_data": 0}))
        self.assertIn("LTE R", bar(modem="1 5 7 99 3"))
        shown = bar(modem="1 5 7 99 3", etc={"mobile_data": 0}).split()
        self.assertTrue("R" in shown and "LTE" not in shown, shown)
        self.assertIn("No SIM", bar(modem="0 0 0 99 0", device={}))


class WifiQuality(unittest.TestCase):
    def test_levels_and_hysteresis(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "t.c"
            source.write_text('#include "%s"\n#include <assert.h>\nint main(void) {\n'
                              " assert(wifi_quality(-50, -1) == 3 && wifi_quality(-70, -1) == 2 && wifi_quality(-83, -1) == 1 && wifi_quality(-95, -1) == 0);\n"
                              " assert(wifi_quality(0, 3) == 0 && wifi_quality(-120, -1) == 0 && wifi_quality(-20, 0) == 3 && wifi_quality(-95, 3) == 0);\n"
                              " for (int before = 1; before < 4; before++) for (int dbm = -99; dbm < 0; dbm++) {\n"
                              "  int now = wifi_quality(dbm, before);                 /* settled, and 1 dB of noise changes nothing back */\n"
                              "  assert(wifi_quality(dbm, now) == now);\n"
                              "  if (now != before) assert(wifi_quality(dbm + (now > before ? -1 : 1), now) == now);\n }\n return 0; }\n" % (ROOT / "build/gui/wifi_quality.h"))
            subprocess.run(["gcc", "-Wall", "-Wextra", "-Werror", "-o", tmp + "/t", str(source)], check=True)
            subprocess.run([tmp + "/t"], check=True)


if __name__ == "__main__":
    unittest.main()
