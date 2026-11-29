#!/usr/bin/python3 -B
"""Host tests of the Bluetooth controller init (build/tools/flip-bt-chip.c, stpbt-vhci.c, flip-bt).

The real helper (built for ARM with glibc, FLIP_BT_HOST_TEST) runs under qemu against fake_bt_vendor.c, an ARM
double of the stock vendor library with a fake controller behind the descriptor; the real bridge (ARM, static)
is exec'd by the helper as in service, with a SOCK_SEQPACKET pair standing in for /dev/vhci.
Sources can be swapped (BT_CHIP_SOURCE, BT_BRIDGE_SOURCE, FLIP_BT_SCRIPT) for the mutation runs.
Run in the background: about a minute."""
import os, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CC, SYSROOT = "arm-linux-gnueabihf-gcc", "/usr/arm-linux-gnueabihf"
CHIP = Path(os.environ.get("BT_CHIP_SOURCE", REPO / "build/tools/flip-bt-chip.c"))
BRIDGE = Path(os.environ.get("BT_BRIDGE_SOURCE", REPO / "build/tools/stpbt-vhci.c"))
SCRIPT = Path(os.environ.get("FLIP_BT_SCRIPT", REPO / "build/rootfs-overlay/usr/local/sbin/flip-bt"))
TOOLS = REPO / "build/tools"
HAVE = shutil.which(CC) and shutil.which("qemu-arm") and Path(SYSROOT).is_dir()


