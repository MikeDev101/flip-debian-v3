"""Minimal mode on the real ARM interface (docs/ui/minimal-mode.md): the switch asks before it turns on and ends what
runs; Radio, Browser and Terminal leave the Menu and Shortcuts, keep their places in the stored files, and come back; the hotspot
and the USB network leave Settings; only contact cards are offered to Bluetooth. What the services refuse meanwhile:
tests/test_hookd.py, tools/platform/bt-receive."""
import shutil
import unittest

from test_menu_ui import APPS, BACK, BINARY, DOWN, MENU, OK, OPTIONS, RIGHT, keys, run

ON = {"minimal_mode": "1\n"}
SETTINGS = {name: i for i, name in enumerate(("Network", "Bluetooth & USB", "Calls", "Sound", "Notifications", "Display", "Security", "System"))}
PHONE = ("flip-ffmpeg-live", "flip-browser", "flip-hotspot", "flip-usb", "flip-bt-tether", "flip-bt-receive")


def section(name, minimal):
    """Home > Menu > Settings > NAME: Settings is one place earlier without Terminal."""
    return keys(MENU, "6" if minimal else "7", OK, *[DOWN] * SETTINGS[name], OK)


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class MinimalMode(unittest.TestCase):
    def test_turning_on_asks_and_ends_what_runs(self):
        switch = keys(section("System", False), DOWN, DOWN, DOWN, DOWN, OK)
        s = run(switch, mocks=PHONE)
        self.assertEqual(s["title"], "Turn on Minimal mode?")
        self.assertTrue(any(x.startswith("Are you sure") and x.endswith("Unrestricted file sharing") for x in s["texts"]), s["texts"])     # whole, not cut
        self.assertNotIn("minimal_mode", s["settings"])
        self.assertNotIn("minimal_mode", run(keys(switch, "48:700"), mocks=PHONE)["settings"])       # Cancel
        s = run(keys(switch, OK), mocks=PHONE)
        self.assertEqual((s["title"], s["settings"]["minimal_mode"]), ("Power", "1\n"))        # Restart phone?
        self.assertIn("Restart phone?", s["texts"]); self.assertNotIn("reboot", s["jobs"])
        self.assertIn("reboot", run(keys(switch, OK, "139:700"), mocks=PHONE)["jobs"])
        for job in ("flip-hotspot stop", "flip-usb set networking off", "flip-usb set tethering off", "flip-bt-tether set off"):
            self.assertIn(job, s["jobs"])
        s = run(keys(switch, OK, "48:700"), mocks=PHONE)                         # Cancel: System again
        self.assertEqual((s["title"], s["settings"]["minimal_mode"]), ("System", "1\n")); self.assertNotIn("reboot", s["jobs"])
        s = run(keys(switch, OK, "48:700", BACK, BACK), mocks=PHONE)            # the Menu underneath follows
        self.assertEqual((s["title"], s["shown"]), ("Menu", [a for a in APPS if a not in ("Terminal", "Radio", "Browser")][:9]))

    def test_turning_off(self):
        s = run(keys(section("System", True), DOWN, DOWN, DOWN, DOWN, OK), settings=ON, mocks=PHONE)
        self.assertEqual((s["title"], s["settings"]["minimal_mode"]), ("System", "0\n"))
        s = run(keys(section("System", True), DOWN, DOWN, DOWN, DOWN, OK, BACK, BACK), settings=ON, mocks=PHONE)
        self.assertEqual(s["shown"], APPS[:9])

    def test_the_menu_keeps_the_places(self):
        stored = "layout=list\norder=Note,Radio,Phone\nhidden=Terminal,Clock\n"
        s = run(MENU, stored=stored, settings=ON, mocks=PHONE)
        self.assertEqual(s["shown"][:2], ["Note", "Phone"])
        self.assertFalse({"Radio", "Terminal", "Clock"} & set(s["texts"]))
        s = run(keys(MENU, OPTIONS, DOWN, DOWN, OK), stored=stored, settings=ON, mocks=PHONE)
        self.assertEqual((s["title"], s["shown"]), ("Hidden apps", ["Clock"]))
        s = run(keys(MENU, OPTIONS, DOWN, OK), stored=stored, settings=ON, mocks=PHONE)    # Hide Note: the file is written
        self.assertIn("Radio", s["saved"].splitlines()[1]); self.assertEqual(s["saved"].splitlines()[2], "hidden=Clock,Note,Terminal")

    def test_an_untouched_menu_stays_so(self):
        s = run(keys(MENU, OPTIONS), settings=ON, mocks=PHONE)
        self.assertNotIn("Reset", s["texts"])

    def test_settings_leave_out_the_hotspot_and_the_usb_network(self):
        for minimal, shown in ((False, True), (True, False)):
            with self.subTest(minimal=minimal):
                chosen = dict(settings=ON if minimal else {}, mocks=PHONE)
                network = run(section("Network", minimal), **chosen)
                self.assertIn("Mobile network", network["texts"]); self.assertEqual("Hotspot & tethering" in network["texts"], shown)
                self.assertNotIn("Hotspot", network["texts"])
                devices = run(section("Bluetooth & USB", minimal), **chosen)
                self.assertIn("USB file transfer", devices["texts"])                 # files stay
                # nor does the search offer what is not there: "tether"
                found = run(keys(MENU, "6" if minimal else "7", "28:900", *"9 4 9 5 4 8".split(), "0:500"), **chosen)
                self.assertEqual("USB tethering" in found["texts"], shown); self.assertEqual("No matches" in found["texts"], not shown)

    def test_it_ends_what_ran_when_the_interface_starts(self):
        self.assertIn("flip-usb set tethering off", run("0:900", settings=ON, mocks=PHONE)["jobs"])
        self.assertNotIn("flip-usb", run("0:900", mocks=PHONE)["jobs"])


if __name__ == "__main__":
    unittest.main()
