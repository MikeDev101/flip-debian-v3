"""flip-wifi connect/saved/forget with every external command mocked (no radio, no root, private directories).
Covers: older saved networks are kept, names that would break a config file, rejected input, failed association
and failed saving leave the saved list untouched, and no child process ever sees the password.
python3 -I -m unittest discover -s tests -p test_wifi_backend.py"""
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-wifi"
TOOL = ROOT / "tools/platform/wifi/flip-wifi-config"
PASSWORD = "correct horse battery"
KEY = "515dc461c61fa8ec73540f7d03defa68f0d78f23e3695e96166896540debc194"       # PBKDF2(PASSWORD, "HomeNet")
OLD_KEY = "a" * 64
# the lease client's command lines (flip-wifi-event): ask (wait for an address, then renew in the background), release
REQUEST = ["-f", "/usr/share/flip/dhcpcd.conf", "-4", "-w", "-t", "40", "-m", "0", "wlan0"]
RELEASE, EXIT = ["-4", "-k", "wlan0"], ["-4", "-x", "wlan0"]
STUB = r'''#!/usr/bin/python3 -IB
import json, os, signal, sys, time
from pathlib import Path
root = Path(os.environ["WIFI_TEST_ROOT"]); name = os.path.basename(sys.argv[0])
record = dict(name=name, argv=sys.argv[1:], env=dict(os.environ))
record["std"] = [os.readlink(f"/proc/self/fd/{n}") for n in (0, 1, 2)]
if name == "wpa_supplicant":
    conf = Path(sys.argv[sys.argv.index("-c") + 1])
    record["conf"] = conf.read_text(); record["mode"] = oct(conf.stat().st_mode & 0o777)
    store = root / "etc/wpa.conf"; record["store_at_start"] = store.read_text() if store.exists() else None
    record["open_files"] = [os.readlink(f"/proc/self/fd/{n}") for n in os.listdir("/proc/self/fd") if os.path.islink(f"/proc/self/fd/{n}")]
if name in ("wpa_supplicant", "dhcpcd", "wpa_cli"):                          # what the world looked like at this call
    store = root / "etc/wpa.conf"; record["store"] = store.read_text() if store.exists() else None
    pids = (root / "watchers").read_text().split() if (root / "watchers").exists() else []
    record["watchers_alive"] = [p for p in pids if os.path.exists(f"/proc/{p}/comm") and open(f"/proc/{p}/comm").read().strip() == "wpa_cli"]
    record["open_files"] = [os.readlink(f"/proc/self/fd/{n}") for n in os.listdir("/proc/self/fd") if os.path.islink(f"/proc/self/fd/{n}")]
with (root / "calls").open("a") as log: log.write(json.dumps(record) + "\n")
if name == "getent":                                                             # the resolver: two families, repeated lines
    if not (root / "no-dns").exists():
        print("192.0.2.123  STREAM pool.ntp.org\n192.0.2.123  DGRAM\n192.0.2.123  RAW\n192.0.2.124  STREAM\n2001:db8::7b STREAM\n2001:db8::7b DGRAM")
if name == "flip-nitz":
    sys.exit(int((root / "nitz-status").read_text()) if (root / "nitz-status").exists() else 0)
if name == "iw":
    if "dump" not in sys.argv and (root / "iw-busy").exists(): sys.exit(240)          # "Device or resource busy"
    sys.stdout.write((root / "iw-out").read_text() if (root / "iw-out").exists() else "")
if name == "pkill" and "-P" in sys.argv:                                        # cancelling a real child: the real tool
    os.execv("/usr/bin/pkill", ["pkill"] + sys.argv[1:])
if name == "wpa_cli" and "-a" in sys.argv:                                     # the watcher: stays in the background
    if (root / "watcher-fails").exists(): sys.exit(255)
    if os.fork():
        sys.exit(0)
    os.setsid()
    for fd in (0, 1, 2): os.close(fd)
    Path(sys.argv[sys.argv.index("-P") + 1]).write_text(str(os.getpid()) + "\n")
    with (root / "watchers").open("a") as log: log.write(str(os.getpid()) + "\n")
    time.sleep(120); sys.exit(0)
if name == "wpa_cli" and "get_network" in sys.argv:
    print((root / "network-name").read_text().strip() if (root / "network-name").exists() else '"HomeNet"')
elif name == "wpa_cli":
    hook = root / "on-status"
    if hook.exists(): exec(hook.read_text())
    sys.stdout.write((root / "status").read_text() if (root / "status").exists() else "")
if name == "ip" and "show" in sys.argv and "-o" in sys.argv and (root / "has-address").exists():
    print("3: wlan0    inet 192.0.2.7/24 brd 192.0.2.255 scope global wlan0")
if name == "ip" and "flush" in sys.argv: (root / "has-address").unlink(missing_ok=True)
def renewers(iface):
    """The renewers of IFACE (a request names its interface last, as dhcpcd's control requests do)."""
    import subprocess
    found = []
    for pid in subprocess.run(["pgrep", "-x", "dhcpcd"], capture_output=True).stdout.split():
        try: args = Path(f"/proc/{int(pid)}/cmdline").read_bytes().split(b"\0")
        except OSError: continue
        if (int(pid) != os.getpid() and b"-w" in args and str(root / "bin/dhcpcd").encode() in args
                and iface.encode() in args): found.append(int(pid))
    return found
if name == "dhcpcd" and "-w" in sys.argv:
    # As dhcpcd -w does: the exchange first; once it has an address it forks to the background (own session) and
    # stays as the renewer, the command that was started exiting 0.
    if (root / "dhcp-hangs").exists(): time.sleep(30)
    if (root / "dhcp-slow").exists(): time.sleep(float((root / "dhcp-slow").read_text()))
    if (root / "rc-dhcpcd").exists(): sys.exit(int((root / "rc-dhcpcd").read_text()))
    (root / "has-address").touch()
    if os.fork():
        sys.exit(0)
    os.setsid()
    if (root / "client-ignores-term").exists(): signal.signal(signal.SIGTERM, signal.SIG_IGN)
    with (root / "clients").open("a") as log: log.write(str(os.getpid()) + "\n")
    for fd in (0, 1, 2): os.close(fd)
    time.sleep(120); sys.exit(0)
if name == "dhcpcd" and ("-k" in sys.argv or "-x" in sys.argv):   # through the renewer's control socket
    if "-k" in sys.argv and (root / "release-hangs").exists(): time.sleep(30)
    stuck = (root / "client-ignores-term").exists() or os.environ.get("FLIP_WIFI_TEST_FAULT") == "client-survives"
    if not stuck:                                                      # a stuck renewer answers neither
        for pid in renewers(sys.argv[-1]): os.kill(pid, signal.SIGTERM)
        if "-k" in sys.argv: (root / "has-address").unlink(missing_ok=True)
    sys.exit(0)
code = root / ("rc-" + name)
sys.exit(int(code.read_text()) if code.exists() else 0)
'''


