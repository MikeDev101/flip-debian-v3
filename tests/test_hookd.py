"""build/tools/flip-hookd.c, the runner of the radio bridge's hooks (docs/platform/privileges.md "The RIL"): only the
served uids, only the allowlisted programs with their argument rules (flip-nitz never gets --root, --set-time or a
text that is an option), the program's wait status back, a fixed environment, requests in parallel, and a malformed
message refused. Built for the host; the programs are scripts in a tree under FLIP_HOOKD_PREFIX."""
import os
from pathlib import Path
import shutil
import socket
import struct
import sys
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "build/tools/flip-hookd.c"
PROGRAMS = ("flip-call-event", "flip-sms-event", "flip-alert-event", "flip-radio-restore", "flip-data", "flip-flight", "flip-nitz")
# each fake program records its arguments and environment, then exits with the code in its .exit file (default 0)
FAKE = """#!/bin/sh
name=${0##*/}
for a in "$@"; do printf '%s\\n' "$a"; done > "$0.args"; env > "$0.env"
[ -f "$0.say" ] && cat "$0.say"
[ -f "$0.sleep" ] && { sleep "$(cat "$0.sleep")"; echo done > "$0.slept"; }
exit "$(cat "$0.exit" 2>/dev/null || echo 0)"
"""


@unittest.skipUnless(shutil.which("gcc"), "needs gcc")
class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="hookd-build-")
        cls.binary = Path(cls.build.name) / "flip-hookd"
        subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.binary), str(SOURCE)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self, uids=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="hookd-"); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.bin = base / "usr/local/sbin"; self.bin.mkdir(parents=True)
        for name in PROGRAMS:
            (self.bin / name).write_text(FAKE); (self.bin / name).chmod(0o755)
        self.socket = str(base / "hookd.sock")
        self.ui_socket = str(base / "ui-hook.sock")
        self.start(str(os.getuid()))

    def start(self, uids, ui_uids=None):
        if getattr(self, "daemon", None):
            self.daemon.kill(); self.daemon.wait()
        for path in (self.socket, self.ui_socket):
            if os.path.exists(path):
                os.unlink(path)                          # wait for the new daemon's sockets, not the old files
        env = dict(os.environ, FLIP_HOOKD_PREFIX=self.tmp.name, FLIP_HOOKD_UIDS=uids, FLIP_HOOKD_UI_UIDS=ui_uids or uids,
                   FLIP_HOOKD_UI_EXES=getattr(self, "ui_exes", ""),
                   SECRET_FROM_PARENT="1")
        self.daemon = subprocess.Popen([str(self.binary), self.socket, self.ui_socket], env=env, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda d=self.daemon: (d.kill(), d.wait()))
        for _ in range(100):
            if os.path.exists(self.socket) and os.path.exists(self.ui_socket):
                return
            time.sleep(0.02)
        self.fail("flip-hookd did not start")

    def ask(self, *argv, raw=None, answer=False):
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
            s.settimeout(10); s.connect(self.socket)
            s.send(raw if raw is not None else b"".join(a.encode() + b"\0" for a in argv))
            data = s.recv(1024)
        status = struct.unpack("i", data[:4])[0]
        return (status, data[4:]) if answer else status

    def ran(self, name):
        args = self.bin / f"{name}.args"
        if not args.exists():
            return None
        text = args.read_text().splitlines(); args.unlink()
        return text



