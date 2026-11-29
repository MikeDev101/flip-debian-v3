"""Host tests for the SILENT regression checks in checks/ (fixture trees, a pretend radio backend; no phone).
For every check: a healthy phone passes, every item can fail on its own, and a missing file or tool never reads as
PASS.      python3 -I tools/acceptance/regress/test_regress_checks.py"""
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CHECKS = HERE / "checks"
KERNEL_CONF = HERE.parents[2] / "build/rootfs-overlay/etc/sysctl.d"
BOOT = "11111111-2222-4333-8444-555555555555"
OLD_BOOT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
OLDER_BOOT = "99999999-8888-4777-8666-555555555555"
SECRET = "5550100"                                       # a synthetic identity-like string the radio may answer with
PROCESSES = ["flip-ui", "android-shim", "nvram_daemon", "fuelgauged", "flip-batt-guard", "thermalloadalgo", "flip-rild",
             "flip-ims-watch", "volte_md_status", "volte_imsm_93", "volte_stack", "volte_ua", "volte_imcb", "ccci_fsd",
             "gsm0710muxd", "thermal"]
# /proc/net/unix with the RIL's listener on its OEM socket (inode 4242, fd 9 of flip-rild, pid 107) and a connection it
# accepted there (inode 4243, its fd 10: stock keeps the thermal client's until the next one)
NET_UNIX = ("Num       RefCount Protocol Flags    Type St Inode Path\n"
            "00000000: 00000002 00000000 00010000 0001 01 4242 /dev/socket/rild-oem\n"
            "00000000: 00000002 00000000 00000000 0001 03 4243 /dev/socket/rild-oem\n"      # a client it accepted
            "00000000: 00000002 00000000 00010000 0001 01 4300 /dev/socket/property_service\n")
MOUNTS = """rootfs / rootfs rw 0 0
/dev/root / ext4 rw,noatime 0 0
proc /proc proc rw 0 0
tmpfs /tmp tmpfs rw,nosuid,size=65536k 0 0
/dev/mmcblk0p40 /state ext4 rw,noatime,data=journal 0 0
/dev/block/by-name/nvdata /mnt/vendor/nvdata ext4 rw,nosuid,nodev,noatime 0 0
/dev/block/by-name/nvcfg /mnt/vendor/nvcfg ext4 rw,nosuid,nodev,noatime 0 0
/dev/block/by-name/protect1 /mnt/vendor/protect_f ext4 rw,nosuid,nodev,noatime 0 0
/dev/block/by-name/protect2 /mnt/vendor/protect_s ext4 rw,nosuid,nodev,noatime 0 0
/dev/block/by-name/persist /mnt/vendor/persist ext4 rw,nosuid,nodev,noatime 0 0
"""
UEVENT = {"NAME": "battery", "STATUS": "Discharging", "PRESENT": "1", "CAPACITY": "87", "VOLTAGE_NOW": "3912000", "TEMP": "251"}
GUARD = {"valid": True, "present": 1, "capacity": 87, "voltage_uv": 3912000, "temperature_dC": 251, "charging": False,
         "low_samples": 0, "reason": "normal", "shutdown_requested": False, "discharge_cutoff_uv": 3400000, "charge_cutoff_uv": 3200000}


def record(boot, action, runlevel, chain, time=1763400000):
    return "v1 time=%d uptime=100.00 boot=%s action=%s runlevel=%s chain=%s\n" % (time, boot, action, runlevel, chain)


CLEAN_JOURNAL = (record(OLD_BOOT, "reboot", "-", "812:flip-ui/1:init")
                 + record(OLD_BOOT, "stop", "6", "990:flip-radio-shut/980:startpar/970:rc/1:init"))
JPEG = b"\xff\xd8\xff\xe0\x00\x02\xff\xd9"
MMS_ID = "0123456789abcdef0123456789abcdef"
MMS_PART = "/var/lib/flip/mms/%s/part-00.jpg" % MMS_ID


def sqlite_bytes(script):
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(script)
        return db.serialize()
    finally:
        db.close()


MESSAGES_DB = sqlite_bytes("""
    CREATE TABLE messages (id TEXT PRIMARY KEY, direction TEXT, peer TEXT, created REAL, body TEXT, status TEXT, kind TEXT);
    CREATE TABLE message_notification_outbox(message TEXT PRIMARY KEY);
    CREATE TABLE raw_pdus (id TEXT PRIMARY KEY, hex TEXT, received REAL, kind TEXT, message TEXT);
    CREATE TABLE parts (message TEXT, sequence INTEGER, total INTEGER, reference INTEGER, alphabet TEXT, payload BLOB, received REAL, PRIMARY KEY(message, sequence));
    CREATE TABLE outbound (message TEXT, sequence INTEGER, reference INTEGER, peer TEXT, created REAL, status INTEGER, PRIMARY KEY(message, sequence));
    CREATE TABLE mms (message TEXT PRIMARY KEY, direction TEXT, transaction_id TEXT, mms_message_id TEXT, sender TEXT, recipients TEXT, subject TEXT, message_class TEXT, size INTEGER, expiry REAL, state TEXT, response TEXT, updated REAL);
    CREATE TABLE mms_parts (message TEXT, sequence INTEGER, content_type TEXT, name TEXT, content_id TEXT, charset INTEGER, path TEXT, size INTEGER, sha256 TEXT, PRIMARY KEY(message, sequence));
    INSERT INTO messages VALUES ('m1', 'incoming', '+1%s', 1763400000.0, 'Private body %s', 'Read', 'sms');
    INSERT INTO messages VALUES ('%s', 'incoming', '+1%s', 1763400001.0, 'Private MMS %s', 'Received', 'mms');
    INSERT INTO mms_parts VALUES ('%s', 0, 'image/jpeg', 'Photo.jpg', NULL, NULL, '%s', %d, '00');
""" % (SECRET, SECRET, MMS_ID, SECRET, SECRET, MMS_ID, MMS_PART, len(JPEG)))
CALLS_DB = sqlite_bytes("""
    CREATE TABLE calls (id TEXT PRIMARY KEY, boot TEXT, channel INTEGER, direction TEXT, peer TEXT, started REAL, connected REAL, ended REAL, status TEXT, unread INTEGER DEFAULT 0);
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
    INSERT INTO calls VALUES ('c1', '%s', 1, 'incoming', '+1%s', 1763400000.0, 1763400002.0, 1763400010.0, 'Received', 0);
""" % (BOOT, SECRET))


class Backend(threading.Thread):
    """A pretend flip-rild socket: answers each command from a table (missing = closes without a reply)."""
    def __init__(self, path, answers):
        super().__init__(daemon=True)
        self.answers = answers
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path)); self.server.listen(8); self.server.settimeout(0.2)
        self.stopping = False; self.asked = []

    def run(self):
        while not self.stopping:
            try:
                connection, _ = self.server.accept()
            except OSError:
                continue
            with connection:
                data = b""
                while not data.endswith(b"\n"):
                    block = connection.recv(256)
                    if not block:
                        break
                    data += block
                command = data.decode().strip(); self.asked.append(command)
                reply = self.answers.get(command)
                if reply is not None:
                    connection.sendall(reply.encode())

    def stop(self):
        self.stopping = True; self.join(2); self.server.close()


