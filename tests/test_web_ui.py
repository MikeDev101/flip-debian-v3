"""The browser's pages on the real ARM interface (docs/ui/browser.md), with tests/web_stub.py in Firefox's place: what each
key asks of the browser, typing into a page, bookmarks, Back, a closed lid, and a browser that ends."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from test_menu_ui import BACK, BINARY, DOWN, MENU, OK, OPTIONS, RIGHT, UP, keys, run

STUB = str(Path(__file__).resolve().parent / "web_stub.py")
MARKS = "https://news.example/harbour\tHarbour News\t\nhttps://tides.example/\tTide tables\t\n"
HOME = keys(MENU, "105:400", "6:300", OK)
PAGE = keys(HOME, DOWN, "28:2500")


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Web(unittest.TestCase):
    def go(self, script, kind="page"):
        with tempfile.TemporaryDirectory(prefix="web-ui-") as tmp:
            log, marks = Path(tmp) / "log", Path(tmp) / "marks"
            marks.write_text(MARKS)
            os.environ.update(FLIPUI_WEB=STUB, FLIP_WEB_STUB=kind, FLIP_WEB_STUB_LOG=str(log), FLIP_WEB_BOOKMARKS=str(marks))
            try:
                state = run(script, mocks=("flip-browser",))
            finally:
                for name in ("FLIPUI_WEB", "FLIP_WEB_STUB", "FLIP_WEB_STUB_LOG", "FLIP_WEB_BOOKMARKS"): del os.environ[name]
            state["asked"] = [line for line in log.read_text().splitlines()] if log.exists() else []
            state["marks"] = marks.read_text()
            return state

    def test_start_page(self):
        s = self.go(HOME)
        self.assertEqual(s["title"], "Browser")
        for text in ("Search or address", "Harbour News", "tides.example/"): self.assertIn(text, s["texts"])
        self.assertEqual(s["asked"], [])                        # nothing starts until it is wanted

    def test_open_press_and_scroll(self):
        s = self.go(keys(PAGE, "3", OK, DOWN + "=1:1200", DOWN + "=0:300", "3", "9"))
        self.assertEqual(s["asked"][0], "open 0 0 0 https://news.example/harbour")
        self.assertEqual(s["soft"], ("Options", "Select", "Back"))
        self.assertIn("click 0 0 0", s["asked"])
        places = [int(line.split()[2]) for line in s["asked"] if line.startswith("point")]
        self.assertEqual(places, sorted(places)); self.assertGreater(places[-1], places[0] + 60)      # held: it goes on
        self.assertIn("scroll 0 -217 0", s["asked"]); self.assertIn("scroll 0 217 0", s["asked"])

    def test_edge_scrolls(self):
        s = self.go(keys(PAGE, UP + "=1:2500", UP + "=0:300"))
        self.assertTrue(any(line.startswith("scroll 0 -") for line in s["asked"]), s["asked"])
        self.assertTrue([line for line in s["asked"] if line.startswith("point")][-1].startswith("point 120 0 1"))

    def test_typing_into_the_page(self):
        field = keys(PAGE, *[UP] * 7, "28:900")
        s = self.go(field)
        self.assertEqual((s["title"], s["soft"][1]), ("Text", "Done"))
        s = self.go(keys(field, "3", "3", "28:700"))
        self.assertTrue(any(line.startswith("fill 0 0 0 ") and len(line) > 11 for line in s["asked"]), s["asked"])
        self.assertEqual(self.go(field, "secret")["title"], "Password")

    def test_back_goes_back_first(self):
        s = self.go(keys(PAGE, OK, BACK))
        self.assertIn("go 0 0 0", s["asked"]); self.assertEqual(s["title"], "Browser"); self.assertEqual(s["soft"][1], "Select")
        s = self.go(keys(PAGE, BACK))
        self.assertEqual(s["soft"][1], "Open")                  # left; the page stays open, named on the start page
        self.assertEqual(s["texts"].count("Harbour News"), 2); self.assertNotIn("close 0 0 0", s["asked"][:-1])

    def test_bookmark_and_options(self):
        s = self.go(keys(PAGE, OPTIONS))
        self.assertEqual([t for t in ("Address", "Reload", "Remove bookmark", "Bookmarks", "New tab") if t not in s["texts"]], [])
        s = self.go(keys(PAGE, OPTIONS, DOWN, DOWN, OK))
        self.assertNotIn("news.example", s["marks"]); self.assertIn("tides.example", s["marks"]); self.assertIn("Bookmark removed", s["toasts"])

    def test_extensions(self):
        listed = keys(HOME, DOWN, DOWN, DOWN, "28:2500")          # the last row; it starts the browser
        s = self.go(listed)
        self.assertEqual(s["title"], "Extensions")
        self.assertEqual([t for t in ("Add extensions", "Ad blocker", "Dark pages", "Password keeper", "Active", "Turned off") if t not in s["texts"]], [])
        self.assertIn("extension 0 0 0", s["asked"])
        s = self.go(keys(listed, DOWN, "28:1200"))                # its pop-up, on the browser's page
        self.assertIn("extension 1 0 0 ad@example", s["asked"]); self.assertEqual(s["soft"], ("Options", "Select", "Back"))
        s = self.go(keys(listed, DOWN, OPTIONS, DOWN, DOWN, OK))
        self.assertIn("extension 3 0 0 ad@example", s["asked"]); self.assertEqual(s["texts"].count("Turned off"), 2)
        gone = keys(listed, DOWN, OPTIONS, DOWN, DOWN, DOWN, OK)
        s = self.go(gone)
        self.assertEqual((s["title"], s["soft"]), ("Remove extension?", ("Remove", "", "Cancel")))
        self.assertNotIn("extension 5 0 0 ad@example", s["asked"])
        s = self.go(keys(gone, BACK))                             # Cancel keeps it
        self.assertNotIn("extension 5 0 0 ad@example", s["asked"]); self.assertIn("Ad blocker", s["texts"])
        s = self.go(keys(gone, OPTIONS))
        self.assertIn("extension 5 0 0 ad@example", s["asked"]); self.assertNotIn("Ad blocker", s["texts"])
        s = self.go(keys(listed, OK, "3"))
        self.assertIn("open 0 0 0 https://addons.mozilla.org/firefox/", s["asked"])

    def test_extensions_page_keeps_the_browser_awake(self):
        s = self.go(keys(HOME, DOWN, DOWN, DOWN, "28:8000"))
        self.assertNotIn("rest 1 0 0", s["asked"])
        s = self.go(keys(HOME, DOWN, DOWN, DOWN, "28:2500", BACK, "3:6500"))
        self.assertIn("rest 1 0 0", s["asked"])

    def test_an_extension_asks(self):
        s = self.go(PAGE, "ask")
        self.assertEqual((s["title"], s["soft"]), ("Allow extension?", ("Add", "", "Cancel")))
        self.assertTrue(any("Add Password keeper" in t and "all websites" in t for t in s["texts"]), s["texts"])
        self.assertNotIn("answer 1 1 0", self.go(keys(PAGE, OK), "ask")["asked"])          # OK alone allows nothing
        self.assertIn("answer 1 1 0", self.go(keys(PAGE, OPTIONS), "ask")["asked"])
        self.assertIn("answer 0 1 0", self.go(keys(PAGE, BACK), "ask")["asked"])

    def test_a_page_asks_to_notify_and_does(self):
        s = self.go(PAGE, "notify")
        self.assertEqual((s["title"], s["soft"]), ("Allow notifications?", ("Allow", "", "Cancel")))
        self.assertIn("answer 0 1 0", self.go(keys(PAGE, BACK), "notify")["asked"])
        told = keys(PAGE, "139:900")
        s = self.go(told, "notify")
        self.assertIn("Ferry delayed", s["texts"])
        self.assertIn("notified 7 1 0", self.go(keys(told, "28:900"), "notify")["asked"])             # the notice, opened
        s = self.go(keys(told, BACK), "notify")                                                       # or put away
        self.assertIn("notified 7 0 0", s["asked"]); self.assertEqual(s["title"], "Browser")

    def test_notifications_lists_it(self):
        waiting = keys(PAGE, "139:9500", "116:700", "116:900", OPTIONS)                                         # the notice went by itself
        s = self.go(waiting, "notify")
        self.assertEqual(s["title"], "Notifications")
        for text in ("Ferry delayed", "The 17:40 leaves at 18:10"): self.assertIn(text, s["texts"])
        self.assertIn("notified 7 1 0", self.go(keys(waiting, DOWN, "28:900"), "notify")["asked"])
        s = self.go(keys(waiting, OPTIONS), "notify")                                                  # Clear all
        self.assertIn("notified 7 0 0", s["asked"]); self.assertNotIn("Ferry delayed", s["texts"])

    def test_what_a_page_plays(self):
        s = self.go(keys(PAGE, "116:700", "116:7000"), "sound")                                                   # at Home it plays on
        self.assertNotIn("rest 1 0 0", s["asked"])
        now = keys(PAGE, "116:700", "116:900", MENU, "105:500", DOWN, UP, "105:300", "28:900", "28:900")          # Music, its first row
        s = self.go(now, "sound")
        self.assertEqual((s["title"], s["soft"]), ("Now playing", ("Options", "Pause", "Back")))
        for text in ("Evening tide", "The Harbour Band", "Playing"): self.assertIn(text, s["texts"])
        s = self.go(keys(now, RIGHT, "105:300", "28:7000"), "sound")
        for asked in ("media 2 0 0", "media 3 0 0", "media 1 0 0", "rest 1 0 0"): self.assertIn(asked, s["asked"])
        self.assertIn("Paused", s["texts"]); self.assertEqual(s["soft"][1], "Play")
        s = self.go(keys(now, "28:7000", "28:900"), "sound")
        self.assertGreater(s["asked"].index("media 0 0 0"), s["asked"].index("rest 0 0 0"))             # awake before it is told
        s = self.go(keys(now, OPTIONS, OK), "sound")                                                   # Open page
        self.assertEqual(s["soft"], ("Options", "Select", "Back"))

    def test_mozilla_account(self):
        account = keys(HOME, DOWN, DOWN, DOWN, DOWN, "28:2500")
        s = self.go(account)
        self.assertEqual((s["title"], s["soft"]), ("Mozilla account", ("", "Open", "Back"))); self.assertIn("Sign in", s["texts"])
        self.assertIn("account 1 0 0", self.go(keys(account, "28:900"))["asked"])
        s = self.go(account, "signed")
        for text in ("mara@example.org", "Tide tables for May", "Mara's laptop"): self.assertIn(text, s["texts"])
        self.assertIn("open 0 0 0 https://tides.example/may", self.go(keys(account, "28:1500"), "signed")["asked"])
        s = self.go(keys(account, OPTIONS, OK), "signed")
        self.assertEqual(s["title"], "Sign out?"); self.assertNotIn("account 2 0 0", s["asked"])
        s = self.go(keys(account, OPTIONS, OK, OPTIONS), "signed")
        self.assertIn("account 2 0 0", s["asked"]); self.assertIn("Sign in", s["texts"])

    def test_send_to_device(self):
        send = keys(PAGE, OPTIONS, *["108:150"] * 10, "28:900")
        s = self.go(send, "signed")
        self.assertEqual((s["title"], s["soft"]), ("Send to device", ("", "Send", "Back")))
        self.assertIn("Tablet", s["texts"]); self.assertNotIn("Old television", s["texts"])
        s = self.go(keys(send, DOWN, OK), "signed")
        self.assertIn("account 3 0 0 id1", s["asked"]); self.assertEqual(s["soft"], ("Options", "Select", "Back"))
        self.assertNotIn("Send to device", self.go(keys(PAGE, OPTIONS))["texts"])

    def test_minimize_and_close(self):
        s = self.go(keys(PAGE, "116:900"))
        self.assertEqual(s["soft"], ("", "Select", "Back"))
        for text in ("Minimize", "Close browser"): self.assertIn(text, s["texts"])
        self.assertEqual(self.go(keys(PAGE, "116:900", BACK))["soft"][0], "Options")                  # still on the page
        for minimized in (keys(PAGE, "116:900", "28:7000"), keys(PAGE, "116:900", "116:7000"), keys(PAGE, OPTIONS, *["108:150"] * 10, "28:7000")):
            s = self.go(minimized)
            self.assertEqual(s["soft"], ("", "Menu", ""))
            self.assertIn("rest 1 0 0", s["asked"]); self.assertNotIn("close 0 0 0", s["asked"][:-1])
        back = keys(PAGE, "116:900", "28:7000", MENU, "105:400", "6:300", "28:2500")
        s = self.go(back)
        self.assertEqual(s["soft"], ("Options", "Select", "Back"))                                     # Browser opens the page itself
        self.assertEqual(sum(line.startswith("open") for line in s["asked"]), 1); self.assertIn("rest 0 0 0", s["asked"])
        self.assertIn("Search or address", self.go(keys(back, BACK))["texts"])                          # the start page is behind it
        s = self.go(keys(back.replace("28:2500", "28:4000")), "killed")                                 # ended meanwhile: loaded again
        self.assertEqual(s["soft"], ("Options", "Select", "Back"))
        self.assertEqual(sum(line == "open 0 0 0 https://news.example/harbour" for line in s["asked"]), 2)

    def test_the_browser_key(self):
        key = "150:900"
        for before in ((), (MENU,), ("30:900",), ("231:900", "3", "3")):                                 # Home, Menu, Messages, a number half typed
            self.assertIn("Search or address", self.go(keys(*before, key))["texts"], before)
        s = self.go(keys(PAGE, "30:900", key))                                                         # over an app opened from a page: the page
        self.assertEqual(s["soft"], ("Options", "Select", "Back")); self.assertEqual(sum(line.startswith("open") for line in s["asked"]), 1)
        self.assertEqual(self.go(keys(PAGE, key))["soft"], ("Options", "Select", "Back"))                # on the page: nothing
        s = self.go(keys(PAGE, "116:900", "28:7000", "150:2500"))                                      # minimized: the page
        self.assertEqual(s["soft"], ("Options", "Select", "Back")); self.assertIn("rest 0 0 0", s["asked"])
        self.assertEqual(run(key)["soft"], ("", "Menu", ""))                                            # no browser on the phone
        self.assertEqual(run(key, settings={"minimal_mode": "1\n"}, mocks=("flip-browser",))["soft"], ("", "Menu", ""))

    def test_close_browser(self):
        for closed in (keys(PAGE, "116:900", DOWN, "28:2000"), keys(PAGE, OPTIONS, *["108:150"] * 11, "28:2000")):
            s = self.go(closed)
            self.assertIn("close 0 0 0", s["asked"]); self.assertEqual(s["soft"], ("", "Menu", ""))
        s = self.go(keys(PAGE, "116:900", DOWN, "28:2000", HOME))
        self.assertIn("Search or address", s["texts"]); self.assertEqual(s["texts"].count("Harbour News"), 1)

    def test_the_pop_up_while_it_starts(self):
        for where in (PAGE, keys(HOME, DOWN, DOWN, DOWN, "28:2500"), keys(HOME, DOWN, DOWN, DOWN, DOWN, "28:2500")):
            s = self.go(where, "slow")
            self.assertIn("Starting browser...", s["texts"]); self.assertEqual(s["soft"], ("", "", "Cancel"))
            s = self.go(keys(where, BACK), "slow")                                                     # given up: the start page
            self.assertNotIn("Starting browser...", s["texts"]); self.assertIn("Search or address", s["texts"])
            self.assertNotIn("Starting browser...", self.go(where)["texts"])

    def test_the_pop_up_while_it_ends(self):
        close = keys(PAGE, "116:900", DOWN, "28:1200")
        s = self.go(close, "slowend")
        self.assertIn("Closing browser...", s["texts"]); self.assertEqual(s["soft"], ("", "", ""))
        s = self.go(keys(close, "0:4000"), "slowend")
        self.assertNotIn("Closing browser...", s["texts"]); self.assertEqual(s["soft"], ("", "Menu", ""))
        s = self.go(keys(close, "116:4000"), "slowend")                                                # End does not wait for it
        self.assertEqual(s["soft"], ("", "Menu", ""))
        s = self.go(keys(close, "116:300", HOME, DOWN, DOWN, DOWN, "28:6000"), "slowend")              # wanted again before it has ended
        self.assertIn("Ad blocker", s["texts"]); self.assertNotIn("Starting browser...", s["texts"])

    def test_closed_lid_rests(self):
        s = self.go(keys(PAGE, "252=1:6500", "252=0:900"))
        self.assertIn("rest 1 0 0", s["asked"]); self.assertGreater(s["asked"].index("rest 0 0 0"), s["asked"].index("rest 1 0 0"))

    def test_a_browser_that_ends(self):
        s = self.go(PAGE, "gone")
        self.assertIn("Browser stopped", s["texts"]); self.assertEqual(s["soft"], ("", "Retry", "Back"))
        self.assertEqual(self.go(keys(PAGE, BACK), "gone")["title"], "Browser")


if __name__ == "__main__":
    unittest.main()
