#!/usr/bin/env python3
"""Host fixture tests for tools/acceptance/power-lifecycle/sample-lifecycle.sh.

Uses temporary fixture directories and synthetic data only; never accesses a
handset, serial/block device, sudo or network.
"""
import sys

sys.dont_write_bytecode = True

import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
HOOK = HERE / "sample-lifecycle.sh"
PROBE = HERE / "lifecycle_probe.py"

BOOT_PREV = "11111111-2222-4333-8444-555555555555"
BOOT_CURR = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
BOOT_OLD = "00000000-1111-4222-8333-444444444444"

VALID_DEPEND_STOP = """\
TARGETS = udev flip-radio-shutdown hwclock.sh flip-thermal bluetooth flip-battery sendsigs flip-android flip-nvram umountnfs.sh networking umountfs umountroot halt reboot
sendsigs: flip-radio-shutdown bluetooth
flip-android: flip-radio-shutdown flip-thermal
flip-nvram: flip-radio-shutdown
umountnfs.sh: sendsigs bluetooth
networking: umountnfs.sh
umountfs: networking umountnfs.sh flip-android flip-radio-shutdown hwclock.sh
umountroot: umountfs udev
halt: umountroot
reboot: umountroot
"""

VALID_STOP_SCRIPT = """\
#!/bin/sh
### BEGIN INIT INFO
# Provides:          flip-radio-shutdown
# Required-Start:
# Required-Stop:     flip-android flip-nvram $local_fs sendsigs
# Default-Start:
# Default-Stop:      0 1 6
### END INIT INFO
exit 0
"""

VALID_INITTAB = """\
id:2:initdefault:
si::sysinit:/etc/init.d/rcS
l0:0:wait:/etc/init.d/rc 0
l1:1:wait:/etc/init.d/rc 1
l2:2:wait:/etc/init.d/rc 2
l6:6:wait:/etc/init.d/rc 6
GS0:2345:respawn:/sbin/getty -L 115200 ttyGS0 vt100
FT:2345:respawn:/usr/local/bin/flip-session
"""

VALID_INITRAMFS_LOG = """\
1.68 ramdisk (boot) started, kernel 4.14.186-gf745a32-dirty
1.70 boot watchdog armed (300s)
1.82 usb gadget up on rndis0
1.82 looking for state partition
2.05 state partition /dev/mmcblk0p42 mounted
2.07 logs archived
2.10 boot attempt 1
2.50 root: main (/dev/mmcblk0p43)
"""

VALID_MOUNTS = """\
/dev/mmcblk0p43 / ext4 rw,relatime,noatime,data=ordered 0 0
proc /proc proc rw,relatime 0 0
sysfs /sys sysfs rw,relatime 0 0
tmpfs /run tmpfs rw,relatime 0 0
tmpfs /tmp tmpfs rw,nosuid,relatime,size=65536k 0 0
/dev/mmcblk0p42 /state ext4 rw,noatime,data=journal 0 0
/dev/mmcblk0p11 /mnt/vendor/nvdata ext4 rw,nosuid,nodev,noatime 0 0
/dev/mmcblk0p10 /mnt/vendor/nvcfg ext4 rw,nosuid,nodev,noatime 0 0
/dev/mmcblk0p12 /mnt/vendor/protect_f ext4 rw,nosuid,nodev,noatime 0 0
/dev/mmcblk0p13 /mnt/vendor/protect_s ext4 rw,nosuid,nodev,noatime 0 0
/dev/mmcblk0p14 /mnt/vendor/persist ext4 rw,nosuid,nodev,noatime 0 0
"""

VALID_DMESG = """\
[    2.041000] EXT4-fs (mmcblk0p42): mounted filesystem with journalled data mode. Opts: noatime,data=journal
[    2.490000] EXT4-fs (mmcblk0p43): mounted filesystem with ordered data mode. Opts: noatime
[  145.441107] -(0)[0:swapper/0][name:spm&][SODI] wake up by  R12_EINT_EVENT_B, self_refresh = 0x0
"""


def parse_check_lines(stdout):
    items = {}
    order = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] in ("PASS", "FAIL", "INFO", "TODO"):
            name = parts[1]
            text = parts[2] if len(parts) > 2 else ""
            if name in items:
                raise AssertionError("duplicate item in output: %s" % name)
            items[name] = (parts[0], text)
            order.append(name)
    return items, order