class Phone:
    """A fixture tree of a healthy phone, as the checks read it."""
    def __init__(self, root):
        self.root = root
        self.bin = root / "stub-bin"; self.bin.mkdir()
        for pid, name in enumerate(PROCESSES, start=101):
            self.write("proc/%d/comm" % pid, name + "\n")
        self.write("proc/1/comm", "init\n")
        self.write("proc/mounts", MOUNTS)
        self.write("proc/meminfo", "MemTotal:        1000000 kB\nMemFree:          500000 kB\nMemAvailable:     905000 kB\n")
        self.write("proc/uptime", "600.25 1100.50\n")
        self.write("proc/sys/kernel/random/boot_id", BOOT + "\n")
        self.write("vendor/bin/fuelgauged", "", 0o755)
        self.write("run/flip-thermal-policy.ready", "")
        self.write("run/flip-committed", "")
        self.write("run/android-props", "ro.hardware=mt6739\nvendor.service.nvram_init=Ready\nflip.socket.rild-oem=passed\n")
        self.write("run/flip-device/display", "1\n"); self.write("run/flip-device/charge", "0\n")
        self.write("run/flip-battery-guard.status", json.dumps(GUARD, separators=(",", ":")) + "\n")
        self.write("run/flip-ui/home-first-frame", "101 13291\n")
        self.write("run/flip-radio-first-ready", "107 18420\n", 0o644)
        # the radio's event log: registration, then a quiet hour with two real changes
        self.write("run/flip-modem.events", "".join(f"{1795200000 + at} +FLIPDEVICE: slot=4 value={n} error=0\n"
                                                     for n, at in enumerate((5, 6, 9, 14, 1900, 3600), 1)), 0o600)
        self.write("run/flip-modem.sock.status", "107 1 1 7 20 4\n")
        # the RIL's OEM socket as native init gives it (radio:system 660: this user's ids stand for them here)
        (root / "dev/socket").mkdir(parents=True)
        with socket.socket(socket.AF_UNIX) as oem:
            oem.bind(str(root / "dev/socket/rild-oem"))
        os.chmod(root / "dev/socket/rild-oem", 0o660)
        self.write("proc/net/unix", NET_UNIX)
        (root / "proc/107/fd").mkdir(); os.symlink("socket:[4242]", root / "proc/107/fd/9")
        os.symlink("socket:[4243]", root / "proc/107/fd/10")
        self.write("vendor/bin/thermal", "", 0o755)
        self.write("etc/flip/autostart-modem", ""); self.write("etc/flip/brightness", "120\n", 0o600)
        # as the manifest makes it (root:flip-ui 3775); here the fixture's owner stands for root (FLIP_FIXTURE_ROOT_UID)
        # and flip-ui is this user's own group
        self.write("etc/group", "root:x:0:\nflip-ui:x:%d:\n" % os.getgid())
        (root / "etc/flip").chmod(0o3775)
        self.write("etc/timezone", "America/New_York\n")
        # runlevel 4 is power-off charging: flip-charger, no GUI, only the charging services (as configure-rootfs makes it)
        self.write("etc/inittab", "id:2:initdefault:\nFT:235:respawn:/usr/local/bin/flip-session\n"
                   "CH:4:respawn:/usr/local/sbin/flip-charger\n")
        for link in ("S01flip-android", "S01ssh", "S02flip-nvram", "S02flip-thermal", "S03flip-battery", "S06flip-bootok"):
            os.makedirs(root / "etc/rc4.d", exist_ok=True); os.symlink("../init.d/" + link[3:], root / "etc/rc4.d" / link)
        os.symlink("/usr/share/zoneinfo/America/New_York", root / "etc/localtime")
        self.write("sys/class/leds/lcd-backlight/brightness", "120\n"); self.write("sys/class/leds/subbacklight/brightness", "0\n")
        self.uevent(**UEVENT)
        self.write("sys/class/power_supply/battery/capacity", "87\n"); self.write("sys/class/power_supply/battery/status", "Discharging\n")
        self.write("sys/class/rtc/rtc0/since_epoch", "1763400000\n")
        self.write("sys/kernel/ccci/boot", "md1:4\n")
        self.write("usr/local/sbin/flip-nitz", "", 0o755)
        (root / "state/logs").mkdir(parents=True)
        self.write("state/logs/shutdown-requests.log", CLEAN_JOURNAL, 0o600)
        self.write("var/log/flip-radio-shutdown.log", "radio shutdown complete\n+FLIPRADIO: shutdown results dereg=110 radio=0 modem=0\n")
        (root / "var/lib/flip/persist").mkdir(parents=True, mode=0o700); os.chmod(root / "var/lib/flip/persist", 0o700)
        self.write("var/lib/flip/persist/props", "persist.example=1\n", 0o600)
        (root / "var/lib/flip/regress").mkdir()
        self.write("etc/wpa_supplicant/wpa_supplicant-wlan0.conf", "network={\n}\n", 0o600)
        self.stub("dmesg", "echo '[    1.000000] Booting Linux'; echo '[   12.000000] flip-session: started'")
        self.stub("power-status", "echo 'request wrappers installed'; exit 0")
        self.stub("date", '[ "$1" = +%Y ] && echo 2026 || echo 1763400001')
        # sshd as build/provision-rootfs-access.py leaves it: the policy per kind of connection is a file of the tree
        self.stub("sshd", 'case "$3" in *,addr=172.16.42.*,laddr=172.16.42.1,*) f=usb ;; *,addr=172.16.42.*) f=spoofed ;; '
                          '*) f=other ;; esac; set -- $(cat "$FLIP_ROOT/sshd-policy/$f") || exit 1; '
                          'printf "port 22\\nkbdinteractiveauthentication %s\\npermitrootlogin %s\\npubkeyauthentication yes\\n'
                          'passwordauthentication %s\\n" "$3" "$1" "$2"')
        self.sshd(usb="prohibit-password no no", spoofed="no no no", other="no no no")
        self.write("etc/shadow", "root:!:20400:0:99999:7:::\ndaemon:*:20400:0:99999:7:::\n", 0o640)
        self.write("usr/share/flip/stock-identities", (HERE.parents[2] / "build/rootfs-overlay/usr/share/flip/stock-identities").read_text())
        self.write("usr/share/flip/our-identities", (HERE.parents[2] / "build/rootfs-overlay/usr/share/flip/our-identities").read_text())
        self.write("usr/share/flip/extra-groups", (HERE.parents[2] / "build/rootfs-overlay/usr/share/flip/extra-groups").read_text())
        # /run as build/initramfs/init mounts it, root:flip-run 1775: this fixture's owner stands for root and its group
        # for flip-run (our-ids names it with this group's number; the real one is written below it, unread)
        self.write("usr/share/flip/our-ids", "flip-run\t%d\tgroup\n" % os.getgid()
                   + (HERE.parents[2] / "build/rootfs-overlay/usr/share/flip/our-ids").read_text())
        (root / "run").chmod(0o1775)
        self.write("run/flip/stock-owners", "applied 300 absent 173 refused 1 failed 0\n")
        for ipt in ("iptables-legacy", "ip6tables-legacy"):            # flip-firewall's rules present unless "<name>.off"
            self.stub(ipt, '[ ! -e "$FLIP_ROOT/%s.off" ]' % ipt)
        self.env = dict(PATH="%s:/usr/bin:/bin" % self.bin, FLIP_ROOT=str(root), PYTHONDONTWRITEBYTECODE="1",
                        FLIP_FIXTURE_ROOT_UID=str(os.getuid()),         # this fixture's owner stands for root
                        FLIP_FIXTURE_RADIO_UID=str(os.getuid()), FLIP_FIXTURE_SYSTEM_GID=str(os.getgid()),   # and radio, system
                        FLIP_DMESG=str(self.bin / "dmesg"), FLIP_POWER_STATUS=str(self.bin / "power-status"),
                        FLIP_DATE=str(self.bin / "date"), FLIP_SSHD=str(self.bin / "sshd"),
                        FLIP_IPTABLES=str(self.bin / "iptables-legacy"), FLIP_IP6TABLES=str(self.bin / "ip6tables-legacy"), FLIP_FB0="/dev/null", FLIP_FB1="/dev/null",
                        FLIP_BINDER="/dev/null", FLIP_HWBINDER="/dev/null", FLIP_VNDBINDER="/dev/null")
        for exe in ("usr/local/sbin/flip-camera", "usr/local/sbin/flip-media", "usr/local/bin/flip-ffmpeg",
                    "usr/local/sbin/flip-contacts", "usr/local/sbin/flip-message", "usr/local/sbin/flip-mms",
                    "usr/local/sbin/flip-call-log", "vendor/bin/wmt_loader",
                    "vendor/bin/hw/android.hardware.graphics.allocator@4.0-service-mediatek",
                    "vendor/bin/hw/vendor.mediatek.hardware.mtkpower@1.0-service"):
            self.write(exe, "stub\n", 0o755)
        for lib in ("usr/local/lib/flip/flip_atomic.py", "usr/local/lib/flip/libflip-atomic.so",
                    "usr/local/lib/flip/libflip-camera-probe.so", "usr/local/lib/flip/libflip-hwservice.so",
                    "vendor/lib/hw/android.hardware.camera.provider@2.6-impl-mediatek.so",
                    "system/lib/libpropshim.so", "apex/com.android.vndk.current/lib/libutils.so",
                    "apex/com.android.tzdata/etc/tz/tzdata"):
            self.write(lib, "stub\n", 0o644)
        self.write("proc/130/comm", "hwservicemanage\n"); self.write("proc/130/cmdline", "/system/bin/hwservicemanager\0")
        self.write("proc/130/maps", "b6f00000-b6f01000 r-xp 00000000 00:00 0 /usr/local/lib/flip/libflip-hwservice.so\n")
        self.write("proc/131/comm", "vndservicemanag\n"); self.write("proc/131/cmdline", "/vendor/bin/vndservicemanager\0")
        self.write("run/flip-camera.lock", "", 0o600)
        for rel in ("var/lib/flip/media", "var/lib/flip/media/Pictures", "var/lib/flip/media/Videos",
                    "var/lib/flip/media/Music", "var/lib/flip/media/Recordings", "var/lib/flip/media/Downloads",
                    "var/lib/flip/media/DCIM", "var/lib/flip/media/DCIM/Camera", "var/lib/flip/messages",
                    "var/lib/flip/mms", "var/lib/flip/mms/" + MMS_ID):
            (root / rel).mkdir(parents=True, exist_ok=True); os.chmod(root / rel, 0o700)
        self.write_bytes("var/lib/flip/media/DCIM/Camera/Photo_%s.jpg" % SECRET, JPEG, 0o600)
        self.write("var/lib/flip/contacts", "FLIPCONTACTS 1\nN 2\nC 1\t1\tAlice Example\t\t\tm:+1%s\nS 2\t1\t0\n" % SECRET, 0o600)
        self.write_bytes("var/lib/flip/messages.sqlite", MESSAGES_DB, 0o600)
        self.write("var/lib/flip/messages/1763400000-100-0.pdu", "0791%s0\n" % SECRET, 0o600)
        self.write_bytes("var/lib/flip/mms/%s/part-00.jpg" % MMS_ID, JPEG, 0o600)
        self.write_bytes("var/lib/flip/calls.sqlite", CALLS_DB, 0o600)
        self.write("var/lib/flip/wallpaper", "0\n", 0o600)
        # the stock kernel settings, the real files, as the running kernel reports them
        self.kernel = {}
        for conf in sorted(KERNEL_CONF.glob("6[01]-android-*.conf")):
            self.write("etc/sysctl.d/" + conf.name, conf.read_text())
            for line in conf.read_text().splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    key, value = (part.strip() for part in line.split("=", 1))
                    self.kernel[key] = value
                    self.sysctl(key, value.replace(" ", "\t"))       # /proc/sys separates numbers with tabs
        link_protection = KERNEL_CONF / "10-debian-link-protection.conf"
        if link_protection.exists():            # as the glob above: a partial copy of the tree has none (KernelSettings
            self.write("etc/sysctl.d/" + link_protection.name, link_protection.read_text())   # then fails healthy)
        self.sysctl("fs.protected_symlinks", "1"); self.sysctl("fs.protected_hardlinks", "1")

    def sshd(self, **policies):
        for kind, policy in policies.items():
            self.write("sshd-policy/" + kind, policy + "\n")

    def sysctl(self, key, value):
        self.write("proc/sys/" + key.replace(".", "/"), value + "\n")

    def write(self, relative, text, mode=None):
        path = self.root / relative; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text)
        if mode is not None:
            os.chmod(path, mode)

    def write_bytes(self, relative, data, mode=None):
        path = self.root / relative; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
        if mode is not None:
            os.chmod(path, mode)

    def remove(self, relative):
        path = self.root / relative
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()

    def stub(self, name, body):
        self.write(str(self.bin.relative_to(self.root) / name), "#!/bin/sh\n" + body + "\n", 0o755)

    def uevent(self, **fields):
        self.write("sys/class/power_supply/battery/uevent", "".join("POWER_SUPPLY_%s=%s\n" % kv for kv in fields.items()))

    def kill(self, name):
        for comm in (self.root / "proc").glob("[0-9]*/comm"):
            if comm.read_text().strip() == name:
                shutil.rmtree(comm.parent)


def parse(stdout):
    items = {}
    for line in stdout.splitlines():
        parts = line.split(None, 2)
        assert len(parts) >= 2 and parts[0] in ("PASS", "FAIL", "INFO", "TODO"), "not a result line: %r" % line
        assert parts[1] not in items, "item reported twice: %s" % parts[1]
        items[parts[1]] = (parts[0], parts[2] if len(parts) > 2 else "")
    return items


class CheckTest(unittest.TestCase):
    CHECK = None
    HEALTHY = {}

    def setUp(self):
        # A Unix socket path is limited to 107 bytes: a long TMPDIR would make the pretend backend impossible.
        short = None if len(tempfile.gettempdir()) <= 40 else "/tmp"
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-regress-", dir=short); self.addCleanup(self.tmp.cleanup)
        self.phone = Phone(Path(self.tmp.name))

    def run_check(self, **env):
        environment = dict(self.phone.env, **env)
        done = subprocess.run([str(CHECKS / self.CHECK)], env=environment, capture_output=True, text=True, timeout=30)
        self.assertNotIn(SECRET, done.stdout + done.stderr)
        items = parse(done.stdout)
        fails = sum(1 for status, _ in items.values() if status == "FAIL")
        self.assertEqual(done.returncode, fails, "exit status is not the FAIL count:\n" + done.stdout)
        self.last = done.stdout
        return items

    def status(self, **env):
        return {item: value[0] for item, value in self.run_check(**env).items()}

    def expect(self, changes, **env):
        """Run, and assert every item is as on a healthy phone except the ones named."""
        want = dict(self.HEALTHY, **changes)
        self.assertEqual(self.status(**env), want, self.last)

    def broken(self, **env):
        """The check stops without any result line (the runner records BROKEN)."""
        done = subprocess.run([str(CHECKS / self.CHECK)], env=dict(self.phone.env, **env), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout, ""); self.assertNotEqual(done.returncode, 0)

    def toolbox_without(self, missing):
        """A PATH holding the usual tools except one."""
        box = self.phone.root / "toolbox"; box.mkdir(exist_ok=True)
        for tool in ("awk", "sed", "grep", "tr", "tail", "cut", "cat", "stat", "df", "readlink", "dmesg", "python3", "env"):
            found = shutil.which(tool)
            if found and tool != missing and not (box / tool).exists():
                os.symlink(found, box / tool)
        return str(box)


class Runner(CheckTest):
    CHECK = "10-runner.silent"
    HEALTHY = {"python": "PASS", "shell-tools": "PASS", "state-dir": "PASS"}

    def test_healthy(self):
        self.expect({})

    def test_python(self):
        self.expect({"python": "FAIL"}, FLIP_PYTHON="/nonexistent/python3")
        self.phone.stub("oldpy", "echo 3.5")
        self.expect({"python": "FAIL"}, FLIP_PYTHON=str(self.phone.bin / "oldpy"))

    def test_shell_tools(self):
        self.expect({"shell-tools": "FAIL"}, PATH=self.toolbox_without("dmesg"))
        self.assertIn("missing: dmesg", self.last)

    def test_state_dir(self):
        self.phone.remove("var/lib/flip/regress")
        self.expect({"state-dir": "FAIL"})


class KernelSettings(CheckTest):
    """38-kernel.silent: the installed stock kernel settings read back from /proc/sys."""
    CHECK = "38-kernel.silent"
    HEALTHY = {"kernel-settings": "PASS", "link-protection": "PASS"}

    def set(self, key, value):
        self.phone.sysctl(key, value)

    def test_link_protection_off_or_not_installed_fails(self):
        for key in ("fs.protected_symlinks", "fs.protected_hardlinks"):
            with self.subTest(key=key):
                self.set(key, "0")
                self.expect({"link-protection": "FAIL"}); self.assertIn(key + "=0", self.last)
                self.set(key, "1")
        self.phone.remove("proc/sys/fs/protected_symlinks")
        self.expect({"link-protection": "FAIL"}); self.assertIn("fs.protected_symlinks=(unreadable)", self.last)
        self.set("fs.protected_symlinks", "1")
        self.phone.remove("etc/sysctl.d/10-debian-link-protection.conf")
        self.expect({"link-protection": "FAIL"}); self.assertIn("not installed", self.last)

    def test_healthy(self):
        self.assertGreater(len(self.phone.kernel), 20)            # the real files, not an empty fixture
        self.expect({})
        self.assertIn("%d settings" % len(self.phone.kernel), self.last)

    def test_each_wrong_or_missing_setting_fails(self):
        self.set("kernel.sysrq", "1")
        self.expect({"kernel-settings": "FAIL"}); self.assertIn("kernel.sysrq=1 (stock 0)", self.last)
        self.set("kernel.sysrq", "0"); self.phone.remove("proc/sys/vm/swappiness")
        self.expect({"kernel-settings": "FAIL"}); self.assertIn("vm.swappiness=(unreadable)", self.last)

    def test_the_kernel_may_lower_the_perf_rate_never_raise_it(self):
        self.set("kernel.perf_event_max_sample_rate", "39300")
        self.expect({})
        self.set("kernel.perf_event_max_sample_rate", "200000")
        self.expect({"kernel-settings": "FAIL"})

    def test_not_installed_fails(self):
        for conf in KERNEL_CONF.glob("6[01]-android-*.conf"):
            self.phone.remove("etc/sysctl.d/" + conf.name)
        self.expect({"kernel-settings": "FAIL"})