class Hookd(Fixture):
    def test_runs_an_allowed_hook_and_returns_its_status(self):
        (self.bin / "flip-sms-event.exit").write_text("3")
        self.assertEqual(self.ask("/usr/local/sbin/flip-sms-event"), 3 << 8)
        self.assertEqual(self.ran("flip-sms-event"), [])
        self.assertEqual(self.ask("/usr/local/sbin/flip-call-event"), 0)
        self.assertEqual(self.ran("flip-call-event"), [])

    def test_argument_rules(self):
        self.assertEqual(self.ask("/usr/local/sbin/flip-data", "reconcile"), 0)
        self.assertEqual(self.ran("flip-data"), ["reconcile"])
        self.assertEqual(self.ask("/usr/local/sbin/flip-flight", "apply"), 0)
        self.assertEqual(self.ran("flip-flight"), ["apply"])
        self.assertEqual(self.ask("/usr/local/sbin/flip-flight", "emergency-off"), 0)
        self.assertEqual(self.ran("flip-flight"), ["emergency-off"])
        for refused in (["/usr/local/sbin/flip-data", "reset"], ["/usr/local/sbin/flip-flight"],
                        ["/usr/local/sbin/flip-call-event", "x"], ["/usr/local/sbin/flip-flight", "apply", "x"]):
            with self.subTest(refused=refused):
                self.assertEqual(self.ask(*refused), -1); self.assertIsNone(self.ran(refused[0].rsplit("/", 1)[1]))

    def test_nitz(self):
        nitz = "/usr/local/sbin/flip-nitz"
        for good in (["--apply"], ["--apply", "--mcc", "310"], ["--apply", "--age-ms", "12", '"25/11/22,08:12:34-20,0"'],
                     ["--apply", "--mcc", "310", "--age-ms", "0", "25/11/22,08:12:34+04,1"]):
            with self.subTest(good=good):
                self.assertEqual(self.ask(nitz, *good), 0); self.assertEqual(self.ran("flip-nitz"), good)
        for bad in ([], ["--apply", "--root", "/tmp"], ["--apply", "--set-time", "0"], ["--apply", "--mcc", "31a"],
                    ["--apply", "--age-ms", "5", "--set-zone"], ["--apply", "--age-ms", "5"], ["--apply", "x"],
                    ["--apply", "--age-ms", "5", "25/11/22;rm"], ["--apply", "--age-ms", "5", "a" * 65], ["--replay"]):
            with self.subTest(bad=bad):
                self.assertEqual(self.ask(nitz, *bad), -1); self.assertIsNone(self.ran("flip-nitz"))

    def test_unknown_programs_and_malformed_messages(self):
        self.assertEqual(self.ask("/bin/sh", "-c", "true"), -1)
        self.assertEqual(self.ask("/usr/local/sbin/../sbin/flip-call-event"), -1)
        self.assertEqual(self.ask(raw=b"/usr/local/sbin/flip-call-event"), -1)                 # no final NUL
        self.assertEqual(self.ask(*(["/usr/local/sbin/flip-nitz", "--apply"] + ["x"] * 8)), -1)  # more than 8
        self.assertIsNone(self.ran("flip-call-event"))

    def test_a_caller_not_served_gets_nothing(self):
        self.start("99999")
        self.assertEqual(self.ask("/usr/local/sbin/flip-call-event"), -1)
        self.assertIsNone(self.ran("flip-call-event"))

    def environment(self, name):
        return dict(line.split("=", 1) for line in (self.bin / f"{name}.env").read_text().splitlines() if "=" in line)

    def test_fixed_environment(self):
        self.ask("/usr/local/sbin/flip-alert-event")
        env = self.environment("flip-alert-event")
        self.assertNotIn("SECRET_FROM_PARENT", env); self.assertNotIn("LD_PRELOAD", env)
        self.assertNotIn("FLIP_RADIO_RESTORE_OWNER", env)
        self.assertEqual(env["PATH"], "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")

    def test_the_restore_learns_its_owner_from_the_kernel(self):
        """flip-radio-restore serves only the adapter that asked: its process id, as SO_PEERCRED reports it (the
        restore exits 2 without it; found on the phone: every restore the bridge asked for failed)."""
        self.assertEqual(self.ask("/usr/local/sbin/flip-radio-restore"), 0)
        self.assertEqual(self.environment("flip-radio-restore")["FLIP_RADIO_RESTORE_OWNER"], str(os.getpid()))

    def test_flip_mobiled_steps_and_their_answers(self):
        """flip-data's four steps for flip-mobiled; its answer (the first 256 bytes of its output) after the status."""
        (self.bin / "flip-data.say").write_text("retry 5000\n" + "x" * 400)
        (self.bin / "flip-data.exit").write_text("1")
        status, said = self.ask("/usr/local/sbin/flip-data", "connect", "default", "3", answer=True)
        self.assertEqual(status, 1 << 8); self.assertEqual(len(said), 256); self.assertTrue(said.startswith(b"retry 5000\n"))
        self.assertEqual(self.ran("flip-data"), ["connect", "default", "3"])
        (self.bin / "flip-data.say").unlink(); (self.bin / "flip-data.exit").unlink()
        for good in (["down", "default"], ["settings"], ["reconcile"]):
            self.assertEqual(self.ask("/usr/local/sbin/flip-data", *good, answer=True), (0, b"")); self.assertEqual(self.ran("flip-data"), good)
        for bad in (["connect", "default"], ["connect", "dun", "1"], ["connect", "default", "1x"], ["connect", "default", "1234567"],
                    ["down", "dun"], ["up", "default"], ["status"]):
            with self.subTest(bad=bad):
                self.assertEqual(self.ask("/usr/local/sbin/flip-data", *bad), -1); self.assertIsNone(self.ran("flip-data"))

    def test_a_caller_that_hangs_up_ends_the_program(self):
        (self.bin / "flip-data.sleep").write_text("30")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET); s.connect(self.socket)
        s.send(b"/usr/local/sbin/flip-data\0settings\0")
        deadline = time.monotonic() + 5
        while not (self.bin / "flip-data.args").exists():
            self.assertLess(time.monotonic(), deadline); time.sleep(0.02)
        s.close()
        time.sleep(1.5)
        out = subprocess.run(["pgrep", "-f", str(self.bin / "flip-data") + " settings"], capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), ""); self.assertFalse((self.bin / "flip-data.slept").exists())

    def test_a_caller_that_only_stops_sending_still_gets_the_answer(self):
        (self.bin / "flip-data.sleep").write_text("0.5")
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
            s.settimeout(10); s.connect(self.socket)
            s.send(b"/usr/local/sbin/flip-data\0settings\0"); s.shutdown(socket.SHUT_WR)
            self.assertEqual(struct.unpack("i", s.recv(1024)[:4])[0], 0)
        self.assertTrue((self.bin / "flip-data.slept").exists())

    def test_requests_run_in_parallel(self):
        (self.bin / "flip-radio-restore.sleep").write_text("2")
        results = {}
        slow = threading.Thread(target=lambda: results.__setitem__("slow", self.ask("/usr/local/sbin/flip-radio-restore")))
        slow.start(); time.sleep(0.3)
        started = time.monotonic(); self.assertEqual(self.ask("/usr/local/sbin/flip-call-event"), 0)
        self.assertLess(time.monotonic() - started, 1.0)                     # not queued behind the slow one
        slow.join(10); self.assertEqual(results["slow"], 0)

    def test_at_most_24_handlers_a_socket_the_rest_wait_their_turn(self):
        """No caller can fill the phone with root handlers: past 24 at a time the socket is not read; a caller then
        waits in its queue (never refused) until one ends. The GUI's socket has 24 of its own."""
        (self.bin / "flip-radio-restore.sleep").write_text("2")
        results = []
        slow = [threading.Thread(target=lambda: results.append(self.ask("/usr/local/sbin/flip-radio-restore")))
                for _ in range(24)]
        for thread in slow:
            thread.start()
        time.sleep(0.8)                                                       # all 24 are being handled
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:     # the GUI's socket: not held up
            s.settimeout(10); s.connect(self.ui_socket); s.send(b"1\0nothing\0")
            started = time.monotonic(); s.recv(4)
            self.assertLess(time.monotonic() - started, 1.0)
        started = time.monotonic(); self.assertEqual(self.ask("/usr/local/sbin/flip-call-event"), 0)
        self.assertGreater(time.monotonic() - started, 0.5)                 # waited for a slot
        for thread in slow:
            thread.join(10)
        self.assertEqual(results, [0] * 24)
        started = time.monotonic(); self.assertEqual(self.ask("/usr/local/sbin/flip-call-event"), 0)
        self.assertLess(time.monotonic() - started, 1.0)                     # every slot came back



