"""flip-modem stock-RIL-first start: call order and failure handling with
stand-in commands.  python3 -I tools/telephony/boot-order/patches/test_ril_first.py"""
import os
import re
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(os.environ.get("FLIP_TEST_ROOT") or Path(__file__).resolve().parents[4])
SCRIPT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-modem"
OVERLAY_LIB = ROOT / "build/rootfs-overlay/usr/local/lib/flip"


def setUpModule():
    if "ril_first()" not in SCRIPT.read_text():
        raise unittest.SkipTest("patch 0001-flip-modem-ril-first is not applied to this tree")


def function(text, name):
    start = text.index(f"\n{name}() {{")
    return text[start:text.index("\n}\n", start) + 3]


class RilFirst(unittest.TestCase):
    def run_case(self, **fail):
        text = SCRIPT.read_text()
        with tempfile.TemporaryDirectory(prefix="flip-ril-first-") as directory:
            root = Path(directory); log = root / "calls"
            if fail.get("planted"):                          # another user's link where the record goes
                (root / "elsewhere").write_text("precious\n"); (root / "configured").symlink_to(root / "elsewhere")
            stubs = f'''
calls={log}
log() {{ echo "log $*" >> $calls; }}
frontend_identity() {{ echo "identity" >> $calls; [ -z "{fail.get('identity', '')}" ] && echo 1234:5678; }}
flip_stub() {{ echo "$*" >> $calls; }}
at() {{ echo "at $1" >> $calls; [ "$1" = "{fail.get('at', '')}" ] && echo ERROR || echo OK; }}
'''
            for name in ("flip-stock-radio", "flip-radio-restore", "flip-ims"):
                path = root / name
                path.write_text(f'#!/bin/sh\necho "{name} $* cfg=${{FLIP_RADIO_RESTORE_OWNER:-}}" >> {log}\n'
                                f'[ "{name} $1" = "{fail.get("command", "")}" ] && exit {fail.get("code", 1)}\nexit 0\n')
                path.chmod(0o755)
            shared = function(text, "carrier_setup") if "\ncarrier_setup() {" in text else ""
            # the helper and the record's name the script sets up before its functions (flip-run.sh)
            setup = f'. "{OVERLAY_LIB}/flip-run.sh"\nCONFIGURED="$FLIP_RADIO_CONFIGURED"\n'
            script = setup + stubs + shared + function(text, "ril_first") + "\nril_first\necho rc=$? >> $calls\n"
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", FLIP_RADIO_CONFIGURED=str(root / "configured"),
                       FLIP_RADIO_AUTOSTART=str(root / "autostart"))
            subprocess.run(["sh", "-c", script], env=env, check=True, cwd=root)
            lines = log.read_text().splitlines()
            if fail.get("planted"):
                self.assertFalse((root / "configured").is_symlink())
                self.assertEqual((root / "configured").read_text(), "1234:5678\n")
                self.assertEqual((root / "elsewhere").read_text(), "precious\n")
            return lines, (root / "configured").exists(), (root / "autostart").exists()

    def test_order_uses_the_shared_per_generation_restore(self):
        lines, configured, autostart = self.run_case()
        self.assertEqual([l.split(" cfg=")[0] for l in lines if not l.startswith("log")],
                         ["flip-stock-radio start", "identity", "flip-ims start", "flip-radio-restore ", "flip-ims wait-ready", "rc=0"])
        self.assertIn("flip-radio-restore  cfg=1234", lines)
        self.assertTrue(configured and autostart)
        self.assertFalse(any(re.search(r"EFUN|ESIMS|CMGF|CNMI", l) for l in lines))   # the RIL owns these

    def test_the_record_is_never_written_through_a_link(self):
        """/run/flip-radio-configured is root's file (run_write, flip-run.sh): a link planted there is replaced and
        what it named is untouched."""
        lines, configured, _ = self.run_case(planted=True)
        self.assertEqual(lines[-1], "rc=0"); self.assertTrue(configured)

    def test_ril_start_failure_returns_before_anything_else(self):
        lines, configured, _ = self.run_case(command="flip-stock-radio start")
        self.assertEqual([l.split(" cfg=")[0] for l in lines], ["flip-stock-radio start", "rc=1"])
        self.assertFalse(configured)

    def test_missing_backend_identity_is_a_failure(self):
        lines, configured, _ = self.run_case(identity="1")
        self.assertEqual(lines[-1], "rc=1"); self.assertFalse(configured)
        self.assertFalse(any(l.startswith("flip-radio-restore") for l in lines))

    def test_no_sim_keeps_the_radio_and_skips_data_settings(self):
        lines, configured, _ = self.run_case(command="flip-radio-restore ")
        self.assertEqual(lines[-1], "rc=0"); self.assertTrue(configured)
        self.assertFalse(any(l.startswith("at ") for l in lines))
        self.assertIn("log carrier setup incomplete; see SIM status", lines)
        self.assertTrue(any(l.startswith("flip-ims start") for l in lines))

    def test_pending_pack_reset_is_reported_as_pending_not_as_a_failure(self):
        lines, configured, autostart = self.run_case(command="flip-radio-restore ", code=75)
        self.assertIn("log carrier setup pending; the radio backend completes it", lines)
        self.assertNotIn("log carrier setup incomplete; see SIM status", lines)
        self.assertEqual(lines[-1], "rc=0"); self.assertTrue(configured and autostart)

    def test_ims_start_error_does_not_hide_restore_or_stop_the_radio(self):
        lines, _, _ = self.run_case(command="flip-ims start")
        self.assertIn("log IMS supervisor did not start",lines)
        self.assertTrue(any(l.startswith("flip-radio-restore") for l in lines))
        self.assertEqual(lines[-1], "rc=0")

    def test_switch_is_opt_in_and_bootstrap_remains(self):
        text = SCRIPT.read_text()
        self.assertIn('[ -e "${FLIP_RADIO_RIL_FIRST:-/etc/flip/radio-ril-first}" ]', text)
        self.assertLess(text.index("if ril_first; then return 0; fi"), text.index("'AT+EBOOT=0' 'AT+ICCID=1' 'AT+ESIMS=1'"))
        self.assertIn("flip-stock-radio stop", text)