class Services(CheckTest):
    CHECK = "15-services.silent"
    HEALTHY = {"gui": "PASS", "property-service": "PASS", "calibration": "PASS", "fuel-gauge": "PASS", "battery-guard": "PASS",
               "thermal": "PASS", "thermal-policy": "PASS", "boot-committed": "PASS", "radio-backend": "PASS",
               "ims-supervisor": "PASS", "ims-daemons": "PASS", "modem-daemons": "PASS", "radio-recovery": "PASS",
               "gui-exits": "PASS", "service-restarts": "PASS", "charging-runlevel": "PASS", "rild-oem": "PASS",
               "modem-thermal": "PASS"}

    def test_healthy(self):
        self.expect({})

    def test_charging_runlevel(self):
        """Runlevel 4 (power-off charging) runs flip-charger and none of the radio, Bluetooth, hotspot, TEE or GUI."""
        for link in ("S04flip-radio", "S02bluetooth", "S01flip-hotspot", "S03flip-tee", "S05flip-mobile-data"):
            with self.subTest(link=link):
                self.setUp(); os.symlink("../init.d/x", self.phone.root / "etc/rc4.d" / link)
                self.expect({"charging-runlevel": "FAIL"}); self.assertIn(link[3:], self.last)
        for inittab in ("FT:2345:respawn:/usr/local/bin/flip-session\nCH:4:respawn:/usr/local/sbin/flip-charger\n",
                        "FT:235:respawn:/usr/local/bin/flip-session\n"):
            with self.subTest(inittab=inittab):
                self.setUp(); self.phone.write("etc/inittab", inittab)
                self.expect({"charging-runlevel": "FAIL"})

    def test_service_restarts(self):
        """android-shim's counts (the last value per service) and the IMS supervisor's list of exits."""
        props = (self.phone.root / "run/android-props").read_text()
        self.phone.write("run/android-props", props + "flip.svc_crashes.vendor.gsm0710muxd=1\nflip.svc_crashes.vendor.gsm0710muxd=2\n")
        self.expect({"service-restarts": "INFO"}); self.assertIn("vendor.gsm0710muxd x2", self.last)
        self.phone.write("run/flip-ims/exits", "volte_ua\nvolte_ua\nvolte_ua\n")
        self.expect({"service-restarts": "FAIL"}); self.assertIn("volte_ua x3", self.last)
        self.phone.write("run/android-props", props); self.phone.remove("run/flip-ims/exits")
        self.expect({})

    def test_each_service_missing_fails(self):
        for item, name in (("gui", "flip-ui"), ("property-service", "android-shim"),
                           ("fuel-gauge", "fuelgauged"), ("battery-guard", "flip-batt-guard"), ("thermal", "thermalloadalgo"),
                           ("radio-backend", "flip-rild"), ("ims-supervisor", "flip-ims-watch"), ("ims-daemons", "volte_ua"),
                           ("modem-daemons", "gsm0710muxd"), ("modem-thermal", "thermal")):
            with self.subTest(item=item):
                self.setUp(); self.phone.kill(name)
                # without the RIL, nobody it knows of holds its OEM socket's listener either
                self.expect({item: "FAIL", **({"rild-oem": "FAIL"} if name == "flip-rild" else {})})

    def test_the_ril_must_hold_its_stock_oem_socket(self):
        """Native init's socket, owned and moded as stock, listened on by the RIL itself, and no abstract fallback."""
        unix = NET_UNIX.splitlines(keepends=True)
        cases = {
            "refused by native init": lambda: self.phone.write("run/android-props", "vendor.service.nvram_init=Ready\n"
                                                               "flip.socket.rild-oem=passed\nflip.socket.rild-oem=refused-occupied\n"),
            "adopted, unknown": lambda: self.phone.write("run/android-props", "vendor.service.nvram_init=Ready\n"
                                                         "flip.socket.rild-oem=adopted\n"),
            "missing": lambda: self.phone.remove("dev/socket/rild-oem"),
            "not a socket": lambda: (self.phone.remove("dev/socket/rild-oem"), self.phone.write("dev/socket/rild-oem", "")),
            "mode": lambda: os.chmod(self.phone.root / "dev/socket/rild-oem", 0o666),
            "abstract fallback": lambda: self.phone.write("proc/net/unix", NET_UNIX +
                                                          "00000000: 00000002 00000000 00010000 0001 01 4400 @rild-oem@@@@\n"),
            "nobody listens": lambda: self.phone.write("proc/net/unix", unix[0] + unix[2]),   # its accepted one is no listener
            "listened on by another process": lambda: self.phone.remove("proc/107/fd/9"),
            "unreadable socket table": lambda: self.phone.remove("proc/net/unix"),
        }
        for case, change in cases.items():
            with self.subTest(case=case):
                self.setUp(); change()
                self.expect({"rild-oem": "FAIL"})
        with self.subTest(case="owner"):
            self.setUp(); self.expect({"rild-oem": "FAIL"}, FLIP_FIXTURE_SYSTEM_GID="0")
            self.assertIn("not radio:system 660", self.last)
        self.setUp(); self.phone.write("run/android-props", "vendor.service.nvram_init=Ready\n")   # never said: judged by the facts
        self.expect({})

    def test_modem_thermal_not_installed(self):
        self.phone.remove("vendor/bin/thermal")
        self.expect({"modem-thermal": "FAIL"}); self.assertIn("not installed", self.last)

    def test_calibration_is_judged_by_the_ready_property_not_by_the_oneshot_daemon(self):
        self.phone.kill("nvram_daemon"); self.phone.write("run/nvram-daemon.pid", "4321\n")   # as on the handset: Ready, daemon gone, stale pidfile
        self.expect({}); self.assertIn("daemon finished", str(self.last))
        self.setUp(); self.expect({}); self.assertIn("daemon still running", str(self.last))
        for props in ("ro.hardware=mt6739\n", "ro.hardware=mt6739\nvendor.service.nvram_init=Pre_Ready\n",
                      "vendor.service.nvram_init=Ready\nvendor.service.nvram_init=Failed\n", "vendor.service.nvram_init=\n"):
            with self.subTest(props=props):
                self.setUp(); self.phone.write("run/android-props", props)    # never published, not Ready, a later value wins, empty
                self.expect({"calibration": "FAIL"})
        self.setUp(); self.phone.kill("nvram_daemon"); self.phone.remove("run/android-props")
        self.assertEqual(self.status().get("calibration"), "FAIL")
        self.assertIn("cannot be read", self.last)                           # and it says why, not "never published"

    def test_a_similar_name_is_not_the_service(self):
        self.phone.kill("flip-ui"); self.phone.write("proc/900/comm", "flip-ui-old\n")
        self.expect({"gui": "FAIL"})

    def test_a_stopped_service_names_its_pidfile_and_no_gui(self):
        self.phone.kill("android-shim"); self.phone.write("run/android-shim.pid", "4321\n")
        self.phone.kill("flip-ui"); self.phone.write("etc/flip/no-gui", "")
        self.expect({"property-service": "FAIL", "gui": "FAIL"})
        self.assertIn("pidfile /run/android-shim.pid is still there", self.last); self.assertIn("no-gui is set", self.last)

    def test_terminal_in_front_is_named(self):
        self.phone.kill("flip-ui"); self.phone.write("proc/950/comm", "flipterm\n")
        self.expect({"gui": "FAIL"}); self.assertIn("flipterm is in front", self.last)

    def test_terminal_opened_from_gui_is_a_healthy_frontend(self):
        self.phone.kill("flip-ui")
        self.phone.write("proc/950/comm", "flipterm\n")
        self.phone.write("proc/950/stat", "950 (flipterm) S 949 950 950 0\n")
        self.phone.write("proc/949/comm", "flip-session\n")
        markers = "FLIPTERM_ONESHOT=1\0FLIP_MENU_RAN=1\0"
        self.phone.write("proc/950/environ", markers)
        self.expect({}); self.assertIn("requested GUI handoff", self.last)

        for invalid in ("FLIPTERM_ONESHOT=1\0", "FLIPTERM_ONESHOT=11\0FLIP_MENU_RAN=1\0",
                        "UNRELATED=embedded\nFLIPTERM_ONESHOT=1\nFLIP_MENU_RAN=1\0"):
            self.phone.write("proc/950/environ", invalid)
            self.expect({"gui": "FAIL"})

        self.phone.write("proc/950/environ", markers)
        self.phone.write("proc/949/comm", "sshd\n")
        self.expect({"gui": "FAIL"})
        self.phone.write("proc/949/comm", "flip-session\n")
        self.phone.stub("dmesg", "echo '[ 60.0] flip-session: flip-ui exited 139'")
        self.expect({"gui-exits": "FAIL"})

    def test_fuel_gauge_not_installed(self):
        self.phone.remove("vendor/bin/fuelgauged")
        self.expect({"fuel-gauge": "FAIL"}); self.assertIn("not installed", self.last)

    def test_thermal_policy_and_commit(self):
        self.phone.remove("run/flip-thermal-policy.ready"); self.phone.remove("run/flip-committed")
        self.phone.write("state/devmode", "")
        self.expect({"thermal-policy": "FAIL", "boot-committed": "FAIL"}); self.assertIn("development mode", self.last)

    def test_radio_recovery(self):
        self.phone.write("run/android-props", "vendor.service.nvram_init=Ready\nflip.radio.recovery=ready\nflip.radio.recovery=gave-up\n")
        self.expect({"radio-recovery": "FAIL"})
        self.phone.write("run/android-props", "vendor.service.nvram_init=Ready\nflip.radio.recovery=ready\n")
        self.expect({"radio-recovery": "INFO"})

    def test_only_the_current_controlled_recovery_passes(self):
        self.phone.write("run/android-props","vendor.service.nvram_init=Ready\nflip.radio.recovery=ready\n")
        self.phone.write("proc/107/stat","107 (flip-rild) S "+"0 "*18+"123456\n")
        marker="run/flip-controlled-radio-recovery"
        for value in (f"{OLD_BOOT} 107 123456\n",f"{BOOT} 111 123456\n",f"{BOOT} 107 123455\n",
                      f"{BOOT} 107 123456 unexpected\n"):
            with self.subTest(value=value):
                self.phone.write(marker,value,0o600)
                self.expect({"radio-recovery":"INFO"})
        self.phone.write(marker,f"{BOOT} 107 123456\n",0o600)
        self.expect(self.HEALTHY)

    def test_radio_not_autostarted_is_not_checked(self):
        self.phone.remove("etc/flip/autostart-modem"); self.phone.kill("flip-rild")
        radio = ("radio-backend", "ims-supervisor", "ims-daemons", "modem-daemons", "radio-recovery", "rild-oem", "modem-thermal")
        self.expect({item: "TODO" for item in radio})

    def test_gui_exits(self):
        self.phone.stub("dmesg", "echo '[ 40.1] flip-session: flip-ui exited 139'; echo '[ 50.2] flip-session: flip-ui exited 134'")
        self.expect({"gui-exits": "FAIL"}); self.assertIn("status: 139 134", self.last)
        self.phone.stub("dmesg", "echo '[ 60.0] flip-session: GUI disabled or failing, using flipterm'")
        self.expect({"gui-exits": "FAIL"})
        self.phone.stub("dmesg", "echo '[ 60.0] flip-session: GUI failing, using flipterm'")
        self.expect({"gui-exits": "FAIL"})
        self.phone.stub("dmesg", "echo '[ 60.0] flip-session: GUI disabled (/etc/flip/no-gui), using flipterm'")
        self.expect({"gui-exits": "PASS"})                   # switched off on purpose: the recovery console's test
        self.phone.stub("dmesg", "exit 1")
        self.expect({"gui-exits": "TODO"})
        self.expect({"gui-exits": "TODO"}, FLIP_DMESG="/nonexistent/dmesg")

    def test_unreadable_processes_or_tools_never_pass(self):
        self.phone.remove("proc")
        self.broken()
        self.setUp(); self.broken(PATH=self.toolbox_without("sed"))