class LifecycleFixture:
    """Builds a complete synthetic handset root under a temporary directory."""

    def __init__(self, root: Path):
        self.root = root
        self.dmesg_path = root / "host-dmesg.txt"
        self.wrapper_ok = True
        self._populate_clean()

    def write(self, rel, content, mode=0o644):
        target = self.root / rel.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        os.chmod(target, mode)
        return target

    def symlink(self, rel, link_target):
        target = self.root / rel.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(target):
            target.unlink()
        os.symlink(link_target, target)

    def remove(self, rel):
        target = self.root / rel.lstrip("/")
        if os.path.islink(target) or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)

    def add_proc(self, pid, comm, exe_target=None, voluntary=120, nonvoluntary=5, secret_arg=None):
        self.write("proc/%d/comm" % pid, comm + "\n")
        self.write(
            "proc/%d/status" % pid,
            "Name:\t%s\nvoluntary_ctxt_switches:\t%d\nnonvoluntary_ctxt_switches:\t%d\n"
            % (comm, voluntary, nonvoluntary),
        )
        if secret_arg:
            self.write("proc/%d/cmdline" % pid, "%s\x00%s\x00" % (comm, secret_arg))
        if exe_target:
            self.symlink("proc/%d/exe" % pid, exe_target)

    def _populate_clean(self):
        # Core processes
        self.add_proc(1, "init")
        self.add_proc(769, "busybox")
        self.add_proc(1039, "flip-suspendd")
        self.add_proc(1200, "android-shim")
        self.add_proc(1250, "ccci_fsd")
        self.add_proc(1260, "gsm0710muxd")
        self.add_proc(1300, "flip-rild")
        self.add_proc(1652, "flip-ui", voluntary=450, nonvoluntary=12)

        # Kernel /proc and /sys
        self.write("proc/sys/kernel/random/boot_id", BOOT_CURR + "\n")
        self.write("proc/uptime", "380.50 710.00\n")
        self.write(
            "proc/cmdline",
            "console=tty0 androidboot.hardware=mt6739 has_battery_removed=0 "
            "androidboot.serialno=SYNTHSERIAL999 androidboot.bootreason=reboot\n",
        )
        self.write("proc/mounts", VALID_MOUNTS)
        self.write("proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n/dev/zram0\tpartition\t393212\t0\t100\n")
        self.write(
            "proc/device-tree/chosen/atag,boot",
            struct.pack("<III", 3, 0x41000802, 0),
        )

        # Stop hook, rc links, .depend.stop, wrapper helper, inittab
        self.write("etc/init.d/flip-radio-shutdown", VALID_STOP_SCRIPT, mode=0o755)
        for lvl in ("0", "1", "6"):
            self.symlink("etc/rc%s.d/K01flip-radio-shutdown" % lvl, "../init.d/flip-radio-shutdown")
        self.write("etc/init.d/.depend.stop", VALID_DEPEND_STOP)
        self.write("etc/inittab", VALID_INITTAB)
        self.write("usr/lib/flip/flip-power-record", b"\x7fELFsynthetic", mode=0o755)

        # Provenance journal and radio shutdown log
        self.write(
            "state/logs/shutdown-requests.log",
            (
                "v1 time=1794910000 uptime=912.10 boot=%s action=reboot runlevel=- chain=2100:sshd-session/1800:sshd/1:init\n"
                "v1 time=1794910000 uptime=912.21 boot=%s action=stop runlevel=6 chain=2120:flip-radio-shut/2119:flip-radio-shut/2110:startpar/2105:rc/1:init\n"
            )
            % (BOOT_PREV, BOOT_PREV),
            mode=0o600,
        )
        self.write(
            "var/log/flip-radio-shutdown.log",
            (
                "shutdown provenance ready\n"
                "audio shutdown peer ready\n"
                "radio shutdown complete\n"
                "2026-11-17 12:55:00 +FLIPRADIO: shutdown started\n"
                "2026-11-17 12:55:06 +FLIPRADIO: shutdown results dereg=110 radio=0 modem=0\n"
                "2026-11-17 12:55:06 +FLIPRADIO: shutdown sequence complete\n"
            ),
            mode=0o600,
        )

        # Root, boot attempt, commit, initramfs, device links
        self.write("run/flip-root", "main\n")
        self.write("run/flip-attempt", "1\n")
        self.write("run/flip-committed", "")
        self.write("state/attempts", "0\n")
        self.write("run/initramfs.log", VALID_INITRAMFS_LOG)
        self.write("state/logs/last-initramfs.log", VALID_INITRAMFS_LOG)
        self.write("run/flip-ui-ready", "")
        self.write("run/flip-ui/home-first-frame", "1652 13291\n")
        self.symlink("dev/block/by-name/userdata", "../mmcblk0p43")

        # Properties and radio state
        self.write("var/lib/flip/persist/props", "persist.vendor.radio.ls1icid=8901000000000000000\n", mode=0o600)
        self.write("etc/flip/carrier-pack.props", "persist.vendor.operator.optr=OP12\n")
        self.write(
            "run/android-props",
            (
                "ro.hardware=mt6739\n"
                "persist.vendor.radio.ls1icid=8901000000000000000\n"
                "flip.persist.loaded=1\n"
                "persist.vendor.operator.optr=OP12\n"
                "flip.carrier.pack.loaded=1\n"
                "vendor.service.nvram_init=Ready\n"
                "vendor.sms.md.ready=1\n"
            ),
        )
        self.write("sys/kernel/ccci/boot", "md1:4\n")
        self.write("run/flip-radio-restore", "1300 ok\n")

        # Power, suspend, cpufreq, ext4 sysfs
        self.write("etc/flip/autosuspend", "1\n")
        self.write("sys/power/state", "freeze mem\n")
        self.write("sys/power/wake_lock", "\n")
        self.write("sys/power/wake_unlock", "\n")
        self.write("sys/power/wakeup_count", "42\n")
        self.write("sys/power/suspend_stats/success", "3\n")
        self.write("sys/power/suspend_stats/fail", "0\n")
        self.write("sys/power/suspend_stats/last_failed_dev", "\n")
        self.write("sys/power/suspend_stats/last_failed_step", "\n")
        self.write("sys/power/suspend_stats/last_failed_errno", "0\n")
        self.write("sys/devices/platform/pmic-keys/power/wakeup", "enabled\n")
        self.write("sys/devices/platform/pmic-keys/power/wakeup_count", "4\n")
        self.write("sys/devices/platform/pmic-keys/power/wakeup_abort_count", "0\n")
        self.write("sys/devices/platform/pmic-keys/power/wakeup_active", "0\n")

        self.write("run/flip-device/display", "0\n")
        self.write("run/flip-device/charge", "0\n")
        self.write("sys/class/leds/lcd-backlight/brightness", "0\n")
        self.write("sys/class/power_supply/usb/online", "0\n")
        self.write("sys/class/power_supply/charger/online", "0\n")
        self.write("sys/class/power_supply/ac/online", "0\n")
        self.write("sys/class/power_supply/battery/capacity", "84\n")
        self.write("sys/class/power_supply/battery/status", "Discharging\n")
        self.write("sys/class/udc/musb-hdrc/state", "not attached\n")

        self.write("sys/devices/system/cpu/cpufreq/policy0/scaling_governor", "schedutil\n")
        self.write("sys/devices/system/cpu/cpufreq/policy0/cpuinfo_min_freq", "299000\n")
        self.write("sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq", "299000\n")
        self.write("sys/fs/ext4/mmcblk0p43/errors_count", "0\n")
        self.write("sys/fs/ext4/mmcblk0p42/errors_count", "0\n")

        self.dmesg_path.write_text(VALID_DMESG, encoding="utf-8")

    def run(self, args=None, clocks="420.50 380.50", extra_env=None, timeout=10):
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "FLIP_ROOT": str(self.root),
            "FLIP_DMESG": ("cat %s" % self.dmesg_path) if self.dmesg_path.exists() else "",
            "FLIP_POWER_STATUS": "true" if self.wrapper_ok else "false",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if clocks is not None:
            env["FLIP_CLOCKS"] = clocks
        if extra_env:
            env.update(extra_env)
        cmd = [str(HOOK)] + (list(args) if args else [])
        done = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return done


class TestCleanAndRegressContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-lifecycle-")
        self.addCleanup(self.tmp.cleanup)
        self.fx = LifecycleFixture(Path(self.tmp.name) / "root")

    def test_clean_fixture_passes_all_21_items_and_matches_regress_contract(self):
        done = self.fx.run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        items, order = parse_check_lines(done.stdout)
        self.assertEqual(len(order), 21, done.stdout)
        for line in done.stdout.splitlines():
            self.assertNotIn("\t", line)
            self.assertLessEqual(len(line), 200, line)
        fails = [k for k, v in items.items() if v[0] == "FAIL"]
        self.assertEqual(fails, [], done.stdout)
        for must_pass in (
            "stop-hook-links",
            "stop-order-graph",
            "provenance-wrappers",
            "last-shutdown-record",
            "radio-stop-before-services",
            "boot-root-selection",
            "boot-commit-consistency",
            "boot-mode-tag",
            "live-mounts-and-root-rw",
            "previous-fs-unmount",
            "inittab-runlevel-policy",
            "suspend-kernel-interfaces",
            "suspend-daemon-and-gate",
            "suspend-blockers",
            "suspend-residency",
            "startup-initramfs-log",
            "startup-state-log-retention",
            "startup-handoff-clean",
            "startup-cpu-boot-votes",
            "startup-early-props",
        ):
            self.assertEqual(items[must_pass][0], "PASS", "%s: %s" % (must_pass, items[must_pass]))
        self.assertEqual(items["unrecorded-boot-gap"][0], "INFO")

    def test_privacy_never_emits_serial_iccid_wifi_or_cmdline_secrets(self):
        self.fx.add_proc(1652, "flip-ui", secret_arg="SUPER_SECRET_TOKEN")
        self.fx.write(
            "etc/wpa_supplicant/wpa_supplicant-wlan0.conf",
            'network={\n ssid="PRIVATE_HOME_SSID"\n psk="TOP_SECRET_WIFI_PSK"\n}\n',
            mode=0o600,
        )
        for subcmd in ([], ["snapshot"]):
            done = self.fx.run(subcmd)
            self.assertEqual(done.returncode, 0, done.stderr)
            combined = done.stdout + done.stderr
            for forbidden in (
                "SYNTHSERIAL999",
                "8901000000000000000",
                "SUPER_SECRET_TOKEN",
                "PRIVATE_HOME_SSID",
                "TOP_SECRET_WIFI_PSK",
            ):
                self.assertNotIn(forbidden, combined)

    def test_help_and_invalid_cli_and_empty_proc(self):
        help_run = self.fx.run(["--help"])
        self.assertEqual(help_run.returncode, 0)
        bad_cli = self.fx.run(["unknown-mode"])
        self.assertEqual(bad_cli.returncode, 2)
        self.assertEqual(bad_cli.stdout, "")

        empty_root = Path(self.tmp.name) / "empty"
        (empty_root / "proc").mkdir(parents=True)
        broken = subprocess.run(
            [str(HOOK)],
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "FLIP_ROOT": str(empty_root)},
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(broken.returncode, 2)
        self.assertEqual(broken.stdout, "")
        self.assertIn("cannot read any process", broken.stderr)


