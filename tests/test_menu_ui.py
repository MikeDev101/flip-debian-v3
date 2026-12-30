"""The Menu on the real ARM interface (docs/ui/menu.md): pages of nine that wrap, digits for the page in view, the
page remembered under an app, Move (kept, across pages, cancelled), Hide and Hidden apps (never Settings), List and
Grid view, Reset, and a damaged or partial /etc/flip/menu."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/ux/journeys"))
from menu_schema import menu_apps  # noqa: E402

BINARY = Path(os.environ.get("FLIP_UI_BINARY", ROOT / "build/gui/flip-ui"))
APPS = [name for name in menu_apps(ROOT / "build/gui") if name not in ("Radio", "Browser", "Voicemail")]     # there only with their programs
MENU, OK, BACK, OPTIONS = "28:900", "28:700", "158:700", "139:700"
UP, DOWN, LEFT, RIGHT = "103", "108", "105", "106"


def run(keys, stored=None, seconds=None, settings=None, mocks=()):
    """The last state after KEYS: (title, apps shown in reading order, the focused app, softkeys, every toast seen,
    the stored Menu file afterwards). SETTINGS: other files of the settings folder, by name; "settings" in the answer has them
    all as they are at the end, "jobs" the commands run. MOCKS: programs the phone has
    (their names, or a dict with what each prints)."""
    parts = keys.split(",")
    if seconds is None:                                           # the keyscript starts 1 s in; 200 ms a key unless :ms
        seconds = str(3 + sum(int(p.split(":")[1]) if ":" in p else 200 for p in parts) // 1000)
    with tempfile.TemporaryDirectory(prefix="menu-ui-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        if stored is not None:
            (work / "settings/menu").write_bytes(stored if isinstance(stored, bytes) else stored.encode())
        for name, text in (settings or {}).items():
            (work / "settings" / name).write_text(text)
        for name, text in dict.fromkeys(mocks, "").items() if not isinstance(mocks, dict) else mocks.items():
            (work / "mock" / name).write_text(text)
        env = dict(os.environ, FLIPUI_JOB_LOG=str(work / "jobs"), FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        states = [json.loads(line) for line in (work / "dump").read_text().splitlines()]
        final = states[-1]
        named = [i for i in final["items"] if i.get("text") in APPS and i["box"][1] > 36 and not i.get("role")]
        named.sort(key=lambda i: (i["box"][1], i["box"][0]))
        shown = [i["text"] for i in named if i.get("cut") != "all"]
        focused = next((i["text"] for i in named if i.get("focused")), None)
        soft = tuple(next((i["text"] for i in final["items"] if i.get("role") == role), "") for role in ("soft-left", "soft-middle", "soft-right"))
        toasts = {i["text"] for s in states for i in s["items"] if i.get("role") == "toast"}
        texts = [i["text"] for i in final["items"] if i.get("text")]
        saved = (work / "settings/menu").read_text(errors="replace") if (work / "settings/menu").exists() else None
        return dict(title=final["page"]["title"], shown=shown, focused=focused, soft=soft, toasts=toasts, saved=saved, texts=texts,
                    settings={f.name: f.read_text(errors="replace") for f in (work / "settings").iterdir() if f.is_file()},
                    jobs=(work / "jobs").read_text() if (work / "jobs").exists() else "")


def keys(*parts):
    return ",".join(parts)


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Pages(unittest.TestCase):
    def test_nine_a_page_and_right_left_wrap(self):
        s = run(MENU)
        self.assertEqual((s["title"], s["shown"], s["focused"], s["soft"]), ("Menu", APPS[:9], "Phone", ("Options", "Open", "Back")))
        s = run(keys(MENU, RIGHT, RIGHT))
        self.assertEqual((s["shown"], s["focused"]), (APPS[:9], "Contacts"))
        s = run(keys(MENU, RIGHT, RIGHT, RIGHT + ":500"))                       # past the last column: page 2
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], "Music"))
        s = run(keys(MENU, RIGHT, RIGHT, RIGHT + ":500", RIGHT, RIGHT, RIGHT + ":500"))   # past the last app: wraps
        self.assertEqual((s["shown"], s["focused"]), (APPS[:9], "Phone"))
        s = run(keys(MENU, LEFT + ":500"))                                     # before the first column: the last page
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], "Note"))
        s = run(keys(MENU, DOWN, RIGHT, RIGHT, RIGHT + ":500"))                 # page 2 row 2 has Recorder in its first column
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], APPS[-1]))

    def test_up_and_down_stay_on_the_page(self):
        s = run(keys(MENU, DOWN, DOWN, DOWN, DOWN))
        self.assertEqual((s["shown"], s["focused"]), (APPS[:9], "Camera"))
        s = run(keys(MENU, UP))
        self.assertEqual(s["focused"], "Phone")
        s = run(keys(MENU, LEFT + ":500", DOWN))                               # from Note: the partial second row's Recorder
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], APPS[-1]))
        s = run(keys(MENU, LEFT + ":500", DOWN, DOWN))                         # stops at Recorder, never wraps vertically
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], APPS[-1]))
        s = run(keys(MENU, LEFT + ":500", DOWN, UP))                           # same column above Recorder is Music
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], APPS[9]))

    def test_digits_are_the_places_of_the_page_in_view(self):
        s = run(keys(MENU, "7"))                                               # key 6
        self.assertEqual(s["focused"], "Settings")
        s = run(keys(MENU, LEFT + ":500", "3"))                                # key 2 on page 2
        self.assertEqual(s["focused"], "Calculator")
        s = run(keys(MENU, LEFT + ":500", "5"))                                # key 4: the real second-row Recorder
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], APPS[-1]))
        s = run(keys(MENU, LEFT + ":500", "8"))                                # key 7 is unused: focus stays on Note
        self.assertEqual((s["shown"], s["focused"]), (APPS[9:], "Note"))

    def test_an_app_opens_and_its_page_is_remembered(self):
        s = run(keys(MENU, LEFT + ":500", "3", OK))
        self.assertEqual(s["title"], "Calculator")
        s = run(keys(MENU, LEFT + ":500", "3", OK, "48:900"))                  # the calculator's Back
        self.assertEqual((s["title"], s["shown"], s["focused"]), ("Menu", APPS[9:], "Calculator"))
        s = run(keys(MENU, LEFT + ":500", BACK, MENU))                         # from Home it starts on the first page
        self.assertEqual((s["shown"], s["focused"]), (APPS[:9], "Phone"))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Customising(unittest.TestCase):
    def test_options_follow_what_can_be_done(self):
        s = run(keys(MENU, OPTIONS))
        self.assertEqual(s["title"], "Options")
        self.assertEqual([t for t in s["texts"] if t in ("Move", "Hide", "Hidden apps", "List view", "Grid view", "Reset")],
                         ["Move", "Hide", "List view"])
        s = run(keys(MENU, "7", OPTIONS))                                      # Settings cannot be hidden
        self.assertNotIn("Hide", s["texts"]); self.assertIn("Move", s["texts"])

    def test_move_is_kept(self):
        move = keys(MENU, OPTIONS, OK)
        s = run(move)
        self.assertEqual((s["title"], s["soft"], s["focused"]), ("Move", ("", "Place", "Cancel"), "Phone"))
        s = run(keys(move, RIGHT, OK))
        self.assertEqual((s["title"], s["shown"][:3], s["focused"]), ("Menu", ["Messages", "Phone", "Contacts"], "Phone"))
        self.assertIn("Moved", s["toasts"])
        self.assertEqual(s["saved"], "layout=grid\norder=" + ",".join(["Messages", "Phone"] + APPS[2:]) + "\nhidden=\n")
        s = run(MENU, stored=s["saved"])                                       # after a restart of the interface
        self.assertEqual(s["shown"][:3], ["Messages", "Phone", "Contacts"])

    def test_move_across_pages_and_cancel(self):
        move = keys(MENU, OPTIONS, OK)
        s = run(keys(move, RIGHT, RIGHT, RIGHT + ":500", OK))                   # carried to page 2, where Music was
        self.assertEqual((s["shown"], s["focused"]), (["Phone", *APPS[10:]], "Phone"))
        order = s["saved"].splitlines()[1].split("=")[1].split(",")
        self.assertEqual(sorted(order), sorted(APPS)); self.assertEqual((order[9], order[2]), ("Phone", "Music"))
        s = run(keys(move, RIGHT, DOWN, BACK))                                 # Back puts it back
        self.assertEqual((s["title"], s["shown"], s["focused"], s["saved"]), ("Menu", APPS[:9], "Phone", None))
        s = run(keys(move, RIGHT, "48:700"))                                   # and so does Cancel
        self.assertEqual((s["shown"], s["saved"]), (APPS[:9], None))
        s = run(keys(move, "7", OPTIONS, "231:700"))                           # a digit, Options, Call: nothing happens while carrying
        self.assertEqual((s["title"], s["focused"]), ("Move", "Phone"))

    def test_hide_and_show_again(self):
        hide = keys(MENU, "5", OPTIONS, DOWN, OK)                               # Terminal: Move, Hide
        s = run(hide)
        self.assertEqual(s["shown"], ["Phone", "Messages", "Contacts", "Files", "Settings", "Camera", "Gallery", "Clock", "Music"])
        self.assertIn("Hidden", s["toasts"]); self.assertEqual(s["focused"], "Files")
        self.assertEqual(s["saved"].splitlines()[2], "hidden=Terminal")
        s = run(keys(MENU, OPTIONS), stored=s["saved"])
        self.assertIn("Hidden apps", s["texts"]); self.assertIn("Reset", s["texts"])
        listed = keys(MENU, OPTIONS, DOWN, DOWN, OK)
        s = run(listed, stored="layout=grid\norder=\nhidden=Terminal\n")
        self.assertEqual((s["title"], s["shown"], s["soft"]), ("Hidden apps", ["Terminal"], ("", "Show", "Back")))
        s = run(keys(listed, OK), stored="layout=grid\norder=\nhidden=Terminal\n")
        self.assertEqual(s["title"], "Menu")                                   # none left: back on the Menu
        self.assertEqual(s["saved"].splitlines()[1].split(",")[-1], "Terminal")  # it comes back at the end
        self.assertEqual(s["saved"].splitlines()[2], "hidden=")
        s = run(keys(listed, OK), stored="layout=grid\norder=\nhidden=Terminal,Note\n")
        self.assertEqual((s["title"], s["shown"]), ("Hidden apps", ["Note"]))  # another is still hidden: the list stays

    def test_list_view_and_reset(self):
        s = run(keys(MENU, OPTIONS, DOWN, DOWN, OK))                            # Move, Hide, List view
        self.assertEqual((s["title"], s["saved"].splitlines()[0]), ("Menu", "layout=list"))
        self.assertEqual(s["shown"][:4], APPS[:4]); self.assertEqual(s["focused"], "Phone")
        s = run(keys(MENU, DOWN, DOWN), stored="layout=list\n")
        self.assertEqual(s["focused"], "Contacts")
        s = run(keys(MENU, OPTIONS), stored="layout=list\n")
        self.assertIn("Grid view", s["texts"]); self.assertNotIn("List view", s["texts"])
        changed = "layout=list\norder=Note,Phone\nhidden=Clock\n"
        reset = keys(MENU, OPTIONS, DOWN, DOWN, DOWN, DOWN, OK)                 # Move, Hide, Hidden apps, Grid view, Reset
        s = run(reset, stored=changed)
        self.assertEqual(s["title"], "Reset the Menu?"); self.assertEqual(s["saved"], changed)
        s = run(keys(reset, "48:700"), stored=changed)                         # Cancel
        self.assertEqual(s["saved"], changed)
        s = run(keys(reset, OPTIONS), stored=changed)                          # the left key confirms
        self.assertEqual((s["title"], s["shown"], s["saved"]), ("Menu", APPS[:9], ""))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class StoredFile(unittest.TestCase):
    def all_apps(self, stored):
        first = run(MENU, stored=stored)
        if len(first["shown"]) < 9:                                           # one page: Left leads nowhere
            return first["shown"]
        return first["shown"] + run(keys(MENU, LEFT + ":500"), stored=stored)["shown"]

    def test_a_partial_file_keeps_its_order_and_adds_the_rest(self):
        apps = self.all_apps("order=Note,Clock\n")
        self.assertEqual(apps[:2], ["Note", "Clock"]); self.assertEqual(sorted(apps), sorted(APPS))

    def test_a_damaged_file_gives_every_app_once(self):
        for stored in ("order=Phone,Phone,Nonsense,,Clock,Phone\nhidden=Settings,Bogus\n", b"\x00\xff\xfe order=\x01\n" * 40,
                       "order=" + "x" * 5000 + "\n", "hidden=" + ",".join(APPS) + "\n"):
            apps = self.all_apps(stored)
            self.assertIn("Settings", apps, stored[:30])
            self.assertEqual(len(apps), len(set(apps)), stored[:30])
        self.assertEqual(self.all_apps("order=Phone,Phone,Nonsense,,Clock,Phone\nhidden=Settings,Bogus\n")[:2], ["Phone", "Clock"])
        self.assertEqual(self.all_apps("hidden=" + ",".join(APPS) + "\n"), ["Settings"])   # all others hidden


if __name__ == "__main__":
    unittest.main()