# a GUI helper: records its arguments, environment and standard input; answers on its output and error; with
# FLIP_BT_PAIR_FD it writes to that descriptor; exits with its .exit (default 0); .sleep keeps it running
UI_FAKE = """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a"; done > "$0.args"; env > "$0.env"
cat > "$0.stdin"
echo "out of ${0##*/}"; echo "err of ${0##*/}" >&2
[ -n "$FLIP_BT_PAIR_FD" ] && echo pairing >&"$FLIP_BT_PAIR_FD"
[ -f "$0.sleep" ] && { sleep "$(cat "$0.sleep")"; echo done > "$0.slept"; }
exit "$(cat "$0.exit" 2>/dev/null || echo 0)"
"""
UI_PROGRAMS = ("usr/local/sbin/flip-camera", "usr/local/sbin/flip-wifi", "usr/local/sbin/flip-message", "usr/local/sbin/flip-bt-pair", "usr/sbin/reboot",
               "usr/local/sbin/flip-bt-peers", "usr/local/sbin/flip-media", "usr/local/sbin/flip-device-identity")
CLIENT = """#include "flip-ui-hook.h"
#include <stdio.h>
int main(int argc, char **argv) { int extra[2] = {getenv("EXTRA") ? atoi(getenv("EXTRA")) : -1,
    getenv("EXTRA2") ? atoi(getenv("EXTRA2")) : -1};
    (void)argc; return ui_hook_exit_code(ui_hook_run(argv + 1, extra, extra[1] >= 0 ? 2 : extra[0] >= 0 ? 1 : 0)); }
"""