class TestShutdownDomain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-lifecycle-")
        self.addCleanup(self.tmp.cleanup)
        self.fx = LifecycleFixture(Path(self.tmp.name) / "root")

    def test_stop_order_graph_catches_missing_edges_and_accepts_transitive_edges(self):
        # Missing flip-radio-shutdown edge on sendsigs and flip-android
        broken_graph = VALID_DEPEND_STOP.replace("sendsigs: flip-radio-shutdown bluetooth", "sendsigs: bluetooth")
        self.fx.write("etc/init.d/.depend.stop", broken_graph)
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertGreater(done.returncode, 0)
        self.assertEqual(items["stop-order-graph"][0], "FAIL")
        self.assertIn("sendsigs", items["stop-order-graph"][1])

        # Transitive edge: umountfs -> flip-android -> flip-radio-shutdown
        transitive = VALID_DEPEND_STOP.replace(
            "umountfs: networking umountnfs.sh flip-android flip-radio-shutdown hwclock.sh",
            "umountfs: networking umountnfs.sh flip-android hwclock.sh",
        )
        self.fx.write("etc/init.d/.depend.stop", transitive)
        done2 = self.fx.run()
        items2, _ = parse_check_lines(done2.stdout)
        self.assertEqual(items2["stop-order-graph"][0], "PASS")

        # Broken umountroot -> umountfs link
        no_umountroot = VALID_DEPEND_STOP.replace("umountroot: umountfs udev", "umountroot: udev")
        self.fx.write("etc/init.d/.depend.stop", no_umountroot)
        done3 = self.fx.run()
        items3, _ = parse_check_lines(done3.stdout)
        self.assertEqual(items3["stop-order-graph"][0], "FAIL")
        self.assertIn("umountroot", items3["stop-order-graph"][1])

    def test_stop_hook_links_and_wrapper_failures(self):
        self.fx.remove("etc/rc0.d/K01flip-radio-shutdown")
        self.fx.wrapper_ok = False
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["stop-hook-links"][0], "FAIL")
        self.assertIn("rc0.d", items["stop-hook-links"][1])
        self.assertEqual(items["provenance-wrappers"][0], "FAIL")

    def test_journal_modes_symlinks_rotation_fragments_and_action_mismatch(self):
        # Rotated .1 + current .log with a mid-line fragment and poweroff -> runlevel 0
        self.fx.write(
            "state/logs/shutdown-requests.log.1",
            "v1 time=1794900000 uptime=50.00 boot=%s action=poweroff runlevel=- chain=100:flip-ui/1:init\n" % BOOT_OLD,
            mode=0o600,
        )
        self.fx.write(
            "state/logs/shutdown-requests.log",
            (
                "v1 partial-fragment-from-interrupted-writer\n"
                "v1 time=1794910000 uptime=200.00 boot=%s action=poweroff runlevel=- chain=500:flip-batt-guard/1:init\n"
                "v1 time=1794910001 uptime=200.15 boot=%s action=stop runlevel=0 chain=520:flip-radio-shut/1:init\n"
            )
            % (BOOT_PREV, BOOT_PREV),
            mode=0o600,
        )
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["last-shutdown-record"][0], "PASS")
        self.assertIn("runlevel=0", items["last-shutdown-record"][1])
        self.assertIn("1 truncated fragment", items["last-shutdown-record"][1])

        # Mismatched action=poweroff with stop runlevel=6 must FAIL
        self.fx.write(
            "state/logs/shutdown-requests.log",
            (
                "v1 time=1794910000 uptime=200.00 boot=%s action=poweroff runlevel=- chain=500:flip-ui/1:init\n"
                "v1 time=1794910001 uptime=200.15 boot=%s action=stop runlevel=6 chain=520:flip-radio-shut/1:init\n"
            )
            % (BOOT_PREV, BOOT_PREV),
            mode=0o600,
        )
        mismatch = self.fx.run()
        m_items, _ = parse_check_lines(mismatch.stdout)
        self.assertEqual(m_items["last-shutdown-record"][0], "FAIL")
        self.assertIn("mismatches", m_items["last-shutdown-record"][1])

        # World-readable journal mode 0644 must FAIL
        os.chmod(self.fx.root / "state/logs/shutdown-requests.log", 0o644)
        bad_mode = self.fx.run()
        bm_items, _ = parse_check_lines(bad_mode.stdout)
        self.assertEqual(bm_items["last-shutdown-record"][0], "FAIL")
        self.assertIn("0600", bm_items["last-shutdown-record"][1])

        # Symlink at shutdown-requests.log must be refused
        self.fx.symlink("state/logs/shutdown-requests.log", "/etc/passwd")
        sym_run = self.fx.run()
        sym_items, _ = parse_check_lines(sym_run.stdout)
        self.assertEqual(sym_items["last-shutdown-record"][0], "FAIL")

    def test_request_without_stop_uptime_inversion_caller_and_stop_only(self):
        # Request without stop -> FAIL
        self.fx.write(
            "state/logs/shutdown-requests.log",
            "v1 time=1794910000 uptime=200.00 boot=%s action=reboot runlevel=- chain=500:sshd/1:init\n" % BOOT_PREV,
            mode=0o600,
        )
        r1, _ = parse_check_lines(self.fx.run().stdout)
        self.assertEqual(r1["last-shutdown-record"][0], "FAIL")

        # Stop uptime precedes request uptime -> FAIL
        self.fx.write(
            "state/logs/shutdown-requests.log",
            (
                "v1 time=1794910000 uptime=205.00 boot=%s action=reboot runlevel=- chain=500:sshd/1:init\n"
                "v1 time=1794910000 uptime=200.00 boot=%s action=stop runlevel=6 chain=520:flip-radio-shut/1:init\n"
            )
            % (BOOT_PREV, BOOT_PREV),
            mode=0o600,
        )
        r2, _ = parse_check_lines(self.fx.run().stdout)
        self.assertEqual(r2["last-shutdown-record"][0], "FAIL")

        # Unexpected stop caller -> FAIL
        self.fx.write(
            "state/logs/shutdown-requests.log",
            (
                "v1 time=1794910000 uptime=200.00 boot=%s action=reboot runlevel=- chain=500:sshd/1:init\n"
                "v1 time=1794910001 uptime=200.10 boot=%s action=stop runlevel=6 chain=520:rogue-caller/1:init\n"
            )
            % (BOOT_PREV, BOOT_PREV),
            mode=0o600,
        )
        r3, _ = parse_check_lines(self.fx.run().stdout)
        self.assertEqual(r3["last-shutdown-record"][0], "FAIL")

        # Stop-only (telinit/signal) -> INFO, and reboot2 -> INFO
        self.fx.write(
            "state/logs/shutdown-requests.log",
            "v1 time=1794910001 uptime=200.10 boot=%s action=stop runlevel=6 chain=520:flip-radio-shut/1:init\n" % BOOT_PREV,
            mode=0o600,
        )
        r4, _ = parse_check_lines(self.fx.run().stdout)
        self.assertEqual(r4["last-shutdown-record"][0], "INFO")

        self.fx.write(
            "state/logs/shutdown-requests.log",
            "v1 time=1794910001 uptime=200.10 boot=%s action=reboot2 runlevel=- chain=520:reboot2/1:init\n" % BOOT_PREV,
            mode=0o600,
        )
        r5, _ = parse_check_lines(self.fx.run().stdout)
        self.assertEqual(r5["last-shutdown-record"][0], "INFO")

    def test_symlink_parent_confinement_and_default_installer_status_invocation(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        planted = outside / "shutdown-requests.log"
        planted.write_text(
            (
                "v1 time=1794910000 uptime=912.10 boot=%s action=reboot runlevel=- chain=2100:sshd/1:init\n"
                "v1 time=1794910000 uptime=912.21 boot=%s action=stop runlevel=6 chain=2120:flip-radio-shut/1:init\n"
            )
            % (BOOT_PREV, BOOT_PREV),
            encoding="utf-8",
        )
        os.chmod(planted, 0o600)
        shutil.rmtree(self.fx.root / "state/logs")
        self.fx.symlink("state/logs", str(outside))
        # Also point /sys/power/state outside FLIP_ROOT
        self.fx.symlink("sys/power/state", "/etc/hostname")
        # Exercise default flip-power-provenance status path without FLIP_POWER_STATUS env
        self.fx.write(
            "usr/local/sbin/flip-power-provenance",
            "import sys\nsys.exit(0 if '--root' in sys.argv and 'status' in sys.argv else 1)\n",
            mode=0o755,
        )
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "FLIP_ROOT": str(self.fx.root),
            "FLIP_DMESG": "cat %s" % self.fx.dmesg_path,
            "FLIP_CLOCKS": "420.50 380.50",
        }
        done = subprocess.run([str(HOOK)], env=env, capture_output=True, text=True, timeout=10)
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["last-shutdown-record"][0], "FAIL")
        self.assertEqual(items["startup-state-log-retention"][0], "FAIL")
        self.assertEqual(items["suspend-kernel-interfaces"][0], "FAIL")
        self.assertEqual(items["provenance-wrappers"][0], "PASS")

    def test_radio_shutdown_log_cross_checks_provenance_ready_and_stages(self):
        # Missing 'shutdown provenance ready' despite recorded provenance stop -> FAIL
        self.fx.write(
            "var/log/flip-radio-shutdown.log",
            (
                "audio shutdown peer ready\n"
                "radio shutdown complete\n"
                "2026-11-17 12:55:06 +FLIPRADIO: shutdown results dereg=110 radio=0 modem=0\n"
                "2026-11-17 12:55:06 +FLIPRADIO: shutdown sequence complete\n"
            ),
            mode=0o600,
        )
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["radio-stop-before-services"][0], "FAIL")
        self.assertIn("provenance ready", items["radio-stop-before-services"][1])

        # Non-zero modem stage -> FAIL
        self.fx.write(
            "var/log/flip-radio-shutdown.log",
            (
                "shutdown provenance ready\n"
                "radio shutdown complete\n"
                "2026-11-17 12:55:06 +FLIPRADIO: shutdown results dereg=110 radio=0 modem=110\n"
                "2026-11-17 12:55:06 +FLIPRADIO: shutdown sequence complete\n"
            ),
            mode=0o600,
        )
        done2 = self.fx.run()
        items2, _ = parse_check_lines(done2.stdout)
        self.assertEqual(items2["radio-stop-before-services"][0], "FAIL")

    def test_unrecorded_boot_gap_catches_deadman_attempt_and_pstore_panic(self):
        # Deadman reboot newer than last provenance stop
        newer_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1794910600))
        self.fx.write("state/logs/deadman.log", "%s REBOOT: no host heartbeat for 2705s\n" % newer_ts)
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["unrecorded-boot-gap"][0], "FAIL")
        self.assertIn("deadman REBOOT", items["unrecorded-boot-gap"][1])

        # Pstore panic log
        self.fx.remove("state/logs/deadman.log")
        self.fx.write("state/logs/20261117-120000-1-console-ramoops", "Kernel panic - not syncing: Fatal exception\n")
        done2 = self.fx.run()
        items2, _ = parse_check_lines(done2.stdout)
        self.assertEqual(items2["unrecorded-boot-gap"][0], "FAIL")
        self.assertIn("panic", items2["unrecorded-boot-gap"][1])


