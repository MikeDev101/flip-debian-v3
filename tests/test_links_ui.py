"""Links and text on the real ARM interface (docs/ui/links.md): the links of a message, one by one, and what is offered
for one; a part of a message copied; a file that is a page, a PDF or only a link. Which text is a link:
tools/ux/links/test_links.c, run here too."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_menu_ui import BACK, BINARY, DOWN, MENU, OK, OPTIONS, RIGHT, ROOT, UP, keys, run

STUB = str(ROOT / "tests/web_stub.py")
ID, OTHER, FROM = "1" * 32, "2" * 32, "+15550100100"
TEXT = "Walk: https://trails.example/loop?a=1 and the menu at tides.example/menu, see you! (Bring water.)"
PHONE = ("flip-ffmpeg-live", "flip-browser")
CHAT = keys("30:600", "28:1500")                              # Messages, the conversation: its last message
SELECT = keys(CHAT, "139:1200", DOWN, DOWN, DOWN, DOWN, OK)    # its Options: Reply, Call, Forward, Copy text, Select text
FILES = keys(MENU, "6:300", "28:1200", "28:1200")              # Files, Phone storage
ANDROID = '<html><head><meta http-equiv="Content-Type" content="text/html; charset=UTF-8"/></head><body><a href="{0}">{0}</a></body></html>'


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Links(unittest.TestCase):
    def go(self, script, text=TEXT, programs=PHONE, files=None, **more):
        thread = f"{OTHER}\toutgoing\tDelivered\t10:20 AM\t{FROM}\tSee you.\n{ID}\tincoming\tRead\t10:24 AM\t{FROM}\t{text}\n"
        mocks = {"flip-message.thread-ui": thread, "flip-message.show-ui": thread.splitlines()[1] + f"\n{ID}\tmeta\tsms\t0\t0\t\n",
                 **dict.fromkeys(programs, "")}
        with tempfile.TemporaryDirectory(prefix="links-ui-") as tmp:
            log, store = Path(tmp) / "log", Path(tmp) / "store"; store.mkdir()
            for name, inside in (files or {}).items(): (store / name).write_text(inside)
            extra = dict(FLIPUI_WEB=STUB, FLIP_WEB_STUB_LOG=str(log), FLIP_FILE_ROOT=str(store), FLIP_FILE_MOUNTS=str(Path(tmp) / "mounts"))
            os.environ.update(extra)
            try: state = run(script, mocks=mocks, **more)
            finally:
                for name in extra: del os.environ[name]
            state["asked"] = log.read_text().splitlines() if log.exists() else []
            return state

    def test_down_goes_through_the_links_and_up_back(self):
        self.assertEqual(self.go(CHAT)["soft"][1], "Reply")
        s = self.go(keys(CHAT, DOWN, OK))
        self.assertEqual((s["title"], s["soft"]), ("trails.example/loop?a=1", ("", "Select", "Back")))
        self.assertEqual([t for t in s["texts"] if t in ("Open in Browser", "Play in Radio", "Copy link", "Share")],
                         ["Open in Browser", "Play in Radio", "Copy link", "Share"])
        self.assertEqual(self.go(keys(CHAT, DOWN, DOWN, OK))["title"], "tides.example/menu")
        self.assertEqual(self.go(keys(CHAT, DOWN, DOWN, UP, OK))["title"], "trails.example/loop?a=1")
        for script in (keys(CHAT, DOWN, UP), keys(CHAT, DOWN, DOWN, DOWN)):        # the message itself again
            self.assertEqual(self.go(script)["soft"][1], "Reply")
        self.assertEqual(self.go(keys(CHAT, DOWN, UP, UP, OPTIONS, OK))["title"], self.go(keys(CHAT, UP, OPTIONS, OK))["title"])
        self.assertEqual(self.go(keys(CHAT, DOWN), text="Nothing to open")["soft"][1], "Reply")

    def test_after_the_choice_the_link_is_still_the_one_chosen(self):
        s = self.go(keys(CHAT, DOWN, DOWN, OK, "158:1200", OK))
        self.assertEqual(s["title"], "tides.example/menu")

    def test_browser_radio_and_copy(self):
        s = self.go(keys(CHAT, DOWN, DOWN, OK, "28:2500"))
        self.assertEqual((s["title"], s["asked"][0]), ("Browser", "open 0 0 0 https://tides.example/menu"))
        s = self.go(keys(CHAT, DOWN, OK, DOWN, "28:1200"))
        self.assertTrue(any(t.startswith("trails.example") for t in s["texts"]) and "Now playing" in s["texts"], s["texts"]); self.assertEqual(s["asked"], [])
        self.assertIn("https://trails.example/loop?a=1", s["jobs"])
        self.assertNotIn("stations", s["settings"])                               # played, not kept
        self.assertIn("Copied", self.go(keys(CHAT, DOWN, OK, DOWN, DOWN, OK))["toasts"])

    def test_only_what_the_phone_offers(self):
        for more in (dict(programs=()), dict(settings={"minimal_mode": "1\n"})):
            s = self.go(keys(CHAT, DOWN, OK), **more)
            self.assertEqual([t for t in s["texts"] if t in ("Open in Browser", "Play in Radio", "Copy link", "Share")], ["Copy link", "Share"])

    def test_a_part_of_a_message(self):
        s = self.go(SELECT)
        self.assertEqual((s["title"], s["soft"]), ("Select text", ("", "Select", "Back")))
        begun = keys(SELECT, RIGHT, RIGHT, OK)                                   # Walk : https://…
        self.assertEqual(self.go(begun)["soft"], ("", "Copy", "Cancel"))
        self.assertEqual(self.go(keys(begun, BACK))["soft"], ("", "Select", "Back"))
        self.assertEqual(self.go(keys(begun, BACK, BACK))["title"], self.go(CHAT)["title"])
        s = self.go(keys(begun, RIGHT, RIGHT, OK))
        self.assertEqual(s["title"], self.go(CHAT)["title"]); self.assertIn("Copied", s["toasts"])

    def test_files(self):
        page = "<html><body><p>" + "A page to read. " * 30 + "</p></body></html>"
        s = self.go(keys(FILES, "28:2500"), files={"leaflet.html": page})
        self.assertEqual((s["title"], s["asked"][0][:40]), ("Browser", "file 1 0 0 leaflet.html " + page[:16]))
        s = self.go(keys(FILES, "28:2500", OPTIONS), files={"Tide table.PDF": "%PDF-1.4\n"})
        self.assertEqual(s["asked"][0], "file 1 0 0 Tide table.PDF %PDF-1.4")
        self.assertNotIn("Bookmark", s["texts"]); self.assertNotIn("Share", s["texts"])        # the browser's own copy
        s = self.go(keys(FILES, "28:900"), files={"bluetooth_content_share.html": ANDROID.format("http://radio.example:8000/live")})
        self.assertEqual((s["title"], s["asked"]), ("radio.example:8000/live", [])); self.assertIn("Play in Radio", s["texts"])
        self.assertEqual(self.go(keys(FILES, "28:900"), files={"tides.url": "[InternetShortcut]\r\nURL=https://tides.example/\r\n"})["title"], "tides.example/")
        for more in (dict(programs=()), dict(settings={"minimal_mode": "1\n"})):
            s = self.go(keys(FILES.replace("6:300", "5:300") if "settings" in more else FILES, "28:900"), files={"leaflet.html": page}, **more)
            self.assertEqual((s["title"], s["asked"]), ("Details", []))


class Rules(unittest.TestCase):
    def test_which_text_is_a_link(self):
        with tempfile.TemporaryDirectory(prefix="links-") as tmp:
            source = ROOT / "tools/ux/links"
            subprocess.run([os.environ.get("HOST_CC", "gcc"), "-fsanitize=address,undefined", "-Wall", "-Wextra", "-Werror", "-o", tmp + "/t",
                            str(source / "test_links.c"), str(source / "links.c")], check=True)
            subprocess.run([tmp + "/t"], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
