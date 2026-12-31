"""Settings > Network > Hotspot & tethering, and USB file transfer on Bluetooth & USB. A switch shows what flip-settings-info says about it, also when that changes while the
page is open (on the phone the switches worked and the page went on showing "off", 2026-12-21). The GUI under qemu."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_copy_paste as h                     # noqa: E402  the GUI under qemu, its dumps
from test_messaging_settings import labels, switches     # noqa: E402

DOWN, OK, MARK = "108:300", "28:1200", "0:300"
DEVICES = ",".join(["28:900", "7:300", OK, DOWN, OK])
PAGE = ",".join(["28:900", "7:300", OK, OK, DOWN, DOWN, DOWN, DOWN, OK])
PHONE = {"flip-usb": "", "flip-usb.set": ""}


def facts(files, networking, tethering):
    return f"usb_file_transfer\t{files}\nusb_networking\t{networking}\nusb_tethering\t{tethering}\n"


@unittest.skipUnless(h.BINARY.is_file(), "needs build/gui/flip-ui and qemu-arm")
class UsbSettings(unittest.TestCase):
    def test_the_switches_follow_the_phone_while_the_page_is_open(self):
        before, pressed, after = h.run(f"{PAGE},{MARK},{DOWN},{DOWN},{OK},{MARK},1:12000,{MARK}", seconds="32",
                                       mocks={"flip-settings-info": facts("off", "off", "off"), **PHONE},
                                       later=(14, {"flip-settings-info": facts("off", "on", "off")}))
        self.assertEqual((h.title(before), labels(before)), ("Hotspot & tethering", ["Hotspot", "USB tethering", "USB networking"]))
        self.assertEqual(switches(before), [False, False])
        self.assertEqual(h.title(after), "Hotspot & tethering")
        self.assertEqual(switches(after), [False, True])

    def test_a_switch_that_failed_says_so(self):
        page, = h.run(f"{DEVICES},{MARK}", seconds="14", mocks={"flip-settings-info": facts("failed", "off", "off"), **PHONE})
        self.assertEqual(switches(page), [False, False, False])
        self.assertIn("Stopped unexpectedly", labels(page))

    def test_bluetooth_tethering(self):
        def bluetooth(on, tethering):
            return f"bluetooth_enabled\t{on}\nbluetooth_visible\t0\nbluetooth_tethering\t{tethering}\n"
        page, = h.run(f"{PAGE},{MARK}", seconds="14", mocks={"flip-settings-info": bluetooth(1, 0), **PHONE})
        self.assertNotIn("Bluetooth tethering", labels(page))                 # a phone without it
        mocks = {"flip-settings-info": bluetooth(1, 0), "flip-bt-tether": "", "flip-bt-tether.set": ""}
        before, after = h.run(f"{PAGE},{MARK},{DOWN},{OK},1:12000,{MARK}", seconds="32", mocks=mocks,
                              later=(14, {"flip-settings-info": bluetooth(1, 1)}))
        self.assertIn("Bluetooth tethering", labels(before))
        self.assertEqual((switches(before), switches(after)), ([False], [True]))


if __name__ == "__main__":
    unittest.main()