class TestRootModeAndEarlyStartup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-lifecycle-")
        self.addCleanup(self.tmp.cleanup)
        self.fx = LifecycleFixture(Path(self.tmp.name) / "root")

    def test_golden_fallback_uncommitted_state_and_charger_boot_mode_fail(self):
        self.fx.write("run/flip-root", "golden\n")
        self.fx.write("run/flip-attempt", "4\n")
        # Committed marker present while /state/attempts left at 4
        self.fx.write("state/attempts", "4\n")
        # Bootloader charger mode 8 (KERNEL_POWER_OFF_CHARGING)
        self.fx.write("proc/device-tree/chosen/atag,boot", struct.pack("<III", 3, 0x41000802, 8))

        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["boot-root-selection"][0], "FAIL")
        self.assertIn("golden", items["boot-root-selection"][1])
        self.assertEqual(items["boot-commit-consistency"][0], "FAIL")
        self.assertEqual(items["boot-mode-tag"][0], "FAIL")
        self.assertIn("mode=8", items["boot-mode-tag"][1])

    def test_ext4_journal_recovery_and_ro_root_mount_fail(self):
        self.fx.dmesg_path.write_text(
            "[    2.490000] EXT4-fs (mmcblk0p43): recovery complete\n"
            "[    2.495000] EXT4-fs (mmcblk0p43): mounted filesystem with ordered data mode.\n",
            encoding="utf-8",
        )
        self.fx.write("proc/mounts", VALID_MOUNTS.replace("ext4 rw,relatime,noatime", "ext4 ro,relatime,noatime"))
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["previous-fs-unmount"][0], "FAIL")
        self.assertIn("recovery", items["previous-fs-unmount"][1])
        self.assertEqual(items["live-mounts-and-root-rw"][0], "FAIL")

    def test_early_startup_watchdog2_lingering_cpu_pin_and_prop_order(self):
        # Lingering watchdog-2 process (exe -> /run/flip-wd/busybox) after commit
        self.fx.add_proc(650, "sh", exe_target="/run/flip-wd/busybox")
        # CPU frequency pinned high while unplugged
        self.fx.write("sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq", "1495000\n")
        # Carrier-pack loaded BEFORE persist/props (wrong priority order)
        self.fx.write(
            "run/android-props",
            "flip.carrier.pack.loaded=1\nflip.persist.loaded=1\nvendor.service.nvram_init=Ready\n",
        )
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["startup-handoff-clean"][0], "FAIL")
        self.assertIn("watchdog-2", items["startup-handoff-clean"][1])
        self.assertEqual(items["startup-cpu-boot-votes"][0], "FAIL")
        self.assertEqual(items["startup-early-props"][0], "FAIL")

        # With USB online, transient 1495000 kHz boost is INFO rather than FAIL
        self.fx.write("sys/class/power_supply/usb/online", "1\n")
        done_usb = self.fx.run()
        usb_items, _ = parse_check_lines(done_usb.stdout)
        self.assertEqual(usb_items["startup-cpu-boot-votes"][0], "INFO")

    def test_stale_shutdown_marker_home_budget_and_state_log_retention_warning(self):
        self.fx.write("run/flip-radio-shutdown", "")
        self.fx.write("run/flip-ui/home-first-frame", "1652 29500\n")
        for idx in range(26):
            self.fx.write("state/logs/20261117-0000%02d-1-pmsg-ramoops-0" % idx, "log\n")
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["inittab-runlevel-policy"][0], "FAIL")
        self.assertIn("flip-radio-shutdown", items["inittab-runlevel-policy"][1])
        self.assertEqual(items["startup-handoff-clean"][0], "FAIL")
        self.assertIn("29500 ms", items["startup-handoff-clean"][1])
        self.assertEqual(items["startup-state-log-retention"][0], "INFO")
        self.assertIn("30", items["startup-state-log-retention"][1])