def wait_until(cond, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


@unittest.skipUnless(HAVE, "ARM toolchain or qemu missing")
class Chip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="btchip-")
        d = cls.dir = Path(cls.tmp.name)
        subprocess.run([CC, "-shared", "-fPIC", "-O1", "-Wall", "-o", str(d / "fake.so"), str(HERE / "fake_bt_vendor.c"), "-lpthread"], check=True)
        subprocess.run([CC, "-std=gnu11", "-O1", "-Wall", "-Wextra", "-Werror", "-DFLIP_BT_HOST_TEST", "-I", str(TOOLS),
                        "-o", str(d / "chip"), str(CHIP), "-ldl", "-lpthread"], check=True)
        subprocess.run([CC, "-static", "-O1", "-Wall", "-Wextra", "-Werror", "-I", str(TOOLS), "-o", str(d / "bridge"), str(BRIDGE)], check=True)
        (d / "stubborn").write_text("#!/bin/sh\ntrap '' TERM\ntouch \"$STUBBORN_READY\"\nwhile :; do sleep 1; done\n"); (d / "stubborn").chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def start(self, mode="ok", **env):
        self.log = self.dir / ("log-%d" % time.monotonic_ns())
        host, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.vhci = host
        e = dict(os.environ, FLIP_BT_VENDOR_LIB=str(self.dir / "fake.so"), FAKE_BT_LOG=str(self.log), FAKE_BT_MODE=mode,
                 FLIP_BT_BRIDGE=str(self.dir / "bridge"), FLIP_BT_VHCI="fd:%d" % child.fileno(), FLIP_BT_FWCFG_MS="8000")
        e.update({k: str(v) for k, v in env.items()})
        self.proc = subprocess.Popen(["qemu-arm", "-L", SYSROOT, str(self.dir / "chip")], env=e, pass_fds=(child.fileno(),),
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        child.close()
        self.addCleanup(self.reap)
        return self.proc

    def reap(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.vhci.close()
        subprocess.run(["pkill", "-KILL", "-f", str(self.dir / "bridge")], stderr=subprocess.DEVNULL)

    def lines(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def finish(self, seconds=15):
        out, err = self.proc.communicate(timeout=seconds)
        return self.proc.returncode, err

    def recv(self, seconds=10):
        self.vhci.settimeout(seconds)
        return self.vhci.recv(4096)

    def assert_released_in_order(self, epilog=True):
        log = self.lines()
        names = [l for l in log if l.startswith(("op epilog", "cleanup", "op userial_close", "op power 0", "chip closed"))]
        # "chip closed" is logged by the fake controller once no copy of the host end is open (bridge included);
        # the fake waits for it in POWER_CTRL off, so it must sit between the close and the power-off.
        want = (["op epilog"] if epilog else []) + ["cleanup", "op userial_close fd_valid=1", "chip closed", "op power 0"]
        self.assertEqual(names, want, log)

    # --- service path ---------------------------------------------------------------------------------------
    def test_configures_hands_over_and_stops_in_stock_order(self):
        self.start("slow")
        create = self.recv()
        self.assertEqual(create, b"\xff\x00", "vhci create packet from the bridge")
        log = self.lines()
        self.assertIn("fwcfg_cb 0", log, "the bridge started before configuration finished")
        self.assertEqual([l for l in log if l.startswith("chip cmd")],
                         ["chip cmd 0x1009 during", "chip cmd 0x0c26 during", "chip cmd 0xfc72 during"])
        self.assertEqual([l for l in log if l.startswith("answer")], ["answer event=0x1000 len=6 code=0x0e status=0x00"] * 3)
        self.assertIn("init size=40 bdaddr_zero=1", log)
        self.vhci.send(b"\x01\x03\x0c\x00")                     # HCI_Reset from "BlueZ"
        self.assertEqual(self.recv(), b"\x04\x0e\x04\x01\x03\x0c\x00")
        self.assertIn("chip cmd 0x0c03 after", self.lines())
        self.proc.send_signal(signal.SIGTERM)
        code, err = self.finish()
        self.assertEqual(code, 0, err)
        self.assert_released_in_order()
        self.assertIn("stopped", err)
        self.assertNotIn("killed", err, "the bridge must stop on SIGTERM (signal mask restored in the child)")

    def test_split_and_noisy_controller_streams(self):
        for mode in ("split", "noise", "garbage"):
            with self.subTest(mode=mode):
                self.start(mode)
                self.assertEqual(self.recv(), b"\xff\x00", self.lines())
                self.assertIn("fwcfg_cb 0", self.lines())
                self.vhci.send(b"\x01\x03\x0c\x00")
                got = self.recv()
                while got[:2] == b"\x04\xff":                    # unsolicited vendor events are forwarded too
                    got = self.recv()
                self.assertEqual(got, b"\x04\x0e\x04\x01\x03\x0c\x00")
                self.proc.send_signal(signal.SIGTERM)
                self.assertEqual(self.finish()[0], 0)
                self.assert_released_in_order()

    def test_repeated_start_stop(self):
        for _ in range(3):
            self.start()
            self.assertEqual(self.recv(), b"\xff\x00")
            self.proc.send_signal(signal.SIGTERM)
            self.assertEqual(self.finish()[0], 0)
            self.assert_released_in_order()

    def test_epilog_can_receive_a_controller_command_completion(self):
        self.start("epilog_hci")
        self.assertEqual(self.recv(), b"\xff\x00")
        self.proc.send_signal(signal.SIGTERM)
        code, err = self.finish()
        self.assertEqual(code, 0, err)
        self.assertNotIn("epilog failed", err)
        self.assertNotIn("epilog unanswered", err)
        self.assertIn("chip cmd 0x0c03 after", self.lines())
        self.assertEqual(sum(line.startswith("answer event") for line in self.lines()), 4)
        self.assert_released_in_order()

    def test_success_callback_cannot_handoff_while_fwcfg_is_still_running(self):
        self.start("fwcfg_early_block", FLIP_BT_FWCFG_MS=1800)
        code, err = self.finish()
        self.assertEqual(code, 5, err)
        self.assertIn("fwcfg_cb 0", self.lines())
        self.assertIn("FW_CFG still inside the vendor library", err)
        self.assertNotIn("cleanup", self.lines())
        self.assertEqual(self.recv(), b"")

    # --- refusals -------------------------------------------------------------------------------------------
    def test_firmware_configuration_failures_release_without_bridge(self):
        for mode, code in (("fwcfg_fail", 4), ("silent", 4), ("status", 4), ("badstatus", 4), ("fwcfg_refuse", 4)):
            with self.subTest(mode=mode):
                self.start(mode)
                rc, err = self.finish(30)
                self.assertEqual(rc, code, err)
                self.assertIn("firmware configuration failed", err)
                self.vhci.settimeout(5)
                self.assertEqual(self.vhci.recv(16), b"", "the bridge ran")   # EOF: nothing was ever sent
                self.assert_released_in_order(epilog=False)
        self.start("silent"); _, err = self.finish(30)
        self.assertIn("1 commands unanswered", err)
        self.start("status"); _, err = self.finish(30)                # a status ends the command, no callback
        self.assertIn("command 0x0c26 status 0x01", err)
        self.assertNotIn("unanswered", err)
        self.assertNotIn("answer event=0x1000 len=6 code=0x0f", "\n".join(self.lines()))

    def test_timeout_without_callback_releases_in_order(self):
        self.start("fwcfg_never", FLIP_BT_FWCFG_MS=1500)
        started = time.monotonic()
        rc, err = self.finish(30)
        self.assertEqual(rc, 5, err)
        self.assertLess(time.monotonic() - started, 12)
        self.assertIn("timed out", err)
        self.assert_released_in_order(epilog=False)

    def test_timeout_inside_vendor_op_exits_and_says_so(self):
        self.start("fwcfg_block", FLIP_BT_FWCFG_MS=1000)
        started = time.monotonic()
        rc, err = self.finish(30)
        self.assertEqual(rc, 5, err)
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn("releasing the controller by exiting", err)
        self.assertNotIn("op userial_close fd_valid=1", self.lines())

    def test_start_refusals(self):
        for mode in ("init_fail", "power_fail", "open_fail", "open_zero"):
            with self.subTest(mode=mode):
                self.start(mode)
                rc, err = self.finish()
                self.assertEqual(rc, 3, err)
                self.assertNotIn("op fw_cfg", self.lines())
                if mode != "init_fail":
                    self.assertEqual(self.lines()[-1], "op power 0", self.lines())

    def test_missing_or_wrong_library(self):
        self.start(FLIP_BT_VENDOR_LIB="/nonexistent/libbt-vendor.so")
        self.assertEqual(self.finish()[0], 2)
        self.start(FLIP_BT_VENDOR_LIB=str(self.dir / "chip"))   # an object without the interface
        rc, err = self.finish()
        self.assertEqual(rc, 2, err)
        self.start("abi_size")                                  # the interface, with another size
        rc, err = self.finish()
        self.assertEqual(rc, 2, err)
        self.assertIn("no 16-byte BLUETOOTH_VENDOR_LIB_INTERFACE", err)
        self.assertNotIn("init size", "\n".join(self.lines()))

    # --- interruptions --------------------------------------------------------------------------------------
    def test_stop_during_setup(self):
        self.start("slow_cfg")
        self.assertTrue(wait_until(lambda: "op fw_cfg" in self.lines(), 10))
        self.proc.send_signal(signal.SIGTERM)
        rc, err = self.finish(30)
        self.assertEqual(rc, 7, err)
        self.assert_released_in_order(epilog=False)

    def test_bridge_death_releases_controller(self):
        self.start()
        self.assertEqual(self.recv(), b"\xff\x00")
        seen = ""
        for _ in range(8):
            seen += self.proc.stderr.readline()
            if re.search(r"bridge \d+ started", seen):
                break
        pid = int(re.search(r"bridge (\d+) started", seen).group(1))
        os.kill(pid, signal.SIGKILL)
        rc, err = self.finish()
        self.assertEqual(rc, 6, err)
        self.assertIn("bridge exited (signal 9)", err)
        self.assert_released_in_order()

    def test_missing_bridge_releases_controller(self):
        self.start(FLIP_BT_BRIDGE="/nonexistent/stpbt-vhci")
        rc, err = self.finish()
        self.assertEqual(rc, 6, err)
        self.assertIn("bridge exited (status 127)", err)
        self.assert_released_in_order()

    def test_stubborn_bridge_is_killed_and_epilog_unanswered_is_bounded(self):
        ready = self.dir / ("ready-%d" % time.monotonic_ns())
        self.start("epilog_none", FLIP_BT_BRIDGE=str(self.dir / "stubborn"), STUBBORN_READY=ready)
        self.assertTrue(wait_until(ready.exists, 15), "stubborn bridge never started")   # its TERM trap is set
        started = time.monotonic()
        self.proc.send_signal(signal.SIGTERM)
        rc, err = self.finish(30)
        self.assertEqual(rc, 0, err)
        self.assertLess(time.monotonic() - started, 9)
        self.assertIn("did not stop in 2000 ms: killed", err)
        self.assertIn("epilog unanswered", err)
        self.assert_released_in_order()


@unittest.skipUnless(HAVE, "ARM toolchain or qemu missing")
class Bridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="btbridge-")
        cls.bin = Path(cls.tmp.name) / "bridge"
        subprocess.run([CC, "-static", "-O1", "-Wall", "-Werror", "-I", str(TOOLS), "-o", str(cls.bin), str(BRIDGE)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_bad_endpoints(self):
        for args in ([], ["fd:3"], ["a", "b", "c"]):
            with self.subTest(args=args):
                r = subprocess.run([str(self.bin)] + args, capture_output=True, text=True, timeout=20)
                self.assertEqual((r.returncode, "usage" in r.stderr), (2, True), r.stderr)
        for args in (["fd:abc", "fd:1"], ["fd:999", "fd:1"], ["/nonexistent", "fd:1"]):
            with self.subTest(args=args):
                r = subprocess.run([str(self.bin)] + args, capture_output=True, text=True, timeout=20)
                self.assertEqual(r.returncode, 1, r.stderr)

    def test_blocked_writes_wait_and_packets_survive(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)      # controller (stream)
        v, w = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)   # vhci (packets)
        a.setblocking(False)
        p = subprocess.Popen([str(self.bin), "fd:%d" % a.fileno(), "fd:%d" % w.fileno()], pass_fds=(a.fileno(), w.fileno()))
        a.close(); w.close()
        try:
            v.settimeout(10)
            self.assertEqual(v.recv(16), b"\xff\x00")
            big = b"\x02\x01\x00" + (1000).to_bytes(2, "little") + bytes(1000)
            sender = threading.Thread(target=lambda: [v.send(big) for _ in range(200)])
            sender.start()                                        # 200 KB host->controller
            time.sleep(0.8)                                       # nobody reads for a while: the bridge must wait
            got = bytearray()
            b.settimeout(10)
            while len(got) < 200 * len(big):
                got += b.recv(65536)
            sender.join(10)
            self.assertEqual(bytes(got), big * 200)
            b.sendall(b"\x04\x0e\x04\x01\x03\x0c\x00" * 3)
            self.assertEqual([v.recv(64) for _ in range(3)], [b"\x04\x0e\x04\x01\x03\x0c\x00"] * 3)
        finally:
            p.kill(); p.wait(); v.close(); b.close()


class FlipBt(unittest.TestCase):
    """flip-bt with stub commands in a sandbox prefix: up starts the helper, waits for hci0 or reports its failure;
    down stops it, bounded, and always clears the pid file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flipbt-")
        r = self.root = Path(self.tmp.name)
        for d in ("dev", "run", "var/log", "proc", "bin", "sys/class/bluetooth"):
            (r / d).mkdir(parents=True, exist_ok=True)
        (r / "proc/modules").write_text("bt_drv 1 0\nbluetooth 1 0\nhci_vhci 1 0\n")
        os.mkfifo(r / "dev/stpbt"); os.mkfifo(r / "dev/vhci")   # stand-ins; -c is faked below
        for name, body in {
            "flip-wifi": "exit 0", "insmod": "exit 0", "modprobe": "exit 0", "busybox": "exit 0",
            "pgrep": "exit 1", "pkill": "exit 0",
            "bluetoothctl": "echo \"bluetoothctl $*\" >> \"$FLIP_BT_ROOT/calls\"\n"
                            "[ \"$1\" != show ] || { [ ! -e \"$FLIP_BT_ROOT/power-refused\" ] && echo '    Powered: yes'; }",
            "bluetoothd": "sleep 30",
        }.items():
            p = r / "bin" / name
            p.write_text("#!/bin/sh\n" + body + "\n"); p.chmod(0o755)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        subprocess.run(["pkill", "-KILL", "-f", str(self.root)], stderr=subprocess.DEVNULL)
        self.tmp.cleanup()

    def chip(self, body):
        """A fake helper: sets its comm through a proc-like file and does body."""
        p = self.root / "bin/chip"
        p.write_text("#!/bin/bash\nmkdir -p \"$FLIP_BT_ROOT/proc/$$\"; echo flip-bt-chip > \"$FLIP_BT_ROOT/proc/$$/comm\"\n"
                     "echo \"$$ x S\" > \"$FLIP_BT_ROOT/proc/$$/stat\"\n"
                     "trap 'echo \"$$ x Z\" > \"$FLIP_BT_ROOT/proc/$$/stat\"' EXIT\n" + body + "\n")
        p.chmod(0o755)

    def run_bt(self, *args, timeout=60):
        env = dict(os.environ, FLIP_BT_ROOT=str(self.root), PATH="%s:%s" % (self.root / "bin", os.environ["PATH"]),
                   FLIP_BT_CHIP_CMD=str(self.root / "bin/chip"), FLIP_BT_BLUETOOTHD=str(self.root / "bin/bluetoothd"), FLIP_BT_AS="",
                   FLIP_BT_BUSYBOX=str(self.root / "bin/busybox"),
                   FLIP_RADIO_PREFERENCE=str(REPO / "build/rootfs-overlay/usr/local/lib/flip/radio-preference"),
                   FLIP_BOUNDED_LOG=str(REPO / "build/rootfs-overlay/usr/local/lib/flip/bounded-log.sh"),
                   FLIP_RUN_FILE=str(REPO / "build/rootfs-overlay/usr/local/lib/flip/flip-run.sh"))
        script = self.root / "flip-bt"
        # The sandbox cannot make character devices: its FIFOs stand in, so the two -c checks become -p.
        text = SCRIPT.read_text().replace('test -c "$ROOT/dev/stpbt"', 'test -p "$ROOT/dev/stpbt"').replace('[ -c "$ROOT/dev/vhci" ]', '[ -p "$ROOT/dev/vhci" ]')
        self.assertEqual(text.count('-p "$ROOT/dev/'), 2, "flip-bt device checks changed: update the sandbox")
        script.write_text(text); script.chmod(0o755)
        return subprocess.run(["sh", str(script)] + list(args), env=env, capture_output=True, text=True, timeout=timeout)

    def test_up_reports_each_chip_failure(self):
        for code, words in ((4, "firmware configuration failed"), (5, "timed out"), (3, "refused to start"), (2, "missing or incompatible")):
            with self.subTest(code=code):
                self.chip("exit %d" % code)
                r = self.run_bt("up")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(words, r.stdout)
                self.assertFalse((self.root / "run/flip-bt-chip.pid").exists())

    def test_up_then_down_stops_helper(self):
        self.chip('mkdir -p "$FLIP_BT_ROOT/sys/class/bluetooth/hci0"\ntrap \'echo stopped >> "$FLIP_BT_ROOT/calls"; exit 0\' TERM\n'
                  'while :; do sleep 0.1; done')
        r = self.run_bt("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("hci0 up", r.stdout)
        pid = int((self.root / "run/flip-bt-chip.pid").read_text())
        r = self.run_bt("status"); self.assertIn("chip: configured (helper %d)" % pid, r.stdout)
        r = self.run_bt("down")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_until(lambda: "stopped" in (self.root / "calls").read_text(), 5))
        self.assertFalse((self.root / "run/flip-bt-chip.pid").exists())
        self.assertIn("bluetoothctl power off", (self.root / "calls").read_text())
        r = self.run_bt("status"); self.assertIn("chip: -", r.stdout)

    def test_bluetooth_name_is_the_phones_stock_public_name(self):
        """Stock's libbluetooth names the adapter ro.product.publicname, not BlueZ's default "BlueZ 5.82"."""
        (self.root / "bin/bluetoothd").write_text('#!/bin/sh\necho "bluetoothd $*" >> "$FLIP_BT_ROOT/calls"\nsleep 30\n')
        hci = 'mkdir -p "$FLIP_BT_ROOT/sys/class/bluetooth/hci0"\nwhile :; do sleep 0.1; done'
        (self.root / "run/android-props").write_text("ro.product.publicname=TCL FLIP 2\nro.product.publicname=TCL CLASSIC\n")
        self.chip(hci)
        r = self.run_bt("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        conf = self.root / "run/flip-bt/main.conf"
        self.assertTrue(wait_until(lambda: "bluetoothd" in (self.root / "calls").read_text(), 5))
        self.assertIn(f"bluetoothd -n -f {conf}", (self.root / "calls").read_text())
        self.assertEqual(conf.read_text(), "[General]\nName = TCL CLASSIC\n")
        self.assertEqual(conf.stat().st_mode & 0o777, 0o644)                # bluetoothd runs as Android's bluetooth user
        self.run_bt("down")

    def test_without_a_served_name_bluez_keeps_its_own(self):
        (self.root / "bin/bluetoothd").write_text('#!/bin/sh\necho "bluetoothd $*" >> "$FLIP_BT_ROOT/calls"\nsleep 30\n')
        self.chip('mkdir -p "$FLIP_BT_ROOT/sys/class/bluetooth/hci0"\nwhile :; do sleep 0.1; done')
        r = self.run_bt("up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(wait_until(lambda: "bluetoothd" in (self.root / "calls").read_text(), 5))
        self.assertIn("bluetoothd -n\n", (self.root / "calls").read_text())
        self.run_bt("down")

    def test_power_refusal_releases_the_controller(self):
        (self.root / "power-refused").touch()
        self.chip('mkdir -p "$FLIP_BT_ROOT/sys/class/bluetooth/hci0"\ntrap \'echo stopped >> "$FLIP_BT_ROOT/calls"; exit 0\' TERM\n'
                  'while :; do sleep 0.1; done')
        result = self.run_bt("up")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Bluetooth controller did not power on", result.stdout)
        self.assertFalse((self.root / "run/flip-bt-chip.pid").exists())
        self.assertIn("stopped", (self.root / "calls").read_text())

    def test_down_kills_a_helper_that_does_not_stop(self):
        self.chip('mkdir -p "$FLIP_BT_ROOT/sys/class/bluetooth/hci0"\ntrap "" TERM\nwhile :; do sleep 0.1; done')
        self.assertEqual(self.run_bt("up").returncode, 0)
        pid = int((self.root / "run/flip-bt-chip.pid").read_text())
        started = time.monotonic()
        r = self.run_bt("down")
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("did not stop: killed", r.stdout)
        self.assertTrue(wait_until(lambda: not Path("/proc/%d" % pid).exists() or
                                   Path("/proc/%d/stat" % pid).read_text().split()[2] == "Z", 5))

    def test_down_without_helper_and_stale_pidfile(self):
        (self.root / "run/flip-bt-chip.pid").write_text("999999\n")
        r = self.run_bt("down")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / "run/flip-bt-chip.pid").exists())
        (self.root / "run/flip-bt-chip.pid").write_text("%d\n" % os.getpid())   # a live pid that is not the helper
        self.run_bt("down")
        self.assertTrue(Path("/proc/%d" % os.getpid()).exists(), "down must not signal an unrelated process")


if __name__ == "__main__":
    unittest.main(verbosity=1)