class Display(CheckTest):
    CHECK = "20-display.silent"
    HEALTHY = {"framebuffers": "PASS", "backlight": "PASS", "display-state": "PASS", "backlight-matches": "PASS",
               "outer-backlight": "PASS", "outer-draws": "TODO"}

    def test_healthy(self):
        self.expect({})

    def test_framebuffers(self):
        self.phone.write("not-a-device", "")
        self.expect({"framebuffers": "FAIL"}, FLIP_FB1=str(self.phone.root / "not-a-device"))
        self.expect({"framebuffers": "FAIL"}, FLIP_FB0="/nonexistent/fb0")

    def test_backlight_unreadable(self):
        self.phone.write("sys/class/leds/lcd-backlight/brightness", "bright\n")
        self.expect({"backlight": "FAIL", "backlight-matches": "TODO"})
        self.phone.remove("sys/class/leds/lcd-backlight/brightness")
        self.expect({"backlight": "FAIL", "backlight-matches": "TODO"})

    def test_display_state(self):
        self.phone.remove("run/flip-device/display")
        self.expect({"display-state": "FAIL", "backlight-matches": "TODO"})
        self.phone.write("run/flip-device/display", "on\n")
        self.expect({"display-state": "FAIL", "backlight-matches": "TODO"})

    def test_backlight_must_follow_the_screen_and_the_setting(self):
        self.phone.write("sys/class/leds/lcd-backlight/brightness", "0\n")
        self.expect({"backlight-matches": "FAIL"})                                   # on, but dark
        self.phone.write("run/flip-device/display", "0\n")
        self.expect({})                                                              # off and dark
        self.phone.write("sys/class/leds/lcd-backlight/brightness", "120\n")
        self.expect({"backlight-matches": "FAIL"})                                   # off, but lit
        self.phone.write("run/flip-device/display", "1\n"); self.phone.write("etc/flip/brightness", "200\n")
        self.expect({"backlight-matches": "FAIL"})                                   # lit, but not at the setting
        self.phone.write("sys/class/leds/lcd-backlight/brightness", "200\n")
        self.expect({})
        self.phone.remove("etc/flip/brightness"); self.phone.write("sys/class/leds/lcd-backlight/brightness", "120\n")
        self.expect({})                                                              # the GUI's default, 120

    def test_outer_backlight(self):
        self.phone.remove("sys/class/leds/subbacklight/brightness")
        self.expect({"outer-backlight": "FAIL"})

    def test_missing_tool(self):
        self.broken(PATH=self.toolbox_without("sed"))


class Battery(CheckTest):
    CHECK = "25-battery.silent"
    HEALTHY = {"battery-readings": "PASS", "battery-present": "PASS", "battery-level": "PASS", "battery-voltage": "PASS",
               "battery-temperature": "PASS", "charging-state": "PASS", "status-bar-sources": "PASS", "guard-state": "PASS",
               "charge-flag": "PASS"}

    def test_healthy(self):
        self.expect({}); self.assertIn("87%", self.last); self.assertIn("3912 mV", self.last); self.assertIn("25 °C", self.last)

    def test_each_reading_out_of_bounds_fails(self):
        for item, field, value in (("battery-present", "PRESENT", "0"), ("battery-level", "CAPACITY", "101"),
                                   ("battery-level", "CAPACITY", "-1"), ("battery-voltage", "VOLTAGE_NOW", "900000"),
                                   ("battery-voltage", "VOLTAGE_NOW", "4.2"), ("battery-temperature", "TEMP", "-1270"),
                                   ("battery-temperature", "TEMP", "1501"), ("battery-temperature", "TEMP", "")):
            with self.subTest(field=field, value=value):
                self.phone.uevent(**dict(UEVENT, **{field: value}))
                self.expect({item: "FAIL"})
        self.phone.uevent(**dict(UEVENT, TEMP="-55"))
        self.expect({}); self.assertIn("-5 °C", self.last)

    def test_charging_state(self):
        self.phone.uevent(**dict(UEVENT, STATUS="Charging"))
        self.expect({"charge-flag": "FAIL"})                                          # published 0, kernel says charging
        self.phone.write("run/flip-device/charge", "1\n")
        self.expect({})
        self.phone.uevent(**dict(UEVENT, STATUS="Exploding"))
        self.expect({"charging-state": "FAIL", "charge-flag": "FAIL"})
        self.phone.uevent(**dict(UEVENT, STATUS="Unknown")); self.phone.write("run/flip-device/charge", "0\n")
        self.expect({"charging-state": "INFO"})

    def test_no_readings_is_not_a_pass(self):
        self.phone.remove("sys/class/power_supply/battery/uevent")
        self.expect({"battery-readings": "FAIL", "battery-present": "TODO", "battery-level": "TODO", "battery-voltage": "TODO",
                     "battery-temperature": "TODO", "charging-state": "TODO", "charge-flag": "TODO"})

    def test_status_bar_sources(self):
        self.phone.remove("sys/class/power_supply/battery/capacity")
        self.expect({"status-bar-sources": "FAIL"})

    def test_guard_state(self):
        for change in ({"valid": False}, {"shutdown_requested": True}, {"reason": "too-hot"}):
            with self.subTest(change=change):
                self.phone.write("run/flip-battery-guard.status", json.dumps(dict(GUARD, **change), separators=(",", ":")) + "\n")
                self.expect({"guard-state": "FAIL"})
        self.phone.remove("run/flip-battery-guard.status")
        self.expect({"guard-state": "FAIL"})

    def test_charge_flag_missing(self):
        self.phone.remove("run/flip-device/charge")
        self.expect({"charge-flag": "FAIL"})

    def test_missing_tool(self):
        self.broken(PATH=self.toolbox_without("grep"))


class Storage(CheckTest):
    CHECK = "30-storage.silent"
    HEALTHY = {"root-rw": "PASS", "tmp": "PASS", "state-mounted": "PASS", "state-logs": "PASS", "calibration-mounts": "PASS",
               "settings-dir": "PASS", "state-dir": "PASS", "persist-dir": "PASS", "persist-file": "PASS",
               "wifi-store-private": "PASS", "free-root": "INFO", "free-state": "INFO"}

    def mounts(self, old, new):
        self.phone.write("proc/mounts", MOUNTS.replace(old, new))

    def test_healthy(self):
        self.expect({})

    def test_mounts(self):
        for item, old, new in (("root-rw", "/dev/root / ext4 rw,noatime", "/dev/root / ext4 ro,noatime"),
                               ("tmp", "tmpfs /tmp tmpfs", "/dev/root /tmp ext4"),
                               ("state-mounted", "/dev/mmcblk0p40 /state ext4 rw,", "/dev/mmcblk0p40 /state ext4 ro,"),
                               ("state-mounted", "/dev/mmcblk0p40 /state ext4 rw,noatime,data=journal 0 0\n", ""),
                               ("calibration-mounts", "/dev/block/by-name/nvcfg /mnt/vendor/nvcfg ext4 rw,nosuid,nodev,noatime 0 0\n", "")):
            with self.subTest(item=item, new=new):
                self.mounts(old, new)
                self.expect({item: "FAIL"})
        self.phone.remove("proc/mounts")
        self.broken()

    def test_directories(self):
        self.phone.remove("state/logs"); os.symlink("/tmp", self.phone.root / "state/logs")
        self.phone.remove("etc/flip"); self.phone.remove("var/lib/flip")
        self.expect({"state-logs": "FAIL", "settings-dir": "FAIL", "state-dir": "FAIL", "persist-dir": "FAIL", "persist-file": "INFO"})

    def test_private_modes(self):
        os.chmod(self.phone.root / "var/lib/flip/persist", 0o755)
        os.chmod(self.phone.root / "var/lib/flip/persist/props", 0o644)
        os.chmod(self.phone.root / "etc/wpa_supplicant/wpa_supplicant-wlan0.conf", 0o644)
        self.expect({"persist-dir": "FAIL", "persist-file": "FAIL", "wifi-store-private": "FAIL"})
        self.phone.remove("var/lib/flip/persist/props"); self.phone.remove("etc/wpa_supplicant/wpa_supplicant-wlan0.conf")
        self.expect({"persist-dir": "FAIL", "persist-file": "INFO", "wifi-store-private": "INFO"})

    def test_missing_tool(self):
        self.broken(PATH=self.toolbox_without("stat"))


class Time(CheckTest):
    CHECK = "35-time.silent"
    HEALTHY = {"clock-set": "PASS", "hardware-clock": "PASS", "zone-consistent": "PASS", "time-helper": "PASS",
               "time-from-network": "TODO"}

    def test_healthy(self):
        self.expect({}); self.assertNotIn("New_York", self.last)

    def test_clock(self):
        self.phone.stub("date", '[ "$1" = +%Y ] && echo 2000 || echo 946684800')
        self.expect({"clock-set": "FAIL", "hardware-clock": "TODO"})
        self.phone.stub("date", "exit 1")
        self.expect({"clock-set": "FAIL", "hardware-clock": "TODO"})

    def test_hardware_clock(self):
        self.phone.write("sys/class/rtc/rtc0/since_epoch", "1763400010\n")
        self.expect({"hardware-clock": "FAIL"})
        self.phone.write("sys/class/rtc/rtc0/since_epoch", "1763399998\n")
        self.expect({})
        self.phone.remove("sys/class/rtc/rtc0/since_epoch")
        self.expect({"hardware-clock": "FAIL"})

    def test_zone_and_helper(self):
        self.phone.write("etc/timezone", "Europe/Paris\n"); self.phone.remove("usr/local/sbin/flip-nitz")
        self.expect({"zone-consistent": "FAIL", "time-helper": "FAIL"})
        self.phone.remove("etc/timezone"); self.phone.remove("etc/localtime")
        self.expect({"zone-consistent": "FAIL", "time-helper": "FAIL"})

    def test_missing_tool(self):
        self.broken(PATH=self.toolbox_without("readlink"))

    def test_time_from_network(self):
        """flip-nitz's outcome of this boot (/run/flip/nitz-outcome): set or kept pass, failed fails, off is said."""
        for word, verdict in (("set", "PASS"), ("kept", "PASS"), ("failed", "FAIL"), ("off", "INFO")):
            self.phone.write("run/flip/nitz-outcome", f"27281 clock={word}\n")
            self.expect({"time-from-network": verdict})
        self.phone.write("run/flip/nitz-outcome", "garbage\n")
        self.expect({"time-from-network": "TODO"})


