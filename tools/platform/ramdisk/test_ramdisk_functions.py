#!/usr/bin/env python3
"""Shell functions of the boot ramdisk (build/initramfs/init), run on their own with sh.

archive_pstore keeps the newest 30 kernel-log copies and never removes another writer's file from /state/logs,
however old (the power records' lock above all). usb_mac gives each phone stable USB network addresses."""
import os
import re
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

INIT = Path(__file__).resolve().parents[3] / "build/initramfs/init"


def function_text(name="archive_pstore"):
    match = re.search(r"^%s\(\) \{\n.*?^\}\n" % name, INIT.read_text(), re.M | re.S)
    if not match:
        raise AssertionError("%s() not found in build/initramfs/init" % name)
    return match.group(0)


def usb_mac(side, cid_file):
    return subprocess.run(["sh", "-c", function_text("usb_mac") + 'usb_mac "$1" "$2"', "sh", side, str(cid_file)],
                          check=True, capture_output=True, text=True).stdout.strip()


class PstoreArchive(unittest.TestCase):
    def test_prunes_only_its_own_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            pstore, logs = Path(tmp, "pstore"), Path(tmp, "logs")
            pstore.mkdir(); logs.mkdir()
            (pstore / "console-ramoops-0").write_text("last boot\n")
            others = ["shutdown-requests.lock", "shutdown-requests.log", "deadman.log", "battery.log",
                      "last-initramfs.log"]
            for age, name in enumerate(others):           # older than every copy
                path = logs / name; path.write_text("")
                os.utime(path, (1000 + age, 1000 + age))
            copies = []
            for n in range(35):
                path = logs / ("20261101-%06d-%d-console-ramoops-0" % (n, 100 + n)); path.write_text("old\n")
                os.utime(path, (5000 + n, 5000 + n)); copies.append(path.name)
            script = function_text() + 'archive_pstore "$1" "$2" 20261119-120000-1\n'
            subprocess.run(["sh", "-c", script, "sh", str(pstore), str(logs)], check=True)
            left = set(os.listdir(logs))
            for name in others:
                self.assertIn(name, left)
            new = "20261119-120000-1-console-ramoops-0"
            self.assertEqual((logs / new).read_text(), "last boot\n")
            kept = sorted(n for n in left if re.match(r"^\d{8}-\d{6}-\d+-", n))
            self.assertEqual(len(kept), 30)
            self.assertIn(new, kept)
            self.assertEqual(set(kept) - {new}, set(copies[-29:]))   # the oldest copies went first

    def test_empty_pstore_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            pstore, logs = Path(tmp, "pstore"), Path(tmp, "logs")
            pstore.mkdir(); logs.mkdir(); (logs / "deadman.log").write_text("x")
            subprocess.run(["sh", "-c", function_text() + 'archive_pstore "$1" "$2" S\n', "sh", str(pstore),
                            str(logs)], check=True)
            self.assertEqual(os.listdir(logs), ["deadman.log"])



class BootMode(unittest.TestCase):
    """The bootloader's tag {size, tag, mode} (little-endian u32s); 8 and 9 are power-off charging: runlevel 4."""
    def mode(self, path):
        return subprocess.run(["sh", "-c", function_text("boot_mode") + 'boot_mode "$1"', "sh", str(path)],
                              check=True, capture_output=True, text=True).stdout.strip()

    def test_reads_the_mode_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            tag = Path(tmp, "atag")
            for mode in (0, 8, 9):
                tag.write_bytes(struct.pack("<III", 3, 0x41000802, mode))
                self.assertEqual(self.mode(tag), str(mode))
            self.assertEqual(self.mode(Path(tmp, "absent")), "")
            tag.write_bytes(b"\x03\x00")                                  # cut short: no mode
            self.assertEqual(self.mode(tag), "")

    def test_charging_modes_enter_runlevel_4_without_the_animation(self):
        text = INIT.read_text()
        self.assertIn('case "$BOOT_MODE" in 8|9) RUNLEVEL=4 ;; esac', text)
        self.assertIn("exec switch_root /newroot /sbin/init $RUNLEVEL\n", text)
        animation = text.index("/bin/flip-bootanim &")
        self.assertIn('if [ -z "$RUNLEVEL" ]; then', text[animation - 200:animation])


class UsbMac(unittest.TestCase):
    def test_stable_distinct_locally_administered(self):
        with tempfile.TemporaryDirectory() as tmp:
            one, two, missing = Path(tmp, "one"), Path(tmp, "two"), Path(tmp, "missing")
            one.write_text("150100444a54423452aabbccdd1122ee\n"); two.write_text("150100444a54423452aabbccdd1122ef\n")
            dev, host = usb_mac("dev", one), usb_mac("host", one)
            for mac in (dev, host, usb_mac("dev", missing)):
                self.assertRegex(mac, r"^02(:[0-9a-f]{2}){5}$")        # locally administered, unicast
            self.assertNotEqual(dev, host)
            self.assertEqual(dev, usb_mac("dev", one))                  # the same every boot
            self.assertNotEqual(dev, usb_mac("dev", two))               # another phone, another address

    def test_set_before_the_function_is_linked(self):
        # f_rndis takes a reference when linked into a configuration; dev_addr/host_addr then refuse (EBUSY).
        text = INIT.read_text()
        link = text.index("ln -s $G/functions/rndis.usb0 $G/configs/c.1/")
        for side in ("dev", "host"):
            self.assertLess(text.index("usb_mac %s > $G/functions/rndis.usb0/%s_addr" % (side, side)), link)



class UsbDhcp(unittest.TestCase):
    def test_one_per_boot_configuration(self):
        text = INIT.read_text()
        conf = re.search(r"printf '([^']*lease_file[^']*)' \"\$IF\" \"\$\(usb_mac host\)\" > (\S+)", text)
        self.assertIsNotNone(conf, "the ramdisk writes the DHCP configuration")
        body, path = conf.group(1), conf.group(2)
        self.assertEqual(path, "/run/udhcpd.conf")                     # inherited by Debian
        self.assertIn("lease_file /run/", body)                         # leases per boot, never on disk
        start = int(re.search(r"start 172\.16\.42\.(\d+)", body).group(1))
        end = int(re.search(r"end 172\.16\.42\.(\d+)", body).group(1))
        self.assertEqual(start, 2)                                      # the host tools' address
        self.assertIn("static_lease %s 172.16.42.2", body)              # ... reserved for the computer's side
        self.assertGreater(end, start)                                  # a second computer still gets one
        hw = (INIT.parents[1] / "rootfs-overlay/etc/init.d/flip-hw").read_text()
        self.assertNotIn("lease_file", hw)                              # no second copy of the configuration
        self.assertIn("udhcpd /run/udhcpd.conf", hw)


if __name__ == "__main__":
    unittest.main()