@unittest.skipUnless(shutil.which("gcc"), "needs gcc")
class GuiHandOver(Fixture):
    """The GUI's socket: the program runs on the caller's descriptors; the table of build/tools/flip-ui-hook.h."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (Path(cls.build.name) / "client.c").write_text(CLIENT)
        cls.client = Path(cls.build.name) / "client"
        subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(SOURCE.parent), "-o", str(cls.client),
                        str(Path(cls.build.name) / "client.c")], check=True)

    def setUp(self, uids=None):
        # the GUI's executables here: the test's client, and Python for the requests the tests write by hand
        self.ui_exes = f"{self.client},{os.path.realpath(sys.executable)}"
        super().setUp()
        for name in UI_PROGRAMS:
            path = Path(self.tmp.name) / name
            path.parent.mkdir(parents=True, exist_ok=True); path.write_text(UI_FAKE); path.chmod(0o755)

    def hand(self, *argv, stdin=b"", extra=False):
        """The C client of flip-ui-hook.h: (exit code, output, error, what the pairing socket got)."""
        env = dict(os.environ, FLIP_UI_HOOK_SOCKET=self.ui_socket)
        pair = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET) if extra else None
        if pair:
            env["EXTRA"] = str(pair[1].fileno())
        done = subprocess.run([str(self.client), *argv], input=stdin, capture_output=True, env=env, timeout=20,
                              pass_fds=(pair[1].fileno(),) if pair else ())
        got = None
        if pair:
            pair[1].close(); pair[0].settimeout(2)
            try:
                got = pair[0].recv(100)
            except socket.timeout:
                got = None
            pair[0].close()
        return done.returncode, done.stdout, done.stderr, got

    def recorded(self, name):
        path = Path(self.tmp.name) / name
        return path.with_name(path.name + ".args").read_text().splitlines() if path.with_name(path.name + ".args").exists() else None

    def test_runs_on_the_callers_descriptors(self):
        (Path(self.tmp.name) / "usr/local/sbin/flip-wifi.exit").write_text("3")
        code, out, err, _ = self.hand("flip-wifi", "connect", "--hex", "6162", "--stdin", stdin=b"secret\n")
        self.assertEqual((code, out, err), (3, b"out of flip-wifi\n", b"err of flip-wifi\n"))
        self.assertEqual(self.recorded("usr/local/sbin/flip-wifi"), ["connect", "--hex", "6162", "--stdin"])
        self.assertEqual((Path(self.tmp.name) / "usr/local/sbin/flip-wifi.stdin").read_bytes(), b"secret\n")
        env = (Path(self.tmp.name) / "usr/local/sbin/flip-wifi.env").read_text()
        self.assertNotIn("SECRET_FROM_PARENT", env); self.assertNotIn("FLIP_UI_HOOK_SOCKET", env)
        self.assertIn("HOME=/root", env)

    def test_minimal_mode(self):
        setting = Path(self.tmp.name) / "etc/flip/minimal_mode"; setting.parent.mkdir(parents=True)
        left_out = (("flip-hotspot", "start"), ("flip-usb", "set", "networking", "on"), ("flip-usb", "set", "tethering", "on"),
                    ("flip-usb", "set", "tethering"), ("flip-bt-tether", "set", "on"), ("flip-ffmpeg-live", "-i", "http://one.example/live"), ("flip-browser", "3", "4", "240", "272"), ("/bin/login", "-p", "-f", "root"))
        kept = (("flip-hotspot", "stop"), ("flip-hotspot", "status"), ("flip-usb", "set", "tethering", "off"), ("flip-bt-tether", "set", "off"),
                ("flip-usb", "set", "file-transfer", "on"), ("flip-wifi", "scan"), ("flip-bt", "up"), ("flip-call", "dial", "1"))
        for value, refused in (("1\n", True), ("0\n", False), ("junk\n", False)):
            setting.write_text(value)
            for argv in left_out[:3] if not refused else left_out:
                with self.subTest(value=value, argv=argv):
                    self.assertEqual(self.hand(*argv)[0] == 126, refused)
            for argv in kept:
                with self.subTest(value=value, argv=argv):
                    self.assertNotEqual(self.hand(*argv)[0], 126)

    def test_refusals(self):
        for argv in (("flip-media", "list"),                       # not a program of the table: the GUI's own
                     ("flip-message", "read", "7"),                # the store's verbs are the GUI's own
                     ("reboot", "now"),                            # no arguments for reboot
                     ("bluetoothctl", "scan", "on"),               # not a program of the table
                     ("flip-wifi", *["x"] * 49),                   # too many arguments (UI_HOOK_MAX_ARGS 48)
                     ("flip-wifi",),                               # no verb
                     ("flip-wifi", "remove-everything"),           # not a verb the GUI uses
                     ("flip-sms", "ingest"),                       # the helper's, not the GUI's
                     ("flip-flight", "emergency-off"),
                     ("flip-call", "route", "--call", "1"),
                     ("/usr/local/sbin/flip-call-event",),         # the radio's programs are not the GUI's
                     ("flip-bt-pair",)):                           # flip-bt-pair needs its pairing socket
            with self.subTest(argv=argv):
                code, out, _, _ = self.hand(*argv)
                self.assertEqual((code, out), (126, b""))
        self.assertIsNone(self.recorded("usr/local/sbin/flip-media")); self.assertIsNone(self.recorded("usr/sbin/reboot"))

    def test_identity_verbs(self):
        # About phone ("", "status") and the E-Label ("label": missing here, the page showed "Unavailable");
        # any other verb is refused before the program runs
        for verb in ("status", "label"):
            self.assertEqual(self.hand("flip-device-identity", verb)[0], 0, verb)
        self.assertEqual(self.hand("flip-device-identity", "dump")[0], 126)

    def test_allowed_shapes(self):
        body = "first line\nsecond line " + "x" * 3000 + " é"                 # a real message: lines, long, UTF-8
        for argv, path in ((("flip-message", "send", "--revision", "3", "k", "5550100", "", "/p/1.jpg", "/p/2.jpg"),
                            "usr/local/sbin/flip-message"),                  # pictures without text: an empty body
                           (("flip-message", "send", "--revision", "3", "k", "5550100", body), "usr/local/sbin/flip-message"),
                           (("flip-message", "send", "--revision", "3", "k", "5550100", "hi"), "usr/local/sbin/flip-message"),
                           (("flip-wifi", "connect", "--hex", "6162", "--stdin"), "usr/local/sbin/flip-wifi"),
                           (("reboot",), "usr/sbin/reboot"),
                           (("flip-device-identity", "label"), "usr/local/sbin/flip-device-identity"),   # E-Label (*#07#)
                           (("flip-bt-peers", "scan"), "usr/local/sbin/flip-bt-peers")):
            with self.subTest(argv=argv):
                self.assertEqual(self.hand(*argv)[0], 0)
                # the fake records one argument a line: the body's own newline is compared the same way
                self.assertEqual("\n".join(self.recorded(path)), "\n".join(argv[1:]))

    def test_pairing_socket_is_its_descriptor_3(self):
        code, _, _, got = self.hand("flip-bt-pair", extra=True)
        self.assertEqual((code, got), (0, b"pairing\n"))
        self.assertIn("FLIP_BT_PAIR_FD=3", (Path(self.tmp.name) / "usr/local/sbin/flip-bt-pair.env").read_text())
        code, _, _, _ = self.hand("flip-wifi", "up", extra=True)          # a fourth descriptor for anything else
        self.assertEqual(code, 126)

    def test_the_cameras_two_descriptors_are_its_3_and_4(self):
        camera = Path(self.tmp.name) / "usr/local/sbin/flip-camera"
        camera.write_text('#!/bin/sh\necho control >&3; echo pixels >&4; [ "$1 $2" = "3 4" ]\n'); camera.chmod(0o755)
        pairs = [socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET) for _ in range(2)]
        env = dict(os.environ, FLIP_UI_HOOK_SOCKET=self.ui_socket, EXTRA=str(pairs[0][1].fileno()),
                   EXTRA2=str(pairs[1][1].fileno()))
        done = subprocess.run([str(self.client), "flip-camera", "3", "4"], env=env, capture_output=True, timeout=20,
                              pass_fds=(pairs[0][1].fileno(), pairs[1][1].fileno()))
        self.assertEqual(done.returncode, 0)
        for pair, word in zip(pairs, (b"control\n", b"pixels\n")):
            pair[1].close(); pair[0].settimeout(2); self.assertEqual(pair[0].recv(100), word); pair[0].close()
        self.assertEqual(self.hand("flip-camera", "3", "4")[0], 126)            # without its two: refused
        self.assertEqual(self.hand("flip-camera", "3", "4", extra=True)[0], 126)  # with one: refused

    def test_the_caller_gone_ends_the_program(self):
        (Path(self.tmp.name) / "usr/local/sbin/flip-wifi.sleep").write_text("30")
        env = dict(os.environ, FLIP_UI_HOOK_SOCKET=self.ui_socket)
        caller = subprocess.Popen([str(self.client), "flip-wifi", "scan"], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        deadline = time.monotonic() + 5
        while self.recorded("usr/local/sbin/flip-wifi") is None:
            self.assertLess(time.monotonic(), deadline); time.sleep(0.02)
        caller.kill(); caller.wait()                                   # the GUI's timeout kills its child
        time.sleep(1.5)
        out = subprocess.run(["pgrep", "-f", str(Path(self.tmp.name) / "usr/local/sbin/flip-wifi")], capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), ""); self.assertFalse((Path(self.tmp.name) / "usr/local/sbin/flip-wifi.slept").exists())

    def test_the_terminals_login_owns_its_pty(self):
        """The Terminal's root shell: /bin/login -p -f root as the session leader of the passed pty, with the
        terminal's variables only."""
        login = Path(self.tmp.name) / "bin/login"; login.parent.mkdir(exist_ok=True)
        login.write_text('#!/bin/sh\n{ echo "tty=$(tty)"; echo "sid=$(cut -d" " -f6 /proc/$$/stat)"; echo "pid=$$"; env; } > "$0.seen" 2>&1\n')
        login.chmod(0o755)
        main, side = os.openpty()
        env = dict(os.environ, FLIP_UI_HOOK_SOCKET=self.ui_socket, TERM="xterm-256color", FLIPTERM="1",
                   COLUMNS="40", SECRET_FROM_PARENT="1")
        done = subprocess.run([str(self.client), "/bin/login", "-p", "-f", "root"], stdin=side, stdout=side, stderr=side,
                              env=env, timeout=20)
        os.close(side); os.close(main)
        self.assertEqual(done.returncode, 0)
        seen = (login.parent / "login.seen").read_text().splitlines()
        value = {line.split("=", 1)[0]: line.split("=", 1)[1] for line in seen if line.startswith(("tty=", "sid=", "pid="))}
        self.assertTrue(value["tty"].startswith("/dev/pts/"), value)               # its terminal: the pty
        self.assertEqual(value["sid"], value["pid"])                               # its own session
        self.assertIn("TERM=xterm-256color", seen); self.assertIn("FLIPTERM=1", seen); self.assertIn("COLUMNS=40", seen)
        self.assertNotIn("SECRET_FROM_PARENT=1", seen)
        self.assertEqual(self.hand("/bin/login", "-f", "root")[0], 126)            # only exactly -p -f root

    def test_only_the_named_variables_pass(self):
        message = b"4\0/bin/login\0-p\0-f\0root\0TERM=vt100\0LD_PRELOAD=/tmp/x.so\0"
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
            s.settimeout(10); s.connect(self.ui_socket)
            s.sendmsg([message], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("3i", 0, 1, 2))])
            self.assertEqual(struct.unpack("i", s.recv(16))[0], -1)
        for wrong in (b"3\0flip-wifi\0up\0", b"x\0flip-wifi\0up\0", b"0\0flip-wifi\0up\0"):   # count wrong or missing
            with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
                s.settimeout(10); s.connect(self.ui_socket)
                s.sendmsg([wrong], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("3i", 0, 1, 2))])
                self.assertEqual(struct.unpack("i", s.recv(16))[0], -1, wrong)
        self.assertIsNone(self.recorded("usr/local/sbin/flip-wifi"))
        message = b"2\0flip-wifi\0up\0TERM=vt100\0"                              # a program that takes none
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
            s.settimeout(10); s.connect(self.ui_socket)
            s.sendmsg([message], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("3i", 0, 1, 2))])
            self.assertEqual(struct.unpack("i", s.recv(16))[0], -1)

    def test_only_the_gui_itself_is_served(self):
        """Another program of the GUI's user (flip-ffmpeg parsing the person's media) is refused: the same client
        copied to another path stands for it."""
        other = Path(self.tmp.name) / "flip-ffmpeg"
        shutil.copy2(self.client, other)
        env = dict(os.environ, FLIP_UI_HOOK_SOCKET=self.ui_socket)
        done = subprocess.run([str(other), "flip-wifi", "up"], capture_output=True, env=env, timeout=20)
        self.assertEqual(done.returncode, 126)
        self.assertIsNone(self.recorded("usr/local/sbin/flip-wifi"))
        self.assertEqual(self.hand("flip-wifi", "up")[0], 0)                   # the GUI itself still is

    def test_a_caller_not_served_on_the_guis_socket(self):
        self.start(str(os.getuid()), ui_uids="0" if os.getuid() else "1")
        self.assertEqual(self.hand("flip-wifi", "up")[0], 126); self.assertIsNone(self.recorded("usr/local/sbin/flip-wifi"))

    def test_the_radios_hooks_are_served_without_the_guis_socket(self):
        self.daemon.kill(); self.daemon.wait()
        os.unlink(self.socket)
        blocked = Path(self.tmp.name) / "no-such-dir/ui.sock"                # cannot be bound
        env = dict(os.environ, FLIP_HOOKD_PREFIX=self.tmp.name, FLIP_HOOKD_UIDS=str(os.getuid()))
        self.daemon = subprocess.Popen([str(self.binary), self.socket, str(blocked)], env=env, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda d=self.daemon: (d.kill(), d.wait()))
        for _ in range(100):
            if os.path.exists(self.socket):
                break
            time.sleep(0.02)
        self.assertEqual(self.ask("/usr/local/sbin/flip-call-event"), 0)
        self.assertIsNone(self.daemon.poll())

    def test_every_verb_the_gui_writes_is_allowed(self):
        """Each literal {"helper", "verb" in build/gui for a helper of the table is one the broker runs (a GUI change
        that adds a verb must add it to build/tools/flip-ui-hook.h, or the action is refused on the phone). Two calls'
        "swap" once reached the phone without it (deployed before this suite ran); verbs chosen in a
        conditional are read too."""
        import re
        header = (SOURCE.parent / "flip-ui-hook.h").read_text()
        table = dict(re.findall(r'\.name = "([^"]+)".*?\.list = (ui_hook_\w+)', header))
        lists = {name: re.findall(r'"([^"]*)"', body) for name, body in re.findall(r"UI_HOOK_LIST\((ui_hook_\w+), (.*?)\);", header)}
        missing = []
        for source in (ROOT / "build/gui").glob("*.c"):
            # the verb may be a choice ({"flip-call", hold ? "hold" : "resume", ...}): every literal in it counts
            for helper, verb_expression in re.findall(r'"(flip-[a-z-]+)"\s*,\s*([^,}]+)', source.read_text()):
                for verb in re.findall(r'"([^"]+)"', verb_expression):
                    if helper in table and verb not in lists[table[helper]] and not (helper == "flip-message"):
                        missing.append(f"{source.name}: {helper} {verb}")
        self.assertEqual(missing, [])

    def test_the_guis_programs_are_not_the_radios(self):
        self.assertEqual(self.ask("/usr/local/sbin/flip-wifi", "up"), -1)