class Access(CheckTest):
    CHECK = "42-access.silent"
    HEALTHY = {"ssh-usb": "PASS", "ssh-other-network": "PASS", "ssh-spoofed-usb": "PASS", "root-password": "PASS",
               "firewall": "PASS", "stock-identities": "PASS", "our-identities": "PASS", "run-dir": "PASS",
               "stock-owners": "PASS"}

    def test_healthy(self):
        self.expect({})
        self.phone.sshd(usb="no no no")                                 # FLIP_NO_REMOTE_ACCESS: no root at all
        self.expect({})

    def test_the_development_config_fails(self):
        """The config this phone kept from before provisioning: Match Address only, root password over USB."""
        self.phone.sshd(usb="yes yes no", spoofed="yes yes no")
        self.phone.write("etc/shadow", "root:$y$j9T$%s$abcdefgh:20400:0:99999:7:::\n" % SECRET)
        self.expect({"ssh-usb": "FAIL", "ssh-spoofed-usb": "FAIL", "root-password": "FAIL"})

    def test_each_item_fails_on_its_own(self):
        self.phone.sshd(usb="yes no no"); self.expect({"ssh-usb": "FAIL"}); self.phone.sshd(usb="prohibit-password no no")
        self.phone.sshd(other="no no yes"); self.expect({"ssh-other-network": "FAIL"}); self.phone.sshd(other="no no no")
        self.phone.sshd(other="prohibit-password no no"); self.expect({"ssh-other-network": "FAIL"})
        self.phone.sshd(other="no no no")
        self.phone.sshd(spoofed="prohibit-password no no"); self.expect({"ssh-spoofed-usb": "FAIL"})

    def test_unreadable(self):
        self.phone.remove("sshd-policy/usb"); self.phone.write("sshd-policy/other", "no no\n")
        self.expect({"ssh-usb": "FAIL", "ssh-other-network": "FAIL"})
        self.phone.write("etc/shadow", "root::20400:0:99999:7:::\n"); self.expect({"ssh-usb": "FAIL", "ssh-other-network": "FAIL", "root-password": "FAIL"})
        self.phone.remove("etc/shadow"); self.expect({"ssh-usb": "FAIL", "ssh-other-network": "FAIL", "root-password": "FAIL"})

    def test_missing_tool(self):
        self.broken(PATH=self.toolbox_without("cut"))
        self.setUp(); self.broken(PATH=self.toolbox_without("stat"))

    def daemon(self, pid, exe, uid, gid, groups=""):
        self.phone.write("proc/%d/status" % pid, "Name:\tx\nUid:\t%d\t%d\t%d\t%d\nGid:\t%d\t%d\t%d\t%d\nGroups:\t%s\n"
                         % (uid, uid, uid, uid, gid, gid, gid, gid, groups))
        link = self.phone.root / ("proc/%d/exe" % pid)
        if link.is_symlink(): link.unlink()
        os.symlink(exe, link)

    def test_stock_identities(self):
        """A running stock daemon with stock's identity counts; root or any other identity is FAIL (named)."""
        self.daemon(301, "/opt/android/vendor/bin/fuelgauged", 1000, 1000)            # as the phone's kernel reports it
        self.daemon(302, "/vendor/bin/mnld", 1021, 1021, "3010 1001 1000 1023 1028 1015 9998 3003 ")   # order differs
        self.expect({}); self.assertIn("2 stock daemons", self.last)
        self.daemon(303, "/vendor/bin/thermal", 0, 0)
        self.expect({"stock-identities": "FAIL"}); self.assertIn("running as root: thermal", self.last)
        self.daemon(301, "/vendor/bin/fuelgauged", 1001, 1000)
        self.expect({"stock-identities": "FAIL"}); self.assertIn("fuelgauged", self.last)
        self.daemon(301, "/vendor/bin/fuelgauged", 1000, 1000, "1001 ")                 # an extra group is not stock's
        self.expect({"stock-identities": "FAIL"})
        self.daemon(301, "/vendor/bin/fuelgauged", 1000, 1000)                           # stock's again
        self.daemon(304, "/vendor/bin/wmt_loader", 0, 0)                               # the camera producer: not moved
        self.phone.write("proc/304/environ", "PATH=/bin\0LD_PRELOAD=libpropshim.so:/usr/local/lib/flip/libflip-camera.so\0")
        self.expect({"stock-identities": "FAIL"}); self.assertNotIn("wmt_loader", self.last)
        self.daemon(307, "/vendor/bin/wmt_loader", 0, 0)                               # flip-audiod: the audio HAL's job
        self.phone.write("proc/307/environ", "LD_PRELOAD=libpropshim.so:/apex/x/libutils.so:/usr/local/lib/flip/libflip-audiod.so\0")
        self.expect({"stock-identities": "FAIL"}); self.assertIn("flip-audiod", self.last)
        self.daemon(307, "/vendor/bin/wmt_loader", 1041, 1005, "1006 1026 3003 1013 1031 3002 3001 3007 3010 1000 1015 ")
        self.expect({"stock-identities": "FAIL"}); self.assertIn("flip-audiod", self.last)    # without flip-run (2900)
        self.daemon(307, "/vendor/bin/wmt_loader", 1041, 1005, "1006 1026 3003 1013 1031 3002 3001 3007 3010 1000 1015 2900 ")
        self.expect({"stock-identities": "FAIL"}); self.assertNotIn("flip-audiod", self.last)
        self.daemon(306, "/vendor/bin/wmt_loader", 0, 0)                               # the Bluetooth chip helper:
        self.phone.write("proc/306/environ", "LD_PRELOAD=libpropshim.so:/usr/local/lib/flip/libflip-bt-chip.so\0")
        self.expect({"stock-identities": "FAIL"}); self.assertIn("flip-bt-chip", self.last)   # the stock HAL's job
        self.daemon(306, "/vendor/bin/wmt_loader", 1002, 1002)                         # as the stock Bluetooth HAL
        self.expect({"stock-identities": "FAIL"}); self.assertNotIn("flip-bt-chip", self.last)   # thermal still root
        self.daemon(305, "/vendor/bin/hw/mtkfusionrild", 0, 0)                          # the RIL with our bridge: stock's
        self.phone.write("proc/305/environ", "LD_PRELOAD=libpropshim.so:/usr/local/lib/flip/libflip-rild.so\0")
        self.expect({"stock-identities": "FAIL"}); self.assertIn("mtkfusionrild", self.last)
        self.phone.remove("proc/305/exe")
        self.daemon(301, "/usr/local/bin/not-stock", 0, 0); self.phone.remove("proc/303/exe")
        self.expect({})                                                                 # ours: not this item's
        self.phone.remove("usr/share/flip/stock-identities"); self.expect({"stock-identities": "FAIL"})

    RIL_GROUPS = "3005 3004 2001 3003 9998 1005 1007 3009 3010 1028 1015 1000 "      # stock's vendor.ril-daemon-mtk

    def test_extra_groups(self):
        """usr/share/flip/extra-groups: a listed service runs with its row plus exactly the groups listed there (flip-run,
        2900); without it, with any other group as well, or an unlisted service with it, is not its identity."""
        self.daemon(305, "/vendor/bin/hw/mtkfusionrild", 1001, 1001, self.RIL_GROUPS + "2900 ")
        self.phone.write("proc/305/environ", "LD_PRELOAD=libpropshim.so:/usr/local/lib/flip/libflip-rild.so\0")
        self.daemon(401, "/usr/local/sbin/flip-mobiled", 1001, 1001, "2900 1000 3010 ")
        self.expect({}); self.assertIn("1 stock daemons", self.last); self.assertIn("1 of our daemons", self.last)
        self.daemon(305, "/vendor/bin/hw/mtkfusionrild", 1001, 1001, self.RIL_GROUPS)                  # without it
        self.expect({"stock-identities": "FAIL"}); self.assertIn("mtkfusionrild", self.last)
        self.daemon(305, "/vendor/bin/hw/mtkfusionrild", 1001, 1001, self.RIL_GROUPS + "2900 2901 ")   # and another
        self.expect({"stock-identities": "FAIL"}); self.assertIn("mtkfusionrild", self.last)
        self.daemon(305, "/vendor/bin/hw/mtkfusionrild", 1001, 1001, self.RIL_GROUPS + "2900 ")
        self.daemon(301, "/vendor/bin/fuelgauged", 1000, 1000, "2900 ")                              # not listed
        self.expect({"stock-identities": "FAIL"}); self.assertIn("fuelgauged", self.last)
        self.assertNotIn("mtkfusionrild", self.last)
        self.phone.remove("proc/301/exe")
        self.daemon(401, "/usr/local/sbin/flip-mobiled", 1001, 1001, "1000 3010 ")                   # ours: the same
        self.expect({"our-identities": "FAIL"}); self.assertIn("flip-mobiled", self.last)
        self.daemon(401, "/usr/local/sbin/flip-mobiled", 1001, 1001, "2900 1000 3010 ")
        self.daemon(402, "/usr/local/bin/flip-ui", 10100, 10100, "1004 1003 1000 1005 3010 1006 1001 1015 1023 2900 ")
        self.expect({"our-identities": "FAIL"}); self.assertIn("flip-ui", self.last)               # the GUI: not listed
        self.assertNotIn("flip-mobiled", self.last)
        self.daemon(402, "/usr/local/bin/flip-ui", 10100, 10100, "1004 1003 1000 1005 3010 1006 1001 1015 1023 ")
        self.expect({}); self.assertIn("2 of our daemons", self.last)
        self.phone.remove("usr/share/flip/extra-groups")                         # unread: nothing is added, so FAIL
        self.expect({"stock-identities": "FAIL", "our-identities": "FAIL"})

    def test_run_dir(self):
        """/run is root:flip-run 1775 (build/initramfs/init); tmpfs's default 1777, Debian's 0755 or another group fail."""
        run = self.phone.root / "run"
        for mode in (0o1777, 0o0755, 0o0775, 0o1770):
            run.chmod(mode); self.expect({"run-dir": "FAIL"}); self.assertIn("mode %o " % mode, self.last)
        run.chmod(0o1775); self.expect({})
        ids = self.phone.root / "usr/share/flip/our-ids"
        ids.write_text("flip-run\t%d\tgroup\n" % (os.getgid() + 1)); self.expect({"run-dir": "FAIL"})   # another group
        ids.write_text("flip-run\t%d\n" % os.getgid()); self.expect({"run-dir": "FAIL"})        # a user, not the group
        ids.unlink(); self.expect({"run-dir": "FAIL"}); self.assertIn("not in usr/share/flip/our-ids", self.last)
        ids.write_text("flip-run\t%d\tgroup\n" % os.getgid()); self.expect({})
        self.expect({"run-dir": "FAIL"}, FLIP_FIXTURE_ROOT_UID=str(os.getuid() + 1))              # not root's

    def test_our_identities(self):
        """A daemon of ours with a row in our-identities (bluetoothd): that row's identity, or FAIL naming it."""
        self.daemon(401, "/usr/libexec/bluetooth/bluetoothd", 1002, 1002, "3011 3001 3002 ")
        self.expect({}); self.assertIn("1 of our daemons", self.last)
        self.daemon(401, "/usr/libexec/bluetooth/bluetoothd", 0, 0)
        self.expect({"our-identities": "FAIL"}); self.assertIn("bluetoothd", self.last)
        self.daemon(401, "/usr/libexec/bluetooth/bluetoothd", 1002, 1002, "3001 3002 ")          # a group short
        self.expect({"our-identities": "FAIL"})
        self.phone.remove("usr/share/flip/our-identities"); self.expect({"our-identities": "FAIL"})

    def test_stock_owners(self):
        self.phone.write("run/flip/stock-owners.binderfs", "applied 4 absent 0 refused 0 failed 0\n"); self.expect({})
        self.phone.write("run/flip/stock-owners.binderfs", "applied 3 absent 0 refused 0 failed 1\n"); self.expect({"stock-owners": "FAIL"})
        self.phone.remove("run/flip/stock-owners.binderfs")
        self.phone.write("run/flip/stock-owners", "applied 299 absent 173 refused 1 failed 1\n"); self.expect({"stock-owners": "FAIL"})
        self.phone.remove("run/flip/stock-owners"); self.expect({"stock-owners": "FAIL"})

    def test_firewall(self):
        """Either family without flip-firewall's rules is a FAIL that names it."""
        self.phone.write("ip6tables-legacy.off", ""); self.expect({"firewall": "FAIL"}); self.assertIn("ip6tables-legacy", self.last)
        self.phone.write("iptables-legacy.off", ""); self.phone.remove("ip6tables-legacy.off"); self.expect({"firewall": "FAIL"})