class WifiBackend(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-wifi-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "bin").mkdir(); (self.root / "etc").mkdir()
        for name in ("wpa_supplicant", "wpa_cli", "dhcpcd", "pkill", "ip", "sleep", "busybox", "wpa_passphrase", "hwclock", "iw",
                     "getent", "flip-nitz"):
            stub = self.root / "bin" / name; stub.write_text(STUB); stub.chmod(0o755)
        self.store = self.root / "etc/wpa.conf"
        (self.root / "status").write_text("wpa_state=COMPLETED\nid=0\nssid=whatever\n")
        self.env = dict(PATH=f"{self.root}/bin:/usr/bin:/bin", WIFI_TEST_ROOT=str(self.root), FLIP_WIFI_NO_HW="1",
                        FLIP_WIFI_CONF=str(self.store), FLIP_WIFI_LOCK=str(self.root / "lock"),
                        FLIP_WIFI_CONFIG_TOOL=str(TOOL), FLIP_BUSYBOX=str(self.root / "bin/busybox"), FLIP_NITZ_TOOL=str(self.root / "bin/flip-nitz"),
                        FLIP_ETC=str(self.root / "flip"), FLIP_WIFI_ASSOC_WAIT="2", HOME=str(self.root),
                        FLIP_LOCK_DIR=str(self.root / "locks"), FLIP_WIFI_OP_WAIT="1",
                        FLIP_WIFI_EVENT_TOOL=str(ROOT / "tools/platform/wifi/flip-wifi-event"), FLIP_WIFI_RUN=str(self.root / "run"),
                        FLIP_WIFI_KMSG=str(self.root / "kmsg"), FLIP_WIFI_ACTION_WAIT="3", FLIP_WIFI_STATUS_WAIT="3",
                        FLIP_WIFI_CLIENT_SCOPE=str(self.root) + "/")
        self.addCleanup(self.stop_watchers); self.addCleanup(self.stop_clients)
        # First of all at the end: nothing of this test may still be running (and writing) when its directory goes.
        self.addCleanup(self.stop_everything)
        (self.root / "rc-pkill").write_text("1")                               # by default no supplicant is running

    def mine(self):
        """Every live process of this test: each one carries its WIFI_TEST_ROOT (the backend's own background
        subshells too, whose command line names the script in the repository, not this directory)."""
        mark = f"WIFI_TEST_ROOT={self.root}\0".encode()
        found = []
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit():
                try:
                    if mark in (entry / "environ").read_bytes():
                        found.append(int(entry.name))
                except OSError:
                    pass
        return found

    def stop_everything(self):
        """Until none is left, before the directory goes: a process missed here (a child forked meanwhile, a background
        subshell) wrote into the directory while it was removed ("Directory not empty", under a loaded suite)."""
        import time
        for _ in range(100):
            alive = self.mine()
            if not alive:
                return
            for pid in alive:
                try: os.kill(pid, 9)
                except OSError: pass
            time.sleep(0.05)
        self.fail("processes of the test still running after 5 s of SIGKILL")

    def watchers(self):
        """Background watcher processes started so far that are still alive."""
        path = self.root / "watchers"
        pids = [int(line) for line in path.read_text().split()] if path.exists() else []
        return [pid for pid in pids if Path(f"/proc/{pid}/comm").exists() and Path(f"/proc/{pid}/comm").read_text().strip() == "wpa_cli"]

    def clients(self):
        """Every stand-in lease client of this test that is alive: waiting parents, workers and renewers."""
        found = []
        for pid in subprocess.run(["pgrep", "-x", "dhcpcd"], capture_output=True).stdout.split():
            try: args = Path(f"/proc/{int(pid)}/cmdline").read_bytes().split(b"\0")
            except OSError: continue
            if f"{self.root}/bin/dhcpcd".encode() in args: found.append(int(pid))
        return found

    def stop_clients(self):
        for pid in self.clients():
            try: os.kill(pid, 9)
            except OSError: pass

    def stop_watchers(self):
        for pid in self.watchers():
            try: os.kill(pid, 9)
            except OSError: pass

    def settle(self):
        """Wait until no address action is running or about to (the look-once after a watcher start is in the background)."""
        import fcntl, time
        time.sleep(.4)
        lock = self.root / "run/event.lock"
        if lock.exists():
            with open(lock, "a") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
        time.sleep(.2)

    def run_wifi(self, *args, stdin=b""):
        return subprocess.run(["sh", str(SCRIPT), *args], input=stdin, env=self.env, capture_output=True, timeout=60)

    def connect(self, ssid, password=PASSWORD):
        return self.run_wifi("connect", ssid, "--stdin", stdin=password.encode() + b"\n")

    def calls(self, name=None):
        path = self.root / "calls"
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [r for r in rows if not name or r["name"] == name]

    def saved(self):
        out = self.run_wifi("saved").stdout.decode()
        return [tuple(line.split("\t")) for line in out.splitlines()]

    def legacy_store(self):
        self.store.write_text('ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev\nupdate_config=1\n'
                              'network={\n\tssid="Old Net"\n\tpsk=%s\n}\n' % OLD_KEY)
        self.store.chmod(0o600)

    def assert_secret_free(self, result, *secrets):
        """No child saw a secret in its arguments or environment; nothing printed it; nothing on disk holds it."""
        secrets = secrets or (PASSWORD,)
        everything = json.dumps(self.calls()) + result.stdout.decode(errors="replace") + result.stderr.decode(errors="replace")
        for path in self.root.rglob("*"):
            if path.is_file() and path.parent.name != "bin":
                everything += path.read_text(errors="replace")
        for secret in secrets:
            self.assertNotIn(secret, everything)

    def test_new_network_is_saved_beside_the_old_one_only_after_it_worked(self):
        self.legacy_store(); before = self.store.read_text()
        result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 0, result.stderr)
        started = self.calls("wpa_supplicant")
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["argv"], ["-B", "-i", "wlan0", "-D", "nl80211", "-c", str(self.store) + ".candidate"])
        self.assertEqual(started[0]["mode"], "0o600")
        self.assertEqual(started[0]["store_at_start"], before)                 # the saved list was not touched yet
        self.assertEqual(self.saved(), [("486f6d654e6574", "secured", "HomeNet"), ("4f6c64204e6574", "secured", "Old Net")])
        text = self.store.read_text()
        self.assertIn("psk=" + KEY, text); self.assertIn("psk=" + OLD_KEY, text)
        self.assertLess(text.index(KEY), text.index(OLD_KEY))                  # the one just entered is id 0, preferred
        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o600)
        # The running supplicant was started on the candidate path: after saving, that exact path is still
        # there, private, and is the saved file itself (it can re-read its configuration).
        running = Path(started[0]["argv"][-1])
        self.assertTrue(running.samefile(self.store)); self.assertEqual(stat.S_IMODE(running.stat().st_mode), 0o600)
        self.assertEqual(running.read_text(), self.store.read_text())
        self.assertTrue((self.root / "flip/autostart-wifi").exists())
        self.assertEqual([c["argv"] for c in self.calls("dhcpcd")], [REQUEST])
        self.assert_secret_free(result)

    def test_same_network_again_updates_it_and_nothing_else(self):
        self.legacy_store()
        self.assertEqual(self.connect("HomeNet").returncode, 0)
        self.assertEqual(self.connect("HomeNet", "another pass phrase").returncode, 0)
        self.assertEqual([row[2] for row in self.saved()], ["HomeNet", "Old Net"])
        text = self.store.read_text()
        self.assertNotIn(KEY, text); self.assertIn(OLD_KEY, text); self.assertEqual(text.count("network={"), 2)
        self.assertEqual(self.connect("Old Net", "third pass phrase").returncode, 0)   # an old one moves to the front
        self.assertEqual([row[2] for row in self.saved()], ["Old Net", "HomeNet"])
        self.assertNotIn(OLD_KEY, self.store.read_text())

    def test_names_that_would_break_a_config_file_or_a_shell_are_stored_exactly(self):
        names = ['Cafe "Free" WiFi', "net}\nnetwork={\n\tssid=evil", "$(touch pwned)`id`;reboot", "  spaces  ", "קפה נטו", "a" * 32, "-c", "#x"]
        for name in names:
            result = self.connect(name)
            self.assertEqual(result.returncode, 0, (name, result.stderr))
        self.assertEqual(sorted(bytes.fromhex(row[0]).decode() for row in self.saved()), sorted(names))
        self.assertEqual(self.store.read_text().count("network={"), len(names))
        self.assertFalse((Path.cwd() / "pwned").exists()); self.assertFalse((self.root / "pwned").exists())
        for line in self.store.read_text().splitlines():                       # nothing free-form reaches the file
            self.assertRegex(line, r"^(ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev|update_config=0|network=\{|\}|\tssid=[0-9a-f]+|\tpsk=[0-9a-f]{64}|\tkey_mgmt=NONE|\tpriority=\d+)$")

    def test_bad_input_is_refused_before_anything_is_started_or_changed(self):
        self.legacy_store(); before = self.store.read_bytes()
        cases = [("HomeNet", b"short7!\n"), ("HomeNet", b"x" * 64 + b"\n"), ("HomeNet", b"x" * 65 + b"\n"),
                 ("HomeNet", b"two\nlines here\n"), ("HomeNet", b"nul\0inside pass\n"), ("HomeNet", "pässwörd lang".encode() + b"\n"),
                 ("", PASSWORD.encode() + b"\n"), ("b" * 33, PASSWORD.encode() + b"\n")]
        for ssid, data in cases:
            result = self.run_wifi("connect", ssid, "--stdin", stdin=data)
            self.assertNotEqual(result.returncode, 0, (ssid, data))
            self.assertNotIn(data.strip().decode(errors="replace")[:6], (result.stdout + result.stderr).decode(errors="replace"))
        self.assertEqual(self.run_wifi("connect", "HomeNet").returncode, 1)                       # no password source
        self.assertEqual(self.run_wifi("connect", "HomeNet", "--stdin", "extra").returncode, 1)
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(self.calls("wpa_supplicant"), [])
        self.assertFalse(Path(str(self.store) + ".candidate").exists())

    def test_failed_association_keeps_the_saved_list_and_goes_back_to_it(self):
        self.legacy_store(); before = self.store.read_bytes()
        for status in ("wpa_state=SCANNING\n", "wpa_state=COMPLETED\nid=1\n"):                     # never; or joined the OLD network
            (self.root / "calls").unlink(missing_ok=True)
            (self.root / "status").write_text(status)
            result = self.connect("HomeNet")
            self.assertEqual(result.returncode, 1)
            self.assertIn("association failed", result.stdout.decode())
            self.assertEqual(self.store.read_bytes(), before)
            self.assertFalse(Path(str(self.store) + ".candidate").exists())
            confs = [c["argv"][-1] for c in self.calls("wpa_supplicant")]
            self.assertEqual(confs, [str(self.store) + ".candidate", str(self.store)])            # tried, then restored
            # no address asked for (-w); an orderly exit (-x) of a client from the step before may land late, under load
            self.assertEqual([c for c in self.calls("dhcpcd") if "-w" in c["argv"]], [])
            self.assertFalse((self.root / "flip/autostart-wifi").exists())
            self.assert_secret_free(result)

    def test_supplicant_that_will_not_start_changes_nothing(self):
        self.legacy_store(); before = self.store.read_bytes()
        (self.root / "rc-wpa_supplicant").write_text("1")
        self.assertEqual(self.connect("HomeNet").returncode, 1)
        self.assertEqual(self.store.read_bytes(), before)
        self.assertFalse(Path(str(self.store) + ".candidate").exists())

    def test_a_network_that_cannot_be_saved_is_reported_and_the_old_list_survives(self):
        self.legacy_store(); before = self.store.read_bytes()
        # Storage fails exactly at the moment of saving: the directory becomes read-only once the link is up.
        (self.root / "on-status").write_text("import os; os.chmod(root / 'etc', 0o500)")
        result = self.connect("HomeNet")
        os.chmod(self.root / "etc", 0o700)
        self.assertEqual(result.returncode, 1)
        self.assertIn("could not be saved", result.stdout.decode())
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual([c['argv'] for c in self.calls('dhcpcd')],[REQUEST, RELEASE])  # lease precedes publish; given up when saving failed
        self.assert_secret_free(result)

    def test_open_network_and_first_network_on_an_empty_phone(self):
        result = self.run_wifi("connect", "Airport Free", "--stdin", stdin=b"\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), [("416972706f72742046726565", "open", "Airport Free")])
        self.assertIn("key_mgmt=NONE", self.store.read_text())
        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o600)

    def test_raw_key_and_older_two_argument_form(self):
        raw = "0123456789abcdef" * 4
        self.assertEqual(self.connect("RawKey", raw.upper()).returncode, 0)
        self.assertIn("psk=" + raw, self.store.read_text())
        result = self.run_wifi("connect", "HomeNet", PASSWORD)                 # scripts may still call it this way
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("psk=" + KEY, self.store.read_text())
        for call in self.calls():                                              # ...but no child is handed the password
            self.assertNotIn(PASSWORD, json.dumps(call["argv"])); self.assertNotIn(PASSWORD, json.dumps(call["env"]))
        self.assertEqual(self.calls("wpa_passphrase"), [])

    def test_forget_removes_one_network_durably_and_reports_unknown_names(self):
        self.legacy_store(); self.connect("HomeNet")
        self.assertEqual(self.run_wifi("forget", "HomeNet").returncode, 0)
        self.assertEqual([row[2] for row in self.saved()], ["Old Net"])
        self.assertNotIn(KEY, self.store.read_text())
        for path in (self.root / "etc").iterdir():                             # forgotten means its key is off the disk:
            self.assertNotIn(KEY, path.read_text(), path.name)                 # no earlier copy, no supplicant path
        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o600)
        self.assertEqual(self.run_wifi("forget", "HomeNet").returncode, 1)
        self.assertEqual(self.run_wifi("forget").returncode, 1)
        self.assertEqual([row[2] for row in self.saved()], ["Old Net"])

    def test_forgetting_the_network_in_use_also_leaves_it(self):
        self.legacy_store(); self.assertEqual(self.connect("HomeNet").returncode, 0)
        (self.root / "rc-pkill").write_text("0")                               # a supplicant is running now
        (self.root / "calls").unlink()
        self.assertEqual(self.run_wifi("forget", "HomeNet").returncode, 0)
        self.assertEqual([c["argv"][-1] for c in self.calls("wpa_supplicant")], [str(self.store)])   # restarted on the new list
        self.assertNotIn(KEY, self.calls("wpa_supplicant")[0]["conf"])
        self.settle(); self.assertEqual(len(self.clients()), 1)                # the remaining network has its lease client
        (self.root / "calls").unlink()
        self.assertEqual(self.run_wifi("forget", "Old Net").returncode, 0)     # the last one
        self.assertEqual(self.calls("wpa_supplicant"), [])                     # nothing to join: stopped, address released
        self.assertEqual([c["argv"] for c in self.calls("dhcpcd")], [RELEASE]); self.assertEqual(self.clients(), [])
        self.assertFalse((self.root / "flip/autostart-wifi").exists())
        self.assertEqual(self.saved(), [])

    def test_every_state_changing_operation_waits_its_turn_and_gives_up_after_a_bound(self):
        import fcntl, time
        self.legacy_store(); before = self.store.read_bytes()
        (self.root / "locks").mkdir()
        with open(self.root / "locks/flip-wifi-operation.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)                                   # another operation is in progress
            for args, data in ((("connect", "HomeNet", "--stdin"), PASSWORD.encode() + b"\n"), (("forget", "Old Net"), b""),
                               (("join", "Old Net"), b""), (("reconnect",), b""), (("down",), b"")):
                started = time.monotonic(); result = self.run_wifi(*args, stdin=data)
                self.assertEqual(result.returncode, 1, args)
                self.assertIn("Wi-Fi is busy with another operation", result.stdout.decode())
                self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.calls(), [])                                     # none of them touched anything
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(self.connect("HomeNet").returncode, 0)                # the lock is not left held by a finished one
        self.assertEqual(self.run_wifi("forget", "HomeNet").returncode, 0)
        for call in self.calls():
            self.assertNotIn(PASSWORD, json.dumps(call["argv"]))               # the re-executed command carries no password
        for call in self.calls("wpa_supplicant"):                              # and the long-lived daemon does not hold the lock
            self.assertFalse([f for f in call["open_files"] if "flip-wifi-operation.lock" in f], call["open_files"])

    FOREIGN = ('ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev\nupdate_config=1\ncountry=US\n\n'
               '# office\nnetwork={\n\tssid="Corp"\n\tkey_mgmt=WPA-EAP\n\teap=PEAP\n\tidentity="user"\n\tpassword="x y"\n\tphase2="auth=MSCHAPV2"\n}\n'
               '\n# home, hidden\nnetwork={\n\tssid="Hidden Home"\n\tscan_ssid=1\n\tbssid=02:00:00:00:00:01\n\tpsk=%s\n\tpriority=7\n}\n'
               'network={\n\tssid=4f70656e\n\tkey_mgmt=NONE\n}\n# end\n' % OLD_KEY)

    def test_everything_already_saved_is_kept_byte_for_byte_when_a_network_is_added(self):
        self.store.write_text(self.FOREIGN); self.store.chmod(0o600)
        self.assertEqual(self.connect("HomeNet").returncode, 0)
        text = self.store.read_text()
        head, first, rest = text.partition("network={\n\tssid=486f6d654e6574\n\tpsk=%s\n\tpriority=8\n}\n" % KEY)
        self.assertTrue(first)
        self.assertEqual(head, self.FOREIGN[:self.FOREIGN.index("network={")])  # global lines as they were; new block is id 0
        self.assertEqual(head + rest, self.FOREIGN)                            # the old file, untouched, around one new block
        self.assertEqual([row[2] for row in self.saved()], ["HomeNet", "Hidden Home", "Corp", "Open"])
        self.assertEqual(self.run_wifi("forget", "Open").returncode, 0)        # removing one leaves the rest verbatim
        self.assertEqual(self.store.read_text(), text.replace('network={\n\tssid=4f70656e\n\tkey_mgmt=NONE\n}\n# end\n', ""))

    def test_updating_a_network_keeps_its_other_settings(self):
        self.store.write_text(self.FOREIGN)
        self.assertEqual(self.connect("Hidden Home", "a new pass phrase").returncode, 0)
        text = self.store.read_text()
        block = text[text.index('network={\n\tssid="Hidden Home"'):].split("}\n")[0]
        self.assertIn("\tscan_ssid=1\n\tbssid=02:00:00:00:00:01\n", block)
        self.assertNotIn(OLD_KEY, text); self.assertIn("\tpriority=8\n", block)
        self.assertEqual(text.count("Hidden Home"), 1)
        self.assertIn('eap=PEAP\n\tidentity="user"\n\tpassword="x y"', text)    # the enterprise network is intact
        self.assertEqual(self.connect("Open", "now with a pass phrase").returncode, 0)     # an open one gains a key
        self.assertNotIn("key_mgmt=NONE", self.store.read_text())

    def test_a_change_that_would_damage_something_saved_is_refused_and_touches_nothing(self):
        many = lambda count: "".join('network={\n\tssid="n%02d"\n\tkey_mgmt=NONE\n}\n' % i for i in range(count))
        unreadable = {
            "text between networks": self.FOREIGN.replace("# end\n", "stray text\n"),
            "unclosed network": self.FOREIGN + 'network={\n\tssid="cut off"\n',
            "file cut mid-line": self.FOREIGN + 'network={\n\tssid="cut',
            "name in a form not decoded": self.FOREIGN + 'network={\n\tssid=P"caf\\xc3\\xa9"\n\tkey_mgmt=NONE\n}\n',
            "network without a name": self.FOREIGN + 'network={\n\tkey_mgmt=NONE\n}\n',
            "line that is not a setting": self.FOREIGN.replace("\tscan_ssid=1\n", "\tscan_ssid 1\n"),
            "other kind of block": self.FOREIGN + 'cred={\n\trealm="example.com"\n}\n',
            "too many networks": many(65),
            "oversized file": "#" * (256 * 1024) + "\n",
        }
        for why, content in unreadable.items():                                # neither adding nor forgetting may rewrite it
            for command in (lambda: self.connect("HomeNet"), lambda: self.run_wifi("forget", "Hidden Home"), lambda: self.run_wifi("forget", "n00")):
                (self.root / "calls").unlink(missing_ok=True)
                self.store.write_text(content); before = self.store.read_bytes()
                self.assertEqual(command().returncode, 1, why)
                self.assertEqual(self.store.read_bytes(), before, why)
                self.assertEqual(self.calls("wpa_supplicant"), [], why)
                self.assertFalse(Path(str(self.store) + ".candidate").exists(), why)
        self.store.write_text(self.FOREIGN); before = self.store.read_bytes()   # readable, but this block is not ours to edit
        self.assertEqual(self.connect("Corp").returncode, 1)
        self.assertEqual(self.store.read_bytes(), before); self.assertEqual(self.calls("wpa_supplicant"), [])
        self.store.write_text(many(64)); before = self.store.read_bytes()       # a full list: nothing is dropped to make room
        self.assertEqual(self.connect("HomeNet").returncode, 1)
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(self.connect("n07", "re-keying an existing one").returncode, 0)   # but an existing one can be updated
        self.assertEqual(self.run_wifi("forget", "n08").returncode, 0)                     # and one can be forgotten
        self.assertEqual(self.connect("HomeNet").returncode, 0)

    def test_a_store_that_cannot_be_read_is_an_error_never_an_empty_list(self):
        self.legacy_store(); before = self.store.read_bytes()
        self.store.chmod(0)
        try:
            result = self.connect("HomeNet")
            listed = self.run_wifi("saved")
        finally:
            self.store.chmod(0o600)
        self.assertEqual(result.returncode, 1)
        self.assertNotEqual(listed.returncode, 0)
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual(self.calls("wpa_supplicant"), [])
        self.store.unlink(); self.store.mkdir()                                # not a file at all
        self.assertEqual(self.connect("HomeNet").returncode, 1)
        self.assertTrue(self.store.is_dir()); self.store.rmdir()
        self.store.write_text("\n")                                            # an empty file is an empty list
        self.assertEqual(self.connect("HomeNet").returncode, 0)
        self.assertIn("ctrl_interface=", self.store.read_text())

    def test_failure_before_the_store_is_replaced_changes_nothing(self):
        self.legacy_store(); before = self.store.read_bytes()
        self.env["FLIP_WIFI_TEST_FAULT"] = "before-rename"
        result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 1)
        self.assertIn("could not be saved", result.stdout.decode())
        self.assertEqual(self.store.read_bytes(), before)
        self.assertFalse(Path(str(self.store) + ".candidate").exists())
        self.assertEqual([c["argv"][-1] for c in self.calls("wpa_supplicant")][-1], str(self.store))   # back on the old list
        self.assertEqual(self.run_wifi("forget", "Old Net").returncode, 1)
        self.assertEqual(self.store.read_bytes(), before)
        self.assert_secret_free(result)

    def test_failure_after_the_store_is_replaced_is_reported_as_what_it_is(self):
        self.legacy_store(); before = self.store.read_bytes()
        self.env["FLIP_WIFI_TEST_FAULT"] = "after-rename"
        result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 3)                                 # connected; storage not confirmed: its own code
        self.assertEqual([c["argv"] for c in self.calls("dhcpcd")], [REQUEST])   # the connection was completed
        self.assertTrue((self.root / "flip/autostart-wifi").exists())
        self.assertIn("saved, but not confirmed on disk", result.stdout.decode())
        self.assertNotIn("could not be saved", result.stdout.decode())
        self.assertIn("psk=" + KEY, self.store.read_text())                    # no pretence of "unchanged"
        previous = Path(str(self.store) + ".previous")
        self.assertEqual(previous.read_bytes(), before)                        # what it was is still recoverable
        self.assertEqual(stat.S_IMODE(previous.stat().st_mode), 0o600)
        self.assertEqual(len(self.calls("wpa_supplicant")), 1)                 # not torn down, not "restored"
        result = self.run_wifi("forget", "Old Net")
        self.assertEqual(result.returncode, 3)
        self.assertIn("forgotten, but not confirmed on disk", result.stdout.decode())
        self.assertNotIn(OLD_KEY, self.store.read_text())

    def test_failed_dhcp_keeps_the_saved_list_and_discards_the_candidate(self):
        self.legacy_store();before=self.store.read_bytes()
        (self.root/'rc-dhcpcd').write_text('2')
        result=self.connect('HomeNet')
        self.assertEqual(result.returncode,1)
        self.assertIn('dhcp failed',result.stdout.decode())
        self.assertEqual(self.store.read_bytes(),before)
        self.assertFalse(Path(str(self.store)+'.candidate').exists())
        self.assertFalse((self.root/'flip/autostart-wifi').exists())
        self.assertEqual(self.calls('wpa_supplicant')[-1]['argv'][-1],str(self.store))
        self.assert_secret_free(result)

    def test_dhcp_timeout_is_bounded_and_does_not_publish_the_candidate(self):
        import time
        self.legacy_store();before=self.store.read_bytes()
        self.env['FLIP_WIFI_DHCP_WAIT']='1';(self.root/'dhcp-hangs').touch()
        started=time.monotonic();result=self.connect('HomeNet')
        self.assertLess(time.monotonic()-started,5)
        self.assertEqual(result.returncode,1)
        self.assertEqual(self.store.read_bytes(),before)
        self.assertFalse(Path(str(self.store)+'.candidate').exists())

    def test_forget_sync_uncertainty_survives_restarting_the_live_supplicant(self):
        self.legacy_store();self.assertEqual(self.connect('HomeNet').returncode,0)
        (self.root/'rc-pkill').write_text('0')
        self.env['FLIP_WIFI_TEST_FAULT']='after-rename'
        result=self.run_wifi('forget','Old Net')
        self.assertEqual(result.returncode,3)
        self.assertIn('forgotten, but not confirmed on disk',result.stdout.decode())
        self.assertNotIn(OLD_KEY,self.store.read_text())
        self.assertEqual(self.calls('wpa_supplicant')[-1]['argv'][-1],str(self.store))

    def tool(self, *args, stdin=b""):
        return subprocess.run([str(TOOL), *args], input=stdin, env=self.env, capture_output=True, timeout=30)

    def test_selecting_a_saved_network_moves_it_first_without_touching_its_key_or_reading_a_password(self):
        self.store.write_text(self.FOREIGN); self.store.chmod(0o600); before = self.store.read_bytes()
        result = self.tool("select", "Corp", stdin=b"this must not be read or needed\n")      # works for enterprise too
        self.assertEqual(result.returncode, 0, result.stderr)
        candidate = Path(result.stdout.decode().strip())
        text = candidate.read_text()
        self.assertEqual(stat.S_IMODE(candidate.stat().st_mode), 0o600)
        self.assertEqual(self.store.read_bytes(), before)                      # only a candidate so far
        first = text[text.index("network={"):].split("}\n")[0]
        self.assertIn('ssid="Corp"', first)
        self.assertIn('\tkey_mgmt=WPA-EAP\n\teap=PEAP\n\tidentity="user"\n\tpassword="x y"\n\tphase2="auth=MSCHAPV2"\n\tpriority=8\n', first)
        self.assertEqual(text.count('ssid="Corp"'), 1)
        for kept in ('ssid="Hidden Home"\n\tscan_ssid=1\n\tbssid=02:00:00:00:00:01\n\tpsk=%s\n\tpriority=7' % OLD_KEY,
                     "ssid=4f70656e\n\tkey_mgmt=NONE", "country=US", "# home, hidden", "# office", "# end"):
            self.assertIn(kept, text)
        self.assertEqual(self.tool("publish").returncode, 0)
        self.assertEqual([row[2] for row in self.saved()], ["Corp", "Hidden Home", "Open"])
        self.assertEqual(self.tool("select", "Not Saved").returncode, 2)
        self.assertEqual(self.tool("select").returncode, 2)
        self.store.write_text(self.FOREIGN + "stray\n"); before = self.store.read_bytes()
        self.assertEqual(self.tool("select", "Corp").returncode, 2)            # same refusal rules as every rewrite
        self.assertEqual(self.store.read_bytes(), before)

    IW = ("BSS 02:00:00:00:00:01(on wlan0) -- associated\n\tTSF: 1 usec\n\tsignal: -48.00 dBm\n\tSSID: HomeNet\n"
          "\tcapability: ESS Privacy ShortSlotTime (0x0411)\n\tRSN:\t * Version: 1\n\tBSS Load:\n\t\t * station count: 2\n"
          "BSS 02:00:00:00:00:02(on wlan0)\n\tsignal: -71.00 dBm\n\tSSID: HomeNet\n\tcapability: ESS Privacy (0x0011)\n"
          "BSS 02:00:00:00:00:03(on wlan0)\n\tsignal: -60.00 dBm\n\tSSID: \\xd7\\xa7\\xd7\\xa4\\xd7\\x94 \\xd7\\xa0\\xd7\\x98\\xd7\\x95\n\tcapability: ESS (0x0001)\n"
          "BSS 02:00:00:00:00:04(on wlan0)\n\tsignal: -80.00 dBm\n\tSSID: \\x20edge spaces\\x20\n\tWPA:\t * Version: 1\n"
          "BSS 02:00:00:00:00:05(on wlan0)\n\tsignal: -55.00 dBm\n\tSSID: back\\x5cslash \\x5cx41\n\tcapability: ESS (0x0001)\n"
          "BSS 02:00:00:00:00:06(on wlan0)\n\tsignal: -30.00 dBm\n\tSSID: \n\tcapability: ESS Privacy (0x0011)\n"
          "BSS 02:00:00:00:00:07(on wlan0)\n\tsignal: -90.00 dBm\n\tSSID: tab\\x09and\\x0anewline\n\tcapability: ESS (0x0001)\n"
          "BSS 02:00:00:00:00:08(on wlan0)\n\tsignal: garbage\n\tSSID: " + "L" * 33 + "\n")

    def test_scan_gives_real_names_for_what_the_scanner_prints_escaped(self):
        self.assertEqual(self.connect("HomeNet").returncode, 0)                # so one of them is saved
        result = self.tool("scan", stdin=self.IW.encode())
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [line.split("\t") for line in result.stdout.decode().splitlines()]
        names = {bytes.fromhex(r[1]): r for r in rows}
        self.assertEqual([bytes.fromhex(r[1]) for r in rows],                  # strongest first, one row per name
                         [b"HomeNet", "back\\slash \\x41".encode(), "קפה נטו".encode(), b" edge spaces ", b"tab\tand\nnewline"])
        self.assertEqual(names[b"HomeNet"][:5], ["-48", b"HomeNet".hex(), "secured", "saved", "connected"])
        self.assertEqual(names["קפה נטו".encode()][2:], ["open", "new", "-", "קפה נטו"])       # Hebrew name, real bytes
        self.assertEqual(names[b" edge spaces "][2], "secured")                 # WPA block without the capability line
        self.assertEqual(names["back\\slash \\x41".encode()][5], "back\\slash \\x41")       # an escaped backslash stays text
        self.assertNotIn("\n", names[b"tab\tand\nnewline"][5]); self.assertEqual(len(rows[4]), 6)   # control bytes never break a row
        # hidden (empty) and over-long names are not offered
        self.assertNotIn(b"", names); self.assertFalse([n for n in names if len(n) > 32])
        # ...and the names can be used exactly, whatever they contain
        self.assertEqual(self.run_wifi("connect", "קפה נטו", "--stdin", stdin=b"\n").returncode, 0)
        result = self.tool("candidate", "--hex", b" edge spaces ".hex(), stdin=PASSWORD.encode() + b"\n")
        self.assertEqual(result.returncode, 0, result.stderr); self.assertEqual(self.tool("publish").returncode, 0)
        self.assertEqual(self.tool("select", "--hex", "קפה נטו".encode().hex()).returncode, 0); self.assertEqual(self.tool("discard").returncode, 0)
        self.assertEqual(self.tool("forget", "--hex", b" edge spaces ".hex()).returncode, 0)
        self.assertEqual([bytes.fromhex(r[0]) for r in self.saved()], ["קפה נטו".encode(), b"HomeNet"])
        for bad in (["candidate", "--hex", "zz"], ["candidate", "--hex", ""], ["forget", "--hex", "00" * 33], ["select", "--hex"]):
            self.assertEqual(self.tool(*bad, stdin=b"\n").returncode, 2, bad)
        self.assertEqual(self.tool("scan", stdin=b"").stdout, b"")             # nothing in range
        self.store.write_text("not a store this tool will rewrite\n")          # the scan still works; nothing shows as saved
        rows = self.tool("scan", stdin=self.IW.encode()).stdout.decode().splitlines()
        self.assertEqual(len(rows), 5); self.assertFalse([r for r in rows if "\tsaved\t" in r])

    @staticmethod
    def bss(name, signal, *lines):
        head = "BSS 02:00:00:00:01:%02x(on wlan0)\n\tsignal: %d.00 dBm\n\tSSID: %s\n" % (abs(signal), signal, name)
        return head + "".join(line + "\n" for line in lines)

    def test_scan_names_the_kind_of_security(self):
        """As iw prints the elements: the kind is read from the authentication suites of RSN and WPA only."""
        rsn = lambda suites: ["\tRSN:\t * Version: 1", "\t\t * Group cipher: CCMP", "\t\t * Pairwise ciphers: CCMP",
                              "\t\t * Authentication suites: " + suites, "\t\t * Capabilities: 16-PTKSA-RC (0x000c)"]
        wpa = ["\tWPA:\t * Version: 1", "\t\t * Group cipher: TKIP", "\t\t * Pairwise ciphers: TKIP", "\t\t * Authentication suites: PSK"]
        privacy, plain = "\tcapability: ESS Privacy ShortSlotTime (0x0411)", "\tcapability: ESS ShortSlotTime (0x0401)"
        cases = (("wpa2", "psk", [privacy] + rsn("PSK")), ("mixed", "psk", [privacy] + rsn("PSK") + wpa), ("wpa1", "psk", [privacy] + wpa),
                 ("fast", "psk", [privacy] + rsn("FT/PSK PSK")), ("sha256", "psk", [privacy] + rsn("PSK/SHA-256")),
                 ("both", "psk-sae", [privacy] + rsn("PSK SAE")), ("wpa3", "sae", [privacy] + rsn("SAE")),
                 ("wpa3ft", "sae", [privacy] + rsn("FT/SAE SAE")), ("work", "eap", [privacy] + rsn("IEEE 802.1X")),
                 ("work2", "eap", [privacy] + rsn("IEEE 802.1X/SHA-256 FT/IEEE 802.1X")),
                 ("old", "wep", [privacy]), ("cafe", "open", [plain]), ("owe", "owe", [privacy] + rsn("OWE")),
                 ("odd", "secured", [privacy] + rsn("00-0f-ac:99")), ("bare", "secured", [privacy, "\tRSN:\t * Version: 1"]),
                 # the words inside another element are not this network's suites
                 ("trap", "open", [plain, "\tWPS:\t * Version: 1.0", "\t\t * Authentication suites: SAE"]),
                 ("after", "psk", [privacy] + rsn("PSK") + ["\tHT capabilities:", "\t\t * Authentication suites: SAE"]))
        text = "".join(self.bss(name, -30 - n, *lines) for n, (name, _, lines) in enumerate(cases))
        text += self.bss("twice", -20, privacy, *rsn("SAE")) + self.bss("twice", -70, privacy, *rsn("PSK"))   # the strongest is the row
        result = self.tool("scan", stdin=text.encode())
        self.assertEqual(result.returncode, 0, result.stderr)
        kinds = {bytes.fromhex(r[1]).decode(): r[2] for r in (line.split("\t") for line in result.stdout.decode().splitlines())}
        self.assertEqual(kinds, dict([(name, kind) for name, kind, _ in cases] + [("twice", "sae")]))

    def test_scan_command_lists_networks_without_a_lock_and_without_touching_the_supplicant(self):
        import fcntl
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle(); (self.root / "calls").unlink()
        (self.root / "iw-out").write_text(self.IW); (self.root / "locks").mkdir(exist_ok=True)
        with open(self.root / "locks/flip-wifi-operation.lock", "a") as lock:  # even while a connection attempt runs
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.run_wifi("scan")
        self.assertEqual(result.returncode, 0, result.stdout)
        rows = [line.split("\t") for line in result.stdout.decode().splitlines()]
        self.assertEqual([len(r) for r in rows], [6] * 5)
        self.assertEqual(rows[0][:5], ["-48", b"HomeNet".hex(), "secured", "saved", "connected"])
        self.assertEqual([c["name"] for c in self.calls() if c["name"] != "busybox"], ["iw"])   # no pkill, supplicant or dhcpcd
        # (busybox: the earlier connection's background clock job may still be finishing)
        self.assertEqual(self.calls("iw")[0]["argv"], ["dev", "wlan0", "scan"])
        (self.root / "iw-busy").touch(); (self.root / "calls").unlink()        # driver busy associating: last results
        result = self.run_wifi("scan")
        self.assertEqual(len(result.stdout.decode().splitlines()), 5)
        self.assertEqual([c["argv"] for c in self.calls("iw")], [["dev", "wlan0", "scan"], ["dev", "wlan0", "scan", "dump"]])
        (self.root / "rc-iw").write_text("1")                                  # no scan at all: said, not an empty list
        result = self.run_wifi("scan")
        self.assertEqual(result.returncode, 1); self.assertIn("scan unavailable", result.stdout.decode())

    def test_scan_is_read_only_without_the_hardware_bypass(self):
        # Previous scan tests set NO_HW=1, accidentally hiding an unconditional up().
        # Refuse flock rather than ever reaching real module/calibration commands.
        stub=self.root/'bin/flock';stub.write_text(STUB);stub.chmod(0o755)
        (self.root/'rc-flock').write_text('73')
        self.env['FLIP_WIFI_NO_HW']=''
        (self.root/'iw-out').write_text(self.IW)
        result=self.run_wifi('scan')
        self.assertEqual(result.returncode,0,result.stdout.decode()+result.stderr.decode())
        self.assertTrue(result.stdout)
        self.assertEqual([c['name'] for c in self.calls()],['iw'])

    def test_join_connects_a_saved_network_through_the_same_steps_without_a_password(self):
        self.store.write_text(self.FOREIGN); self.store.chmod(0o600); before = self.store.read_text()
        result = self.run_wifi("join", "--hex", b"Hidden Home".hex(), stdin=b"must not be needed\n")
        self.assertEqual(result.returncode, 0, result.stdout)
        started = self.calls("wpa_supplicant")
        self.assertEqual(len(started), 1); self.assertEqual(started[0]["store_at_start"], before)   # verified before saving
        first = started[0]["conf"][started[0]["conf"].index("network={"):].split("}\n")[0]
        self.assertIn('ssid="Hidden Home"\n\tscan_ssid=1\n\tbssid=02:00:00:00:00:01\n\tpsk=%s\n\tpriority=8' % OLD_KEY, first)
        self.assertEqual([row[2] for row in self.saved()], ["Hidden Home", "Corp", "Open"])       # only the order changed
        self.assertEqual(self.store.read_text().count(OLD_KEY), 1); self.assertIn('eap=PEAP', self.store.read_text())
        self.assertEqual([c["argv"] for c in self.calls("dhcpcd")], [REQUEST])
        self.assertTrue(Path(started[0]["argv"][-1]).samefile(self.store))
        self.assertEqual(self.run_wifi("join", "Corp").returncode, 0)                              # by name, enterprise too
        self.assertEqual(self.saved()[0][2], "Corp")
        before = self.store.read_bytes(); (self.root / "calls").unlink()
        result = self.run_wifi("join", "Not Saved")                                                # nothing to join
        self.assertEqual(result.returncode, 1); self.assertIn("network is not saved", result.stdout.decode())
        self.assertEqual(self.calls("wpa_supplicant"), []); self.assertEqual(self.store.read_bytes(), before)
        (self.root / "status").write_text("wpa_state=COMPLETED\nid=1\n")                         # landed on another network
        self.assertEqual(self.run_wifi("join", "--hex", b"Open".hex()).returncode, 1)
        self.assertEqual(self.store.read_bytes(), before)
        (self.root / "status").write_text("wpa_state=COMPLETED\nid=0\n")
        self.env["FLIP_WIFI_TEST_FAULT"] = "after-rename"                                          # same partial-success code
        self.assertEqual(self.run_wifi("join", "--hex", b"Open".hex()).returncode, 3)
        del self.env["FLIP_WIFI_TEST_FAULT"]
        for bad in (["join"], ["join", "--hex"], ["join", "a", "b"], ["join", "--hex", "zz"]):
            self.assertNotEqual(self.run_wifi(*bad).returncode, 0, bad)

    def test_exact_names_work_for_connect_and_forget_and_the_old_forms_still_do(self):
        name = "קפה נטו".encode()
        result = self.run_wifi("connect", "--hex", name.hex(), "--stdin", stdin=PASSWORD.encode() + b"\n")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.connect(" edge ").returncode, 0)                 # raw name with edge spaces
        self.assertEqual(self.run_wifi("connect", "Legacy", PASSWORD).returncode, 0)             # two-argument form
        self.assertEqual([bytes.fromhex(r[0]) for r in self.saved()], [b"Legacy", b" edge ", name])
        self.assertEqual(self.run_wifi("forget", "--hex", name.hex()).returncode, 0)
        self.assertEqual(self.run_wifi("forget", " edge ").returncode, 0)
        self.assertEqual([bytes.fromhex(r[0]) for r in self.saved()], [b"Legacy"])
        for bad in (["connect", "--hex", name.hex()], ["connect", "--hex", name.hex(), PASSWORD], ["connect", "--hex", "zz", "--stdin"],
                    ["forget", "--hex"], ["forget", "a", "b"], ["connect", "--hex", name.hex(), "--stdin", "x"]):
            self.assertNotEqual(self.run_wifi(*bad, stdin=PASSWORD.encode() + b"\n").returncode, 0, bad)
        self.assert_secret_free(result)
        for call in self.calls():
            self.assertNotIn(PASSWORD, json.dumps(call["argv"])); self.assertNotIn(PASSWORD, json.dumps(call["env"]))

    def test_network_time_is_asked_through_the_time_tool_with_resolved_addresses(self):
        import time
        self.assertEqual(self.connect("HomeNet").returncode, 0)
        deadline = time.monotonic() + 5
        while not self.calls("flip-nitz") and time.monotonic() < deadline: time.sleep(.05)
        self.assertEqual([c["argv"] for c in self.calls("getent")], [["ahosts", "pool.ntp.org"]])
        self.assertEqual([c["argv"] for c in self.calls("flip-nitz")],      # each address once, in the resolver's order
                         [["--apply", "--sntp", "192.0.2.123", "--sntp", "192.0.2.124", "--sntp", "2001:db8::7b"]])
        for call in self.calls("flip-nitz") + self.calls("getent")[:0]:        # the background job holds none of the caller's
            self.assertEqual(call["std"], ["/dev/null"] * 3, call["std"])      # pipes and can never read the password input
        self.assertEqual(self.calls("hwclock"), [])                            # the clocks are the time tool's alone
        self.assertEqual([c for c in self.calls("busybox") if c["argv"][:1] == ["ntpd"]], [])   # an applet the phone does not have

    def test_network_time_without_a_resolved_name_asks_nothing(self):
        import time
        (self.root / "no-dns").write_text("")
        self.assertEqual(self.connect("HomeNet").returncode, 0)
        deadline = time.monotonic() + 3
        while not self.calls("getent") and time.monotonic() < deadline: time.sleep(.05)
        time.sleep(.3)
        self.assertEqual(len(self.calls("getent")), 1); self.assertEqual(self.calls("flip-nitz"), [])

    def test_busy_store_is_a_bounded_failure(self):
        import fcntl
        self.env["FLIP_WIFI_LOCK_WAIT"] = "0.3"
        with open(self.root / "lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.store.exists())
        self.assertEqual(self.calls("wpa_supplicant"), [])


if __name__ == "__main__":
    unittest.main()