@unittest.skipUnless(shutil.which("gcc"), "needs gcc")
class ParserHandOver(Fixture):
    """The media parser's entry runs as its own user (FLIP_PARSE_UID) or not at all. Here the broker is not root,
    so it cannot change users: the request must fail closed. The drop itself is proven on the phone
    (journeys/media_parser.py: the parser's uid, groups and limits while it parses); this host's AppArmor
    (apparmor_restrict_unprivileged_userns) refuses it inside a user namespace."""
    def test_never_runs_without_dropping(self):
        for path, count in (("usr/local/bin/flip-ffmpeg", 5), ("usr/local/bin/flip-ffmpeg-live", 3)):      # a station: no file
            with self.subTest(program=path): self.never_runs(path, count)

    def never_runs(self, path, count):
        parser = Path(self.tmp.name) / path
        parser.parent.mkdir(parents=True, exist_ok=True)
        parser.write_text('#!/bin/sh\ntouch "$0.ran"\n'); parser.chmod(0o755)
        # the caller is not one of the GUI's executables (none are named here): an unprivileged entry needs none
        with open(os.devnull, "rb") as source, open(os.devnull, "wb") as target, \
                socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
            s.settimeout(10); s.connect(self.ui_socket)
            descriptors = [0, 1, 2, source.fileno(), target.fileno()][:count]
            s.sendmsg([b"2\0%s\0--version\0" % parser.name.encode()],
                      [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("%di" % count, *descriptors))])
            status = struct.unpack("i", s.recv(4))[0]
        self.assertTrue(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 127, status)
        self.assertFalse(parser.with_name(parser.name + ".ran").exists())


if __name__ == "__main__":
    unittest.main()