class Network(CheckTest):
    CHECK = "40-network.silent"
    HEALTHY = {"modem-ready": "PASS", "status-file": "PASS", "sim": "PASS", "sim-files": "PASS", "registered": "PASS",
               "lte": "PASS",
               "signal-bars": "PASS", "ims": "PASS", "emergency-911": "PASS", "emergency-112": "PASS",
               "emergency-list": "PASS", "alert-channels": "PASS", "ipv6-carrier-policy": "PASS"}
    ANSWERS = {
        "AT+CIREG?": '+CIREG: 2,1,7,"%s"\nOK\n' % SECRET,
        "AT+FLIPECC=911": '{"candidate":true,"category":0,"routing":0,"radio_count":6,"property_count":2,"connected":1}\nOK\n',
        "AT+FLIPECC=112": '{"candidate":true,"category":0,"routing":0,"radio_count":6,"property_count":2,"connected":1}\nOK\n',
        "AT+FLIPCBSTATE": '{"generation":3,"applied":3,"running":0,"pending":0,"failures":0}\nOK\n',
        "AT+FLIPSIMREAD=6F38,meta": '{"session":"107-1","application":2,"sw1":144,"sw2":0,"data":"62"}\nOK\n',
    }

    def setUp(self):
        super().setUp()
        self.phone.write("proc/sys/net/optr", "0\n")
        self.answers = dict(self.ANSWERS)
        self.backend = Backend(self.phone.root / "run/flip-modem.sock", self.answers); self.backend.start()
        self.addCleanup(self.backend.stop)

    def test_healthy(self):
        self.expect({}); self.assertIn("4 of 4 bars", self.last)
        self.assertEqual(sorted(set(self.backend.asked)), sorted(self.ANSWERS))     # status queries only, nothing else

    def test_modem(self):
        self.phone.write("sys/kernel/ccci/boot", "md1:2\n")
        self.expect({"modem-ready": "FAIL"})

    def test_kernel_ipv6_policy_is_checked_against_the_effective_pack(self):
        assignment = "persist.vendor.operator.optr="
        for operator, expected in (("OP12", "12"), ("OP17", "12"), ("", "0"), ("OP503", "0"), ("OP12 ", "0")):
            with self.subTest(operator=operator):
                self.phone.write("run/android-props", assignment+"OP07\n"+assignment+operator+"\n")
                self.phone.write("proc/sys/net/optr", expected+"\n")
                self.expect({})
                self.phone.write("proc/sys/net/optr", ("12" if expected=="0" else "0")+"\n")
                self.expect({"ipv6-carrier-policy": "FAIL"})
        self.phone.remove("run/android-props")
        self.expect({"ipv6-carrier-policy": "FAIL"})
        self.phone.remove("proc/sys/net/optr")
        self.expect({"ipv6-carrier-policy": "INFO"})

    def test_sim_files_read_by_root(self):
        """The regression of 056edb1e: the adapter refused root's SIM reads; voicemail by "1" failed unseen."""
        self.answers["AT+FLIPSIMREAD=6F38,meta"] = "ERROR SIM read requires radio owner\n"
        self.expect({"sim-files": "FAIL"}); self.assertIn("requires radio owner", self.last)
        del self.answers["AT+FLIPSIMREAD=6F38,meta"]
        self.expect({"sim-files": "FAIL"})

    def test_status_file(self):
        dependent = {item: "TODO" for item in ("sim", "sim-files", "registered", "lte", "signal-bars", "ims", "emergency-list", "alert-channels")}
        self.phone.remove("run/flip-modem.sock.status")
        self.expect(dict(dependent, **{"status-file": "FAIL"}))
        self.phone.write("run/flip-modem.sock.status", "999 1 1 7 20 4\n")              # a dead backend's file
        self.expect(dict(dependent, **{"status-file": "FAIL"}))
        self.phone.write("run/flip-modem.sock.status", "101 1 1 7 20 4\n")              # pid of flip-ui: not the backend
        self.expect(dict(dependent, **{"status-file": "FAIL"}))
        self.phone.write("run/flip-modem.sock.status", "107 x 1 7 20 4\n")
        self.expect(dict(dependent, **{"status-file": "FAIL"}))

    def test_sim(self):
        for state in ("0", "2", "-1"):
            with self.subTest(state=state):
                self.phone.write("run/flip-modem.sock.status", "107 %s 1 7 20 4\n" % state)
                self.expect({"sim": "FAIL", "sim-files": "TODO"})

    def test_registration_and_lte(self):
        self.phone.write("run/flip-modem.sock.status", "107 1 2 7 20 0\n")
        self.expect({"registered": "FAIL", "lte": "TODO", "signal-bars": "TODO", "ims": "TODO", "emergency-list": "TODO", "alert-channels": "TODO"})
        self.phone.write("run/flip-modem.sock.status", "107 1 5 2 20 3\n")              # roaming, on 3G
        self.expect({"lte": "FAIL", "ims": "TODO"})
        self.phone.write("run/flip-modem.sock.status", "107 1 1 9 20 3\n")
        self.expect({})

    def test_signal_bars(self):
        self.phone.write("run/flip-modem.sock.status", "107 1 1 7 20 0\n")
        self.expect({"signal-bars": "FAIL"})                                          # nothing explains the 0
        state = '{"level":0,"rat":7,"asu":4,"rsrp":%d,"rsrq":16,"rssnr":-40,"rsrp_thresholds":[-115,-105,-95,-85]}\nOK\n'
        self.answers["AT+FLIPSIGNALSTATE"] = state % 119                                # below the lowest bar: weak, not broken
        self.expect({"signal-bars": "INFO"})
        self.answers["AT+FLIPSIGNALSTATE"] = state % 90                                 # strong cell, still 0: broken
        self.expect({"signal-bars": "FAIL"})
        self.answers["AT+FLIPSIGNALSTATE"] = state % 2147483647                         # RSRP unknown: not explained
        self.expect({"signal-bars": "FAIL"})
        del self.answers["AT+FLIPSIGNALSTATE"]
        self.phone.write("run/flip-modem.sock.status", "107 1 1 7 20\n")                # older status without bars
        self.expect({"signal-bars": "FAIL"})
        self.phone.write("run/flip-modem.sock.status", "107 1 1 7 20 9\n")
        self.expect({"signal-bars": "FAIL"})

    def test_ims(self):
        self.answers["AT+CIREG?"] = "+CIREG: 2,0\nOK\n"
        self.expect({"ims": "FAIL"})
        del self.answers["AT+CIREG?"]
        self.expect({"ims": "FAIL"})

    def test_emergency(self):
        self.answers["AT+FLIPECC=112"] = self.ANSWERS["AT+FLIPECC=112"].replace("true", "false")
        self.expect({"emergency-112": "FAIL"})
        self.answers["AT+FLIPECC=911"] = self.ANSWERS["AT+FLIPECC=911"].replace('"radio_count":6', '"radio_count":-1')
        self.expect({"emergency-112": "FAIL", "emergency-list": "FAIL"})
        self.answers["AT+FLIPECC=911"] = "ERROR\n"
        self.expect({"emergency-112": "FAIL", "emergency-911": "FAIL", "emergency-list": "TODO"})

    def test_alert_channels(self):
        self.answers["AT+FLIPCBSTATE"] = '{"generation":3,"applied":2,"running":1,"pending":0,"failures":0}\nOK\n'
        self.expect({"alert-channels": "FAIL"})
        self.answers["AT+FLIPCBSTATE"] = '{"generation":0,"applied":0,"running":0,"pending":0,"failures":0}\nOK\n'
        self.expect({"alert-channels": "FAIL"})
        self.answers["AT+FLIPCBSTATE"] = '{"generation":3,"applied":3}\nERROR\n'
        self.expect({"alert-channels": "FAIL"})

    def test_no_backend_answers(self):
        self.backend.stop(); (self.phone.root / "run/flip-modem.sock").unlink()
        self.expect({"ims": "FAIL", "sim-files": "FAIL", "emergency-911": "FAIL", "emergency-112": "FAIL", "emergency-list": "TODO", "alert-channels": "FAIL"})

    def test_radio_not_autostarted_is_not_checked(self):
        self.phone.remove("etc/flip/autostart-modem")
        self.expect({item: "TODO" for item in self.HEALTHY})
        self.assertEqual(self.backend.asked, [])


class Shutdown(CheckTest):
    CHECK = "45-shutdown.silent"
    HEALTHY = {"wrappers": "PASS", "journal": "PASS", "last-recorded-shutdown": "PASS", "unrecorded-shutdowns": "TODO",
               "radio-shutdown": "PASS"}
    LOG = "state/logs/shutdown-requests.log"

    def test_healthy(self):
        self.expect({}); self.assertIn("requested by flip-ui", self.last); self.assertIn("runlevel 6", self.last)
        self.assertIn("dereg=110 radio=0 modem=0", self.last)

    def test_wrappers(self):
        self.phone.stub("power-status", "echo 'request wrappers not (completely) installed'; exit 1")
        self.expect({"wrappers": "FAIL"})
        self.expect({"wrappers": "FAIL"}, FLIP_POWER_STATUS="/nonexistent/flip-power-provenance")

    def test_journal_file(self):
        os.chmod(self.phone.root / self.LOG, 0o644)
        self.expect({"journal": "FAIL"})
        self.phone.write("elsewhere.log", CLEAN_JOURNAL, 0o600)                       # a link to a good journal is still refused
        self.phone.remove(self.LOG); os.symlink(self.phone.root / "elsewhere.log", self.phone.root / self.LOG)
        self.expect({"journal": "FAIL", "last-recorded-shutdown": "TODO"})
        self.phone.remove(self.LOG)
        self.expect({"journal": "TODO", "last-recorded-shutdown": "TODO"})
        self.phone.write(self.LOG, CLEAN_JOURNAL, 0o600); self.phone.remove("proc/sys/kernel/random/boot_id")
        self.expect({"journal": "FAIL", "last-recorded-shutdown": "TODO"})

    def test_reading_rule(self):
        stop_only = record(OLD_BOOT, "stop", "0", "990:flip-radio-shut/1:init")
        request_only = record(OLD_BOOT, "poweroff", "-", "77:flip-batt-guard/1:init")
        this_boot = record(BOOT, "reboot", "-", "5:sshd-session/1:init")
        for journal, rotated, status, text in (
                (stop_only, "", "INFO", "without a request"),
                (request_only, "", "FAIL", "requested by flip-batt-guard but no stop"),
                (this_boot, "", "TODO", "no record from an earlier boot"),
                (CLEAN_JOURNAL + this_boot, "", "PASS", "requested by flip-ui"),
                # the last earlier boot decides, even when an older one was clean; the rotated file comes first
                (request_only, record(OLDER_BOOT, "reboot", "-", "3:flip-ui") + record(OLDER_BOOT, "stop", "6", "9:x"), "FAIL", "no stop"),
                (CLEAN_JOURNAL, request_only.replace(OLD_BOOT, OLDER_BOOT), "PASS", "requested by flip-ui"),
                # rotation can split one boot's request and stop between the two files
                (record(OLD_BOOT, "stop", "0", "990:flip-radio-shut/1:init"), request_only, "PASS", "requested by flip-batt-guard"),
                # a fragment left by a writer that died mid-line is not a record
                ("v1 time=17634 upt\n" + CLEAN_JOURNAL + "garbage line\nv1 time=1 uptime=1.00 boot=%s action=rebo\n" % OLDER_BOOT,
                 "", "PASS", "runlevel 6")):
            with self.subTest(text=text, rotated=bool(rotated)):
                self.phone.write(self.LOG, journal, 0o600)
                if rotated:
                    self.phone.write(self.LOG + ".1", rotated, 0o600)
                elif (self.phone.root / (self.LOG + ".1")).exists():
                    self.phone.remove(self.LOG + ".1")
                self.expect({"last-recorded-shutdown": status}); self.assertIn(text, self.last)

    def test_radio_shutdown(self):
        self.phone.write("var/log/flip-radio-shutdown.log", "radio shutdown incomplete\n")
        self.expect({"radio-shutdown": "FAIL"})
        self.phone.remove("var/log/flip-radio-shutdown.log")
        self.expect({"radio-shutdown": "TODO"})

    def test_radio_shutdown_after_power_off_charging(self):
        """A charging boot never starts the radio: "already stopped" passes only with the charging-boot line."""
        log = "var/log/flip-radio-shutdown.log"
        self.phone.write(log, "shutdown provenance ready\nradio already stopped\npower-off charging boot: no radio was started\n")
        self.expect({}); self.assertIn("power-off charging", self.last)
        self.phone.write(log, "shutdown provenance ready\nradio already stopped\n")        # a normal boot: the radio died
        self.expect({"radio-shutdown": "FAIL"})
        self.phone.write(log, "shutdown provenance ready\npower-off charging boot: no radio was started\n")
        self.expect({"radio-shutdown": "FAIL"})

    def test_missing_tool(self):
        self.broken(PATH=self.toolbox_without("awk"))


