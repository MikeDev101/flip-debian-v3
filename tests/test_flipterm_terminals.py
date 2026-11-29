"""The recovery console (build/flipterm, docs/ui/terminal.md; the everyday terminal is the GUI's): three text sizes
reach the shell and change live; Options (the left soft key held) opens several terminals and closes one; the shared
terminal core (vt_core.h) keeps a terminal whose line is hung up for a moment, waits for closed shells and draws no
stray cells. build/flipterm/flipterm (ARM) under qemu-arm, its screen in a file; the shells report what they see in
files of their own."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/flipterm/flipterm"
HOLD, OK, UP, DOWN, LEFT, BACK = "139h800:900", "28:1200", "103:300", "108:300", "139:900", "158:300"


class Run:
    def __init__(self, tmp, size="Medium", keys="", seconds=6, script="sleep 60"):
        self.tmp = Path(tmp)
        (self.tmp / "size").write_text(size + "\n")
        self.env = dict(os.environ, FLIPTERM_FAKEFB=str(self.tmp / "fb"), FLIPTERM_SIZE_FILE=str(self.tmp / "size"),
                        FLIPTERM_TIMEOUT="0", FLIPTERM_EXIT_AFTER=str(seconds), FLIPTERM_KEYSCRIPT=keys, OUT=str(self.tmp))
        self.argv = ["qemu-arm", str(BINARY), "/bin/bash", "--norc", "-c", script]

    def start(self, **env):
        return subprocess.Popen(self.argv, env=dict(self.env, **env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def shells(self):
        return sorted(p.name for p in self.tmp.glob("shell.*"))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/flipterm/flipterm and qemu-arm")
class Terminal(unittest.TestCase):
    def test_each_text_size_reaches_the_shell(self):
        for size, expect in (("Small", "23 40"), ("Medium", "17 30"), ("Large", "14 24")):
            with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
                run = Run(tmp, size=size, seconds=3, script='stty size > "$OUT/stty"; sleep 30')
                run.start().wait(timeout=60)
                self.assertEqual((Path(tmp) / "stty").read_text().strip(), expect, size)

    def test_text_size_changes_live_and_is_kept(self):
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            run = Run(tmp, keys=f"{HOLD},{UP},{OK},{UP},{OK}", seconds=8,
                      script='while :; do stty size >> "$OUT/stty"; sleep 0.5; done')
            run.start().wait(timeout=60)
            seen = (Path(tmp) / "stty").read_text().split("\n")
            self.assertEqual(seen[0], "17 30"); self.assertEqual(seen[-2], "23 40")     # Medium, then Small
            self.assertEqual((Path(tmp) / "size").read_text().strip(), "Small")

    def test_a_cleared_screen_stays_clear_when_the_text_gets_smaller(self):
        """Coloured lines scroll away, the screen is cleared (as the login banner is), then Text size > Small: the
        taller screen gets blank lines below; the cleared lines do not come back above the prompt (found on the
        phone: the banner and cut cells came back)."""
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            script = ('for i in $(seq 1 25); do printf "\\033[3%dmline %d\\033[0m\\n" $((i%6+1)) $i; done; sleep 0.5; '
                      'printf "\\033[H\\033[2J~# "; sleep 30')
            run = Run(tmp, keys=f"0:2500,{HOLD},{UP},{OK},{UP},{OK}", seconds=8, script=script)
            run.start().wait(timeout=60)
            data = (Path(tmp) / "fb").read_bytes()
            coloured = 0
            for y in range(18, 302):
                for x in range(0, 240, 2):
                    r, g, b = data[y * 1024 + x * 4: y * 1024 + x * 4 + 3]
                    coloured += max(r, g, b) - min(r, g, b) > 60
            self.assertEqual(coloured, 0, "coloured lines from before the clear are on the screen")
            self.assertEqual((Path(tmp) / "size").read_text().strip(), "Small")

    def test_size_changes_after_the_login_banner_draw_no_stray_cells(self):
        """The phone's login banner (its bytes at 30 columns; uname as on the phone) wraps and fills the screen, the
        profile clears it, then Small and back to Medium: libvterm's reflow drew cells of no character in random
        colours on the second row (found on the phone)."""
        banner = ("Linux flip 4.14.186-gf745a32-dirty #1 SMP PREEMPT Wed Dec 27 18:22:29 CST 2023 armv7l\\r\\n\\r\\n"
                  "The programs included with the Debian GNU/Linux system are free software;\\r\\n"
                  "the exact distribution terms for each program are described in the\\r\\n"
                  "individual files in /usr/share/doc/*/copyright.\\r\\n\\r\\n"
                  "Debian GNU/Linux comes with ABSOLUTELY NO WARRANTY, to the extent\\r\\npermitted by applicable law.\\r\\n")
        script = (f"printf '{banner}'; sleep 0.3; printf '\\033[H\\033[2J~# id\\r\\nuid=0(root) gid=0(root) groups=0(root)\\r\\n~# '; "
                  "sleep 30")
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            keys = f"0:2500,{HOLD},{UP},{OK},{UP},{OK},{HOLD},{UP},{OK},{DOWN},{OK}"       # Small, then Medium
            run = Run(tmp, keys=keys, seconds=16, script=script)
            run.start().wait(timeout=60)
            self.assertEqual((Path(tmp) / "size").read_text().strip(), "Medium")
            data = (Path(tmp) / "fb").read_bytes()
            coloured = sum(1 for y in range(18, 302) for x in range(0, 240, 2)
                           if (lambda p: max(p) - min(p) > 60)(data[y * 1024 + x * 4: y * 1024 + x * 4 + 3]))
            self.assertEqual(coloured, 0, "stray coloured cells on the screen")

    def test_new_terminals_each_run_a_shell(self):
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            run = Run(tmp, keys=f"{HOLD},{DOWN},{OK},{HOLD},{DOWN},{OK}", seconds=10,
                      script='touch "$OUT/shell.$$"; sleep 60')
            run.start().wait(timeout=60)
            self.assertEqual(len(run.shells()), 3)

    def test_close_terminal_asks_and_closes_only_that_one(self):
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            # two terminals; Options on the second: 1, 2, New, Close: it asks; Cancel (the right key) goes back to
            # Options on Close terminal; OK asks again and the left key closes it: only that shell is hung up,
            # before the run ends
            keys = f"{HOLD},{DOWN},{OK},{HOLD},{DOWN},{DOWN},{OK},48:900,{OK},{LEFT}"
            run = Run(tmp, keys=keys, seconds=40, script='touch "$OUT/shell.$$"; trap "touch $OUT/hup.$$; exit" HUP; sleep 60 & wait')
            term = run.start()
            deadline = time.time() + 35
            while time.time() < deadline and not list(Path(tmp).glob("hup.*")):
                time.sleep(0.2)
            time.sleep(1.5)
            hung = [p.name.split(".")[1] for p in Path(tmp).glob("hup.*")]
            self.assertIsNone(term.poll())
            term.send_signal(signal.SIGTERM); term.wait(timeout=30)
            self.assertEqual(len(run.shells()), 2)
            self.assertEqual(len(hung), 1, "Close hung up more or fewer than one shell")
            self.assertEqual(f"shell.{hung[0]}", max(run.shells(), key=lambda n: (Path(tmp) / n).stat().st_mtime_ns))

    def test_a_line_hung_up_for_a_moment_is_not_a_closed_terminal(self):
        """login hangs its new line up as it starts (vhangup): the master sees a hangup while no one has the line
        open. Found on the phone: the second terminal was closed (and its login killed) at once. Here a
        shell lets go of its line for a second and takes it back; its terminal must live on."""
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            script = ('trap "touch $OUT/hup.$$" HUP; exec </dev/null >/dev/null 2>&1; sleep 1; '
                      'exec </dev/tty >/dev/tty 2>&1; touch "$OUT/shell.$$"; sleep 60')
            run = Run(tmp, keys=f"{HOLD},{DOWN},{OK}", seconds=10, script=script)
            run.start().wait(timeout=60)
            self.assertEqual(len(run.shells()), 2, "a terminal was closed while its shell lived")
            self.assertEqual(len(list(Path(tmp).glob("hup.*"))), 2)            # hung up only at the end, both

    def test_a_closed_terminals_shell_is_waited_for(self):
        """Close terminal hangs its shell up; the shell ends a moment later and must be waited for, not left a
        zombie (it was: found on the phone, after a run of closed terminals)."""
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            keys = f"{HOLD},{DOWN},{OK},{HOLD},{DOWN},{DOWN},{OK},{LEFT}"          # a second terminal, closed
            run = Run(tmp, keys=keys, seconds=40, script='trap "sleep 0.5; exit" HUP; touch "$OUT/shell.$$"; sleep 60 & wait')
            term = run.start()
            deadline = time.time() + 30
            while time.time() < deadline and len(run.shells()) < 2:
                time.sleep(0.2)
            time.sleep(9)                                                        # the keys done, the shell ended
            zombies = [c for c in Path(f"/proc/{term.pid}/task/{term.pid}/children").read_text().split()
                       if Path(f"/proc/{c}/stat").read_text().split(") ")[1][0] == "Z"]
            children = Path(f"/proc/{term.pid}/task/{term.pid}/children").read_text().split()
            term.send_signal(signal.SIGTERM); term.wait(timeout=30)
            self.assertEqual(len(run.shells()), 2)
            self.assertEqual(zombies, [], "a closed terminal's shell is a zombie")
            self.assertEqual(len(children), 1, "the closed terminal's shell is still a child")

    def test_the_text_menu_starts_failing_shells_at_most_one_a_second(self):
        """Without the GUI a terminal whose shell ends gets a new one; a shell that fails at once must not be
        restarted as fast as it fails (on the phone it was, hundreds in seconds)."""
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            run = Run(tmp, seconds=5, script='touch "$OUT/shell.$$"; exit 1')
            run.start().wait(timeout=60)
            self.assertLessEqual(len(run.shells()), 7)

    def test_only_the_first_terminal_opens_the_text_menu(self):
        """Without the GUI the first terminal's login profile opens the text menu (flip-menu); a New terminal is a
        shell: it is started with FLIP_MENU_RAN, which the profile reads."""
        with tempfile.TemporaryDirectory(prefix="flipterm-") as tmp:
            run = Run(tmp, keys=f"{HOLD},{DOWN},{OK}", seconds=8,
                      script='env -u OUT > "$OUT/env.$$" 2>/dev/null || env > "$OUT/env.$$"; sleep 60', size="Medium")
            run.env.pop("FLIP_MENU_RAN", None)
            run.start().wait(timeout=60)
            envs = sorted(Path(tmp).glob("env.*"), key=lambda p: p.stat().st_mtime_ns)
            self.assertEqual(len(envs), 2)
            self.assertNotIn("FLIP_MENU_RAN=1", envs[0].read_text().split("\n"))
            self.assertIn("FLIP_MENU_RAN=1", envs[1].read_text().split("\n"))


if __name__ == "__main__":
    unittest.main()