# Stand-ins for the default (bootstrap) order. @ROOT@ and @LOG@ are filled in per run.
BOOTSTRAP_STUBS = {
    "etc/init.d/flip-nvram": "exit 0",
    "usr/local/sbin/busybox": "exit 0",
    "usr/local/sbin/flip-modemd": 'echo "at $2" >> @LOG@; echo OK',
    "bin/pgrep": 'case "$2" in flip-rild) [ -e @ROOT@/rild ] && echo 4321 || exit 1;; flip-modemd) echo 1234;; *) echo 1;; esac',
    "bin/android-shim": "exit 0",
    "bin/mountpoint": "exit 0",
    "bin/chown": "exit 0",
    "bin/flip-flight": "echo 0",
    "bin/flip-carrier": 'echo "flip-carrier $*" >> @LOG@; [ "$1" = domain ] && exit @SIM@; exit @AUTO@',
    "bin/flip-ims": 'echo "flip-ims $*" >> @LOG@',
    "bin/flip-stock-radio": 'echo "flip-stock-radio $*" >> @LOG@; touch @ROOT@/rild',
    "bin/flip-radio-restore": 'echo "flip-radio-restore owner=$FLIP_RADIO_RESTORE_OWNER" >> @LOG@; exit @RESTORE@',
}
BOOTSTRAP_TAIL = """
log() { echo "log $*" >> @LOG@; }
mount_nv() { :; }
test() { case "$1" in -c|-S) [ -e "$2" ];; *) command test "$@";; esac; }
up; echo "rc=$?" >> @LOG@
"""