class Budgets(CheckTest):
    CHECK = "60-budgets.silent"
    HEALTHY = {"boot-to-home": "PASS", "ram": "PASS", "lte-ims-time": "PASS", "radio-polls": "PASS", "wakeups": "TODO",
               "standby-drain": "TODO", "key-latency": "TODO"}

    def test_radio_polls(self):
        self.expect({}); self.assertIn("1 registration polls", self.last)             # only the newest is in its window
        line = lambda at, text="+FLIPDEVICE: slot=4 value=1 error=0": f"{1795200000 + at} {text}\n"
        loop = "".join(line(at) for at in range(0, 3600, 3))                           # the vendor's retry: one every 3 s
        self.phone.write("run/flip-modem.events", loop)
        self.expect({"radio-polls": "FAIL"}); self.assertIn("201 registration polls", self.last)
        self.phone.write("run/flip-modem.events", loop + line(9000, "+FLIPCALL: idle"))   # then quiet: the loop is over
        self.expect({}); self.assertIn("0 registration polls", self.last)
        self.phone.write("run/flip-modem.events", "".join(line(at) for at in range(0, 600, 6)))   # exactly the budget
        self.expect({}); self.assertIn("100 registration polls", self.last)
        self.phone.write("run/flip-modem.events", "".join(line(at) for at in range(0, 606, 6)))   # one more
        self.expect({"radio-polls": "FAIL"})
        self.phone.write("run/flip-modem.events", "".join(line(at, "+FLIPDEVICE: slot=0 value=127 error=0") for at in range(0, 3600, 3)))
        self.expect({}); self.assertIn("0 registration polls", self.last)             # other device policies are not polls
        self.phone.write("run/flip-modem.events", "garbage\n\x00\n")
        self.expect({}); self.assertIn("0 registration polls", self.last)
        self.phone.remove("run/flip-modem.events")
        self.expect({"radio-polls": "TODO"})                                          # no log yet: not checked, never a pass
        os.symlink(self.phone.root / "proc/uptime", self.phone.root / "run/flip-modem.events")
        self.expect({"radio-polls": "FAIL"})
        self.phone.remove("run/flip-modem.events")
        os.mkfifo(self.phone.root / "run/flip-modem.events")
        self.expect({"radio-polls": "FAIL"})
        self.phone.remove("run/flip-modem.events")
        self.phone.remove("etc/flip/autostart-modem")
        self.expect({"radio-polls": "TODO", "lte-ims-time": "TODO"})

    def test_healthy(self):
        self.expect({})
        self.assertIn("13291 ms", self.last)
        self.assertIn("18420 ms", self.last)
        self.assertIn("92 MiB in use", self.last)

    def test_boot_to_home(self):
        self.phone.write("run/flip-ui/home-first-frame", "101 25001\n")
        self.expect({"boot-to-home": "FAIL"})
        self.phone.write("run/flip-ui/home-first-frame", "999 13291\n")                  # that GUI has since restarted
        self.expect({}); self.assertIn("has since exited", self.last)
        self.phone.write("run/flip-ui/home-first-frame", "101 700000\n")                 # later than now: an earlier boot's
        self.expect({"boot-to-home": "FAIL"})
        self.phone.write("proc/uptime", "10.00 5.00\n")                                # 10 s after boot, a 13 s old stamp
        self.phone.write("run/flip-ui/home-first-frame", "101 13291\n")
        self.expect({"boot-to-home": "FAIL", "ram": "TODO", "lte-ims-time": "FAIL"})
        self.phone.write("proc/uptime", "600.25 1100.50\n")
        self.phone.remove("run/flip-ui/home-first-frame")
        self.expect({"boot-to-home": "FAIL"})
        self.phone.write("proc/uptime", "10.00 5.00\n")
        self.expect({"boot-to-home": "TODO", "ram": "TODO", "lte-ims-time": "FAIL"})

    def test_lte_ims_time(self):
        self.phone.write("run/flip-radio-first-ready", "107 45000\n")                  # exact 45 s ceiling passes
        self.expect({})
        self.phone.write("run/flip-radio-first-ready", "107 45001\n")                  # 1 ms over budget fails
        self.expect({"lte-ims-time": "FAIL"})
        # airplane mode on before the radio was first ready: the person held it off, the budget cannot be judged
        late = "107 160819\n"; stamp = lambda n, text: f"{1795200000 + n} {text}\n"
        ready = stamp(161, "+FLIPRADIO: first-ready milestone recorded ms=160819")
        self.phone.write("run/flip-radio-first-ready", late)
        self.phone.write("run/flip-modem.events", stamp(3, "+FLIPRADIO: airplane mode kept from the saved setting") + ready)
        self.expect({"lte-ims-time": "TODO"}); self.assertIn("airplane mode was on", self.last)
        self.phone.write("run/flip-modem.events", stamp(3, "+FLIPRADIO: requesting radio power") + stamp(20, "+FLIPRADIO: airplane mode on") + ready)
        self.expect({"lte-ims-time": "TODO"})
        self.phone.write("run/flip-modem.events", ready + stamp(400, "+FLIPRADIO: airplane mode on"))     # airplane only afterwards: late is late
        self.expect({"lte-ims-time": "FAIL"})
        self.phone.write("run/flip-modem.events", stamp(3, "+FLIPRADIO: requesting radio power") + ready)
        self.expect({"lte-ims-time": "FAIL"})
        self.phone.write("run/flip-modem.events", stamp(3, "+FLIPRADIO: airplane mode kept from the saved setting") + ready)
        self.phone.write("run/flip-radio-first-ready", "107 18420\n")                  # in time all the same: a pass stays a pass
        self.expect({})
        self.phone.write("run/flip-modem.events", "".join(stamp(at, f"+FLIPDEVICE: slot=4 value={n} error=0") for n, at in enumerate((5, 6, 9, 14, 1900, 3600), 1)))
        self.phone.write("run/flip-radio-first-ready", "999 18420\n")                  # backend restarted later in same boot
        self.expect({}); self.assertIn("radio backend process has since exited", self.last)
        self.phone.write("run/flip-radio-first-ready", "107 700000\n")                 # ahead of uptime fails
        self.expect({"lte-ims-time": "FAIL"}); self.assertIn("earlier boot", self.last)
        for bad in ("", "107 18420", "107  18420\n", "0 18420\n", "0107 18420\n",
                    "107 01\n", "107 18420 extra\n", "107 18420\nextra\n", "bad 18420\n"):
            self.phone.write("run/flip-radio-first-ready", bad)
            self.expect({"lte-ims-time": "FAIL"})
        self.phone.remove("run/flip-radio-first-ready")
        os.symlink(self.phone.root / "proc/uptime", self.phone.root / "run/flip-radio-first-ready")
        self.expect({"lte-ims-time": "FAIL"}); self.assertIn("not a symlink", self.last)
        self.phone.remove("run/flip-radio-first-ready")
        os.mkfifo(self.phone.root / "run/flip-radio-first-ready")
        self.expect({"lte-ims-time": "FAIL"}); self.assertIn("not a regular file", self.last)
        self.phone.remove("run/flip-radio-first-ready")
        self.expect({"lte-ims-time": "FAIL"})                                          # > 45 s uptime with no receipt fails
        self.phone.write("proc/uptime", "30.00 5.00\n")
        self.expect({"ram": "TODO", "lte-ims-time": "TODO"})                           # < 45 s uptime without receipt is TODO
        self.phone.write("proc/uptime", "600.25 1100.50\n")
        self.phone.write("run/flip-ims/disabled", "1\n")
        self.expect({"lte-ims-time": "TODO"})                                          # IMS disabled for carrier is TODO
        self.phone.remove("run/flip-ims/disabled")
        self.phone.remove("etc/flip/autostart-modem")
        self.expect({"lte-ims-time": "TODO", "radio-polls": "TODO"})                                          # modem autostart disabled is TODO

    def test_ram(self):
        self.phone.write("proc/meminfo", "MemTotal:        1000000 kB\nMemAvailable:     836000 kB\n")      # 164000 kB
        self.expect({"ram": "FAIL"})
        self.phone.write("proc/meminfo", "MemTotal:        1000000 kB\nMemAvailable:     836160 kB\n")      # exactly 160 MiB
        self.expect({})
        self.phone.write("proc/meminfo", "MemTotal:        1000000 kB\nMemFree:      900000 kB\n")
        self.expect({"ram": "FAIL"})
        self.phone.write("proc/uptime", "200.00 5.00\n")
        self.phone.write("proc/meminfo", "MemTotal:        1000000 kB\nMemAvailable:     100000 kB\n")
        self.expect({"ram": "TODO"})                                                   # too soon after boot to judge

    def test_unreadable_uptime(self):
        self.phone.remove("proc/uptime")
        self.broken()


class Stores(CheckTest):
    CHECK = "32-stores.silent"
    HEALTHY = {"media-tools": "PASS", "media-dirs": "PASS", "contacts-store": "PASS", "messages-store": "PASS",
               "sms-spool": "PASS", "mms-store": "PASS", "calls-store": "PASS", "wallpaper-store": "PASS",
               "reboot-survival": "TODO"}

    def test_healthy_and_private_and_readonly(self):
        flip_dir = self.phone.root / "var/lib/flip"
        before_entries = sorted(p.name for p in flip_dir.iterdir())
        before_msg = (flip_dir / "messages.sqlite").stat().st_mtime_ns
        before_call = (flip_dir / "calls.sqlite").stat().st_mtime_ns
        os.chmod(flip_dir, 0o500)
        try:
            self.expect({})
        finally:
            os.chmod(flip_dir, 0o755)
        self.assertEqual(sorted(p.name for p in flip_dir.iterdir()), before_entries)
        self.assertEqual((flip_dir / "messages.sqlite").stat().st_mtime_ns, before_msg)
        self.assertEqual((flip_dir / "calls.sqlite").stat().st_mtime_ns, before_call)
        for count in ("5/5 media folder(s)", "1 contact(s)", "2 message(s)", "1 queued PDU(s)", "1 MMS folder(s)", "1 call(s)"):
            self.assertIn(count, self.last)
        for private in ("Alice", "Private", MMS_ID, "Photo.jpg"):
            self.assertNotIn(private, self.last)

    def test_media_tools(self):
        self.phone.remove("usr/local/bin/flip-ffmpeg")
        self.expect({"media-tools": "FAIL"}); self.assertIn("flip-ffmpeg", self.last)
        self.setUp(); os.chmod(self.phone.root / "usr/local/sbin/flip-media", 0o644)
        self.expect({"media-tools": "FAIL"})
        self.setUp(); self.phone.remove("usr/local/sbin/flip-contacts")
        os.symlink(self.phone.root / "usr/local/sbin/flip-media", self.phone.root / "usr/local/sbin/flip-contacts")
        self.expect({"media-tools": "FAIL"})
        self.setUp(); self.phone.write("usr/local/lib/flip/flip_atomic.py", "", 0o644)
        self.expect({"media-tools": "FAIL"})
        self.setUp(); self.phone.remove("usr/local/lib/flip/libflip-atomic.so")
        self.expect({"media-tools": "FAIL"})

    def test_media_dirs(self):
        os.chmod(self.phone.root / "var/lib/flip/media", 0o755)
        self.expect({"media-dirs": "FAIL"})
        os.chmod(self.phone.root / "var/lib/flip/media", 0o700)
        os.chmod(self.phone.root / "var/lib/flip/media/Recordings", 0o755)
        self.expect({"media-dirs": "FAIL"})
        self.phone.remove("var/lib/flip/media/Recordings")
        self.phone.write("var/lib/flip/media/Recordings", "not a directory")
        self.expect({"media-dirs": "FAIL"})
        self.phone.remove("var/lib/flip/media/Recordings")
        self.expect({}); self.assertIn("4/5 media folder(s)", self.last)
        (self.phone.root / "run/flip-media").mkdir(mode=0o700); os.chmod(self.phone.root / "run/flip-media", 0o700)
        self.expect({})
        os.chmod(self.phone.root / "run/flip-media", 0o755)
        self.expect({"media-dirs": "FAIL"})
        self.phone.remove("run/flip-media")
        self.phone.remove("var/lib/flip/media")
        self.expect({"media-dirs": "INFO"})
        os.symlink("/tmp", self.phone.root / "var/lib/flip/media")
        self.expect({"media-dirs": "FAIL"})

    def test_contacts_store(self):
        self.phone.remove("var/lib/flip/contacts")
        self.expect({"contacts-store": "INFO"})
        self.phone.write("var/lib/flip/contacts", "FLIPCONTACTS 1\nN 2\nC 1\t0\tEmail Only\ta@b.invalid\t\t\n", 0o600)
        self.expect({}); self.assertNotIn("Email Only", self.last)
        os.chmod(self.phone.root / "var/lib/flip/contacts", 0o644)
        self.expect({"contacts-store": "FAIL"})
        for bad in ("", "FLIPCONTACTS 2\nN 1\n", "FLIPCONTACTS 1\nN 0\n", "FLIPCONTACTS 1\nC 1\t0\tonly-three\n",
                    "FLIPCONTACTS 1\nC 1\t0\tA\t\t\tm:1\nC 1\t0\tB\t\t\tm:2\n",
                    "FLIPCONTACTS 1\nC 1\t0\t\t\t\t\n", "FLIPCONTACTS 1\nS 1\t1\t0\n", "FLIPCONTACTS 1\ngarbage\n"):
            with self.subTest(bad=bad):
                self.phone.write("var/lib/flip/contacts", bad, 0o600)
                self.expect({"contacts-store": "FAIL"})
        self.phone.write_bytes("var/lib/flip/contacts", b"FLIPCONTACTS 1\n\x00\n", 0o600)
        self.expect({"contacts-store": "FAIL"})
        self.phone.write("elsewhere", "FLIPCONTACTS 1\nN 1\n", 0o600)
        self.phone.remove("var/lib/flip/contacts")
        os.symlink(self.phone.root / "elsewhere", self.phone.root / "var/lib/flip/contacts")
        self.expect({"contacts-store": "FAIL"})

    def test_messages_store(self):
        os.chmod(self.phone.root / "var/lib/flip/messages.sqlite", 0o644)
        self.expect({"messages-store": "FAIL", "mms-store": "TODO"})
        self.phone.write_bytes("var/lib/flip/messages.sqlite", b"", 0o600)
        self.expect({"messages-store": "FAIL", "mms-store": "TODO"})
        self.phone.write_bytes("var/lib/flip/messages.sqlite", b"not sqlite" * 20, 0o600)
        self.expect({"messages-store": "FAIL", "mms-store": "TODO"})
        incomplete = sqlite_bytes("CREATE TABLE messages (id TEXT PRIMARY KEY);")
        self.phone.write_bytes("var/lib/flip/messages.sqlite", incomplete, 0o600)
        self.expect({"messages-store": "FAIL", "mms-store": "TODO"})
        self.phone.remove("var/lib/flip/messages.sqlite"); self.phone.remove("var/lib/flip/mms")
        self.expect({"messages-store": "INFO", "mms-store": "INFO"})

    def test_sms_spool(self):
        self.phone.remove("var/lib/flip/messages")
        self.expect({"sms-spool": "INFO"})
        (self.phone.root / "var/lib/flip/messages").mkdir(mode=0o755); os.chmod(self.phone.root / "var/lib/flip/messages", 0o755)
        self.expect({"sms-spool": "FAIL"})
        os.chmod(self.phone.root / "var/lib/flip/messages", 0o700)
        self.phone.write("var/lib/flip/messages/bad.pdu", "0791\n", 0o644)
        self.expect({"sms-spool": "FAIL"})
        for bad in ("", "079\n", "07ZZ\n"):
            with self.subTest(bad=bad):
                self.phone.write("var/lib/flip/messages/bad.pdu", bad, 0o600)
                self.expect({"sms-spool": "FAIL"})
        self.phone.remove("var/lib/flip/messages/bad.pdu")
        os.symlink("/etc/hostname", self.phone.root / "var/lib/flip/messages/link.pdu")
        self.expect({"sms-spool": "FAIL"})

    def test_mms_store(self):
        os.chmod(self.phone.root / "var/lib/flip/mms", 0o755)
        self.expect({"mms-store": "FAIL"})
        os.chmod(self.phone.root / "var/lib/flip/mms", 0o700)
        os.chmod(self.phone.root / ("var/lib/flip/mms/" + MMS_ID), 0o755)
        self.expect({"mms-store": "FAIL"})
        os.chmod(self.phone.root / ("var/lib/flip/mms/" + MMS_ID), 0o700)
        os.chmod(self.phone.root / ("var/lib/flip/mms/%s/part-00.jpg" % MMS_ID), 0o644)
        self.expect({"mms-store": "FAIL"})
        self.phone.write_bytes("var/lib/flip/mms/%s/part-00.jpg" % MMS_ID, JPEG + b"\x00", 0o600)  # size mismatch with mms_parts
        self.expect({"mms-store": "FAIL"})
        self.phone.remove("var/lib/flip/mms/%s/part-00.jpg" % MMS_ID)
        self.expect({"mms-store": "FAIL"})
        self.phone.remove("var/lib/flip/mms")                                                       # mms_parts still references it
        self.expect({"mms-store": "FAIL"})
        outside = sqlite_bytes("""
            CREATE TABLE messages (id TEXT PRIMARY KEY, direction TEXT, peer TEXT, created REAL, body TEXT, status TEXT, kind TEXT);
            CREATE TABLE message_notification_outbox(message TEXT PRIMARY KEY);
            CREATE TABLE raw_pdus (id TEXT PRIMARY KEY, hex TEXT, received REAL, kind TEXT, message TEXT);
            CREATE TABLE parts (message TEXT, sequence INTEGER, total INTEGER, reference INTEGER, alphabet TEXT, payload BLOB, received REAL, PRIMARY KEY(message, sequence));
            CREATE TABLE outbound (message TEXT, sequence INTEGER, reference INTEGER, peer TEXT, created REAL, status INTEGER, PRIMARY KEY(message, sequence));
            CREATE TABLE mms_parts (message TEXT, sequence INTEGER, path TEXT, size INTEGER);
            INSERT INTO mms_parts VALUES ('m1', 0, '/etc/timezone', 17);
        """)
        (self.phone.root / "var/lib/flip/mms").mkdir(mode=0o700); os.chmod(self.phone.root / "var/lib/flip/mms", 0o700)
        self.phone.write_bytes("var/lib/flip/messages.sqlite", outside, 0o600)
        self.expect({"mms-store": "FAIL"})

    def test_calls_store(self):
        self.phone.remove("var/lib/flip/calls.sqlite")
        self.expect({"calls-store": "INFO"})
        self.phone.write_bytes("var/lib/flip/calls.sqlite", CALLS_DB, 0o644)
        self.expect({"calls-store": "FAIL"})
        self.phone.write_bytes("var/lib/flip/calls.sqlite", b"corrupt", 0o600)
        self.expect({"calls-store": "FAIL"})
        no_meta = sqlite_bytes("CREATE TABLE calls (id TEXT PRIMARY KEY);")
        self.phone.write_bytes("var/lib/flip/calls.sqlite", no_meta, 0o600)
        self.expect({"calls-store": "FAIL"})

    def test_wallpaper_store(self):
        self.phone.remove("var/lib/flip/wallpaper")
        self.expect({"wallpaper-store": "INFO"})
        self.phone.write_bytes("var/lib/flip/wallpaper", b"\x00" * 261120, 0o600)
        self.expect({})
        self.phone.write("var/lib/flip/wallpaper", "3\n", 0o644)
        self.expect({"wallpaper-store": "FAIL"})
        self.phone.write("var/lib/flip/wallpaper", "6\n", 0o600)
        self.expect({})
        for bad in ("", "7\n", "00\n", "x" * 100):
            with self.subTest(bad=bad):
                self.phone.write("var/lib/flip/wallpaper", bad, 0o600)
                self.expect({"wallpaper-store": "FAIL"})

    def test_missing_tool(self):
        self.broken(PATH=self.toolbox_without("stat"))
        self.setUp(); self.broken(PATH=self.toolbox_without("python3"))