class TestSuspendAndTransitions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-lifecycle-")
        self.addCleanup(self.tmp.cleanup)
        self.fx = LifecycleFixture(Path(self.tmp.name) / "root")

    def test_blocking_wakeup_count_times_out_cleanly_without_hanging(self):
        fifo = self.fx.root / "sys/power/wakeup_count"
        fifo.unlink()
        os.mkfifo(fifo)
        stop_event = threading.Event()

        def hold_fifo_open():
            fd = os.open(str(fifo), os.O_RDWR | os.O_NONBLOCK)
            try:
                stop_event.wait(3.0)
            finally:
                os.close(fd)

        holder = threading.Thread(target=hold_fifo_open, daemon=True)
        holder.start()
        try:
            self.fx.write("sys/power/wake_lock", "flip-development\n")
            start = time.monotonic()
            done = self.fx.run(extra_env={"FLIP_WAKEUP_TIMEOUT_MS": "120"}, timeout=4)
            elapsed = time.monotonic() - start
        finally:
            stop_event.set()
            holder.join(timeout=1)

        self.assertLess(elapsed, 2.0)
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["suspend-kernel-interfaces"][0], "PASS")
        # Dark + unplugged + autosuspend + active flip-development wakelock -> FAIL
        self.assertEqual(items["suspend-blockers"][0], "FAIL")
        self.assertIn("flip-development", items["suspend-blockers"][1])
        self.assertIn("wakeup_count=blocked", items["suspend-blockers"][1])

    def test_compare_suspend_verifies_entry_residency_and_catches_regressions(self):
        # Take 'before' snapshot
        self.fx.write("sys/power/suspend_stats/success", "2\n")
        self.fx.write("sys/power/suspend_stats/fail", "0\n")
        self.fx.write("proc/uptime", "400.00 700.00\n")
        before_path = Path(self.tmp.name) / "before-suspend.json"
        before_run = self.fx.run(["snapshot"], clocks="400.00 390.00")
        self.assertEqual(before_run.returncode, 0)
        before_path.write_text(before_run.stdout, encoding="utf-8")

        # Advance by 600s boottime with only 12s monotonic awake -> 588s deep suspend
        self.fx.write("sys/power/suspend_stats/success", "6\n")
        self.fx.write("proc/uptime", "1000.00 1850.00\n")
        self.fx.write("sys/devices/platform/pmic-keys/power/wakeup_count", "5\n")
        self.fx.add_proc(1652, "flip-ui", voluntary=468, nonvoluntary=12)
        after_path = Path(self.tmp.name) / "after-suspend.json"
        after_run = self.fx.run(["snapshot"], clocks="1000.00 402.00")
        self.assertEqual(after_run.returncode, 0)
        after_path.write_text(after_run.stdout, encoding="utf-8")

        cmp_ok = self.fx.run(["compare-suspend", str(before_path), str(after_path)])
        self.assertEqual(cmp_ok.returncode, 0, cmp_ok.stdout)
        c_items, _ = parse_check_lines(cmp_ok.stdout)
        self.assertEqual(c_items["suspend-entered"][0], "PASS")
        self.assertEqual(c_items["suspend-clock-residency"][0], "PASS")
        self.assertIn("588.00s", c_items["suspend-clock-residency"][1])
        self.assertIn("pmic-keys+1", c_items["resume-ui-and-wake-sources"][1])
        self.assertIn("flip-ui_csw=+18", c_items["resume-ui-and-wake-sources"][1])

        # Regression: monotonic advanced by 600s too (0s real suspend) and rild PID changed
        bad_after = json.loads(after_run.stdout)
        bad_after["monotonic_s"] = 990.00
        bad_after["radio"]["rild_pid"] = 9999
        bad_path = Path(self.tmp.name) / "bad-suspend.json"
        bad_path.write_text(json.dumps(bad_after), encoding="utf-8")
        cmp_bad = self.fx.run(["compare-suspend", str(before_path), str(bad_path)])
        self.assertGreater(cmp_bad.returncode, 0)
        b_items, _ = parse_check_lines(cmp_bad.stdout)
        self.assertEqual(b_items["suspend-clock-residency"][0], "FAIL")
        self.assertEqual(b_items["resume-clean-radio"][0], "FAIL")

    def test_compare_reboot_proves_exact_prior_boot_and_catches_unrecorded_reset(self):
        # Boot 1 snapshot (BOOT_CURR)
        b1_path = Path(self.tmp.name) / "boot1.json"
        b1_run = self.fx.run(["snapshot"])
        self.assertEqual(b1_run.returncode, 0)
        b1_path.write_text(b1_run.stdout, encoding="utf-8")

        # Boot 2 snapshot where Boot 1 died by power cut (journal still only has BOOT_PREV!)
        boot2_id = "99999999-8888-4777-8666-555555555555"
        self.fx.write("proc/sys/kernel/random/boot_id", boot2_id + "\n")
        b2_unclean_path = Path(self.tmp.name) / "boot2-unclean.json"
        b2_unclean_path.write_text(self.fx.run(["snapshot"]).stdout, encoding="utf-8")

        unclean_cmp = self.fx.run(["compare-reboot", "--expect-runlevel", "6", str(b1_path), str(b2_unclean_path)])
        self.assertGreater(unclean_cmp.returncode, 0)
        u_items, _ = parse_check_lines(unclean_cmp.stdout)
        self.assertEqual(u_items["exact-prior-boot-provenance"][0], "FAIL")

        # Now record BOOT_CURR's clean runlevel-6 stop -> PASS
        self.fx.write(
            "state/logs/shutdown-requests.log",
            (
                "v1 time=1794920000 uptime=400.10 boot=%s action=reboot runlevel=- chain=3000:flip-ui/1:init\n"
                "v1 time=1794920000 uptime=400.22 boot=%s action=stop runlevel=6 chain=3010:flip-radio-shut/1:init\n"
            )
            % (BOOT_CURR, BOOT_CURR),
            mode=0o600,
        )
        b2_clean_path = Path(self.tmp.name) / "boot2-clean.json"
        b2_clean_path.write_text(self.fx.run(["snapshot"]).stdout, encoding="utf-8")
        clean_cmp = self.fx.run(["compare-reboot", "--expect-runlevel", "6", str(b1_path), str(b2_clean_path)])
        self.assertEqual(clean_cmp.returncode, 0, clean_cmp.stdout)

        # USB-attached poweroff landing in charger boot_mode=8 must FAIL compare-reboot
        b2_charger = json.loads(b2_clean_path.read_text(encoding="utf-8"))
        b2_charger["root"]["boot_mode"] = 8
        b2_charger["root"]["boot_mode_name"] = "kpoc-charger"
        b2_charger_path = Path(self.tmp.name) / "boot2-charger.json"
        b2_charger_path.write_text(json.dumps(b2_charger), encoding="utf-8")
        chg_cmp = self.fx.run(["compare-reboot", "--expect-runlevel", "6", str(b1_path), str(b2_charger_path)])
        self.assertGreater(chg_cmp.returncode, 0)
        chg_items, _ = parse_check_lines(chg_cmp.stdout)
        self.assertEqual(chg_items["next-boot-root-and-mode"][0], "FAIL")
        self.assertIn("boot_mode=8", chg_items["next-boot-root-and-mode"][1])

    def test_suspend_daemon_down_and_suspend_stats_failure_reported(self):
        self.fx.remove("proc/1039")
        self.fx.write("sys/power/suspend_stats/fail", "2\n")
        self.fx.write("sys/power/suspend_stats/last_failed_step", "dpm_suspend\n")
        self.fx.write("sys/power/suspend_stats/last_failed_dev", "musb-hdrc\n")
        self.fx.write("sys/power/suspend_stats/last_failed_errno", "-16\n")
        done = self.fx.run()
        items, _ = parse_check_lines(done.stdout)
        self.assertEqual(items["suspend-daemon-and-gate"][0], "FAIL")
        self.assertEqual(items["suspend-residency"][0], "FAIL")
        self.assertIn("musb-hdrc", items["suspend-residency"][1])


if __name__ == "__main__":
    unittest.main()