class BootstrapOrder(unittest.TestCase):
    """The default order (no switch file) through the real up(): absolute paths move under a private root and
    every external command is a stand-in. Issue #3: the bootstrap frontend can never own the operator-pack
    transaction (it needs the native backend's call snapshot), so that step must not stop regular service."""

    def run_up(self, restore=0, sim=0, auto=78):
        text = SCRIPT.read_text()
        with tempfile.TemporaryDirectory(prefix="flip-bootstrap-") as directory:
            root = Path(directory); log = root / "calls"
            fill = {"@ROOT@": str(root), "@LOG@": str(log), "@SIM@": str(sim), "@AUTO@": str(auto), "@RESTORE@": str(restore)}
            def filled(value):
                for key, replacement in fill.items(): value = value.replace(key, replacement)
                return value
            body = re.sub(r"(?<![\w.$}/-])/(etc|run|dev|mnt|data|sys|proc|usr/local/sbin)/", lambda m: f"{root}{m[0]}",
                          text[:text.index('case "${1:-status}" in')])
            for d in ("bin", "etc/init.d", "etc/flip", "run", "dev/radio", "sys/kernel/ccci", "proc/sys/kernel",
                      "proc/1234", "proc/4321", "usr/local/sbin"):
                (root / d).mkdir(parents=True, exist_ok=True)
            (root / "sys/kernel/ccci/boot").write_text("md1:4\n")
            (root / "proc/sys/kernel/pid_max").write_text("32768\n")
            for pid in (1234, 4321):
                (root / f"proc/{pid}/stat").write_text(f"{pid} (x) S " + " ".join(["0"] * 18) + f" {pid}9 0\n")
            for port in ("pttycmd1", "pttycmd10", "pttycmd4", "pttycmd9", "pttynoti", "pttynwurc"):
                (root / "dev/radio" / port).write_text("")
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(str(root / "run/flip-modem.sock"))
                for name, command in BOOTSTRAP_STUBS.items():
                    (root / name).write_text("#!/bin/sh\n" + filled(command) + "\n"); (root / name).chmod(0o755)
                env = dict(os.environ, PATH=f"{root / 'bin'}:{os.environ['PATH']}", FLIP_RADIO_RIL_FIRST=str(root / "absent"),
                           FLIP_AT_TTY=str(root / "dev/radio/pttycmd1"),
                           FLIP_BOUNDED_LOG=str(ROOT / "build/rootfs-overlay/usr/local/lib/flip/bounded-log.sh"),
                           FLIP_RUN_FILE=str(ROOT / "build/rootfs-overlay/usr/local/lib/flip/flip-run.sh"))
                run = subprocess.run(["sh", "-c", body + filled(BOOTSTRAP_TAIL)], env=env, cwd=root, timeout=60,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                self.assertEqual(run.returncode, 0, run.stderr[-2000:] + (log.read_text() if log.exists() else ""))
            configured = root / "run/flip-radio-configured"
            return log.read_text().splitlines(), configured.read_text() if configured.exists() else None

    def test_regular_service_starts_and_the_backend_owns_the_carrier_setup(self):
        lines, configured = self.run_up()
        self.assertNotIn("flip-carrier auto", lines)            # never under the bootstrap frontend
        # SIM-dependent setup still waits for readable records, after the radio power-up and before SMS setup.
        self.assertLess(lines.index("at AT+EFUN=1"), lines.index("flip-carrier domain"))
        self.assertLess(lines.index("flip-carrier domain"), lines.index("at AT+CMGF=1"))
        self.assertLess(lines.index("flip-stock-radio start"), lines.index("flip-radio-restore owner=4321"))
        self.assertEqual(lines[-1], "rc=0"); self.assertEqual(configured, "4321:43219\n")

    def test_pending_pack_reset_does_not_stop_regular_service(self):
        lines, configured = self.run_up(restore=75)
        self.assertIn("log carrier setup pending; the radio backend completes it", lines)
        self.assertEqual(lines[-1], "rc=0"); self.assertTrue(configured)

    def test_carrier_error_after_the_backend_started_keeps_the_radio(self):
        lines, configured = self.run_up(restore=78)
        self.assertIn("log carrier setup incomplete; see SIM status", lines)
        self.assertEqual(lines[-1], "rc=0"); self.assertTrue(configured)

    def test_unreadable_sim_still_stops_this_order_before_sms_setup(self):
        lines, configured = self.run_up(sim=3)
        self.assertIn("log carrier setup incomplete; see SIM status", lines)
        self.assertEqual(lines[-1], "rc=1"); self.assertIsNone(configured)
        self.assertNotIn("at AT+CMGF=1", lines); self.assertNotIn("flip-stock-radio start", lines)


if __name__ == "__main__":
    unittest.main()
