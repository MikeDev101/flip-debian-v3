#!/usr/bin/env python3
"""The stock kernel settings (stock-writes.tsv) and what Debian applies agree both ways: every 'apply' row is in
the sysctl.d files (sysctl keys) or flip-hw / flip-android (/sys paths; the cellular links are flip-android's) with the stock value, every other row says why, and the
files set nothing the table does not list."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TABLE = Path(__file__).with_name("stock-writes.tsv")
SYSCTL = sorted((ROOT / "build/rootfs-overlay/etc/sysctl.d").glob("6[01]-android-*.conf"))
HW = "".join((ROOT / "build/rootfs-overlay/etc/init.d" / name).read_text() for name in ("flip-hw", "flip-android"))


def table():
    rows = []
    for line in TABLE.read_text().splitlines():
        if line and not line.startswith("#"):
            setting, value, source, decision, reason = line.split("\t")
            rows.append(dict(setting=setting, value=value, source=source, decision=decision, reason=reason))
    return rows


def sysctl_settings():
    out = {}
    for path in SYSCTL:
        for line in path.read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                key, value = (part.strip() for part in line.split("=", 1))
                if key in out:
                    raise AssertionError("%s set twice" % key)
                out[key] = value
    return out


def hw_writes(path):
    """Values flip-hw writes to a /sys path (direct, through $q, or through the ccmni loop)."""
    found = set()
    direct = re.findall(r"echo (\S+) > %s\b" % re.escape(path), HW)
    found.update(direct)
    queue = re.match(r"/sys/block/mmcblk0/queue/(\w+)$", path)
    if queue and "q=/sys/block/mmcblk0/queue" in HW:
        found.update(re.findall(r"echo (\S+) > \$q/%s\b" % queue.group(1), HW))
    rps = re.match(r"/sys/class/net/ccmni(\d)/queues/rx-0/(\w+)$", path)
    if rps and re.search(r"for n in [0-9 ]*\b%s\b" % rps.group(1), HW):
        found.update(re.findall(r"echo (\S+) > \$r/%s\b" % rps.group(2), HW))
    return found


class StockWrites(unittest.TestCase):
    def test_every_row_decided(self):
        for row in table():
            self.assertIn(row["decision"], ("apply", "omit", "operator"), row)
            if row["decision"] != "apply":
                self.assertTrue(row["reason"], row)

    def test_applied_with_the_stock_value(self):
        settings = sysctl_settings()
        for row in (r for r in table() if r["decision"] == "apply"):
            with self.subTest(row["setting"]):
                if row["setting"].startswith("/"):
                    self.assertIn(row["value"], hw_writes(row["setting"]))
                else:
                    self.assertEqual(settings.get(row["setting"]), row["value"])

    def test_omitted_paths_are_not_written(self):
        """An omitted /sys row (e.g. rps_cpus ff, which this kernel refuses) must not be written either."""
        for row in (r for r in table() if r["decision"] == "omit" and r["setting"].startswith("/")):
            with self.subTest(row["setting"]):
                self.assertEqual(hw_writes(row["setting"]), set())

    def test_nothing_unlisted(self):
        listed = {r["setting"] for r in table() if r["decision"] == "apply"}
        self.assertEqual(set(sysctl_settings()) - listed, set())


if __name__ == "__main__":
    unittest.main()
