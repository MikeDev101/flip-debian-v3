"""The Terminal, an app of the GUI (build/gui/terminal.c, docs/ui/terminal.md): the global soft keys and Options;
Zoom in / Zoom out and Settings › Display › Terminal text reach the shells (their size); Keys sends what the keypad
lacks (Tab, Esc, Ctrl-C, F1, ...) byte for byte; New terminal and Close terminal (asked); Back leaves and the
terminals live on. The real ARM interface under qemu over the preview fixtures; the shells are FLIP_TERMINAL_COMMAND
scripts that write what they see into files."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
TERMINAL = "28:900,5:300,28:2500"                     # Menu, its fourth tile (Terminal), Open
DOWN, UP, OK, LEFT, RIGHT_SOFT, BACK = "108:300", "103:300", "28:1200", "139:1200", "48:300", "158:1500"


def run(keys, script, seconds=12, settings=None):
    """(the last state dump, the work folder's files: name -> text); the folder is gone afterwards."""
    # a shell hung up as the GUI ends may write its file once more while the folder is removed: no error for that
    with tempfile.TemporaryDirectory(prefix="gui-terminal-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        (work / "settings").mkdir(exist_ok=True)
        for name, value in (settings or {}).items():
            (work / "settings" / name).write_text(f"{value}\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=str(seconds),
                   FLIPUI_KEYSCRIPT=TERMINAL + ("," + keys if keys else "") + ",0:800", FLIPUI_STATE_DUMP=str(work / "dump"),
                   FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"), OUT=str(work),
                   FLIP_TERMINAL_COMMAND=script)
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=seconds + 90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (work / "ended").write_text(f"{time.time()}\n")                # when the GUI (and so every shell) ended
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        files = {p.name: p.read_text(errors="replace") for p in work.iterdir() if p.is_file() and p.name.startswith(("t.", "ended"))}
        return final, files


def texts(dump):
    return [i["text"] for i in dump["items"] if i.get("kind") == "text" and i.get("text")]


def softkeys(dump):
    return [next((i.get("text", "") for i in dump["items"] if i.get("role") == r), None) for r in ("soft-left", "soft-middle", "soft-right")]


SIZE = 'while :; do stty size > "$OUT/t.size.$$"; sleep 0.3; done'


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class GuiTerminal(unittest.TestCase):
    def test_the_global_bars_and_the_shells_size(self):
        dump, files = run("", SIZE, seconds=8)
        self.assertEqual(dump["page"]["title"], "Terminal")
        self.assertIn("abc", texts(dump))                                          # the input badge, as a field's
        self.assertEqual(softkeys(dump), ["Options", "Enter", "Back"])
        self.assertEqual([v.strip() for n, v in files.items() if n.startswith("t.size.")], ["15 30"])        # Medium: 250 / 16 rows, 240 / 8

    def test_zoom_in_and_out_from_options_and_the_setting(self):
        # Options of one terminal: Keys, New terminal, Close terminal, Zoom in, Zoom out
        dump, files = run(f"{LEFT},{DOWN},{DOWN},{DOWN},{OK}", SIZE, seconds=12)
        self.assertEqual([v.strip() for n, v in files.items() if n.startswith("t.size.")], ["12 24"])        # Large: 250 / 20, 240 / 10
        dump, files = run(f"{LEFT},{DOWN},{DOWN},{DOWN},{DOWN},{OK}", SIZE, seconds=12)
        self.assertEqual([v.strip() for n, v in files.items() if n.startswith("t.size.")], ["20 40"])        # Small: 250 / 12, 240 / 6
        dump, files = run("", SIZE, seconds=8, settings={"terminal_text_size": 2})
        self.assertEqual([v.strip() for n, v in files.items() if n.startswith("t.size.")], ["12 24"])

    def test_options_list(self):
        dump, _ = run(LEFT, SIZE, seconds=8)
        self.assertEqual(dump["page"]["title"], "Options")
        for label in ("Keys", "New terminal", "Close terminal", "Zoom in", "Zoom out"):
            self.assertIn(label, texts(dump))

    def test_keys_send_what_the_keypad_lacks(self):
        script = 'stty raw -echo; dd bs=1 count=6 of="$OUT/t.keys" 2>/dev/null; sleep 30'
        keys = []
        for position in (0, 1, 4, 14):                     # Tab, Esc, Ctrl-C, F1
            keys += [LEFT, OK] + [DOWN] * position + [OK]   # Options › Keys › the key
        dump, files = run(",".join(keys), script, seconds=26)
        self.assertEqual(files.get("t.keys", "").encode(), b"\t\x1b\x03\x1bOP")

    def test_symbols_reach_the_shell(self):
        """* opens stock's Symbols table; OK types the focused symbol: the new line (Enter), "." and "¡" (UTF-8)."""
        script = 'stty raw -echo; dd bs=1 count=4 of="$OUT/t.keys" 2>/dev/null; sleep 30'
        RIGHT = "106:250"
        keys = ["522:1500", OK, "522:1500", RIGHT, OK, "522:1500", DOWN, DOWN, DOWN, RIGHT, OK]   # ¡: the 17th, 5 a row
        dump, files = run(",".join(keys), script, seconds=20)
        got = files.get("t.keys", "").encode()
        self.assertIn(got[:1], (b"\r", b"\n"))          # Enter (a CR, or the line's NL before raw mode is set)
        self.assertEqual(got[1:], b".\xc2\xa1")

    def test_symbols_in_a_message_field(self):
        """The same table from a text field: * then OK on "@" types it into the message."""
        with tempfile.TemporaryDirectory(prefix="gui-symbols-") as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
            env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                       FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="9",
                       FLIPUI_KEYSCRIPT="30:400,139:400,28:900,108:500,522:1500,106:250,106:250,106:250,28:1200,0:800",
                       FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
            subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
            self.assertNotEqual(final["page"]["title"], "Symbols")
            fields = [i.get("text", "") for i in final["items"] if i.get("kind") == "field"]
            self.assertTrue(any(f.endswith("@") for f in fields), fields)      # typed after the draft's text

    def test_new_terminal_close_terminal_and_back(self):
        script = ('touch "$OUT/t.shell.$$"; trap "date +%s.%N > $OUT/.hup.$$ && mv $OUT/.hup.$$ $OUT/t.hup.$$; exit" HUP; '
                  'while :; do date +%s > "$OUT/t.alive.$$"; sleep 0.3; done')
        # New terminal; Options again: 1, 2, Keys, New, Close: Close terminal asks; Delete closes terminal 2
        keys = f"{LEFT},{DOWN},{OK},{LEFT},{DOWN},{DOWN},{DOWN},{DOWN},{OK},{LEFT}"
        dump, files = run(keys, script, seconds=18)
        shells = [n for n in files if n.startswith("t.shell.")]
        ended = float(files["ended"])          # a hangup at the GUI's own end is not Close terminal's
        hung = [n for n in files if n.startswith("t.hup.") and float(files[n]) < ended - 2]
        self.assertEqual(len(shells), 2)
        self.assertEqual(len(hung), 1, "Close terminal hung up one shell")
        self.assertEqual(dump["page"]["title"], "Terminal")                      # one left: no "n/m"
        # Back leaves the page; the shell lives on (its file keeps being written)
        dump, files = run(RIGHT_SOFT + ",0:4000", script, seconds=14)
        self.assertNotEqual(dump["page"]["title"], "Terminal")
        alive = [int(v) for n, v in files.items() if n.startswith("t.alive.")]
        self.assertTrue(alive and time.time() - max(alive) < 30)


if __name__ == "__main__":
    unittest.main()