class Camera(CheckTest):
    CHECK = "55-camera.silent"
    HEALTHY = {"camera-owner": "PASS", "camera-adapter": "PASS", "camera-supports": "PASS", "binder-devices": "PASS",
               "hwservice-manager": "PASS", "camera-idle": "PASS", "camera-run-files": "PASS", "photo-dir": "PASS",
               "camera-live": "TODO"}

    def test_healthy(self):
        self.expect({}); self.assertIn("1 photo(s)", self.last)
        self.assertNotIn("Photo_", self.last)

    def test_camera_owner(self):
        os.chmod(self.phone.root / "usr/local/sbin/flip-camera", 0o644)
        self.expect({"camera-owner": "FAIL"})
        os.chmod(self.phone.root / "usr/local/sbin/flip-camera", 0o700)
        self.expect({"camera-owner": "FAIL"})
        self.phone.remove("usr/local/sbin/flip-camera")
        self.expect({"camera-owner": "FAIL"})
        os.symlink(self.phone.root / "usr/local/sbin/flip-nitz", self.phone.root / "usr/local/sbin/flip-camera")
        self.expect({"camera-owner": "FAIL"})

    def test_camera_adapter_and_supports(self):
        for path in ("vendor/bin/wmt_loader",
                     "usr/local/lib/flip/libflip-camera-probe.so",
                     "usr/local/lib/flip/libflip-hwservice.so",
                     "vendor/lib/hw/android.hardware.camera.provider@2.6-impl-mediatek.so",
                     "system/lib/libpropshim.so",
                     "apex/com.android.vndk.current/lib/libutils.so",
                     "apex/com.android.tzdata/etc/tz/tzdata"):
            with self.subTest(path=path):
                self.setUp(); self.phone.remove(path)
                self.expect({"camera-adapter": "FAIL"})
        self.setUp(); self.phone.write("apex/com.android.tzdata/etc/tz/tzdata", "", 0o644)
        self.expect({"camera-adapter": "FAIL"})
        for support in ("vendor/bin/hw/android.hardware.graphics.allocator@4.0-service-mediatek",
                        "vendor/bin/hw/vendor.mediatek.hardware.mtkpower@1.0-service"):
            with self.subTest(support=support):
                self.setUp(); os.chmod(self.phone.root / support, 0o644)
                self.expect({"camera-supports": "FAIL"})
                self.phone.remove(support)
                self.expect({"camera-supports": "FAIL"})

    def test_binder_and_hwservice_manager(self):
        self.phone.write("not-a-device", "")
        self.expect({"binder-devices": "FAIL"}, FLIP_HWBINDER=str(self.phone.root / "not-a-device"))
        self.expect({"binder-devices": "FAIL"}, FLIP_BINDER="/nonexistent/binder")
        self.expect({"binder-devices": "FAIL"}, FLIP_VNDBINDER="/nonexistent/vndbinder")
        self.phone.write("proc/130/maps", "b6f00000-b6f01000 r-xp 00000000 00:00 0 /system/lib/libc.so\n")
        self.expect({"hwservice-manager": "FAIL"}); self.assertIn("without libflip-hwservice.so", self.last)
        self.phone.write("proc/130/cmdline", "/system/bin/hwservicemanager-old\0")
        self.expect({"hwservice-manager": "FAIL"})
        self.setUp(); self.phone.remove("proc/131")
        self.expect({"hwservice-manager": "FAIL"})
        self.setUp(); self.phone.remove("etc/flip/autostart-modem")
        self.expect({"binder-devices": "TODO", "hwservice-manager": "TODO"})

    def test_camera_idle_and_active_session(self):
        self.phone.write("proc/140/comm", "allocator@4.0-s\n")
        self.phone.write("proc/140/cmdline", "/vendor/bin/hw/android.hardware.graphics.allocator@4.0-service-mediatek\0")
        self.expect({"camera-idle": "FAIL"})
        self.phone.write("proc/141/comm", "flip-camera\n")
        self.phone.write_bytes("var/lib/flip/media/DCIM/Camera/.camera-141-deadbeef.tmp", b"part", 0o600)
        self.phone.write("run/flip-camera.result.tmp", "0\n", 0o600)
        self.expect({"camera-idle": "INFO"})                                   # active session owns helpers and .tmp files
        self.phone.kill("flip-camera"); self.phone.remove("proc/140")
        self.expect({"camera-run-files": "FAIL", "photo-dir": "FAIL"})         # once idle, leftover .tmp files fail

    def test_camera_run_files(self):
        self.phone.remove("run/flip-camera.lock")
        self.expect({})
        self.phone.write("run/flip-camera.lock", "", 0o644)
        self.expect({"camera-run-files": "FAIL"})
        os.chmod(self.phone.root / "run/flip-camera.lock", 0o600)
        self.phone.write("run/flip-camera.result", "0\n", 0o600)
        self.expect({"camera-run-files": "INFO"}); self.assertIn("status 0", self.last)
        self.phone.write("run/flip-camera.result", "0\n", 0o644)
        self.expect({"camera-run-files": "FAIL"})
        for bad in ("", "4096\n", "ok\n", "0\n1\n"):
            with self.subTest(bad=bad):
                self.phone.write("run/flip-camera.result", bad, 0o600)
                self.expect({"camera-run-files": "FAIL"})
        self.phone.remove("run/flip-camera.result"); self.phone.remove("run/flip-camera.lock")
        os.symlink("/etc/hostname", self.phone.root / "run/flip-camera.lock")
        self.expect({"camera-run-files": "FAIL"})

    def test_photo_dir(self):
        os.chmod(self.phone.root / ("var/lib/flip/media/DCIM/Camera/Photo_%s.jpg" % SECRET), 0o644)
        self.expect({"photo-dir": "FAIL"})
        self.phone.write_bytes("var/lib/flip/media/DCIM/Camera/Photo_%s.jpg" % SECRET, b"\xff\xd8\x00\x00", 0o600)
        self.expect({"photo-dir": "FAIL"})
        self.phone.write_bytes("var/lib/flip/media/DCIM/Camera/Photo_%s.jpg" % SECRET, b"", 0o600)
        self.expect({"photo-dir": "FAIL"})
        self.phone.remove("var/lib/flip/media/DCIM/Camera/Photo_%s.jpg" % SECRET)
        os.symlink("/etc/hostname", self.phone.root / "var/lib/flip/media/DCIM/Camera/link.jpg")
        self.expect({"photo-dir": "FAIL"})
        self.phone.remove("var/lib/flip/media/DCIM/Camera/link.jpg")
        os.chmod(self.phone.root / "var/lib/flip/media/DCIM", 0o755)
        self.expect({"photo-dir": "FAIL"})
        self.phone.remove("var/lib/flip/media/DCIM")
        self.expect({"photo-dir": "INFO"})
        os.symlink("/tmp", self.phone.root / "var/lib/flip/media/DCIM")
        self.expect({"photo-dir": "FAIL"})
        self.phone.remove("var/lib/flip")
        self.expect({"photo-dir": "FAIL"})

    def test_unreadable_proc_or_missing_tool(self):
        self.phone.remove("proc")
        self.broken()
        self.setUp(); self.broken(PATH=self.toolbox_without("stat"))
        self.setUp(); self.broken(PATH=self.toolbox_without("tr"))
        self.setUp(); self.broken(PATH=self.toolbox_without("python3"))


class ThroughTheRunner(CheckTest):
    """The real runner over the real checks directory, silent tier, against the fixture phone."""
    CHECK = "10-runner.silent"

    def setUp(self):
        super().setUp()
        self.backend = Backend(self.phone.root / "run/flip-modem.sock", Network.ANSWERS); self.backend.start()
        self.addCleanup(self.backend.stop)

    def suite(self):
        done = subprocess.run([sys.executable, "-I", str(HERE / "regress.py"), "--state", str(self.phone.root / "var/lib/flip/regress")],
                              env=self.phone.env, capture_output=True, text=True, timeout=200)
        return done.returncode, done.stdout

    def test_a_healthy_phone_passes_and_a_broken_item_is_a_regression(self):
        status, text = self.suite()
        self.assertEqual(status, 0, text); self.assertNotIn("BROKEN", text); self.assertNotIn("FAIL", text)
        self.assertIn("NOT RUN this time (1): 50-speaker.audible", text)
        self.phone.kill("thermalloadalgo")
        status, text = self.suite()
        self.assertEqual(status, 1, text)
        self.assertIn("REGRESSION 15-services.silent thermal: was PASS, now FAIL", text)


if __name__ == "__main__":
    unittest.main()
